import os

import psycopg

SCHEMA = """
CREATE SCHEMA IF NOT EXISTS flightwatch;

CREATE TABLE IF NOT EXISTS flightwatch.watches (
    id SERIAL PRIMARY KEY,
    origin CHAR(3) NOT NULL,
    destination CHAR(3) NOT NULL,
    depart_date DATE,
    return_date DATE,
    target_price DECIMAL(8,2),
    currency CHAR(3) DEFAULT 'PLN',
    source TEXT DEFAULT 'ryanair',
    active BOOLEAN DEFAULT TRUE,
    last_notified_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS flightwatch.prices (
    id BIGSERIAL PRIMARY KEY,
    watch_id INT NOT NULL REFERENCES flightwatch.watches(id) ON DELETE CASCADE,
    price DECIMAL(8,2) NOT NULL,
    currency CHAR(3) DEFAULT 'PLN',
    depart_date DATE,
    outbound_flight TEXT,
    fetched_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_prices_watch_time
    ON flightwatch.prices (watch_id, fetched_at DESC);

-- cached planner scans (raw option list as JSON)
CREATE TABLE IF NOT EXISTS flightwatch.planner_scans (
    id SERIAL PRIMARY KEY,
    origins TEXT NOT NULL,          -- normalised "GND,WAW"
    destination CHAR(3) NOT NULL,
    month CHAR(7) NOT NULL,          -- "YYYY-MM"
    duration_days INT NOT NULL,
    source TEXT NOT NULL,
    results JSONB NOT NULL,
    scanned_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS flightwatch.month_watches (
    id SERIAL PRIMARY KEY,
    origins TEXT NOT NULL,             -- "GDN,WAW"
    destinations TEXT NOT NULL,        -- "BCN,ALC"
    month CHAR(7) NOT NULL,            -- "YYYY-MM"
    duration_days INT NOT NULL DEFAULT 3,
    weekend_only BOOLEAN DEFAULT FALSE,
    target_price DECIMAL(8,2) NOT NULL,
    currency CHAR(3) DEFAULT 'PLN',
    active BOOLEAN DEFAULT TRUE,
    last_notified_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- latest scan snapshot per watch (replaced each scan)
CREATE TABLE IF NOT EXISTS flightwatch.month_watch_results (
    id BIGSERIAL PRIMARY KEY,
    watch_id INT NOT NULL REFERENCES flightwatch.month_watches(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    origin CHAR(3) NOT NULL,
    origin_return CHAR(3),             -- NULL = one-way
    destination CHAR(3) NOT NULL,
    depart_date DATE NOT NULL,
    return_date DATE,
    total DECIMAL(8,2) NOT NULL,
    currency CHAR(3) DEFAULT 'PLN',
    itinerary TEXT,
    scanned_at TIMESTAMPTZ DEFAULT now()
);

-- what was already emailed (dedupe)
CREATE TABLE IF NOT EXISTS flightwatch.month_watch_alerts (
    id BIGSERIAL PRIMARY KEY,
    watch_id INT NOT NULL REFERENCES flightwatch.month_watches(id) ON DELETE CASCADE,
    origin CHAR(3) NOT NULL,
    origin_return CHAR(3),
    destination CHAR(3) NOT NULL,
    depart_date DATE NOT NULL,
    return_date DATE,
    total DECIMAL(8,2) NOT NULL,
    alerted_at TIMESTAMPTZ DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_month_alerts
    ON flightwatch.month_watch_alerts
    (watch_id, origin, COALESCE(origin_return, origin), destination,
    depart_date, COALESCE(return_date, DATE '1900-01-01'));

-- day-of-week flexibility for month watches: CSV of ISO weekdays "1".."7"
-- (1=Mon..7=Sun) that count as weekend-ish; empty/NULL + weekend_only=true
-- keeps the legacy Fri-Sun rule. Trip qualifies if it DEPARTS or RETURNS
-- on a selected day.
ALTER TABLE flightwatch.month_watches
    ADD COLUMN IF NOT EXISTS weekdays TEXT;
"""


def connect():
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=int(os.environ.get("POSTGRES_PORT", 5432)),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    )


def init_db():
    with connect() as conn, conn.cursor() as cur:
        cur.execute(SCHEMA)


if __name__ == "__main__":
    init_db()
    print("schema ready")
