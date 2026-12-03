from flask import Blueprint, request

from app.extensions import db
from app.models import Company, Role
from app.utils.decorators import current_user, roles_required
from app.utils.helpers import delete_upload, log_activity, save_upload
from app.utils.responses import ok
from app.utils.validators import (
    apply_fields, get_json, parse_bool, parse_decimal, parse_int, validate_email,
)

bp = Blueprint("company", __name__, url_prefix="/api/company")

_txt = None
_bool = lambda v, f: parse_bool(v)
_float = lambda v, f: float(v) if v not in (None, "") else None
SCHEMA = {
    "name": _txt, "legal_name": _txt, "slogan": _txt, "description": _txt, "stars": parse_int,
    "tax_id": _txt, "trade_register": _txt, "tax_rate": parse_decimal,
    "tourist_tax_per_night": parse_decimal, "prices_include_tax": _bool,
    "email": lambda v, f: validate_email(v), "phone": _txt, "phone2": _txt, "whatsapp": _txt,
    "website": _txt, "address": _txt, "city": _txt, "region": _txt, "country": _txt,
    "postal_code": _txt, "latitude": _float, "longitude": _float,
    "facebook": _txt, "instagram": _txt, "tiktok": _txt,
    "currency": _txt, "currency_symbol": _txt, "timezone": _txt,
    "check_in_time": _txt, "check_out_time": _txt,
    "online_booking_enabled": _bool, "online_booking_auto_confirm": _bool,
    "deposit_percentage": parse_decimal, "cancellation_policy": _txt, "house_rules": _txt,
    "invoice_prefix": _txt, "invoice_footer": _txt, "bank_name": _txt, "bank_account": _txt,
    "mobile_money_numbers": _txt,
}


def company_dict(c):
    data = c.to_dict()
    data["logo_url"] = f"/uploads/{c.logo}" if c.logo else None
    data["favicon_url"] = f"/uploads/{c.favicon}" if c.favicon else None
    return data


@bp.get("")
@roles_required()
def get_company():
    return ok(company_dict(Company.get()))


@bp.put("")
@roles_required(*Role.MANAGERS)
def update_company():
    company = Company.get()
    apply_fields(company, get_json(), SCHEMA)
    log_activity(current_user(), "update", "company", company.id, "Mise à jour des informations de l'entreprise")
    db.session.commit()
    return ok(company_dict(company), "Informations de l'entreprise enregistrées")


@bp.post("/logo")
@roles_required(*Role.MANAGERS)
def upload_logo():
    return _upload("logo")


@bp.post("/favicon")
@roles_required(*Role.MANAGERS)
def upload_favicon():
    return _upload("favicon")


def _upload(field):
    company = Company.get()
    path = save_upload(request.files.get("file"), "company")
    delete_upload(getattr(company, field))
    setattr(company, field, path)
    log_activity(current_user(), "update", "company", company.id, f"Nouveau {field}")
    db.session.commit()
    return ok(company_dict(company), "Fichier enregistré")
