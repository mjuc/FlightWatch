import html
import os
import traceback
from datetime import datetime, timezone

import psycopg

from db import connect
from links import book_links, leg_arrivals, leg_times, lot_column

# Re-notify if the price dropped further, or at most once per NOTIFY_COOLDOWN_H
NOTIFY_COOLDOWN_H = 12

SESSION_PATH = os.environ.get("PROTON_SESSION_PATH", "/app/data/proton_session.pickle")


def _recipients(raw=None):
    """Comma-separated e-mail list -> validated list of addresses.

    `raw` is the per-watch value (watches.notify_emails); when empty/None the
    NOTIFY_TO env var is used as a fallback. The library wants a list, NOT a
    bare string (a str would be iterated character by character -> KeyError
    'RecipientType'). Quotes/whitespace are stripped — a stray ' in .env
    ("user@gmail.com'") makes Proton reject the address with a 422 payload
    that the library turns into the same KeyError."""
    import re
    source = raw if raw and raw.strip() else os.environ.get("NOTIFY_TO", "")
    out = []
    for part in source.split(","):
        addr = part.strip().strip("\"'").strip()
        if not addr:
            continue
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", addr):
            raise ValueError(f"invalid e-mail address: {addr!r}")
        out.append(addr)
    if not out:
        raise ValueError("no recipients: set notify_emails on the watch or NOTIFY_TO in the environment")
    return out


def _looks_like_auth_error(exc):
    msg = str(exc).lower()
    return any(k in msg for k in (
        "token", "401", "unauthorized", "invalid access", "refresh"))


def _new_client(force_login=False):
    """ProtonMail client with a persisted session.

    Logging in with username/password on every message gets flagged by Proton
    human-verification on server IPs, which surfaces as KeyError 'TokenType'
    deep inside protonmail-api-client (fork response has no tokens). So:
    load a saved session when possible, log in only when needed, and save the
    session after a fresh login.
    """
    from protonmail import ProtonMail

    from proton_versions import patch_versions
    patch_versions()

    if not force_login:
        try:
            email = ProtonMail()
            email.load_session(SESSION_PATH)
            return email
        except Exception as exc:
            print(f"[mail] load_session failed ({exc!r}), doing full login")

    email = ProtonMail()
    email.login(os.environ["PROTON_USERNAME"], os.environ["PROTON_PASSWORD"])
    try:
        os.makedirs(os.path.dirname(SESSION_PATH), exist_ok=True)
        email.save_session(SESSION_PATH)
    except Exception as exc:
        print(f"[mail] save_session failed ({exc!r})")
    return email


def _check_recipients(email, to):
    """Fail with a clear message if Proton does not accept an address.

    An invalid NOTIFY_TO makes protonmail-api-client die with KeyError
    'RecipientType' (it reads that key on a 422 error payload) — look the
    addresses up first so the error names the culprit instead.
    """
    for addr in to:
        try:
            r = email._get("mail", "core/v4/keys", params={"Email": addr})
        except Exception as exc:
            print(f"[mail] recipient check failed for {addr}: {exc!r}")
            continue
        if r.status_code != 200 or "RecipientType" not in (r.text or ""):
            raise ValueError(
                f"Proton rejected recipient {addr!r}: "
                f"HTTP {r.status_code} {r.text[:200]}")


def send_email(subject, body, recipients=None, html=True):
    """Send an email. `html=True` (the default) sends body as HTML;
    pass html=False for plain text. Both callers now build HTML bodies —
    plain text is kept as a fallback for quick debugging."""
    is_html = html
    to = _recipients(recipients)
    email = _new_client()
    _check_recipients(email, to)
    try:
        msg = email.create_message(recipients=to, subject=subject, body=body)
        email.send_message(msg, is_html=is_html)
    except Exception as exc:
        if not _looks_like_auth_error(exc):
            # not a session problem — don't wipe the pickle or re-login
            traceback.print_exc()
            raise
        # stale session: try one fresh login WITHOUT deleting the pickle first
        # (if the login fails, e.g. CAPTCHA, the old file is still there).
        print(f"[mail] send failed ({exc!r}), retrying with fresh login")
        email = _new_client(force_login=True)
        try:
            msg = email.create_message(recipients=to, subject=subject, body=body)
            email.send_message(msg, is_html=is_html)
        except Exception:
            traceback.print_exc()
            raise


