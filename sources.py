import json
import urllib.request
from datetime import date, timedelta


# ---------- ryanair ----------

# NOTE on passengers (verified live 2026-12/2027-01 against farfnd v4):
#   * adultPaxCount is honoured ONLY by the list endpoint oneWayFares?...
#     (returns the day's cheapest fare as a TOTAL for N adults). The
#     whole-month cheapestPerDay endpoint ignores every pax parameter, so
#     for adults > 1 we fan out one request per day of the month (a day
#     takes ~0.2 s; a 31-day month at 6 workers measured 6.8 s, no 429s).
#   * childPaxCount / infantPaxCount / teenPaxCount are ACCEPTED by the
#     endpoint but IGNORED — the returned price is identical to
#     adults-only (checked: adultPaxCount=2 with/without childPaxCount=1).
#     Ryanair's booking availability API (which does price children) is
#     gated from non-browser hosts ("409 Availability declined"), so
#     child/infant fares are simply not obtainable here. Only Google
#     quotes children/infants (and then only approximately), which would
#     make a mixed-source result set inconsistent — that is why the app
#     takes adults only.

def _ryanair_day(origin, dest, d, currency="PLN", adults=1):
    """One day's cheapest Ryanair fare via farfnd list endpoint.

    Honours adultPaxCount (the returned price is the total for N adults).
    Returns (price, itinerary, currency) or None.
    """
    url = (
        f"https://services-api.ryanair.com/farfnd/v4/oneWayFares?"
        f"departureAirportIataCode={origin}&arrivalAirportIataCode={dest}"
        f"&outboundDepartureDateFrom={d}&outboundDepartureDateTo={d}"
        f"&currency={currency}&adultPaxCount={adults}"
    )
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.load(resp)
    fares = data.get("fares") or []
    if not fares:
        return None
    o = fares[0].get("outbound") or {}
    price = (o.get("price") or {}).get("value")
    if price is None:
        return None
    dep_iso = o.get("departureDate") or ""
    arr_iso = o.get("arrivalDate") or ""
    hh = dep_iso[11:16] if len(dep_iso) >= 16 else ""
    hh_arr = arr_iso[11:16] if len(arr_iso) >= 16 else ""
    times = f"{hh}-{hh_arr}" if hh and hh_arr else hh
    num = str(o.get("flightNumber") or "").strip()
    itin = (f"Ryanair {num} {times}".rstrip() if num
            else f"Ryanair {times}".strip())
    return (float(price), itin, currency)


def _ryanair_month(origin, dest, month, currency="PLN", adults=1):
    """Whole-month cheapest-per-day. One HTTP call (adults == 1).

    With adults > 1 the per-day list endpoint is queried concurrently
    (cheapestPerDay ignores the pax count) — the returned prices are
    group totals for `adults` passengers.
    """
    if adults > 1:
        import calendar
        from concurrent.futures import ThreadPoolExecutor

        y, m = map(int, month.split("-"))
        ndays = calendar.monthrange(y, m)[1]
        days = [date(y, m, i) for i in range(1, ndays + 1)]

        def fetch(d):
            try:
                return d, _ryanair_day(origin, dest, d, currency, adults)
            except Exception as exc:
                print(f"[skip] ryanair per-day {origin}->{dest} {d}: {exc}")
                return d, None

        out = {}
        with ThreadPoolExecutor(max_workers=6) as ex:
            for d, got in ex.map(fetch, days):
                if got is not None:
                    out[d] = got
        return out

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
        arr_iso = fare.get("arrivalDate") or ""
        hh = dep_iso[11:16] if len(dep_iso) >= 16 else \
            (fl.get("time") or [""])[0]
        hh_arr = arr_iso[11:16] if len(arr_iso) >= 16 else ""
        times = f"{hh}-{hh_arr}" if hh and hh_arr else hh
        num = str(fl.get("flightNumber", "") or "").strip()
        itin = (f"Ryanair {num} {times}".rstrip() if num
                else f"Ryanair {times}".strip())
        out[d] = (fare["price"]["value"], itin, currency)
    return out


# ---------- wizz ----------

