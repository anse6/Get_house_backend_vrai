from decimal import Decimal

from app.extensions import db
from .base import SerializerMixin, TimestampMixin


class ReservationStatus:
    PENDING = "en_attente"
    CONFIRMED = "confirmee"
    CHECKED_IN = "en_cours"
    CHECKED_OUT = "terminee"
    CANCELLED = "annulee"
    NO_SHOW = "no_show"
    ALL = (PENDING, CONFIRMED, CHECKED_IN, CHECKED_OUT, CANCELLED, NO_SHOW)
    BLOCKING = (PENDING, CONFIRMED, CHECKED_IN)  # occupent l'hébergement


class ReservationSource:
    ONLINE = "en_ligne"
    WALK_IN = "comptoir"
    PHONE = "telephone"
    WHATSAPP = "whatsapp"
    AGENCY = "agence"
    BOOKING_PLATFORM = "plateforme"  # Booking, Airbnb...
    ALL = (ONLINE, WALK_IN, PHONE, WHATSAPP, AGENCY, BOOKING_PLATFORM)


class PaymentMethod:
    CASH = "especes"
    ORANGE_MONEY = "orange_money"
    MTN_MOMO = "mtn_momo"
    CARD = "carte"
    BANK_TRANSFER = "virement"
    CHEQUE = "cheque"
    ALL = (CASH, ORANGE_MONEY, MTN_MOMO, CARD, BANK_TRANSFER, CHEQUE)


class PaymentStatus:
    UNPAID = "impaye"
    PARTIAL = "partiel"
    PAID = "paye"
    REFUNDED = "rembourse"


class Reservation(db.Model, TimestampMixin, SerializerMixin):
    __tablename__ = "reservations"

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(20), unique=True, nullable=False, index=True)
    accommodation_id = db.Column(db.Integer, db.ForeignKey("accommodations.id"), nullable=False, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id"), nullable=False, index=True)
    # Séjour
    check_in = db.Column(db.Date, nullable=False, index=True)
    check_out = db.Column(db.Date, nullable=False, index=True)
    nights = db.Column(db.Integer, nullable=False)
    adults = db.Column(db.Integer, default=1, nullable=False)
    children = db.Column(db.Integer, default=0, nullable=False)
    extra_beds = db.Column(db.Integer, default=0, nullable=False)
    expected_arrival_time = db.Column(db.String(5))
    actual_check_in_at = db.Column(db.DateTime)
    actual_check_out_at = db.Column(db.DateTime)
    purpose = db.Column(db.String(50))  # affaires, tourisme, famille...
    # Statut
    status = db.Column(db.String(20), default=ReservationStatus.PENDING, nullable=False, index=True)
    source = db.Column(db.String(20), default=ReservationSource.WALK_IN, nullable=False)
    # Montants
    nightly_rate = db.Column(db.Numeric(12, 2), nullable=False)   # prix moyen par nuit
    accommodation_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    extra_beds_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    charges_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)  # services annexes
    discount_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    discount_reason = db.Column(db.String(255))
    tax_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    tourist_tax_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    total_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    amount_paid = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    deposit_required = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    caution_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    caution_returned = db.Column(db.Boolean, default=False, nullable=False)
    # Divers
    special_requests = db.Column(db.Text)
    internal_notes = db.Column(db.Text)
    cancellation_reason = db.Column(db.String(255))
    cancelled_at = db.Column(db.DateTime)
    invoice_number = db.Column(db.String(30), unique=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    checked_in_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    checked_out_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    accommodation = db.relationship("Accommodation", backref=db.backref("reservations", lazy="dynamic"))
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    checked_in_by = db.relationship("User", foreign_keys=[checked_in_by_id])
    checked_out_by = db.relationship("User", foreign_keys=[checked_out_by_id])
    charges = db.relationship("ReservationCharge", backref="reservation", cascade="all, delete-orphan")
    payments = db.relationship("Payment", backref="reservation", cascade="all, delete-orphan",
                               order_by="Payment.paid_at")

    @property
    def balance(self):
        return Decimal(self.total_amount or 0) - Decimal(self.amount_paid or 0)

    @property
    def payment_status(self):
        paid = Decimal(self.amount_paid or 0)
        total = Decimal(self.total_amount or 0)
        if paid <= 0:
            return PaymentStatus.UNPAID
        if paid < total:
            return PaymentStatus.PARTIAL
        return PaymentStatus.PAID

    def to_dict(self, exclude=None, detailed=False, public=False):
        if public:
            exclude = set(exclude or ()) | {"internal_notes", "created_by_id",
                                            "checked_in_by_id", "checked_out_by_id"}
        data = super().to_dict(exclude)
        data["balance"] = float(self.balance)
        data["payment_status"] = self.payment_status
        data["client_name"] = self.client.full_name if self.client else None
        data["client_phone"] = self.client.phone if self.client else None
        data["accommodation_name"] = self.accommodation.name if self.accommodation else None
        data["accommodation_code"] = self.accommodation.code if self.accommodation else None
        data["accommodation_type"] = self.accommodation.type if self.accommodation else None
        if not public:
            data["created_by_name"] = self.created_by.full_name if self.created_by else None
        if detailed:
            data["client"] = self.client.to_dict() if not public else {
                "full_name": self.client.full_name, "email": self.client.email, "phone": self.client.phone}
            data["accommodation"] = self.accommodation.to_dict(public=public)
            data["charges"] = [c.to_dict() for c in self.charges]
            data["payments"] = [p.to_dict() for p in self.payments]
        return data


class ReservationCharge(db.Model, TimestampMixin, SerializerMixin):
    """Services annexes facturés : restaurant, blanchisserie, minibar, transfert..."""

    __tablename__ = "reservation_charges"

    id = db.Column(db.Integer, primary_key=True)
    reservation_id = db.Column(db.Integer, db.ForeignKey("reservations.id"), nullable=False)
    category = db.Column(db.String(50), nullable=False)  # restaurant, bar, blanchisserie, transport...
    description = db.Column(db.String(255), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    unit_price = db.Column(db.Numeric(12, 2), nullable=False)
    total = db.Column(db.Numeric(12, 2), nullable=False)
    charged_at = db.Column(db.DateTime)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))


class Payment(db.Model, TimestampMixin, SerializerMixin):
    __tablename__ = "payments"

    id = db.Column(db.Integer, primary_key=True)
    receipt_number = db.Column(db.String(30), unique=True, nullable=False)
    reservation_id = db.Column(db.Integer, db.ForeignKey("reservations.id"), nullable=False, index=True)
    amount = db.Column(db.Numeric(12, 2), nullable=False)  # négatif = remboursement
    method = db.Column(db.String(20), nullable=False)
    transaction_reference = db.Column(db.String(100))  # ID Orange Money / MoMo / virement
    is_refund = db.Column(db.Boolean, default=False, nullable=False)
    notes = db.Column(db.String(255))
    paid_at = db.Column(db.DateTime, nullable=False, index=True)
    received_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    received_by = db.relationship("User")

    def to_dict(self, exclude=None):
        data = super().to_dict(exclude)
        data["received_by_name"] = self.received_by.full_name if self.received_by else None
        data["reservation_reference"] = self.reservation.reference if self.reservation else None
        return data
