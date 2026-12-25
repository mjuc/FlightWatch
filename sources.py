import json
import urllib.request
from datetime import date, timedelta


# ---------- ryanair ----------

def _ryanair_month(origin, dest, month, currency="PLN"):
    """Whole-month cheapest-per-day. One HTTP call. Returns {date: (price, itin)}."""
    out = {}
    url = (
        f"https://services-api.ryanair.com/farfnd/v4/oneWayFares/"
        f"{origin}/{dest}/cheapestPerDay?outboundMonthOfDate={month}-01"
        f"&currency={currency}"
    )
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.load(resp)
    # response shape: {"outbound": {"fares": [{day, price:{value,...}, flight:{...}}]}, ...}
    fares = (data.get("outbound") or {}).get("fares") or \
            (data.get("outboundFareChronologicalData") or {}).get("fares") or []
    for fare in fares:
        if not fare.get("price"):
            continue
        try:
            d = date.fromisoformat(fare["day"][:10])
        except (KeyError, ValueError):
            continue
        fl = fare.get("flight") or {}
        # the cheap-per-day endpoint puts times in departureDate (ISO), not
        # in flight.time; keep a flightNumber when present
        dep_iso = fare.get("departureDate") or ""
        hh = dep_iso[11:16] if len(dep_iso) >= 16 else \
             (fl.get("time") or [""])[0]
        num = str(fl.get("flightNumber", "") or "").strip()
        itin = (f"Ryanair {num} {hh}".rstrip() if num
                else f"Ryanair {hh}".strip())
        out[d] = (fare["price"]["value"], itin, currency)
    return out


# ---------- wizz ----------

def _wizz_month(origin, dest, month):
    """Whole-month Wizz timetable via flywizz SDK (timetableV2)."""
    from calendar import monthrange
    from datetime import datetime

    from flywizz import TimetableSearch, WizzAir

    y, m = map(int, month.split("-"))
    first = datetime(y, m, 1)
    last = datetime(y, m, monthrange(y, m)[1])

    client = WizzAir()
    days = client.get_timetable(TimetableSearch(
        origin=origin,
        destination=dest,
        date_from=first,
        date_to=last,
    ))
    out = {}
    for day in days:
        if day.price is None:          # day without a priced flight
            continue
        d = day.departure_date.date()
        times = "-".join(x.departure.strftime("%H:%M")
                        for x in day.departures[:2])
        # Wizz quotes in the departure station's currency, no server-side
        # override — the currency travels with the price so it can be converted.
        out[d] = (float(day.price.amount), f"Wizz {times}", day.price.currency)
    return out


# ---------- dispatcher ----------

_MONTH_FETCHERS = {"ryanair": _ryanair_month, "wizz": _wizz_month}


def month_fares(source, origin, dest, month, currency="PLN"):
    fn = _MONTH_FETCHERS[source]
    if source == "ryanair":
        return fn(origin, dest, month, currency)
    return fn(origin, dest, month)


def fetch_price(source, origin, dest, d, return_date=None, currency="PLN"):
    """One-way or round-trip total price for given date(s), in `currency`."""
    from currency import convert

    out = month_fares(source, origin, dest, d.isoformat()[:7], currency).get(d)
    if out is None:
        return None
    out_p = convert(out[0], out[2], currency)
    if not return_date:
        return out_p, out[1]
    ret = month_fares(source, dest, origin, return_date.isoformat()[:7], currency).get(return_date)
    if ret is None:
        return None
    ret_p = convert(ret[0], ret[2], currency)
    return round(out_p + ret_p, 2), f"{out[1]} | {ret[1]}"
