from app.extensions import db
from .base import SerializerMixin, TimestampMixin


class AccommodationType:
    ROOM = "chambre"
    STUDIO = "studio"
    APARTMENT = "appartement"
    ALL = (ROOM, STUDIO, APARTMENT)


class AccommodationStatus:
    AVAILABLE = "disponible"
    OCCUPIED = "occupe"
    RESERVED = "reserve"
    CLEANING = "nettoyage"
    MAINTENANCE = "maintenance"
    OUT_OF_SERVICE = "hors_service"
    ALL = (AVAILABLE, OCCUPIED, RESERVED, CLEANING, MAINTENANCE, OUT_OF_SERVICE)


class Accommodation(db.Model, TimestampMixin, SerializerMixin):
    """Hébergement : chambre, studio ou appartement."""

    __tablename__ = "accommodations"

    id = db.Column(db.Integer, primary_key=True)
    # Identification
    type = db.Column(db.String(20), nullable=False, index=True)
    code = db.Column(db.String(30), unique=True, nullable=False)  # ex : CH-101, STU-B1, APP-A2
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(50))  # standard, confort, deluxe, suite, studio, F2, F3...
    short_description = db.Column(db.String(255))
    description = db.Column(db.Text)
    # Localisation dans l'établissement
    building = db.Column(db.String(60))
    floor = db.Column(db.Integer)
    address = db.Column(db.String(255))  # utile pour des appartements hors site
    view = db.Column(db.String(60))  # mer, jardin, piscine, ville...
    # Caractéristiques
    surface_m2 = db.Column(db.Float)
    max_adults = db.Column(db.Integer, default=2, nullable=False)
    max_children = db.Column(db.Integer, default=0, nullable=False)
    bedrooms = db.Column(db.Integer, default=1, nullable=False)
    bathrooms = db.Column(db.Integer, default=1, nullable=False)
    living_rooms = db.Column(db.Integer, default=0, nullable=False)
    kitchens = db.Column(db.Integer, default=0, nullable=False)
    single_beds = db.Column(db.Integer, default=0, nullable=False)
    double_beds = db.Column(db.Integer, default=1, nullable=False)
    bed_type = db.Column(db.String(50))  # simple, double, queen, king
    extra_bed_available = db.Column(db.Boolean, default=False, nullable=False)
    extra_bed_price = db.Column(db.Numeric(12, 2), default=0)
    # Équipements (booléens pour filtrer facilement)
    has_wifi = db.Column(db.Boolean, default=False, nullable=False)
    has_drinking_water = db.Column(db.Boolean, default=True, nullable=False, server_default=db.true())
    has_air_conditioning = db.Column(db.Boolean, default=False, nullable=False)
    has_fan = db.Column(db.Boolean, default=False, nullable=False)
    has_tv = db.Column(db.Boolean, default=False, nullable=False)
    has_canal_plus = db.Column(db.Boolean, default=False, nullable=False)
    has_minibar = db.Column(db.Boolean, default=False, nullable=False)
    has_fridge = db.Column(db.Boolean, default=False, nullable=False)
    has_safe = db.Column(db.Boolean, default=False, nullable=False)
    has_balcony = db.Column(db.Boolean, default=False, nullable=False)
    has_terrace = db.Column(db.Boolean, default=False, nullable=False)
    has_hot_water = db.Column(db.Boolean, default=True, nullable=False)
    has_bathtub = db.Column(db.Boolean, default=False, nullable=False)
    has_kitchen_equipped = db.Column(db.Boolean, default=False, nullable=False)
    has_washing_machine = db.Column(db.Boolean, default=False, nullable=False)
    has_parking = db.Column(db.Boolean, default=False, nullable=False)
    has_generator = db.Column(db.Boolean, default=False, nullable=False)
    has_desk = db.Column(db.Boolean, default=False, nullable=False)
    is_accessible = db.Column(db.Boolean, default=False, nullable=False)  # PMR
    smoking_allowed = db.Column(db.Boolean, default=False, nullable=False)
    pets_allowed = db.Column(db.Boolean, default=False, nullable=False)
    other_amenities = db.Column(db.JSON, default=list)  # liste libre ["fer à repasser", ...]
    # Tarification
    price_per_night = db.Column(db.Numeric(12, 2), nullable=False)
    weekend_price = db.Column(db.Numeric(12, 2))  # nuits de vendredi et samedi
    price_per_week = db.Column(db.Numeric(12, 2))
    price_per_month = db.Column(db.Numeric(12, 2))
    hourly_price = db.Column(db.Numeric(12, 2))  # repos / passage
    caution_amount = db.Column(db.Numeric(12, 2), default=0)  # caution (appartements)
    min_nights = db.Column(db.Integer, default=1, nullable=False)
    max_nights = db.Column(db.Integer)
    # Statut
    status = db.Column(db.String(20), default=AccommodationStatus.AVAILABLE, nullable=False, index=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    is_bookable_online = db.Column(db.Boolean, default=True, nullable=False)
    is_featured = db.Column(db.Boolean, default=False, nullable=False)
    internal_notes = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    images = db.relationship(
        "AccommodationImage", backref="accommodation", cascade="all, delete-orphan",
        order_by="AccommodationImage.position",
    )

    @property
    def capacity(self):
        return (self.max_adults or 0) + (self.max_children or 0)

    def to_dict(self, exclude=None, public=False):
        if public:
            exclude = set(exclude or ()) | {"internal_notes", "created_by_id", "status"}
        data = super().to_dict(exclude)
        data["capacity"] = self.capacity
        data["images"] = [img.to_dict() for img in self.images]
        cover = next((i for i in self.images if i.is_cover), self.images[0] if self.images else None)
        data["cover_image"] = cover.url if cover else None
        return data


class AccommodationImage(db.Model, TimestampMixin, SerializerMixin):
    __tablename__ = "accommodation_images"

    id = db.Column(db.Integer, primary_key=True)
    accommodation_id = db.Column(db.Integer, db.ForeignKey("accommodations.id"), nullable=False)
    filename = db.Column(db.String(255), nullable=False)
    caption = db.Column(db.String(150))
    is_cover = db.Column(db.Boolean, default=False, nullable=False)
    position = db.Column(db.Integer, default=0, nullable=False)

    @property
    def url(self):
        return f"/uploads/{self.filename}"

    def to_dict(self, exclude=None):
        data = super().to_dict(exclude)
        data["url"] = self.url
        return data
