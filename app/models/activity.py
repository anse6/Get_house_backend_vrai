from app.extensions import db
from .base import SerializerMixin, utcnow


class ActivityLog(db.Model, SerializerMixin):
    """Journal d'audit : qui a fait quoi et quand."""

    __tablename__ = "activity_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)
    action = db.Column(db.String(50), nullable=False)       # create, update, delete, login, check_in...
    entity = db.Column(db.String(50), nullable=False)       # reservation, accommodation...
    entity_id = db.Column(db.Integer)
    description = db.Column(db.String(500))
    ip_address = db.Column(db.String(45))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)

    user = db.relationship("User")

    def to_dict(self, exclude=None):
        data = super().to_dict(exclude)
        data["user_name"] = self.user.full_name if self.user else "Client (en ligne)"
        return data
