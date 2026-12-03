from flask import Blueprint, request
from sqlalchemy import or_

from app.extensions import db
from app.models import Role, User
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import log_activity
from app.utils.responses import ok, paginate
from app.utils.validators import (
    get_json, parse_bool, parse_date, parse_decimal, require, validate_choice, validate_email,
    validate_password,
)

bp = Blueprint("users", __name__, url_prefix="/api/users")

EDITABLE = {
    "first_name": None, "last_name": None, "phone": None, "gender": None, "address": None,
    "id_card_number": None, "hire_date": parse_date, "salary": parse_decimal,
}


def _get_managed(user_id):
    me = current_user()
    user = db.get_or_404(User, user_id)
    if user.id != me.id and not me.can_manage(user.role):
        raise APIError("Vous ne pouvez pas gérer cet utilisateur", 403)
    return user


@bp.get("")
@roles_required(*Role.MANAGERS)
def list_users():
    """Le superadmin voit tout le monde ; l'admin voit les réceptionnistes."""
    me = current_user()
    q = User.query.filter(User.role.in_(Role.CAN_MANAGE[me.role]))
    if role := request.args.get("role"):
        q = q.filter(User.role == role)
    if (active := request.args.get("is_active")) is not None:
        q = q.filter(User.is_active.is_(parse_bool(active)))
    if s := request.args.get("search"):
        like = f"%{s}%"
        q = q.filter(or_(User.first_name.ilike(like), User.last_name.ilike(like),
                         User.email.ilike(like), User.phone.ilike(like)))
    return paginate(q.order_by(User.created_at.desc()))


@bp.post("")
@roles_required(*Role.MANAGERS)
def create_user():
    """Superadmin -> crée admin ou réceptionniste. Admin -> crée réceptionniste."""
    me = current_user()
    data = get_json()
    require(data, "first_name", "last_name", "email", "password", "role")
    validate_choice(data["role"], Role.ALL, "role")
    if not me.can_manage(data["role"]):
        raise APIError(f"Un {me.role} ne peut pas créer un compte {data['role']}", 403)
    email = validate_email(data["email"])
    if User.query.filter_by(email=email).first():
        raise APIError("Cet e-mail est déjà utilisé", 409)
    validate_password(data["password"])
    user = User(email=email, role=data["role"], created_by_id=me.id,
                must_change_password=parse_bool(data.get("must_change_password", True)))
    for f, parser in EDITABLE.items():
        if f in data:
            setattr(user, f, parser(data[f], f) if parser else data[f])
    user.set_password(data["password"])
    db.session.add(user)
    db.session.flush()
    log_activity(me, "create", "user", user.id, f"Création du compte {user.role} {user.full_name}")
    db.session.commit()
    return ok(user.to_dict(), "Utilisateur créé", 201)


@bp.get("/<int:user_id>")
@roles_required(*Role.MANAGERS)
def get_user(user_id):
    return ok(_get_managed(user_id).to_dict())


@bp.put("/<int:user_id>")
@roles_required(*Role.MANAGERS)
def update_user(user_id):
    me = current_user()
    user = _get_managed(user_id)
    data = get_json()
    for f, parser in EDITABLE.items():
        if f in data:
            setattr(user, f, parser(data[f], f) if parser else data[f])
    if "email" in data:
        email = validate_email(data["email"])
        if User.query.filter(User.email == email, User.id != user.id).first():
            raise APIError("Cet e-mail est déjà utilisé", 409)
        user.email = email
    if "role" in data and data["role"] != user.role:
        validate_choice(data["role"], Role.ALL, "role")
        if user.id == me.id or not me.can_manage(data["role"]):
            raise APIError("Changement de rôle non autorisé", 403)
        user.role = data["role"]
    log_activity(me, "update", "user", user.id, f"Modification de {user.full_name}")
    db.session.commit()
    return ok(user.to_dict(), "Utilisateur mis à jour")


@bp.patch("/<int:user_id>/status")
@roles_required(*Role.MANAGERS)
def toggle_status(user_id):
    me = current_user()
    user = _get_managed(user_id)
    if user.id == me.id:
        raise APIError("Vous ne pouvez pas désactiver votre propre compte", 400)
    data = get_json()
    user.is_active = parse_bool(data.get("is_active", not user.is_active))
    log_activity(me, "update", "user", user.id,
                 f"{'Activation' if user.is_active else 'Désactivation'} de {user.full_name}")
    db.session.commit()
    return ok(user.to_dict(), "Compte activé" if user.is_active else "Compte désactivé")


@bp.post("/<int:user_id>/reset-password")
@roles_required(*Role.MANAGERS)
def reset_password(user_id):
    me = current_user()
    user = _get_managed(user_id)
    data = get_json()
    require(data, "new_password")
    validate_password(data["new_password"])
    user.set_password(data["new_password"])
    user.must_change_password = True
    user.locked_until = None
    user.failed_login_attempts = 0
    log_activity(me, "update", "user", user.id, f"Réinitialisation du mot de passe de {user.full_name}")
    db.session.commit()
    return ok(message="Mot de passe réinitialisé")


@bp.delete("/<int:user_id>")
@roles_required(*Role.MANAGERS)
def delete_user(user_id):
    """Suppression logique (désactivation) pour garder l'historique comptable."""
    me = current_user()
    user = _get_managed(user_id)
    if user.id == me.id:
        raise APIError("Vous ne pouvez pas supprimer votre propre compte", 400)
    user.is_active = False
    log_activity(me, "delete", "user", user.id, f"Suppression (désactivation) de {user.full_name}")
    db.session.commit()
    return ok(message="Utilisateur désactivé (l'historique est conservé)")
