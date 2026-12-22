-- V20261222175740722: Create measurements table for Engineering Measurement Board
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    metric_value REAL NOT NULL CHECK (typeof(metric_value) IN ('integer', 'real')),
    unit TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_measurements_created_at
    ON measurements (created_at DESC, id DESC);
