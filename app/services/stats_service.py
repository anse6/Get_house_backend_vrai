"""Calculs statistiques partagés par le tableau de bord, les rapports et la comptabilité.

Toutes les périodes sont [start, end[ (fin exclusive).
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func

from app.extensions import db
from app.models import (
    Accommodation, AccommodationStatus, Expense, ExpenseCategory, ExpenseStatus, MinibarSale, MinibarSaleMode,
    MinibarSaleStatus, Payment, Reservation, ReservationCharge, ReservationStatus,
)
from app.utils.helpers import month_bounds

SOLD_STATUSES = (ReservationStatus.CONFIRMED, ReservationStatus.CHECKED_IN, ReservationStatus.CHECKED_OUT)
MONTHS_FR = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août",
             "Septembre", "Octobre", "Novembre", "Décembre"]


def f(value):
    return float(round(Decimal(value or 0), 2))


def dt_range(start, end):
    return datetime.combine(start, time.min), datetime.combine(end, time.min)


# ---------------------------------------------------------------- Encaissements
def payments_query(start, end, user_id=None):
    s, e = dt_range(start, end)
    q = Payment.query.filter(Payment.paid_at >= s, Payment.paid_at < e)
    if user_id:
        q = q.filter(Payment.received_by_id == user_id)
    return q


def minibar_cash_query(start, end, user_id=None):
    """Ventes minibar payées comptant (validées) : ce sont des recettes encaissées directement.
    Les ventes « sur la chambre » passent par la note de la réservation, donc par les paiements."""
    s, e = dt_range(start, end)
    q = MinibarSale.query.filter(MinibarSale.sold_at >= s, MinibarSale.sold_at < e,
                                 MinibarSale.mode == MinibarSaleMode.CASH,
                                 MinibarSale.status == MinibarSaleStatus.VALID)
    if user_id:
        q = q.filter(MinibarSale.sold_by_id == user_id)
    return q


def minibar_cash_total(start, end, user_id=None):
    q = minibar_cash_query(start, end, user_id).with_entities(func.coalesce(func.sum(MinibarSale.total_amount), 0))
    return Decimal(q.scalar() or 0)


def revenue_collected(start, end, user_id=None):
    """Recettes encaissées : paiements des réservations + ventes minibar au comptant."""
    s, e = dt_range(start, end)
    q = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.paid_at >= s, Payment.paid_at < e)
    if user_id:
        q = q.filter(Payment.received_by_id == user_id)
    return Decimal(q.scalar() or 0) + minibar_cash_total(start, end, user_id)


def revenue_by_method(start, end, user_id=None):
    s, e = dt_range(start, end)
    q = db.session.query(Payment.method, func.sum(Payment.amount), func.count(Payment.id)).filter(
        Payment.paid_at >= s, Payment.paid_at < e)
    if user_id:
        q = q.filter(Payment.received_by_id == user_id)
    rows = {m: [Decimal(a or 0), c] for m, a, c in q.group_by(Payment.method).all()}
    mq = minibar_cash_query(start, end, user_id).with_entities(
        MinibarSale.payment_method, func.sum(MinibarSale.total_amount), func.count(MinibarSale.id)
    ).group_by(MinibarSale.payment_method)
    for m, a, c in mq.all():
        row = rows.setdefault(m, [Decimal(0), 0])
        row[0] += Decimal(a or 0)
        row[1] += c
    return [{"method": m, "amount": f(a), "count": c} for m, (a, c) in rows.items()]


def refunds(start, end):
    s, e = dt_range(start, end)
    return Decimal(db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.paid_at >= s, Payment.paid_at < e, Payment.is_refund.is_(True)).scalar() or 0)


# ---------------------------------------------------------------- Dépenses
def expenses_total(start, end):
    return Decimal(db.session.query(func.coalesce(func.sum(Expense.amount), 0)).filter(
        Expense.expense_date >= start, Expense.expense_date < end,
        Expense.status == ExpenseStatus.APPROVED).scalar() or 0)


def expenses_by_category(start, end):
    rows = (db.session.query(ExpenseCategory.id, ExpenseCategory.name, ExpenseCategory.group,
                             ExpenseCategory.monthly_budget,
                             func.sum(Expense.amount), func.count(Expense.id))
            .join(Expense, Expense.category_id == ExpenseCategory.id)
            .filter(Expense.expense_date >= start, Expense.expense_date < end,
                    Expense.status == ExpenseStatus.APPROVED)
            .group_by(ExpenseCategory.id).order_by(func.sum(Expense.amount).desc()).all())
    total = sum((Decimal(r[4] or 0) for r in rows), Decimal(0))
    return [{
        "category_id": r[0], "category": r[1], "group": r[2],
        "monthly_budget": f(r[3]) if r[3] is not None else None,
        "amount": f(r[4]), "count": r[5],
        "percentage": f(Decimal(r[4]) / total * 100) if total else 0,
    } for r in rows]


def expenses_by_group(start, end):
    out = defaultdict(Decimal)
    for row in expenses_by_category(start, end):
        out[row["group"]] += Decimal(str(row["amount"]))
    return {k: f(v) for k, v in out.items()}


# ---------------------------------------------------------------- Occupation
def _overlap_nights(r_in, r_out, start, end):
    a, b = max(r_in, start), min(r_out, end)
    return max((b - a).days, 0)


def occupancy(start, end, acc_type=None):
    """Taux d'occupation, nuits vendues, prix moyen (ADR) et RevPAR sur la période."""
    days = (end - start).days
    acc_q = Accommodation.query.filter(Accommodation.is_active.is_(True))
    if acc_type:
        acc_q = acc_q.filter(Accommodation.type == acc_type)
    acc_count = acc_q.count()
    available_nights = acc_count * days
    res_q = Reservation.query.join(Accommodation).filter(
        Reservation.status.in_(SOLD_STATUSES),
        Reservation.check_in < end, Reservation.check_out > start)
    if acc_type:
        res_q = res_q.filter(Accommodation.type == acc_type)
    nights_sold, room_revenue = 0, Decimal(0)
    for r in res_q.all():
        n = _overlap_nights(r.check_in, r.check_out, start, end)
        nights_sold += n
        if r.nights:
            room_revenue += Decimal(r.accommodation_amount) * n / r.nights
    return {
        "accommodations": acc_count,
        "available_nights": available_nights,
        "nights_sold": nights_sold,
        "occupancy_rate": f(Decimal(nights_sold) / available_nights * 100) if available_nights else 0,
        "accommodation_revenue": f(room_revenue),
        "adr": f(room_revenue / nights_sold) if nights_sold else 0,          # prix moyen par nuit vendue
        "revpar": f(room_revenue / available_nights) if available_nights else 0,  # revenu par hébergement disponible
    }


