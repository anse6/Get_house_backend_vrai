from datetime import date, timedelta

from flask import Blueprint
from sqlalchemy import func

from app.extensions import db
from app.models import (
    Accommodation, AccommodationType, ActivityLog, Client, Expense, ExpenseStatus, Reservation, ReservationStatus,
    Role, User,
)
from app.services import stats_service as st
from app.utils.decorators import current_user, roles_required
from app.utils.helpers import month_bounds, period_from_request
from app.utils.responses import ok

bp = Blueprint("dashboard", __name__, url_prefix="/api/dashboard")


def staff_performance(start, end):
    rows = []
    for u in User.query.filter(User.role.in_(Role.ALL)).order_by(User.role, User.first_name).all():
        collected = st.revenue_collected(start, end, u.id)
        s, e = st.dt_range(start, end)
        created = Reservation.query.filter(Reservation.created_by_id == u.id, Reservation.created_at >= s,
                                           Reservation.created_at < e).count()
        check_ins = Reservation.query.filter(Reservation.checked_in_by_id == u.id,
                                             Reservation.actual_check_in_at >= s,
                                             Reservation.actual_check_in_at < e).count()
        rows.append({"user_id": u.id, "name": u.full_name, "role": u.role, "is_active": u.is_active,
                     "collected": st.f(collected), "reservations_created": created, "check_ins": check_ins,
                     "last_login_at": u.last_login_at.isoformat() + "Z" if u.last_login_at else None})
    return rows


def last_days_revenue(days=7):
    today = date.today()
    out = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        out.append({"date": d.isoformat(), "revenue": st.f(st.revenue_collected(d, d + timedelta(days=1))),
                    "expenses": st.f(st.expenses_total(d, d + timedelta(days=1)))})
    return out


@bp.get("/admin")
@roles_required(*Role.MANAGERS)
def admin_dashboard():
    """Vue complète pour le propriétaire et les administrateurs.
    Période : mois en cours par défaut, ou ?year=&month= / ?start=&end=."""
    start, end = period_from_request()
    length = end - start
    prev_start, prev_end = start - length, start
    if start.day == 1 and (end - timedelta(days=1)).month == start.month:  # mois civil -> mois précédent
        py, pm = (start.year, start.month - 1) if start.month > 1 else (start.year - 1, 12)
        prev_start, prev_end = month_bounds(py, pm)

    pnl = st.profit_and_loss(start, end)
    prev = st.profit_and_loss(prev_start, prev_end)
    occ = st.occupancy(start, end)
    prev_occ = st.occupancy(prev_start, prev_end)
    today = date.today()
    ops = st.today_operations(today)

    acc_by_type = dict(db.session.query(Accommodation.type, func.count(Accommodation.id))
                       .filter(Accommodation.is_active.is_(True)).group_by(Accommodation.type).all())
    staff_by_role = dict(db.session.query(User.role, func.count(User.id))
                         .filter(User.is_active.is_(True)).group_by(User.role).all())
    s, e = st.dt_range(start, end)
    new_clients = Client.query.filter(Client.created_at >= s, Client.created_at < e).count()
    pending_expenses = Expense.query.filter_by(status=ExpenseStatus.PENDING).order_by(Expense.created_at).all()

    return ok({
        "period": {"start": start.isoformat(), "end": (end - timedelta(days=1)).isoformat()},
        "kpis": {
            "revenue": pnl["revenue"]["net_collected"],
            "revenue_change_pct": st.compare(pnl["revenue"]["net_collected"], prev["revenue"]["net_collected"]),
            "expenses": pnl["expenses"]["total"],
            "expenses_change_pct": st.compare(pnl["expenses"]["total"], prev["expenses"]["total"]),
            "net_result": pnl["net_result"],
            "net_result_change_pct": st.compare(pnl["net_result"], prev["net_result"]),
            "result_label": pnl["result_label"],
            "is_profitable": pnl["is_profitable"],
            "margin_rate": pnl["margin_rate"],
            "occupancy_rate": occ["occupancy_rate"],
            "occupancy_change_pts": round(occ["occupancy_rate"] - prev_occ["occupancy_rate"], 2),
            "adr": occ["adr"], "revpar": occ["revpar"], "nights_sold": occ["nights_sold"],
            "invoiced_amount": st.reservations_summary(start, end)["invoiced_amount"],
        },
        "today": {
            "arrivals": len(ops["arrivals"]), "departures": len(ops["departures"]),
            "in_house": len(ops["in_house"]), "guests_in_house": ops["guests_in_house"],
            "available_tonight": ops["available_tonight"], "to_clean": len(ops["to_clean"]),
            "late_checkouts": len(ops["late_checkouts"]),
            "pending_online_reservations": len(ops["pending_online_reservations"]),
            "revenue_today": st.f(st.revenue_collected(today, today + timedelta(days=1))),
            "accommodation_status": ops["accommodation_status"],
            "accommodations": ops["accommodations"],
        },
        "inventory": {
            "accommodations_by_type": acc_by_type,
            "accommodations_total": sum(acc_by_type.values()),
            "clients_total": Client.query.count(),
            "new_clients": new_clients,
            "staff_by_role": staff_by_role,
        },
        "reservations": st.reservations_summary(start, end),
        "occupancy_by_type": {t: st.occupancy(start, end, t) for t in AccommodationType.ALL},
        "outstanding_balances": st.outstanding_balances(),
        "pending_expenses": {"count": len(pending_expenses),
                             "total": st.f(sum(x.amount for x in pending_expenses)),
                             "items": [x.to_dict() for x in pending_expenses[:20]]},
        "charts": {
            "monthly": st.monthly_series(start.year),
            "last_7_days": last_days_revenue(7),
            "revenue_by_method": pnl["revenue"]["by_method"],
            "expenses_by_category": pnl["expenses"]["by_category"],
            "reservations_by_source": st.reservations_summary(start, end)["by_source"],
            "services_revenue": pnl["revenue"]["services"],
        },
        "top_accommodations": st.accommodation_performance(start, end, limit=5),
        "staff_performance": staff_performance(start, end),
        "operations": {k: ops[k] for k in ("arrivals", "departures", "late_checkouts",
                                           "pending_online_reservations", "to_clean")},
        "recent_reservations": [r.to_dict() for r in
                                Reservation.query.order_by(Reservation.created_at.desc()).limit(10)],
        "recent_activity": [a.to_dict() for a in ActivityLog.query.order_by(ActivityLog.created_at.desc()).limit(15)],
    })


