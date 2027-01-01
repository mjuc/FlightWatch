from datetime import date, datetime, timezone
from pathlib import Path
import re

from fastapi import BackgroundTasks, FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from db import connect, init_db
from monthnames import month_label, month_options, resolve_month
from monthwatcher import scan_watch_by_id
from planner import scan
from links import airline_name, book_links, leg_arrivals, leg_times
from fetcher import search_options

EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")


def norm_emails(raw):
    """Comma-separated form input -> cleaned CSV or None (fallback to NOTIFY_TO)."""
    addrs = [a.strip().strip("\"'") for a in (raw or "").split(",")]
    addrs = [a for a in addrs if a]
    for a in addrs:
        if not EMAIL_RE.fullmatch(a):
            raise ValueError(f"invalid e-mail address: {a!r}")
    return ",".join(addrs) or None

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI()
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def datefmt(d):
    """Frontend date format: DD-MM-YYYY."""
    if isinstance(d, str):
        try:
            d = date.fromisoformat(d[:10])
        except ValueError:
            return d
    try:
        return d.strftime("%d-%m-%Y")
    except AttributeError:
        return d


def _globals(request):
    return {"months": month_options(), "month_label": month_label, "d": datefmt}


templates = Jinja2Templates(directory=BASE_DIR / "templates")
templates.context_processors.append(_globals)


def safe_month(value):
    """Resolve a month picker value ('2', 'Luty', '2027-02') to 'YYYY-MM';
    fall back to next month if unparseable."""
    try:
        return resolve_month(value)
    except ValueError:
        return month_options()[0]["value"]


@app.on_event("startup")
def startup():
    init_db()


@app.get("/")
def home(request: Request):
    return templates.TemplateResponse(request, "home.html", {})


# ---------------- watches (existing, unchanged behaviour) ----------------

@app.get("/watches")
def watches(request: Request):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT w.*, l.price AS last_price, l.fetched_at AS last_fetch,
                COUNT(p.id) AS samples
            FROM flightwatch.watches w
            LEFT JOIN LATERAL (
                SELECT price, fetched_at FROM flightwatch.prices
                WHERE watch_id = w.id ORDER BY fetched_at DESC LIMIT 1
            ) l ON true
            LEFT JOIN flightwatch.prices p ON p.watch_id = w.id
            GROUP BY w.id, l.price, l.fetched_at
            ORDER BY w.id
        """)
        cols = [c.name for c in cur.description]
        watches = [dict(zip(cols, r)) for r in cur.fetchall()]
    for w in watches:
        w["source_label"] = airline_name(w["source"])
    return templates.TemplateResponse(request, "watches.html", {"watches": watches})


@app.post("/watches/search")
def watches_search(
    request: Request,
    origin: str = Form(...),
    destination: str = Form(...),
    depart_date: date = Form(...),
    return_date: date | None = Form(None),
    target_price: float = Form(...),
    currency: str = Form("PLN"),
    adults: int = Form(1),
    notify_emails: str = Form(""),
):
    """Search every airline for the fixed dates from every selected origin
    airport, let the user pick a flight.

    The user does not choose an airline up front — we query all sources and
    present the found options; picking one creates the watch with that
    airline's `source` (and that option's origin airport)."""
    emails = norm_emails(notify_emails)
    adults = min(max(1, adults), 9)     # sane clamp: 1..9 passengers
    origin_list = [o.strip().upper() for o in origin.replace(" ", ",").split(",")
                   if o.strip()]
    options = search_options(
        origin_list, destination.strip().upper(),
        depart_date, return_date, currency, adults=adults)

    # decorate with airline display names / times / booking links
    for o in options:
        o["airline_names"] = airline_name(o["source"])
        o["depart_time"], o["ret_time"] = leg_times(o.get("itinerary"))
        o["arrive_time"], o["ret_arrive_time"] = leg_arrivals(o.get("itinerary"))
        o["book_links"] = book_links(
            o["source"], o["origin"], o["destination"],
            o["depart_date"], o["return_date"])

    return templates.TemplateResponse(request, "watches_search.html", {
        "options": options, "origins": ",".join(origin_list),
        "destination": destination.strip().upper(),
        "depart_date": depart_date, "return_date": return_date,
        "target_price": target_price, "currency": currency,
        "adults": adults, "notify_emails": emails or "",
    })


@app.post("/watches")
def add_watch(
    origin: str = Form(...),
    destination: str = Form(...),
    depart_date: date | None = Form(None),
    return_date: date | None = Form(None),
    target_price: float | None = Form(None),
    currency: str = Form("PLN"),
    source: str = Form("ryanair"),
    adults: int = Form(1),
    notify_emails: str = Form(""),
):
    emails = norm_emails(notify_emails)
    adults = min(max(1, adults), 9)     # sane clamp: 1..9 passengers
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO flightwatch.watches
                (origin, destination, depart_date, return_date,
                target_price, currency, source, adults, notify_emails)
            VALUES (%s, %s, NULLIF(%s, NULL::date), NULLIF(%s, NULL::date),
                    %s, %s, %s, %s, %s)
        """, (origin.upper(), destination.upper(), depart_date, return_date,
            target_price, currency, source, adults, emails))
    return RedirectResponse("/watches", status_code=303)


