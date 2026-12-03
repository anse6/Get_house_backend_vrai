from decimal import Decimal

from flask import Blueprint, request
from sqlalchemy import or_

from app.extensions import db
from app.models import Client, Reservation, ReservationStatus, Role
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import delete_upload, log_activity, save_upload
from app.utils.responses import ok, paginate
from app.utils.validators import apply_fields, get_json, parse_bool, parse_date, require, validate_email

bp = Blueprint("clients", __name__, url_prefix="/api/clients")

_t = None
SCHEMA = {
    "first_name": _t, "last_name": _t, "email": lambda v, f: validate_email(v), "phone": _t,
    "phone2": _t, "gender": _t, "date_of_birth": parse_date, "place_of_birth": _t,
    "nationality": _t, "profession": _t, "company_name": _t, "id_type": _t, "id_number": _t,
    "id_issue_date": parse_date, "id_expiry_date": parse_date, "id_issue_place": _t,
    "address": _t, "city": _t, "country": _t, "notes": _t,
    "is_vip": lambda v, f: parse_bool(v),
}


@bp.get("")
@roles_required()
def list_clients():
    q = Client.query
    if s := request.args.get("search"):
        like = f"%{s}%"
        q = q.filter(or_(Client.first_name.ilike(like), Client.last_name.ilike(like),
                         Client.phone.ilike(like), Client.email.ilike(like), Client.id_number.ilike(like)))
    if request.args.get("is_vip") is not None:
        q = q.filter(Client.is_vip.is_(parse_bool(request.args["is_vip"])))
    if request.args.get("is_blacklisted") is not None:
        q = q.filter(Client.is_blacklisted.is_(parse_bool(request.args["is_blacklisted"])))
    return paginate(q.order_by(Client.created_at.desc()))


@bp.post("")
@roles_required()
def create_client():
    data = get_json()
    require(data, "first_name", "last_name", "phone")
    if Client.query.filter_by(phone=data["phone"].strip()).first():
        raise APIError("Un client avec ce numéro de téléphone existe déjà", 409)
    client = Client()
    apply_fields(client, data, SCHEMA)
    db.session.add(client)
    db.session.flush()
    log_activity(current_user(), "create", "client", client.id, f"Nouveau client {client.full_name}")
    db.session.commit()
    return ok(client.to_dict(), "Client enregistré", 201)


@bp.get("/<int:client_id>")
@roles_required()
def get_client(client_id):
    client = db.get_or_404(Client, client_id)
    data = client.to_dict()
    reservations = client.reservations.order_by(Reservation.check_in.desc()).all()
    done = [r for r in reservations if r.status in (ReservationStatus.CHECKED_OUT, ReservationStatus.CHECKED_IN)]
    data["id_document_url"] = f"/uploads/{client.id_document}" if client.id_document else None
    data["reservations"] = [r.to_dict() for r in reservations]
    data["stats"] = {
        "total_reservations": len(reservations),
        "stays": len(done),
        "nights": sum(r.nights for r in done),
        "total_spent": float(sum((Decimal(r.amount_paid) for r in reservations), Decimal(0))),
        "balance_due": float(sum((r.balance for r in done), Decimal(0))),
        "cancellations": sum(1 for r in reservations if r.status == ReservationStatus.CANCELLED),
    }
    return ok(data)


@bp.put("/<int:client_id>")
@roles_required()
def update_client(client_id):
    client = db.get_or_404(Client, client_id)
    data = get_json()
    apply_fields(client, data, SCHEMA)
    if Client.query.filter(Client.phone == client.phone, Client.id != client.id).first():
        raise APIError("Un autre client utilise déjà ce numéro", 409)
    log_activity(current_user(), "update", "client", client.id, f"Modification client {client.full_name}")
    db.session.commit()
    return ok(client.to_dict(), "Client mis à jour")


@bp.post("/<int:client_id>/id-document")
@roles_required()
def upload_id_document(client_id):
    client = db.get_or_404(Client, client_id)
    from flask import current_app
    path = save_upload(request.files.get("file"), "clients", current_app.config["ALLOWED_DOC_EXTENSIONS"])
    delete_upload(client.id_document)
    client.id_document = path
    db.session.commit()
    return ok(client.to_dict(), "Pièce d'identité enregistrée")


@bp.patch("/<int:client_id>/blacklist")
@roles_required(*Role.MANAGERS)
def blacklist(client_id):
    client = db.get_or_404(Client, client_id)
    data = get_json()
    client.is_blacklisted = parse_bool(data.get("is_blacklisted", True))
    client.blacklist_reason = data.get("reason") if client.is_blacklisted else None
    log_activity(current_user(), "update", "client", client.id,
                 f"Liste noire {'ajout' if client.is_blacklisted else 'retrait'} : {client.full_name}")
    db.session.commit()
    return ok(client.to_dict(), "Client mis à jour")


@bp.delete("/<int:client_id>")
@roles_required(*Role.MANAGERS)
def delete_client(client_id):
    client = db.get_or_404(Client, client_id)
    if client.reservations.count():
        raise APIError("Impossible de supprimer un client qui possède des réservations", 409)
    delete_upload(client.id_document)
    db.session.delete(client)
    log_activity(current_user(), "delete", "client", client_id, f"Suppression client {client.full_name}")
    db.session.commit()
    return ok(message="Client supprimé")
