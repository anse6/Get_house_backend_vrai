"""Mini-bar : produits (stock), ventes et mouvements de stock.

Comptabilité :
- vente « comptant » : encaissée immédiatement -> compte dans les recettes de la période (date de vente) ;
- vente « sur la chambre » : ajoutée en service annexe (catégorie minibar) à la réservation ;
  elle entre en recettes quand le client paie sa note (paiement de réservation) ;
- approvisionnement : peut créer automatiquement une dépense « Approvisionnement minibar ».
La marge brute = ventes - coût d'achat des produits vendus.
"""
from decimal import Decimal

from app.extensions import db
from .base import SerializerMixin, TimestampMixin, utcnow


class MinibarSaleMode:
    CASH = "comptant"      # payé tout de suite
    ROOM = "chambre"       # ajouté à la note de la réservation
    ALL = (CASH, ROOM)


class MinibarSaleStatus:
    VALID = "validee"
    CANCELLED = "annulee"
    ALL = (VALID, CANCELLED)


class MinibarMovementKind:
    INITIAL = "stock_initial"
    RESTOCK = "approvisionnement"
    SALE = "vente"
    SALE_CANCEL = "annulation_vente"
    ADJUST = "ajustement"
    LOSS = "perte"
    MANUAL = (RESTOCK, ADJUST, LOSS)


class MinibarProduct(db.Model, TimestampMixin, SerializerMixin):
    __tablename__ = "minibar_products"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    category = db.Column(db.String(40), nullable=False, default="boisson")
    unit = db.Column(db.String(30), nullable=False, default="bouteille")
    description = db.Column(db.String(255))
    purchase_price = db.Column(db.Numeric(12, 2), nullable=False, default=0)  # coût d'achat unitaire
    sale_price = db.Column(db.Numeric(12, 2), nullable=False)                # prix de vente unitaire
    stock_quantity = db.Column(db.Integer, nullable=False, default=0)
    alert_threshold = db.Column(db.Integer, nullable=False, default=5)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    @property
    def low_stock(self):
        return self.stock_quantity <= (self.alert_threshold or 0)

    def to_dict(self, exclude=None):
        data = super().to_dict(exclude)
        sale, cost = Decimal(self.sale_price or 0), Decimal(self.purchase_price or 0)
        data["unit_margin"] = float(sale - cost)
        data["margin_rate"] = round(float((sale - cost) / sale * 100), 1) if sale else 0
        data["stock_value"] = float(cost * (self.stock_quantity or 0))       # valeur au prix d'achat
        data["stock_sale_value"] = float(sale * (self.stock_quantity or 0))  # valeur au prix de vente
        data["low_stock"] = self.low_stock
        data["out_of_stock"] = (self.stock_quantity or 0) <= 0
        return data


class MinibarSale(db.Model, TimestampMixin, SerializerMixin):
    __tablename__ = "minibar_sales"

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(30), unique=True, nullable=False)
    sold_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    mode = db.Column(db.String(20), nullable=False, default=MinibarSaleMode.CASH)
    payment_method = db.Column(db.String(20))         # vente comptant
    transaction_reference = db.Column(db.String(100))
    reservation_id = db.Column(db.Integer, db.ForeignKey("reservations.id"), index=True)  # vente sur la chambre
    charge_id = db.Column(db.Integer, db.ForeignKey("reservation_charges.id", ondelete="SET NULL"))
    customer_name = db.Column(db.String(150))
    total_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    cost_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    status = db.Column(db.String(20), nullable=False, default=MinibarSaleStatus.VALID, index=True)
    notes = db.Column(db.String(255))
    cancel_reason = db.Column(db.String(255))
    cancelled_at = db.Column(db.DateTime)
    cancelled_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    sold_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)

    items = db.relationship("MinibarSaleItem", backref="sale", cascade="all, delete-orphan")
    reservation = db.relationship("Reservation")
    sold_by = db.relationship("User", foreign_keys=[sold_by_id])
    cancelled_by = db.relationship("User", foreign_keys=[cancelled_by_id])

    @property
    def margin(self):
        return Decimal(self.total_amount or 0) - Decimal(self.cost_amount or 0)

    def to_dict(self, exclude=None, detailed=False):
        data = super().to_dict(exclude)
        data["margin"] = float(self.margin)
        data["sold_by_name"] = self.sold_by.full_name if self.sold_by else None
        data["cancelled_by_name"] = self.cancelled_by.full_name if self.cancelled_by else None
        data["items_count"] = sum(i.quantity for i in self.items)
        data["summary"] = ", ".join(f"{i.quantity}× {i.product_name}" for i in self.items)
        r = self.reservation
        data["reservation_reference"] = r.reference if r else None
        data["accommodation_name"] = r.accommodation.name if r and r.accommodation else None
        data["client_name"] = r.client.full_name if r and r.client else self.customer_name
        if detailed:
            data["items"] = [i.to_dict() for i in self.items]
        return data


class MinibarSaleItem(db.Model, SerializerMixin):
    __tablename__ = "minibar_sale_items"

    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey("minibar_sales.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("minibar_products.id"), nullable=False, index=True)
    product_name = db.Column(db.String(120), nullable=False)  # figé au moment de la vente
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Numeric(12, 2), nullable=False)
    unit_cost = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    total = db.Column(db.Numeric(12, 2), nullable=False)

    product = db.relationship("MinibarProduct")


class MinibarStockMovement(db.Model, SerializerMixin):
    __tablename__ = "minibar_stock_movements"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("minibar_products.id"), nullable=False, index=True)
    kind = db.Column(db.String(30), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)  # + entrée, - sortie
    unit_cost = db.Column(db.Numeric(12, 2))
    stock_after = db.Column(db.Integer, nullable=False)
    sale_id = db.Column(db.Integer, db.ForeignKey("minibar_sales.id"))
    expense_id = db.Column(db.Integer, db.ForeignKey("expenses.id"))
    supplier = db.Column(db.String(150))
    note = db.Column(db.String(255))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)

    product = db.relationship("MinibarProduct", backref=db.backref("movements", lazy="dynamic"))
    user = db.relationship("User")
    sale = db.relationship("MinibarSale")

    def to_dict(self, exclude=None):
        data = super().to_dict(exclude)
        data["product_name"] = self.product.name if self.product else None
        data["user_name"] = self.user.full_name if self.user else None
        data["sale_reference"] = self.sale.reference if self.sale else None
        return data
