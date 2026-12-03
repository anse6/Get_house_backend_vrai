"""Données de démonstration complètes (commande `flask seed-full`).

Crée les comptes, les 6 hébergements présentés sur le site et environ 5 mois d'activité
(réservations, paiements, services, dépenses) pour que les tableaux de bord soient parlants.
"""
import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import click

from .extensions import db
from .models import (
    Accommodation, AccommodationStatus, Client, Company, Expense, ExpenseCategory, ExpenseStatus,
    Payment, Reservation, ReservationCharge, ReservationStatus as S, Role, User,
)
from .services.reservation_service import next_invoice_number, recalculate, refresh_paid
from .utils.helpers import generate_code

ACCOUNTS = [
    ("proprietaire@stmichaels.cm", "Michel", "Ngono", Role.SUPERADMIN, "Admin2026!"),
    ("gerant@stmichaels.cm", "Aline", "Mbarga", Role.ADMIN, "Gerant2026!"),
    ("reception@stmichaels.cm", "Grace", "Fotso", Role.RECEPTIONIST, "Reception2026!"),
    ("reception2@stmichaels.cm", "Paul", "Essomba", Role.RECEPTIONIST, "Reception2026!"),
]

UNITS = [
    dict(type="appartement", code="APP-1", name="Appartement 1 · St. Ann", category="T2", bedrooms=1,
         kitchens=1, living_rooms=1, max_adults=4, max_children=2, surface_m2=45, price_per_night=150000,
         price_per_week=900000, price_per_month=3200000, caution_amount=100000, has_kitchen_equipped=True,
         has_fridge=True, has_washing_machine=True, is_featured=True),
    dict(type="appartement", code="APP-2", name="Appartement 2 · St. Ann", category="T2", bedrooms=1,
         kitchens=1, living_rooms=1, max_adults=4, max_children=2, surface_m2=40, price_per_night=140000,
         price_per_week=850000, price_per_month=3000000, caution_amount=100000, has_kitchen_equipped=True,
         has_fridge=True),
    dict(type="chambre", code="STD-1", name="Chambre Standard 1 · St. Rita", category="standard",
         max_adults=2, surface_m2=20, price_per_night=100000),
    dict(type="chambre", code="STD-2", name="Chambre Standard 2 · St. Gabriel", category="standard",
         max_adults=2, surface_m2=20, price_per_night=95000),
    dict(type="chambre", code="AUT-1", name="Chambre Autonome 1 · St. Joseph", category="confort",
         max_adults=2, max_children=1, surface_m2=24, price_per_night=120000, has_desk=True),
    dict(type="chambre", code="AUT-2", name="Chambre Autonome 2 · St. Joseph", category="confort",
         max_adults=2, max_children=1, surface_m2=24, price_per_night=115000, has_desk=True),
]

FIRST = ["Jean", "Marie", "Paul", "Brigitte", "Samuel", "Estelle", "Patrick", "Sandrine", "Hervé", "Nadège",
         "Olivier", "Carine", "Franck", "Laure", "Thierry", "Josiane", "Emmanuel", "Clarisse", "David", "Ruth"]
LAST = ["Atangana", "Kamga", "Nkoulou", "Tchoumi", "Ndjock", "Manga", "Owona", "Abena", "Dupont", "Smith",
        "Mvondo", "Nana", "Ekambi", "Fouda", "Ngassa", "Talla", "Onana", "Kotto", "Bella", "Ayissi"]
COUNTRIES = ["Cameroun"] * 7 + ["France", "Nigeria", "Gabon", "Belgique", "Canada", "États-Unis"]
SOURCES = ["comptoir"] * 4 + ["en_ligne"] * 3 + ["telephone", "whatsapp", "whatsapp", "agence", "plateforme"]
METHODS = ["especes"] * 4 + ["orange_money"] * 3 + ["mtn_momo"] * 3 + ["carte", "virement"]


