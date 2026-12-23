"""Double-entry bookkeeping. Business modules emit events (events.py); this module turns them into balanced journal entries.
Every automatic entry is keyed by (source_type, source_id) so posting twice is harmless. Entries are never edited — a mistake is
reversed by a new entry. Books start on the day `accounting_start` is set; earlier history is carried in one opening entry."""
import csv
import datetime as dt
import io
import re

import events
from db import ApiError, get_setting, log_event, now_iso, one, rows, set_code, today, tx

CASH_METHODS = ("cash",)


def enabled(conn):
    return get_setting(conn, "accounting_start") is not None


def _acc(conn, code):
    r = conn.execute("SELECT id, active FROM ledger_accounts WHERE code=?", (code,)).fetchone()
    if not r:
        raise ApiError(400, "unknown_account", "Unknown ledger account %s" % code, code=code)
    return r


def bank_code(method):
    return "1010" if method in CASH_METHODS else "1000"


def post(conn, entry_date, memo, lines, source=None, kind="auto", by=None, reverses=None):
    """lines: [(account_code, debit_p, credit_p, memo|None)]. Returns the entry id (existing one when `source` was posted before)."""
    if source:
        ex = conn.execute("SELECT id FROM journal_entries WHERE source_type=? AND source_id=?", source).fetchone()
        if ex:
            return ex["id"]
    lines = [l for l in lines if (l[1] or 0) or (l[2] or 0)]
    if not lines:
        return None
    debit, credit = sum(l[1] or 0 for l in lines), sum(l[2] or 0 for l in lines)
    if debit != credit:
        raise ApiError(500, "unbalanced_entry", "Journal entry does not balance (%d vs %d)" % (debit, credit))
    cur = conn.execute("""INSERT INTO journal_entries(entry_date,memo,source_type,source_id,kind,reverses_id,created_by_id,created_at)
                          VALUES(?,?,?,?,?,?,?,?)""", (entry_date, memo, source[0] if source else None, source[1] if source else None,
                                                       kind, reverses, by, now_iso()))
    eid = cur.lastrowid
    set_code(conn, "journal_entries", eid, "JE", 6)
    for code, d, c, m in lines:
        conn.execute("INSERT INTO journal_lines(entry_id,account_id,debit_p,credit_p,memo) VALUES(?,?,?,?,?)",
                     (eid, _acc(conn, code)["id"], d or 0, c or 0, m))
    return eid


# ------------------------------------------------------------------ automatic postings
def _guard(fn):
    def run(conn, *a):
        if enabled(conn):
            return fn(conn, *a)
    return run


@_guard
def on_invoice(conn, iid):
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
    post(conn, inv["issue_date"], "Invoice %s" % inv["code"],
         [("1100", inv["total_p"], 0, None), ("4000", 0, inv["subtotal_p"], None), ("2200", 0, inv["vat_p"], None)], ("invoice", iid))
    cost = conn.execute("SELECT COALESCE(SUM(qty*unit_cost_p),0) FROM invoice_items WHERE invoice_id=? AND unit_cost_p IS NOT NULL", (iid,)).fetchone()[0]
    post(conn, inv["issue_date"], "Cost of sales %s" % inv["code"], [("5000", cost, 0, None), ("1200", 0, cost, None)], ("invoice_cogs", iid))
    dp = conn.execute("SELECT COALESCE(SUM(dist_profit_p),0) FROM invoice_items WHERE invoice_id=?", (iid,)).fetchone()[0]
    post(conn, inv["issue_date"], "Distributor profit %s" % inv["code"], [("5950", dp, 0, None), ("2350", 0, dp, None)], ("invoice_dist", iid))


@_guard
def on_payment(conn, pid):
    p = conn.execute("SELECT p.*, i.code AS icode FROM payments p JOIN invoices i ON i.id=p.invoice_id WHERE p.id=?", (pid,)).fetchone()
    if p["method"] == "credit":                              # moved between two invoices of one customer: receivables do not change
        return
    if p["amount_p"] < 0:
        post(conn, p["received_at"][:10], "Refund %s" % p["icode"], [("1100", -p["amount_p"], 0, None), (bank_code(p["method"]), 0, -p["amount_p"], None)], ("payment", pid))
        return
    post(conn, p["received_at"][:10], "Payment %s" % p["icode"], [(bank_code(p["method"]), p["amount_p"], 0, None), ("1100", 0, p["amount_p"], None)],
         ("payment", pid))


