"""Exchange rates to pounds. The daily market rate comes from the free ExchangeRate-API open endpoint (no key; the screen shows
their required credit link) and is kept in the database for 12 hours. A rate can always be typed by hand instead."""
import datetime as dt
import json
import urllib.request
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from db import ApiError, now_iso, tx

URL = "https://open.er-api.com/v6/latest/GBP"
CURRENCIES = ("GBP", "USD", "EUR", "CNY", "AED", "SAR", "YER", "TRY", "INR", "EGP", "OMR", "JOD", "MYR", "THB", "VND", "IDR", "PKR", "ETB")
MAX_AGE_HOURS = 12
SCALE = Decimal("0.0000000001")


def _download():
    req = urllib.request.Request(URL, headers={"User-Agent": "Topline/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.loads(r.read(500_000).decode("utf8"))


def currency(v, default="GBP"):
    c = str(v or default).strip().upper()
    if c not in CURRENCIES:
        raise ApiError(400, "invalid_currency", "Unknown currency %s" % c[:8])
    return c


def parse_rate(v):
    try:
        r = Decimal(str(v).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        raise ApiError(400, "invalid_rate", "The exchange rate is not a number")
    if not r.is_finite() or not Decimal("0.000001") <= r <= Decimal("1000"):
        raise ApiError(400, "invalid_rate", "The exchange rate is out of range")
    return r


def text(rate):
    """Plain decimal text without trailing zeros or exponent."""
    s = format(rate.quantize(SCALE), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def to_pence(amount_thousandths, rate, qty=1):
    """qty x amount (thousandths of a currency unit) x GBP rate -> whole pence, rounded once."""
    return int((Decimal(amount_thousandths) * qty * rate / 10).to_integral_value(ROUND_HALF_UP))


def _cached(conn):
    r = conn.execute("SELECT * FROM fx_cache WHERE id=1").fetchone()
    return dict(rates=json.loads(r["rates"]), rate_date=r["rate_date"], fetched_at=r["fetched_at"]) if r else None


def _fresh(c):
    age = dt.datetime.now(dt.timezone.utc) - dt.datetime.strptime(c["fetched_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    return age < dt.timedelta(hours=MAX_AGE_HOURS)


def rates(conn):
    """{rates: {USD: '0.79'...}, rate_date, fetched_at, stale}. Falls back to the last known rates when the internet is not reachable."""
    c = _cached(conn)
    if c and _fresh(c):
        return dict(c, stale=False)
    try:
        d = _download()
        if d.get("result") != "success" or d.get("base_code") != "GBP":
            raise ValueError("unexpected answer")
        table = {k: text(1 / Decimal(str(d["rates"][k]))) for k in CURRENCIES if k != "GBP" and d["rates"].get(k)}
        day = dt.datetime.fromtimestamp(int(d["time_last_update_unix"]), dt.timezone.utc).strftime("%Y-%m-%d")
    except Exception:                                # offline, blocked, rate-limited or a changed answer: never break the page
        if c:
            return dict(c, stale=True)
        raise ApiError(503, "fx_unavailable", "Live exchange rates are not reachable; type the rate by hand")
    with tx(conn):
        conn.execute("""INSERT INTO fx_cache(id,rates,rate_date,fetched_at) VALUES(1,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET rates=excluded.rates, rate_date=excluded.rate_date, fetched_at=excluded.fetched_at""",
                     (json.dumps(table), day, now_iso()))
    return dict(_cached(conn), stale=False)
