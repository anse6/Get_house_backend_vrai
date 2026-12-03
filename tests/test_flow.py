import io
from datetime import date, timedelta

from tests.conftest import login

TODAY = date.today()


def make_staff(client, owner):
    r = client.post("/api/users", headers=owner, json={
        "first_name": "Alice", "last_name": "Admin", "email": "admin@test.cm",
        "password": "Admin1234", "role": "admin"})
    assert r.status_code == 201, r.get_json()
    admin = login(client, "admin@test.cm", "Admin1234")
    r = client.post("/api/users", headers=admin, json={
        "first_name": "Rose", "last_name": "Reception", "email": "rec@test.cm",
        "password": "Recep1234", "role": "receptionist"})
    assert r.status_code == 201
    return admin, login(client, "rec@test.cm", "Recep1234")


def make_room(client, headers, code="CH-101", price=20000, **kw):
    r = client.post("/api/accommodations", headers=headers, json={
        "type": "chambre", "code": code, "name": f"Chambre {code}", "price_per_night": price,
        "max_adults": 2, "has_air_conditioning": True, **kw})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]


def test_roles_hierarchy(client, owner):
    admin, rec = make_staff(client, owner)
    # un admin ne peut pas créer d'admin
    r = client.post("/api/users", headers=admin, json={
        "first_name": "X", "last_name": "Y", "email": "x@test.cm", "password": "Abcd1234", "role": "admin"})
    assert r.status_code == 403
    # une réceptionniste ne peut pas créer d'utilisateur ni d'hébergement
    assert client.post("/api/users", headers=rec, json={}).status_code == 403
    assert client.post("/api/accommodations", headers=rec, json={}).status_code == 403
    # l'admin ne voit que les réceptionnistes, le superadmin voit admin + réception
    assert client.get("/api/users", headers=admin).get_json()["pagination"]["total"] == 1
    assert client.get("/api/users", headers=owner).get_json()["pagination"]["total"] == 2
    # sans jeton
    assert client.get("/api/dashboard/receptionist").status_code == 401
    assert client.get("/api/dashboard/admin", headers=rec).status_code == 403


def test_company_and_logo(client, gerant):
    r = client.put("/api/company", headers=gerant, json={
        "name": "Hôtel GetHouse", "phone": "+237 600000000", "tax_rate": 19.25, "city": "Douala"})
    assert r.get_json()["data"]["name"] == "Hôtel GetHouse"
    r = client.post("/api/company/logo", headers=gerant,
                    data={"file": (io.BytesIO(b"\x89PNG fake"), "logo.png")}, content_type="multipart/form-data")
    assert r.status_code == 200 and r.get_json()["data"]["logo_url"]
    pub = client.get("/api/public/company").get_json()["data"]
    assert pub["name"] == "Hôtel GetHouse" and "tax_id" not in pub


