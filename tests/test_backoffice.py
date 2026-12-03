"""Règles ajoutées pour l'application de gestion : verrouillage, remises, tableau de bord réception."""
from datetime import date, timedelta

from tests.conftest import login
from tests.test_flow import make_room, make_staff


def test_login_lockout_after_5_failures(client, owner):
    for _ in range(5):
        assert client.post("/api/auth/login", json={"email": "owner@test.cm", "password": "faux"}).status_code == 401
    r = client.post("/api/auth/login", json={"email": "owner@test.cm", "password": "Owner1234"})
    assert r.status_code == 423


def test_reset_password_unlocks(client, owner):
    _admin, _rec = make_staff(client, owner)
    for _ in range(5):
        client.post("/api/auth/login", json={"email": "rec@test.cm", "password": "faux"})
    users = client.get("/api/users?role=receptionist", headers=owner).get_json()["data"]
    client.post(f"/api/users/{users[0]['id']}/reset-password", headers=owner, json={"new_password": "Nouveau123"})
    login(client, "rec@test.cm", "Nouveau123")


def test_receptionist_cannot_give_discount(client, owner):
    admin, rec = make_staff(client, owner)
    room = make_room(client, admin)
    body = {"accommodation_id": room["id"], "check_in": date.today().isoformat(),
            "check_out": (date.today() + timedelta(days=1)).isoformat(), "discount_amount": 1000,
            "client": {"first_name": "A", "last_name": "B", "phone": "+237 600 000 000"}}
    assert client.post("/api/reservations", headers=rec, json=body).status_code == 403
    assert client.post("/api/reservations", headers=admin, json=body).status_code == 201


def test_receptionist_dashboard_personal_stats(client, owner):
    _admin, rec = make_staff(client, owner)
    d = client.get("/api/dashboard/receptionist", headers=rec).get_json()["data"]
    assert set(d["my_stats"]) == {"today", "week", "month"}
    assert len(d["my_last_7_days"]) == 7
    assert "accommodations" in d


def _online_booking(client, room_id, **extra):
    ci = date.today() + timedelta(days=10)
    body = {"accommodation_id": room_id, "check_in": ci.isoformat(), "check_out": (ci + timedelta(days=2)).isoformat(),
            "adults": 2, "first_name": "Awa", "last_name": "Diallo", "phone": "+237 690 000 111",
            "email": "awa@exemple.cm", **extra}
    return client.post("/api/public/reservations", json=body)


def test_public_booking_with_extras_modify_and_history(client, gerant):
    room = make_room(client, gerant, price=20000, max_adults=2)
    r = _online_booking(client, room["id"], extras=["breakfast", "shuttle"])
    assert r.status_code == 201, r.get_json()
    res = r.get_json()["data"]["reservation"]
    # 2 nuits x 20 000 + petit-déj 2 pers x 2 nuits x 5 000 + navette 15 000
    assert res["total_amount"] == 40000 + 20000 + 15000
    assert sorted(res["extras"]) == ["breakfast", "shuttle"]
    assert res["can_modify"] is True
    ci = date.fromisoformat(res["check_in"])
    m = client.post("/api/public/reservations/modify", json={
        "reference": res["reference"], "email": "awa@exemple.cm", "check_out": (ci + timedelta(days=3)).isoformat(),
        "extras": ["breakfast"]})
    assert m.status_code == 200, m.get_json()
    d = m.get_json()["data"]
    assert d["total_amount"] == 60000 + 30000 and d["extras"] == ["breakfast"]
    assert d["status"] == "en_attente" and len(d["history"]) == 2
    # Un tiers ne peut pas modifier sans le bon contact
    assert client.post("/api/public/reservations/modify", json={"reference": res["reference"], "email": "x@y.cm"}).status_code == 404


def test_public_quote_with_extras(client, gerant):
    room = make_room(client, gerant, price=20000, max_adults=2)
    ci = date.today() + timedelta(days=5)
    q = client.post("/api/public/quote", json={"accommodation_id": room["id"], "check_in": ci.isoformat(),
                                               "check_out": (ci + timedelta(days=1)).isoformat(), "adults": 2,
                                               "extras": ["lateCheckout"]}).get_json()["data"]
    assert q["total_amount"] == 30000 and q["available"] is True
