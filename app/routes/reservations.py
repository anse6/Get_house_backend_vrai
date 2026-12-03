from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, request, send_file
from sqlalchemy import or_

from app.extensions import db
from app.models import (
    Accommodation, AccommodationStatus, Client, Payment, PaymentMethod, Reservation,
    ReservationCharge, ReservationSource, ReservationStatus, Role,
)
from app.models.base import utcnow
from app.services import pdf_service
from app.services.reservation_service import (
    find_or_create_client, is_available, money, new_reference, next_invoice_number, recalculate,
    refresh_paid, validate_dates,
)
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import generate_code, log_activity
from app.utils.responses import ok, paginate
from app.utils.validators import (
    get_json, parse_bool, parse_date, parse_datetime, parse_decimal, parse_int, require,
    validate_choice,
)

bp = Blueprint("reservations", __name__, url_prefix="/api/reservations")

S = ReservationStatus


def _get(res_id):
    return db.get_or_404(Reservation, res_id)


def check_capacity(acc, adults, children, nights):
    # Pas de limite sur le nombre d'adultes / d'enfants (décision de la direction) : seule la durée est contrôlée.
    if nights < acc.min_nights:
        raise APIError(f"Séjour minimum : {acc.min_nights} nuit(s)", 422)
    if acc.max_nights and nights > acc.max_nights:
        raise APIError(f"Séjour maximum : {acc.max_nights} nuit(s)", 422)


def add_payment(reservation, amount, method, user, reference=None, notes=None, paid_at=None, refund=False):
    validate_choice(method, PaymentMethod.ALL, "method")
    p = Payment(receipt_number=generate_code("REC"), reservation=reservation, amount=money(amount),
                method=method, transaction_reference=reference, notes=notes, is_refund=refund,
                paid_at=paid_at or utcnow(), received_by_id=user.id if user else None)
    db.session.add(p)
    db.session.flush()
    refresh_paid(reservation)
    return p


@bp.get("")
@roles_required()
def list_reservations():
    a = request.args
    q = Reservation.query.join(Client).join(Accommodation)
    if st := a.get("status"):
        q = q.filter(Reservation.status.in_(st.split(",")))
    if src := a.get("source"):
        q = q.filter(Reservation.source == src)
    if acc := a.get("accommodation_id", type=int):
        q = q.filter(Reservation.accommodation_id == acc)
    if cl := a.get("client_id", type=int):
        q = q.filter(Reservation.client_id == cl)
    if t := a.get("type"):
        q = q.filter(Accommodation.type == t)
    if d := parse_date(a.get("check_in_from"), "check_in_from"):
        q = q.filter(Reservation.check_in >= d)
    if d := parse_date(a.get("check_in_to"), "check_in_to"):
        q = q.filter(Reservation.check_in <= d)
    if d := parse_date(a.get("date"), "date"):  # réservations présentes à cette date
        q = q.filter(Reservation.check_in <= d, Reservation.check_out > d)
    if a.get("mine") and parse_bool(a.get("mine")):
        q = q.filter(Reservation.created_by_id == current_user().id)
    if ps := a.get("payment_status"):
        if ps == "paye":
            q = q.filter(Reservation.amount_paid >= Reservation.total_amount)
        elif ps == "impaye":
            q = q.filter(Reservation.amount_paid <= 0)
        elif ps == "partiel":
            q = q.filter(Reservation.amount_paid > 0, Reservation.amount_paid < Reservation.total_amount)
    if s := a.get("search"):
        like = f"%{s}%"
        q = q.filter(or_(Reservation.reference.ilike(like), Client.first_name.ilike(like),
                         Client.last_name.ilike(like), Client.phone.ilike(like),
                         Accommodation.code.ilike(like)))
    order = {"check_in": Reservation.check_in, "-check_in": Reservation.check_in.desc(),
             "-created": Reservation.created_at.desc()}.get(a.get("sort", "-created"),
                                                             Reservation.created_at.desc())
    return paginate(q.order_by(order))


@bp.get("/options")
@roles_required()
def options():
    return ok({"statuses": S.ALL, "sources": ReservationSource.ALL, "payment_methods": PaymentMethod.ALL,
               "charge_categories": ["restaurant", "bar", "minibar", "blanchisserie", "transport",
                                     "petit_dejeuner", "lit_supplementaire", "degats", "autre"]})


