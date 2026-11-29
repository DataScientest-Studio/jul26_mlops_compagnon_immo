# MLOps — Compagnon Immo


## Présentation du projet

Ce projet a pour objectif d’industrialiser un modèle de Machine Learning dédié à l’estimation des prix immobiliers, en reliant la collecte des données, l’entraînement, le déploiement et le suivi du modèle.

Il repose sur la collecte et le prétraitement des transactions DVF et des indicateurs INSEE, leur stockage dans PostgreSQL, l’entraînement d’un modèle XGBoost et la gestion de ses expériences et versions avec MLflow.

L’application est organisée avec Docker Compose : PostgreSQL et MinIO pour les stockages, une API FastAPI dédiée à la prédiction, une authentification OAuth2/JWT et une interface Streamlit pour réaliser des estimations.

Airflow coordonne les traitements, DVC versionne les datasets, Evidently analyse les données et la qualité des prédictions, tandis que Prometheus et Grafana assurent la supervision technique et applicative. GitHub Actions complète cet ensemble pour les contrôles de code et la livraison d’images.

L’objectif est de construire une solution reproductible et maintenable, dont les données, modèles et prédictions sont identifiables.

Pour les contrats entre composants, les paramètres et les précautions d’exploitation, consulter l’[architecture détaillée](./annexes/compagnon_immo_architecture_detaillee.md).

## Sommaire

