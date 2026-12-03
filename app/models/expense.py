from app.extensions import db
from .base import SerializerMixin, TimestampMixin


class ExpenseCategory(db.Model, TimestampMixin, SerializerMixin):
    __tablename__ = "expense_categories"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    description = db.Column(db.String(255))
    # Regroupement comptable : charges d'exploitation, personnel, fixes, investissement...
    group = db.Column(db.String(50), default="exploitation", nullable=False)
    monthly_budget = db.Column(db.Numeric(12, 2))
    is_active = db.Column(db.Boolean, default=True, nullable=False)


class ExpenseStatus:
    PENDING = "en_attente"
    APPROVED = "approuvee"
    REJECTED = "rejetee"
    ALL = (PENDING, APPROVED, REJECTED)


class Expense(db.Model, TimestampMixin, SerializerMixin):
    __tablename__ = "expenses"

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(30), unique=True, nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("expense_categories.id"), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    expense_date = db.Column(db.Date, nullable=False, index=True)
    payment_method = db.Column(db.String(20))
    supplier = db.Column(db.String(150))
    invoice_number = db.Column(db.String(60))  # n° facture fournisseur
    receipt_file = db.Column(db.String(255))   # justificatif scanné
    accommodation_id = db.Column(db.Integer, db.ForeignKey("accommodations.id"))  # dépense liée à un logement
    status = db.Column(db.String(20), default=ExpenseStatus.APPROVED, nullable=False, index=True)
    is_recurring = db.Column(db.Boolean, default=False, nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    category = db.relationship("ExpenseCategory", backref="expenses")
    accommodation = db.relationship("Accommodation")
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])

    def to_dict(self, exclude=None):
        data = super().to_dict(exclude)
        data["category_name"] = self.category.name if self.category else None
        data["accommodation_name"] = self.accommodation.name if self.accommodation else None
        data["created_by_name"] = self.created_by.full_name if self.created_by else None
        data["approved_by_name"] = self.approved_by.full_name if self.approved_by else None
        data["receipt_url"] = f"/uploads/{self.receipt_file}" if self.receipt_file else None
        return data
