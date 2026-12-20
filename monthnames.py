from datetime import date

MONTHS_PL = [
    "Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec",
    "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień",
]


def next_month_value(today=None):
    """Next calendar month as 'YYYY-MM'."""
    today = today or date.today()
    y, m = today.year + (today.month == 12), today.month % 12 + 1
    return f"{y:04d}-{m:02d}"


def resolve_month(value, today=None):
    """Turn a month picker value into 'YYYY-MM'.

    Accepts a month number 1..12, a Polish month name, or an explicit
    'YYYY-MM'. A bare month name/number means the next upcoming month with
    that name (strictly after the current month, so the current month rolls
    to next year).
    """
    today = today or date.today()
    value = (value or "").strip()
    if len(value) == 7 and value[4] == "-" and value[:4].isdigit() and value[5:].isdigit():
        return value

    num = None
    if value.isdigit() and 1 <= int(value) <= 12:
        num = int(value)
    else:
        low = value.lower()
        for i, name in enumerate(MONTHS_PL, start=1):
            if low == name.lower() or low == name.lower().rstrip("ąę"):
                num = i
                break
    if num is None:
        raise ValueError(f"nieznany miesiąc: {value!r}")

    year = today.year + (1 if num <= today.month else 0)
    return f"{year:04d}-{num:02d}"


def month_label(ym):
    """'2027-02' -> 'Luty 2027' (falls back to the raw value)."""
    try:
        y, m = ym.split("-")
        return f"{MONTHS_PL[int(m) - 1]} {y}"
    except Exception:
        return ym


def month_options(today=None):
    """12 dropdown entries, one per month name, each resolved to the next
    upcoming month with that name. Ordered chronologically from next month."""
    today = today or date.today()
    out = []
    for offset in range(12):
        total = today.year * 12 + (today.month - 1) + 1 + offset
        y, m = total // 12, total % 12 + 1
        out.append({"num": m, "value": f"{y:04d}-{m:02d}", "label": MONTHS_PL[m - 1]})
    return out
