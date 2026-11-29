-- Crée les bases de MLflow et d'Airflow si elles n'existent pas encore.
-- La base de l'application (POSTGRES_DB) est créée par PostgreSQL à l'initialisation de son dossier.
SELECT 'CREATE DATABASE mlflow_metadata'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'mlflow_metadata')\gexec
SELECT 'CREATE DATABASE airflow_metadata'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airflow_metadata')\gexec
