from functools import wraps

from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request

from app.extensions import db
from app.models import User
from .errors import APIError


def current_user():
    identity = get_jwt_identity()
    return db.session.get(User, int(identity)) if identity else None


def roles_required(*roles):
    """Vérifie le JWT et le rôle. Sans argument : tout utilisateur connecté."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            verify_jwt_in_request()
            user = current_user()
            if not user or not user.is_active:
                raise APIError("Compte introuvable ou désactivé", 401)
            if roles and user.role not in roles:
                raise APIError("Accès refusé : permissions insuffisantes", 403)
            return fn(*args, **kwargs)

        return wrapper

    return decorator