def _wizz_month(origin, dest, month, adults=1):
    """Whole-month Wizz timetable via flywizz SDK (timetableV2).

    Wizz accepts adultCount/childCount/infantCount in the request body but
    the timetable endpoint always returns the PER-PERSON fare (verified
    live: 1 vs 2 adults both quote 119.0 PLN). So we ask for the counts
    (cheap, harmless) and multiply by `adults` locally to get the group
    total. Children/infants are not priced on this endpoint at all —
    see the passenger note in the ryanair section.
    """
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
        adults=adults,
    ))
    out = {}
    for day in days:
        if day.price is None:          # day without a priced flight
            continue
        d = day.departure_date.date()
        # Wizz's timetable carries departure times only (no arrival), and the
        # cheapest fare of the day may belong to a specific departure. One
        # time in the itinerary = departure, no arrival (see links.leg_time_pairs).
        chosen = next((x for x in day.departures
                       if getattr(x, "is_cheapest_of_the_day", False)),
                      day.departures[0] if day.departures else None)
        hh = chosen.departure.strftime("%H:%M") if chosen else ""
        # Wizz quotes in the departure station's currency, no server-side
        # override — the currency travels with the price so it can be converted.
        out[d] = (float(day.price.amount) * adults, f"Wizz {hh}".strip(),
                  day.price.currency)
    return out


# ---------- google ----------
#
# Uses the `fast-flights` library (protobuf `tfs` query -> Google Flights
# page, parses the embedded AF_initDataCallback payload). Keyless, but Google
# serves an EU-consent interstitial without a consent cookie, so the HTTP
# client is shimmed below: consent cookie injected + curl_cffi kwarg/UA drift
# smoothed over. One HTTP request per date (round-trip = 2), unlike the
# whole-month endpoints above — callers pace it (see GOOGLE_PAUSE_S).
# Price is Google's market aggregate for that day; the airline label comes
# from the cheapest direct itinerary Google returns (max_stops=0 — hub
# connections are NOT included).

_GOOGLE_CONSENT_COOKIE = "CAESEwgDEgk0ODE3Nzk3MjQaAmVuIAEaBgiA_LyaBg"
GOOGLE_PAUSE_S = 0.4


def _google_browser_types():
    try:
        from curl_cffi.requests.impersonate import BrowserTypeLiteral
        import typing
        return set(typing.get_args(BrowserTypeLiteral))
    except Exception:
        return set()


def _shim_google_client():
    """Patch fast_flights.fetcher so requests work from a EU-consent region
    and across curl_cffi versions (fast-flights wants 0.20-era kwargs)."""
    import fast_flights.fetcher as ff
    if getattr(ff, "_fw_google_shim", False):
        return

    try:
        from curl_cffi.requests import Session
    except ImportError as exc:
        raise RuntimeError(
            "curl_cffi is required for the google source "
            "(pip install curl_cffi)") from exc

    supported = _google_browser_types()
    # newest -> oldest fallback for the underscore-named chrome_* targets
    for cand in ("chrome142", "chrome136", "chrome131", "chrome136"):
        if cand in supported:
            fallback = cand
            break
    else:
        fallback = None

    class GoogleClient(Session):
        """Consent cookie + tolerant kwargs for the fetcher's Client()."""

        def __init__(self, **kw):
            # kwarg drift: fast-flights passes curl_cffi>=0.20 args;
            # older runtimes reject them.
            for bad in ("impersonate_os", "referer", "cookie_store"):
                kw.pop(bad, None)
            # impersonation naming drift: 'chrome_145' (underscore) is newer
            # than some curl_cffi releases support; map to nearest available.
            imp = kw.get("impersonate")
            if imp == "chrome_145":
                kw["impersonate"] = fallback or imp
            super().__init__(**kw)
            self.cookies.set(
                "SOCS", _GOOGLE_CONSENT_COOKIE, domain=".google.com")

    ff.Client = GoogleClient
    ff._fw_google_shim = True


def _fmt_hm(pair):
    """Google time pair -> 'HH:MM'.

    Google drops trailing zero components and uses None for a leading zero:
    [8] -> 08:00, [None, 31] -> 00:31, [18, 20] -> 18:20."""
    try:
        padded = [*(pair or []), None, None]
        return f"{padded[0] or 0:02d}:{padded[1] or 0:02d}"
    except Exception:
        return ""


def _parse_hhmm(dtime):
    """fast-flights SimpleDatetime -> 'HH:MM'.

    SimpleDatetime.time is a plain (hour, minute) tuple."""
    try:
        t = dtime.time
        if isinstance(t, tuple):
            return f"{t[0]:02d}:{t[1]:02d}"
        return f"{t.hour:02d}:{t.minute:02d}"
    except (AttributeError, IndexError):
        return ""


GOOGLE_PAUSE_S = 0.4            # between day requests (see monthwatcher too)
GOOGLE_BOT_RETRY_S = (15, 40)   # backoff when Google serves "Verifying..."