def main():
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""
            WITH latest AS (
                SELECT DISTINCT ON (watch_id)
                    watch_id, price, depart_date, outbound_flight, fetched_at
                FROM flightwatch.prices
                WHERE depart_date = (
                    SELECT MIN(p2.depart_date) FROM flightwatch.prices p2
                    WHERE p2.watch_id = flightwatch.prices.watch_id
                    AND p2.price = (
                        SELECT MIN(p3.price) FROM flightwatch.prices p3
                        WHERE p3.watch_id = flightwatch.prices.watch_id
                            AND p3.fetched_at > now() - interval '1 day')
                ) OR depart_date IS NULL
                ORDER BY watch_id, fetched_at DESC
            )
            SELECT w.id, w.origin, w.destination, w.target_price, w.currency,
                w.last_notified_at, w.notify_emails, l.price, l.depart_date,
                l.outbound_flight
            FROM flightwatch.watches w
            JOIN latest l ON l.watch_id = w.id
            WHERE w.active
            AND w.target_price IS NOT NULL
            AND l.price <= w.target_price
        """)
        cols = [c.name for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]

        for r in rows:
            notified = r["last_notified_at"]
            cooled_down = notified is None or (
                datetime.now(timezone.utc) - notified).total_seconds() > NOTIFY_COOLDOWN_H * 3600
            if not cooled_down:
                continue
            subject = (f"✈️ {r['origin']}→{r['destination']} "
                    f"{r['depart_date'] or ''}: {r['price']}{r['currency']}")
            out_t, ret_t = leg_times(r["outbound_flight"])
            out_a, ret_a = leg_arrivals(r["outbound_flight"])
            out_times = out_t or ""
            if out_t and out_a:
                out_times = f"{out_t}-{out_a}"
            link = book_links(
                r.get("source"), r["origin"], r["destination"],
                r["depart_date"], r.get("return_date"))
            air = " + ".join(
                f'<a href="{u}">{n}</a>' if u else n for n, u in link) \
                or html.escape(r.get("source") or "")
            dd = (r["depart_date"].strftime("%d-%m-%Y")
                if r["depart_date"] else "flexible")
            rd = "—"  # fixed-date single watches: return not tracked per row
            body = (
                f"<p>{html.escape(r['origin'])} → "
                f"{html.escape(r['destination'])}</p>"
                f"<table border='1' cellpadding='6' cellspacing='0'>"
                f"<tr><th>Linie</th><th>Wylot</th><th>Powrót</th>"
                f"<th>Lot</th><th>Cena</th></tr>"
                f"<tr>"
                f"<td>{air}</td>"
                f"<td>{dd}{' · ' + out_times if out_times else ''}</td>"
                f"<td>{rd}</td>"
                f"<td>{html.escape(lot_column(r['outbound_flight'], r['origin'], r['destination']))}</td>"
                f"<td><strong>{r['price']} {r['currency']}</strong> "
                f"(cel {r['target_price']})</td>"
                f"</tr></table>")
            try:
                send_email(subject, body, recipients=r["notify_emails"])
            except Exception as exc:
                print(f"[mail error] watch {r['id']}: {exc}")
                continue
            cur.execute("UPDATE flightwatch.watches SET last_notified_at = now() WHERE id = %s",
                        (r["id"],))
            print(f"notified watch {r['id']}: {r['price']}")

    if not rows:
        print("nothing below threshold")
