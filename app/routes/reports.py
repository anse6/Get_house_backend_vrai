import csv
import io
from datetime import date, timedelta

from flask import Blueprint, Response, request
from sqlalchemy import func

from app.extensions import db
from app.models import (
    AccommodationType, Client, Expense, ExpenseStatus, Payment, Reservation, ReservationStatus, Role, User,
)
from app.services import stats_service as st
from app.utils.decorators import current_user, roles_required
from app.utils.errors import APIError
from app.utils.helpers import period_from_request
from app.utils.responses import ok
from app.utils.validators import parse_date

from .dashboard import staff_performance

bp = Blueprint("reports", __name__, url_prefix="/api/reports")


@bp.get("/daily")
@roles_required()
def daily_report():
    """Rapport de journée / de service (main courante).
    Réceptionniste : ses propres encaissements. Manager : tout, ou ?user_id=."""
    me = current_user()
    day = parse_date(request.args.get("date"), "date") or date.today()
    nxt = day + timedelta(days=1)
    user_id = me.id if me.role not in Role.MANAGERS else request.args.get("user_id", type=int)
    s, e = st.dt_range(day, nxt)
    pay_q = st.payments_query(day, nxt, user_id).order_by(Payment.paid_at)
    check_ins = Reservation.query.filter(Reservation.actual_check_in_at >= s, Reservation.actual_check_in_at < e)
    check_outs = Reservation.query.filter(Reservation.actual_check_out_at >= s, Reservation.actual_check_out_at < e)
    created = Reservation.query.filter(Reservation.created_at >= s, Reservation.created_at < e)
    cancelled = Reservation.query.filter(Reservation.cancelled_at >= s, Reservation.cancelled_at < e)
    exp_q = Expense.query.filter(Expense.expense_date == day)
    if user_id:
        check_ins = check_ins.filter(Reservation.checked_in_by_id == user_id)
        check_outs = check_outs.filter(Reservation.checked_out_by_id == user_id)
        created = created.filter(Reservation.created_by_id == user_id)
        exp_q = exp_q.filter(Expense.created_by_id == user_id)
    collected = st.revenue_collected(day, nxt, user_id)
    minibar = st.minibar_cash_query(day, nxt, user_id).order_by(st.MinibarSale.sold_at).all()
    cash_in = sum((p.amount for p in pay_q if p.method == "especes"), 0) + \
        sum((v.total_amount for v in minibar if v.payment_method == "especes"), 0)
    cash_exp = sum((x.amount for x in exp_q if x.payment_method == "especes"
                    and x.status != ExpenseStatus.REJECTED), 0)
    return ok({
        "date": day.isoformat(),
        "user": db.session.get(User, user_id).full_name if user_id else "Tous les utilisateurs",
        "summary": {
            "collected": st.f(collected),
            "by_method": st.revenue_by_method(day, nxt, user_id),
            "cash_collected": st.f(cash_in),
            "cash_expenses": st.f(cash_exp),
            "cash_to_hand_over": st.f(cash_in - cash_exp),  # espèces à remettre en fin de service
            "check_ins": check_ins.count(), "check_outs": check_outs.count(),
            "reservations_created": created.count(), "cancellations": cancelled.count(),
            "occupancy_tonight": st.occupancy(day, nxt)["occupancy_rate"],
            "minibar_cash": st.f(sum((v.total_amount for v in minibar), 0)),
            "minibar_sales": len(minibar),
        },
        "minibar_sales": [v.to_dict() for v in minibar],
        "payments": [p.to_dict() for p in pay_q],
        "check_ins": [r.to_dict() for r in check_ins],
        "check_outs": [r.to_dict() for r in check_outs],
        "reservations_created": [r.to_dict() for r in created],
        "cancellations": [r.to_dict() for r in cancelled],
        "expenses": [x.to_dict() for x in exp_q],
    })


@bp.get("/reservations")
@roles_required()
def reservations_report():
    start, end = period_from_request()
    me = current_user()
    uid = me.id if me.role not in Role.MANAGERS else request.args.get("user_id", type=int)
    return ok({"period": {"start": start.isoformat(), "end": (end - timedelta(days=1)).isoformat()},
               **st.reservations_summary(start, end, uid)})


@bp.get("/occupancy")
@roles_required()
def occupancy_report():
    start, end = period_from_request()
    days = []
    d = start
    while d < end and len(days) < 366:
        o = st.occupancy(d, d + timedelta(days=1))
        days.append({"date": d.isoformat(), "occupancy_rate": o["occupancy_rate"], "nights_sold": o["nights_sold"]})
        d += timedelta(days=1)
    return ok({
        "period": {"start": start.isoformat(), "end": (end - timedelta(days=1)).isoformat()},
        "global": st.occupancy(start, end),
        "by_type": {t: st.occupancy(start, end, t) for t in AccommodationType.ALL},
        "daily": days,
    })


