"""Mini-bar : produits, stock, ventes et statistiques.

Droits :
- tout le personnel connecté consulte les produits et enregistre des ventes ;
- le gérant (admin) crée / modifie / supprime les produits, approvisionne, ajuste le stock
  et annule une vente ;
- l'administrateur (superadmin) consulte uniquement (règle générale de l'application).
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from flask import Blueprint, jsonify, request
from sqlalchemy import func, or_

from app.extensions import db
from app.models import (
    Expense, ExpenseCategory, ExpenseStatus, MinibarMovementKind as K, MinibarProduct, MinibarSale,
    MinibarSaleItem, MinibarSaleMode, MinibarSaleStatus, MinibarStockMovement, PaymentMethod, Reservation,
    ReservationCharge, ReservationStatus, Role,
)
from app.models.base import utcnow
from app.services import stats_service as st
from app.services.reservation_service import money, recalculate
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import generate_code, log_activity, period_from_request
from app.utils.responses import ok, paginate
from app.utils.validators import (
    get_json, parse_bool, parse_date, parse_decimal, parse_int, require, validate_choice,
)

bp = Blueprint("minibar", __name__, url_prefix="/api/minibar")

CATEGORIES = ("boisson", "eau", "biere", "vin_spiritueux", "snack", "autre")
UNITS = ("bouteille", "canette", "verre", "paquet", "unite")
EXPENSE_CATEGORY = "Approvisionnement minibar"
# Moyens de paiement acceptés au mini-bar
METHODS = ("especes", "mtn_momo", "orange_money")


# ------------------------------------------------------------------ Outils
def _apply_product(p, data):
    if "name" in data:
        name = (data["name"] or "").strip()
        if not name:
            raise APIError("Le nom est obligatoire", 422)
        other = MinibarProduct.query.filter(func.lower(MinibarProduct.name) == name.lower()).first()
        if other and other.id != p.id:
            raise APIError("Un produit porte déjà ce nom", 409)
        p.name = name
    if "category" in data:
        p.category = validate_choice(data["category"] or "autre", CATEGORIES, "category")
    if "unit" in data:
        p.unit = validate_choice(data["unit"] or "unite", UNITS, "unit")
    if "description" in data:
        p.description = data["description"]
    if "purchase_price" in data:
        p.purchase_price = parse_decimal(data["purchase_price"], "purchase_price") or 0
    if "sale_price" in data:
        price = parse_decimal(data["sale_price"], "sale_price")
        if not price or price <= 0:
            raise APIError("Le prix de vente doit être positif", 422)
        p.sale_price = price
    if "alert_threshold" in data:
        p.alert_threshold = parse_int(data["alert_threshold"], "alert_threshold", 0) or 0
    if "is_active" in data:
        p.is_active = parse_bool(data["is_active"])


def _move(product, kind, qty, user, unit_cost=None, sale=None, note=None, supplier=None, expense=None):
    new_stock = (product.stock_quantity or 0) + qty
    if new_stock < 0:
        raise APIError(f"Stock insuffisant pour « {product.name} » ({product.stock_quantity} en stock)", 409)
    product.stock_quantity = new_stock
    m = MinibarStockMovement(product=product, kind=kind, quantity=qty, unit_cost=unit_cost, stock_after=new_stock,
                             sale=sale, note=note, supplier=supplier, user_id=user.id if user else None,
                             expense_id=expense.id if expense else None)
    db.session.add(m)
    return m


def _expense_category():
    cat = ExpenseCategory.query.filter_by(name=EXPENSE_CATEGORY).first()
    if not cat:
        cat = ExpenseCategory(name=EXPENSE_CATEGORY, group="exploitation")
        db.session.add(cat)
        db.session.flush()
    return cat


def _sale_label(sale):
    return f"Minibar {sale.reference} : " + ", ".join(f"{i.quantity}× {i.product_name}" for i in sale.items)


def _restore_stock(sale, user, note):
    for it in sale.items:
        _move(it.product, K.SALE_CANCEL, it.quantity, user, unit_cost=it.unit_cost, sale=sale, note=note)


# ------------------------------------------------------------------ Options
@bp.get("/options")
@roles_required()
def options():
    in_house = Reservation.query.filter(
        Reservation.status.in_((ReservationStatus.CHECKED_IN, ReservationStatus.CONFIRMED))
    ).order_by(Reservation.check_in).all()
    return ok({
        "categories": CATEGORIES, "units": UNITS, "modes": MinibarSaleMode.ALL,
        "payment_methods": METHODS,
        "reservations": [{"id": r.id, "reference": r.reference, "client_name": r.client.full_name,
                          "accommodation_name": r.accommodation.name, "status": r.status,
                          "check_in": r.check_in.isoformat(), "check_out": r.check_out.isoformat()}
                         for r in in_house],
    })


# ------------------------------------------------------------------ Produits
@bp.get("/products")
@roles_required()
def list_products():
    a = request.args
    q = MinibarProduct.query
    act = a.get("active", "true")
    if act != "all":
        q = q.filter(MinibarProduct.is_active.is_(parse_bool(act)))
    if c := a.get("category"):
        q = q.filter(MinibarProduct.category == c)
    if parse_bool(a.get("low_stock")):
        q = q.filter(MinibarProduct.stock_quantity <= MinibarProduct.alert_threshold)
    if s := a.get("search"):
        q = q.filter(or_(MinibarProduct.name.ilike(f"%{s}%"), MinibarProduct.description.ilike(f"%{s}%")))
    products = q.order_by(MinibarProduct.category, MinibarProduct.name).all()
    return ok([p.to_dict() for p in products], summary={
        "count": len(products),
        "stock_units": sum(p.stock_quantity for p in products),
        "stock_value": st.f(sum((Decimal(p.purchase_price or 0) * p.stock_quantity for p in products), Decimal(0))),
        "stock_sale_value": st.f(sum((Decimal(p.sale_price or 0) * p.stock_quantity for p in products), Decimal(0))),
        "low_stock": sum(1 for p in products if p.low_stock),
    })


@bp.post("/products")
@roles_required(*Role.MANAGERS)
def create_product():
    me = current_user()
    data = get_json()
    require(data, "name", "sale_price")
    p = MinibarProduct(created_by_id=me.id, stock_quantity=0)
    _apply_product(p, {"category": "boisson", "unit": "bouteille", **data})
    db.session.add(p)
    db.session.flush()
    initial = parse_int(data.get("stock_quantity"), "stock_quantity", 0) or 0
    if initial:
        _move(p, K.INITIAL, initial, me, unit_cost=p.purchase_price, note="Stock initial")
    log_activity(me, "create", "minibar_product", p.id, f"Produit minibar {p.name} ({p.sale_price})")
    db.session.commit()
    return ok(p.to_dict(), "Produit enregistré", 201)


@bp.get("/products/<int:pid>")
@roles_required()
def get_product(pid):
    p = db.get_or_404(MinibarProduct, pid)
    sold = (db.session.query(func.coalesce(func.sum(MinibarSaleItem.quantity), 0),
                             func.coalesce(func.sum(MinibarSaleItem.total), 0),
                             func.coalesce(func.sum(MinibarSaleItem.unit_cost * MinibarSaleItem.quantity), 0))
            .join(MinibarSale).filter(MinibarSaleItem.product_id == p.id,
                                      MinibarSale.status == MinibarSaleStatus.VALID).one())
    data = p.to_dict()
    data["stats"] = {"units_sold": int(sold[0] or 0), "revenue": st.f(sold[1]),
                     "cost": st.f(sold[2]), "margin": st.f(Decimal(sold[1] or 0) - Decimal(sold[2] or 0))}
    data["movements"] = [m.to_dict() for m in
                         p.movements.order_by(MinibarStockMovement.created_at.desc(), MinibarStockMovement.id.desc())
                         .limit(50)]
    return ok(data)


@bp.put("/products/<int:pid>")
@roles_required(*Role.MANAGERS)
def update_product(pid):
    p = db.get_or_404(MinibarProduct, pid)
    data = get_json()
    data.pop("stock_quantity", None)  # le stock ne change que par des mouvements (traçabilité)
    _apply_product(p, data)
    log_activity(current_user(), "update", "minibar_product", p.id, f"Modification produit minibar {p.name}")
    db.session.commit()
    return ok(p.to_dict(), "Produit mis à jour")


@bp.delete("/products/<int:pid>")
@roles_required(*Role.MANAGERS)
def delete_product(pid):
    p = db.get_or_404(MinibarProduct, pid)
    me = current_user()
    if MinibarSaleItem.query.filter_by(product_id=p.id).first():
        p.is_active = False
        msg = "Produit archivé (il a déjà été vendu : son historique est conservé)"
        log_activity(me, "update", "minibar_product", p.id, f"Archivage produit minibar {p.name}")
    else:
        log_activity(me, "delete", "minibar_product", p.id, f"Suppression produit minibar {p.name}")
        MinibarStockMovement.query.filter_by(product_id=p.id).delete()
        db.session.delete(p)
        msg = "Produit supprimé"
    db.session.commit()
    return ok(message=msg)


@bp.post("/products/<int:pid>/stock")
@roles_required(*Role.MANAGERS)
def stock_movement(pid):
    """Approvisionnement (entrée), ajustement d'inventaire (+/-) ou perte / casse (sortie).
    Un approvisionnement peut créer la dépense correspondante (record_expense, par défaut oui)."""
    me = current_user()
    p = db.get_or_404(MinibarProduct, pid)
    data = get_json()
    require(data, "kind", "quantity")
    kind = validate_choice(data["kind"], K.MANUAL, "kind")
    qty = parse_int(data["quantity"], "quantity")
    if not qty:
        raise APIError("La quantité ne peut pas être nulle", 422)
    if kind in (K.RESTOCK, K.LOSS) and qty < 0:
        raise APIError("Indiquez une quantité positive", 422)
    if kind == K.LOSS:
        qty = -qty
    unit_cost = parse_decimal(data.get("unit_cost"), "unit_cost")
    expense = None
    if kind == K.RESTOCK:
        unit_cost = unit_cost if unit_cost is not None else Decimal(p.purchase_price or 0)
        if unit_cost and unit_cost != p.purchase_price and parse_bool(data.get("update_purchase_price", True)):
            p.purchase_price = unit_cost
        if parse_bool(data.get("record_expense", True)) and unit_cost and unit_cost > 0:
            expense = Expense(reference=generate_code("DEP"), category_id=_expense_category().id,
                              title=f"Approvisionnement minibar : {qty} × {p.name}",
                              amount=money(unit_cost * qty),
                              expense_date=parse_date(data.get("date"), "date") or utcnow().date(),
                              payment_method=validate_choice(data.get("payment_method") or "especes",
                                                             METHODS, "payment_method"),
                              supplier=data.get("supplier"), status=ExpenseStatus.APPROVED,
                              created_by_id=me.id, approved_by_id=me.id)
            db.session.add(expense)
            db.session.flush()
    m = _move(p, kind, qty, me, unit_cost=unit_cost, note=data.get("note"), supplier=data.get("supplier"),
              expense=expense)
    log_activity(me, "stock", "minibar_product", p.id, f"Minibar {kind} {qty:+d} {p.name} (stock {p.stock_quantity})")
    db.session.commit()
    msg = "Stock mis à jour" + (" et dépense enregistrée" if expense else "")
    return ok({"product": p.to_dict(), "movement": m.to_dict()}, msg, 201)


@bp.get("/movements")
@roles_required()
def list_movements():
    a = request.args
    q = MinibarStockMovement.query
    if pid := a.get("product_id", type=int):
        q = q.filter(MinibarStockMovement.product_id == pid)
    if k := a.get("kind"):
        q = q.filter(MinibarStockMovement.kind == k)
    return paginate(q.order_by(MinibarStockMovement.created_at.desc(), MinibarStockMovement.id.desc()))


# ------------------------------------------------------------------ Ventes
def _sales_query():
    a = request.args
    me = current_user()
    q = MinibarSale.query
    if me.role not in Role.MANAGERS:
        q = q.filter(MinibarSale.sold_by_id == me.id)
    elif uid := a.get("user_id", type=int):
        q = q.filter(MinibarSale.sold_by_id == uid)
    if a.get("start") or a.get("end") or a.get("month"):
        start, end = period_from_request()
        s, e = st.dt_range(start, end)
        q = q.filter(MinibarSale.sold_at >= s, MinibarSale.sold_at < e)
    if m := a.get("mode"):
        q = q.filter(MinibarSale.mode == m)
    if stt := a.get("status"):
        q = q.filter(MinibarSale.status == stt)
    if rid := a.get("reservation_id", type=int):
        q = q.filter(MinibarSale.reservation_id == rid)
    if s := a.get("search"):
        like = f"%{s}%"
        q = q.filter(or_(MinibarSale.reference.ilike(like), MinibarSale.customer_name.ilike(like),
                         MinibarSale.items.any(MinibarSaleItem.product_name.ilike(like))))
    return q


@bp.get("/sales")
@roles_required()
def list_sales():
    q = _sales_query()
    valid = q.filter(MinibarSale.status == MinibarSaleStatus.VALID).with_entities(MinibarSale.id)
    totals = db.session.query(func.coalesce(func.sum(MinibarSale.total_amount), 0),
                              func.coalesce(func.sum(MinibarSale.cost_amount), 0)).filter(
        MinibarSale.id.in_(valid)).one()
    resp, code = paginate(q.order_by(MinibarSale.sold_at.desc(), MinibarSale.id.desc()))
    payload = resp.get_json()
    payload["totals"] = {"amount": st.f(totals[0]), "cost": st.f(totals[1]),
                         "margin": st.f(Decimal(totals[0] or 0) - Decimal(totals[1] or 0))}
    return jsonify(payload), code


@bp.post("/sales")
@roles_required()
def create_sale():
    """Corps : {items: [{product_id, quantity}], mode: comptant|chambre, payment_method?, reservation_id?,
    customer_name?, transaction_reference?, notes?}. Le prix est celui de la fiche produit."""
    me = current_user()
    data = get_json()
    lines = data.get("items") or []
    if not isinstance(lines, list) or not lines:
        raise APIError("Ajoutez au moins un produit", 422)
    mode = validate_choice(data.get("mode") or MinibarSaleMode.CASH, MinibarSaleMode.ALL, "mode")
    sale = MinibarSale(reference=generate_code("VMB"), mode=mode, sold_by_id=me.id, sold_at=utcnow(),
                       customer_name=(data.get("customer_name") or "").strip() or None, notes=data.get("notes"))
    reservation = None
    if mode == MinibarSaleMode.CASH:
        require(data, "payment_method")
        sale.payment_method = validate_choice(data["payment_method"], METHODS, "payment_method")
        sale.transaction_reference = data.get("transaction_reference")
    else:
        require(data, "reservation_id")
        reservation = db.get_or_404(Reservation, parse_int(data["reservation_id"], "reservation_id"))
        if reservation.status not in (ReservationStatus.CHECKED_IN, ReservationStatus.CONFIRMED):
            raise APIError("La réservation doit être confirmée ou en séjour pour y ajouter le minibar", 409)
        sale.reservation = reservation

    merged = defaultdict(int)
    for line in lines:
        pid = parse_int(line.get("product_id"), "product_id")
        qty = parse_int(line.get("quantity", 1), "quantity", 1)
        merged[pid] += qty
    total, cost = Decimal(0), Decimal(0)
    db.session.add(sale)
    for pid, qty in merged.items():
        p = db.session.get(MinibarProduct, pid)
        if not p or not p.is_active:
            raise APIError("Produit introuvable ou archivé", 404)
        item = MinibarSaleItem(product=p, product_name=p.name, quantity=qty, unit_price=p.sale_price,
                               unit_cost=p.purchase_price or 0, total=money(Decimal(p.sale_price) * qty))
        sale.items.append(item)
        total += item.total
        cost += Decimal(item.unit_cost) * qty
        _move(p, K.SALE, -qty, me, unit_cost=p.purchase_price, sale=sale)
    sale.total_amount, sale.cost_amount = money(total), money(cost)

    if reservation is not None:
        ch = ReservationCharge(category="minibar", description=_sale_label(sale)[:255], quantity=1,
                               unit_price=sale.total_amount, total=sale.total_amount, charged_at=sale.sold_at,
                               created_by_id=me.id)
        reservation.charges.append(ch)
        db.session.flush()
        sale.charge_id = ch.id
        recalculate(reservation)
    db.session.flush()
    where = f"chambre {reservation.reference}" if reservation else sale.payment_method
    log_activity(me, "create", "minibar_sale", sale.id, f"Vente minibar {sale.reference} : {sale.total_amount} ({where})")
    db.session.commit()
    return ok(sale.to_dict(detailed=True), "Vente enregistrée", 201)


@bp.get("/sales/<int:sid>")
@roles_required()
def get_sale(sid):
    sale = db.get_or_404(MinibarSale, sid)
    me = current_user()
    if me.role not in Role.MANAGERS and sale.sold_by_id != me.id:
        raise APIError("Accès refusé", 403)
    return ok(sale.to_dict(detailed=True))


def cancel_sale(sale, user, reason, from_charge=False):
    """Annule une vente : remet les produits en stock et retire la ligne de la note de la chambre."""
    if sale.status == MinibarSaleStatus.CANCELLED:
        raise APIError("Vente déjà annulée", 409)
    sale.status = MinibarSaleStatus.CANCELLED
    sale.cancel_reason = reason
    sale.cancelled_at = utcnow()
    sale.cancelled_by_id = user.id
    _restore_stock(sale, user, f"Annulation {sale.reference}")
    if sale.reservation and not from_charge:
        ch = db.session.get(ReservationCharge, sale.charge_id) if sale.charge_id else None
        if ch is not None:
            sale.reservation.charges.remove(ch)
            db.session.flush()
            recalculate(sale.reservation)
    sale.charge_id = None


@bp.post("/sales/<int:sid>/cancel")
@roles_required(*Role.MANAGERS)
def cancel(sid):
    me = current_user()
    sale = db.get_or_404(MinibarSale, sid)
    if sale.reservation and sale.reservation.status in (ReservationStatus.CHECKED_OUT, ReservationStatus.CANCELLED):
        raise APIError("La réservation est clôturée : la vente ne peut plus être annulée", 409)
    reason = (get_json().get("reason") or "").strip()
    if not reason:
        raise APIError("Indiquez le motif de l'annulation", 422)
    cancel_sale(sale, me, reason)
    log_activity(me, "cancel", "minibar_sale", sale.id, f"Annulation vente minibar {sale.reference} : {reason}")
    db.session.commit()
    return ok(sale.to_dict(detailed=True), "Vente annulée, produits remis en stock")


# ------------------------------------------------------------------ Statistiques / comptabilité
@bp.get("/stats")
@roles_required()
def stats():
    start, end = period_from_request()
    me = current_user()
    uid = None if me.role in Role.MANAGERS else me.id
    s, e = st.dt_range(start, end)
    q = MinibarSale.query.filter(MinibarSale.sold_at >= s, MinibarSale.sold_at < e,
                                 MinibarSale.status == MinibarSaleStatus.VALID)
    if uid:
        q = q.filter(MinibarSale.sold_by_id == uid)
    sales = q.all()
    total = sum((Decimal(x.total_amount) for x in sales), Decimal(0))
    cost = sum((Decimal(x.cost_amount) for x in sales), Decimal(0))
    by_mode = defaultdict(Decimal)
    by_method = defaultdict(Decimal)
    by_day = defaultdict(Decimal)
    products = {}
    from app.models.base import to_local
    for x in sales:
        by_mode[x.mode] += Decimal(x.total_amount)
        if x.mode == MinibarSaleMode.CASH:
            by_method[x.payment_method] += Decimal(x.total_amount)
        by_day[to_local(x.sold_at).date().isoformat()] += Decimal(x.total_amount)
        for it in x.items:
            row = products.setdefault(it.product_id, {"product_id": it.product_id, "name": it.product_name,
                                                      "quantity": 0, "revenue": Decimal(0), "cost": Decimal(0)})
            row["quantity"] += it.quantity
            row["revenue"] += Decimal(it.total)
            row["cost"] += Decimal(it.unit_cost) * it.quantity
    top = sorted(products.values(), key=lambda r: r["revenue"], reverse=True)
    days, d = [], start
    while d < end and len(days) < 92:
        days.append({"date": d.isoformat(), "amount": st.f(by_day.get(d.isoformat(), 0))})
        d += timedelta(days=1)
    active = MinibarProduct.query.filter_by(is_active=True).all()
    restock = st.f(db.session.query(func.coalesce(func.sum(Expense.amount), 0)).join(ExpenseCategory).filter(
        ExpenseCategory.name == EXPENSE_CATEGORY, Expense.status == ExpenseStatus.APPROVED,
        Expense.expense_date >= start, Expense.expense_date < end).scalar())
    return ok({
        "period": {"start": start.isoformat(), "end": (end - timedelta(days=1)).isoformat()},
        "sales_count": len(sales),
        "units_sold": sum(r["quantity"] for r in products.values()),
        "revenue": st.f(total), "cost_of_goods": st.f(cost), "gross_margin": st.f(total - cost),
        "margin_rate": st.f((total - cost) / total * 100) if total else 0,
        "cash_collected": st.f(by_mode.get(MinibarSaleMode.CASH, 0)),
        "billed_to_rooms": st.f(by_mode.get(MinibarSaleMode.ROOM, 0)),
        "restock_expenses": restock if not uid else None,
        "by_method": [{"method": k, "amount": st.f(v)} for k, v in by_method.items()],
        "by_day": days,
        "top_products": [{**r, "revenue": st.f(r["revenue"]), "cost": st.f(r["cost"]),
                          "margin": st.f(r["revenue"] - r["cost"])} for r in top[:10]],
        "stock": {
            "products": len(active),
            "units": sum(p.stock_quantity for p in active),
            "value": st.f(sum((Decimal(p.purchase_price or 0) * p.stock_quantity for p in active), Decimal(0))),
            "low_stock": [p.to_dict() for p in active if p.low_stock],
        },
    })