@_guard
def on_credit_note(conn, cid):
    cn = conn.execute("SELECT * FROM credit_notes WHERE id=?", (cid,)).fetchone()
    post(conn, cn["issue_date"], "Credit note %s" % cn["code"],
         [("4100", cn["subtotal_p"], 0, None), ("2200", cn["vat_p"], 0, None), ("1100", 0, cn["total_p"], None)], ("credit_note", cid))
    dp = conn.execute("SELECT COALESCE(SUM(dist_profit_p),0) FROM credit_note_items WHERE credit_note_id=?", (cid,)).fetchone()[0]
    post(conn, cn["issue_date"], "Distributor profit returned %s" % cn["code"], [("2350", dp, 0, None), ("5950", 0, dp, None)], ("credit_note_dist", cid))
    if cn["restocked"]:
        cost = conn.execute("SELECT COALESCE(SUM(qty*unit_cost_p),0) FROM credit_note_items WHERE credit_note_id=? AND unit_cost_p IS NOT NULL", (cid,)).fetchone()[0]
        post(conn, cn["issue_date"], "Returned stock %s" % cn["code"], [("1200", cost, 0, None), ("5000", 0, cost, None)], ("credit_note_cogs", cid))


@_guard
def on_receipt(conn, rid):
    r = conn.execute("SELECT * FROM stock_receipts WHERE id=?", (rid,)).fetchone()
    value = conn.execute("SELECT COALESCE(SUM(qty*unit_cost_p),0) FROM stock_receipt_items WHERE receipt_id=? AND unit_cost_p IS NOT NULL", (rid,)).fetchone()[0]
    post(conn, r["created_at"][:10], "Goods received %s" % r["code"], [("1200", value, 0, None), ("2100", 0, value, None)], ("receipt", rid))


@_guard
def on_adjust(conn, movement_id, value_p, memo):
    """value_p > 0: stock written up (gain); < 0: written off."""
    post(conn, today(), memo or "Stock adjustment",
         [("1200", max(value_p, 0), max(-value_p, 0), None), ("5100", max(-value_p, 0), max(value_p, 0), None)], ("adjust", movement_id))


@_guard
def on_revalue(conn, product_id, value_p, first):
    """A typed cost changed the value of stock on hand. The first cost ever given belongs to the opening balance; later corrections are a stock gain or loss."""
    sku = conn.execute("SELECT sku FROM products WHERE id=?", (product_id,)).fetchone()[0]
    other = "3000" if first else "5100"
    post(conn, today(), "Stock revalued %s" % sku, [("1200", max(value_p, 0), max(-value_p, 0), None), (other, max(-value_p, 0), max(value_p, 0), None)])


@_guard
def on_bill(conn, bid):
    b = conn.execute("SELECT b.*, s.name AS sname FROM supplier_bills b JOIN suppliers s ON s.id=b.supplier_id WHERE b.id=?", (bid,)).fetchone()
    debit = "2100" if (b["po_id"] or b["container_id"]) else (b["expense_account"] or "5300")
    post(conn, b["bill_date"], "Bill %s — %s" % (b["code"], b["sname"]),
         [(debit, b["net_p"], 0, None), ("2210", b["vat_p"], 0, None), ("2000", 0, b["total_p"], None)], ("bill", bid))


@_guard
def on_bill_void(conn, bid):
    e = conn.execute("SELECT * FROM journal_entries WHERE source_type='bill' AND source_id=?", (bid,)).fetchone()
    if e:
        _reverse(conn, e, None, today(), "Void of bill", ("bill_void", bid))


@_guard
def on_supplier_payment(conn, spid):
    p = conn.execute("SELECT p.*, b.code AS bcode FROM supplier_payments p JOIN supplier_bills b ON b.id=p.bill_id WHERE p.id=?", (spid,)).fetchone()
    post(conn, p["paid_at"], "Payment of %s" % p["bcode"], [("2000", p["amount_p"], 0, None), (bank_code(p["method"]), 0, p["amount_p"], None)], ("supplier_payment", spid))


EXPENSE_CODES = {"freight": "5200", "clearance": "5200", "port": "5200", "transport": "5200", "fuel": "5200", "rent": "5400", "utilities": "5400", "bank": "5600", "loading": "5200", "storage": "5400"}


def expense_account(conn, e):
    """Container costs settle the 'goods received not invoiced' account that the stock receipt credits at landed cost. A cost approved after
    the container was received cannot change stock that may already be sold, so it goes straight to cost of sales."""
    if e["container_id"]:
        used = conn.execute("SELECT 1 FROM container_costs WHERE expense_id=?", (e["id"],)).fetchone()
        st = conn.execute("SELECT status FROM containers WHERE id=?", (e["container_id"],)).fetchone()
        return "2100" if used or (st and st["status"] == "draft") else "5000"
    code = EXPENSE_CODES.get(e["category"], "5300")
    r = conn.execute("SELECT active FROM ledger_accounts WHERE code=?", (code,)).fetchone()
    return code if r and r["active"] else "5300"


