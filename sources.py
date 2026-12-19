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
        itin = (f"Ryanair {fl.get('flightNumber', '')} "
                f"{fl.get('time', ['', ''])[0]}-{fl.get('time', ['', ''])[-1]}")
        out[d] = (fare["price"]["value"], itin)
    return out


# ---------- wizz ----------

def _wizz_month(origin, dest, month):
    """Whole-month Wizz timetable via flywizz SDK.

    VERIFY: import path, class name, param names and response fields
    against the SDK's README + one interactive probe before trusting.
    Wizz ignores currency — quotes in departure-country currency.
    """
    from flywizz import WizzAir  # VERIFY

    y, m = map(int, month.split("-"))
    first = date(y, m, 1)
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    client = WizzAir()  # VERIFY constructor args
    tt = client.get_timetable(params={
        "departureStation": origin,
        "arrivalStation": dest,
        "fromDate": first.isoformat(),
        "toDate": last.isoformat(),
    })
    out = {}
    # VERIFY structure — assume per-day entries with price.amount
    for day in (getattr(tt, "days", None) or []):
        pass
    return out


# ---------- dispatcher ----------

_MONTH_FETCHERS = {"ryanair": _ryanair_month, "wizz": _wizz_month}


def month_fares(source, origin, dest, month, currency="PLN"):
    fn = _MONTH_FETCHERS[source]
    if source == "ryanair":
        return fn(origin, dest, month, currency)
    return fn(origin, dest, month)


def fetch_price(source, origin, dest, d, return_date=None, currency="PLN"):
    """One-way or round-trip total price for given date(s)."""
    out = month_fares(source, origin, dest, d.isoformat()[:7], currency).get(d)
    if out is None:
        return None
    if not return_date:
        return out
    ret = month_fares(source, dest, origin, return_date.isoformat()[:7], currency).get(return_date)
    if ret is None:
        return None
    return out[0] + ret[0], f"{out[1]} | {ret[1]}"
