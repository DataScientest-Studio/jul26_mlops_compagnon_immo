"""Job Evidently : compare les prédictions journalisées à la référence du champion
et produit les rapports (workspace Evidently et copie HTML)."""

import logging
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text

from src.monitoring.chargement_evidently import _lire_parquet, charger_reference, rapport_drift, rapport_qualite

log = logging.getLogger(__name__)

WORKSPACE_DIR = Path(os.getenv("EVIDENTLY_WORKSPACE", "/evidently_workspace"))
NOM_PROJET = "Compagnon Immo - Monitoring"
FENETRE_JOURS = int(os.getenv("MONITORING_WINDOW_DAYS", "7"))
MIN_LIGNES = int(os.getenv("MONITORING_MIN_ROWS", "100"))


def _engine():
    url = os.getenv("MONITORING_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("MONITORING_DATABASE_URL (ou DATABASE_URL) vers immobilier_db est absent")
    return create_engine(url, pool_pre_ping=True)


def calculer_fenetre(fin: datetime, jours: int = FENETRE_JOURS):
    fin = fin if fin.tzinfo else fin.replace(tzinfo=timezone.utc)
    return fin - timedelta(days=jours), fin


def compter_logs(version: int, debut: datetime, fin: datetime) -> int:
    engine = _engine()
    try:
        with engine.connect() as cx:
            return int(cx.execute(text("""
                SELECT COUNT(*) FROM monitoring.prediction_logs
                WHERE model_version = :v AND created_at >= :d AND created_at < :f
            """), {"v": version, "d": debut, "f": fin}).scalar_one())
    finally:
        engine.dispose()


def lire_logs(version: int, debut: datetime, fin: datetime) -> pd.DataFrame:
    """Entrées journalisées, prediction (€/m²) et prix réel (€) s'il existe."""
    
    engine = _engine()
    try:
        with engine.connect() as cx:
            df = pd.read_sql_query(text("""
                SELECT code_commune, type_local, surface_reelle_bati,
                       nombre_pieces_principales, surface_terrain,
                       latitude, longitude, distance_lyon_km, nombre_lots, annee_mutation,
                       niveau_vie_median, densite_population,
                       prix_m2_estime AS prediction, prix_total_reel
                FROM monitoring.prediction_logs
                WHERE model_version = :v AND created_at >= :d AND created_at < :f
            """), cx, params={"v": version, "d": debut, "f": fin})
    finally:
        engine.dispose()
    df["code_commune"] = df["code_commune"].astype(str).str.zfill(5)
    for col in ("surface_reelle_bati", "nombre_pieces_principales", "surface_terrain",
                "latitude", "longitude", "distance_lyon_km", "nombre_lots", "annee_mutation",
                "niveau_vie_median", "densite_population", "prediction", "prix_total_reel"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def enregistrer_dans_workspace(snapshot, horodatage: datetime, type_rapport: str = "drift") -> str:
    """Ajoute le rapport au workspace Evidently + copie HTML."""

    from evidently.ui.workspace import Workspace

    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    ws = Workspace.create(str(WORKSPACE_DIR / "workspace"))
    projet = next((p for p in ws.list_projects() if p.name == NOM_PROJET), None)
    if projet is None:
        projet = ws.create_project(NOM_PROJET)
        projet.save()
    ws.add_run(projet.id, snapshot)

    dossier_html = WORKSPACE_DIR / "html"
    dossier_html.mkdir(exist_ok=True)
    chemin = dossier_html / f"{type_rapport}_{horodatage:%Y%m%dT%H%M%S}.html"
    snapshot.save_html(str(chemin))
    return str(chemin)


def executer_evidently(version: int, debut: datetime, fin: datetime) -> dict:
    """Compare la fenêtre de production à la référence et
    produit les trois rapports pour du modèle `version`."""

    reference, schema, info = charger_reference(version=version)
    courant = lire_logs(version, debut, fin)
    if courant.empty:
        raise ValueError("Aucune prédiction dans la fenêtre : rien à comparer")

    metadata = {
        "model_name": info["model_name"],
        "model_version": str(info["version"]),
        "mlflow_run_id": info["run_id"],
        "prepared_dataset_id": str(info["prepared_dataset_id"] or "inconnu"),
        "window_start": debut.isoformat(),
        "window_end": fin.isoformat(),
    }

    reference_uri = f"runs:/{info['run_id']}/evidently/reference_train.parquet"

    # Production Drift : prédictions de la fenêtre contre la référence
    snapshot = rapport_drift(reference, courant, schema, metadata={
        **metadata,
        "report_type": "production drift",
        "reference_uri": reference_uri,
    })
    snapshot.set_name("Production Drift")
    html = enregistrer_dans_workspace(snapshot, fin)

    # Input Drift : jeu de test du champion contre la référence
    fichier_test = "datasets/test_set.parquet"
    test = _lire_parquet(info["run_id"], fichier_test)
    snapshot_input_drift = rapport_drift(reference, test, schema, metadata={
        **metadata,
        "report_type": "input drift",
        "current_uri": f"runs:/{info['run_id']}/{fichier_test}",
    })
    snapshot_input_drift.set_name("Input Drift")
    html_input_drift = enregistrer_dans_workspace(snapshot_input_drift, fin, "input_drift")

    # Qualité : lignes dont le prix réel est connu
    valides = courant[["prediction", "prix_total_reel", "surface_reelle_bati"]].apply(
        lambda serie: serie.map(math.isfinite)
    ).all(axis=1)
    donnees_qualite = courant.loc[
        valides & courant["prix_total_reel"].gt(0) & courant["surface_reelle_bati"].gt(0)
    ].copy()
    donnees_qualite["target"] = donnees_qualite["prix_total_reel"] / donnees_qualite["surface_reelle_bati"]
    donnees_qualite = donnees_qualite.loc[donnees_qualite["target"].map(math.isfinite)]
    
    html_qualite = None
    nb_verites_terrain = int(len(donnees_qualite))
    if nb_verites_terrain >= 2:
        snapshot_qualite = rapport_qualite(donnees_qualite, metadata={
            **metadata,
            "report_type": "model quality",
            "source": "monitoring.prediction_logs",
        })
        snapshot_qualite.set_name("Model Quality")
        html_qualite = enregistrer_dans_workspace(snapshot_qualite, fin, "qualite")
    else:
        log.info("Rapport qualité ignoré : %s ligne(s) avec vérité terrain (minimum : 2)", nb_verites_terrain)

    return {
        "version": info["version"],
        "prepared_dataset_id": info["prepared_dataset_id"],
        "html": html,
        "html_input_drift": html_input_drift,
        "html_qualite": html_qualite,
        "nb_verites_terrain": nb_verites_terrain,
    }
