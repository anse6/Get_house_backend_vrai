"""Messages du formulaire de contact : lecture et suivi par l'équipe (gérant et réception)."""
from flask import Blueprint, request
from sqlalchemy import or_

from app.extensions import db
from app.models import ContactMessage, ContactStatus, Role
from app.models.base import utcnow
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import log_activity
from app.utils.responses import ok, paginate
from app.utils.validators import get_json, validate_choice

bp = Blueprint("contact", __name__, url_prefix="/api/contact-messages")


@bp.get("")
@roles_required()
def list_messages():
    """?status=nouveau|lu|repondu|archive|open (open = non archivés) &search="""
    q = ContactMessage.query
    status = request.args.get("status")
    if status == "open":
        q = q.filter(ContactMessage.status != ContactStatus.ARCHIVED)
    elif status:
        q = q.filter(ContactMessage.status == validate_choice(status, ContactStatus.ALL, "status"))
    if s := (request.args.get("search") or "").strip():
        like = f"%{s}%"
        q = q.filter(or_(ContactMessage.full_name.ilike(like), ContactMessage.email.ilike(like),
                         ContactMessage.phone.ilike(like), ContactMessage.subject.ilike(like),
                         ContactMessage.message.ilike(like)))
    return paginate(q.order_by(ContactMessage.created_at.desc()))


@bp.get("/stats")
@roles_required()
def stats():
    rows = dict(db.session.query(ContactMessage.status, db.func.count()).group_by(ContactMessage.status).all())
    return ok({s: rows.get(s, 0) for s in ContactStatus.ALL} | {"total": sum(rows.values())})


@bp.get("/<int:msg_id>")
@roles_required()
def get_message(msg_id):
    return ok(db.get_or_404(ContactMessage, msg_id).to_dict())


@bp.patch("/<int:msg_id>")
@roles_required(Role.ADMIN, Role.RECEPTIONIST)
def update_message(msg_id):
    """Changer le statut (lu, répondu, archivé...) et/ou les notes internes."""
    m = db.get_or_404(ContactMessage, msg_id)
    data = get_json()
    me = current_user()
    if "status" in data:
        new = validate_choice(data["status"], ContactStatus.ALL, "status")
        if new != m.status:
            m.status = new
            if new in (ContactStatus.REPLIED, ContactStatus.ARCHIVED):
                m.handled_at, m.handled_by_id = utcnow(), me.id
            log_activity(me, "update", "contact", m.id, f"Message de {m.full_name} : {new}")
    if "internal_notes" in data:
        m.internal_notes = (data["internal_notes"] or "")[:2000] or None
    db.session.commit()
    return ok(m.to_dict(), "Message mis à jour")


@bp.delete("/<int:msg_id>")
@roles_required(Role.ADMIN)
def delete_message(msg_id):
    m = db.get_or_404(ContactMessage, msg_id)
    log_activity(current_user(), "delete", "contact", m.id, f"Suppression du message de {m.full_name}")
    db.session.delete(m)
    db.session.commit()
    return ok(None, "Message supprimé")