@bp.get("/accommodations")
@roles_required(*Role.MANAGERS)
def accommodations_report():
    start, end = period_from_request()
    return ok(st.accommodation_performance(start, end))


@bp.get("/staff")
@roles_required(*Role.MANAGERS)
def staff_report():
    start, end = period_from_request()
    return ok(staff_performance(start, end))


@bp.get("/clients")
@roles_required(*Role.MANAGERS)
def clients_report():
    start, end = period_from_request()
    rows = (db.session.query(Client, func.count(Reservation.id), func.sum(Reservation.nights),
                             func.sum(Reservation.amount_paid))
            .join(Reservation).filter(Reservation.status.in_(st.SOLD_STATUSES),
                                      Reservation.check_in >= start, Reservation.check_in < end)
            .group_by(Client.id).order_by(func.sum(Reservation.amount_paid).desc()).limit(50).all())
    nationalities = dict(db.session.query(Client.nationality, func.count(Client.id))
                         .group_by(Client.nationality).all())
    return ok({
        "top_clients": [{"client": c.to_dict(), "reservations": n, "nights": int(ni or 0), "spent": st.f(sp)}
                        for c, n, ni, sp in rows],
        "by_nationality": {k or "Non renseignée": v for k, v in nationalities.items()},
    })


# ------------------------------------------------------------------ Exports CSV (Excel)
EXPORTS = {
    "reservations": (
        ["Référence", "Client", "Téléphone", "Hébergement", "Arrivée", "Départ", "Nuits", "Statut",
         "Source", "Total", "Payé", "Solde", "Créée le"],
        lambda s, e: Reservation.query.filter(Reservation.check_in >= s, Reservation.check_in < e)
        .order_by(Reservation.check_in),
        lambda r: [r.reference, r.client.full_name, r.client.phone, r.accommodation.code, r.check_in, r.check_out,
                   r.nights, r.status, r.source, r.total_amount, r.amount_paid, r.balance, r.created_at],
    ),
    "payments": (
        ["Reçu", "Date", "Réservation", "Client", "Montant", "Mode", "Référence transaction", "Reçu par"],
        lambda s, e: st.payments_query(s, e).order_by(Payment.paid_at),
        lambda p: [p.receipt_number, p.paid_at, p.reservation.reference, p.reservation.client.full_name,
                   p.amount, p.method, p.transaction_reference, p.received_by.full_name if p.received_by else ""],
    ),
    "expenses": (
        ["Référence", "Date", "Catégorie", "Libellé", "Fournisseur", "Montant", "Mode", "Statut", "Saisie par"],
        lambda s, e: Expense.query.filter(Expense.expense_date >= s, Expense.expense_date < e)
        .order_by(Expense.expense_date),
        lambda x: [x.reference, x.expense_date, x.category.name, x.title, x.supplier, x.amount,
                   x.payment_method, x.status, x.created_by.full_name if x.created_by else ""],
    ),
    "minibar": (
        ["Référence", "Date", "Produits", "Mode", "Moyen de paiement", "Réservation", "Client", "Montant",
         "Coût d'achat", "Marge", "Statut", "Vendeur"],
        lambda s, e: st.MinibarSale.query.filter(st.MinibarSale.sold_at >= st.dt_range(s, e)[0],
                                                 st.MinibarSale.sold_at < st.dt_range(s, e)[1])
        .order_by(st.MinibarSale.sold_at),
        lambda v: [v.reference, v.sold_at, v.to_dict()["summary"], v.mode, v.payment_method or "",
                   v.reservation.reference if v.reservation else "", v.to_dict()["client_name"] or "",
                   v.total_amount, v.cost_amount, v.margin, v.status, v.sold_by.full_name if v.sold_by else ""],
    ),
    "clients": (
        ["Nom", "Prénom", "Téléphone", "E-mail", "Nationalité", "Pièce", "N° pièce", "Ville", "VIP", "Créé le"],
        lambda s, e: Client.query.order_by(Client.last_name),
        lambda c: [c.last_name, c.first_name, c.phone, c.email, c.nationality, c.id_type, c.id_number,
                   c.city, "oui" if c.is_vip else "non", c.created_at],
    ),
}


@bp.get("/export/<kind>")
@roles_required(*Role.MANAGERS)
def export_csv(kind):
    if kind not in EXPORTS:
        raise APIError(f"Export inconnu. Disponibles : {', '.join(EXPORTS)}", 404)
    start, end = period_from_request()
    headers, query, row = EXPORTS[kind]
    buf = io.StringIO()
    buf.write("﻿")  # BOM pour qu'Excel lise correctement les accents
    w = csv.writer(buf, delimiter=";")
    w.writerow(headers)
    for item in query(start, end):
        w.writerow([st.serialize_cell(v) for v in row(item)])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={kind}_{start}_{end}.csv"})
