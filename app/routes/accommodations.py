from datetime import date, timedelta

from flask import Blueprint, request
from sqlalchemy import or_

from app.extensions import db
from app.models import (
    Accommodation, AccommodationImage, AccommodationStatus, AccommodationType, Reservation,
    ReservationStatus, Role,
)
from app.services.reservation_service import (
    available_accommodations, compute_accommodation_amount, is_available, sync_live_statuses,
)
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import delete_upload, log_activity, save_upload
from app.utils.responses import ok, paginate
from app.utils.validators import (
    apply_fields, get_json, parse_bool, parse_date, parse_decimal, parse_int, require,
    validate_choice,
)

bp = Blueprint("accommodations", __name__, url_prefix="/api/accommodations")

_b = lambda v, f: parse_bool(v)
_i0 = lambda v, f: parse_int(v, f, minimum=0)
_txt = None
BOOL_FIELDS = [
    "has_wifi", "has_drinking_water", "has_air_conditioning", "has_fan", "has_tv", "has_canal_plus", "has_minibar",
    "has_fridge", "has_safe", "has_balcony", "has_terrace", "has_hot_water", "has_bathtub",
    "has_kitchen_equipped", "has_washing_machine", "has_parking", "has_generator", "has_desk",
    "is_accessible", "smoking_allowed", "pets_allowed", "extra_bed_available",
    "is_active", "is_bookable_online", "is_featured",
]
SCHEMA = {
    "type": lambda v, f: validate_choice(v, AccommodationType.ALL, f),
    "code": lambda v, f: str(v).strip().upper(), "name": _txt, "category": _txt,
    "short_description": _txt, "description": _txt, "building": _txt, "floor": parse_int,
    "address": _txt, "view": _txt, "surface_m2": lambda v, f: float(v) if v not in (None, "") else None,
    "max_adults": lambda v, f: parse_int(v, f, minimum=1), "max_children": _i0,
    "bedrooms": _i0, "bathrooms": _i0, "living_rooms": _i0, "kitchens": _i0,
    "single_beds": _i0, "double_beds": _i0, "bed_type": _txt, "extra_bed_price": parse_decimal,
    "other_amenities": lambda v, f: v if isinstance(v, list) else [x.strip() for x in str(v).split(",") if x.strip()],
    "price_per_night": parse_decimal, "weekend_price": parse_decimal, "price_per_week": parse_decimal,
    "price_per_month": parse_decimal, "hourly_price": parse_decimal, "caution_amount": parse_decimal,
    "min_nights": lambda v, f: parse_int(v, f, minimum=1), "max_nights": parse_int,
    "status": lambda v, f: validate_choice(v, AccommodationStatus.ALL, f),
    "internal_notes": _txt,
    **{f: _b for f in BOOL_FIELDS},
}


def _filters(q):
    a = request.args
    if t := a.get("type"):
        q = q.filter(Accommodation.type == t)
    if st := a.get("status"):
        q = q.filter(Accommodation.status == st)
    if c := a.get("category"):
        q = q.filter(Accommodation.category == c)
    if (act := a.get("is_active")) is not None:
        q = q.filter(Accommodation.is_active.is_(parse_bool(act)))
    if b := a.get("building"):
        q = q.filter(Accommodation.building == b)
    if (fl := a.get("floor", type=int)) is not None:
        q = q.filter(Accommodation.floor == fl)
    if mn := a.get("min_price", type=float):
        q = q.filter(Accommodation.price_per_night >= mn)
    if mx := a.get("max_price", type=float):
        q = q.filter(Accommodation.price_per_night <= mx)
    for f in BOOL_FIELDS:
        if f.startswith("has_") and a.get(f) is not None:
            q = q.filter(getattr(Accommodation, f).is_(parse_bool(a.get(f))))
    if s := a.get("search"):
        like = f"%{s}%"
        q = q.filter(or_(Accommodation.name.ilike(like), Accommodation.code.ilike(like),
                         Accommodation.description.ilike(like)))
    sort = a.get("sort", "code")
    order = {"price": Accommodation.price_per_night, "-price": Accommodation.price_per_night.desc(),
             "name": Accommodation.name, "code": Accommodation.code,
             "-created": Accommodation.created_at.desc()}.get(sort, Accommodation.code)
    return q.order_by(order)


@bp.get("")
@roles_required()
def list_accommodations():
    sync_live_statuses()
    return paginate(_filters(Accommodation.query))


