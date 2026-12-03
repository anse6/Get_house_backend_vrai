import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from flask import request

from .errors import APIError

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def get_json():
    data = request.get_json(silent=True)
    if data is None:
        # Autorise aussi multipart/form-data
        data = request.form.to_dict() if request.form else {}
    if not isinstance(data, dict):
        raise APIError("Le corps de la requête doit être un objet JSON")
    return data


def require(data, *fields):
    missing = [f for f in fields if data.get(f) in (None, "")]
    if missing:
        raise APIError("Champs obligatoires manquants", 422,
                       {f: "Ce champ est obligatoire" for f in missing})


def parse_date(value, field="date"):
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise APIError(f"Date invalide pour '{field}' (format attendu AAAA-MM-JJ)", 422)


def parse_datetime(value, field="datetime"):
    if value in (None, ""):
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise APIError(f"Date/heure invalide pour '{field}'", 422)
    # Stockage en UTC naïf : heure avec fuseau convertie ; heure sans fuseau = heure locale
    from app.models.base import LOCAL_TZ
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL_TZ)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def parse_decimal(value, field="montant", allow_negative=False):
    if value in (None, ""):
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise APIError(f"Nombre invalide pour '{field}'", 422)
    if not allow_negative and d < 0:
        raise APIError(f"'{field}' ne peut pas être négatif", 422)
    return d


def parse_int(value, field="nombre", minimum=None):
    if value in (None, ""):
        return None
    try:
        i = int(value)
    except (TypeError, ValueError):
        raise APIError(f"Entier invalide pour '{field}'", 422)
    if minimum is not None and i < minimum:
        raise APIError(f"'{field}' doit être supérieur ou égal à {minimum}", 422)
    return i


def parse_bool(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    return str(value).strip().lower() in ("1", "true", "oui", "yes", "on")


def validate_email(email):
    if email and not EMAIL_RE.match(email):
        raise APIError("Adresse e-mail invalide", 422)
    return email.strip().lower() if email else email


def validate_choice(value, choices, field):
    if value is not None and value not in choices:
        raise APIError(f"Valeur invalide pour '{field}'. Valeurs possibles : {', '.join(choices)}", 422)
    return value


def validate_password(password):
    if not password or len(password) < 8:
        raise APIError("Le mot de passe doit contenir au moins 8 caractères", 422)
    if not re.search(r"\d", password) or not re.search(r"[A-Za-z]", password):
        raise APIError("Le mot de passe doit contenir des lettres et des chiffres", 422)


def apply_fields(obj, data, schema):
    """Applique les champs d'un dict à un modèle selon un schéma {champ: parseur}."""
    for field, parser in schema.items():
        if field in data:
            setattr(obj, field, parser(data[field], field) if parser else data[field])
