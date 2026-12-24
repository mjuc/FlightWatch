import json
from calendar import monthrange
from datetime import date, timedelta

from currency import convert
from db import connect
from sources import month_fares

CACHE_MINUTES = 60
CURRENCY = "PLN"          # planner always displays PLN


def month_days(month: str):
    y, m = map(int, month.split("-"))
    return [date(y, m, d) for d in range(1, monthrange(y, m)[1] + 1)]


def next_month(month: str) -> str:
    y, m = map(int, month.split("-"))
    return f"{y + (m == 12):04d}-{m % 12 + 1:02d}"


def scan(origins, destination, month, duration, source, use_cache=True):
    """Return [{origin, depart, return, out_price, ret_price, total}] sorted by total."""
    key_origins = ",".join(sorted(origins))
    with connect() as conn, conn.cursor() as cur:
        if use_cache:
            cur.execute("""
                SELECT results FROM flightwatch.planner_scans
                WHERE origins=%s AND destination=%s AND month=%s
                AND duration_days=%s AND source=%s
                AND scanned_at > now() - make_interval(mins => %s)
                ORDER BY scanned_at DESC LIMIT 1
            """, (key_origins, destination, month, duration, source, CACHE_MINUTES))
            row = cur.fetchone()
            if row:
                return row[0]

        options = []
        skipped = []
        ret_month = next_month(month)
        for origin in origins:
            try:
                out_map = month_fares(source, origin, destination, month)
                ret_map = month_fares(source, destination, origin, ret_month)
                ret_map |= month_fares(source, destination, origin, month)
            except Exception as exc:      # Wizz: ValidationError InvalidMarket = route not served
                print(f"[skip] {origin}->{destination}: {exc}")
                skipped.append(origin)
                continue

            for d in month_days(month):
                if d not in out_map:
                    continue
                # duration = calendar days inclusive -> duration-1 nights away
                rd = d + timedelta(days=max(duration - 1, 0))
                if rd not in ret_map:
                    continue
                out_price, out_itin, out_cur = out_map[d]
                ret_price, ret_itin, ret_cur = ret_map[rd]
                out_price = convert(out_price, out_cur, CURRENCY)
                ret_price = convert(ret_price, ret_cur, CURRENCY)
                options.append({
                    "origin": origin,
                    "destination": destination,
                    "depart": d.isoformat(),
                    "return": rd.isoformat(),
                    "out_price": out_price,
                    "ret_price": ret_price,
                    "total": round(out_price + ret_price, 2),
                    "itinerary": f"{out_itin} | {ret_itin}",
                })
        options.sort(key=lambda o: o["total"])

        cur.execute("""
            INSERT INTO flightwatch.planner_scans
                (origins, destination, month, duration_days, source, results)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (key_origins, destination, month, duration, source,
            json.dumps(options)))
        return options
