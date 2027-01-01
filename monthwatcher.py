import calendar
import html
import time
from datetime import date, timedelta

from currency import convert
from db import connect, init_db
from sources import month_fares
from links import book_links, leg_arrivals, leg_times, lot_column
from notifier import send_email

SOURCES = ("ryanair", "wizz", "google")
WEEKEND_DEPART = {4, 5}     # Fri, Sat  (short-hop fallback)
WEEKEND_RETURN = {5, 6}     # Sat, Sun  (short-hop fallback)
WEEKEND_DAYS = {5, 6}       # Sat, Sun  (Python weekday(): Mon=0)

WIZZ_PAUSE_S = 0.4          # small pause between Wizz calls (avoid 503)
GOOGLE_PAUSE_S = 0.5        # google: one req/day, avoid tripping rate limiting
RETRIES = 2


def cached_month_fares(cache, source, origin, dest, month, max_stops=0,
                       adults=1):
    """Memoised month_fares() for the duration of one scan.

    The origin x destination loop asks for the same (source, route, month)
    several times; caching cuts the number of Wizz/Ryanair calls (and the
    risk of Wizz 503 rate limiting) by roughly x4.
    """
    key = (source, origin, dest, month, max_stops, adults)
    if key in cache:
        return cache[key]
    if source == "wizz":
        time.sleep(WIZZ_PAUSE_S)
    if source == "google":
        time.sleep(GOOGLE_PAUSE_S)      # extra courtesy: req is per-date
    last_exc = None
    for attempt in range(RETRIES + 1):
        try:
            cache[key] = month_fares(source, origin, dest, month,
                                    max_stops=max_stops, adults=adults)
            return cache[key]
        except Exception as exc:
            last_exc = exc
            if "503" in str(exc) and attempt < RETRIES:
                time.sleep(2 ** attempt)      # 1s, 2s backoff
                continue
            break
    cache[key] = {}
    raise last_exc


def next_month(month):
    y, m = map(int, month.split("-"))
    return f"{y + (m == 12):04d}-{m % 12 + 1:02d}"


def weekend_ok(d, rd):
    """Weekend trip = at least one interior day (neither departure nor return)
    falls on Sat or Sun. Duration is in calendar days, so the trip spans
    dur-1 nights.
    dur=3 -> 2 nights: FRI-SUN, SAT-MON
    dur=4 -> 3 nights: THU-SUN, FRI-MON, SAT-TUE
    dur=5 -> 4 nights: WED-SUN, THU-MON, FRI-TUE, SAT-WED
    Short hops (<=2 days) have no interior day, so they keep the old rule:
    departs Fri/Sat or returns Sat/Sun (FRI-SAT, SAT-SUN).
    """
    if (rd - d).days < 2:
        return d.weekday() in WEEKEND_DEPART or rd.weekday() in WEEKEND_RETURN
    day = d + timedelta(days=1)
    while day < rd:
        if day.weekday() in WEEKEND_DAYS:
            return True
        day += timedelta(days=1)
    return False


