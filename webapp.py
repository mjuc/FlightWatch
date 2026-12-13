from datetime import date

import psycopg
from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from db import connect, init_db

app = FastAPI()
templates = Jinja2Templates(directory="templates")


@app.on_event("startup")
def startup():
    init_db()


@app.get("/")
def index(request: Request):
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
    return templates.TemplateResponse(request, "index.html", {"watches": watches})


@app.post("/watches")
def add_watch(
    origin: str = Form(...),
    destination: str = Form(...),
    depart_date: date | None = Form(None),
    return_date: date | None = Form(None),
    target_price: float | None = Form(None),
    currency: str = Form("EUR"),
    source: str = Form("google"),
):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO flightwatch.watches
                (origin, destination, depart_date, return_date,
                target_price, currency, source)
            VALUES (%s, %s, NULLIF(%s, NULL::date), NULLIF(%s, NULL::date),
                    %s, %s, %s)
        """, (origin.upper(), destination.upper(), depart_date, return_date,
            target_price, currency, source))
    return RedirectResponse("/", status_code=303)


@app.post("/watches/{watch_id}/delete")
def delete_watch(watch_id: int):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM flightwatch.watches WHERE id = %s", (watch_id,))
    return RedirectResponse("/", status_code=303)


@app.get("/watches/{watch_id}")
def history(request: Request, watch_id: int):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM flightwatch.watches WHERE id = %s", (watch_id,))
        cols = [c.name for c in cur.description]
        watch = dict(zip(cols, cur.fetchone()))
        cur.execute("""
            SELECT price, depart_date, outbound_flight, fetched_at
            FROM flightwatch.prices WHERE watch_id = %s
            ORDER BY fetched_at DESC LIMIT 200
        """, (watch_id,))
        cols = [c.name for c in cur.description]
        prices = [dict(zip(cols, r)) for r in cur.fetchall()]
    return templates.TemplateResponse(
        request, "history.html",
        {"watch": watch, "prices": prices})
