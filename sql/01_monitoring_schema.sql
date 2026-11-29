-- Journal des prédictions de l'API, utilisé par le monitoring (schéma monitoring).

CREATE SCHEMA IF NOT EXISTS monitoring;

CREATE TABLE IF NOT EXISTS monitoring.prediction_logs (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    request_id UUID NOT NULL,
    model_version INTEGER NOT NULL,
    code_commune TEXT NOT NULL,
    type_local TEXT NOT NULL,
    surface_reelle_bati DOUBLE PRECISION NOT NULL,
    nombre_pieces_principales INTEGER NOT NULL,
    surface_terrain DOUBLE PRECISION,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    distance_lyon_km DOUBLE PRECISION,
    nombre_lots INTEGER,
    annee_mutation INTEGER,
    niveau_vie_median DOUBLE PRECISION,
    densite_population DOUBLE PRECISION,
    prix_m2_estime DOUBLE PRECISION NOT NULL,
    valeur_totale_estimee DOUBLE PRECISION,
    prix_total_reel NUMERIC,
    feedback_received_at TIMESTAMPTZ,
    CONSTRAINT uq_prediction_logs_request_id UNIQUE (request_id)
);

CREATE INDEX IF NOT EXISTS idx_prediction_logs_version_date
    ON monitoring.prediction_logs (model_version, created_at);