@bp.post("")
@roles_required()
def create_reservation():
    user = current_user()
    data = get_json()
    require(data, "accommodation_id", "check_in", "check_out")
    acc = db.get_or_404(Accommodation, parse_int(data["accommodation_id"], "accommodation_id"))
    check_in = parse_date(data["check_in"], "check_in")
    check_out = parse_date(data["check_out"], "check_out")
    validate_dates(check_in, check_out)
    adults = parse_int(data.get("adults", 1), "adults", 1)
    children = parse_int(data.get("children", 0), "children", 0)
    check_capacity(acc, adults, children, (check_out - check_in).days)
    if not is_available(acc, check_in, check_out):
        raise APIError(f"{acc.code} n'est pas disponible sur ces dates", 409)

    if data.get("client_id"):
        client = db.get_or_404(Client, parse_int(data["client_id"], "client_id"))
        if client.is_blacklisted:
            raise APIError(f"Client sur liste noire : {client.blacklist_reason or ''}", 403)
    else:
        cdata = data.get("client") or {}
        require(cdata, "first_name", "last_name", "phone")
        client = find_or_create_client(cdata)

    if (parse_decimal(data.get("discount_amount"), "discount_amount") or 0) > 0 and user.role not in Role.MANAGERS:
        raise APIError("Seul un responsable peut accorder une remise", 403)
    status = validate_choice(data.get("status", S.CONFIRMED), (S.PENDING, S.CONFIRMED), "status")
    r = Reservation(
        reference=new_reference(), accommodation=acc, client=client,
        check_in=check_in, check_out=check_out, adults=adults, children=children,
        extra_beds=parse_int(data.get("extra_beds", 0), "extra_beds", 0),
        expected_arrival_time=data.get("expected_arrival_time"), purpose=data.get("purpose"),
        status=status,
        source=validate_choice(data.get("source", ReservationSource.WALK_IN), ReservationSource.ALL, "source"),
        discount_amount=parse_decimal(data.get("discount_amount", 0), "discount_amount") or 0,
        discount_reason=data.get("discount_reason"), special_requests=data.get("special_requests"),
        internal_notes=data.get("internal_notes"), created_by_id=user.id, nightly_rate=0, nights=0,
    )
    if r.extra_beds and not acc.extra_bed_available:
        raise APIError("Cet hébergement ne propose pas de lit supplémentaire", 422)
    db.session.add(r)
    db.session.flush()
    recalculate(r)
    created_payment = None
    if pay := data.get("payment"):
        # full=True : paiement de la totalité (montant calculé par le serveur, taxes comprises)
        amount = r.balance if parse_bool(pay.get("full")) else parse_decimal(pay.get("amount"), "payment.amount")
        if amount:
            if amount > r.total_amount:
                raise APIError("Le paiement dépasse le montant total", 422)
            created_payment = add_payment(r, amount, pay.get("method", PaymentMethod.CASH), user,
                                          pay.get("transaction_reference"))
    if check_in == date.today() and acc.status == AccommodationStatus.AVAILABLE:
        acc.status = AccommodationStatus.RESERVED
    log_activity(user, "create", "reservation", r.id, f"Réservation {r.reference} - {client.full_name} - {acc.code}")
    db.session.commit()
    return ok({**r.to_dict(detailed=True), "new_payment_id": created_payment.id if created_payment else None},
              "Réservation créée", 201)


@bp.get("/<int:res_id>")
@roles_required()
def get_reservation(res_id):
    return ok(_get(res_id).to_dict(detailed=True))


@bp.get("/by-reference/<string:reference>")
@roles_required()
def by_reference(reference):
    r = Reservation.query.filter_by(reference=reference.upper()).first_or_404()
    return ok(r.to_dict(detailed=True))


