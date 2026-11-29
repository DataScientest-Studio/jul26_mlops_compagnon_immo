"""Monitoring : journal de production contre référence du champion.

Deux tâches : vérifier les données, puis produire les rapports Evidently.
"""
from datetime import datetime, timezone

from airflow.sdk import dag, get_current_context, task
from airflow.sdk.exceptions import AirflowSkipException


def _fenetre():
    from src.monitoring.job_evidently import calculer_fenetre

    ctx = get_current_context()
    run = ctx["dag_run"]
    fin = ctx.get("data_interval_end") or getattr(run, "run_after", None) or datetime.now(timezone.utc)
    return calculer_fenetre(fin)


@dag(
    dag_id="monitoring_evidently",
    schedule="0 6 1 * *",  # le 1er de chaque mois à 06:00 UTC
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 1},
    tags=["monitoring", "evidently"],
)
def monitoring_evidently():

    @task
    def verifier_donnees() -> dict:
        from src.monitoring.chargement_evidently import resoudre_version
        from src.monitoring.job_evidently import MIN_LIGNES, compter_logs

        debut, fin = _fenetre()
        champion = resoudre_version()
        n = compter_logs(champion["version"], debut, fin)
        if n < MIN_LIGNES:
            raise AirflowSkipException(
                f"{n} prédictions pour le champion V{champion['version']} "
                f"sur la fenêtre (minimum {MIN_LIGNES}) : monitoring ignoré.")
        return {
            "version": champion["version"],
            "n_logs": n,
            "debut": debut.isoformat(),
            "fin": fin.isoformat(),
        }

    @task
    def calculer_evidently(fenetre: dict) -> dict:
        from src.monitoring.job_evidently import executer_evidently

        return executer_evidently(
            version=fenetre["version"],
            debut=datetime.fromisoformat(fenetre["debut"]),
            fin=datetime.fromisoformat(fenetre["fin"]),
        )

    fenetre = verifier_donnees()
    calculer_evidently(fenetre)


monitoring_evidently()
