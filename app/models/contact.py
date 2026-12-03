from app.extensions import db
from .base import SerializerMixin, utcnow


class ContactStatus:
    NEW = "nouveau"          # pas encore lu
    READ = "lu"              # lu, réponse à faire
    REPLIED = "repondu"      # traité (réponse envoyée)
    ARCHIVED = "archive"     # classé
    ALL = (NEW, READ, REPLIED, ARCHIVED)


class ContactMessage(db.Model, SerializerMixin):
    """Message envoyé depuis le formulaire de contact du site."""

    __tablename__ = "contact_messages"

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120))
    phone = db.Column(db.String(40))
    subject = db.Column(db.String(150))
    message = db.Column(db.Text, nullable=False)
    language = db.Column(db.String(5))
    status = db.Column(db.String(20), default=ContactStatus.NEW, nullable=False, index=True)
    internal_notes = db.Column(db.Text)  # notes de l'équipe (non visibles par le client)
    ip_address = db.Column(db.String(45))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    handled_at = db.Column(db.DateTime)
    handled_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    handled_by = db.relationship("User")

    def to_dict(self, exclude=None):
        data = super().to_dict(exclude)
        data["handled_by_name"] = self.handled_by.full_name if self.handled_by else None
        return data