def accommodation_performance(start, end, limit=None):
    rows = []
    days = (end - start).days
    for acc in Accommodation.query.filter(Accommodation.is_active.is_(True)).all():
        nights, revenue, count = 0, Decimal(0), 0
        for r in acc.reservations.filter(Reservation.status.in_(SOLD_STATUSES),
                                         Reservation.check_in < end, Reservation.check_out > start):
            n = _overlap_nights(r.check_in, r.check_out, start, end)
            nights += n
            count += 1
            if r.nights:
                revenue += Decimal(r.accommodation_amount) * n / r.nights
        expenses = Decimal(db.session.query(func.coalesce(func.sum(Expense.amount), 0)).filter(
            Expense.accommodation_id == acc.id, Expense.status == ExpenseStatus.APPROVED,
            Expense.expense_date >= start, Expense.expense_date < end).scalar() or 0)
        rows.append({
            "accommodation_id": acc.id, "code": acc.code, "name": acc.name, "type": acc.type,
            "reservations": count, "nights_sold": nights,
            "occupancy_rate": f(Decimal(nights) / days * 100) if days else 0,
            "revenue": f(revenue), "direct_expenses": f(expenses), "margin": f(revenue - expenses),
        })
    rows.sort(key=lambda x: x["revenue"], reverse=True)
    return rows[:limit] if limit else rows