def test_full_stay_and_accounting(client, owner):
    admin, rec = make_staff(client, owner)
    room = make_room(client, admin)
    # Réservation au comptoir par la réceptionniste, avec acompte
    r = client.post("/api/reservations", headers=rec, json={
        "accommodation_id": room["id"], "check_in": TODAY.isoformat(),
        "check_out": (TODAY + timedelta(days=3)).isoformat(), "adults": 2,
        "client": {"first_name": "Jean", "last_name": "Client", "phone": "699000000"},
        "payment": {"amount": 20000, "method": "orange_money", "transaction_reference": "OM123"}})
    assert r.status_code == 201, r.get_json()
    res = r.get_json()["data"]
    assert res["nights"] == 3 and res["amount_paid"] == 20000
    total = res["total_amount"]
    # Chevauchement refusé
    r = client.post("/api/reservations", headers=rec, json={
        "accommodation_id": room["id"], "check_in": (TODAY + timedelta(days=1)).isoformat(),
        "check_out": (TODAY + timedelta(days=2)).isoformat(),
        "client": {"first_name": "A", "last_name": "B", "phone": "677"}})
    assert r.status_code == 409
    # Check-in + service annexe
    assert client.post(f"/api/reservations/{res['id']}/check-in", headers=rec, json={
        "id_type": "CNI", "id_number": "123456"}).status_code == 200
    r = client.post(f"/api/reservations/{res['id']}/charges", headers=rec, json={
        "category": "restaurant", "description": "Dîner", "quantity": 2, "unit_price": 5000})
    assert r.get_json()["data"]["total_amount"] == total + 10000
    # Check-out refusé tant que le solde n'est pas payé
    assert client.post(f"/api/reservations/{res['id']}/check-out", headers=rec, json={}).status_code == 409
    r = client.post(f"/api/reservations/{res['id']}/check-out", headers=rec, json={
        "payment": {"amount": total + 10000 - 20000, "method": "especes"}})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"]["balance"] == 0 and r.get_json()["data"]["invoice_number"]
    # Hébergement passe en nettoyage
    assert client.get(f"/api/accommodations/{room['id']}", headers=rec).get_json()["data"]["status"] == "nettoyage"
    # Dépense saisie par réception => en attente, approuvée par l'admin
    cat = client.get("/api/expenses/categories", headers=rec).get_json()["data"][0]
    r = client.post("/api/expenses", headers=rec, json={
        "category_id": cat["id"], "title": "Ampoules", "amount": 5000,
        "expense_date": TODAY.isoformat(), "payment_method": "especes"})
    exp = r.get_json()["data"]
    assert exp["status"] == "en_attente"
    pnl = client.get("/api/accounting/profit-loss", headers=admin).get_json()["data"]
    assert pnl["expenses"]["total"] == 0  # pas encore approuvée
    client.post(f"/api/expenses/{exp['id']}/approve", headers=admin, json={})
    pnl = client.get("/api/accounting/profit-loss", headers=admin).get_json()["data"]
    assert pnl["revenue"]["net_collected"] == total + 10000
    assert pnl["expenses"]["total"] == 5000
    assert pnl["net_result"] == total + 10000 - 5000 and pnl["result_label"] == "BÉNÉFICE"
    # Rapports et tableaux de bord
    daily = client.get("/api/reports/daily", headers=rec).get_json()["data"]
    assert daily["summary"]["collected"] == total + 10000
    dash = client.get("/api/dashboard/admin", headers=owner).get_json()["data"]
    assert dash["kpis"]["revenue"] == total + 10000 and dash["kpis"]["occupancy_rate"] > 0
    assert client.get("/api/dashboard/receptionist", headers=rec).status_code == 200
    assert client.get("/api/accounting/monthly", headers=admin).status_code == 200
    assert client.get("/api/accounting/journal", headers=admin).get_json()["data"]["final_balance"] == total + 5000
    # PDF et exports
    r = client.get(f"/api/reservations/{res['id']}/invoice", headers=rec)
    assert r.status_code == 200 and r.data[:4] == b"%PDF"
    assert client.get("/api/accounting/monthly-report.pdf", headers=admin).data[:4] == b"%PDF"
    r = client.get("/api/reports/export/payments", headers=admin)
    assert r.status_code == 200 and "Reçu" in r.data.decode("utf-8-sig")
    # Remboursement partiel
    pay_id = client.get("/api/payments", headers=admin).get_json()["data"][0]["id"]
    assert client.post(f"/api/payments/{pay_id}/refund", headers=admin, json={"amount": 1000}).status_code == 201
    assert client.get("/api/activity-logs", headers=owner).get_json()["pagination"]["total"] > 5


def test_public_booking(client, gerant):
    room = make_room(client, gerant, "CH-201", 30000)
    ci, co = (TODAY + timedelta(days=5)).isoformat(), (TODAY + timedelta(days=7)).isoformat()
    found = client.get(f"/api/public/search?check_in={ci}&check_out={co}&adults=2").get_json()
    assert found["count"] == 1 and found["data"][0]["quote"]["accommodation_amount"] == 60000
    assert "internal_notes" not in found["data"][0]
    q = client.post("/api/public/quote", json={"accommodation_id": room["id"], "check_in": ci, "check_out": co})
    assert q.status_code == 200 and q.get_json()["data"]["total_amount"] == 60000
    r = client.post("/api/public/reservations", json={
        "accommodation_id": room["id"], "check_in": ci, "check_out": co, "adults": 2,
        "first_name": "Marie", "last_name": "Web", "phone": "655111222", "email": "marie@mail.cm"})
    assert r.status_code == 201, r.get_json()
    ref = r.get_json()["data"]["reservation"]["reference"]
    assert r.get_json()["data"]["reservation"]["status"] == "en_attente"
    # plus disponible
    assert client.get(f"/api/public/search?check_in={ci}&check_out={co}").get_json()["count"] == 0
    # dates passées refusées
    past = (TODAY - timedelta(days=2)).isoformat()
    assert client.post("/api/public/reservations", json={
        "accommodation_id": room["id"], "check_in": past, "check_out": ci,
        "first_name": "A", "last_name": "B", "phone": "1"}).status_code == 422
    # consultation : mauvais contact refusé
    assert client.post("/api/public/reservations/lookup", json={"reference": ref, "phone": "000"}).status_code == 404
    assert client.post("/api/public/reservations/lookup", json={"reference": ref, "email": "marie@mail.cm"}).status_code == 200
    # visible par la réception dans les réservations en ligne à confirmer
    dash = client.get("/api/dashboard/receptionist", headers=gerant).get_json()["data"]
    assert dash["counters"]["pending_online_reservations"] == 1
    assert client.post("/api/public/reservations/cancel", json={"reference": ref, "phone": "655111222"}).status_code == 200