# Airlines that already have a direct adapter (faster, dedicated endpoints).
# Google aggregates them too, so its rows for these carriers are dropped to
# avoid duplicates in merged results. Matched by name or IATA code, case
# insensitive.
_COVERED_AIRLINES = ("ryanair", "wizz air", "wizzair", "wizz", "fr", "w6")


def _is_covered_airline(airlines):
    """True when the itinerary's marketing airline(s) include a carrier
    whose dedicated adapter already covers this route."""
    for a in (airlines or []):
        name = str(a).strip().lower()
        if name in _COVERED_AIRLINES:
            return True
    return False


def _google_fetch_html(q):
    """Fetch the Google Flights result HTML, distinguishing the transient
    'Verifying...' bot-check page (85 KB shell, no ds:1 payload) from real
    results. Returns html or None when Google refused (caller backs off)."""
    from fast_flights.fetcher import fetch_flights_html, get_flights
    html = fetch_flights_html(q)
    if 'class="ds:1"' not in html:
        return None
    if "Verifying" in html[:5000]:
        return None
    return html


def _google_parse(html):
    """Parse the fetched html. Tries fast_flights' own parser first; when it
    chokes on a price-less row (sold-out fare) falls back to a tolerant scan
    of the same ds:1 payload."""
    from fast_flights.parser import parse
    try:
        return parse(html)
    except Exception:
        return _google_parse_tolerant(html) or None


def _google_parse_tolerant(html):
    """Tolerant parser over the ds:1 payload, skipping unparsable rows."""
    import json
    import re

    m = re.search(r'<script class="ds:1"[^>]*>(.*?)</script>', html,
                flags=re.S)
    if not m:
        return None
    try:
        data = m.group(1).split("data:", 1)[1].rsplit(",", 1)[0]
        payload = json.loads(data)
    except Exception:
        return None
    rows = (payload[3] or [None])[0]
    if not rows:
        return None
    out = []
    for k in rows:
        try:
            price = k[1][0][1]
            flight = k[0]
            airlines = flight[1] or ["?"]
            segs = []
            for sf in flight[2]:
                segs.append({
                    "from": sf[3],
                    "dep": sf[8] or [],
                    "arr": sf[10] or [],
                })
            out.append((price, airlines, segs))
        except Exception:
            continue
    return out


def _google_pair(origin, dest, day, currency="PLN", max_stops=0, adults=1):
    """One fast-flights one-way query for a single date.
    Returns (cheapest price, itinerary string) or None.

    `max_stops`: maximum number of intermediate stops (0 = direct only,
    None = any). Handles Google's transient bot-check ('Verifying...' shell)
    with a bounded backoff — the same class of throttling Wizz's 503 was.

    `adults`: Google prices the GROUP total for the passenger mix — it is
    the only source here that does. Children/infants exist in the query
    model (Passengers(children=…, infants_in_seat=…, infants_on_lap=…)) but
    are intentionally NOT exposed by the app: no Ryanair/Wizz endpoint
    prices them (see the passenger note above the Ryanair section), so a
    mixed-source result set would compare incomparable totals.
    """
    import time

    from fast_flights import FlightQuery, Passengers, create_query

    _shim_google_client()

    q = create_query(
        flights=[FlightQuery(date=day.isoformat(),
                            from_airport=origin, to_airport=dest,
                            max_stops=max_stops)],
        trip="one-way",
        seat="economy",
        passengers=Passengers(adults=adults),
        currency=currency,
        language="en-US",
    )

    res = None
    for attempt in range(len(GOOGLE_BOT_RETRY_S) + 1):
        try:
            html = _google_fetch_html(q)
        except Exception:
            html = None
        if html is not None:
            res = _google_parse(html)
            if res is not None:
                break
        if attempt < len(GOOGLE_BOT_RETRY_S):
            time.sleep(GOOGLE_BOT_RETRY_S[attempt])
    if res is None:
        return None

    cheapest = None
    for f in res:
        if isinstance(f, tuple):
            # tolerant-parser row: (price, airlines, segs[{from,dep,arr}])
            price, airlines, segs = f
            if _is_covered_airline(airlines):
                continue
            stops = len(segs) - 1
            if max_stops is not None and stops > max_stops:
                continue
            times = [_seg_time(s["from"], s["dep"], s.get("arr"))
                     for s in segs]
            itin = " + ".join(times)
            itin = f"{'/'.join(airlines[:2])} {itin}".strip()
            if cheapest is None or price < cheapest[0]:
                cheapest = (price, itin)
            continue
        price = getattr(f, "price", None)
        if price is None:
            continue
        if _is_covered_airline(getattr(f, "airlines", []) or []):
            continue
        segs = getattr(f, "flights", []) or []
        stops = len(segs) - 1
        if max_stops is not None and stops > max_stops:
            continue
        if cheapest is None or price < cheapest[0]:
            airlines = getattr(f, "airlines", []) or ["?"]
            times = [f"{s.from_airport.code} "
                     f"{_seg_times_text(_parse_hhmm(s.departure), _parse_hhmm(s.arrival))}"
                     for s in segs]
            itin = " + ".join(times) if times else ""
            itin = f"{'/'.join(airlines[:2])} {itin}".strip()
            cheapest = (price, itin)
    return cheapest