def scan_watch(w, cur):
    origins = [o.strip().upper() for o in w["origins"].split(",") if o.strip()]
    dests = [d.strip().upper() for d in w["destinations"].split(",") if d.strip()]
    y, m = map(int, w["month"].split("-"))
    days = [date(y, m, dd) for dd in range(1, calendar.monthrange(y, m)[1] + 1)]
    ret_month = next_month(w["month"])
    dur = w["duration_days"]
    cur_currency = w["currency"] or "PLN"
    max_stops = w.get("max_stops")
    if max_stops is None:
        max_stops = 0
    adults = w.get("adults")
    if adults is None:
        adults = 1

    options = []
    cache = {}
    return_cache = {}

    def return_map(source, dest, o2):
        """Fares dest->o2 for this month + next month (memoised per scan)."""
        key = (source, dest, o2)
        if key in return_cache:
            return return_cache[key]
        try:
            rm = cached_month_fares(cache, source, dest, o2, ret_month,
                                    max_stops, adults)
            rm = rm | cached_month_fares(cache, source, dest, o2,
                                        w["month"], max_stops, adults)
        except Exception as exc:
            print(f"[skip] {source} {dest}->{o2}: {exc}")
            rm = {}
        return_cache[key] = rm
        return rm

    for source in SOURCES:
        for o in origins:
            for dest in dests:
                try:
                    out_map = cached_month_fares(cache, source, o, dest,
                                                w["month"], max_stops, adults)
                except Exception as exc:
                    print(f"[skip] {source} {o}->{dest}: {exc}")
                    continue
                if not out_map:
                    continue

                for d in days:
                    if d not in out_map:
                        continue
                    out_p, out_itin, out_cur = out_map[d]
                    out_p = convert(out_p, out_cur, cur_currency)
                    # duration_days = calendar days inclusive -> dur-1 nights away
                    rd = d + timedelta(days=max(dur - 1, 0))

                    # one-way legs are kept out of the presented options:
                    # the results table lists round-trips only (mixed-airline
                    # return legs stay), so no `return_=None` rows are emitted.

                    # round-trip: return leg is searched on ALL sources, to the
                    # same origin OR open-jaw to any other origin. Mixing airlines
                    # is allowed; the carrier label then reads "out+return".
                    for o2 in origins:
                        for rsource in SOURCES:
                            rm = return_map(rsource, dest, o2)
                            if rd not in rm:
                                continue
                            if w["weekend_only"] and not weekend_ok(d, rd):
                                continue
                            rp, r_itin, r_cur = rm[rd]
                            rp = convert(rp, r_cur, cur_currency)
                            carrier = source if rsource == source else f"{source}+{rsource}"
                            options.append(dict(
                                source=carrier, origin=o, origin_return=o2,
                                destination=dest, depart=d, return_=rd,
                                total=round(float(out_p) + float(rp), 2),
                                itinerary=f"{out_itin} | {r_itin}"))
    return options


