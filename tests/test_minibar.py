"""Mini-bar : produits, stock, ventes comptant / sur la chambre, annulation et comptabilité."""
from datetime import date, timedelta

from tests.test_flow import make_room, make_staff


def _product(client, h, **kw):
    body = {"name": "Coca-Cola 33 cl", "category": "boisson", "unit": "canette", "purchase_price": 300,
            "sale_price": 700, "stock_quantity": 10, "alert_threshold": 3, **kw}
    r = client.post("/api/minibar/products", headers=h, json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]


def test_product_crud_and_permissions(client, owner):
    admin, rec = make_staff(client, owner)
    assert client.post("/api/minibar/products", headers=rec, json={"name": "X", "sale_price": 1}).status_code == 403
    assert client.post("/api/minibar/products", headers=owner, json={"name": "X", "sale_price": 1}).status_code == 403
    p = _product(client, admin)
    assert p["stock_quantity"] == 10 and p["unit_margin"] == 400
    r = client.put(f"/api/minibar/products/{p['id']}", headers=admin, json={"sale_price": 800, "stock_quantity": 99})
    assert r.get_json()["data"]["sale_price"] == 800 and r.get_json()["data"]["stock_quantity"] == 10
    d = client.get(f"/api/minibar/products/{p['id']}", headers=rec).get_json()["data"]
    assert d["movements"][0]["kind"] == "stock_initial"
    assert client.delete(f"/api/minibar/products/{p['id']}", headers=admin).get_json()["message"] == "Produit supprimé"


def test_restock_creates_expense_and_loss(client, owner):
    admin, _rec = make_staff(client, owner)
    p = _product(client, admin)
    r = client.post(f"/api/minibar/products/{p['id']}/stock", headers=admin,
                    json={"kind": "approvisionnement", "quantity": 24, "unit_cost": 350, "payment_method": "especes"})
    assert r.status_code == 201
    assert r.get_json()["data"]["product"]["stock_quantity"] == 34
    exp = client.get("/api/expenses", headers=admin).get_json()
    assert exp["total_amount"] == 24 * 350
    r = client.post(f"/api/minibar/products/{p['id']}/stock", headers=admin, json={"kind": "perte", "quantity": 4})
    assert r.get_json()["data"]["product"]["stock_quantity"] == 30


def test_cash_sale_counts_in_revenue_and_cancel(client, owner):
    admin, rec = make_staff(client, owner)
    p = _product(client, admin)
    r = client.post("/api/minibar/sales", headers=rec, json={
        "items": [{"product_id": p["id"], "quantity": 2}, {"product_id": p["id"], "quantity": 1}],
        "mode": "comptant", "payment_method": "especes"})
    assert r.status_code == 201, r.get_json()
    sale = r.get_json()["data"]
    assert sale["total_amount"] == 2100 and sale["margin"] == 1200 and len(sale["items"]) == 1
    assert client.get(f"/api/minibar/products/{p['id']}", headers=rec).get_json()["data"]["stock_quantity"] == 7
    pnl = client.get("/api/accounting/profit-loss", headers=admin).get_json()["data"]
    assert pnl["revenue"]["net_collected"] == 2100
    assert pnl["minibar"]["gross_margin"] == 1200
    daily = client.get("/api/reports/daily", headers=rec).get_json()["data"]
    assert daily["summary"]["cash_collected"] == 2100 and daily["summary"]["minibar_sales"] == 1
    journal = client.get("/api/accounting/journal", headers=admin).get_json()["data"]
    assert journal["total_credit"] == 2100
    # Stock insuffisant
    r = client.post("/api/minibar/sales", headers=rec, json={"items": [{"product_id": p["id"], "quantity": 50}],
                                                            "mode": "comptant", "payment_method": "especes"})
    assert r.status_code == 409
    # Annulation (gérant) : stock rétabli, recette retirée
    assert client.post(f"/api/minibar/sales/{sale['id']}/cancel", headers=rec, json={"reason": "x"}).status_code == 403
    assert client.post(f"/api/minibar/sales/{sale['id']}/cancel", headers=admin, json={"reason": "Erreur"}).status_code == 200
    assert client.get(f"/api/minibar/products/{p['id']}", headers=rec).get_json()["data"]["stock_quantity"] == 10
    assert client.get("/api/accounting/profit-loss", headers=admin).get_json()["data"]["revenue"]["net_collected"] == 0
    # Un produit vendu est archivé, pas supprimé
    assert "archivé" in client.delete(f"/api/minibar/products/{p['id']}", headers=admin).get_json()["message"]


def test_room_sale_added_to_reservation_bill(client, owner):
    admin, rec = make_staff(client, owner)
    room = make_room(client, admin)
    p = _product(client, admin)
    res = client.post("/api/reservations", headers=rec, json={
        "accommodation_id": room["id"], "check_in": date.today().isoformat(),
        "check_out": (date.today() + timedelta(days=1)).isoformat(),
        "client": {"first_name": "Ana", "last_name": "Bella", "phone": "+237 600 000 001"}}).get_json()["data"]
    before = res["total_amount"]
    r = client.post("/api/minibar/sales", headers=rec, json={
        "items": [{"product_id": p["id"], "quantity": 3}], "mode": "chambre", "reservation_id": res["id"]})
    assert r.status_code == 201, r.get_json()
    d = client.get(f"/api/reservations/{res['id']}", headers=rec).get_json()["data"]
    assert d["charges_amount"] == 2100 and d["total_amount"] > before
    # Pas une recette tant que la note n'est pas payée
    assert client.get("/api/accounting/profit-loss", headers=admin).get_json()["data"]["revenue"]["net_collected"] == 0
    # Retirer la ligne de la note annule la vente et remet le stock
    charge_id = d["charges"][0]["id"]
    client.delete(f"/api/reservations/{res['id']}/charges/{charge_id}", headers=admin)
    assert client.get(f"/api/minibar/products/{p['id']}", headers=rec).get_json()["data"]["stock_quantity"] == 10


def test_no_adult_limit(client, owner):
    admin, rec = make_staff(client, owner)
    room = make_room(client, admin)
    r = client.post("/api/reservations", headers=rec, json={
        "accommodation_id": room["id"], "check_in": date.today().isoformat(),
        "check_out": (date.today() + timedelta(days=1)).isoformat(), "adults": 9, "children": 4,
        "client": {"first_name": "Gros", "last_name": "Groupe", "phone": "+237 600 000 002"}})
    assert r.status_code == 201, r.get_json()
