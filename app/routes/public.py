"""API publique : site web / application client, sans authentification."""
from datetime import date, datetime, timedelta
from decimal import Decimal

from flask import Blueprint, request

from app.extensions import db
from app.models import (
    ContactMessage, ContactStatus, Accommodation, AccommodationType, ActivityLog, Company, Reservation, ReservationCharge, ReservationSource,
    ReservationStatus,
)
from app.models.base import utcnow
from app.services.reservation_service import (
    available_accommodations, compute_accommodation_amount, find_or_create_client, is_available, money,
    new_reference, recalculate, validate_dates,
)
from app.utils.errors import APIError
from app.utils.helpers import log_activity
from app.utils.responses import ok, paginate
from app.utils.validators import get_json, parse_date, parse_int, require, validate_email

from .reservations import check_capacity

bp = Blueprint("public", __name__, url_prefix="/api/public")

PUBLIC_COMPANY_FIELDS = (
    "name", "slogan", "description", "stars", "email", "phone", "phone2", "whatsapp", "website",
    "address", "city", "region", "country", "latitude", "longitude", "facebook", "instagram", "tiktok",
    "currency", "currency_symbol", "check_in_time", "check_out_time", "online_booking_enabled",
    "deposit_percentage", "cancellation_policy", "house_rules", "mobile_money_numbers",
)


# Options payantes proposées sur le site. Les prix font foi côté serveur (le site affiche les mêmes).
# unit : person_night (par personne et par nuit) · night (par nuit) · stay (forfait)
WEB_EXTRAS = {
    "breakfast": ("petit_dejeuner", "Petit-déjeuner (option en ligne)", 5000, "person_night"),
    "shuttle": ("transport", "Navette aéroport (option en ligne)", 15000, "stay"),
    "extraBed": ("lit_supplementaire", "Lit supplémentaire (option en ligne)", 10000, "night"),
    "lateCheckout": ("autre", "Départ tardif (option en ligne)", 10000, "stay"),
}
MODIFY_DEADLINE_HOURS = 48
_EXTRA_BY_DESC = {v[1]: k for k, v in WEB_EXTRAS.items()}


def _apply_web_extras(r, extras):
    """Remplace les options choisies en ligne par des services facturés sur la réservation."""
    for ch in [c for c in r.charges if c.description in _EXTRA_BY_DESC]:
        r.charges.remove(ch)
    persons = (r.adults or 1) + (r.children or 0)
    nights = (r.check_out - r.check_in).days
    for key in dict.fromkeys(extras or []):
        if key not in WEB_EXTRAS:
            raise APIError(f"Option inconnue : {key}", 422)
        category, label, price, unit = WEB_EXTRAS[key]
        qty = persons * nights if unit == "person_night" else nights if unit == "night" else 1
        r.charges.append(ReservationCharge(category=category, description=label, quantity=qty,
                                           unit_price=Decimal(price), total=money(Decimal(price) * qty),
                                           charged_at=utcnow()))


def _public_reservation(r):
    data = r.to_dict(detailed=True, public=True)
    data["extras"] = [_EXTRA_BY_DESC[c.description] for c in r.charges if c.description in _EXTRA_BY_DESC]
    # Historique visible par le client : uniquement les étapes de SA réservation (filtre sur la référence,
    # car SQLite peut réutiliser l'identifiant d'une réservation supprimée), sans détails internes.
    data["history"] = [{"at": a.created_at.isoformat() + "Z", "action": a.action}
                       for a in ActivityLog.query.filter(
                           ActivityLog.entity == "reservation", ActivityLog.entity_id == r.id,
                           ActivityLog.description.contains(r.reference),
                           ActivityLog.action.in_(("create", "update", "confirm", "cancel", "check_in", "check_out", "no_show")))
                       .order_by(ActivityLog.created_at)]
    c = Company.get()
    h, m = (int(x) for x in (c.check_in_time or "14:00").split(":"))
    deadline = datetime.combine(r.check_in, datetime.min.time()).replace(hour=h, minute=m) - timedelta(hours=MODIFY_DEADLINE_HOURS)
    data["modification_deadline"] = deadline.isoformat()
    data["can_modify"] = r.status in (ReservationStatus.PENDING, ReservationStatus.CONFIRMED) and datetime.now() < deadline
    return data


def _public_acc():
    return Accommodation.query.filter_by(is_active=True, is_bookable_online=True)


