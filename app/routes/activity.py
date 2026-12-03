from flask import Blueprint, request

from app.models import ActivityLog, Role
from app.utils.decorators import roles_required
from app.utils.responses import paginate
from app.utils.validators import parse_date

bp = Blueprint("activity", __name__, url_prefix="/api/activity-logs")


@bp.get("")
@roles_required(*Role.MANAGERS)
def list_logs():
    from datetime import datetime, time, timedelta
    q = ActivityLog.query
    a = request.args
    if uid := a.get("user_id", type=int):
        q = q.filter(ActivityLog.user_id == uid)
    if ent := a.get("entity"):
        q = q.filter(ActivityLog.entity == ent)
    if act := a.get("action"):
        q = q.filter(ActivityLog.action == act)
    if d := parse_date(a.get("start"), "start"):
        q = q.filter(ActivityLog.created_at >= datetime.combine(d, time.min))
    if d := parse_date(a.get("end"), "end"):
        q = q.filter(ActivityLog.created_at < datetime.combine(d + timedelta(days=1), time.min))
    return paginate(q.order_by(ActivityLog.created_at.desc()))
