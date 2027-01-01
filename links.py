"""Booking links for the supported airlines.

Each builder takes route + dates and returns a URL that opens the airline's
site with the flight(s) ready to book. URL shapes can drift — keep them here.
"""
import re


def ryanair(origin, dest, depart, ret=None):
    """Ryanair booking deep-link (route + dates; departure time is picked
    on their site from the day's flights)."""
    url = (f"https://www.ryanair.com/pl/pl/trip/flights/select?"
        f"adults=1&teens=0&children=0&infants=0"
        f"&dateOut={depart.isoformat()}&connectedFlights=0"
        f"&originIata={origin}&destinationIata={dest}"
        f"&promoCode=&isConnectedOneWay=false")
    if ret:
        url += f"&dateIn={ret.isoformat()}"
    return url


def wizz(origin, dest, depart, ret=None):
    """Wizz Air booking deep-link.

    Lands one step before flight selection so the passenger count can be
    adjusted before continuing. Older variants:
    /en-gb/flights/book#/booking/...            – dead SPA hash route
    /en-gb/booking/select-flight/.../1/0/0      – locks 1 adult (pax tail)
    Current: /en-gb/booking/select-flight/{org}/{dst}/{dateOut}[/{dateIn}]
    — the app opens the route/day preselected and lets the passenger config
    be changed before continuing.
    """
    url = (f"https://www.wizzair.com/en-gb/booking/select-flight/"
        f"{origin}/{dest}/{depart.isoformat()}")
    if ret:
        url += f"/{ret.isoformat()}"
    return url


_BUILDERS = {"ryanair": ryanair, "wizz": wizz}
_LABEL = {"ryanair": "Ryanair", "wizz": "Wizz Air"}


def google(origin, dest, depart, ret=None):
    """Google Flights deep-link for an arbitrary carrier pair (route+dates,
    one-way unless `ret`). Used for airline codes that have no direct
    booking deep-link in here yet (LOT, KLM, Lufthansa, ...)."""
    base = (f"https://www.google.com/travel/flights?q="
            f"{origin}-to-{dest}-{depart.isoformat()}")
    if ret:
        base += f"-then-{dest}-to-{origin}-{ret.isoformat()}"
    return base


def airline_label(code):
    """Any airline code -> display name via _LABEL, else neutral Google label."""
    return _LABEL.get(code, "Google")

_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}\b")


def first_time(text):
    """First 'HH:MM' in a string ('Ryanair FR1234 06:10-09:20' -> '06:10')."""
    m = _TIME_RE.search(text or "")
    return m.group(0) if m else None


def leg_time_pairs(itinerary):
    """[(departure, arrival), ...] for each leg of an itinerary string.

    Legs are separated by '|'. Within a leg the first 'HH:MM' is the
    departure and the last one (if there is more than one) is the arrival
    at that leg's final destination — e.g. '06:10-09:20' for a direct
    flight, 'GDN 06:00 + WAW 09:00-12:00' for a connection. Arrival is
    None when the source does not provide it (Wizz timetable).
    """
    out = []
    for leg in (itinerary or "").split("|"):
        times = _TIME_RE.findall(leg)
        dep = times[0] if times else None
        arr = times[-1] if len(times) > 1 else None
        out.append((dep, arr))
    return out


def leg_times(itinerary):
    """Departure times for the legs of an itinerary string ('A t1 | B t2').

    Returns (out_time, ret_time); either may be None.
    """
    pairs = leg_time_pairs(itinerary)
    out = pairs[0][0] if pairs else None
    ret = pairs[1][0] if len(pairs) > 1 else None
    return out, ret


def leg_arrivals(itinerary):
    """Arrival times for the legs of an itinerary string.

    Returns (out_arrival, ret_arrival); either may be None.
    """
    pairs = leg_time_pairs(itinerary)
    out = pairs[0][1] if pairs else None
    ret = pairs[1][1] if len(pairs) > 1 else None
    return out, ret


def lot_column(itinerary, origin, destination, origin_return=None):
    """'Lot' column text with airports added to every leg.

    The stored itinerary only carries times/airline ("Wizz 16:30 |
    Wizz 20:20"), which is ambiguous for month watches with several
    origins/destinations. Prefix each leg with its route:
        GDN→BCN 06:10-09:20 | BCN→GDN 12:10-15:20
    The return leg goes back to `origin_return` (open-jaw) or `origin`.
    """
    legs = [leg.strip() for leg in (itinerary or "").split("|")]
    out = []
    if legs and legs[0]:
        out.append(f"{origin}→{destination} {legs[0]}")
    if len(legs) > 1 and legs[1]:
        back = origin_return or origin
        out.append(f"{destination}→{back} {legs[1]}")
    return " | ".join(out)


def airline_name(source):
    """'ryanair' / 'ryanair+wizz' -> display name(s).

    Unknown codes (google-fed carriers like LO/KL/LH) fall back to the
    neutral 'Google' label — the name that actually books the itinerary."""
    if not source:
        return ""
    return " + ".join(airline_label(s.strip())
                    for s in source.split("+"))


def book_links(source, origin, dest, depart, ret=None):
    """Booking URLs for a possibly mixed-airline trip.

    Returns [(airline_label, url), ...]:
      * same airline out+return -> one entry covering both legs
      * mixed ('ryanair+wizz')  -> two entries: outbound site, return site
    Carriers without a dedicated deep-link builder (google-fed results:
    LOT, KLM, Lufthansa, ...) route through the Google Flights search.
    """
    parts = [s.strip() for s in (source or "").split("+") if s.strip()]
    out_air = parts[0] if parts else None
    ret_air = parts[1] if len(parts) > 1 else out_air
    links = []
    if out_air:
        if out_air in _BUILDERS:
            links.append((_LABEL[out_air],
                        _BUILDERS[out_air](origin, dest, depart, ret)))
        else:
            links.append((airline_label(out_air),
                        google(origin, dest, depart, ret)))
    if ret and ret_air != out_air:
        if ret_air in _BUILDERS:
            links.append((_LABEL[ret_air],
                        _BUILDERS[ret_air](dest, origin, ret)))
        elif ret_air:
            links.append((airline_label(ret_air),
                        google(dest, origin, ret)))
    return links
