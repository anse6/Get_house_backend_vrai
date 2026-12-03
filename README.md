# GetHouse : API de gestion hôtelière (Flask)

Backend REST pour gérer un hôtel avec des chambres et des appartements : utilisateurs et rôles, hébergements, clients, réservations (au comptoir et en ligne), paiements, dépenses, rapports, comptabilité mensuelle et tableaux de bord.

## Installation

```bash
cd ~/Bureau/gethouse
python3 -m venv venv
source venv/bin/activate          # Windows : venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # puis changer SECRET_KEY et JWT_SECRET_KEY (déjà fait ici)

flask init-db                     # crée les tables + 23 catégories de dépenses + fiche entreprise
flask create-superadmin           # crée le compte du propriétaire (questions interactives)
flask seed-demo                   # (optionnel) 5 hébergements d'exemple
flask purge-demo                  # vide les données d'activité de démo (garde comptes, hébergements, photos, paramètres)
flask seed-real                   # les 5 vrais hébergements (St Ann, St Raphael, St Rita, St Gabriel, St Joseph) + photos
flask seed-full                   # (optionnel, base vide) démo complète : 4 comptes, 6 hébergements du site,
                                  # ~5 mois de réservations, paiements et dépenses
flask run                         # API sur http://localhost:5000
```

Tests : `python -m pytest -q`

En production, utilisez MySQL ou PostgreSQL (`DATABASE_URL` dans `.env`) avec gunicorn :
`gunicorn -w 4 -b 0.0.0.0:5000 run:app`. Pour gérer les évolutions du schéma, utilisez Flask-Migrate (`flask db init`, `flask db migrate`, `flask db upgrade`).

## Rôles et permissions

| Action | Superadmin (propriétaire) | Admin | Réceptionniste |
|---|:-:|:-:|:-:|
| Créer et gérer des admins | ✅ | ❌ | ❌ |
| Créer et gérer des réceptionnistes | ✅ | ✅ | ❌ |
| Infos entreprise et logo | ✅ | ✅ | lecture |
| Créer, modifier et supprimer des hébergements, gérer les photos | ✅ | ✅ | lecture |
| Changer le statut d'un hébergement (nettoyage, maintenance…) | ✅ | ✅ | ✅ (sauf hors service) |
| Réservations, check-in, check-out, services annexes, encaissements | ✅ | ✅ | ✅ |
| Forcer un départ avec un solde impayé, augmenter une remise | ✅ | ✅ | ❌ |
| Rembourser | ✅ | ✅ | ❌ |
| Supprimer un paiement (erreur de saisie) | ✅ | ❌ | ❌ |
| Dépenses | ✅ (approuvée directement) | ✅ (approuvée directement) | saisie « en attente » |
| Approuver ou rejeter une dépense | ✅ | ✅ | ❌ |
| Tableau de bord admin, comptabilité, exports, journal d'audit | ✅ | ✅ | ❌ |
| Tableau de bord réception, rapport journalier | ✅ | ✅ | ✅ (ses encaissements) |

## Authentification

Sécurité : après **5 échecs** de connexion, le compte est verrouillé **15 minutes** (code 423) ; une réinitialisation du mot de passe par un responsable le déverrouille.
Une réceptionniste ne peut pas accorder de remise (création ni modification).

`POST /api/auth/login` avec `{"email", "password"}` renvoie `access_token` (8 h) et `refresh_token` (30 j).
Ensuite, envoyez l'en-tête `Authorization: Bearer <access_token>` à chaque requête.

Toutes les réponses ont la forme `{"success": true|false, "message": "...", "data": ..., "pagination": {...}}`.
Les listes acceptent `?page=` et `?per_page=` (200 au maximum).
Les périodes acceptent `?year=&month=` ou `?start=AAAA-MM-JJ&end=AAAA-MM-JJ`. Sans paramètre, c'est le mois en cours.

## Endpoints

### Auth `/api/auth`
`POST /login` · `POST /refresh` (refresh token) · `POST /logout` · `GET/PUT /me` · `POST /me/avatar` · `POST /change-password`

### Utilisateurs `/api/users` (superadmin, admin)
`GET /` (`?role=&search=&is_active=`) · `POST /` · `GET/PUT/DELETE /<id>` · `PATCH /<id>/status` · `POST /<id>/reset-password`