@bp.put("/<int:res_id>")
@roles_required()
def update_reservation(res_id):
    """Modifier dates, hébergement, personnes, remise... (changement d'hébergement = délogement)."""
    user = current_user()
    r = _get(res_id)
    if r.status in (S.CHECKED_OUT, S.CANCELLED, S.NO_SHOW):
        raise APIError("Cette réservation est clôturée et ne peut plus être modifiée", 409)
    data = get_json()
    new_acc = db.get_or_404(Accommodation, int(data["accommodation_id"])) if data.get("accommodation_id") else r.accommodation
    check_in = parse_date(data.get("check_in"), "check_in") or r.check_in
    check_out = parse_date(data.get("check_out"), "check_out") or r.check_out
    if r.status == S.CHECKED_IN and check_in != r.check_in:
        raise APIError("Impossible de changer la date d'arrivée d'un client déjà arrivé", 409)
    validate_dates(check_in, check_out)
    adults = parse_int(data.get("adults", r.adults), "adults", 1)
    children = parse_int(data.get("children", r.children), "children", 0)
    check_capacity(new_acc, adults, children, (check_out - check_in).days)
    if not is_available(new_acc, check_in, check_out, exclude_id=r.id):
        raise APIError(f"{new_acc.code} n'est pas disponible sur ces dates", 409)
    if new_acc.id != r.accommodation_id and r.status == S.CHECKED_IN:
        r.accommodation.status = AccommodationStatus.CLEANING
        new_acc.status = AccommodationStatus.OCCUPIED
    r.accommodation, r.check_in, r.check_out = new_acc, check_in, check_out
    r.adults, r.children = adults, children
    for f in ("expected_arrival_time", "purpose", "special_requests", "internal_notes", "discount_reason"):
        if f in data:
            setattr(r, f, data[f])
    if "extra_beds" in data:
        r.extra_beds = parse_int(data["extra_beds"], "extra_beds", 0)
    if "discount_amount" in data:
        if user.role not in Role.MANAGERS and parse_decimal(data["discount_amount"]) > r.discount_amount:
            raise APIError("Seul un administrateur peut augmenter une remise", 403)
        r.discount_amount = parse_decimal(data["discount_amount"], "discount_amount") or 0
    if "source" in data:
        r.source = validate_choice(data["source"], ReservationSource.ALL, "source")
    recalculate(r)
    log_activity(user, "update", "reservation", r.id, f"Modification {r.reference}")
    db.session.commit()
    return ok(r.to_dict(detailed=True), "Réservation mise à jour")


# ------------------------------------------------------------------ Cycle de vie
@bp.post("/<int:res_id>/confirm")
@roles_required()
def confirm(res_id):
    """Confirmation à la réception, avec encaissement optionnel (paiement total ou avance)."""
    user = current_user()
    r = _get(res_id)
    if r.status != S.PENDING:
        raise APIError("Seule une réservation en attente peut être confirmée", 409)
    data = get_json()
    payment = None
    if pay := data.get("payment"):
        amount = r.balance if parse_bool(pay.get("full")) else parse_decimal(pay.get("amount"), "payment.amount")
        if amount:
            if amount > r.balance:
                raise APIError("Le paiement dépasse le solde restant", 422)
            payment = add_payment(r, amount, pay.get("method", PaymentMethod.CASH), user,
                                  pay.get("transaction_reference"))
    r.status = S.CONFIRMED
    log_activity(user, "confirm", "reservation", r.id, f"Confirmation {r.reference}"
                 + (f" - encaissement {payment.receipt_number} : {payment.amount}" if payment else ""))
    db.session.commit()
    return ok({**r.to_dict(detailed=True), "new_payment_id": payment.id if payment else None},
              "Réservation confirmée")


