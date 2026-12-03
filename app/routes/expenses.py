from flask import Blueprint, current_app, request
from sqlalchemy import func, or_

from app.extensions import db
from app.models import Expense, ExpenseCategory, ExpenseStatus, PaymentMethod, Role
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import delete_upload, generate_code, log_activity, save_upload
from app.utils.responses import ok, paginate
from app.utils.validators import (
    get_json, parse_bool, parse_date, parse_decimal, parse_int, require, validate_choice,
)

bp = Blueprint("expenses", __name__, url_prefix="/api/expenses")

GROUPS = ("exploitation", "personnel", "charges_fixes", "entretien", "marketing", "taxes", "investissement", "autre")

DEFAULT_CATEGORIES = [
    ("Salaires", "personnel"), ("Primes et avances", "personnel"), ("CNPS / charges sociales", "personnel"),
    ("Électricité (ENEO)", "charges_fixes"), ("Eau (CAMWATER)", "charges_fixes"), ("Internet / Téléphone", "charges_fixes"),
    ("Loyer", "charges_fixes"), ("Abonnement TV (Canal+)", "charges_fixes"), ("Carburant groupe électrogène", "exploitation"),
    ("Produits d'entretien", "exploitation"), ("Linge et literie", "exploitation"), ("Produits d'accueil", "exploitation"),
    ("Blanchisserie", "exploitation"), ("Approvisionnement bar / restaurant", "exploitation"), ("Approvisionnement minibar", "exploitation"),
    ("Réparations et maintenance", "entretien"), ("Plomberie / électricité", "entretien"),
    ("Publicité et marketing", "marketing"), ("Commissions plateformes", "marketing"),
    ("Impôts et taxes", "taxes"), ("Frais bancaires / Mobile Money", "taxes"),
    ("Achat de mobilier / équipements", "investissement"), ("Transport", "exploitation"), ("Divers", "autre"),
]


# ------------------------------------------------------------------ Catégories
@bp.get("/categories")
@roles_required()
def list_categories():
    q = ExpenseCategory.query
    if request.args.get("active_only", "true") != "false":
        q = q.filter_by(is_active=True)
    return ok([c.to_dict() for c in q.order_by(ExpenseCategory.group, ExpenseCategory.name)], groups=GROUPS)


@bp.post("/categories")
@roles_required(*Role.MANAGERS)
def create_category():
    data = get_json()
    require(data, "name")
    if ExpenseCategory.query.filter(func.lower(ExpenseCategory.name) == data["name"].strip().lower()).first():
        raise APIError("Cette catégorie existe déjà", 409)
    c = ExpenseCategory(name=data["name"].strip(), description=data.get("description"),
                        group=validate_choice(data.get("group", "exploitation"), GROUPS, "group"),
                        monthly_budget=parse_decimal(data.get("monthly_budget"), "monthly_budget"))
    db.session.add(c)
    db.session.commit()
    return ok(c.to_dict(), "Catégorie créée", 201)


@bp.put("/categories/<int:cat_id>")
@roles_required(*Role.MANAGERS)
def update_category(cat_id):
    c = db.get_or_404(ExpenseCategory, cat_id)
    data = get_json()
    if "name" in data:
        c.name = data["name"].strip()
    if "description" in data:
        c.description = data["description"]
    if "group" in data:
        c.group = validate_choice(data["group"], GROUPS, "group")
    if "monthly_budget" in data:
        c.monthly_budget = parse_decimal(data["monthly_budget"], "monthly_budget")
    if "is_active" in data:
        c.is_active = parse_bool(data["is_active"])
    db.session.commit()
    return ok(c.to_dict(), "Catégorie mise à jour")


@bp.delete("/categories/<int:cat_id>")
@roles_required(*Role.MANAGERS)
def delete_category(cat_id):
    c = db.get_or_404(ExpenseCategory, cat_id)
    if c.expenses:
        c.is_active = False
        msg = "Catégorie désactivée (elle contient des dépenses)"
    else:
        db.session.delete(c)
        msg = "Catégorie supprimée"
    db.session.commit()
    return ok(message=msg)


# ------------------------------------------------------------------ Dépenses
def _apply(e, data):
    if "category_id" in data:
        cat = db.get_or_404(ExpenseCategory, parse_int(data["category_id"], "category_id"))
        e.category_id = cat.id
    for f in ("title", "description", "supplier", "invoice_number"):
        if f in data:
            setattr(e, f, data[f])
    if "amount" in data:
        e.amount = parse_decimal(data["amount"], "amount")
        if not e.amount or e.amount <= 0:
            raise APIError("Le montant doit être positif", 422)
    if "expense_date" in data:
        e.expense_date = parse_date(data["expense_date"], "expense_date")
    if "payment_method" in data:
        e.payment_method = validate_choice(data["payment_method"] or None, PaymentMethod.ALL, "payment_method")
    if "accommodation_id" in data:
        e.accommodation_id = parse_int(data["accommodation_id"], "accommodation_id")
    if "is_recurring" in data:
        e.is_recurring = parse_bool(data["is_recurring"])


