import os
import time
from datetime import date, timedelta

from db import connect, init_db
from sources import ALL_SOURCES, fetch_price, day_fares
from currency import convert

SCAN_DELAY = float(os.environ.get("SCAN_DELAY_SEC", 3))
FIXED_WINDOW = int(os.environ.get("FIXED_WINDOW_DAYS", 14))


def search_options(origins, destination, depart_date, return_date=None,
                currency="PLN", adults=1):
    """Search EVERY airline source for the fixed dates, from EVERY origin
    airport -> list of options sorted by price. Used by the web form: user
    picks one option, then it becomes a watch with that option's origin and
    airline `source`.

    `origins` may be a list of IATA codes or a comma separated string.
    Prices are the GROUP TOTAL for `adults` adults (see sources.py for why
    children/infants are not supported)."""
    if isinstance(origins, str):
        origins = [o.strip() for o in origins.split(",") if o.strip()]
    opts = []
    for origin in origins:
        for src in ALL_SOURCES:
            try:
                out = day_fares(src, origin, destination, depart_date,
                                currency, adults=adults)
                if out is None:
                    continue
                out_p = convert(out[0], out[2], currency)
                if return_date:
                    ret = day_fares(src, destination, origin, return_date,
                                    currency, adults=adults)
                    if ret is None:
                        continue
                    ret_p = convert(ret[0], ret[2], currency)
                    total = round(out_p + ret_p, 2)
                    itin = f"{out[1]} | {ret[1]}"
                else:
                    total = out_p
                    itin = out[1]
                opts.append(dict(
                    source=src, origin=origin, destination=destination,
                    depart_date=depart_date, return_date=return_date,
                    price=total, currency=currency, itinerary=itin,
                ))
            except Exception as exc:
                print(f"[warn] {src} {origin}->{destination}: {exc}")
                continue
    opts.sort(key=lambda o: o["price"])
    return opts


def scan_dates(watch):
    if watch["depart_date"]:
        yield watch["depart_date"]
    else:
        today = date.today()
        for i in range(FIXED_WINDOW):
            d = today + timedelta(days=i + 1)
            if watch["return_date"] is None or d < watch["return_date"]:
                yield d


def main():
    init_db()
    fetched = 0
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id, origin, destination, depart_date, return_date,
                source, currency, adults
            FROM flightwatch.watches WHERE active
        """)
        cols = [c.name for c in cur.description]
        for raw in cur.fetchall():
            watch = dict(zip(cols, raw))
            for d in scan_dates(watch):
                try:
                    res = fetch_price(
                        watch["source"], watch["origin"], watch["destination"],
                        d, return_date=watch["return_date"],
                        currency=watch["currency"] or "PLN",
                        adults=watch.get("adults") or 1,
                    )
                except Exception as exc:
                    print(f"[warn] watch {watch['id']} {d}: {exc}")
                    continue
                if res:
                    price, itinerary = res
                    cur.execute("""
                        INSERT INTO flightwatch.prices
                            (watch_id, price, currency, depart_date, outbound_flight)
                        VALUES (%s, %s, %s, %s, %s)
                    """, (watch["id"], price, watch["currency"] or "PLN", d, itinerary))
                    fetched += 1
                time.sleep(SCAN_DELAY)
    print(f"fetched {fetched} price points")


if __name__ == "__main__":
    main()