@app.post("/watches/{watch_id}/delete")
def delete_watch(watch_id: int):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM flightwatch.watches WHERE id = %s", (watch_id,))
    return RedirectResponse("/watches", status_code=303)


@app.get("/watches/{watch_id}")
def history(request: Request, watch_id: int):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM flightwatch.watches WHERE id = %s", (watch_id,))
        cols = [c.name for c in cur.description]
        watch = dict(zip(cols, cur.fetchone()))
        cur.execute("""
            SELECT price, currency, depart_date, outbound_flight, fetched_at
            FROM flightwatch.prices WHERE watch_id = %s
            ORDER BY fetched_at DESC LIMIT 200
        """, (watch_id,))
        cols = [c.name for c in cur.description]
        prices = [dict(zip(cols, r)) for r in cur.fetchall()]
    return templates.TemplateResponse(
        request, "history.html", {"watch": watch, "prices": prices})


# ---------------- planner (new sub-app) ----------------

@app.get("/planner")
def planner_form(request: Request):
    return templates.TemplateResponse(request, "planner.html", {})


@app.post("/planner/scan")
def planner_scan(
    request: Request,
    month: str = Form(...),
    duration: int = Form(3),
    origins: str = Form(...),
    destination: str = Form(...),
    weekend_only: bool = Form(False),
    target_price: float | None = Form(None),
    max_stops: int = Form(0),
    adults: int = Form(1),
):
    origin_list = [o.strip().upper() for o in origins.replace(" ", ",").split(",") if o.strip()]
    dest_list = [d.strip().upper() for d in destination.replace(" ", ",").split(",") if d.strip()]
    month = safe_month(month)
    adults = min(max(1, adults), 9)     # sane clamp: 1..9 passengers
    options = scan(origin_list, dest_list, month, duration,
                weekend_only=weekend_only, target_price=target_price,
                max_stops=max(0, max_stops), adults=adults)

    # decorate each option with the airline that produced it
    for o in options:
        src = o.get("source") or ""
        o["airline_names"] = airline_name(src)
        o["depart_time"], o["ret_time"] = leg_times(o.get("itinerary"))
        o["arrive_time"], o["ret_arrive_time"] = leg_arrivals(o.get("itinerary"))
        o["book_links"] = book_links(
            src, o["origin"], o["destination"],
            date.fromisoformat(o["depart"]), date.fromisoformat(o["return"]))
    return templates.TemplateResponse(request, "planner_results.html", {
        "options": options, "month": month, "duration": duration,
        "origins": ",".join(origin_list), "destination": ",".join(dest_list),
        "weekend_only": weekend_only,
        "target_price": target_price, "max_stops": max(0, max_stops),
        "adults": adults,
    })