@_guard
def on_expense(conn, eid):
    e = conn.execute("SELECT * FROM expenses WHERE id=?", (eid,)).fetchone()
    post(conn, e["expense_date"], "Expense %s — %s" % (e["code"], e["vendor"]),
         [(expense_account(conn, e), e["cost_p"], 0, None), ("2210", e["total_p"] - e["cost_p"], 0, None), (bank_code(e["pay_method"]), 0, e["total_p"], None)], ("expense", eid))


def _expense_origin(conn, eid):
    """(journal entry of the expense, account that got the cost), or (None, None) when it was approved before the books started."""
    e = conn.execute("SELECT * FROM journal_entries WHERE source_type='expense' AND source_id=?", (eid,)).fetchone()
    if not e:
        return None, None
    r = conn.execute("""SELECT a.code FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id WHERE l.entry_id=? AND l.debit_p>0 AND a.code<>'2210' ORDER BY l.id LIMIT 1""", (e["id"],)).fetchone()
    return e, r[0] if r else None


def _move_expense(conn, x, src, dst):
    if src and dst and src != dst:
        post(conn, today(), "Expense %s moved %s -> %s" % (x["code"], src, dst), [(dst, x["cost_p"], 0, None), (src, 0, x["cost_p"], None)])
        conn.execute("UPDATE expenses SET ledger_moved=? WHERE id=?", (dst, x["id"]))


@_guard
def on_expense_moved(conn, eid):
    """Linked to (or released from) a container after approval: only the cost changes account."""
    x = conn.execute("SELECT * FROM expenses WHERE id=?", (eid,)).fetchone()
    _e, origin = _expense_origin(conn, eid)
    _move_expense(conn, x, x["ledger_moved"] or origin, expense_account(conn, x))


@_guard
def on_expense_void(conn, eid):
    e, origin = _expense_origin(conn, eid)
    if e:
        x = conn.execute("SELECT * FROM expenses WHERE id=?", (eid,)).fetchone()
        _move_expense(conn, x, x["ledger_moved"], origin)
        _reverse(conn, e, None, today(), "Void of expense", ("expense_void", eid))


@_guard
def on_payout(conn, pid):
    p = conn.execute("SELECT p.*, COALESCE(a.business_name,a.name) AS dname FROM distributor_payouts p JOIN accounts a ON a.id=p.distributor_id WHERE p.id=?", (pid,)).fetchone()
    post(conn, p["paid_on"], "Distributor profit paid %s — %s" % (p["code"], p["dname"]), [("2350", p["amount_p"], 0, None), (bank_code(p["method"]), 0, p["amount_p"], None)], ("distributor_payout", pid))


def register():
    events.on("distributor_payout", on_payout)
    events.on("expense_approved", on_expense)
    events.on("expense_moved", on_expense_moved)
    events.on("expense_voided", on_expense_void)
    events.on("invoice_issued", on_invoice)
    events.on("payment", on_payment)
    events.on("credit_note", on_credit_note)
    events.on("receipt", on_receipt)
    events.on("adjust", on_adjust)
    events.on("revalue", on_revalue)
    events.on("bill_created", on_bill)
    events.on("bill_voided", on_bill_void)
    events.on("supplier_payment", on_supplier_payment)


register()


