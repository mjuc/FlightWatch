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


def fetch_google(origin, dest, d, return_date=None):
    """Via fli CLI — calls Google's GetShoppingResults RPC directly."""
    import json
    import subprocess

    cmd = ["fli", "flights", origin, dest, d.isoformat(), "--format", "json"]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if out.returncode != 0:
        raise RuntimeError(f"fli failed: {out.stderr.strip()[:200]}")
    data = json.loads(out.stdout)
    flights = data.get("flights", [])
    if not flights:
        return None   # NB: fli also returns empty on throttle — see caveat
    priced = [f for f in flights if f.get("price")]
    if not priced:
        return None
    best = min(priced, key=lambda f: f["price"])
    return int(best["price"]), json.dumps(best)[:200]  # TODO: prettier itinerary from schema check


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

# ---------- source: wizz ----------

def fetch_wizz(origin, dest, d, currency="PLN", return_date=None):
    """Cheapest Wizz fare for one day via flywizz SDK (be.wizzair.com timetableV2).

    VERIFY BEFORE TRUSTING: param/method names below follow flywizz's README
    (get_timetable -> search/timetableV2). Run the interactive probe from the
    README first and adjust names/fields to whatever it actually returns.
    Wizz ignores our currency — quotes in departure-country currency.
    """
    from flywizz import WizzAir  # VERIFY import path & class name

    client = WizzAir()  # VERIFY: may need country/locale args, see SDK docs
    tt = client.get_timetable(params={
        "departureStation": origin,
        "arrivalStation": dest,
        "fromDate": d.isoformat(),
        "toDate": d.isoformat(),
    })
    # VERIFY the returned structure: expect per-day entries with price + flight
    days = getattr(tt, "days", None) or tt.get("days", []) if hasattr(tt, "get") else []
    priced = []
    for day in days:
        p = getattr(day, "price", None) or (day.get("price") if hasattr(day, "get") else None)
        amt = getattr(p, "amount", None) or (p.get("amount") if hasattr(p, "get") else None)
        if amt:
            priced.append(float(amt))
    if not priced:
        return None
    # VERIFY currency field; WAW departures come back in PLN already
    cur = getattr(tt, "currency", "PLN")
    return int(min(priced)), f"Wizz {origin}-{dest} ({cur})"

FETCHERS = {
    "ryanair": fetch_ryanair,
    "wizz": fetch_wizz,
    "google": fetch_google,
}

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
