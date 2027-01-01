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
    notify_emails TEXT,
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
    max_stops INT NOT NULL DEFAULT 0,
    adults INT NOT NULL DEFAULT 1,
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
    max_stops INT NOT NULL DEFAULT 0,
    adults INT NOT NULL DEFAULT 1,
    target_price DECIMAL(8,2) NOT NULL,
    currency CHAR(3) DEFAULT 'PLN',
    notify_emails TEXT,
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

-- 2026-12-20: return leg may now be flown by another airline (carrier label
-- "ryanair+wizz"); dedupe must distinguish those from same-airline combos.
ALTER TABLE flightwatch.month_watch_alerts
    ADD COLUMN IF NOT EXISTS source TEXT;
DROP INDEX IF EXISTS flightwatch.ux_month_alerts;
CREATE UNIQUE INDEX IF NOT EXISTS ux_month_alerts2
    ON flightwatch.month_watch_alerts
    (watch_id, origin, COALESCE(origin_return, origin), destination,
    depart_date, COALESCE(return_date, DATE '1900-01-01'),
    COALESCE(source, ''));

-- daily FX rates (Frankfurter -> NBP fallback), used to convert Wizz fares
-- quoted in the departure station's currency to the watch currency.
CREATE TABLE IF NOT EXISTS flightwatch.fx_rates (
    base CHAR(3) NOT NULL,
    quote CHAR(3) NOT NULL,
    rate DOUBLE PRECISION NOT NULL,
    fetched_on DATE NOT NULL DEFAULT CURRENT_DATE,
    source TEXT,
    PRIMARY KEY (base, quote, fetched_on)
);

-- 2026-12-25: per-watch e-mail recipients (comma separated, NULL = fall back
-- to NOTIFY_TO from the environment).
ALTER TABLE flightwatch.watches
    ADD COLUMN IF NOT EXISTS notify_emails TEXT;
ALTER TABLE flightwatch.month_watches
    ADD COLUMN IF NOT EXISTS notify_emails TEXT;

-- 2026-12-30: prices.currency was added to CREATE TABLE later than the
-- deployed table was created; backfill it (history page reads it).
ALTER TABLE flightwatch.prices
    ADD COLUMN IF NOT EXISTS currency CHAR(3) DEFAULT 'PLN';

-- 2026-12-30: max_stops (0 = direct only, applies to google source).
-- Same drift story: CREATE TABLE is IF NOT EXISTS, deployed table predates it.
ALTER TABLE flightwatch.month_watches
    ADD COLUMN IF NOT EXISTS max_stops INT NOT NULL DEFAULT 0;
ALTER TABLE flightwatch.planner_scans
    ADD COLUMN IF NOT EXISTS max_stops INT NOT NULL DEFAULT 0;

-- 2027-01: adults (group size, default 1). Every source prices the GROUP
-- TOTAL for this count (see the passenger note in sources.py). Children/
-- infants are deliberately unsupported — no Ryanair/Wizz endpoint prices
-- them, so the app compares adult-group totals only.
ALTER TABLE flightwatch.month_watches
    ADD COLUMN IF NOT EXISTS adults INT NOT NULL DEFAULT 1;
ALTER TABLE flightwatch.planner_scans
    ADD COLUMN IF NOT EXISTS adults INT NOT NULL DEFAULT 1;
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