# ------------------------------------------------------------------ start of books
def start(conn):
    """Open the books: one opening entry from today's receivables, stock and payables. Safe to call repeatedly."""
    if enabled(conn):
        return None
    with tx(conn):
        ar = conn.execute("SELECT COALESCE(SUM(MAX(total_p-credited_p-paid_p,0)),0) FROM invoices WHERE status IN ('issued','partially_paid','overdue')").fetchone()[0]
        stock = conn.execute("""SELECT COALESCE(SUM(b.on_hand*p.cost_p),0) FROM inventory_balances b JOIN products p ON p.id=b.product_id
                                WHERE p.cost_p IS NOT NULL""").fetchone()[0]
        ap = conn.execute("SELECT COALESCE(SUM(total_p-paid_p),0) FROM supplier_bills WHERE status IN ('open','part_paid')").fetchone()[0]
        equity = ar + stock - ap
        eid = post(conn, today(), "Opening balances", [("1100", ar, 0, None), ("1200", stock, 0, None), ("2000", 0, ap, None),
                                                      ("3000", max(-equity, 0), max(equity, 0), None)], None, kind="opening")
        conn.execute("INSERT INTO settings(key,value) VALUES('accounting_start',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (today(),))
    return eid


# ------------------------------------------------------------------ chart of accounts
def chart(conn, include_inactive=True):
    return rows(conn.execute("""SELECT a.*, COALESCE((SELECT COUNT(*) FROM journal_lines l WHERE l.account_id=a.id),0) AS lines
                                FROM ledger_accounts a WHERE (? OR a.active=1) ORDER BY a.code""", (1 if include_inactive else 0,)))


def save_account(conn, actor, data, aid=None):
    name_en, name_ar = (data.get("name_en") or "").strip(), (data.get("name_ar") or "").strip()
    if not name_en or not name_ar:
        raise ApiError(400, "name_required", "Name is required in both languages")
    with tx(conn):
        if aid is None:
            code = str(data.get("code") or "").strip()
            if not re.match(r"^[1-9][0-9]{3}$", code):
                raise ApiError(400, "invalid_code", "Account code must be 4 digits")
            typ = data.get("type")
            if typ not in ("asset", "liability", "equity", "income", "expense"):
                raise ApiError(400, "invalid_type", "Invalid account type")
            if conn.execute("SELECT 1 FROM ledger_accounts WHERE code=?", (code,)).fetchone():
                raise ApiError(409, "duplicate_code", "That account code exists")
            aid = conn.execute("INSERT INTO ledger_accounts(code,name_en,name_ar,type) VALUES(?,?,?,?)", (code, name_en, name_ar, typ)).lastrowid
        else:
            a = conn.execute("SELECT * FROM ledger_accounts WHERE id=?", (aid,)).fetchone()
            if not a:
                raise ApiError(404, "account_not_found", "Account not found")
            active = 1 if data.get("active", a["active"]) else 0
            if a["system"] and not active:
                raise ApiError(409, "system_account", "System accounts cannot be switched off")
            conn.execute("UPDATE ledger_accounts SET name_en=?, name_ar=?, active=? WHERE id=?", (name_en, name_ar, active, aid))
        log_event(conn, actor["id"], "ledger.account", "ledger_account", aid)
    return one(conn.execute("SELECT * FROM ledger_accounts WHERE id=?", (aid,)))


# ------------------------------------------------------------------ reports
def _range(date_from, date_to):
    return (date_from or "0000-01-01"), (date_to or "9999-12-31")


def _totals(conn, date_from=None, date_to=None):
    a, b = _range(date_from, date_to)
    return {r["id"]: r for r in conn.execute(
        """SELECT a.id, a.code, a.name_en, a.name_ar, a.type, COALESCE(SUM(l.debit_p),0) AS debit_p, COALESCE(SUM(l.credit_p),0) AS credit_p
           FROM ledger_accounts a LEFT JOIN journal_lines l ON l.account_id=a.id
           LEFT JOIN journal_entries e ON e.id=l.entry_id AND e.entry_date BETWEEN ? AND ?
           WHERE l.id IS NULL OR e.id IS NOT NULL GROUP BY a.id ORDER BY a.code""", (a, b))}


def trial_balance(conn, as_of=None):
    out, td, tc = [], 0, 0
    for r in _totals(conn, None, as_of).values():
        net = r["debit_p"] - r["credit_p"]
        if not (r["debit_p"] or r["credit_p"]):
            continue
        d, c = (net, 0) if net >= 0 else (0, -net)
        out.append(dict(r, balance_debit_p=d, balance_credit_p=c))
        td, tc = td + d, tc + c
    return {"as_of": as_of or today(), "accounts": out, "total_debit_p": td, "total_credit_p": tc, "balanced": td == tc}


def profit_loss(conn, date_from=None, date_to=None):
    tot = _totals(conn, date_from, date_to).values()
    inc = [dict(r, amount_p=r["credit_p"] - r["debit_p"]) for r in tot if r["type"] == "income" and (r["debit_p"] or r["credit_p"])]
    exp = [dict(r, amount_p=r["debit_p"] - r["credit_p"]) for r in tot if r["type"] == "expense" and (r["debit_p"] or r["credit_p"])]
    income, expense = sum(r["amount_p"] for r in inc), sum(r["amount_p"] for r in exp)
    cogs = sum(r["amount_p"] for r in exp if r["code"] == "5000")
    return {"date_from": date_from, "date_to": date_to or today(), "income": inc, "expenses": exp, "total_income_p": income, "total_expenses_p": expense,
            "gross_profit_p": income - cogs, "net_profit_p": income - expense,
            "gross_margin_pct": round((income - cogs) * 100.0 / income, 1) if income else None}


def balance_sheet(conn, as_of=None):
    tot = list(_totals(conn, None, as_of).values())
    side = lambda typ, sign: [dict(r, amount_p=sign * (r["debit_p"] - r["credit_p"])) for r in tot if r["type"] == typ and (r["debit_p"] or r["credit_p"])]
    assets, liab, eq = side("asset", 1), side("liability", -1), side("equity", -1)
    earnings = sum(r["credit_p"] - r["debit_p"] for r in tot if r["type"] == "income") - sum(r["debit_p"] - r["credit_p"] for r in tot if r["type"] == "expense")
    ta, tl, te = sum(r["amount_p"] for r in assets), sum(r["amount_p"] for r in liab), sum(r["amount_p"] for r in eq) + earnings
    return {"as_of": as_of or today(), "assets": assets, "liabilities": liab, "equity": eq, "current_earnings_p": earnings,
            "total_assets_p": ta, "total_liabilities_p": tl, "total_equity_p": te, "balanced": ta == tl + te}


def vat_return(conn, date_from, date_to):
    """The nine boxes of a UK VAT return (standard accounting scheme). Figures are in pence; boxes 8 and 9 (EU trade) are zero."""
    tot = {r["code"]: r for r in _totals(conn, date_from, date_to).values()}
    out_vat = tot["2200"]["credit_p"] - tot["2200"]["debit_p"]
    in_vat = tot["2210"]["debit_p"] - tot["2210"]["credit_p"]
    sales = (tot["4000"]["credit_p"] - tot["4000"]["debit_p"]) - (tot["4100"]["debit_p"] - tot["4100"]["credit_p"])
    a, b = _range(date_from, date_to)
    purchases = conn.execute("SELECT COALESCE(SUM(net_p),0) FROM supplier_bills WHERE status<>'void' AND bill_date BETWEEN ? AND ?", (a, b)).fetchone()[0]
    purchases += conn.execute("SELECT COALESCE(SUM(net_p),0) FROM expenses WHERE status='approved' AND expense_date BETWEEN ? AND ?", (a, b)).fetchone()[0]
    boxes = {"box1": out_vat, "box2": 0, "box3": out_vat, "box4": in_vat, "box5": out_vat - in_vat, "box6": sales, "box7": purchases, "box8": 0, "box9": 0}
    return {"date_from": date_from, "date_to": date_to, "boxes": boxes, "pay_hmrc": boxes["box5"] >= 0,
            "note": "Box 6 is sales net of credit notes; box 7 is supplier bills and approved expenses before VAT in the period."}


def general_ledger(conn, code, date_from=None, date_to=None):
    acc = conn.execute("SELECT * FROM ledger_accounts WHERE code=?", (code,)).fetchone()
    if not acc:
        raise ApiError(404, "account_not_found", "Account not found")
    a, b = _range(date_from, date_to)
    sign = 1 if acc["type"] in ("asset", "expense") else -1
    opening = conn.execute("""SELECT COALESCE(SUM(l.debit_p-l.credit_p),0) FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id
                              WHERE l.account_id=? AND e.entry_date<?""", (acc["id"], a)).fetchone()[0] * sign
    run, lines = opening, []
    for r in conn.execute("""SELECT e.id AS entry_id, e.code, e.entry_date, e.memo, e.kind, l.debit_p, l.credit_p FROM journal_lines l
                             JOIN journal_entries e ON e.id=l.entry_id WHERE l.account_id=? AND e.entry_date BETWEEN ? AND ?
                             ORDER BY e.entry_date, e.id, l.id""", (acc["id"], a, b)):
        run += sign * (r["debit_p"] - r["credit_p"])
        lines.append(dict(r, balance_p=run))
    return {"account": dict(acc), "opening_p": opening, "lines": lines, "closing_p": run}


def list_entries(conn, date_from=None, date_to=None, kind=None, limit=200):
    a, b = _range(date_from, date_to)
    where, args = "e.entry_date BETWEEN ? AND ?", [a, b]
    if kind:
        where += " AND e.kind=?"
        args.append(kind)
    out = rows(conn.execute("""SELECT e.*, (SELECT COALESCE(SUM(debit_p),0) FROM journal_lines WHERE entry_id=e.id) AS amount_p,
                               (SELECT code FROM journal_entries r WHERE r.reverses_id=e.id) AS reversed_by
                               FROM journal_entries e WHERE %s ORDER BY e.entry_date DESC, e.id DESC LIMIT ?""" % where, args + [limit]))
    return out


def get_entry(conn, eid):
    e = one(conn.execute("SELECT * FROM journal_entries WHERE id=?", (eid,)))
    if not e:
        raise ApiError(404, "entry_not_found", "Journal entry not found")
    e["lines"] = rows(conn.execute("""SELECT l.*, a.code, a.name_en, a.name_ar FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id
                                      WHERE l.entry_id=? ORDER BY l.id""", (eid,)))
    return e


# ------------------------------------------------------------------ manual journals
def _check_open_period(conn, d):
    lock = get_setting(conn, "books_locked_until", "")
    if lock and d <= lock:
        raise ApiError(409, "period_locked", "The books are locked up to %s" % lock, locked_until=lock)


def manual_journal(conn, actor, entry_date, memo, lines):
    try:
        dt.datetime.strptime(entry_date or "", "%Y-%m-%d")
    except ValueError:
        raise ApiError(400, "invalid_date", "Date must be YYYY-MM-DD")
    _check_open_period(conn, entry_date)
    if not (memo or "").strip():
        raise ApiError(400, "memo_required", "Describe the journal")
    clean = []
    for l in lines or []:
        try:
            d, c = int(l.get("debit_p") or 0), int(l.get("credit_p") or 0)
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_amount", "Amounts must be whole pence")
        if d < 0 or c < 0 or (d and c):
            raise ApiError(400, "invalid_amount", "Each line is either a debit or a credit")
        a = _acc(conn, str(l.get("code")))
        if not a["active"]:
            raise ApiError(409, "account_inactive", "Account %s is switched off" % l.get("code"))
        clean.append((str(l["code"]), d, c, (l.get("memo") or None)))
    if len([l for l in clean if l[1] or l[2]]) < 2:
        raise ApiError(400, "too_few_lines", "A journal needs at least two lines")
    if sum(l[1] for l in clean) != sum(l[2] for l in clean):
        raise ApiError(400, "unbalanced_entry", "Debits and credits must be equal")
    with tx(conn):
        eid = post(conn, entry_date, memo.strip(), clean, None, kind="manual", by=actor["id"])
        log_event(conn, actor["id"], "journal.manual", "journal_entry", eid)
    return get_entry(conn, eid)


def _reverse(conn, e, by, date, memo, source=None):
    lines = [(l["code"], l["credit_p"], l["debit_p"], l["memo"]) for l in get_entry(conn, e["id"])["lines"]]
    return post(conn, date, memo + " " + e["code"], lines, source or ("reversal", e["id"]), kind="reversal", by=by, reverses=e["id"])


def reverse_entry(conn, actor, eid, entry_date=None):
    e = conn.execute("SELECT * FROM journal_entries WHERE id=?", (eid,)).fetchone()
    if not e:
        raise ApiError(404, "entry_not_found", "Journal entry not found")
    if e["kind"] in ("reversal", "opening") or e["reverses_id"]:
        raise ApiError(409, "not_reversible", "This entry cannot be reversed")
    if conn.execute("SELECT 1 FROM journal_entries WHERE reverses_id=?", (eid,)).fetchone():
        raise ApiError(409, "already_reversed", "This entry was already reversed")
    if e["source_type"]:
        raise ApiError(409, "system_entry", "Entries made by invoices, payments and bills are corrected by credit notes or voiding, not by reversing")
    d = entry_date or today()
    _check_open_period(conn, d)
    with tx(conn):
        rid = _reverse(conn, e, actor["id"], d, "Reversal of", source=None)
        log_event(conn, actor["id"], "journal.reverse", "journal_entry", eid)
    return get_entry(conn, rid)


def set_lock(conn, actor, date):
    if date:
        try:
            dt.datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            raise ApiError(400, "invalid_date", "Date must be YYYY-MM-DD")
    with tx(conn):
        conn.execute("INSERT INTO settings(key,value) VALUES('books_locked_until',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (date or "",))
        log_event(conn, actor["id"], "books.lock", "settings", 0, until=date)
    return {"books_locked_until": date or ""}


# ------------------------------------------------------------------ CSV exports
def _csv(header, data):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(data)
    return "\ufeff" + buf.getvalue()


def journal_csv(conn, date_from=None, date_to=None):
    a, b = _range(date_from, date_to)
    data = [(r["entry_date"], r["code"], r["kind"], r["memo"] or "", r["acode"], r["aname"], "%.2f" % (r["debit_p"] / 100), "%.2f" % (r["credit_p"] / 100))
            for r in conn.execute("""SELECT e.entry_date, e.code, e.kind, e.memo, a.code AS acode, a.name_en AS aname, l.debit_p, l.credit_p
                                     FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id JOIN ledger_accounts a ON a.id=l.account_id
                                     WHERE e.entry_date BETWEEN ? AND ? ORDER BY e.entry_date, e.id, l.id""", (a, b))]
    return _csv(["Date", "Entry", "Type", "Memo", "Account", "Account name", "Debit", "Credit"], data)


def trial_balance_csv(conn, as_of=None):
    tb = trial_balance(conn, as_of)
    return _csv(["Account", "Name", "Debit", "Credit"], [(r["code"], r["name_en"], "%.2f" % (r["balance_debit_p"] / 100), "%.2f" % (r["balance_credit_p"] / 100)) for r in tb["accounts"]])


# ------------------------------------------------------------------ bank reconciliation
def _parse_money(s):
    s = str(s or "").replace("£", "").replace(",", "").strip()
    if not s:
        return 0
    neg = s.startswith("(") and s.endswith(")")
    v = round(float(s.strip("()")) * 100)
    return -v if neg else v


def import_bank_csv(conn, actor, text, batch=None):
    """Columns: date, description and either amount (signed) or paid_in / paid_out. Dates YYYY-MM-DD or DD/MM/YYYY."""
    rd = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not rd.fieldnames:
        raise ApiError(400, "empty_file", "The file is empty")
    cols = {c.strip().lower(): c for c in rd.fieldnames}
    if "date" not in cols or not ({"amount"} <= set(cols) or {"paid_in", "paid_out"} & set(cols)):
        raise ApiError(400, "bad_columns", "Expected columns: date, description, amount (or paid_in / paid_out)")
    batch = batch or now_iso()[:16]
    added = skipped = 0
    with tx(conn):
        for r in rd:
            raw = (r[cols["date"]] or "").strip()
            try:
                d = dt.datetime.strptime(raw, "%d/%m/%Y").strftime("%Y-%m-%d") if "/" in raw else dt.datetime.strptime(raw, "%Y-%m-%d").strftime("%Y-%m-%d")
                amt = _parse_money(r[cols["amount"]]) if "amount" in cols else _parse_money(r.get(cols.get("paid_in", ""), 0)) - _parse_money(r.get(cols.get("paid_out", ""), 0))
            except (ValueError, TypeError):
                raise ApiError(400, "bad_row", "Cannot read the row dated %r" % raw)
            if amt == 0:
                continue
            desc = (r.get(cols.get("description", ""), "") or "").strip()
            try:
                conn.execute("INSERT INTO bank_lines(line_date,description,amount_p,batch,created_at) VALUES(?,?,?,?,?)", (d, desc, amt, batch, now_iso()))
                added += 1
            except Exception:
                skipped += 1
    return {"added": added, "skipped": skipped, "batch": batch}


def _candidates(conn, line):
    lo = (dt.datetime.strptime(line["line_date"], "%Y-%m-%d") - dt.timedelta(days=7)).strftime("%Y-%m-%d")
    hi = (dt.datetime.strptime(line["line_date"], "%Y-%m-%d") + dt.timedelta(days=7)).strftime("%Y-%m-%d")
    if line["amount_p"]:
        from_customers = [dict(r, type="payment") for r in conn.execute(
            """SELECT p.id, i.code AS ref, p.amount_p, substr(p.received_at,1,10) AS date, a.name AS party FROM payments p JOIN invoices i ON i.id=p.invoice_id
               JOIN accounts a ON a.id=i.customer_account_id WHERE p.method NOT IN ('cash','credit') AND p.amount_p=? AND substr(p.received_at,1,10) BETWEEN ? AND ?
               AND p.id NOT IN (SELECT match_id FROM bank_lines WHERE match_type='payment')""", (line["amount_p"], lo, hi))]                      # a refund is a payment below zero
        if line["amount_p"] > 0:
            return from_customers
    else:
        return []
    return from_customers + [dict(r, type="supplier_payment") for r in conn.execute(
        """SELECT p.id, b.code AS ref, p.amount_p, p.paid_at AS date, s.name AS party FROM supplier_payments p JOIN supplier_bills b ON b.id=p.bill_id
           JOIN suppliers s ON s.id=p.supplier_id WHERE p.method<>'cash' AND p.amount_p=? AND p.paid_at BETWEEN ? AND ?
           AND p.id NOT IN (SELECT match_id FROM bank_lines WHERE match_type='supplier_payment')""", (-line["amount_p"], lo, hi))] + [dict(r, type="expense") for r in conn.execute(
        """SELECT id, code AS ref, total_p AS amount_p, expense_date AS date, vendor AS party FROM expenses WHERE status='approved' AND pay_method<>'cash'
           AND total_p=? AND expense_date BETWEEN ? AND ? AND id NOT IN (SELECT match_id FROM bank_lines WHERE match_type='expense')""", (-line["amount_p"], lo, hi))]


def bank_lines(conn, status="unmatched"):
    where = {"unmatched": "match_type IS NULL", "matched": "match_type IS NOT NULL"}.get(status, "1=1")
    out = rows(conn.execute("SELECT * FROM bank_lines WHERE %s ORDER BY line_date DESC, id DESC LIMIT 500" % where))
    for l in out:
        l["candidates"] = _candidates(conn, l) if l["match_type"] is None else []
    return out


def match_line(conn, actor, line_id, match_type, match_id):
    with tx(conn):
        l = conn.execute("SELECT * FROM bank_lines WHERE id=?", (line_id,)).fetchone()
        if not l:
            raise ApiError(404, "line_not_found", "Bank line not found")
        if l["match_type"]:
            raise ApiError(409, "already_matched", "This line is already matched")
        if match_type not in ("payment", "supplier_payment", "expense") or not any(c["id"] == match_id and c["type"] == match_type for c in _candidates(conn, l)):
            raise ApiError(409, "no_such_candidate", "That payment does not match this line")
        conn.execute("UPDATE bank_lines SET match_type=?, match_id=? WHERE id=?", (match_type, match_id, line_id))
        log_event(conn, actor["id"], "bank.match", "bank_line", line_id)
    return {"ok": True}


def auto_match(conn, actor):
    n = 0
    with tx(conn):
        for l in rows(conn.execute("SELECT * FROM bank_lines WHERE match_type IS NULL ORDER BY id")):
            c = _candidates(conn, l)
            if len(c) == 1:
                conn.execute("UPDATE bank_lines SET match_type=?, match_id=? WHERE id=?", (c[0]["type"], c[0]["id"], l["id"]))
                n += 1
        log_event(conn, actor["id"], "bank.auto_match", "bank_line", 0, matched=n)
    return {"matched": n}


def unmatch_line(conn, actor, line_id):
    with tx(conn):
        l = conn.execute("SELECT * FROM bank_lines WHERE id=?", (line_id,)).fetchone()
        if not l:
            raise ApiError(404, "line_not_found", "Bank line not found")
        if l["match_type"] == "journal":
            raise ApiError(409, "journal_line", "This line was posted to the ledger; reverse that journal instead")
        conn.execute("UPDATE bank_lines SET match_type=NULL, match_id=NULL WHERE id=?", (line_id,))
    return {"ok": True}


def post_bank_line(conn, actor, line_id, code):
    """A statement line with no payment behind it (bank fee, interest, owner's drawing …) goes straight to the ledger."""
    with tx(conn):
        l = conn.execute("SELECT * FROM bank_lines WHERE id=?", (line_id,)).fetchone()
        if not l:
            raise ApiError(404, "line_not_found", "Bank line not found")
        if l["match_type"]:
            raise ApiError(409, "already_matched", "This line is already matched")
        _check_open_period(conn, l["line_date"])
        amt = abs(l["amount_p"])
        lines = [("1000", amt, 0, None), (code, 0, amt, None)] if l["amount_p"] > 0 else [(code, amt, 0, None), ("1000", 0, amt, None)]
        eid = post(conn, l["line_date"], "Bank: %s" % (l["description"] or ""), lines, None, kind="manual", by=actor["id"])
        conn.execute("UPDATE bank_lines SET match_type='journal', match_id=? WHERE id=?", (eid, line_id))
    return get_entry(conn, eid)


def bank_summary(conn):
    led = conn.execute("""SELECT COALESCE(SUM(l.debit_p-l.credit_p),0) FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id WHERE a.code='1000'""").fetchone()[0]
    st = one(conn.execute("""SELECT COALESCE(SUM(amount_p),0) AS total, COALESCE(SUM(CASE WHEN match_type IS NULL THEN 1 ELSE 0 END),0) AS unmatched,
                             COALESCE(SUM(CASE WHEN match_type IS NULL THEN amount_p ELSE 0 END),0) AS unmatched_p FROM bank_lines"""))
    return {"ledger_balance_p": led, "statement_total_p": st["total"], "unmatched": st["unmatched"], "unmatched_p": st["unmatched_p"]}
