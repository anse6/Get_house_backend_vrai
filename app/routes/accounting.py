from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, request, send_file

from app.models import Expense, ExpenseCategory, ExpenseStatus, Payment, Role
from app.services import pdf_service
from app.services import stats_service as st
from app.utils.decorators import roles_required
from app.utils.helpers import month_bounds, period_from_request
from app.utils.responses import ok
from app.utils.validators import parse_bool

bp = Blueprint("accounting", __name__, url_prefix="/api/accounting")


@bp.get("/profit-loss")
@roles_required(*Role.MANAGERS)
def profit_loss():
    """Compte de résultat : est-ce que l'entreprise gagne ou perd sur la période ?"""
    start, end = period_from_request()
    data = st.profit_and_loss(start, end)
    data["occupancy"] = st.occupancy(start, end)
    return ok(data)


@bp.get("/monthly")
@roles_required(*Role.MANAGERS)
def monthly():
    """Bilan mois par mois sur une année (?year=)."""
    year = request.args.get("year", date.today().year, type=int)
    series = st.monthly_series(year)
    rev = sum(Decimal(str(m["revenue"])) for m in series)
    exp = sum(Decimal(str(m["expenses"])) for m in series)
    profitable = [m for m in series if m["revenue"] or m["expenses"]]
    best = max(profitable, key=lambda m: m["net_result"], default=None)
    worst = min(profitable, key=lambda m: m["net_result"], default=None)
    return ok({
        "year": year,
        "months": series,
        "totals": {"revenue": st.f(rev), "expenses": st.f(exp), "net_result": st.f(rev - exp),
                   "is_profitable": rev - exp >= 0,
                   "result_label": "BÉNÉFICE" if rev > exp else ("PERTE" if rev < exp else "ÉQUILIBRE"),
                   "profitable_months": sum(1 for m in profitable if m["net_result"] > 0),
                   "loss_months": sum(1 for m in profitable if m["net_result"] < 0)},
        "best_month": best, "worst_month": worst,
        "previous_year_comparison": {
            "revenue_change_pct": st.compare(
                st.f(rev), st.f(st.revenue_collected(date(year - 1, 1, 1), date(year, 1, 1)))),
        },
    })


@bp.get("/journal")
@roles_required(*Role.MANAGERS)
def journal():
    """Livre de caisse : toutes les entrées (paiements) et sorties (dépenses) avec solde cumulé."""
    start, end = period_from_request()
    entries = []
    for p in st.payments_query(start, end).all():
        entries.append({"date": p.paid_at.isoformat() + "Z", "type": "remboursement" if p.is_refund else "recette",
                        "reference": p.receipt_number,
                        "label": f"{'Remboursement' if p.is_refund else 'Paiement'} {p.reservation.reference} - "
                                 f"{p.reservation.client.full_name}",
                        "method": p.method, "credit": st.f(p.amount) if p.amount > 0 else 0,
                        "debit": st.f(-p.amount) if p.amount < 0 else 0,
                        "user": p.received_by.full_name if p.received_by else None})
    for v in st.minibar_cash_query(start, end).all():
        entries.append({"date": v.sold_at.isoformat() + "Z", "type": "recette", "reference": v.reference,
                        "label": f"Vente minibar - {v.to_dict()['summary']}"[:160], "method": v.payment_method,
                        "credit": st.f(v.total_amount), "debit": 0,
                        "user": v.sold_by.full_name if v.sold_by else None})
    for x in Expense.query.filter(Expense.expense_date >= start, Expense.expense_date < end,
                                  Expense.status == ExpenseStatus.APPROVED).all():
        entries.append({"date": x.expense_date.isoformat(), "type": "depense", "reference": x.reference,
                        "label": f"{x.category.name} - {x.title}", "method": x.payment_method,
                        "credit": 0, "debit": st.f(x.amount),
                        "user": x.created_by.full_name if x.created_by else None})
    if m := request.args.get("method"):
        entries = [e for e in entries if e["method"] == m]
    entries.sort(key=lambda e: e["date"])
    balance = Decimal(0)
    for e in entries:
        balance += Decimal(str(e["credit"])) - Decimal(str(e["debit"]))
        e["balance"] = st.f(balance)
    return ok({
        "period": {"start": start.isoformat(), "end": (end - timedelta(days=1)).isoformat()},
        "total_credit": st.f(sum(Decimal(str(e["credit"])) for e in entries)),
        "total_debit": st.f(sum(Decimal(str(e["debit"])) for e in entries)),
        "final_balance": st.f(balance),
        "entries": entries,
    })


@bp.get("/budget")
@roles_required(*Role.MANAGERS)
def budget():
    """Dépenses réelles comparées au budget mensuel de chaque catégorie."""
    start, end = period_from_request()
    months = max(round((end - start).days / 30), 1)
    actual = {r["category_id"]: r["amount"] for r in st.expenses_by_category(start, end)}
    rows = []
    for c in ExpenseCategory.query.filter_by(is_active=True).order_by(ExpenseCategory.name):
        budget_amount = float(c.monthly_budget or 0) * months
        spent = actual.get(c.id, 0)
        rows.append({"category_id": c.id, "category": c.name, "group": c.group, "budget": budget_amount,
                     "spent": spent, "remaining": round(budget_amount - spent, 2),
                     "usage_pct": round(spent / budget_amount * 100, 2) if budget_amount else None,
                     "over_budget": bool(budget_amount) and spent > budget_amount})
    return ok(rows)


@bp.get("/cash-flow")
@roles_required(*Role.MANAGERS)
def cash_flow():
    """Flux de trésorerie par mode de paiement (espèces, Orange Money, MoMo, banque...)."""
    start, end = period_from_request()
    incoming = {m["method"]: m["amount"] for m in st.revenue_by_method(start, end)}
    outgoing = {}
    for x in Expense.query.filter(Expense.expense_date >= start, Expense.expense_date < end,
                                  Expense.status == ExpenseStatus.APPROVED):
        k = x.payment_method or "non_precise"
        outgoing[k] = outgoing.get(k, 0) + float(x.amount)
    methods = sorted(set(incoming) | set(outgoing))
    return ok([{"method": m, "in": incoming.get(m, 0), "out": round(outgoing.get(m, 0), 2),
                "net": round(incoming.get(m, 0) - outgoing.get(m, 0), 2)} for m in methods])


@bp.get("/monthly-report.pdf")
@roles_required(*Role.MANAGERS)
def monthly_report_pdf():
    today = date.today()
    year = request.args.get("year", today.year, type=int)
    month = request.args.get("month", today.month, type=int)
    start, end = month_bounds(year, month)
    pnl = st.profit_and_loss(start, end)
    occ = st.occupancy(start, end)
    title = f"Rapport financier - {st.MONTHS_FR[month - 1]} {year}"
    return send_file(pdf_service.monthly_report_pdf(pnl, occ, title), mimetype="application/pdf",
                     download_name=f"rapport_{year}_{month:02d}.pdf",
                     as_attachment=parse_bool(request.args.get("download", "false")))
