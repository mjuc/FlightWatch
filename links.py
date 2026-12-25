"""Booking links for the supported airlines.

Each builder takes route + dates and returns a URL that opens the airline's
site with the flight(s) ready to book. URL shapes can drift — keep them here.
"""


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

    The old hash-based /en-gb/flights/book#/booking/... URL loads an empty
    app now — the current deep-link is the select-flight path
    (segments: origin/dest/dateOut[/dateIn]/adults/children/infants/?).
    """
    url = (f"https://www.wizzair.com/en-gb/booking/select-flight/"
           f"{origin}/{dest}/{depart.isoformat()}")
    if ret:
        url += f"/{ret.isoformat()}"
    url += "/1/0/0"
    return url


_BUILDERS = {"ryanair": ryanair, "wizz": wizz}
_LABEL = {"ryanair": "Ryanair", "wizz": "Wizz Air"}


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
