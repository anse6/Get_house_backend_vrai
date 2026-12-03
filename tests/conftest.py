import pytest

from app import create_app
from app.cli import seed_categories
from app.extensions import db
from app.models import Role, User
from config import TestConfig


@pytest.fixture
def app(tmp_path):
    class Cfg(TestConfig):
        UPLOAD_FOLDER = str(tmp_path)
    app = create_app(Cfg)
    with app.app_context():
        db.create_all()
        seed_categories()
        owner = User(email="owner@test.cm", first_name="Paul", last_name="Owner", role=Role.SUPERADMIN)
        owner.set_password("Owner1234")
        db.session.add(owner)
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, email, password):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.get_json()
    return {"Authorization": f"Bearer {r.get_json()['data']['access_token']}"}


@pytest.fixture
def owner(client):
    return login(client, "owner@test.cm", "Owner1234")


@pytest.fixture
def gerant(app, client):
    """Gérant (rôle admin) : c'est lui qui gère hébergements, paramètres, finances."""
    u = User(email="gerant@test.cm", first_name="Gina", last_name="Gerant", role=Role.ADMIN)
    u.set_password("Gerant1234")
    db.session.add(u)
    db.session.commit()
    return login(client, "gerant@test.cm", "Gerant1234")