@app.post("/planner/watch")
def planner_watch(
    origin: str = Form(...),
    destination: str = Form(...),
    depart_date: date = Form(...),
    return_date: date = Form(...),
    target_price: float = Form(...),
    source: str = Form("ryanair"),
    adults: int = Form(1),
    notify_emails: str = Form(""),
):
    emails = norm_emails(notify_emails)
    adults = min(max(1, adults), 9)     # sane clamp: 1..9 passengers
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO flightwatch.watches
                (origin, destination, depart_date, return_date,
                target_price, currency, source, adults, notify_emails)
            VALUES (%s, %s, %s, %s, %s, 'PLN', %s, %s, %s)
        """, (origin, destination, depart_date, return_date, target_price,
            source, adults, emails))
    return RedirectResponse("/watches", status_code=303)

# ---------------- month watch (new) ----------------

@app.get("/month")
def month_list(request: Request):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT mw.*, COUNT(r.id) AS option_count,
                MIN(r.total) AS min_total
            FROM flightwatch.month_watches mw
            LEFT JOIN flightwatch.month_watch_results r ON r.watch_id = mw.id
            GROUP BY mw.id ORDER BY mw.id
        """)
        cols = [c.name for c in cur.description]
        watches = [dict(zip(cols, r)) for r in cur.fetchall()]
    return templates.TemplateResponse(request, "month.html", {"watches": watches})


@app.post("/month")
def month_add(
    request: Request,
    background_tasks: BackgroundTasks,
    origins: str = Form(...),
    destinations: str = Form(...),
    month: str = Form(...),
    duration_days: int = Form(3),
    target_price: float = Form(...),
    weekend_only: bool = Form(False),
    max_stops: int = Form(0),
    adults: int = Form(1),
    currency: str = Form("PLN"),
    notify_emails: str = Form(""),
):
    norm = lambda s: ",".join(x.strip().upper() for x in s.split(",") if x.strip())
    month = safe_month(month)
    emails = norm_emails(notify_emails)
    adults = min(max(1, adults), 9)     # sane clamp: 1..9 passengers
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO flightwatch.month_watches
                (origins, destinations, month, duration_days, weekend_only,
                max_stops, adults, target_price, currency, notify_emails)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING id
        """, (norm(origins), norm(destinations), month, duration_days,
            weekend_only, max(0, max_stops), adults, target_price, currency,
            emails))
        watch_id = cur.fetchone()[0]
    # scan the brand-new watch right away, in the background so the redirect
    # isn't blocked by the (slow) Wizz/Ryanair scan
    background_tasks.add_task(scan_watch_by_id, watch_id)
    return RedirectResponse(f"/month/{watch_id}", status_code=303)


@app.post("/month/{watch_id}/delete")
def month_delete(watch_id: int):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM flightwatch.month_watches WHERE id=%s", (watch_id,))
    return RedirectResponse("/month", status_code=303)


@app.get("/month/{watch_id}")
def month_results(request: Request, watch_id: int):
    def recently_created(w):
        """True if the watch was created in the last 10 minutes — used to
        show 'scan in progress' instead of 'no results'."""
        created = w.get("created_at")
        if created is None:
            return False
        return (datetime.now(timezone.utc) - created).total_seconds() < 600

    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM flightwatch.month_watches WHERE id=%s", (watch_id,))
        cols = [c.name for c in cur.description]
        watch = dict(zip(cols, cur.fetchone()))
        cur.execute("""
            SELECT * FROM flightwatch.month_watch_results
            WHERE watch_id=%s ORDER BY total LIMIT 300
        """, (watch_id,))
        cols = [c.name for c in cur.description]
        options = [dict(zip(cols, r)) for r in cur.fetchall()]

    # decorate with airline display name, booking URL and departure/arrival times
    for o in options:
        o["depart_time"], o["ret_time"] = leg_times(o.get("itinerary"))
        o["arrive_time"], o["ret_arrive_time"] = leg_arrivals(o.get("itinerary"))
        o["airline_names"] = airline_name(o["source"])
        o["book_links"] = book_links(
            o["source"], o["origin"], o["destination"],
            o["depart_date"], o["return_date"])
    return templates.TemplateResponse(request, "month_results.html",
                                    {"watch": watch, "options": options,
                                    "scanning": not options and recently_created(watch)})