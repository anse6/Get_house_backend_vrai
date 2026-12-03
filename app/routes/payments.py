from datetime import datetime, time, timedelta

from flask import Blueprint, request

from app.extensions import db
from app.models import Payment, PaymentMethod, Role
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import log_activity
from app.utils.responses import ok, paginate
from app.utils.validators import get_json, parse_bool, parse_date, parse_decimal, require

from .reservations import add_payment

bp = Blueprint("payments", __name__, url_prefix="/api/payments")


@bp.get("")
@roles_required()
def list_payments():
    """Les réceptionnistes ne voient que leurs encaissements, les managers voient tout."""
    me = current_user()
    a = request.args
    q = Payment.query
    if me.role not in Role.MANAGERS:
        q = q.filter(Payment.received_by_id == me.id)
    elif uid := a.get("received_by_id", type=int):
        q = q.filter(Payment.received_by_id == uid)
    if m := a.get("method"):
        q = q.filter(Payment.method == m)
    if d := parse_date(a.get("start"), "start"):
        q = q.filter(Payment.paid_at >= datetime.combine(d, time.min))
    if d := parse_date(a.get("end"), "end"):
        q = q.filter(Payment.paid_at < datetime.combine(d + timedelta(days=1), time.min))
    if a.get("is_refund") is not None:
        q = q.filter(Payment.is_refund.is_(parse_bool(a["is_refund"])))
    return paginate(q.order_by(Payment.paid_at.desc()))


@bp.get("/<int:payment_id>")
@roles_required()
def get_payment(payment_id):
    p = db.get_or_404(Payment, payment_id)
    me = current_user()
    if me.role not in Role.MANAGERS and p.received_by_id != me.id:
        raise APIError("Accès refusé", 403)
    return ok(p.to_dict())


@bp.post("/<int:payment_id>/refund")
@roles_required(*Role.MANAGERS)
def refund(payment_id):
    """Remboursement total ou partiel : crée un paiement négatif (traçabilité comptable)."""
    me = current_user()
    p = db.get_or_404(Payment, payment_id)
    if p.is_refund:
        raise APIError("On ne peut pas rembourser un remboursement", 409)
    data = get_json()
    r = p.reservation
    amount = parse_decimal(data.get("amount"), "amount") or p.amount
    already = -sum((x.amount for x in r.payments if x.is_refund), 0)
    if amount <= 0 or amount > r.amount_paid or amount > p.amount:
        raise APIError("Montant de remboursement invalide", 422)
    refund_p = add_payment(r, -amount, data.get("method", p.method), me, data.get("transaction_reference"),
                           data.get("reason") or f"Remboursement de {p.receipt_number}", refund=True)
    log_activity(me, "refund", "payment", refund_p.id,
                 f"Remboursement {amount} sur {r.reference} (déjà remboursé : {already})")
    db.session.commit()
    return ok({"refund": refund_p.to_dict(), "reservation": r.to_dict()}, "Remboursement enregistré", 201)


@bp.delete("/<int:payment_id>")
@roles_required(Role.ADMIN)
def delete_payment(payment_id):
    """Annulation d'une erreur de saisie : réservé au gérant, tracé dans le journal."""
    p = db.get_or_404(Payment, payment_id)
    r = p.reservation
    log_activity(current_user(), "delete", "payment", p.id,
                 f"Suppression paiement {p.receipt_number} ({p.amount}) sur {r.reference}")
    db.session.delete(p)
    db.session.flush()
    from app.services.reservation_service import refresh_paid
    refresh_paid(r)
    db.session.commit()
    return ok(r.to_dict(), "Paiement supprimé")
