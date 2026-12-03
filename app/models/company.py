from app.extensions import db
from .base import SerializerMixin, TimestampMixin


class Company(db.Model, TimestampMixin, SerializerMixin):
    """Informations de l'entreprise (une seule ligne)."""

    __tablename__ = "company"

    id = db.Column(db.Integer, primary_key=True)
    # Identité
    name = db.Column(db.String(150), nullable=False, default="GetHouse")
    legal_name = db.Column(db.String(200))
    slogan = db.Column(db.String(255))
    description = db.Column(db.Text)
    logo = db.Column(db.String(255))
    favicon = db.Column(db.String(255))
    stars = db.Column(db.Integer)  # classement 1 à 5
    # Légal / fiscal
    tax_id = db.Column(db.String(60))          # NIU / numéro contribuable
    trade_register = db.Column(db.String(60))  # RCCM
    tax_rate = db.Column(db.Numeric(5, 2), default=0, nullable=False)          # TVA en %
    tourist_tax_per_night = db.Column(db.Numeric(12, 2), default=0, nullable=False)  # taxe de séjour / personne / nuit
    prices_include_tax = db.Column(db.Boolean, default=True, nullable=False)
    # Contacts
    email = db.Column(db.String(120))
    phone = db.Column(db.String(30))
    phone2 = db.Column(db.String(30))
    whatsapp = db.Column(db.String(30))
    website = db.Column(db.String(200))
    address = db.Column(db.String(255))
    city = db.Column(db.String(100))
    region = db.Column(db.String(100))
    country = db.Column(db.String(100), default="Cameroun")
    postal_code = db.Column(db.String(20))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    # Réseaux sociaux
    facebook = db.Column(db.String(200))
    instagram = db.Column(db.String(200))
    tiktok = db.Column(db.String(200))
    # Paramètres d'exploitation
    currency = db.Column(db.String(10), default="XAF", nullable=False)
    currency_symbol = db.Column(db.String(10), default="FCFA", nullable=False)
    timezone = db.Column(db.String(50), default="Africa/Douala")
    check_in_time = db.Column(db.String(5), default="14:00")
    check_out_time = db.Column(db.String(5), default="12:00")
    online_booking_enabled = db.Column(db.Boolean, default=True, nullable=False)
    online_booking_auto_confirm = db.Column(db.Boolean, default=False, nullable=False)
    deposit_percentage = db.Column(db.Numeric(5, 2), default=0)  # acompte demandé en %
    cancellation_policy = db.Column(db.Text)
    house_rules = db.Column(db.Text)
    # Facturation
    invoice_prefix = db.Column(db.String(10), default="FAC")
    invoice_footer = db.Column(db.Text)
    bank_name = db.Column(db.String(120))
    bank_account = db.Column(db.String(120))
    mobile_money_numbers = db.Column(db.String(255))

    @classmethod
    def get(cls):
        company = cls.query.first()
        if not company:
            company = cls(name="GetHouse")
            db.session.add(company)
            db.session.commit()
        return company