@bp.post("/<int:res_id>/check-in")
@roles_required()
def check_in(res_id):
    user = current_user()
    r = _get(res_id)
    if r.status not in (S.PENDING, S.CONFIRMED):
        raise APIError("Check-in impossible pour cette réservation", 409)
    if r.check_in > date.today():
        raise APIError("Le check-in ne peut pas être fait avant la date d'arrivée prévue "
                       "(modifiez d'abord les dates)", 409)
    if r.accommodation.status in (AccommodationStatus.OCCUPIED, AccommodationStatus.MAINTENANCE,
                                  AccommodationStatus.OUT_OF_SERVICE):
        raise APIError(f"L'hébergement est actuellement « {r.accommodation.status} »", 409)
    data = get_json()
    # Complément de la fiche de police au moment de l'arrivée
    for f in ("id_type", "id_number", "id_issue_place", "nationality", "profession", "address"):
        if data.get(f):
            setattr(r.client, f, data[f])
    for f in ("id_issue_date", "id_expiry_date", "date_of_birth"):
        if data.get(f):
            setattr(r.client, f, parse_date(data[f], f))
    if pay := data.get("payment"):
        if amount := parse_decimal(pay.get("amount"), "payment.amount"):
            if amount > r.balance:
                raise APIError("Le paiement dépasse le solde restant", 422)
            add_payment(r, amount, pay.get("method", PaymentMethod.CASH), user, pay.get("transaction_reference"))
    r.status = S.CHECKED_IN
    r.actual_check_in_at = utcnow()
    r.checked_in_by_id = user.id
    r.accommodation.status = AccommodationStatus.OCCUPIED
    log_activity(user, "check_in", "reservation", r.id, f"Arrivée {r.reference} - {r.client.full_name}")
    db.session.commit()
    return ok(r.to_dict(detailed=True), "Check-in effectué")


@bp.post("/<int:res_id>/check-out")
@roles_required()
def check_out(res_id):
    user = current_user()
    r = _get(res_id)
    if r.status != S.CHECKED_IN:
        raise APIError("Le client n'est pas en séjour", 409)
    data = get_json()
    if pay := data.get("payment"):
        if amount := parse_decimal(pay.get("amount"), "payment.amount"):
            if amount > r.balance:
                raise APIError("Le paiement dépasse le solde restant", 422)
            add_payment(r, amount, pay.get("method", PaymentMethod.CASH), user, pay.get("transaction_reference"))
    if r.balance > 0 and not (parse_bool(data.get("force")) and user.role in Role.MANAGERS):
        raise APIError(f"Solde impayé de {float(r.balance):,.0f}. Encaissez le solde ou demandez à un "
                       f"administrateur de forcer le départ.", 409, {"balance": float(r.balance)})
    today = date.today()
    if today < r.check_out and parse_bool(data.get("early_departure_recalculate")):
        r.check_out = max(today, r.check_in + timedelta(days=1))
        recalculate(r)
    r.status = S.CHECKED_OUT
    r.actual_check_out_at = utcnow()
    r.checked_out_by_id = user.id
    r.caution_returned = parse_bool(data.get("caution_returned", r.caution_returned))
    r.accommodation.status = AccommodationStatus.CLEANING
    if not r.invoice_number:
        r.invoice_number = next_invoice_number()
    log_activity(user, "check_out", "reservation", r.id, f"Départ {r.reference} - {r.client.full_name}")
    db.session.commit()
    return ok(r.to_dict(detailed=True), "Check-out effectué")


@bp.post("/<int:res_id>/cancel")
@roles_required()
def cancel(res_id):
    user = current_user()
    r = _get(res_id)
    if r.status not in (S.PENDING, S.CONFIRMED):
        raise APIError("Seule une réservation en attente ou confirmée peut être annulée", 409)
    data = get_json()
    r.status = S.CANCELLED
    r.cancellation_reason = data.get("reason")
    r.cancelled_at = utcnow()
    if r.accommodation.status == AccommodationStatus.RESERVED:
        r.accommodation.status = AccommodationStatus.AVAILABLE
    log_activity(user, "cancel", "reservation", r.id, f"Annulation {r.reference} : {r.cancellation_reason or ''}")
    db.session.commit()
    msg = "Réservation annulée"
    if r.amount_paid > 0:
        msg += f". Attention : {float(r.amount_paid):,.0f} déjà encaissé (remboursement possible par un admin)"
    return ok(r.to_dict(), msg)


@bp.post("/<int:res_id>/no-show")
@roles_required()
def no_show(res_id):
    r = _get(res_id)
    if r.status not in (S.PENDING, S.CONFIRMED) or r.check_in > date.today():
        raise APIError("No-show possible uniquement après la date d'arrivée prévue", 409)
    r.status = S.NO_SHOW
    if r.accommodation.status == AccommodationStatus.RESERVED:
        r.accommodation.status = AccommodationStatus.AVAILABLE
    log_activity(current_user(), "no_show", "reservation", r.id, f"No-show {r.reference}")
    db.session.commit()
    return ok(r.to_dict(), "Réservation marquée comme no-show")