# ---------------------------------------------------------------- Réservations
def reservations_summary(start, end, user_id=None):
    s, e = dt_range(start, end)
    q = Reservation.query.filter(Reservation.created_at >= s, Reservation.created_at < e)
    if user_id:
        q = q.filter(Reservation.created_by_id == user_id)
    by_status = dict(q.with_entities(Reservation.status, func.count(Reservation.id))
                     .group_by(Reservation.status).all())
    by_source = dict(q.with_entities(Reservation.source, func.count(Reservation.id))
                     .group_by(Reservation.source).all())
    invoiced = Decimal(db.session.query(func.coalesce(func.sum(Reservation.total_amount), 0)).filter(
        Reservation.status.in_(SOLD_STATUSES), Reservation.check_in >= start,
        Reservation.check_in < end).scalar() or 0)
    return {
        "created": sum(by_status.values()),
        "by_status": {st: by_status.get(st, 0) for st in ReservationStatus.ALL},
        "by_source": by_source,
        "invoiced_amount": f(invoiced),
    }


def charges_by_category(start, end):
    s, e = dt_range(start, end)
    rows = (db.session.query(ReservationCharge.category, func.sum(ReservationCharge.total))
            .join(Reservation).filter(Reservation.status != ReservationStatus.CANCELLED,
                                      ReservationCharge.created_at >= s, ReservationCharge.created_at < e)
            .group_by(ReservationCharge.category).all())
    out = {c: Decimal(a or 0) for c, a in rows}
    cash = minibar_cash_total(start, end)
    if cash:
        out["minibar"] = out.get("minibar", Decimal(0)) + cash
    return {c: f(a) for c, a in out.items()}


def minibar_summary(start, end):
    """Activité minibar : ventes (comptant + sur la chambre), coût d'achat des produits vendus, marge brute."""
    s, e = dt_range(start, end)
    rows = (db.session.query(MinibarSale.mode, func.count(MinibarSale.id),
                             func.coalesce(func.sum(MinibarSale.total_amount), 0),
                             func.coalesce(func.sum(MinibarSale.cost_amount), 0))
            .filter(MinibarSale.sold_at >= s, MinibarSale.sold_at < e,
                    MinibarSale.status == MinibarSaleStatus.VALID)
            .group_by(MinibarSale.mode).all())
    by_mode = {m: {"count": c, "amount": Decimal(a), "cost": Decimal(k)} for m, c, a, k in rows}
    sales = sum((v["amount"] for v in by_mode.values()), Decimal(0))
    cost = sum((v["cost"] for v in by_mode.values()), Decimal(0))
    return {
        "sales_count": sum(v["count"] for v in by_mode.values()),
        "sales": f(sales),
        "cash_sales": f(by_mode.get(MinibarSaleMode.CASH, {}).get("amount", 0)),
        "room_sales": f(by_mode.get(MinibarSaleMode.ROOM, {}).get("amount", 0)),
        "cost_of_goods": f(cost),
        "gross_margin": f(sales - cost),
        "margin_rate": f((sales - cost) / sales * 100) if sales else 0,
    }


def outstanding_balances():
    """Réservations actives ou terminées avec un solde restant dû."""
    rows = Reservation.query.filter(
        Reservation.status.in_(SOLD_STATUSES),
        Reservation.total_amount > Reservation.amount_paid,
    ).order_by(Reservation.check_out).all()
    return {
        "count": len(rows),
        "total": f(sum((r.balance for r in rows), Decimal(0))),
        "items": [r.to_dict() for r in rows[:50]],
    }


# ---------------------------------------------------------------- Comptabilité
def profit_and_loss(start, end):
    revenue = revenue_collected(start, end)
    refund = refunds(start, end)
    expenses = expenses_total(start, end)
    net = revenue - expenses
    gross = revenue - refund  # encaissements bruts (hors remboursements)
    return {
        "period": {"start": start.isoformat(), "end": (end - timedelta(days=1)).isoformat()},
        "revenue": {
            "gross_collected": f(gross),
            "refunds": f(-refund),
            "net_collected": f(revenue),
            "by_method": revenue_by_method(start, end),
            "services": charges_by_category(start, end),
        },
        "minibar": minibar_summary(start, end),
        "expenses": {
            "total": f(expenses),
            "by_category": expenses_by_category(start, end),
            "by_group": expenses_by_group(start, end),
        },
        "net_result": f(net),
        "is_profitable": net >= 0,
        "result_label": "BÉNÉFICE" if net > 0 else ("PERTE" if net < 0 else "ÉQUILIBRE"),
        "margin_rate": f(net / revenue * 100) if revenue else 0,
    }


