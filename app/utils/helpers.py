import os
import secrets
import uuid
from datetime import date, datetime

from flask import current_app, request
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models import ActivityLog
from .errors import APIError


def generate_code(prefix, length=6):
    return f"{prefix}-{datetime.now():%y%m}-{secrets.token_hex(length // 2).upper()}"


def save_upload(file, subfolder, allowed=None):
    if not file or not file.filename:
        raise APIError("Aucun fichier envoyé", 422)
    allowed = allowed or current_app.config["ALLOWED_IMAGE_EXTENSIONS"]
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in allowed:
        raise APIError(f"Extension non autorisée. Autorisées : {', '.join(sorted(allowed))}", 422)
    folder = os.path.join(current_app.config["UPLOAD_FOLDER"], subfolder)
    os.makedirs(folder, exist_ok=True)
    name = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
    file.save(os.path.join(folder, name))
    return f"{subfolder}/{name}"


def delete_upload(relative_path):
    if not relative_path:
        return
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], relative_path)
    if os.path.isfile(path):
        os.remove(path)


def log_activity(user, action, entity, entity_id=None, description=None, commit=False):
    db.session.add(ActivityLog(
        user_id=user.id if user else None,
        action=action, entity=entity, entity_id=entity_id,
        description=(description or "")[:500],
        ip_address=request.headers.get("X-Forwarded-For", request.remote_addr) if request else None,
    ))
    if commit:
        db.session.commit()


def month_bounds(year, month):
    start = date(year, month, 1)
    end = date(year + (month == 12), (month % 12) + 1, 1)
    return start, end  # end exclusif


def period_from_request():
    """Lit ?start=&end= ou ?year=&month= ; par défaut le mois en cours. Fin exclusive."""
    from .validators import parse_date
    from datetime import timedelta
    args = request.args
    if args.get("start") or args.get("end"):
        start = parse_date(args.get("start"), "start") or date.today().replace(day=1)
        end = parse_date(args.get("end"), "end") or date.today()
        if end < start:
            raise APIError("La date de fin doit être après la date de début", 422)
        return start, end + timedelta(days=1)
    today = date.today()
    year = args.get("year", today.year, type=int)
    month = args.get("month", type=int)
    if month:
        if not 1 <= month <= 12:
            raise APIError("Mois invalide (1-12)", 422)
        return month_bounds(year, month)
    if args.get("year"):
        return date(year, 1, 1), date(year + 1, 1, 1)
    return month_bounds(today.year, today.month)
