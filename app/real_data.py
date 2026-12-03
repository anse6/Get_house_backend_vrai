"""Hébergements réels de St. Michael's Square (grille tarifaire officielle, nov. 2026) :
2 appartements (St Ann, St Raphael), 2 studios (St Rita, St Gabriel) et 1 chambre (St Joseph).

Utilisé par la commande `flask seed-real` : crée les 5 hébergements une seule fois
(ré-exécutable sans doublon) avec leurs photos (dossier seed_photos/). Pour un hébergement
déjà présent, le type, le nom et la catégorie sont resynchronisés depuis ce fichier.
"""

COMMON = dict(
    is_active=True, is_bookable_online=True,
    # Équipements communs confirmés : eau potable, parking sécurisé, télévision (pas de Wi-Fi)
    has_drinking_water=True, has_wifi=False, has_parking=True, has_tv=True,
    has_hot_water=False,  # non confirmé : à cocher dans le back-office si disponible
    min_nights=1,
)

SECURE = ["Parking sécurisé"]

REAL_ACCOMMODATIONS = [
    dict(
        code="ST-ANN", type="appartement", name="Appartement St. Ann", category="Grand standing", is_featured=True,
        price_per_night=100000,
        short_description="Grand appartement haut standing : deux espaces salon, salle à manger, climatisation.",
        description=(
            "Notre appartement le plus spacieux. Grand salon avec canapés en cuir, second espace salon, "
            "salle à manger pour six personnes, plafonds décorés et lustres. Climatisation, télévision, "
            "eau potable et parking sécurisé."
        ),
        max_adults=4, bedrooms=2, living_rooms=2, kitchens=1, double_beds=2,
        has_air_conditioning=True, has_fan=True,
        photos=[
            ("st-ann-salon-2.jpg", "Salon"),
            ("st-ann-salle-a-manger-2.jpg", "Salle à manger"),
            ("st-ann-salon-cuir.jpg", "Salon en cuir"),
            ("st-ann-salon.jpg", "Salon TV"),
            ("st-ann-salle-a-manger.jpg", "Coin repas"),
        ],
    ),
    dict(
        code="ST-RAPHAEL", type="appartement", name="Appartement St. Raphael", category="Standing", is_featured=True,
        price_per_night=50000,
        short_description="Appartement meublé avec salon, salle à manger, cuisine équipée et TV Canal+.",
        description=(
            "Appartement lumineux, chaleureux et climatisé : salon avec télévision (Canal+), coin salle à manger, "
            "cuisine équipée (gazinière, micro-ondes, réfrigérateur, bouilloire, vaisselle) et chambre avec lit double. "
            "Eau potable et parking sécurisé."
        ),
        max_adults=4, bedrooms=2, living_rooms=1, kitchens=1, double_beds=2,
        has_fan=True, has_canal_plus=True, has_kitchen_equipped=True, has_air_conditioning=True, has_fridge=True,
        photos=[
            ("st-raphael-salon-2.jpg", "Salon et salle à manger"),
            ("st-raphael-chambre.jpg", "Chambre"),
            ("st-raphael-cuisine.jpg", "Cuisine équipée"),
            ("st-raphael-tv.jpg", "Salon TV"),
            ("st-raphael-salon-portrait.jpg", "Salon"),
            ("st-raphael-salon.jpg", "Salon et coin repas"),
            ("st-raphael-fauteuil.jpg", "Coin détente"),
        ],
    ),
    dict(
        code="ST-RITA", type="studio", name="Studio St. Rita", category="Confort",
        price_per_night=35000,
        short_description="Studio climatisé avec grand lit double.",
        description=(
            "Studio confortable et calme, climatisé, avec grand lit double et tête de lit capitonnée. "
            "Télévision, eau potable et parking sécurisé."
        ),
        max_adults=2, bedrooms=1, double_beds=1, has_air_conditioning=True,
        photos=[
            ("st-rita-chambre.jpg", "Studio"),
            ("st-rita-climatisation.jpg", "Studio climatisé"),
            ("st-rita-tete-de-lit.jpg", "Tête de lit capitonnée"),
            ("st-rita-lit.jpg", "Grand lit double"),
            ("balcon.jpg", "Balcon de l'étage (espace commun)"),
            ("jardin-vue-haut.jpg", "Jardin (espace commun)"),
        ],
    ),
    dict(
        code="ST-GABRIEL", type="studio", name="Studio St. Gabriel", category="Confort",
        price_per_night=35000,
        short_description="Studio lumineux avec grand lit double.",
        description=(
            "Studio lumineux et confortable avec grand lit double à tête de lit bleu et or. "
            "Télévision, eau potable et parking sécurisé."
        ),
        max_adults=2, bedrooms=1, double_beds=1,
        photos=[
            ("st-gabriel-chambre.jpg", "Studio"),
            ("st-gabriel-tete-de-lit.jpg", "Tête de lit bleu et or"),
            ("st-gabriel-lit.jpg", "Grand lit double"),
            ("terrasse-jardin.jpg", "Terrasse (espace commun)"),
            ("jardin-terrasse.jpg", "Jardin (espace commun)"),
        ],
    ),
    dict(
        code="ST-JOSEPH", type="chambre", name="Chambre St. Joseph", category="Essentiel",
        price_per_night=20000,
        short_description="Chambre simple et soignée, au meilleur prix.",
        description=(
            "Chambre simple et soignée avec lit double, idéale pour un court séjour à petit prix. "
            "Télévision, eau potable et parking sécurisé."
        ),
        max_adults=2, bedrooms=1, double_beds=1,
        photos=[("st-joseph-chambre.jpg", "Chambre")],
    ),
]
