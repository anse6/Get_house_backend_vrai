from datetime import date, datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


LOCAL_TZ = ZoneInfo("Africa/Douala")


def to_local(value):
    """Date/heure UTC (naïve, telle que stockée) -> heure locale de l'établissement (PDF, Excel)."""
    return value.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).replace(tzinfo=None) if value else value


def serialize(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        # Stockage en UTC : on l'indique (« Z ») pour que le navigateur affiche l'heure locale
        # (sinon décalage d'une heure au Cameroun).
        return value.isoformat() + ("Z" if value.tzinfo is None else "")
    if isinstance(value, date):
        return value.isoformat()
    return value


class TimestampMixin:
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class SerializerMixin:
    """Sérialise automatiquement les colonnes. Les sous-classes peuvent exclure des champs."""

    __serialize_exclude__ = set()

    def to_dict(self, exclude=None):
        exclude = set(exclude or ()) | set(self.__serialize_exclude__)
        return {
            c.name: serialize(getattr(self, c.name))
            for c in self.__table__.columns
            if c.name not in exclude
        }