def _find_reservation(data):
    require(data, "reference")
    contact = (data.get("phone") or data.get("email") or "").strip().lower()
    if not contact:
        raise APIError("Indiquez le téléphone ou l'e-mail utilisé lors de la réservation", 422)
    r = Reservation.query.filter_by(reference=data["reference"].strip().upper()).first()
    if not r or contact not in ((r.client.phone or "").lower(), (r.client.email or "").lower()):
        raise APIError("Réservation introuvable", 404)
    return r


@bp.get("/company")
def company():
    c = Company.get()
    data = {f: c.to_dict()[f] for f in PUBLIC_COMPANY_FIELDS}
    data["logo_url"] = f"/uploads/{c.logo}" if c.logo else None
    data["favicon_url"] = f"/uploads/{c.favicon}" if c.favicon else None
    return ok(data)


@bp.get("/extras")
def extras():
    return ok([{"key": k, "category": v[0], "label": v[1], "price": v[2], "unit": v[3]} for k, v in WEB_EXTRAS.items()])


@bp.get("/accommodations")
def list_accommodations():
    q = _public_acc()
    if t := request.args.get("type"):
        q = q.filter_by(type=t)
    if request.args.get("featured"):
        q = q.filter_by(is_featured=True)
    return paginate(q.order_by(Accommodation.is_featured.desc(), Accommodation.price_per_night),
                    lambda a: a.to_dict(public=True))


@bp.get("/accommodations/<int:acc_id>")
def get_accommodation(acc_id):
    return ok(_public_acc().filter_by(id=acc_id).first_or_404().to_dict(public=True))


@bp.get("/accommodations/<int:acc_id>/availability")
def accommodation_availability(acc_id):
    """Calendrier public d'un hébergement : périodes déjà réservées et périodes libres (aucune donnée client).
    ?days= (défaut 180, max 365). Les dates « end » sont exclusives : jour de départ = jour libre."""
    acc = _public_acc().filter_by(id=acc_id).first_or_404()
    today = date.today()
    days = max(1, min(request.args.get("days", 180, type=int), 365))
    end = today + timedelta(days=days)
    res = (acc.reservations.filter(Reservation.status.in_(ReservationStatus.BLOCKING),
                                   Reservation.check_in < end, Reservation.check_out > today)
           .order_by(Reservation.check_in).all())
    booked = []  # fusion des séjours qui se touchent ou se chevauchent
    for r in res:
        s, e = max(r.check_in, today), min(r.check_out, end)
        if booked and s <= booked[-1][1]:
            booked[-1][1] = max(booked[-1][1], e)
        else:
            booked.append([s, e])
    free, cursor = [], today
    for s, e in booked:
        if s > cursor:
            free.append([cursor, s])
        cursor = max(cursor, e)
    if cursor < end:
        free.append([cursor, end])
    fmt = lambda pairs: [{"start": a.isoformat(), "end": b.isoformat(), "nights": (b - a).days} for a, b in pairs]
    return ok({
        "accommodation_id": acc.id, "from": today.isoformat(), "to": end.isoformat(),
        "min_nights": acc.min_nights or 1,
        "bookable": acc.status not in ("maintenance", "hors_service"),
        "booked": fmt(booked), "free": fmt(free),
    })


@bp.post("/contact")
def send_contact_message():
    """Formulaire de contact du site : le message arrive dans l'espace admin (Messages)."""
    data = get_json()
    require(data, "full_name", "message")
    clean = lambda k, n: " ".join(str(data.get(k) or "").split())[:n] or None
    email = validate_email(clean("email", 120))
    phone = clean("phone", 40)
    if not email and not phone:
        raise APIError("Indiquez un e-mail ou un numéro de téléphone pour qu'on puisse vous répondre", 422)
    text = str(data.get("message") or "").strip()[:4000]
    if len(text) < 5:
        raise APIError("Votre message est trop court", 422)
    ip = request.headers.get("X-Forwarded-For", request.remote_addr)
    # anti-abus simple : 5 messages max par adresse IP sur 10 minutes
    recent = ContactMessage.query.filter(ContactMessage.ip_address == ip,
                                         ContactMessage.created_at > utcnow() - timedelta(minutes=10)).count()
    if recent >= 5:
        raise APIError("Trop de messages envoyés. Réessayez dans quelques minutes ou contactez-nous par WhatsApp.", 429)
    m = ContactMessage(full_name=clean("full_name", 120), email=email, phone=phone, subject=clean("subject", 150),
                       message=text, language=clean("language", 5), ip_address=ip, status=ContactStatus.NEW)
    db.session.add(m)
    db.session.commit()
    return ok({"id": m.id}, "Message envoyé", 201)