@bp.get("")
@roles_required()
def list_expenses():
    me = current_user()
    a = request.args
    q = Expense.query
    if me.role not in Role.MANAGERS:
        q = q.filter(Expense.created_by_id == me.id)
    if c := a.get("category_id", type=int):
        q = q.filter(Expense.category_id == c)
    if st := a.get("status"):
        q = q.filter(Expense.status == st)
    if acc := a.get("accommodation_id", type=int):
        q = q.filter(Expense.accommodation_id == acc)
    if d := parse_date(a.get("start"), "start"):
        q = q.filter(Expense.expense_date >= d)
    if d := parse_date(a.get("end"), "end"):
        q = q.filter(Expense.expense_date <= d)
    if s := a.get("search"):
        like = f"%{s}%"
        q = q.filter(or_(Expense.title.ilike(like), Expense.supplier.ilike(like), Expense.reference.ilike(like)))
    total = db.session.query(func.coalesce(func.sum(Expense.amount), 0)).filter(
        Expense.id.in_(q.with_entities(Expense.id))).scalar()
    resp, code = paginate(q.order_by(Expense.expense_date.desc(), Expense.id.desc()))
    payload = resp.get_json()
    payload["total_amount"] = float(total or 0)
    from flask import jsonify
    return jsonify(payload), code


@bp.post("")
@roles_required()
def create_expense():
    """Les managers créent des dépenses approuvées ; une réceptionniste crée une dépense
    de caisse « en attente » qu'un admin devra approuver."""
    me = current_user()
    data = get_json()
    require(data, "category_id", "title", "amount", "expense_date")
    e = Expense(reference=generate_code("DEP"), created_by_id=me.id)
    _apply(e, data)
    if me.role in Role.MANAGERS:
        e.status, e.approved_by_id = ExpenseStatus.APPROVED, me.id
    else:
        e.status = ExpenseStatus.PENDING
    db.session.add(e)
    db.session.flush()
    log_activity(me, "create", "expense", e.id, f"Dépense {e.reference} : {e.title} ({e.amount})")
    db.session.commit()
    return ok(e.to_dict(), "Dépense enregistrée", 201)


@bp.get("/<int:exp_id>")
@roles_required()
def get_expense(exp_id):
    e = db.get_or_404(Expense, exp_id)
    me = current_user()
    if me.role not in Role.MANAGERS and e.created_by_id != me.id:
        raise APIError("Accès refusé", 403)
    return ok(e.to_dict())


@bp.put("/<int:exp_id>")
@roles_required()
def update_expense(exp_id):
    me = current_user()
    e = db.get_or_404(Expense, exp_id)
    if me.role not in Role.MANAGERS and (e.created_by_id != me.id or e.status != ExpenseStatus.PENDING):
        raise APIError("Vous ne pouvez modifier que vos dépenses en attente", 403)
    _apply(e, get_json())
    log_activity(me, "update", "expense", e.id, f"Modification dépense {e.reference}")
    db.session.commit()
    return ok(e.to_dict(), "Dépense mise à jour")


@bp.post("/<int:exp_id>/approve")
@roles_required(*Role.MANAGERS)
def approve(exp_id):
    return _decide(exp_id, ExpenseStatus.APPROVED)


@bp.post("/<int:exp_id>/reject")
@roles_required(*Role.MANAGERS)
def reject(exp_id):
    return _decide(exp_id, ExpenseStatus.REJECTED)


def _decide(exp_id, status):
    me = current_user()
    e = db.get_or_404(Expense, exp_id)
    e.status, e.approved_by_id = status, me.id
    if reason := get_json().get("reason"):
        e.description = ((e.description or "") + f"\n[{status}] {reason}").strip()
    log_activity(me, status, "expense", e.id, f"Dépense {e.reference} {status}")
    db.session.commit()
    return ok(e.to_dict(), "Dépense approuvée" if status == ExpenseStatus.APPROVED else "Dépense rejetée")


@bp.post("/<int:exp_id>/receipt")
@roles_required()
def upload_receipt(exp_id):
    me = current_user()
    e = db.get_or_404(Expense, exp_id)
    if me.role not in Role.MANAGERS and e.created_by_id != me.id:
        raise APIError("Accès refusé", 403)
    path = save_upload(request.files.get("file"), "receipts", current_app.config["ALLOWED_DOC_EXTENSIONS"])
    delete_upload(e.receipt_file)
    e.receipt_file = path
    db.session.commit()
    return ok(e.to_dict(), "Justificatif enregistré")


@bp.delete("/<int:exp_id>")
@roles_required(*Role.MANAGERS)
def delete_expense(exp_id):
    e = db.get_or_404(Expense, exp_id)
    delete_upload(e.receipt_file)
    log_activity(current_user(), "delete", "expense", e.id, f"Suppression dépense {e.reference} ({e.amount})")
    db.session.delete(e)
    db.session.commit()
    return ok(message="Dépense supprimée")