@bp.get("/options")
@roles_required()
def options():
    """Valeurs possibles pour construire les formulaires du frontend."""
    return ok({
        "types": AccommodationType.ALL,
        "statuses": AccommodationStatus.ALL,
        "suggested_categories": {
            "chambre": ["standard", "confort", "superieure", "deluxe", "suite", "familiale"],
            "studio": ["standard", "confort", "superieur"],
            "appartement": ["T1", "T2", "T3", "T4", "duplex", "villa"],
        },
        "bed_types": ["simple", "double", "queen", "king", "superposes"],
        "boolean_amenities": [f for f in BOOL_FIELDS if f.startswith("has_")],
    })


@bp.post("")
@roles_required(*Role.MANAGERS)
def create_accommodation():
    data = get_json()
    require(data, "type", "code", "name", "price_per_night")
    acc = Accommodation(created_by_id=current_user().id, other_amenities=[])
    apply_fields(acc, data, SCHEMA)
    if Accommodation.query.filter_by(code=acc.code).first():
        raise APIError(f"Le code {acc.code} existe déjà", 409)
    if acc.type == AccommodationType.APARTMENT and "kitchens" not in data:
        acc.kitchens = 1
    db.session.add(acc)
    db.session.flush()
    log_activity(current_user(), "create", "accommodation", acc.id, f"Création {acc.type} {acc.code}")
    db.session.commit()
    return ok(acc.to_dict(), "Hébergement créé", 201)


@bp.get("/<int:acc_id>")
@roles_required()
def get_accommodation(acc_id):
    sync_live_statuses()
    acc = db.get_or_404(Accommodation, acc_id)
    data = acc.to_dict()
    today = date.today()
    current = acc.reservations.filter(Reservation.status == ReservationStatus.CHECKED_IN).first()
    data["current_reservation"] = current.to_dict() if current else None
    data["upcoming_reservations"] = [r.to_dict() for r in acc.reservations.filter(
        Reservation.check_in >= today,
        Reservation.status.in_((ReservationStatus.PENDING, ReservationStatus.CONFIRMED)),
    ).order_by(Reservation.check_in).limit(10)]
    return ok(data)


@bp.put("/<int:acc_id>")
@roles_required(*Role.MANAGERS)
def update_accommodation(acc_id):
    acc = db.get_or_404(Accommodation, acc_id)
    data = get_json()
    apply_fields(acc, data, SCHEMA)
    if Accommodation.query.filter(Accommodation.code == acc.code, Accommodation.id != acc.id).first():
        raise APIError(f"Le code {acc.code} existe déjà", 409)
    log_activity(current_user(), "update", "accommodation", acc.id, f"Modification {acc.code}")
    db.session.commit()
    return ok(acc.to_dict(), "Hébergement mis à jour")


@bp.patch("/<int:acc_id>/status")
@roles_required()
def change_status(acc_id):
    """Réceptionniste et managers : disponible, nettoyage, maintenance..."""
    acc = db.get_or_404(Accommodation, acc_id)
    data = get_json()
    require(data, "status")
    validate_choice(data["status"], AccommodationStatus.ALL, "status")
    if data["status"] == AccommodationStatus.OUT_OF_SERVICE and current_user().role not in Role.MANAGERS:
        raise APIError("Seul un administrateur peut mettre un hébergement hors service", 403)
    old = acc.status
    acc.status = data["status"]
    if data.get("note"):
        acc.internal_notes = ((acc.internal_notes or "") + f"\n[{date.today()}] {data['note']}").strip()
    log_activity(current_user(), "status", "accommodation", acc.id, f"{acc.code} : {old} -> {acc.status}")
    db.session.commit()
    return ok(acc.to_dict(), "Statut mis à jour")


@bp.delete("/<int:acc_id>")
@roles_required(*Role.MANAGERS)
def delete_accommodation(acc_id):
    acc = db.get_or_404(Accommodation, acc_id)
    if acc.reservations.count():
        acc.is_active = False
        msg = "Hébergement désactivé (il possède un historique de réservations)"
    else:
        for img in acc.images:
            delete_upload(img.filename)
        db.session.delete(acc)
        msg = "Hébergement supprimé"
    log_activity(current_user(), "delete", "accommodation", acc_id, f"{msg} : {acc.code}")
    db.session.commit()
    return ok(message=msg)