@bp.get("/search")
def search():
    """Recherche de disponibilités : ?check_in=&check_out=&adults=&children=&type="""
    check_in = parse_date(request.args.get("check_in"), "check_in")
    check_out = parse_date(request.args.get("check_out"), "check_out")
    validate_dates(check_in, check_out, allow_past=False)
    adults = request.args.get("adults", 1, type=int)
    children = request.args.get("children", 0, type=int)
    acc_type = request.args.get("type")
    if acc_type and acc_type not in AccommodationType.ALL:
        raise APIError("Type invalide", 422)
    results = []
    for acc in available_accommodations(check_in, check_out, adults, children, acc_type, online_only=True):
        nights, amount = compute_accommodation_amount(acc, check_in, check_out)
        if nights < acc.min_nights or (acc.max_nights and nights > acc.max_nights):
            continue
        d = acc.to_dict(public=True)
        d["quote"] = {"nights": nights, "accommodation_amount": float(amount),
                      "average_per_night": round(float(amount) / nights, 2)}
        results.append(d)
    return ok(results, count=len(results))


@bp.post("/quote")
def quote():
    """Devis détaillé avant réservation (taxes, lits supplémentaires...)."""
    data = get_json()
    require(data, "accommodation_id", "check_in", "check_out")
    acc = _public_acc().filter_by(id=parse_int(data["accommodation_id"])).first_or_404()
    check_in, check_out = parse_date(data["check_in"], "check_in"), parse_date(data["check_out"], "check_out")
    validate_dates(check_in, check_out, allow_past=False)
    Company.get()  # garantit que les paramètres existent avant le calcul
    available = is_available(acc, check_in, check_out)
    with db.session.no_autoflush:  # devis uniquement : l'objet n'est jamais ajouté à la session
        r = Reservation(accommodation_id=acc.id, check_in=check_in, check_out=check_out,
                        adults=parse_int(data.get("adults", 1), "adults", 1),
                        children=parse_int(data.get("children", 0), "children", 0),
                        extra_beds=parse_int(data.get("extra_beds", 0), "extra_beds", 0), discount_amount=0)
        _apply_web_extras(r, data.get("extras"))
        recalculate(r)
        r.charges = []
    result = {k: float(getattr(r, k)) for k in (
        "nightly_rate", "accommodation_amount", "extra_beds_amount", "charges_amount", "tax_amount",
        "tourist_tax_amount", "total_amount", "deposit_required", "caution_amount")}
    result["nights"] = r.nights
    result["available"] = available
    return ok(result)


@bp.post("/reservations")
def create_reservation():
    """Réservation en ligne par le client lui-même (sans compte)."""
    company = Company.get()
    if not company.online_booking_enabled:
        raise APIError("La réservation en ligne est momentanément indisponible. Contactez-nous.", 503)
    data = get_json()
    require(data, "accommodation_id", "check_in", "check_out", "first_name", "last_name", "phone")
    validate_email(data.get("email"))
    if data.get("website"):  # champ piège anti-robot (doit rester vide côté formulaire)
        raise APIError("Requête refusée", 400)
    acc = _public_acc().filter_by(id=parse_int(data["accommodation_id"], "accommodation_id")).first_or_404()
    check_in, check_out = parse_date(data["check_in"], "check_in"), parse_date(data["check_out"], "check_out")
    validate_dates(check_in, check_out, allow_past=False)
    adults = parse_int(data.get("adults", 1), "adults", 1)
    children = parse_int(data.get("children", 0), "children", 0)
    check_capacity(acc, adults, children, (check_out - check_in).days)
    if not is_available(acc, check_in, check_out):
        raise APIError("Désolé, cet hébergement vient d'être réservé sur ces dates", 409)
    client = find_or_create_client(data)
    extra_beds = parse_int(data.get("extra_beds", 0), "extra_beds", 0)
    if extra_beds and not acc.extra_bed_available:
        raise APIError("Cet hébergement ne propose pas de lit supplémentaire", 422)
    r = Reservation(
        reference=new_reference(), accommodation=acc, client=client, check_in=check_in, check_out=check_out,
        adults=adults, children=children, extra_beds=extra_beds,
        expected_arrival_time=data.get("expected_arrival_time"), purpose=data.get("purpose"),
        special_requests=data.get("special_requests"), source=ReservationSource.ONLINE,
        status=ReservationStatus.CONFIRMED if company.online_booking_auto_confirm else ReservationStatus.PENDING,
        nightly_rate=0, nights=0, discount_amount=0,
    )
    db.session.add(r)
    db.session.flush()
    _apply_web_extras(r, data.get("extras"))
    db.session.flush()
    recalculate(r)
    log_activity(None, "create", "reservation", r.id, f"Réservation en ligne {r.reference} - {client.full_name}")
    db.session.commit()
    return ok({
        "reservation": _public_reservation(r),
        "payment_instructions": {
            "deposit_required": float(r.deposit_required),
            "mobile_money_numbers": company.mobile_money_numbers,
            "bank_name": company.bank_name, "bank_account": company.bank_account,
        },
    }, f"Réservation enregistrée. Votre référence : {r.reference}. "
       f"{'Elle est confirmée.' if r.status == ReservationStatus.CONFIRMED else 'Elle sera confirmée par la réception.'}",
        201)