def test_superadmin_is_read_only_except_users(client, owner, gerant):
    """L'administrateur voit tout mais ne gère que les utilisateurs ; le gérant gère tout le reste."""
    assert client.post("/api/accommodations", headers=owner, json={}).status_code == 403
    assert client.put("/api/company", headers=owner, json={"name": "X"}).status_code == 403
    room = make_room(client, gerant, "CH-301", 25000)
    assert client.get("/api/accommodations", headers=owner).status_code == 200
    assert client.patch(f"/api/accommodations/{room['id']}/status", headers=owner,
                        json={"status": "nettoyage"}).status_code == 403
    r = client.post("/api/users", headers=owner, json={
        "first_name": "Rita", "last_name": "Rec", "email": "rita@test.cm",
        "password": "Recep1234", "role": "receptionist"})
    assert r.status_code == 201


def test_confirm_with_partial_payment_then_full(client, gerant):
    room = make_room(client, gerant, "CH-401", 20000)
    ci, co = (TODAY + timedelta(days=3)).isoformat(), (TODAY + timedelta(days=5)).isoformat()
    r = client.post("/api/reservations", headers=gerant, json={
        "accommodation_id": room["id"], "check_in": ci, "check_out": co, "status": "en_attente",
        "client": {"first_name": "Jean", "last_name": "Client", "phone": "+237 699 000 111"}})
    res = r.get_json()["data"]
    assert res["new_payment_id"] is None and res["payment_status"] == "impaye"
    # avance de 15 000 sur 40 000 à la confirmation
    r = client.post(f"/api/reservations/{res['id']}/confirm", headers=gerant,
                    json={"payment": {"amount": 15000, "method": "mtn_momo"}})
    d = r.get_json()["data"]
    assert r.status_code == 200 and d["status"] == "confirmee" and d["payment_status"] == "partiel"
    assert d["new_payment_id"] and d["balance"] == 25000


def test_public_availability_calendar(client, gerant):
    room = make_room(client, gerant, "CH-501", 20000)
    ci, co = TODAY + timedelta(days=3), TODAY + timedelta(days=6)
    r = client.post("/api/reservations", headers=gerant, json={
        "accommodation_id": room["id"], "check_in": ci.isoformat(), "check_out": co.isoformat(),
        "client": {"first_name": "Cal", "last_name": "Test", "phone": "+237 600 555 666"}})
    assert r.status_code == 201
    d = client.get(f"/api/public/accommodations/{room['id']}/availability?days=30").get_json()["data"]
    assert d["booked"] == [{"start": ci.isoformat(), "end": co.isoformat(), "nights": 3}]
    assert d["free"][0] == {"start": TODAY.isoformat(), "end": ci.isoformat(), "nights": 3}
    assert d["free"][1]["start"] == co.isoformat()
    assert "client" not in str(d)