# ------------------------------------------------------------------ Images
@bp.post("/<int:acc_id>/images")
@roles_required(*Role.MANAGERS)
def upload_images(acc_id):
    acc = db.get_or_404(Accommodation, acc_id)
    files = request.files.getlist("files") or request.files.getlist("file")
    if not files:
        raise APIError("Aucun fichier envoyé (champ 'files')", 422)
    start = len(acc.images)
    for i, file in enumerate(files):
        img = AccommodationImage(filename=save_upload(file, "accommodations"), position=start + i,
                                 caption=request.form.get("caption"),
                                 is_cover=not acc.images and i == 0)
        acc.images.append(img)
    db.session.commit()
    return ok(acc.to_dict()["images"], f"{len(files)} image(s) ajoutée(s)", 201)


@bp.patch("/<int:acc_id>/images/<int:img_id>")
@roles_required(*Role.MANAGERS)
def update_image(acc_id, img_id):
    img = AccommodationImage.query.filter_by(id=img_id, accommodation_id=acc_id).first_or_404()
    data = get_json()
    if parse_bool(data.get("is_cover")):
        for other in img.accommodation.images:
            other.is_cover = False
        img.is_cover = True
    if "caption" in data:
        img.caption = data["caption"]
    if "position" in data:
        img.position = parse_int(data["position"], "position", 0)
    db.session.commit()
    return ok(img.to_dict(), "Image mise à jour")


@bp.delete("/<int:acc_id>/images/<int:img_id>")
@roles_required(*Role.MANAGERS)
def delete_image(acc_id, img_id):
    img = AccommodationImage.query.filter_by(id=img_id, accommodation_id=acc_id).first_or_404()
    delete_upload(img.filename)
    db.session.delete(img)
    db.session.commit()
    return ok(message="Image supprimée")


# ------------------------------------------------------------------ Disponibilités
@bp.get("/availability")
@roles_required()
def availability():
    check_in = parse_date(request.args.get("check_in"), "check_in")
    check_out = parse_date(request.args.get("check_out"), "check_out")
    adults = request.args.get("adults", 1, type=int)
    children = request.args.get("children", 0, type=int)
    q = available_accommodations(check_in, check_out, adults, children, request.args.get("type"))
    out = []
    for acc in q.all():
        nights, amount = compute_accommodation_amount(acc, check_in, check_out)
        d = acc.to_dict()
        d["quote"] = {"nights": nights, "accommodation_amount": float(amount)}
        out.append(d)
    return ok(out, count=len(out))


@bp.get("/<int:acc_id>/calendar")
@roles_required()
def calendar(acc_id):
    """Occupation jour par jour d'un hébergement (par défaut 60 jours)."""
    acc = db.get_or_404(Accommodation, acc_id)
    start = parse_date(request.args.get("start"), "start") or date.today()
    days = min(request.args.get("days", 60, type=int), 366)
    end = start + timedelta(days=days)
    res = acc.reservations.filter(Reservation.status.in_(ReservationStatus.BLOCKING),
                                  Reservation.check_in < end, Reservation.check_out > start).all()
    cal = []
    for i in range(days):
        d = start + timedelta(days=i)
        r = next((r for r in res if r.check_in <= d < r.check_out), None)
        cal.append({"date": d.isoformat(), "available": r is None,
                    "reservation_id": r.id if r else None,
                    "reference": r.reference if r else None,
                    "client_name": r.client.full_name if r else None,
                    "status": r.status if r else None})
    return ok({"accommodation": {"id": acc.id, "code": acc.code, "name": acc.name}, "calendar": cal})


@bp.get("/planning")
@roles_required()
def planning():
    """Vue planning globale (tous les hébergements) sur une période."""
    start = parse_date(request.args.get("start"), "start") or date.today()
    days = min(request.args.get("days", 14, type=int), 62)
    end = start + timedelta(days=days)
    q = Accommodation.query.filter_by(is_active=True)
    if t := request.args.get("type"):
        q = q.filter_by(type=t)
    rows = []
    for acc in q.order_by(Accommodation.code).all():
        res = acc.reservations.filter(Reservation.status.in_(ReservationStatus.BLOCKING),
                                      Reservation.check_in < end, Reservation.check_out > start).all()
        rows.append({"id": acc.id, "code": acc.code, "name": acc.name, "type": acc.type,
                     "status": acc.status,
                     "reservations": [{"id": r.id, "reference": r.reference, "client_name": r.client.full_name,
                                       "check_in": r.check_in.isoformat(), "check_out": r.check_out.isoformat(),
                                       "status": r.status, "payment_status": r.payment_status} for r in res]})
    return ok({"start": start.isoformat(), "end": end.isoformat(), "accommodations": rows})
