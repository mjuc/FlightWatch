import json
from calendar import monthrange
from datetime import date, timedelta

from currency import convert
from db import connect
from monthwatcher import weekend_ok
from sources import ALL_SOURCES, month_fares

CACHE_MINUTES = 60
CURRENCY = "PLN"          # planner always displays PLN


def month_days(month: str):
    y, m = map(int, month.split("-"))
    return [date(y, m, d) for d in range(1, monthrange(y, m)[1] + 1)]


def next_month(month: str) -> str:
    y, m = map(int, month.split("-"))
    return f"{y + (m == 12):04d}-{m % 12 + 1:02d}"


def _scan_route(origins, destination, month, duration, sources,
                max_stops=0, adults=1, use_cache=True):
    """Scan one destination across every airline source: cheapest date
    pairs for every origin. Each option carries its `source` (the airline
    that produced it).

    Cached per route (the cache holds UNFILTERED results — weekend /
    target-price filters are applied afterwards so the cache stays valid)."""
    key_origins = ",".join(sorted(origins))
    cache_source = "+".join(sources)
    with connect() as conn, conn.cursor() as cur:
        if use_cache:
            cur.execute("""
                SELECT results FROM flightwatch.planner_scans
                WHERE origins=%s AND destination=%s AND month=%s
                AND duration_days=%s AND source=%s AND max_stops=%s
                AND adults=%s
                AND scanned_at > now() - make_interval(mins => %s)
                ORDER BY scanned_at DESC LIMIT 1
            """, (key_origins, destination, month, duration, cache_source,
                max_stops, adults, CACHE_MINUTES))
            row = cur.fetchone()
            if row:
                return row[0]

        options = []
        ret_month = next_month(month)
        for source in sources:
            for origin in origins:
                try:
                    out_map = month_fares(source, origin, destination, month,
                                        max_stops=max_stops, adults=adults)
                    ret_map = month_fares(source, destination, origin,
                                        ret_month, max_stops=max_stops,
                                        adults=adults)
                    ret_map |= month_fares(source, destination, origin,
                                        month, max_stops=max_stops,
                                        adults=adults)
                except Exception as exc:      # Wizz: ValidationError InvalidMarket = route not served
                    print(f"[skip] {source} {origin}->{destination}: {exc}")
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
                        "source": source,
                        "origin": origin,
                        "destination": destination,
                        "depart": d.isoformat(),
                        "return": rd.isoformat(),
                        "out_price": out_price,
                        "ret_price": ret_price,
                        "total": round(out_price + ret_price, 2),
                        "itinerary": f"{out_itin} | {ret_itin}",
                    })

        cur.execute("""
            INSERT INTO flightwatch.planner_scans
                (origins, destination, month, duration_days, source,
                max_stops, adults, results)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """, (key_origins, destination, month, duration, cache_source,
            max_stops, adults, json.dumps(options)))
        return options


def scan(origins, destinations, month, duration, sources=None,
        weekend_only=False, target_price=None, max_stops=0, adults=1,
        use_cache=True):
    """Cheapest date pairs for origins x destinations, sorted by total.

    Queries ALL airline sources (unless `sources` is given); each option is
    tagged with the airline that produced it (see `o["source"]`).

    Same filters as month watches:
      * weekend_only  – at least one interior day on Sat/Sun
        (same weekend_ok() rule as monthwatcher)
      * target_price  – keep only options at or below the target
      * max_stops     – 0 = direct only (google source; the Ryanair/Wizz
        adapters only ever return direct day fares anyway)
      * adults        – group size; every source returns the GROUP TOTAL
        (Ryanair scales server-side, Wizz is multiplied locally, Google
        natively). Children/infants are not supported — see sources.py.
    """
    if sources is None:
        sources = ALL_SOURCES
    options = []
    for dest in destinations:
        options.extend(_scan_route(
            origins, dest, month, duration, sources, max_stops=max_stops,
            adults=adults, use_cache=use_cache))

    if weekend_only:
        options = [o for o in options
                if weekend_ok(date.fromisoformat(o["depart"]),
                                date.fromisoformat(o["return"]))]
    if target_price is not None:
        options = [o for o in options if o["total"] <= float(target_price)]

    options.sort(key=lambda o: o["total"])
    return options
