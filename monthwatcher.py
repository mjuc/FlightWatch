import calendar
from datetime import date, timedelta

from db import connect, init_db
from sources import month_fares
from notifier import send_email

SOURCES = ("ryanair", "wizz")

# ISO weekday: 1=Mon ... 7=Sun
LEGACY_WEEKEND = {5, 6, 7}   # Fri, Sat, Sun (old weekend_only rule)


def parse_weekdays(raw, weekend_only):
    """CSV of 1..7 -> set of ints; falls back to the legacy Fri-Sun rule."""
    if raw:
        days = {int(x) for x in str(raw).split(",") if x.strip().isdigit()}
        return {d for d in days if 1 <= d <= 7}
    return LEGACY_WEEKEND if weekend_only else None


def day_ok(d, days):
    """None = no day filter (all days allowed)."""
    return days is None or d.isoweekday() in days


def trip_ok(depart, ret, days):
    """Departs or returns on one of the selected days."""
    return day_ok(depart, days) or (ret is not None and day_ok(ret, days))


def next_month(month):
    y, m = map(int, month.split("-"))
    return f"{y + (m == 12):04d}-{m % 12 + 1:02d}"


def scan_watch(w, cur):
    origins = [o.strip().upper() for o in w["origins"].split(",") if o.strip()]
    dests = [d.strip().upper() for d in w["destinations"].split(",") if d.strip()]
    y, m = map(int, w["month"].split("-"))
    days = [date(y, m, dd) for dd in range(1, calendar.monthrange(y, m)[1] + 1)]
    ret_month = next_month(w["month"])
    dur = w["duration_days"]
    days_filter = parse_weekdays(w.get("weekdays"), w["weekend_only"])

    options = []
    for source in SOURCES:
        for o in origins:
            for dest in dests:
                try:
                    out_map = month_fares(source, o, dest, w["month"])
                except Exception as exc:
                    print(f"[skip] {source} {o}->{dest}: {exc}")
                    continue
                ret_maps = {}
                for o2 in origins:
                    try:
                        rm = month_fares(source, dest, o2, ret_month)
                        rm |= month_fares(source, dest, o2, w["month"])
                    except Exception as exc:
                        print(f"[skip] {source} {dest}->{o2}: {exc}")
                        rm = {}
                    ret_maps[o2] = rm

                for d in days:
                    if d not in out_map:
                        continue
                    out_p, out_itin = out_map[d]
                    rd = d + timedelta(days=dur)

                    # one-way
                    if day_ok(d, days_filter):
                        options.append(dict(
                            source=source, origin=o, origin_return=None,
                            destination=dest, depart=d, return_=None,
                            total=float(out_p), itinerary=out_itin))

                    # round-trip: back to the same origin OR open-jaw to any other origin
                    for o2, rm in ret_maps.items():
                        if rd not in rm:
                            continue
                        if w.get("weekdays") or w["weekend_only"]:
                            if not trip_ok(d, rd, days_filter):
                                continue
                        rp, r_itin = rm[rd]
                        options.append(dict(
                            source=source, origin=o, origin_return=o2,
                            destination=dest, depart=d, return_=rd,
                            total=round(float(out_p) + float(rp), 2),
                            itinerary=f"{out_itin} | {r_itin}"))
    return options


def main():
    init_db()
    total_new = 0
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, origins, destinations, month, duration_days, "
                    "weekend_only, weekdays, target_price, currency FROM flightwatch.month_watches "
                    "WHERE active")
        cols = [c.name for c in cur.description]
        watches = [dict(zip(cols, r)) for r in cur.fetchall()]

        for w in watches:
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
                        depart_date, return_date, total)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT DO NOTHING
                    RETURNING id
                """, (w["id"], o["origin"], o["origin_return"], o["destination"],
                    o["depart"], o["return_"], o["total"]))
                if cur.fetchone():
                    new.append(o)

            if new:
                lines = []
                for o in new[:25]:
                    if o["return_"]:
                        lines.append(f"{o['origin']}→{o['destination']} {o['depart']} / "
                                    f"powrót {o['return_']} do {o['origin_return']}: "
                                    f"{o['total']} {w['currency']} ({o['source']})")
                    else:
                        lines.append(f"{o['origin']}→{o['destination']} {o['depart']} "
                                    f"(w jedną stronę): {o['total']} {w['currency']} ({o['source']})")
                subject = (f"✈️ {w['origins']} → {w['destinations']} {w['month']}: "
                        f"{len(new)} ofert ≤ {w['target_price']} {w['currency']}")
                body = (f"Znaleziono {len(new)} nowych ofert poniżej progu:\n\n"
                        + "\n".join(lines))
                send_email(subject, body)
                cur.execute("UPDATE flightwatch.month_watches SET last_notified_at=now() "
                            "WHERE id=%s", (w["id"],))
                total_new += len(new)
                print(f"  sent mail: {len(new)} new options")
            else:
                print(f"  {len(options)} options, none new below target")

    print(f"done, {total_new} new alerts")


if __name__ == "__main__":
    main()