def personal_stats(user_id, start, end):
    """Statistiques personnelles d'un membre du personnel sur [start, end[."""
    s, e = st.dt_range(start, end)
    created_q = Reservation.query.filter(Reservation.created_by_id == user_id,
                                         Reservation.created_at >= s, Reservation.created_at < e)
    nights = sum(r.nights or 0 for r in created_q.filter(Reservation.status.in_(st.SOLD_STATUSES)))
    return {
        "reservations_created": created_q.count(),
        "nights_sold": nights,
        "check_ins": Reservation.query.filter(Reservation.checked_in_by_id == user_id,
                                              Reservation.actual_check_in_at >= s,
                                              Reservation.actual_check_in_at < e).count(),
        "check_outs": Reservation.query.filter(Reservation.checked_out_by_id == user_id,
                                               Reservation.actual_check_out_at >= s,
                                               Reservation.actual_check_out_at < e).count(),
        "cancellations": created_q.filter(Reservation.status == ReservationStatus.CANCELLED).count(),
        "collected": st.f(st.revenue_collected(start, end, user_id)),
        "by_method": st.revenue_by_method(start, end, user_id),
    }


@bp.get("/receptionist")
@roles_required()
def receptionist_dashboard():
    """Tableau de bord opérationnel de la réception (accessible à tous les rôles)."""
    me = current_user()
    today = date.today()
    tomorrow = today + timedelta(days=1)
    ops = st.today_operations(today)
    upcoming = Reservation.query.filter(
        Reservation.check_in > today, Reservation.check_in <= today + timedelta(days=7),
        Reservation.status.in_((ReservationStatus.PENDING, ReservationStatus.CONFIRMED)),
    ).order_by(Reservation.check_in).all()
    s, e = st.dt_range(today, tomorrow)
    my_res_today = Reservation.query.filter(Reservation.created_by_id == me.id, Reservation.created_at >= s,
                                            Reservation.created_at < e).count()
    my_pending_exp = Expense.query.filter_by(created_by_id=me.id, status=ExpenseStatus.PENDING).all()
    return ok({
        "user": {"id": me.id, "name": me.full_name, "role": me.role},
        "date": today.isoformat(),
        "counters": {
            "arrivals": len(ops["arrivals"]), "departures": len(ops["departures"]),
            "in_house": len(ops["in_house"]), "guests_in_house": ops["guests_in_house"],
            "available_tonight": ops["available_tonight"], "to_clean": len(ops["to_clean"]),
            "late_checkouts": len(ops["late_checkouts"]),
            "pending_online_reservations": len(ops["pending_online_reservations"]),
            "upcoming_7_days": len(upcoming),
        },
        "my_cash_today": {
            "total": st.f(st.revenue_collected(today, tomorrow, me.id)),
            "by_method": st.revenue_by_method(today, tomorrow, me.id),
            "reservations_created": my_res_today,
        },
        "my_stats": {
            "today": personal_stats(me.id, today, tomorrow),
            "week": personal_stats(me.id, today - timedelta(days=today.weekday()), tomorrow),
            "month": personal_stats(me.id, today.replace(day=1), tomorrow),
        },
        "my_last_7_days": [
            {"date": (today - timedelta(days=i)).isoformat(),
             "collected": st.f(st.revenue_collected(today - timedelta(days=i), today - timedelta(days=i - 1), me.id))}
            for i in range(6, -1, -1)
        ],
        "accommodation_status": ops["accommodation_status"],
        "accommodations": ops["accommodations"],
        "arrivals": ops["arrivals"],
        "departures": ops["departures"],
        "in_house": ops["in_house"],
        "late_checkouts": ops["late_checkouts"],
        "possible_no_shows": ops["possible_no_shows"],
        "pending_online_reservations": ops["pending_online_reservations"],
        "to_clean": ops["to_clean"],
        "upcoming_arrivals": [r.to_dict() for r in upcoming],
        "unpaid_in_house": [r.to_dict() for r in Reservation.query.filter(
            Reservation.status == ReservationStatus.CHECKED_IN,
            Reservation.amount_paid < Reservation.total_amount).all()],
        "my_pending_expenses": [x.to_dict() for x in my_pending_exp],
    })
