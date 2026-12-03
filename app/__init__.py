import os

from flask import Flask, jsonify, request, send_from_directory

from config import Config

from .extensions import cors, db, jwt, migrate


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)
    app.json.sort_keys = False
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)
    cors.init_app(app, resources={r"/api/*": {"origins": app.config["CORS_ORIGINS"]},
                                  r"/uploads/*": {"origins": "*"}})

    from . import models  # noqa: F401  (enregistre les modèles)
    from .models import TokenBlocklist
    from .routes import ALL_BLUEPRINTS
    from .utils.errors import register_error_handlers
    from .cli import register_cli

    for bp in ALL_BLUEPRINTS:
        app.register_blueprint(bp)
    register_error_handlers(app)
    register_cli(app)

    @jwt.token_in_blocklist_loader
    def is_revoked(_header, payload):
        return db.session.query(TokenBlocklist.id).filter_by(jti=payload["jti"]).first() is not None

    @jwt.expired_token_loader
    def expired(_h, _p):
        return jsonify({"success": False, "message": "Session expirée, veuillez vous reconnecter"}), 401

    @jwt.invalid_token_loader
    def invalid(reason):
        return jsonify({"success": False, "message": f"Jeton invalide : {reason}"}), 401

    @jwt.unauthorized_loader
    def missing(_reason):
        return jsonify({"success": False, "message": "Authentification requise"}), 401

    @jwt.revoked_token_loader
    def revoked(_h, _p):
        return jsonify({"success": False, "message": "Session terminée, veuillez vous reconnecter"}), 401

    # Rôles : l'administrateur (propriétaire) consulte tout mais n'agit que sur les comptes utilisateurs
    # (et son propre profil). Toutes les opérations (hébergements, réservations, encaissements, dépenses,
    # paramètres...) sont faites par le gérant et les réceptionnistes.
    READ_ONLY_OPEN_BLUEPRINTS = {"auth", "users", "public"}

    @app.before_request
    def superadmin_read_only():
        if request.method in ("GET", "HEAD", "OPTIONS") or request.blueprint in READ_ONLY_OPEN_BLUEPRINTS:
            return None
        from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
        from .models import Role, User
        try:
            verify_jwt_in_request(optional=True)
        except Exception:  # jeton invalide/expiré : la route renverra l'erreur habituelle
            return None
        identity = get_jwt_identity()
        user = db.session.get(User, int(identity)) if identity else None
        if user and user.role == Role.SUPERADMIN:
            return jsonify({"success": False, "message": "Accès en consultation : l'administrateur gère uniquement "
                            "les utilisateurs. Cette opération doit être faite par le gérant."}), 403
        return None

    @app.get("/uploads/<path:filename>")
    def uploads(filename):
        return send_from_directory(app.config["UPLOAD_FOLDER"], filename)

    @app.get("/api")
    def index():
        return jsonify({"name": "GetHouse API", "version": "1.0.0", "status": "ok",
                        "documentation": "Voir README.md"})

    @app.get("/api/health")
    def health():
        db.session.execute(db.text("SELECT 1"))
        return jsonify({"status": "ok"})

    # Frontend compilé (npm run build) servi par Flask : un seul domaine pour le site et l'API.
    # Activé seulement si FRONTEND_DIST pointe vers un dossier contenant index.html.
    dist = os.getenv("FRONTEND_DIST")
    if dist and os.path.isfile(os.path.join(dist, "index.html")):
        dist = os.path.abspath(dist)

        @app.get("/", defaults={"path": ""})
        @app.get("/<path:path>")
        def frontend(path):
            if path.startswith(("api/", "uploads/")):
                return jsonify({"success": False, "message": "Ressource introuvable"}), 404
            full = os.path.join(dist, path)
            if path and os.path.isfile(full):
                return send_from_directory(dist, path, max_age=31536000 if path.startswith("assets/") else 0)
            return send_from_directory(dist, "index.html", max_age=0)  # routes React (SPA)

    return app
