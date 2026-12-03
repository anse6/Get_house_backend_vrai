from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func

from app.extensions import db
from app.models import (
    Accommodation, AccommodationStatus, Client, Company, Payment, Reservation,
    ReservationStatus,
)
from app.utils.errors import APIError
from app.utils.helpers import generate_code

TWO = Decimal("0.01")


def money(value):
    return Decimal(value or 0).quantize(TWO, rounding=ROUND_HALF_UP)


def overlapping_query(accommodation_id, check_in, check_out, exclude_id=None):
    q = Reservation.query.filter(
        Reservation.accommodation_id == accommodation_id,
        Reservation.status.in_(ReservationStatus.BLOCKING),
        Reservation.check_in < check_out,
        Reservation.check_out > check_in,
    )
    if exclude_id:
        q = q.filter(Reservation.id != exclude_id)
    return q


def is_available(accommodation, check_in, check_out, exclude_id=None):
    if not accommodation.is_active or accommodation.status in (
            AccommodationStatus.MAINTENANCE, AccommodationStatus.OUT_OF_SERVICE):
        return False
    return overlapping_query(accommodation.id, check_in, check_out, exclude_id).count() == 0


def available_accommodations(check_in, check_out, adults=1, children=0, acc_type=None, online_only=False):
    validate_dates(check_in, check_out, allow_past=online_only is False)
    busy_ids = db.session.query(Reservation.accommodation_id).filter(
        Reservation.status.in_(ReservationStatus.BLOCKING),
        Reservation.check_in < check_out,
        Reservation.check_out > check_in,
    )
    q = Accommodation.query.filter(
        Accommodation.is_active.is_(True),
        Accommodation.status.notin_([AccommodationStatus.MAINTENANCE, AccommodationStatus.OUT_OF_SERVICE]),
        Accommodation.id.notin_(busy_ids),
    )
    if online_only:
        q = q.filter(Accommodation.is_bookable_online.is_(True))
    if acc_type:
        q = q.filter(Accommodation.type == acc_type)
    return q.order_by(Accommodation.price_per_night)


def validate_dates(check_in, check_out, allow_past=True):
    if not check_in or not check_out:
        raise APIError("Les dates d'arrivée et de départ sont obligatoires", 422)
    if check_out <= check_in:
        raise APIError("La date de départ doit être après la date d'arrivée", 422)
    if not allow_past and check_in < date.today():
        raise APIError("La date d'arrivée ne peut pas être dans le passé", 422)


def compute_accommodation_amount(acc, check_in, check_out):
    nights = (check_out - check_in).days
    nightly_total = Decimal(0)
    for i in range(nights):
        d = check_in + timedelta(days=i)
        if acc.weekend_price and d.weekday() in (4, 5):  # nuits de vendredi et samedi
            nightly_total += Decimal(acc.weekend_price)
        else:
            nightly_total += Decimal(acc.price_per_night)
    options = [nightly_total]
    if nights >= 30 and acc.price_per_month:
        options.append(Decimal(acc.price_per_month) * nights / 30)
    if nights >= 7 and acc.price_per_week:
        options.append(Decimal(acc.price_per_week) * nights / 7)
    return nights, money(min(options))  # le tarif long séjour s'applique s'il est plus avantageux


def recalculate(reservation):
    """Recalcule tous les montants d'une réservation."""
    company = Company.get()
    acc = reservation.accommodation or db.session.get(Accommodation, reservation.accommodation_id)
    nights, acc_amount = compute_accommodation_amount(acc, reservation.check_in, reservation.check_out)
    reservation.nights = nights
    reservation.accommodation_amount = acc_amount
    reservation.nightly_rate = money(acc_amount / nights)
    reservation.extra_beds_amount = money(Decimal(acc.extra_bed_price or 0) * (reservation.extra_beds or 0) * nights)
    reservation.charges_amount = money(sum((Decimal(c.total) for c in reservation.charges), Decimal(0)))
    discount = money(reservation.discount_amount)
    taxable = acc_amount + reservation.extra_beds_amount + reservation.charges_amount - discount
    if taxable < 0:
        raise APIError("La remise ne peut pas dépasser le montant du séjour", 422)
    rate = Decimal(company.tax_rate or 0) / 100
    if company.prices_include_tax:
        tax = taxable - taxable / (1 + rate) if rate else Decimal(0)
        total = taxable
    else:
        tax = taxable * rate
        total = taxable + tax
    reservation.tax_amount = money(tax)
    reservation.tourist_tax_amount = money(Decimal(company.tourist_tax_per_night or 0) * (reservation.adults or 1) * nights)
    reservation.total_amount = money(total + reservation.tourist_tax_amount)
    reservation.deposit_required = money(reservation.total_amount * Decimal(company.deposit_percentage or 0) / 100)
    reservation.caution_amount = money(acc.caution_amount)
    refresh_paid(reservation)
    return reservation