### Entreprise `/api/company`
`GET /` · `PUT /` · `POST /logo` · `POST /favicon` (multipart, champ `file`)
Champs : nom, raison sociale, slogan, description, étoiles, NIU, RCCM, TVA %, prix TTC ou HT, taxe de séjour, contacts, WhatsApp, adresse, GPS, réseaux sociaux, devise, heures d'arrivée et de départ, réservation en ligne (activée, confirmation automatique), acompte %, conditions d'annulation, règlement intérieur, préfixe et pied de facture, banque, numéros Mobile Money.

### Mini-bar `/api/minibar`
`GET /options` · `GET/POST /products` · `GET/PUT/DELETE /products/<id>` (suppression = archivage si déjà vendu)
`POST /products/<id>/stock` (`kind` : approvisionnement | ajustement | perte ; un approvisionnement crée la dépense « Approvisionnement minibar »)
`GET /movements` · `GET/POST /sales` · `GET /sales/<id>` · `POST /sales/<id>/cancel` (gérant) · `GET /stats`
Vente `comptant` = recette immédiate (caisse, livre de caisse, compte de résultat) ; vente `chambre` = ligne « minibar » ajoutée à la note du séjour, encaissée avec lui. Export CSV : `/api/reports/export/minibar`.
Le nombre d'adultes / d'enfants n'est plus limité par hébergement (seule la durée min / max est contrôlée).

### Hébergements `/api/accommodations`
`GET /` (filtres `type, status, category, building, floor, min_price, max_price, guests, has_wifi, has_air_conditioning…, search, sort`)
`GET /options` (listes de valeurs pour les formulaires) · `POST /` · `GET/PUT/DELETE /<id>` · `PATCH /<id>/status`
`POST /<id>/images` (multipart `files`, plusieurs fichiers possibles) · `PATCH/DELETE /<id>/images/<img_id>`
`GET /availability?check_in=&check_out=&adults=&children=&type=` · `GET /<id>/calendar` · `GET /planning?start=&days=`

Les champs d'un hébergement :
- **Identification** : type (`chambre` ou `appartement`), code, nom, catégorie, descriptions.
- **Emplacement** : bâtiment, étage, adresse, vue.
- **Capacité et pièces** : surface, adultes et enfants max, chambres, salles de bain, salons, cuisines, lits simples et doubles, type de lit, lit supplémentaire et son prix.
- **Équipements** : 20 cases à cocher (wifi, clim, ventilateur, TV, Canal+, minibar, frigo, coffre, balcon, terrasse, eau chaude, baignoire, cuisine équipée, lave-linge, parking, groupe électrogène, bureau, accès PMR, fumeur, animaux) plus une liste libre.
- **Tarifs** : par nuit, week-end (nuits de vendredi et samedi), semaine, mois, à l'heure, caution, séjour minimum et maximum.
- **Statut et visibilité** : statut, actif, réservable en ligne, mis en avant, notes internes.

### Clients `/api/clients`
`GET /` (`search, is_vip, is_blacklisted`) · `POST /` · `GET /<id>` (historique et statistiques) · `PUT /<id>` · `DELETE /<id>`
`POST /<id>/id-document` (scan de la pièce) · `PATCH /<id>/blacklist`

