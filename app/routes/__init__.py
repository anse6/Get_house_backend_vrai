from .auth import bp as auth_bp
from .users import bp as users_bp
from .company import bp as company_bp
from .accommodations import bp as accommodations_bp
from .clients import bp as clients_bp
from .reservations import bp as reservations_bp
from .payments import bp as payments_bp
from .expenses import bp as expenses_bp
from .dashboard import bp as dashboard_bp
from .reports import bp as reports_bp
from .accounting import bp as accounting_bp
from .activity import bp as activity_bp
from .public import bp as public_bp
from .contact import bp as contact_bp
from .minibar import bp as minibar_bp

ALL_BLUEPRINTS = [
    auth_bp, users_bp, company_bp, accommodations_bp, clients_bp, reservations_bp,
    payments_bp, expenses_bp, dashboard_bp, reports_bp, accounting_bp, activity_bp, public_bp, contact_bp,
    minibar_bp,
]
