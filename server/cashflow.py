"""13-week cash-flow forecast. Receipts come from open invoices by due date, payments from open supplier bills by due date,
estimated salaries from active employees, and anything else from manual plan items. It is a planning aid, not a bank balance."""
import calendar
import csv
import datetime as dt
import io

import accounting
from db import ApiError, log_event, now_iso, one, rows, today, tx

D = "%Y-%m-%d"


def _d(s):
    return dt.datetime.strptime(s, D).date()


def _date(v):
    try:
        return _d(str(v))
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_date", "Date must be YYYY-MM-DD")


def _int(v, lo=1):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_amount", "Invalid amount")
    if n < lo:
        raise ApiError(400, "invalid_amount", "Invalid amount")
    return n


# ---------------------------------------------------------------- plan items
def items(conn):
    return rows(conn.execute("SELECT * FROM cash_plan_items ORDER BY active DESC, plan_date, id"))


def save_item(conn, actor, d, iid=None):
    label = (d.get("label") or "").strip()
    if not label:
        raise ApiError(400, "label_required", "Describe the item")
    direction = d.get("direction")
    if direction not in ("in", "out"):
        raise ApiError(400, "invalid_kind", "Direction must be in or out")
    repeat = d.get("repeat") or "none"
    if repeat not in ("none", "weekly", "monthly"):
        raise ApiError(400, "invalid_kind", "Invalid repeat")
    amount, day = _int(d.get("amount_p")), _date(d.get("plan_date")).strftime(D)
    with tx(conn):
        if iid:
            if not conn.execute("SELECT 1 FROM cash_plan_items WHERE id=?", (iid,)).fetchone():
                raise ApiError(404, "item_not_found", "Plan item not found")
            conn.execute("UPDATE cash_plan_items SET plan_date=?,label=?,amount_p=?,direction=?,repeat=?,note=?,active=? WHERE id=?",
                         (day, label[:120], amount, direction, repeat, (d.get("note") or "")[:200] or None, 0 if d.get("active") is False else 1, iid))
        else:
            iid = conn.execute("INSERT INTO cash_plan_items(plan_date,label,amount_p,direction,repeat,note,created_at) VALUES(?,?,?,?,?,?,?)",
                               (day, label[:120], amount, direction, repeat, (d.get("note") or "")[:200] or None, now_iso())).lastrowid
        log_event(conn, actor["id"], "cashplan.save", "cash_plan_item", iid)
    return one(conn.execute("SELECT * FROM cash_plan_items WHERE id=?", (iid,)))


def delete_item(conn, actor, iid):
    with tx(conn):
        if not conn.execute("DELETE FROM cash_plan_items WHERE id=?", (iid,)).rowcount:
            raise ApiError(404, "item_not_found", "Plan item not found")
        log_event(conn, actor["id"], "cashplan.delete", "cash_plan_item", iid)
    return {"ok": True}


# ---------------------------------------------------------------- forecast
def _occurrences(item, start, end):
    day = _d(item["plan_date"])
    out = []
    n = 0
    while day <= end and n < 400:
        if day >= start:
            out.append(day)
        n += 1
        if item["repeat"] == "weekly":
            day += dt.timedelta(days=7)
        elif item["repeat"] == "monthly":
            m = day.month % 12 + 1
            y = day.year + (1 if day.month == 12 else 0)
            orig = _d(item["plan_date"]).day
            day = dt.date(y, m, min(orig, calendar.monthrange(y, m)[1]))
        else:
            break
    return out


def opening_cash(conn):
    if not accounting.enabled(conn):
        return None
    r = conn.execute("""SELECT COALESCE(SUM(l.debit_p-l.credit_p),0) FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id WHERE a.code IN ('1000','1010')""").fetchone()
    return r[0]


def forecast(conn, weeks=13, opening_p=None, start=None):
    weeks = max(1, min(int(weeks or 13), 26))
    start = _date(start) if start else _d(today())
    end = start + dt.timedelta(weeks=weeks) - dt.timedelta(days=1)
    ledger_cash = opening_cash(conn)
    opening = int(opening_p) if opening_p not in (None, "") else (ledger_cash or 0)
    wk = [{"index": i, "from": (start + dt.timedelta(weeks=i)).strftime(D), "to": (start + dt.timedelta(weeks=i + 1, days=-1)).strftime(D),
           "receipts_p": 0, "bills_p": 0, "payroll_p": 0, "other_in_p": 0, "other_out_p": 0} for i in range(weeks)]

    def put(day, key, amt):
        idx = max(0, (day - start).days // 7)
        if idx < weeks:
            wk[idx][key] += amt

    overdue_in = overdue_out = 0
    for r in conn.execute("SELECT due_date, total_p-paid_p AS open_p FROM invoices WHERE status IN ('issued','partially_paid','overdue') AND total_p>paid_p"):
        day = _d(r["due_date"])
        if day < start:
            overdue_in += r["open_p"]
        put(day, "receipts_p", r["open_p"])
    for r in conn.execute("SELECT due_date, total_p-paid_p AS open_p FROM supplier_bills WHERE status IN ('open','part_paid') AND total_p>paid_p"):
        day = _d(r["due_date"])
        if day < start:
            overdue_out += r["open_p"]
        put(day, "bills_p", r["open_p"])
    monthly = sum(r[0] for r in conn.execute("SELECT pay_rate_p/12 FROM employees WHERE status='active' AND pay_type='salary'"))
    if monthly:
        d = start.replace(day=1)
        while d <= end:
            last = dt.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])
            if start <= last <= end:
                put(last, "payroll_p", monthly)
            d = (d + dt.timedelta(days=32)).replace(day=1)
    for it in rows(conn.execute("SELECT * FROM cash_plan_items WHERE active=1")):
        for day in _occurrences(it, start, end):
            put(day, "other_in_p" if it["direction"] == "in" else "other_out_p", it["amount_p"])
    bal, low = opening, {"index": None, "balance_p": opening}
    for w in wk:
        w["in_p"] = w["receipts_p"] + w["other_in_p"]
        w["out_p"] = w["bills_p"] + w["payroll_p"] + w["other_out_p"]
        w["net_p"] = w["in_p"] - w["out_p"]
        bal += w["net_p"]
        w["closing_p"] = bal
        if low["index"] is None or bal < low["balance_p"]:
            low = {"index": w["index"], "balance_p": bal}
    return {"start": start.strftime(D), "end": end.strftime(D), "weeks": wk, "opening_p": opening, "opening_from_ledger": opening_p in (None, "") and ledger_cash is not None,
            "ledger_cash_p": ledger_cash, "closing_p": bal, "lowest": low, "shortfall": low["balance_p"] < 0,
            "first_negative_week": next((w["index"] for w in wk if w["closing_p"] < 0), None),
            "overdue_receivable_p": overdue_in, "overdue_payable_p": overdue_out, "monthly_payroll_p": monthly,
            "assumptions": ["receipts_on_due_date", "overdue_in_first_week", "salaries_month_end", "hourly_staff_excluded"]}


def forecast_csv(f):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["week", "from", "to", "customer receipts", "other in", "supplier bills", "salaries", "other out", "net", "closing balance"])
    for x in f["weeks"]:
        w.writerow([x["index"] + 1, x["from"], x["to"]] + ["%.2f" % (x[k] / 100) for k in ("receipts_p", "other_in_p", "bills_p", "payroll_p", "other_out_p", "net_p", "closing_p")])
    return out.getvalue()