### Réservations `/api/reservations`
`GET /` (`status, source, type, accommodation_id, client_id, check_in_from, check_in_to, date, payment_status, mine, search, sort`)
`GET /options` · `POST /` (client existant `client_id` ou nouveau `client:{...}`, paiement initial `payment:{amount, method}`)
`GET /<id>` · `GET /by-reference/<ref>` · `PUT /<id>` (dates, changement d'hébergement, remise…) · `DELETE /<id>`
`POST /<id>/confirm` · `/check-in` (complète la fiche de police) · `/check-out` (`payment`, `force`, `caution_returned`) · `/cancel` · `/no-show`
`POST /<id>/charges` (restaurant, bar, blanchisserie…) · `DELETE /<id>/charges/<cid>`
`POST /<id>/payments` · `GET /<id>/invoice` (facture PDF, `?download=true`)

Calcul automatique : tarif week-end, tarif semaine ou mois s'il est plus avantageux, lits supplémentaires, services annexes, remise, TVA (incluse ou ajoutée), taxe de séjour, acompte et caution.
Les doubles réservations sont bloquées, ainsi que les dépassements de capacité et les séjours hors du minimum ou du maximum.

Modes de paiement : `especes, orange_money, mtn_momo, carte, virement, cheque`.

### Paiements `/api/payments`
`GET /` (la réceptionniste ne voit que ses propres encaissements) · `GET /<id>` · `POST /<id>/refund` · `DELETE /<id>` (superadmin uniquement)

### Dépenses `/api/expenses`
`GET/POST /categories` · `PUT/DELETE /categories/<id>` (groupe comptable et budget mensuel)
`GET /` (avec `total_amount`) · `POST /` · `GET/PUT/DELETE /<id>` · `POST /<id>/approve` · `POST /<id>/reject` · `POST /<id>/receipt` (justificatif)

### Tableaux de bord `/api/dashboard`
- `GET /admin` : indicateurs de la période avec la variation par rapport à la période précédente (encaissements, dépenses, résultat net, bénéfice ou perte, marge, taux d'occupation, ADR, RevPAR, montant facturé), la situation du jour, l'inventaire, l'occupation par type, les soldes impayés, les dépenses à approuver, les graphiques (12 mois, 7 derniers jours, modes de paiement, dépenses par catégorie, sources de réservation, services), le top 5 des hébergements, la performance du personnel, les réservations récentes et l'activité récente.
- `GET /receptionist` : arrivées, départs, clients en séjour, départs en retard, no-shows possibles, réservations en ligne à confirmer, hébergements à nettoyer, arrivées des 7 prochains jours, clients en séjour avec un impayé, et la caisse du jour de la réceptionniste connectée.

### Rapports `/api/reports`
`GET /daily?date=` (rapport de service avec les espèces à remettre) · `/reservations` · `/occupancy` (jour par jour) · `/accommodations` (rentabilité par logement) · `/staff` · `/clients`
`GET /export/<reservations|payments|expenses|clients>` : fichier CSV qui s'ouvre directement dans Excel.

### Comptabilité `/api/accounting` (superadmin, admin)
- `GET /profit-loss` : compte de résultat. Indique **BÉNÉFICE / PERTE / ÉQUILIBRE**, avec le détail des recettes et des dépenses.
- `GET /monthly?year=` : bilan des 12 mois, cumul, meilleur et pire mois, comparaison avec l'année précédente.
- `GET /journal` : livre de caisse avec le solde cumulé.
- `GET /budget` : dépenses réelles comparées au budget.
- `GET /cash-flow` : flux de trésorerie par mode de paiement.
- `GET /monthly-report.pdf?year=&month=` : rapport financier mensuel en PDF.

### Journal d'audit `/api/activity-logs` (superadmin, admin)
Filtres : `user_id, entity, action, start, end`.

### API publique (sans authentification) `/api/public`
`GET /company` · `GET /accommodations` · `GET /accommodations/<id>`
`GET /search?check_in=&check_out=&adults=&children=&type=` · `POST /quote` (devis détaillé)
`POST /reservations` (le client réserve lui-même : `accommodation_id, check_in, check_out, adults, first_name, last_name, phone, email…`)
`POST /reservations/lookup`, `POST /reservations/modify` (jusqu'à 48 h avant l'arrivée) et `POST /reservations/cancel` (avec `reference` et `phone` ou `email`)
`GET /extras` : options payantes du site (petit-déjeuner, navette, lit supplémentaire, départ tardif), facturées comme services sur la réservation

Une réservation en ligne est créée **en attente** et apparaît sur le tableau de bord de la réception. Si l'option `online_booking_auto_confirm` est activée, elle est confirmée directement.

## Structure

```
gethouse/
├── run.py, config.py, requirements.txt, .env
├── app/
│   ├── __init__.py      # factory Flask, JWT, CORS
│   ├── cli.py           # init-db, create-superadmin, seed-demo
│   ├── models/          # User, Company, Accommodation, Client, Reservation, Payment, Expense, ActivityLog
│   ├── routes/          # un blueprint par module
│   ├── services/        # calculs (tarifs, statistiques, comptabilité) et PDF
│   └── utils/           # validation, permissions, réponses, fichiers
├── uploads/             # logos, photos, pièces d'identité, justificatifs
└── tests/
```

## Pistes pour la suite
- Limiter le nombre de requêtes sur l'API publique (Flask-Limiter) avant la mise en ligne.
- Envoyer un e-mail, un SMS ou un message WhatsApp de confirmation au client.
- Brancher le paiement en ligne (Orange Money ou MTN MoMo).
