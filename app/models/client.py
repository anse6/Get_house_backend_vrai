from app.extensions import db
from .base import SerializerMixin, TimestampMixin


class Client(db.Model, TimestampMixin, SerializerMixin):
    __tablename__ = "clients"

    id = db.Column(db.Integer, primary_key=True)
    first_name = db.Column(db.String(80), nullable=False)
    last_name = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(120), index=True)
    phone = db.Column(db.String(30), nullable=False, index=True)
    phone2 = db.Column(db.String(30))
    gender = db.Column(db.String(10))
    date_of_birth = db.Column(db.Date)
    place_of_birth = db.Column(db.String(100))
    nationality = db.Column(db.String(60))
    profession = db.Column(db.String(100))
    company_name = db.Column(db.String(150))  # client entreprise
    # Pièce d'identité (fiche de police)
    id_type = db.Column(db.String(30))  # CNI, passeport, permis, carte de séjour
    id_number = db.Column(db.String(60))
    id_issue_date = db.Column(db.Date)
    id_expiry_date = db.Column(db.Date)
    id_issue_place = db.Column(db.String(100))
    id_document = db.Column(db.String(255))  # scan
    # Adresse
    address = db.Column(db.String(255))
    city = db.Column(db.String(100))
    country = db.Column(db.String(100))
    # Suivi
    notes = db.Column(db.Text)
    is_vip = db.Column(db.Boolean, default=False, nullable=False)
    is_blacklisted = db.Column(db.Boolean, default=False, nullable=False)
    blacklist_reason = db.Column(db.String(255))

    reservations = db.relationship("Reservation", backref="client", lazy="dynamic")

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def to_dict(self, exclude=None):
        data = super().to_dict(exclude)
        data["full_name"] = self.full_name
        return data