@bp.delete("/<int:res_id>")
@roles_required(*Role.MANAGERS)
def delete_reservation(res_id):
    r = _get(res_id)
    if r.payments:
        raise APIError("Impossible de supprimer une réservation avec des paiements. Annulez-la plutôt.", 409)
    log_activity(current_user(), "delete", "reservation", r.id, f"Suppression {r.reference}")
    db.session.delete(r)
    db.session.commit()
    return ok(message="Réservation supprimée")


# ------------------------------------------------------------------ Services annexes
@bp.post("/<int:res_id>/charges")
@roles_required()
def add_charge(res_id):
    r = _get(res_id)
    if r.status in (S.CHECKED_OUT, S.CANCELLED, S.NO_SHOW):
        raise APIError("Réservation clôturée", 409)
    data = get_json()
    require(data, "category", "description", "unit_price")
    qty = parse_int(data.get("quantity", 1), "quantity", 1)
    price = parse_decimal(data["unit_price"], "unit_price")
    ch = ReservationCharge(category=data["category"], description=data["description"], quantity=qty,
                           unit_price=price, total=money(price * qty),
                           charged_at=parse_datetime(data.get("charged_at")) or utcnow(),
                           created_by_id=current_user().id)
    r.charges.append(ch)
    db.session.flush()
    recalculate(r)
    log_activity(current_user(), "create", "charge", ch.id, f"{r.reference} : {ch.description} ({ch.total})")
    db.session.commit()
    return ok(r.to_dict(detailed=True), "Service ajouté", 201)


@bp.delete("/<int:res_id>/charges/<int:charge_id>")
@roles_required(*Role.MANAGERS)
def delete_charge(res_id, charge_id):
    r = _get(res_id)
    ch = ReservationCharge.query.filter_by(id=charge_id, reservation_id=r.id).first_or_404()
    from app.models import MinibarSale, MinibarSaleStatus
    from .minibar import cancel_sale
    sale = MinibarSale.query.filter_by(charge_id=ch.id, status=MinibarSaleStatus.VALID).first()
    if sale:
        cancel_sale(sale, current_user(), "Ligne retirée de la note de la réservation", from_charge=True)
    r.charges.remove(ch)
    db.session.flush()
    recalculate(r)
    log_activity(current_user(), "delete", "charge", charge_id, f"{r.reference} : {ch.description}")
    db.session.commit()
    return ok(r.to_dict(detailed=True), "Service supprimé")


# ------------------------------------------------------------------ Paiements
@bp.post("/<int:res_id>/payments")
@roles_required()
def pay(res_id):
    user = current_user()
    r = _get(res_id)
    if r.status in (S.CANCELLED, S.NO_SHOW):
        raise APIError("Réservation annulée : paiement impossible", 409)
    data = get_json()
    require(data, "amount", "method")
    amount = parse_decimal(data["amount"], "amount")
    if amount <= 0:
        raise APIError("Le montant doit être positif", 422)
    if amount > r.balance:
        raise APIError(f"Le montant dépasse le solde restant ({float(r.balance):,.0f})", 422)
    p = add_payment(r, amount, data["method"], user, data.get("transaction_reference"), data.get("notes"),
                    parse_datetime(data.get("paid_at")) if user.role in Role.MANAGERS else None)
    if r.status == S.PENDING and r.amount_paid >= r.deposit_required:
        r.status = S.CONFIRMED
    log_activity(user, "payment", "reservation", r.id, f"Paiement {p.receipt_number} : {p.amount} ({p.method})")
    db.session.commit()
    return ok({"payment": p.to_dict(), "reservation": r.to_dict()}, "Paiement enregistré", 201)


@bp.get("/<int:res_id>/invoice")
@roles_required()
def invoice(res_id):
    r = _get(res_id)
    if not r.invoice_number:
        r.invoice_number = next_invoice_number()
        db.session.commit()
    return send_file(pdf_service.invoice_pdf(r), mimetype="application/pdf",
                     download_name=f"facture_{r.invoice_number}.pdf",
                     as_attachment=parse_bool(request.args.get("download", "false")))
