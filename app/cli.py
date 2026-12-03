import getpass
from datetime import date, timedelta

import click

from .extensions import db
from .models import Accommodation, Company, ExpenseCategory, Role, User


def seed_categories():
    from .routes.expenses import DEFAULT_CATEGORIES
    added = 0
    for name, group in DEFAULT_CATEGORIES:
        if not ExpenseCategory.query.filter_by(name=name).first():
            db.session.add(ExpenseCategory(name=name, group=group))
            added += 1
    db.session.commit()
    return added


def add_missing_columns():
    """create_all() ne modifie pas une table existante : ajoute les colonnes manquantes (SQLite/PostgreSQL/MySQL)."""
    from sqlalchemy import inspect, text
    insp = inspect(db.engine)
    added = []
    for table in db.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            ddl = f"ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(db.engine.dialect)}"
            if col.server_default is not None:
                default = col.server_default.arg
                default = default.compile(db.engine) if hasattr(default, "compile") else f"'{default}'"
                ddl += f" DEFAULT {default}"
                if not col.nullable:
                    ddl += " NOT NULL"
            db.session.execute(text(ddl))
            added.append(f"{table.name}.{col.name}")
    db.session.commit()
    return added


def register_cli(app):
    @app.cli.command("init-db")
    def init_db():
        """Crée les tables (sans migrations) + catégories de dépenses + fiche entreprise.
        Ré-exécutable : ajoute aussi aux tables existantes les colonnes apparues depuis
        (ex. accommodations.has_drinking_water)."""
        db.create_all()
        added = add_missing_columns()
        if added:
            click.echo("Colonnes ajoutées : " + ", ".join(added))
        Company.get()
        n = seed_categories()
        click.echo(f"Base initialisée. {n} catégorie(s) de dépenses ajoutée(s).")

    @app.cli.command("create-superadmin")
    @click.option("--email", prompt="E-mail du propriétaire")
    @click.option("--first-name", prompt="Prénom")
    @click.option("--last-name", prompt="Nom")
    @click.option("--password", default=None, help="Sinon demandé de façon masquée")
    def create_superadmin(email, first_name, last_name, password):
        """Crée le compte du propriétaire (superadmin)."""
        from .utils.errors import APIError
        from .utils.validators import validate_password
        email = email.strip().lower()
        if User.query.filter_by(email=email).first():
            raise click.ClickException("Cet e-mail existe déjà")
        password = password or getpass.getpass("Mot de passe : ")
        try:
            validate_password(password)
        except APIError as e:
            raise click.ClickException(e.message)
        u = User(email=email, first_name=first_name, last_name=last_name, role=Role.SUPERADMIN)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f"Superadmin {u.full_name} créé.")

    @app.cli.command("seed-demo")
    def seed_demo():
        """Ajoute des hébergements d'exemple (pour tester)."""
        seed_categories()
        demo = [
            dict(type="chambre", code="CH-101", name="Chambre Standard 101", category="standard", floor=1,
                 max_adults=2, double_beds=1, bed_type="double", has_air_conditioning=True, has_tv=True,
                 price_per_night=15000, weekend_price=18000),
            dict(type="chambre", code="CH-102", name="Chambre Confort 102", category="confort", floor=1,
                 max_adults=2, max_children=1, double_beds=1, bed_type="queen", has_air_conditioning=True,
                 has_tv=True, has_canal_plus=True, has_minibar=True, price_per_night=25000,
                 extra_bed_available=True, extra_bed_price=5000),
            dict(type="chambre", code="CH-201", name="Suite Deluxe 201", category="suite", floor=2,
                 max_adults=2, max_children=2, double_beds=1, bed_type="king", has_air_conditioning=True,
                 has_tv=True, has_canal_plus=True, has_minibar=True, has_balcony=True, has_bathtub=True,
                 has_safe=True, price_per_night=45000, is_featured=True),
            dict(type="appartement", code="APP-A1", name="Appartement meublé A1 (T2)", category="T2", floor=0,
                 max_adults=4, max_children=2, bedrooms=2, bathrooms=1, living_rooms=1, kitchens=1,
                 double_beds=2, surface_m2=65, has_air_conditioning=True, has_tv=True, has_fridge=True,
                 has_kitchen_equipped=True, has_washing_machine=True, has_parking=True,
                 price_per_night=40000, price_per_week=250000, price_per_month=850000,
                 caution_amount=100000, min_nights=2),
            dict(type="appartement", code="STU-B1", name="Studio meublé B1", category="studio", floor=1,
                 max_adults=2, bedrooms=1, kitchens=1, double_beds=1, surface_m2=30, has_fan=True,
                 has_tv=True, has_fridge=True, has_kitchen_equipped=True,
                 price_per_night=20000, price_per_month=350000),
        ]
        n = 0
        for d in demo:
            if not Accommodation.query.filter_by(code=d["code"]).first():
                db.session.add(Accommodation(**d, other_amenities=[]))
                n += 1
        db.session.commit()
        click.echo(f"{n} hébergement(s) de démonstration ajouté(s).")

    @app.cli.command("purge-demo")
    @click.option("--yes", is_flag=True, help="Confirme sans poser la question")
    def purge_demo(yes):
        """Supprime les données d'activité (réservations, paiements, clients, dépenses, journal)
        pour démarrer l'exploitation réelle. Garde : comptes, hébergements, photos, paramètres, catégories."""
        from .models import (ActivityLog, AccommodationStatus, Client, Expense, Payment, Reservation,
                             ReservationCharge)
        counts = {"réservations": Reservation.query.count(), "paiements": Payment.query.count(),
                  "clients": Client.query.count(), "dépenses": Expense.query.count()}
        click.echo("Seront supprimés : " + ", ".join(f"{v} {k}" for k, v in counts.items()))
        if not yes and not click.confirm("Continuer ? (irréversible)"):
            raise click.Abort()
        for model in (Payment, ReservationCharge, Reservation, Client, Expense, ActivityLog):
            model.query.delete()
        Accommodation.query.update({Accommodation.status: AccommodationStatus.AVAILABLE})
        db.session.commit()
        click.echo("Données d'activité supprimées. Pensez à changer les mots de passe des comptes.")

    @app.cli.command("seed-full")
    def seed_full():
        """Démo complète : comptes, hébergements du site et 5 mois d'activité (base vide uniquement)."""
        from .demo import run_seed
        run_seed(seed_categories)

    @app.cli.command("seed-real")
    @click.option("--keep-old", is_flag=True, help="Ne pas masquer les hébergements de démonstration")
    def seed_real(keep_old):
        """Crée les 5 hébergements réels avec photos : appartements St Ann et St Raphael,
        studios St Rita et St Gabriel, chambre St Joseph.
        Ré-exécutable : un hébergement déjà présent (même code) n'est pas recréé, mais son type,
        son nom, sa catégorie, ses descriptions, le Wi-Fi / l'eau potable et ses photos
        sont remis à jour depuis real_data.py.
        Les autres hébergements sont désactivés (pas supprimés : leur historique est conservé)."""
        import os
        import shutil
        import uuid
        from .models import AccommodationImage
        from .real_data import COMMON, REAL_ACCOMMODATIONS, SECURE

        photo_dir = os.path.join(os.path.dirname(app.root_path), "seed_photos")
        dest_dir = os.path.join(app.config["UPLOAD_FOLDER"], "accommodations")
        os.makedirs(dest_dir, exist_ok=True)
        codes = [d["code"] for d in REAL_ACCOMMODATIONS]
        created = 0
        def store_photo(fname):
            stored = f"{uuid.uuid4().hex}_{fname}"
            shutil.copyfile(os.path.join(photo_dir, fname), os.path.join(dest_dir, stored))
            return f"accommodations/{stored}"

        for spec in REAL_ACCOMMODATIONS:
            existing = Accommodation.query.filter_by(code=spec["code"]).first()
            if existing:
                for field in ("type", "name", "category", "short_description", "description"):
                    setattr(existing, field, spec[field])
                for field in ("has_wifi", "has_drinking_water"):
                    setattr(existing, field, COMMON[field])
                # Synchronise les photos : ajoute celles qui manquent, remet l'ordre officiel en tête
                # (les photos ajoutées à la main dans le back-office sont gardées, à la suite).
                by_name = {img.filename.split("_", 1)[-1]: img for img in existing.images}
                added = 0
                ordered = []
                for fname, caption in spec["photos"]:
                    img = by_name.pop(fname, None)
                    if img is None:
                        img = AccommodationImage(accommodation_id=existing.id, filename=store_photo(fname), caption=caption)
                        db.session.add(img)
                        added += 1
                    ordered.append(img)
                for pos, img in enumerate(ordered + list(by_name.values())):
                    img.position = pos
                    img.is_cover = pos == 0
                click.echo(f"  = {spec['code']} existe déjà — {added} photo(s) ajoutée(s), ordre mis à jour")
                continue
            data = {k: v for k, v in spec.items() if k != "photos"}
            acc = Accommodation(**COMMON, **data, other_amenities=list(SECURE))
            db.session.add(acc)
            db.session.flush()
            for pos, (fname, caption) in enumerate(spec["photos"]):
                db.session.add(AccommodationImage(accommodation_id=acc.id, filename=store_photo(fname),
                                                  caption=caption, is_cover=pos == 0, position=pos))
            created += 1
            click.echo(f"  + {spec['code']} — {spec['name']} ({spec['price_per_night']:,} F/nuit, "
                       f"{len(spec['photos'])} photo(s))".replace(",", " ", 1))
        hidden = 0
        if not keep_old:
            for acc in Accommodation.query.filter(Accommodation.code.notin_(codes), Accommodation.is_active.is_(True)):
                acc.is_active = False
                acc.is_bookable_online = False
                hidden += 1
        db.session.commit()
        click.echo(f"{created} hébergement(s) créé(s), {hidden} ancien(s) hébergement(s) désactivé(s).")