def monthly_series(year):
    series = []
    cumulative = Decimal(0)
    for m in range(1, 13):
        s, e = month_bounds(year, m)
        rev, exp = revenue_collected(s, e), expenses_total(s, e)
        cumulative += rev - exp
        occ = occupancy(s, e)
        series.append({
            "month": m, "label": MONTHS_FR[m - 1],
            "revenue": f(rev), "expenses": f(exp), "net_result": f(rev - exp),
            "cumulative_result": f(cumulative),
            "is_profitable": rev - exp >= 0,
            "occupancy_rate": occ["occupancy_rate"], "nights_sold": occ["nights_sold"],
        })
    return series


def compare(current, previous):
    if not previous:
        return None
    return f((Decimal(str(current)) - Decimal(str(previous))) / abs(Decimal(str(previous))) * 100)


# ---------------------------------------------------------------- Opérationnel (jour)
def today_operations(day=None):
    day = day or date.today()
    from .reservation_service import live_room, sync_live_statuses
    stays = sync_live_statuses(day)  # statuts recalculés à partir des séjours du jour
    arrivals = Reservation.query.filter(Reservation.check_in == day,
                                        Reservation.status.in_((ReservationStatus.PENDING, ReservationStatus.CONFIRMED)))
    departures = Reservation.query.filter(Reservation.check_out == day,
                                          Reservation.status == ReservationStatus.CHECKED_IN)
    in_house = Reservation.query.filter(Reservation.status == ReservationStatus.CHECKED_IN)
    late_checkouts = Reservation.query.filter(Reservation.check_out < day,
                                              Reservation.status == ReservationStatus.CHECKED_IN)
    no_shows = Reservation.query.filter(Reservation.check_in < day,
                                        Reservation.status.in_((ReservationStatus.PENDING, ReservationStatus.CONFIRMED)))
    pending_online = Reservation.query.filter(Reservation.status == ReservationStatus.PENDING,
                                              Reservation.source == "en_ligne")
    status_counts = dict(db.session.query(Accommodation.status, func.count(Accommodation.id))
                         .filter(Accommodation.is_active.is_(True)).group_by(Accommodation.status).all())
    guests = db.session.query(func.coalesce(func.sum(Reservation.adults + Reservation.children), 0)).filter(
        Reservation.status == ReservationStatus.CHECKED_IN).scalar()
    return {
        "date": day.isoformat(),
        "arrivals": [r.to_dict() for r in arrivals.order_by(Reservation.expected_arrival_time).all()],
        "departures": [r.to_dict() for r in departures.all()],
        "in_house": [r.to_dict() for r in in_house.order_by(Reservation.check_out).all()],
        "late_checkouts": [r.to_dict() for r in late_checkouts.all()],
        "possible_no_shows": [r.to_dict() for r in no_shows.all()],
        "pending_online_reservations": [r.to_dict() for r in pending_online.order_by(Reservation.created_at).all()],
        "guests_in_house": int(guests or 0),
        "accommodation_status": {s: status_counts.get(s, 0) for s in AccommodationStatus.ALL},
        "to_clean": [{"id": a.id, "code": a.code, "name": a.name} for a in
                     Accommodation.query.filter_by(status=AccommodationStatus.CLEANING, is_active=True).all()],
        "available_tonight": available_count(day, day + timedelta(days=1)),
        "accommodations": [live_room(a, stays.get(a.id)) for a in
                           Accommodation.query.filter_by(is_active=True).order_by(Accommodation.code)],
    }


def available_count(start, end):
    from .reservation_service import available_accommodations
    return available_accommodations(start, end).count()


def serialize_cell(v):
    if v is None:
        return ""
    if isinstance(v, Decimal):
        return f"{v:.2f}".replace(".", ",")
    if isinstance(v, datetime):
        from app.models.base import to_local
        return to_local(v).strftime("%d/%m/%Y %H:%M")
    if isinstance(v, date):
        return v.strftime("%d/%m/%Y")
    return v
