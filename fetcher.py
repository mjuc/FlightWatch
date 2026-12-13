# Fetch current fares for all active watches and store them.

# Sources:
#   - google : fast-flights lib (Google Flights protobuf endpoint, no browser)
#   - ryanair: unofficial public JSON endpoint, no key needed

import os
import time
from datetime import date, timedelta

import psycopg

from db import init_db

SCAN_DELAY = float(os.environ.get("SCAN_DELAY_SEC", 3))
FIXED_WINDOW = int(os.environ.get("FIXED_WINDOW_DAYS", 14))


# ---------- source: google ----------

def fetch_google(origin, dest, d, return_date=None):
    """Return (price:int, itinerary:str) or None if no result.

    NOTE: verify FlightData kwargs against your installed fast-flights
    version — the round-trip signature has changed between releases.
    """
    from fast_flights import FlightData, Passengers, get_flights

    fd = [FlightData(date=d.isoformat(), from_airport=origin, to_airport=dest)]
    trip = "one-way"
    if return_date:
        fd[0].return_date = return_date.isoformat()  # check: may need kwarg in ctor
        trip = "round-trip"

    result = get_flights(
        flight_data=fd,
        trip=trip,
        seat="economy",
        passengers=Passengers(adults=1),
        fetch_mode="fallback",
    )
    flights = getattr(result, "flights", [])
    priced = [(int(getattr(f, "price", 0)), f) for f in flights if getattr(f, "price", None)]
    if not priced:
        return None
    price, flight = min(priced, key=lambda x: x[0])
    itinerary = f"{getattr(flight, 'name', '?')} {getattr(flight, 'departure', '')}-" \
                f"{getattr(flight, 'arrival', '')} ({getattr(flight, 'duration', '')})"
    return price, itinerary


# ---------- source: ryanair ----------

def fetch_ryanair(origin, dest, d):
    """Cheapest one-way fare for that day via Ryanair's public JSON endpoint.

    Undocumented but stable for years. Extend with easyJet etc. as needed.
    """
    import json
    import urllib.request

    url = (
        f"https://services-api.ryanair.com/farfnd/v4/oneWayFares/"
        f"{origin}/{dest}/cheapestPerDay?outboundMonthOfDate={d.isoformat()}&currency=EUR"
    )
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.load(resp)
    for fare in data.get("outboundFareChronologicalData", {}).get("fares", []):
        if fare.get("day", "").startswith(d.isoformat()) and fare.get("price"):
            flight = fare.get("flight", {})
            itinerary = (f"Ryanair {flight.get('flightNumber', '')} "
                         f"{flight.get('time', ['', ''])[0]}-"
                         f"{flight.get('time', ['', ''])[-1]}")
            return fare["price"]["value"], itinerary
    return None


FETCHERS = {"google": fetch_google, "ryanair": fetch_ryanair}


def scan_dates(watch):
    """Yield concrete departure dates for a watch (fixed date or flexible window)."""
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
    with psycopg.connect(host=os.environ["POSTGRES_HOST"],
                          port=int(os.environ.get("POSTGRES_PORT", 5432)),
                          dbname=os.environ["POSTGRES_DB"],
                          user=os.environ["POSTGRES_USER"],
                          password=os.environ["POSTGRES_PASSWORD"]) as conn, \
            conn.cursor() as cur:
        cur.execute("""
            SELECT id, origin, destination, depart_date, return_date, source
            FROM flightwatch.watches WHERE active
        """)
        cols = [c.name for c in cur.description]
        for raw in cur.fetchall():
            watch = dict(zip(cols, raw))
            fn = FETCHERS[watch["source"]]
            for d in scan_dates(watch):
                try:
                    res = fn(watch["origin"], watch["destination"], d,
                             watch["return_date"])
                except Exception as exc:
                    print(f"[warn] watch {watch['id']} {d}: {exc}")
                    continue
                if res:
                    price, itinerary = res
                    cur.execute("""
                        INSERT INTO flightwatch.prices
                            (watch_id, price, depart_date, outbound_flight)
                        VALUES (%s, %s, %s, %s)
                    """, (watch["id"], price, d, itinerary))
                    fetched += 1
                time.sleep(SCAN_DELAY)
    print(f"fetched {fetched} price points")


if __name__ == "__main__":
    main()
