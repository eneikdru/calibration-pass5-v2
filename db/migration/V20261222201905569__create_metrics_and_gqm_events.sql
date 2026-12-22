-- BARCAN-TAG-08: Local SQLite schema for measurements and Q1-Q3 GQM telemetry events
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
    metric_value REAL NOT NULL,
    unit TEXT DEFAULT '',
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS gqm_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL CHECK(
        event_type IN ('create_ok', 'create_422', 'delete_ok', 'api_latency_ms')
    ),
    latency_ms REAL CHECK(latency_ms IS NULL OR latency_ms >= 0.0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_measurements_created_at
    ON measurements (created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_gqm_events_type_created_at
    ON gqm_events (event_type, created_at DESC);
