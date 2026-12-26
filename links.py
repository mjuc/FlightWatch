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

_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}\b")


def first_time(text):
    """First 'HH:MM' in a string ('Ryanair FR1234 06:10-09:20' -> '06:10')."""
    m = _TIME_RE.search(text or "")
    return m.group(0) if m else None


def leg_times(itinerary):
    """Departure times for the legs of an itinerary string ('A t1 | B t2').

    Returns (out_time, ret_time); either may be None.
    """
    legs = [leg.strip() for leg in (itinerary or "").split("|")]
    out = first_time(legs[0]) if legs else None
    ret = first_time(legs[1]) if len(legs) > 1 else None
    return out, ret


def airline_name(source):
    """'ryanair' / 'ryanair+wizz' -> display name(s)."""
    if not source:
        return ""
    return " + ".join(_LABEL.get(s.strip(), s.strip())
                      for s in source.split("+"))


def book_links(source, origin, dest, depart, ret=None):
    """Booking URLs for a possibly mixed-airline trip.

    Returns [(airline_label, url), ...]:
      * same airline out+return -> one entry covering both legs
      * mixed ('ryanair+wizz')  -> two entries: outbound site, return site
    Legs we cannot build a URL for are skipped.
    """
    parts = [s.strip() for s in (source or "").split("+") if s.strip()]
    out_air = parts[0] if parts else None
    ret_air = parts[1] if len(parts) > 1 else out_air
    links = []
    if out_air in _BUILDERS:
        links.append((_LABEL[out_air],
                      _BUILDERS[out_air](origin, dest, depart, ret)))
    if ret and ret_air != out_air and ret_air in _BUILDERS:
        links.append((_LABEL[ret_air],
                      _BUILDERS[ret_air](dest, origin, ret)))
    return links