def test_contact_messages_flow(client, owner, gerant):
    # envoi depuis le site (sans compte)
    r = client.post("/api/public/contact", json={"full_name": "Awa Client", "phone": "+237 699 11 22 33",
                                                 "subject": "Disponibilité", "message": "Bonjour, St Ann est libre en décembre ?"})
    assert r.status_code == 201
    assert client.post("/api/public/contact", json={"full_name": "X", "message": "Bonjour"}).status_code == 422
    # la réception le voit et le traite
    admin_rec = client.post("/api/users", headers=gerant, json={
        "first_name": "Rec", "last_name": "Ep", "email": "rec2@test.cm", "password": "Recep1234", "role": "receptionist"})
    assert admin_rec.status_code == 201
    rec = login(client, "rec2@test.cm", "Recep1234")
    msgs = client.get("/api/contact-messages?status=open", headers=rec).get_json()["data"]
    assert len(msgs) == 1 and msgs[0]["status"] == "nouveau"
    mid = msgs[0]["id"]
    r = client.patch(f"/api/contact-messages/{mid}", headers=rec, json={"status": "repondu", "internal_notes": "Rappelé"})
    assert r.get_json()["data"]["status"] == "repondu" and r.get_json()["data"]["handled_by_name"]
    assert client.get("/api/contact-messages/stats", headers=owner).get_json()["data"]["repondu"] == 1
    # l'administrateur consulte seulement ; la réception ne supprime pas ; le gérant oui
    assert client.patch(f"/api/contact-messages/{mid}", headers=owner, json={"status": "lu"}).status_code == 403
    assert client.delete(f"/api/contact-messages/{mid}", headers=rec).status_code == 403
    assert client.delete(f"/api/contact-messages/{mid}", headers=gerant).status_code == 200


def test_dashboard_live_accommodation_status(app, client, gerant):
    """Une réservation faite à l'avance doit apparaître « réservé » le jour de l'arrivée, puis
    « occupé » après le check-in (le statut ne reste plus bloqué sur « disponible »)."""
    from app.extensions import db
    from app.models import Reservation

    room = make_room(client, gerant, "CH-601", 20000)
    other = make_room(client, gerant, "CH-602", 20000)
    r = client.post("/api/reservations", headers=gerant, json={
        "accommodation_id": room["id"], "check_in": (TODAY + timedelta(days=2)).isoformat(),
        "check_out": (TODAY + timedelta(days=4)).isoformat(),
        "client": {"first_name": "Live", "last_name": "Status", "phone": "+237 600 777 888"}})
    assert r.status_code == 201, r.get_json()
    res_id = r.get_json()["data"]["id"]
    # le temps passe : le séjour commence aujourd'hui, le statut stocké est resté « disponible »
    res = db.session.get(Reservation, res_id)
    res.check_in, res.check_out = TODAY, TODAY + timedelta(days=2)
    db.session.commit()

    def tiles():
        d = client.get("/api/dashboard/admin", headers=gerant).get_json()["data"]["today"]
        return {t["code"]: t for t in d["accommodations"]}, d["accommodation_status"]

    t, counts = tiles()
    assert t["CH-601"]["status"] == "reserve" and t["CH-601"]["stay"]["client"] == "Live Status"
    assert t["CH-602"]["status"] == "disponible" and t["CH-602"]["stay"] is None
    assert counts["reserve"] == 1 and counts["disponible"] == 1
    # même information dans la liste des hébergements et au tableau de bord réception
    lst = client.get("/api/accommodations", headers=gerant).get_json()["data"]
    assert {a["code"]: a["status"] for a in lst}["CH-601"] == "reserve"
    rec = client.get("/api/dashboard/receptionist", headers=gerant).get_json()["data"]
    assert {a["code"]: a["status"] for a in rec["accommodations"]}["CH-601"] == "reserve"

    assert client.post(f"/api/reservations/{res_id}/check-in", headers=gerant, json={}).status_code == 200
    t, _ = tiles()
    assert t["CH-601"]["status"] == "occupe" and t["CH-601"]["stay"]["status"] == "en_cours"

    # une maintenance posée à la main n'est jamais écrasée
    assert client.patch(f"/api/accommodations/{other['id']}/status", headers=gerant,
                        json={"status": "maintenance"}).status_code == 200
    t, _ = tiles()
    assert t["CH-602"]["status"] == "maintenance"


def test_invoice_and_report_pdf(client, gerant):
    room = make_room(client, gerant, "CH-701", 20000)
    r = client.post("/api/reservations", headers=gerant, json={
        "accommodation_id": room["id"], "check_in": (TODAY + timedelta(days=1)).isoformat(),
        "check_out": (TODAY + timedelta(days=3)).isoformat(),
        "client": {"first_name": "Pdf", "last_name": "Test", "phone": "+237 600 111 222"},
        "payment": {"amount": 10000, "method": "orange_money"}})
    res_id = r.get_json()["data"]["id"]
    pdf = client.get(f"/api/reservations/{res_id}/invoice", headers=gerant)
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"
    rep = client.get(f"/api/accounting/monthly-report.pdf?year={TODAY.year}&month={TODAY.month}", headers=gerant)
    assert rep.status_code == 200 and rep.data[:4] == b"%PDF"
