from flask import jsonify


class APIError(Exception):
    def __init__(self, message, status=400, errors=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.errors = errors


def register_error_handlers(app):
    @app.errorhandler(APIError)
    def handle_api_error(err):
        payload = {"success": False, "message": err.message}
        if err.errors:
            payload["errors"] = err.errors
        return jsonify(payload), err.status

    for code, msg in [(400, "Requête invalide"), (404, "Ressource introuvable"),
                      (405, "Méthode non autorisée"), (413, "Fichier trop volumineux"),
                      (500, "Erreur interne du serveur")]:
        def handler(_e, _code=code, _msg=msg):
            return jsonify({"success": False, "message": _msg}), _code
        app.register_error_handler(code, handler)