def _seg_times_text(dep, arr):
    """'06:10-09:20' (or just '06:10' when arrival is unknown)."""
    if dep and arr:
        return f"{dep}-{arr}"
    return dep or ""


def _seg_time(code, dep_pair, arr_pair):
    """'GDN 06:10-09:20' for one segment of the tolerant parser."""
    return f"{code} {_seg_times_text(_fmt_hm(dep_pair), _fmt_hm(arr_pair))}".strip()


def _google_month(origin, dest, month, currency="PLN", max_stops=0, adults=1):
    """day-by-day Google Flights scan -> {date: (price, itin, currency)}."""
    import calendar
    import time

    y, m = map(int, month.split("-"))
    ndays = calendar.monthrange(y, m)[1]
    out = {}
    for day in range(1, ndays + 1):
        d = date(y, m, day)
        got = _google_pair(origin, dest, d, currency, max_stops=max_stops,
                           adults=adults)
        if got is None:
            continue
        price, itin = got
        out[d] = (float(price), itin or "Google", currency)
        time.sleep(GOOGLE_PAUSE_S)
    return out


# ---------- dispatcher ----------

_MONTH_FETCHERS = {"ryanair": _ryanair_month, "wizz": _wizz_month,
                "google": _google_month}

# every airline source the app knows about (month watches scan all of them)
ALL_SOURCES = ("ryanair", "wizz", "google")


def month_fares(source, origin, dest, month, currency="PLN", max_stops=0,
                adults=1):
    """Whole-month cheapest-per-day fares for one route.

    `max_stops` applies to the google source only (Ryanair/Wizz adapters
    return direct flights only anyway — the whole-month endpoints are
    built around non-stop day fares).

    `adults`: group size. Ryanair total comes from adultPaxCount (per-day
    fan-out when >1), Wizz is multiplied locally, Google is quoted as a
    group total. Children/infants are NOT supported anywhere end to end —
    see the passenger note above the ryanair section.
    """
    fn = _MONTH_FETCHERS[source]
    if source == "ryanair":
        return fn(origin, dest, month, currency, adults=adults)
    if source == "google":
        return fn(origin, dest, month, currency, max_stops=max_stops,
                  adults=adults)
    return fn(origin, dest, month, adults=adults)


def day_fares(source, origin, dest, d, currency="PLN", max_stops=0, adults=1):
    """Cheapest fare for ONE specific date on one source.

    Google is queried for just that date (a single HTTP request); the
    Ryanair/Wizz adapters are whole-month endpoints, so the day is picked
    from the month map — except Ryanair with adults > 1, which uses the
    single-day endpoint directly (the month path would fan out to 31
    requests for one day).
    """
    if source == "google":
        got = _google_pair(origin, dest, d, currency, max_stops=max_stops,
                           adults=adults)
        if got is None:
            return None
        price, itin = got
        return (float(price), itin, currency)
    if source == "ryanair" and adults > 1:
        try:
            got = _ryanair_day(origin, dest, d, currency, adults)
        except Exception:
            return None
        return got
    return month_fares(source, origin, dest, d.isoformat()[:7], currency,
                       max_stops=max_stops, adults=adults).get(d)


def fetch_price(source, origin, dest, d, return_date=None, currency="PLN",
                adults=1):
    """One-way or round-trip total price for given date(s), in `currency`.

    The price is the GROUP TOTAL for `adults` adults on every source
    (Ryanair scales server-side, Wizz is multiplied in _wizz_month,
    Google prices the group natively)."""
    from currency import convert

    out = day_fares(source, origin, dest, d, currency, adults=adults)
    if out is None:
        return None
    out_p = convert(out[0], out[2], currency)
    if not return_date:
        return out_p, out[1]
    ret = day_fares(source, dest, origin, return_date, currency,
                    adults=adults)
    if ret is None:
        return None
    ret_p = convert(ret[0], ret[2], currency)
    return round(out_p + ret_p, 2), f"{out[1]} | {ret[1]}"