1. [Objectif et fonctionnalités](#1-objectif-et-fonctionnalités)
2. [Architecture technique](#2-architecture-technique)
3. [Données et entraînement](#3-données-et-entraînement)
4. [Installation et démarrage](#4-installation-et-démarrage)
5. [Utilisation de l'API et de Streamlit](#5-utilisation-de-l'api-et-de-streamlit)
6. [Sécurité des API](#6-sécurité-des-api)
7. [CI/CD — GitHub Actions](#7-cicd--github-actions)
8. [Orchestration Airflow](#8-orchestration-airflow)
9. [Monitoring et supervision](#9-monitoring-et-supervision)
10. [Organisation du dépôt](#10-organisation-du-dépôt)

## 1. Objectif et fonctionnalités

L’application permet d’estimer le prix d’un logement dans le département du Rhône. L’utilisateur choisit la commune, le quartier IRIS et le type de logement — maison ou appartement — puis renseigne la surface habitable et le nombre de pièces. Une surface de terrain peut être fournie pour une maison.

L’API enrichit ces informations avec une localisation représentative du quartier obtenue auprès du service IGN et des indicateurs territoriaux disponibles dans PostgreSQL. Le modèle champion produit deux résultats :

- le prix estimé au m², en euros ;
- la valeur totale estimée, obtenue en multipliant ce prix par la surface.

Le projet permet également de consulter le champion et ses métriques, de lui comparer un nouveau modèle et de transmettre un prix réel après une estimation. Chaque prédiction dispose d’un identifiant permettant de rattacher ce retour à la version servie.

## 2. Architecture technique

![diagramme minimal](./reports/figures/Architecture_mlops.png)

L’architecture repose sur des services Docker distincts pour les données, les modèles, la prédiction et la supervision. Docker Compose décrit leur démarrage, leurs échanges et leurs volumes persistants ; Airflow coordonne les traitements métier.

Le [diagramme global](./compagnon_immo-architecture_globale.drawio.svg) complète cette présentation. Les flux détaillés figurent dans l’annexe d’architecture.

### 2.1. Services de l’architecture

| Composant | Responsabilité |
|---|---|
| PostgreSQL | Transactions préparées, traçabilité, journal des prédictions et bases internes MLflow/Airflow |
| MinIO | Datasets DVC dans `dvc-data` et artefacts MLflow dans `mlflow-artifacts` |
| MLflow | Expériences, paramètres, métriques, artefacts, registre et alias champion |
| FastAPI  Prediction | estimation, informations modèle et prix réel  |
| Streamlit | Connexion, estimation, consultation du champion et retour du prix réel |
| Git et DVC | Versionnement du code, des pointeurs et des datasets |
| Airflow | Dépendances, exécutions et suivi des traitements d’entraînement et de monitoring |
| Evidently | Rapports de dérive et de qualité, conservés dans un workspace persistant |
| Prometheus / Grafana | Collecte et visualisation des métriques de l’infrastructure et de l’API |
| Exporters | Métriques des services, de l’hôte et des conteneurs ; agrégats SQL du journal |
| GitHub Actions | Contrôles de code, tests, construction et livraison d’images |

### 2.2. Chaîne de préparation et d’entraînement

1. **Collecte :** récupération des transactions DVF et des indicateurs INSEE.
2. **Persistance des données brutes:** création de métadonnées et versionnement des sources brutes "raw" collectées avec DVC.
3. **Prétraitement :** nettoyage des ventes, construction de variables et enrichissement territorial.
4. **Persistance des données préparées:** création de métadonnées et versionnement du dataset préparé  "prepared" avec DVC.
5. **Stockage :** chargement des données préparées dans `public.transactions_immobilieres`.
6. **Entraînement**: apprentissage d'un modèle XGBoost et enregistrement des hyperparamètres, métriques et fichiers du nouveau modèle dans **MLflow**.
7. **Sélection :** Comparaison du modèle candidat au Champion existant, sur le même jeu d'évaluation, et promotion de la nouvelle version si sa **MAE** est strictement meilleure.

Les jeux versionnés restent dans MinIO ; les métadonnées relient les sources "raw", le "prepared" et les versions du modèle.

### 2.3. Chaîne de prédiction

Après connexion, Streamlit transmet la demande à FastAPI avec un jeton JWT. L’API valide les entrées, complète les variables et utilise le pipeline du champion MLflow.

1. L'utilisateur se connecte à **Streamlit** et renseigne les caractéristiques d'un logement.
2. Streamlit appelle l'**API de prédiction FastAPI** en transmettant le jeton JWT.
3. L'API récupère dans **PostgreSQL** les caractéristiques complémentaires associées à la commune et au type de logement.
4. L'API charge depuis **MLflow** la version portant l'alias **champion**.
5. Le modèle calcule le **prix estimé au m²** et la **valeur totale estimée**, qui sont renvoyés à Streamlit.

Le modèle est chargé puis conservé en cache mémoire ; l’alias est revérifié périodiquement pour prendre en compte une promotion. Une estimation ne déclenche donc ni entraînement ni téléchargement systématique du modèle.

L’API renvoie les prix estimés, la version servie et un `request_id`. Elle journalise en arrière-plan les caractéristiques utilisées et le résultat dans une table `monitoring.prediction_logs`. Streamlit n’accède directement ni à PostgreSQL ni à MLflow.

Les utilisateurs autorisés peuvent également consulter la version et les performances du modèle Champion (MAE, RMSE et R²) via l'endpoint `GET /model-info`.

### 2.4. Orchestration et suivi 

- **Airflow** exécute les tâches des pipelines dans le bon ordre: l'entraînement est déclenché manuellement, et le monitoring est planifié le 1er de chaque mois à 06:00 UTC.
- **Prometheus** collecte les métriques techniques exposées par les services instrumentés; **Grafana** permet de les visualiser dans des tableaux de bord. La surveillance de la qualité du modèle est complétée par **Evidently**.
- **GitHub Actions** permet de lancer le linting et les tests automatiquement.

## 3. Données et entraînement

### 3.1. Sources et versionnement

Le jeu de données repose sur deux sources complémentaires :

- **DVF géolocalisées :** ventes immobilières de maisons et d'appartements dans le Rhône (69).

- **INSEE :** indicateurs démographiques et socio-économiques, notamment le niveau de vie médian et la densité de population.
Les sources (DVF et INSEE) sont téléchargées depuis des liens définis dans le code de collecte (`src/data/collecte.py`).


Le script **training_dag.py** d'Airflow enchaîne les étapes d'entraînement sous forme de tasks.

Il contrôle l'existence de la base métier, collecte les fichiers, prépare les données et charge le résultat dans PostgreSQL. Il entraîne ensuite le modèle et ne le promeut que s'il surpasse le champion.

Le prétraitement conserve les ventes de maisons et d'appartements, exclut certaines mutations ambiguës, calcule le prix au m², traite les valeurs extrêmes et enrichit les transactions avec les données INSEE. Les fichiers "Raw" et "Prepared" sont suivis par DVC et stockés dans MinIO ; leurs pointeurs sont versionnés avec Git.



À chaque chargement, la table **`public.transactions_immobilieres`** courante est remplacée par le "Prepared". L’historique des datasets reste disponible via DVC. L’entraînement lit la table SQL, pas directement le fichier Parquet.

### 3.2. Entraînement du modèle

Le modèle est un `XGBRegressor` intégré à un pipeline scikit-learn combinant le prétraitement des données (imputation, encodage) et l'entraînement du modèle.

- **Variable cible :** `prix_m2`, en €/m².
- **Variables explicatives :** 12 caractéristiques du logement et de son environnement (commune, type de bien, surface, nombre de pièces, géolocalisation, distance à Lyon, etc.).
- **Séparation des données :** 80 % entraînement et 20 % test, stratifié par type de logement.
- **Recherche d'hyperparamètres :** `RandomizedSearchCV` avec 20 itérations et validation croisée à 3 plis.
- **Métriques :** MAE, RMSE, R² et MAE de validation croisée.

### 3.3. MLflow et modèle champion

Les runs appartiennent à l’expérience `compagnon_immobilier` et les modèles au registre `compagnon_immobilier_xgboost`. MLflow conserve les paramètres, métriques, datasets (train_set.parquet & test_set.parquet dans son bucket Minio), prédictions d’évaluation et artefacts utiles au monitoring.

Le champion existant est réévalué sur le jeu de test du candidat. Seule une MAE strictement inférieure entraîne son remplacement ; en l’absence de champion, le premier modèle peut être promu. Les scores historiques de versions évaluées sur des jeux différents ne constituent pas, à eux seuls, cette comparaison.

L’alias `champion` sélectionne la version utilisée par l’API, sans numéro codé en dur. Les métriques visibles dans Streamlit proviennent de son run MLflow.

<!-- Capture historique à actualiser : reports/figures/mlflow-models.png -->
<!-- Capture historique à actualiser : reports/figures/modele-champion.png -->

## 4. Installation et démarrage

### 4.1. Configurer l’environnement

Prérequis : Git, Docker avec Compose et des ressources suffisantes pour l’entraînement. Partir d’un clone complet du dépôt, incluant les fichiers cachés Git/DVC nécessaires au versionnement.

Créer un `.env` local à partir du modèle fourni et compléter les accès PostgreSQL/MinIO, les hachages Argon2 des comptes `admin` et `user`, la clé JWT et les paramètres Airflow et d’administration. Ne pas versionner ce fichier ni publier de secrets.

Deux réglages du `.env` concernent uniquement Linux (sous Windows avec Docker Desktop, rien à changer) :

- `AIRFLOW_UID` : remplacer `50000` par le résultat de la commande `id -u` (souvent `1000`), pour qu’Airflow écrive dans le dépôt monté avec les droits de l’utilisateur ;
- `NODE_EXPORTER_ROOT_MOUNT` : retirer le `#` de la ligne `NODE_EXPORTER_ROOT_MOUNT=/:/host:ro,rslave`, pour que Node Exporter voie tous les disques montés de la machine.

### 4.2. Initialisation des services

Le démarrage s’appuie sur trois services dédiés :

- `db-init` prépare les bases et schémas PostgreSQL nécessaires ;
- `minio-init` prépare les buckets DVC et MLflow ;
- `airflow-init` initialise l’environnement Airflow.

Ces tâches doivent se terminer avec un code de sortie `0` ; elles ne sont pas destinées à rester en fonctionnement. Un état `Exited (0)` est donc normal. Il n’est plus nécessaire de superposer systématiquement l’ancienne création manuelle des ressources à cette initialisation.

PostgreSQL héberge la base applicative et les bases `mlflow_metadata` et `airflow_metadata`. Les volumes conservent leur contenu lors d’une recréation des conteneurs, sans remplacer une sauvegarde externe.

### 4.3. Construire et démarrer

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps -a
```


#### Autoriser le dépôt Git pour DVC (étape obligatoire)

Le dépôt est monté dans les conteneurs Airflow (*bind mount*) et DVC (via `pygit2`) refuse de l'ouvrir tant qu'il n'est pas déclaré sûr ; sinon la tâche `versionner_brut` échoue (`repository path '/opt/airflow/projet' is not owned by current user`). Après chaque création ou recréation des conteneurs :

```bash
docker compose exec airflow-scheduler git config --global --add safe.directory /opt/airflow/projet
docker compose exec airflow-scheduler python -c "import pygit2; r=pygit2.Repository('/opt/airflow/projet/.git'); print('OK :', r.head.shorthand)"
```

Résultat attendu : `OK : <nom de la branche courante>`. 


> **Remarque** : cette configuration est enregistrée dans le conteneur. Elle doit être réappliquée si le conteneur est recréé (par exemple après `docker compose down` puis `up`).
>
> **Choix de développement** : ce montage et cette autorisation conviennent à notre contexte de développement et de démonstration. Une approche plus stricte serait employée en production (code intégré à l'image avec le bon propriétaire, sans montage).


Au premier démarrage, vérifier les logs d’initialisation, puis activer si nécessaire et déclencher `training_immobilier` dans Airflow. Une installation vide ne possède pas encore de dataset métier ni de champion permettant une estimation.

| Interface | Accès local |
|---|---|
| Streamlit | http://localhost:8501 |
| API Prediction | http://localhost:8000/docs |
| Airflow / MLflow | http://localhost:8080 / http://localhost:5000 |
| Evidently UI | http://localhost:8001 |
| Prometheus / Grafana | http://localhost:9090 / http://localhost:3000 |
| MinIO / pgAdmin | http://localhost:9001 / http://localhost:5050 |

Les ports sont publiés localement ; depuis une VM distante, utiliser les tunnels adaptés.

### 4.4. Premier parcours

1. Dans Airflow (http://localhost:8080), activer si nécessaire puis déclencher `training_immobilier` ; attendre la fin pour obtenir un champion.
2. Dans Streamlit (http://localhost:8501), réaliser au moins 3 estimations (`MONITORING_MIN_ROWS`) (voir 9.1); saisir deux prix réels pour obtenir aussi le rapport Model Quality.
3. Dans Airflow, activer si nécessaire puis déclencher `monitoring_evidently`.
4. Consulter les rapports dans Evidently UI (http://localhost:8001) et les dashboards dans Grafana (http://localhost:3000).



## 5. Utilisation de l'API et de Streamlit

### 5.1. API FastAPI

Une API pour les prédictions :

- Prediction, port `8000` : estimation, informations du champion, quartiers et transmission du prix réel.

L' endpoint `/health` permet de vérifier que l'API est accessible et fonctionne correctement:

```bash
curl http://localhost:8000/health
```

Exemple de données pour `POST /predict/` :

```json
{
  "code_commune": "69383",
  "code_quartier": "<code obtenu via GET /quartiers/69383>",
  "type_local": "Appartement",
  "surface_reelle_bati": 70,
  "nombre_pieces_principales": 3
}
```

Remplacer le champ de quartier par un code réellement renvoyé par le service. Les requêtes métier nécessitent un jeton obtenu par authentification ; Swagger permet d’explorer les contrats des routes.

`GET /model-info` donne accès au champion. `PUT /predictions/{request_id}/prix-reel` reçoit un prix total réel en euros, rattaché à une estimation existante. Le prix au m² est recalculé pour l’évaluation.

### 5.2. Interface Streamlit

L’interface propose trois onglets après connexion :

- **Estimation** : caractéristiques du logement, prix au m² et valeur totale.

![Interface Streamlit](reports/figures/streamlit-estimation.png)

- **Modèle Champion et performance** : Consultation de la version du modèle retenu et de ses métriques MAE, RMSE et R² via le point `GET /model-info`.

 ![Interface Streamlit](reports/figures/streamlit-Champion.png)

- **Transaction réalisée** : saisie du **prix réel observé** ("vérité terrain"), à l'aide du `request_id` de l'estimation faite dans l'onglet **Estimation**.

![Interface Streamlit](reports/figures/streamlit-transaction_realises.png)

Le retour réel est déclaratif: il ne correspond pas à un rapprochement automatique avec DVF.


## 6. Sécurité des API

La sécurité de l’API repose sur un mécanisme d’authentification OAuth2 utilisant des tokens JWT, associé à une gestion des autorisations basée sur les rôles (RBAC).
Lors de l’authentification, les mots de passe sont vérifiés à partir de hachages Argon2 configurés via des variables d’environnement, afin d’éviter leur stockage en clair dans le code source.
Une fois l’utilisateur authentifié, un token JWT lui est délivré. Ce token permet de vérifier son identité et ses droits d’accès lors de chaque requête vers un endpoint protégé.

Deux rôles sont définis dans notre application :
- **Admin** : avec un accès aux fonctionnalités avancées.
- **User** : limité aux estimations immobilières.

En cas d’échec d’authentification ou d’autorisation, les API peuvent retourner deux principaux codes d’erreur HTTP :
- 401 – Unauthorized : identifiants incorrects ou token JWT absent, invalide ou expiré.
- 403 – Forbidden : utilisateur authentifié, mais ne disposant pas des droits nécessaires pour effectuer l’opération demandée.
Cette approche permet de sécuriser l’accès aux API, de séparer les fonctionnalités métier des fonctionnalités d’administration et de limiter les opérations sensibles aux utilisateurs habilités

### Périmètre de sécurité de la démonstration

Cette sécurité concerne l'API de prédiction. Dans notre cadre de démonstration, le reste de la stack est configuré pour un usage local : les ports sont publiés uniquement sur `127.0.0.1`, l'interface Airflow est ouverte sans mot de passe (`SIMPLE_AUTH_MANAGER_ALL_ADMINS`) et les métriques de MinIO sont publiques sur le réseau Docker. 
Une exposition au-delà du poste local nécessiterait d'activer l'authentification de ces services.

## 7. CI/CD — GitHub Actions

La **CI/CD** vise à contrôler automatiquement la qualité du code et à faciliter la construction et la livraison des images Docker. Les workflows prévus sont placés dans **.github/workflows/**.

### 7.1. `ci.yml` — Intégration continue

Ce workflow est conçu pour se déclencher lors des **pushs et pull requests** :

1. **Flake8 :** vérifie la syntaxe du code Python et détecte certaines erreurs de programmation ;
2. **Pytest :** exécution des tests unitaires ;
3. **Docker Build :** vérification de la construction des images de l'API, de MLflow et de Streamlit.

![Intégration continue](reports/figures/ci-github-actions.png)

### 7.2. `release.yml` — Livraison

Ce workflow est prévu **uniquement après un push sur master**. Il reprend les contrôles **Flake8** et **Pytest**, puis construit et publie les images Docker sur **DockerHub**, à l'aide des identifiants configurés dans les secrets GitHub.

La publication sur DockerHub rend les images disponibles dans un registre, ce qui permet de centraliser les images Docker et de faciliter leur réutilisation et leur déploiement.



### 7.3. Tests

Des tests automatisés ont été mis en place avec **Pytest** afin de vérifier le bon fonctionnement de certaines fonctionnalités essentielles du projet, notamment la validation des données, la sécurité des API et la sélection du modèle Champion dans MLflow.

Tests automatisés avec Pytest
Avec Pytest, nous avons couvert trois aspects principaux :

- La validation des données : vérifier que les valeurs invalides, telles qu’une surface négative ou nulle ou un nombre de pièces égal à zéro, sont rejetées.

- L’API et la sécurité : vérifier la disponibilité du service via l’endpoint /health et le refus des requêtes de prédiction sans authentification, avec un code d’erreur HTTP 401.

- La gestion des modèles MLflow : vérifier l’attribution initiale de l’alias Champion au premier modèle enregistré.

Ces contrôles sont intégrés au pipeline **GitHub Actions** afin d'automatiser les vérifications lors des modifications du code.
Cette mise en place permet de détecter rapidement les erreurs, de fiabiliser les fonctionnalités principales et de faciliter la maintenance du projet.

<!-- Capture historique à vérifier : reports/figures/ci-github-actions.png -->

## 8. Orchestration Airflow

Deux DAGs séparent les traitements longs du service de prédiction :

Training DAG  :
![Intégration continue](./reports/figures/airflow_training_dag.png)
Monitoring DAG :
![Intégration continue](./reports/figures/airflow_monitoring_dag.png)

| DAG | Rôle | Déclenchement |
|---|---|---|
| `training_immobilier` | Collecte, préparation, versionnement, chargement, entraînement et promotion conditionnelle | Manuel |
| `monitoring_evidently` | Vérification du volume puis analyse des prédictions face à la référence du champion | Mensuel (le 1er à 06 h UTC), ou manuel |

Le déclenchement de l’entraînement est contrôlé ; ses étapes sont automatisées. Une dérive ne lance pas automatiquement un entraînement. La promotion dépend de la comparaison MAE, pas du simple fait qu’un run s’est terminé.

Airflow gère l’ordre des tâches, les reprises et les logs. Les données volumineuses passent par les fichiers et stockages ; les tâches échangent de petits résultats. Les DAGs peuvent être initialement en pause : vérifier leur activation avant d’attendre une exécution planifiée.

## 9. Monitoring et supervision

### 9.1. Suivi ML avec Evidently
Model Quality :
![Intégration continue](./reports/figures/evidently_model_quality.png)
Input Drift :
![Intégration continue](./reports/figures/evidently_input_Drift.png)
Production Drift :
![Intégration continue](./reports/figures/evidently_production_Drift.png)

Le monitoring compare les entrées journalisées du champion à une référence d’entraînement conservée dans ses artefacts MLflow. Il analyse les 30 derniers jours de prédictions et ignore le calcul si le volume configuré est insuffisant.

Le DAG `monitoring_evidently` enchaîne deux tâches : `verifier_donnees` contrôle le volume de prédictions, puis `calculer_evidently` produit trois rapports :

- **Model Quality :** compare prédictions et prix réels, uniquement si au moins deux retours de prix réel valides existent dans la fenêtre.
- **Input Drift :** compare la référence d'entraînement du champion à un jeu courant (nous prenons X_test du champion pour démonstration, un jeu historique ou une mise à jour de la source pourra être utilisé par la suite)
- **Production Drift :** compare les entrées journalisées sur la fenêtre à la référence d'entraînement du champion


Les rapports sont consultables dans le workspace persistant via Evidently UI et exportés en HTML.

#### Paramètres à régler pour l'exécution du DAG de monitoring

Le monitoring ne s'exécute que si le champion a réalisé au moins `MONITORING_MIN_ROWS` prédictions dans la fenêtre `MONITORING_WINDOW_DAYS`, sinon les tâches sont ignorées (*skipped*). Chaque prédiction crée une ligne dans la table `monitoring.prediction_logs` qui est lue pour produire les rapports.

| Variable | Rôle | Valeurs de production par défaut | Valeurs de démonstration |
|---|---|---|---|
| `MONITORING_WINDOW_DAYS` | Fenêtre d'analyse, en jours, appliquée à la date de journalisation des prédictions | 30 | 30 |
| `MONITORING_MIN_ROWS` | Nombre minimal de prédictions du champion dans la fenêtre pour lancer l'analyse | 100 | 3 |

Ces variables se règlent dans `docker-compose.yml` (bloc `x-airflow-common`, section `environment`). 
Après modification, appliquer avec `docker compose up -d`, puis réappliquer la commande `safe.directory` (voir 4.3.).
Le planning du DAG se règle dans `dags/monitoring_dag.py` (paramètre `schedule`).

### 9.2. Supervision avec Prometheus et Grafana
Api de prédiction :
![Intégration continue](./reports/figures/grafana_api_dashboard.png)

Santé Infrastructure hôte & services :
![Intégration continue](./reports/figures/grafana_infrastructure_dashboard_A.png)

Provisioning - Alerting :
![Intégration continue](./reports/figures/grafana_provisioning_alerting.png)

Prometheus collecte `/metrics` sur l’API et les métriques techniques des services et exporters. SQL Exporter complète cette observation par les volumes du journal PostgreSQL.

Le périmètre de présentation retenu pour Grafana est limité à deux dashboards, construits autour de trois questions : la collecte fonctionne-t-elle, le service de prédiction répond-il correctement et rapidement, et les composants qui l’entourent disposent-ils des ressources nécessaires ? 

- Le dashboard **API de prédiction** suit trafic, erreurs, latence, versions servies et journalisation 

- le dashboard **Infrastructure** suit les cibles Prometheus, l’hôte, les conteneurs, PostgreSQL, Airflow, MLflow et MinIO. Le diagnostic du modèle (dérive, qualité) reste dans Evidently et le suivi des expériences dans MLflow.

Trois règles d'alerte Grafana sont provisionnées en vue d'une exploitation future: API de prédiction indisponible, collecte StatsD Airflow indisponible et scheduler Airflow silencieux.  L’envoi de notifications reste à configurer (contact point).

## 10. Organisation du dépôt

```text
.
├── docker-compose.yml
├── Dockerfile.api / Dockerfile.airflow / Dockerfile.mlflow / Dockerfile.evidently
├── requirements.txt / requirements-airflow.txt
├── dags/                        # Entraînement et monitoring
├── docker/                      # Initialisation et configuration des services
├── sql/                         # Schémas et migrations
├── scripts/                     # Opérations Git/DVC
├── raw/ / prepared/             # Fichiers logiques versionnés avec DVC
├── streamlit/                   # Interface et Dockerfile associé
├── src/
│   ├── api/                     # Routes, sécurité et journal des prédictions
│   ├── data/                    # Collecte, préparation, chargement et traçabilité
│   ├── features/                # Enrichissements et géolocalisation
│   ├── models/                  # Entraînement, artefacts, comparaison et prédiction
│   ├── pipeline/                # Étapes appelées par Airflow
│   └── monitoring/              # Chargement des références et rapports Evidently
├── monitoring/                  # Prometheus, Grafana et exporters
├── .github/workflows/           # Intégration continue et livraison
├── reports/figures/             # Illustrations du projet
├── annexes/                     # Annexe d'architecture détaillée
└── README.md
```

L’[annexe d’architecture](./annexes/compagnon_immo_architecture_detaillee.md) complète ce README pour l’exploitation, les contrats techniques et les limites connues.