def scan_one(conn, cur, w):
    """Scan a single month watch: refresh results, save alerts, e-mail new
    options. Returns the number of new alerts. Shared by main() and the
    web UI (auto-scan right after a watch is created)."""
    print(f"scanning month watch {w['id']}: {w['origins']} x {w['destinations']} {w['month']}")
    options = scan_watch(w, cur)

    cur.execute("DELETE FROM flightwatch.month_watch_results WHERE watch_id=%s",
                (w["id"],))
    for o in options:
        cur.execute("""
            INSERT INTO flightwatch.month_watch_results
                (watch_id, source, origin, origin_return, destination,
                depart_date, return_date, total, currency, itinerary)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (w["id"], o["source"], o["origin"], o["origin_return"],
            o["destination"], o["depart"], o["return_"], o["total"],
            w["currency"], o["itinerary"]))

    below = sorted((o for o in options if o["total"] <= float(w["target_price"])),
                key=lambda o: o["total"])
    new = []
    for o in below:
        cur.execute("""
            INSERT INTO flightwatch.month_watch_alerts
                (watch_id, origin, origin_return, destination,
                depart_date, return_date, total, source)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING
            RETURNING id
        """, (w["id"], o["origin"], o["origin_return"], o["destination"],
            o["depart"], o["return_"], o["total"], o["source"]))
        if cur.fetchone():
            new.append(o)

    if not new:
        print(f"  {len(options)} options, none new below target")
        conn.commit()
        return 0

    subject = (f"✈️ {w['origins']} → {w['destinations']} {w['month']}: "
            f"{len(new)} ofert ≤ {w['target_price']} {w['currency']}")

    # HTML body: one row per flight combo, with booking links and times
    cur_ = w["currency"]
    rows = []
    for o in new[:25]:
        out_t, ret_t = leg_times(o.get("itinerary"))
        out_arr, ret_arr = leg_arrivals(o.get("itinerary"))
        dd = o["depart"].strftime("%d-%m-%Y") if hasattr(o["depart"], "strftime") \
            else date.fromisoformat(o["depart"]).strftime("%d-%m-%Y")
        rd = None
        if o["return_"]:
            rd = o["return_"].strftime("%d-%m-%Y") if hasattr(o["return_"], "strftime") \
                else date.fromisoformat(o["return_"]).strftime("%d-%m-%Y")
        links = book_links(o["source"], o["origin"], o["destination"],
                        o["depart"] if hasattr(o["depart"], "isoformat")
                        else date.fromisoformat(o["depart"]),
                        (o["return_"] if hasattr(o["return_"], "isoformat")
                            else date.fromisoformat(o["return_"])) if o["return_"] else None)
        air = " + ".join(
            f'<a href="{u}">{html.escape(n)}</a>' if u else html.escape(n)
            for n, u in links) or html.escape(o["source"])
        out_times = out_t or ""
        if out_t and out_arr:
            out_times = f"{out_t}-{out_arr}"
        ret_times = ret_t or ""
        if ret_t and ret_arr:
            ret_times = f"{ret_t}-{ret_arr}"
        out_cell = (f'{html.escape(o["origin"])} {dd}'
                    + (f' · {out_times}' if out_times else ''))
        ret_cell = ('—' if not rd else
                    f'{html.escape(o["origin_return"])} {rd}'
                    + (f' · {ret_times}' if ret_times else ''))
        rows.append(
            f"<tr>"
            f"<td>{air}</td>"
            f"<td>{out_cell}</td>"
            f"<td>{ret_cell}</td>"
            f"<td>{html.escape(lot_column(o.get('itinerary'), o['origin'], o['destination'], o.get('origin_return')))}</td>"
            f"<td>{o['total']} {cur_}</td>"
            f"</tr>")

    body = (
        f"<p>Znaleziono <strong>{len(new)}</strong> nowych ofert "
        f"poniżej progu ({w['target_price']} {cur_}):</p>"
        f"<table border='1' cellpadding='6' cellspacing='0'>"
        f"<tr><th>Linie</th><th>Wylot</th><th>Powrót</th><th>Lot</th><th>Razem</th></tr>"
        + "".join(rows) +
        f"</table>"
        + (f"<p style='color:#666;font-size:0.85em'>"
        f"Pozostałe {len(new) - 25} ofert w wynikach na stronie.</p>"
        if len(new) > 25 else ""))
    # Commit scan results + alert rows BEFORE trying to send mail,
    # so a mail failure can never roll back the scan data.
    conn.commit()
    try:
        send_email(subject, body, recipients=w.get("notify_emails"))
    except Exception as exc:
        print(f"  [mail error] {exc}")
        print(f"  kept {len(options)} options, {len(new)} alerts saved for next run")
        return len(new)
    cur.execute("UPDATE flightwatch.month_watches SET last_notified_at=now() "
                "WHERE id=%s", (w["id"],))
    conn.commit()
    print(f"  sent mail: {len(new)} new options")
    return len(new)


def scan_watch_by_id(watch_id):
    """Convenience for the web app: scan one month watch by id in its own
    connection. Returns (ok, message)."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, origins, destinations, month, duration_days, "
                    "weekend_only, target_price, currency, notify_emails, "
                    "max_stops, adults "
                    "FROM flightwatch.month_watches "
                    "WHERE id=%s", (watch_id,))
        row = cur.fetchone()
        if not row:
            return False, "watch not found"
        cols = [c.name for c in cur.description]
        w = dict(zip(cols, row))
        n = scan_one(conn, cur, w)
        return True, f"{n} new alerts"


def main():
    init_db()
    total_new = 0
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, origins, destinations, month, duration_days, "
                    "weekend_only, target_price, currency, notify_emails, "
                    "max_stops, adults "
                    "FROM flightwatch.month_watches "
                    "WHERE active")
        cols = [c.name for c in cur.description]
        watches = [dict(zip(cols, r)) for r in cur.fetchall()]

        for w in watches:
            total_new += scan_one(conn, cur, w)

    print(f"done, {total_new} new alerts")


if __name__ == "__main__":
    main()

