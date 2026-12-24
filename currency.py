"""Currency conversion with daily-cached FX rates.

Order of preference:
  1. Frankfurter  (api.frankfurter.dev — open source, no API key, ECB rates)
  2. NBP          (api.nbp.pl — Polish National Bank, tables A then B, PLN mid)
  3. last rate stored in flightwatch.fx_rates (offline fallback)

No API keys are needed, so nothing new goes in .env.
"""

import json
import urllib.request
from datetime import date

FRANKFURTER = "https://api.frankfurter.dev/v1/latest?base={base}&symbols={quote}"
NBP_TABLE = "https://api.nbp.pl/api/exchangerates/tables/{table}/?format=json"
TIMEOUT = 10

# per-process memo: (base, quote) -> rate (rates are daily anyway)
_memo = {}
# per-process memo of NBP tables: {"A": {code: mid}, "B": {...}}
_nbp_tables = {}


def _get_json(url):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.load(resp)


def _from_frankfurter(base, quote):
    data = _get_json(FRANKFURTER.format(base=base, quote=quote))
    rate = (data.get("rates") or {}).get(quote)
    if rate is None:
        raise ValueError(f"Frankfurter: brak kursu {base}->{quote}")
    return float(rate)


def _nbp_table(letter):
    """{code: PLN per 1 unit} for NBP table A or B (cached per process)."""
    if letter not in _nbp_tables:
        data = _get_json(NBP_TABLE.format(table=letter))
        rates = {}
        for item in (data[0].get("rates") or []) if data else []:
            rates[item["code"]] = float(item["mid"])
        _nbp_tables[letter] = rates
    return _nbp_tables[letter]


def _nbp_pln_per_unit(code):
    for letter in ("A", "B"):
        try:
            table = _nbp_table(letter)
        except Exception:
            continue
        if code in table:
            return table[code]
    raise ValueError(f"NBP: brak kursu {code}")


def _from_nbp(base, quote):
    # NBP publishes PLN per unit; cross-convert through PLN.
    per_pln_base = 1.0 if base == "PLN" else _nbp_pln_per_unit(base)
    per_pln_quote = 1.0 if quote == "PLN" else _nbp_pln_per_unit(quote)
    return per_pln_base / per_pln_quote


def _db_get(conn, base, quote, today=None):
    with conn.cursor() as cur:
        if today:
            cur.execute("""SELECT rate, source FROM flightwatch.fx_rates
                           WHERE base=%s AND quote=%s AND fetched_on=%s""",
                        (base, quote, today))
        else:
            cur.execute("""SELECT rate, source FROM flightwatch.fx_rates
                           WHERE base=%s AND quote=%s
                           ORDER BY fetched_on DESC LIMIT 1""",
                        (base, quote))
        return cur.fetchone()


def _db_put(conn, base, quote, rate, source):
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO flightwatch.fx_rates (base, quote, rate, fetched_on, source)
            VALUES (%s, %s, %s, CURRENT_DATE, %s)
            ON CONFLICT (base, quote, fetched_on) DO UPDATE
                SET rate=EXCLUDED.rate, source=EXCLUDED.source
        """, (base, quote, rate, source))


def rate(base, quote):
    """Exchange rate: 1 unit of `base` in `quote`."""
    base, quote = base.upper(), quote.upper()
    if base == quote:
        return 1.0
    key = (base, quote)
    if key in _memo:
        return _memo[key]

    conn = None
    try:
        from db import connect
        conn = connect()
    except Exception:
        conn = None

    # 1. today's rate already stored?
    if conn:
        try:
            row = _db_get(conn, base, quote, today=date.today())
            if row:
                _memo[key] = float(row[0])
                return _memo[key]
        except Exception:
            pass

    # 2. Frankfurter, then NBP
    for name, fn in (("frankfurter", _from_frankfurter), ("nbp", _from_nbp)):
        try:
            r = fn(base, quote)
            if r and r > 0:
                _memo[key] = r
                if conn:
                    try:
                        _db_put(conn, base, quote, r, name)
                        conn.commit()
                    except Exception:
                        pass
                return r
        except Exception as exc:
            print(f"[fx] {name} {base}->{quote} failed: {exc}")

    # 3. last stored rate (offline fallback)
    if conn:
        try:
            row = _db_get(conn, base, quote)
            if row:
                print(f"[fx] using stale {base}->{quote} rate from {row[1]} ({row[0]})")
                _memo[key] = float(row[0])
                return _memo[key]
        except Exception:
            pass

    raise ValueError(f"nie można pobrać kursu {base}->{quote}")


def convert(amount, base, quote):
    """Convert `amount` from `base` currency to `quote` currency."""
    base, quote = (base or "PLN").upper(), (quote or "PLN").upper()
    if base == quote:
        return float(amount)
    return round(float(amount) * rate(base, quote), 2)