def refresh_paid(reservation):
    total = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.reservation_id == reservation.id).scalar() if reservation.id else 0
    reservation.amount_paid = money(total)


def new_reference():
    while True:
        ref = generate_code("RES")
        if not Reservation.query.filter_by(reference=ref).first():
            return ref


def next_invoice_number():
    company = Company.get()
    prefix = f"{company.invoice_prefix or 'FAC'}-{date.today():%Y}-"
    last = (Reservation.query.filter(Reservation.invoice_number.like(f"{prefix}%"))
            .order_by(Reservation.invoice_number.desc()).first())
    seq = int(last.invoice_number.rsplit("-", 1)[-1]) + 1 if last else 1
    return f"{prefix}{seq:05d}"


def find_or_create_client(data):
    """Retrouve un client par téléphone ou e-mail, sinon le crée."""
    phone = (data.get("phone") or "").strip()
    email = (data.get("email") or "").strip().lower() or None
    client = None
    if phone:
        client = Client.query.filter_by(phone=phone).first()
    if not client and email:
        client = Client.query.filter_by(email=email).first()
    if client:
        if client.is_blacklisted:
            raise APIError("Impossible d'effectuer la réservation. Veuillez contacter l'établissement.", 403)
        if email and not client.email:
            client.email = email
        return client
    client = Client(
        first_name=data["first_name"].strip(), last_name=data["last_name"].strip(),
        phone=phone, email=email, nationality=data.get("nationality"),
        country=data.get("country"), city=data.get("city"),
    )
    db.session.add(client)
    db.session.flush()
    return client


# --------------------------------------------------------------------------------------------
# Statut « temps réel » des hébergements
# --------------------------------------------------------------------------------------------
# Le statut stocké n'était modifié que lors d'une action (check-in, check-out, création d'une
# réservation pour le jour même). Une réservation faite à l'avance laissait donc l'hébergement
# « disponible » le jour de l'arrivée. Cette fonction recalcule le statut à partir des séjours.
AUTO_STATUSES = (AccommodationStatus.AVAILABLE, AccommodationStatus.OCCUPIED, AccommodationStatus.RESERVED)
MANUAL_LOCKS = (AccommodationStatus.MAINTENANCE, AccommodationStatus.OUT_OF_SERVICE)


def live_stays(day=None):
    """Séjour en cours (ou attendu aujourd'hui) par hébergement : {accommodation_id: Reservation}."""
    day = day or date.today()
    S = ReservationStatus
    out = {}
    in_house = Reservation.query.filter(Reservation.status == S.CHECKED_IN).order_by(Reservation.check_in).all()
    for r in in_house:
        out[r.accommodation_id] = r
    expected = Reservation.query.filter(
        Reservation.status.in_((S.PENDING, S.CONFIRMED)),
        Reservation.check_in <= day, Reservation.check_out > day,
    ).order_by(Reservation.check_in).all()
    for r in expected:
        out.setdefault(r.accommodation_id, r)
    return out


def expected_status(acc, stay):
    """Statut que devrait afficher l'hébergement compte tenu du séjour du jour."""
    if acc.status in MANUAL_LOCKS:
        return acc.status
    if stay is not None and stay.status == ReservationStatus.CHECKED_IN:
        return AccommodationStatus.OCCUPIED
    if acc.status == AccommodationStatus.CLEANING:  # le ménage reste à faire avant l'arrivée
        return acc.status
    if stay is not None:
        return AccommodationStatus.RESERVED
    return AccommodationStatus.AVAILABLE


def sync_live_statuses(day=None, commit=True):
    """Met à jour le statut stocké des hébergements actifs. Renvoie {accommodation_id: Reservation}."""
    stays = live_stays(day)
    changed = False
    for acc in Accommodation.query.filter(Accommodation.is_active.is_(True)).all():
        new = expected_status(acc, stays.get(acc.id))
        if new != acc.status:
            acc.status = new
            changed = True
    if changed and commit:
        db.session.commit()
    return stays


def live_room(acc, stay):
    """Tuile du tableau de bord : hébergement + séjour en cours / attendu."""
    data = {"id": acc.id, "code": acc.code, "name": acc.name, "type": acc.type, "status": acc.status, "stay": None}
    if stay is not None:
        data["stay"] = {
            "reservation_id": stay.id, "reference": stay.reference, "status": stay.status,
            "client": stay.client.full_name if stay.client else "",
            "check_in": stay.check_in.isoformat(), "check_out": stay.check_out.isoformat(),
        }
    return data
