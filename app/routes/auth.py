from datetime import timedelta

from flask import Blueprint, request
from flask_jwt_extended import (
    create_access_token, create_refresh_token, get_jwt, get_jwt_identity, jwt_required,
)

from app.extensions import db
from app.models import TokenBlocklist, User
from app.models.base import utcnow
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import delete_upload, log_activity, save_upload
from app.utils.responses import ok
from app.utils.validators import get_json, parse_date, require, validate_email, validate_password

bp = Blueprint("auth", __name__, url_prefix="/api/auth")

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
SELF_EDITABLE = ("first_name", "last_name", "phone", "gender", "address")


@bp.post("/login")
def login():
    data = get_json()
    require(data, "email", "password")
    user = User.query.filter_by(email=data["email"].strip().lower()).first()
    now = utcnow()
    if user and user.locked_until and user.locked_until > now:
        minutes = max(int((user.locked_until - now).total_seconds() // 60) + 1, 1)
        raise APIError(f"Compte temporairement verrouillé après plusieurs échecs. Réessayez dans {minutes} min.", 423)
    if not user or not user.check_password(data["password"]):
        if user:
            user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
            if user.failed_login_attempts >= MAX_FAILED_LOGINS:
                user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                user.failed_login_attempts = 0
                log_activity(user, "lock", "user", user.id, "Compte verrouillé (échecs de connexion)")
            db.session.commit()
        raise APIError("E-mail ou mot de passe incorrect", 401)
    if not user.is_active:
        raise APIError("Votre compte est désactivé. Contactez l'administrateur.", 403)
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    claims = {"role": user.role}
    log_activity(user, "login", "user", user.id, "Connexion")
    db.session.commit()
    return ok({
        "access_token": create_access_token(identity=str(user.id), additional_claims=claims),
        "refresh_token": create_refresh_token(identity=str(user.id), additional_claims=claims),
        "user": user.to_dict(),
    }, "Connexion réussie")


@bp.post("/request")
def access_request():
    """Demande publique de mot de passe oublié (la création de compte publique est désactivée).
    Aucun e-mail n'est envoyé : la demande est inscrite au journal pour l'administrateur,
    qui réinitialise le mot de passe ou crée le compte depuis « Utilisateurs »."""
    data = get_json()
    kind = data.get("type")
    if kind != "password_reset":  # pas de demande de compte publique : seul l'administrateur crée les comptes
        raise APIError("Type de demande invalide", 422)
    require(data, "email")
    email = validate_email(str(data["email"])[:120])
    user = User.query.filter_by(email=email).first()
    log_activity(user, kind, "user", user.id if user else None,
                 f"Mot de passe oublié : {email}" + ("" if user else " (aucun compte)"))
    db.session.commit()
    # Même réponse que le compte existe ou non (pas de fuite d'information)
    return ok(None, "Demande transmise à l'administrateur")


@bp.post("/refresh")
@jwt_required(refresh=True)
def refresh():
    user = db.session.get(User, int(get_jwt_identity()))
    if not user or not user.is_active:
        raise APIError("Compte introuvable ou désactivé", 401)
    return ok({"access_token": create_access_token(identity=str(user.id),
                                                   additional_claims={"role": user.role})})


@bp.post("/logout")
@jwt_required(verify_type=False)
def logout():
    db.session.add(TokenBlocklist(jti=get_jwt()["jti"]))
    db.session.commit()
    return ok(message="Déconnexion réussie")


@bp.get("/me")
@roles_required()
def me():
    return ok(current_user().to_dict())


@bp.put("/me")
@roles_required()
def update_me():
    user = current_user()
    data = get_json()
    for f in SELF_EDITABLE:
        if f in data:
            setattr(user, f, data[f])
    db.session.commit()
    return ok(user.to_dict(), "Profil mis à jour")


@bp.post("/me/avatar")
@roles_required()
def upload_avatar():
    user = current_user()
    path = save_upload(request.files.get("file"), "avatars")
    delete_upload(user.avatar)
    user.avatar = path
    db.session.commit()
    return ok(user.to_dict(), "Photo de profil mise à jour")


@bp.post("/change-password")
@roles_required()
def change_password():
    user = current_user()
    data = get_json()
    require(data, "current_password", "new_password")
    if not user.check_password(data["current_password"]):
        raise APIError("Mot de passe actuel incorrect", 400)
    validate_password(data["new_password"])
    user.set_password(data["new_password"])
    user.must_change_password = False
    log_activity(user, "update", "user", user.id, "Changement de mot de passe")
    db.session.commit()
    return ok(message="Mot de passe modifié")
