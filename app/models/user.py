from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from .base import SerializerMixin, TimestampMixin, utcnow


class Role:
    SUPERADMIN = "superadmin"
    ADMIN = "admin"
    RECEPTIONIST = "receptionist"
    ALL = (SUPERADMIN, ADMIN, RECEPTIONIST)
    MANAGERS = (SUPERADMIN, ADMIN)

    # Qui peut créer / gérer quel rôle
    CAN_MANAGE = {
        SUPERADMIN: (ADMIN, RECEPTIONIST),
        ADMIN: (RECEPTIONIST,),
        RECEPTIONIST: (),
    }


class User(db.Model, TimestampMixin, SerializerMixin):
    __tablename__ = "users"
    __serialize_exclude__ = {"password_hash", "failed_login_attempts", "locked_until"}

    id = db.Column(db.Integer, primary_key=True)
    first_name = db.Column(db.String(80), nullable=False)
    last_name = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(30))
    gender = db.Column(db.String(10))  # M / F
    address = db.Column(db.String(255))
    id_card_number = db.Column(db.String(60))
    hire_date = db.Column(db.Date)
    salary = db.Column(db.Numeric(12, 2))
    avatar = db.Column(db.String(255))
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, index=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    must_change_password = db.Column(db.Boolean, default=False, nullable=False)
    last_login_at = db.Column(db.DateTime)
    failed_login_attempts = db.Column(db.Integer, default=0, nullable=False)
    locked_until = db.Column(db.DateTime)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    created_by = db.relationship("User", remote_side=[id], backref="created_users")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def can_manage(self, other_role):
        return other_role in Role.CAN_MANAGE.get(self.role, ())

    def to_dict(self, exclude=None):
        data = super().to_dict(exclude)
        data["full_name"] = self.full_name
        data["created_by_name"] = self.created_by.full_name if self.created_by else None
        return data


class TokenBlocklist(db.Model):
    __tablename__ = "token_blocklist"
    id = db.Column(db.Integer, primary_key=True)
    jti = db.Column(db.String(64), nullable=False, unique=True, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