@bp.post("/reservations/lookup")
def lookup():
    """Le client consulte sa réservation avec sa référence + téléphone ou e-mail."""
    return ok(_public_reservation(_find_reservation(get_json())))


@bp.post("/reservations/modify")
def modify():
    """Le client modifie sa réservation (dates, hébergement, personnes, options, demandes)
    jusqu'à 48 h avant l'arrivée. La réservation repasse en attente de validation."""
    data = get_json()
    r = _find_reservation(data)
    current = _public_reservation(r)
    if not current["can_modify"]:
        raise APIError("Modification en ligne impossible (délai dépassé ou séjour commencé). Contactez la réception.", 409)
    acc = r.accommodation
    if data.get("accommodation_id"):
        acc = _public_acc().filter_by(id=parse_int(data["accommodation_id"], "accommodation_id")).first_or_404()
    check_in = parse_date(data.get("check_in"), "check_in") or r.check_in
    check_out = parse_date(data.get("check_out"), "check_out") or r.check_out
    validate_dates(check_in, check_out, allow_past=False)
    adults = parse_int(data.get("adults", r.adults), "adults", 1)
    children = parse_int(data.get("children", r.children), "children", 0)
    check_capacity(acc, adults, children, (check_out - check_in).days)
    if not is_available(acc, check_in, check_out, exclude_id=r.id):
        raise APIError("Cet hébergement n'est pas disponible sur ces nouvelles dates", 409)
    before = f"{r.accommodation.code} {r.check_in:%d/%m}→{r.check_out:%d/%m} {r.adults}+{r.children} pers. {float(r.total_amount):,.0f}"
    r.accommodation, r.check_in, r.check_out, r.adults, r.children = acc, check_in, check_out, adults, children
    for f in ("expected_arrival_time", "special_requests"):
        if f in data:
            setattr(r, f, data[f])
    if "extras" in data:
        _apply_web_extras(r, data["extras"])
    db.session.flush()
    recalculate(r)
    if not Company.get().online_booking_auto_confirm:
        r.status = ReservationStatus.PENDING
    after = f"{acc.code} {check_in:%d/%m}→{check_out:%d/%m} {adults}+{children} pers. {float(r.total_amount):,.0f}"
    log_activity(None, "update", "reservation", r.id, f"Modification en ligne {r.reference} : {before} ⇒ {after}")
    db.session.commit()
    return ok(_public_reservation(r), "Votre réservation a été modifiée. La réception va la valider.")


@bp.post("/reservations/cancel")
def cancel():
    data = get_json()
    r = _find_reservation(data)
    if r.status not in (ReservationStatus.PENDING, ReservationStatus.CONFIRMED):
        raise APIError("Cette réservation ne peut plus être annulée en ligne", 409)
    if r.check_in <= date.today():
        raise APIError("Annulation en ligne impossible le jour de l'arrivée. Contactez la réception.", 409)
    r.status = ReservationStatus.CANCELLED
    r.cancelled_at = utcnow()
    r.cancellation_reason = f"Annulée par le client en ligne. {data.get('reason') or ''}".strip()
    log_activity(None, "cancel", "reservation", r.id, f"Annulation en ligne {r.reference}")
    db.session.commit()
    return ok(_public_reservation(r), "Votre réservation a été annulée")