def run_seed(seed_categories):
    rnd = random.Random(2026)
    today = date.today()
    now = datetime.now()
    db.create_all()
    seed_categories()

    if Reservation.query.count():
        raise click.ClickException("La base contient déjà des réservations : seed-full ne s'utilise que sur une base vide.")

    c = Company.get()
    for k, v in dict(name="St. Michael's Square", legal_name="St Michael Square Apartments",
                     slogan="Appartements et chambres préparés avec soin", city="Yaoundé",
                     address="Simbock, Yaoundé", country="Cameroun", phone="+237 123 456 789",
                     email="reservations@stmichaelssquare.cm", whatsapp="+237 123 456 789",
                     check_in_time="14:00", check_out_time="12:00", invoice_prefix="SMS").items():
        setattr(c, k, v)

    users = {}
    for email, fn, ln, role, pwd in ACCOUNTS:
        u = User.query.filter_by(email=email).first()
        if not u:
            u = User(email=email, first_name=fn, last_name=ln, role=role,
                     phone=f"+237 6{rnd.randint(50, 99)} {rnd.randint(100, 999)} {rnd.randint(100, 999)}",
                     hire_date=today - timedelta(days=400))
            u.set_password(pwd)
            db.session.add(u)
        users.setdefault(role, []).append(u)
    db.session.flush()

    accs = []
    for d in UNITS:
        a = Accommodation.query.filter_by(code=d["code"]).first()
        if not a:
            a = Accommodation(**d, has_air_conditioning=True, has_tv=True, has_balcony=True, has_parking=True,
                              has_generator=True, double_beds=1, bed_type="queen", other_amenities=[])
            db.session.add(a)
        accs.append(a)
    db.session.flush()

    clients = []
    for i in range(36):
        cl = Client(first_name=rnd.choice(FIRST), last_name=rnd.choice(LAST),
                    phone=f"+237 6{rnd.randint(50, 99)} {rnd.randint(100, 999)} {i:03d}",
                    email=f"client{i}@exemple.cm", nationality=rnd.choice(COUNTRIES), city="Yaoundé",
                    is_vip=i % 11 == 0, id_type="CNI", id_number=str(rnd.randint(10 ** 8, 10 ** 9)))
        db.session.add(cl)
        clients.append(cl)
    db.session.flush()

    staff = users[Role.RECEPTIONIST] + users[Role.ADMIN]
    start_hist = (today.replace(day=1) - timedelta(days=150)).replace(day=1)
    month_factor = [0.25, 0.55, 0.7, 0.45, 0.8, 0.6]

    def dt(d, h=None):
        return min(datetime.combine(d, time(h if h is not None else rnd.randint(8, 20), rnd.randint(0, 59))), now)

    def pay(r, amount, when, user):
        if amount <= 0:
            return
        db.session.add(Payment(receipt_number=generate_code("REC"), reservation=r, amount=Decimal(amount),
                               method=rnd.choice(METHODS), paid_at=when, received_by_id=user.id))
        db.session.flush()
        refresh_paid(r)

    n_res = 0
    for a in accs:
        d = start_hist + timedelta(days=rnd.randint(0, 4))
        in_house = False
        while d < today + timedelta(days=35):
            idx = (d.year - start_hist.year) * 12 + d.month - start_hist.month
            if rnd.random() > month_factor[min(idx, len(month_factor) - 1)]:
                d += timedelta(days=rnd.randint(1, 5))
                continue
            nights = rnd.choice([1, 1, 2, 2, 3, 3, 4, 5, 7] if a.type == "chambre" else [2, 3, 4, 5, 7, 7, 10])
            ci, co = d, d + timedelta(days=nights)
            current = ci <= today < co
            if current and in_house:
                d = co
                continue
            user = rnd.choice(staff)
            src = rnd.choice(SOURCES)
            r = Reservation(reference=generate_code("RES"), accommodation=a, client=rnd.choice(clients),
                            check_in=ci, check_out=co, adults=rnd.randint(1, a.max_adults), children=0,
                            source=src, status=S.CONFIRMED, nightly_rate=0, nights=0,
                            created_by_id=None if src == "en_ligne" else user.id)
            db.session.add(r)
            db.session.flush()
            if rnd.random() < 0.3:
                qty, price = rnd.randint(1, 4), Decimal(rnd.choice([3000, 5000, 7500, 15000]))
                r.charges.append(ReservationCharge(
                    category=rnd.choice(["restaurant", "bar", "blanchisserie", "transport", "petit_dejeuner"]),
                    description="Service à la demande", quantity=qty, unit_price=price, total=price * qty,
                    charged_at=dt(ci), created_by_id=user.id))
                db.session.flush()
            recalculate(r)
            r.created_at = dt(ci - timedelta(days=rnd.randint(1, 20)))
            total = r.total_amount
            if co <= today and not (co == today and rnd.random() < 0.5):   # séjour terminé
                roll = rnd.random()
                if roll < 0.08:
                    r.status, r.cancelled_at, r.cancellation_reason = S.CANCELLED, r.created_at, "Changement de programme"
                elif roll < 0.12:
                    r.status = S.NO_SHOW
                else:
                    pay(r, (total * Decimal("0.5")).quantize(Decimal(1)), dt(ci, 15), user)
                    pay(r, total - r.amount_paid, dt(co, 11), user)
                    r.status = S.CHECKED_OUT
                    r.actual_check_in_at, r.actual_check_out_at = dt(ci, 15), dt(co, 11)
                    r.checked_in_by_id = r.checked_out_by_id = user.id
                    r.invoice_number = next_invoice_number()
                    db.session.flush()
            elif ci <= today:                                              # client présent
                in_house = True
                r.status = S.CHECKED_IN
                r.actual_check_in_at, r.checked_in_by_id = dt(ci, 15), user.id
                pay(r, (total * Decimal(rnd.choice(["0.3", "0.5", "1"]))).quantize(Decimal(1)), dt(ci, 15), user)
                a.status = AccommodationStatus.OCCUPIED
            else:                                                          # à venir
                r.created_at = now - timedelta(hours=rnd.randint(1, 96))
                if src == "en_ligne" and rnd.random() < 0.5:
                    r.status = S.PENDING
                elif rnd.random() < 0.4:
                    pay(r, (total * Decimal("0.3")).quantize(Decimal(1)), r.created_at, user)
                if ci == today and a.status == AccommodationStatus.AVAILABLE:
                    a.status = AccommodationStatus.RESERVED
            n_res += 1
            d = co + timedelta(days=rnd.randint(0, 3))
    for a in accs:
        if a.status == AccommodationStatus.AVAILABLE:
            a.status = AccommodationStatus.CLEANING
            break

    cats = {x.name: x for x in ExpenseCategory.query.all()}
    budgets = {"Salaires": 1200000, "Électricité (ENEO)": 180000, "Eau (CAMWATER)": 40000,
               "Internet / Téléphone": 60000, "Abonnement TV (Canal+)": 30000, "Produits d'entretien": 80000,
               "Carburant groupe électrogène": 150000, "Réparations et maintenance": 150000}
    for name, b in budgets.items():
        cats[name].monthly_budget = b
    manager = users[Role.ADMIN][0]
    n_exp = 0
    m = start_hist
    while m <= today:
        def exp(name, amount, day, title=None, supplier=None):
            nonlocal n_exp
            d = m.replace(day=min(day, 28))
            if d > today:
                return
            db.session.add(Expense(reference=generate_code("DEP"), category_id=cats[name].id, title=title or name,
                                   amount=Decimal(amount), expense_date=d, supplier=supplier,
                                   payment_method=rnd.choice(["especes", "virement", "orange_money"]),
                                   status=ExpenseStatus.APPROVED, created_by_id=manager.id,
                                   approved_by_id=manager.id, is_recurring=name in budgets))
            n_exp += 1
        exp("Salaires", 1200000, 28, "Salaires du personnel")
        exp("CNPS / charges sociales", 210000, 28, supplier="CNPS")
        exp("Électricité (ENEO)", rnd.randint(140, 230) * 1000, 10, supplier="ENEO")
        exp("Eau (CAMWATER)", rnd.randint(28, 50) * 1000, 12, supplier="CAMWATER")
        exp("Internet / Téléphone", 60000, 5, supplier="Orange Cameroun")
        exp("Abonnement TV (Canal+)", 30000, 3, supplier="Canal+")
        exp("Carburant groupe électrogène", rnd.randint(90, 220) * 1000, 15, supplier="Tradex")
        exp("Produits d'entretien", rnd.randint(50, 110) * 1000, 7, supplier="Mahima")
        exp("Linge et literie", rnd.randint(20, 80) * 1000, 18)
        exp("Commissions plateformes", rnd.randint(60, 200) * 1000, 25, supplier="Booking.com")
        if rnd.random() < 0.6:
            exp("Réparations et maintenance", rnd.randint(40, 300) * 1000, 20, "Réparation climatiseur")
        if m == start_hist:
            exp("Achat de mobilier / équipements", 4800000, 14, "Mobilier salon APP-2 + 4 climatiseurs")
        m = (m + timedelta(days=32)).replace(day=1)

    rec = users[Role.RECEPTIONIST][0]
    for title, amount in [("Achat ampoules", 12000), ("Taxi course fournisseur", 5000)]:
        db.session.add(Expense(reference=generate_code("DEP"), category_id=cats["Divers"].id, title=title,
                               amount=Decimal(amount), expense_date=today, payment_method="especes",
                               status=ExpenseStatus.PENDING, created_by_id=rec.id))
    db.session.commit()

    click.echo(f"Démo prête : {len(accs)} hébergements, {len(clients)} clients, {n_res} réservations, {n_exp} dépenses.")
    click.echo("Comptes de démonstration :")
    for email, _fn, _ln, role, pwd in ACCOUNTS:
        click.echo(f"  {role:<13} {email:<28} {pwd}")
