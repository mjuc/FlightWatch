import os
import time
from datetime import date, timedelta

from db import connect, init_db
from sources import fetch_price

SCAN_DELAY = float(os.environ.get("SCAN_DELAY_SEC", 3))
FIXED_WINDOW = int(os.environ.get("FIXED_WINDOW_DAYS", 14))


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
                source, currency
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
