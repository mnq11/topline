"""HR records: employees, leave requests and balances, attendance (clock in/out), and payroll records.
This is a record keeper. It does not calculate PAYE, National Insurance or RTI submissions: the amounts come from the
company's payroll provider, and National Insurance numbers and bank details are not stored here."""
import csv
import datetime as dt
import io

from db import ApiError, admin_ids, date_plus, log_event, notify, notify_many, now_iso, one, rows, set_code, today, tx

EMP_TYPES = ("full_time", "part_time", "casual", "contractor")
LEAVE_KINDS = ("annual", "sick", "unpaid", "other")
STAFF_ROLES = ("admin", "warehouse", "accountant", "driver")


def _date(v, label, required=True):
    if not v:
        if required:
            raise ApiError(400, "invalid_date", "%s is required" % label)
        return None
    try:
        return dt.datetime.strptime(str(v), "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise ApiError(400, "invalid_date", "%s must be YYYY-MM-DD" % label)


def _num(v, label, lo=0, hi=10**9, default=None):
    if v in (None, ""):
        if default is not None:
            return default
        raise ApiError(400, "invalid_number", "%s is required" % label)
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_number", "%s must be a number" % label)
    if not lo <= n <= hi:
        raise ApiError(400, "invalid_number", "%s must be between %g and %g" % (label, lo, hi))
    return n


def _pence(v, label, default=0):
    return int(round(_num(v, label, 0, 10**10, default)))


def working_days(frm, to):
    a, b = dt.date.fromisoformat(frm), dt.date.fromisoformat(to)
    n, d = 0, a
    while d <= b:
        if d.weekday() < 5:
            n += 1
        d += dt.timedelta(days=1)
    return n


# ---------------------------------------------------------------- employees
def _emp_public(e):
    return {k: e[k] for k in ("id", "code", "name", "job_title", "department", "email", "phone", "employment_type", "start_date", "status")}


def emp_get(conn, eid, with_pay=True):
    e = one(conn.execute("SELECT e.*, a.email AS login_email, a.role AS login_role FROM employees e LEFT JOIN accounts a ON a.id=e.account_id WHERE e.id=?", (eid,)))
    if not e:
        raise ApiError(404, "employee_not_found", "Employee not found")
    if not with_pay:
        for k in ("pay_type", "pay_rate_p", "notes"):
            e.pop(k, None)
    return e


def emp_list(conn, status=None):
    where, args = ["1=1"], []
    if status in ("active", "left"):
        where.append("e.status=?"); args.append(status)
    out = rows(conn.execute(
        """SELECT e.*, a.email AS login_email FROM employees e LEFT JOIN accounts a ON a.id=e.account_id WHERE %s
           ORDER BY e.status, e.name""" % " AND ".join(where), args))
    yr = today()[:4]
    for e in out:
        e["leave_left"] = leave_balance(conn, e["id"], yr)["remaining"]
    return out


def emp_save(conn, actor, d, eid=None):
    name = (d.get("name") or "").strip()
    if len(name) < 2:
        raise ApiError(400, "invalid_name", "Enter the employee's name")
    etype = d.get("employment_type") or "full_time"
    ptype = d.get("pay_type") or "salary"
    if etype not in EMP_TYPES or ptype not in ("salary", "hourly"):
        raise ApiError(400, "invalid_kind", "Unknown employment or pay type")
    start, end = _date(d.get("start_date"), "Start date", False), _date(d.get("end_date"), "End date", False)
    if start and end and end < start:
        raise ApiError(400, "invalid_date", "End date is before start date")
    acct = d.get("account_id") or None
    if acct:
        a = one(conn.execute("SELECT id, role FROM accounts WHERE id=?", (acct,)))
        if not a or a["role"] not in STAFF_ROLES:
            raise ApiError(400, "invalid_account", "Pick a staff login")
        clash = conn.execute("SELECT id FROM employees WHERE account_id=? AND id<>?", (acct, eid or 0)).fetchone()
        if clash:
            raise ApiError(409, "account_taken", "That login is already linked to another employee")
    vals = (name, (d.get("job_title") or "").strip()[:80] or None, (d.get("department") or "").strip()[:60] or None,
            (d.get("email") or "").strip()[:120] or None, (d.get("phone") or "").strip()[:40] or None, etype, ptype,
            _pence(d.get("pay_rate_p"), "Pay rate"), _num(d.get("hours_per_week"), "Hours per week", 0, 80, 40),
            _num(d.get("leave_days"), "Leave days", 0, 60, 28), start, end,
            "left" if (d.get("status") == "left" or end and end < today()) else "active", (d.get("notes") or "").strip()[:300] or None, acct)
    with tx(conn):
        if eid is None:
            cur = conn.execute("""INSERT INTO employees(name,job_title,department,email,phone,employment_type,pay_type,pay_rate_p,hours_per_week,leave_days,
                                  start_date,end_date,status,notes,account_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", vals + (now_iso(),))
            eid = cur.lastrowid
            set_code(conn, "employees", eid, "EMP", 4)
        else:
            if not conn.execute("SELECT 1 FROM employees WHERE id=?", (eid,)).fetchone():
                raise ApiError(404, "employee_not_found", "Employee not found")
            conn.execute("""UPDATE employees SET name=?,job_title=?,department=?,email=?,phone=?,employment_type=?,pay_type=?,pay_rate_p=?,hours_per_week=?,
                            leave_days=?,start_date=?,end_date=?,status=?,notes=?,account_id=? WHERE id=?""", vals + (eid,))
        log_event(conn, actor["id"], "employee.save", "employee", eid, name=name)
    return emp_get(conn, eid)


def employee_of(conn, account_id):
    return one(conn.execute("SELECT * FROM employees WHERE account_id=? AND status='active'", (account_id,)))


# ---------------------------------------------------------------- leave
def leave_balance(conn, eid, year):
    e = conn.execute("SELECT leave_days FROM employees WHERE id=?", (eid,)).fetchone()
    ent = float(e["leave_days"]) if e else 0
    y0, y1 = "%s-01-01" % year, "%s-12-31" % year
    q = lambda st: conn.execute("SELECT COALESCE(SUM(days),0) FROM leave_requests WHERE employee_id=? AND kind='annual' AND status=? AND from_date BETWEEN ? AND ?",
                                (eid, st, y0, y1)).fetchone()[0]
    taken, pending = q("approved"), q("pending")
    return {"year": year, "entitlement": ent, "taken": taken, "pending": pending, "remaining": round(ent - taken - pending, 1)}


def leave_get(conn, lid):
    r = one(conn.execute("SELECT l.*, e.name AS employee_name, e.code AS employee_code, d.name AS decided_name FROM leave_requests l JOIN employees e ON e.id=l.employee_id LEFT JOIN accounts d ON d.id=l.decided_by WHERE l.id=?", (lid,)))
    if not r:
        raise ApiError(404, "leave_not_found", "Leave request not found")
    return r


def leave_list(conn, status=None, employee_id=None):
    where, args = ["1=1"], []
    if status:
        where.append("l.status=?"); args.append(status)
    if employee_id:
        where.append("l.employee_id=?"); args.append(employee_id)
    return rows(conn.execute(
        """SELECT l.*, e.name AS employee_name, e.code AS employee_code FROM leave_requests l JOIN employees e ON e.id=l.employee_id
           WHERE %s ORDER BY l.status='pending' DESC, l.from_date DESC, l.id DESC LIMIT 300""" % " AND ".join(where), args))


def leave_request(conn, actor, eid, d):
    e = emp_get(conn, eid)
    kind = d.get("kind") or "annual"
    if kind not in LEAVE_KINDS:
        raise ApiError(400, "invalid_kind", "Unknown leave type")
    frm, to = _date(d.get("from_date"), "From"), _date(d.get("to_date") or d.get("from_date"), "To")
    if to < frm:
        raise ApiError(400, "invalid_date", "The end date is before the start date")
    days = _num(d.get("days"), "Days", 0.5, 366, default=float(working_days(frm, to)))
    if days <= 0:
        raise ApiError(400, "no_working_days", "The period has no working days")
    with tx(conn):
        clash = conn.execute("SELECT 1 FROM leave_requests WHERE employee_id=? AND status IN ('pending','approved') AND from_date<=? AND to_date>=?", (eid, to, frm)).fetchone()
        if clash:
            raise ApiError(409, "leave_overlap", "This overlaps another leave request")
        if kind == "annual" and frm[:4] == to[:4]:
            bal = leave_balance(conn, eid, frm[:4])
            if days > bal["remaining"]:
                raise ApiError(409, "insufficient_leave", "Only %s days of leave are left this year" % bal["remaining"], remaining=bal["remaining"])
        cur = conn.execute("INSERT INTO leave_requests(employee_id,kind,from_date,to_date,days,note,created_at) VALUES(?,?,?,?,?,?,?)",
                           (eid, kind, frm, to, days, (d.get("note") or "").strip()[:200] or None, now_iso()))
        log_event(conn, actor["id"], "leave.request", "leave", cur.lastrowid, employee=eid, days=days)
        notify_many(conn, admin_ids(conn), "leave_requested", {"name": e["name"], "from": frm, "to": to, "days": days}, "#/hr/leave")
    return leave_get(conn, cur.lastrowid)


def leave_decide(conn, actor, lid, approve, note=None):
    r = leave_get(conn, lid)
    if r["status"] != "pending":
        raise ApiError(409, "leave_decided", "This request was already decided")
    status = "approved" if approve else "rejected"
    with tx(conn):
        conn.execute("UPDATE leave_requests SET status=?, decided_by=?, decided_at=?, decision_note=? WHERE id=?",
                     (status, actor["id"], now_iso(), (note or "").strip()[:200] or None, lid))
        acct = conn.execute("SELECT account_id FROM employees WHERE id=?", (r["employee_id"],)).fetchone()[0]
        if acct:
            notify(conn, acct, "leave_" + status, {"from": r["from_date"], "to": r["to_date"]}, "#/hr")
        log_event(conn, actor["id"], "leave.decide", "leave", lid, status=status)
    return leave_get(conn, lid)


def leave_cancel(conn, actor, lid):
    r = leave_get(conn, lid)
    own = conn.execute("SELECT account_id FROM employees WHERE id=?", (r["employee_id"],)).fetchone()[0]
    if actor["role"] != "admin" and own != actor["id"]:
        raise ApiError(403, "forbidden", "Not allowed")
    if r["status"] not in ("pending", "approved") or r["to_date"] < today():
        raise ApiError(409, "leave_decided", "This request cannot be cancelled")
    with tx(conn):
        conn.execute("UPDATE leave_requests SET status='cancelled' WHERE id=?", (lid,))
        log_event(conn, actor["id"], "leave.cancel", "leave", lid)
    return leave_get(conn, lid)


# ---------------------------------------------------------------- attendance
def _open_shift(conn, eid):
    return one(conn.execute("SELECT * FROM attendance WHERE employee_id=? AND clock_out IS NULL ORDER BY id DESC LIMIT 1", (eid,)))


def clock(conn, actor, action):
    e = employee_of(conn, actor["id"])
    if not e:
        raise ApiError(409, "no_employee", "Your login is not linked to an employee record")
    with tx(conn):
        open_ = _open_shift(conn, e["id"])
        if action == "in":
            if open_:
                raise ApiError(409, "already_clocked_in", "You are already clocked in")
            conn.execute("INSERT INTO attendance(employee_id,work_date,clock_in,source) VALUES(?,?,?,'clock')", (e["id"], today(), now_iso()))
        elif action == "out":
            if not open_:
                raise ApiError(409, "not_clocked_in", "You are not clocked in")
            minutes = max(int((dt.datetime.fromisoformat(now_iso().replace("Z", "+00:00")) - dt.datetime.fromisoformat(open_["clock_in"].replace("Z", "+00:00"))).total_seconds() // 60), 0)
            conn.execute("UPDATE attendance SET clock_out=?, minutes=? WHERE id=?", (now_iso(), minutes, open_["id"]))
        else:
            raise ApiError(404, "unknown_action", "Unknown action")
    return {"clocked_in": action == "in"}


def attendance_add(conn, actor, d):
    eid = d.get("employee_id")
    emp_get(conn, eid)
    day = _date(d.get("work_date"), "Date")
    a, b = (d.get("from_time") or "").strip(), (d.get("to_time") or "").strip()
    try:
        ta, tb = dt.datetime.strptime(a, "%H:%M"), dt.datetime.strptime(b, "%H:%M")
    except ValueError:
        raise ApiError(400, "invalid_time", "Times must be HH:MM")
    if tb <= ta:
        raise ApiError(400, "invalid_time", "End time is before start time")
    minutes = int((tb - ta).total_seconds() // 60)
    with tx(conn):
        cur = conn.execute("INSERT INTO attendance(employee_id,work_date,clock_in,clock_out,minutes,source,note) VALUES(?,?,?,?,?,'manual',?)",
                           (eid, day, "%sT%s:00Z" % (day, a), "%sT%s:00Z" % (day, b), minutes, (d.get("note") or "").strip()[:120] or None))
        log_event(conn, actor["id"], "attendance.add", "attendance", cur.lastrowid, employee=eid, minutes=minutes)
    return {"id": cur.lastrowid, "minutes": minutes}


def attendance_list(conn, employee_id=None, frm=None, to=None):
    frm, to = frm or date_plus(-14), to or today()
    where, args = ["a.work_date BETWEEN ? AND ?"], [frm, to]
    if employee_id:
        where.append("a.employee_id=?"); args.append(employee_id)
    items = rows(conn.execute(
        """SELECT a.*, e.name AS employee_name FROM attendance a JOIN employees e ON e.id=a.employee_id WHERE %s
           ORDER BY a.work_date DESC, a.id DESC LIMIT 500""" % " AND ".join(where), args))
    totals = {}
    for r in items:
        totals[r["employee_name"]] = totals.get(r["employee_name"], 0) + (r["minutes"] or 0)
    return {"items": items, "from": frm, "to": to, "hours": {k: round(v / 60.0, 2) for k, v in totals.items()}}


# ---------------------------------------------------------------- payroll records
def pay_suggest(conn, eid, frm, to):
    e = emp_get(conn, eid)
    frm, to = _date(frm, "From"), _date(to, "To")
    if to < frm:
        raise ApiError(400, "invalid_date", "The end date is before the start date")
    days = (dt.date.fromisoformat(to) - dt.date.fromisoformat(frm)).days + 1
    minutes = conn.execute("SELECT COALESCE(SUM(minutes),0) FROM attendance WHERE employee_id=? AND work_date BETWEEN ? AND ?", (eid, frm, to)).fetchone()[0]
    if e["pay_type"] == "hourly":
        gross = int(round(minutes / 60.0 * e["pay_rate_p"]))
        basis = "hourly"
    else:
        gross = int(round(e["pay_rate_p"] * days / 365.0))
        basis = "salary"
    return {"gross_p": gross, "hours": round(minutes / 60.0, 2), "days": days, "basis": basis}


def pay_get(conn, pid):
    r = one(conn.execute(
        """SELECT p.*, e.name AS employee_name, e.code AS employee_code, e.job_title, e.account_id AS employee_account_id FROM payroll_records p
           JOIN employees e ON e.id=p.employee_id WHERE p.id=?""", (pid,)))
    if not r:
        raise ApiError(404, "payroll_not_found", "Payroll record not found")
    return r


def pay_list(conn, employee_id=None, frm=None, to=None):
    where, args = ["1=1"], []
    if employee_id:
        where.append("p.employee_id=?"); args.append(employee_id)
    if frm:
        where.append("p.period_end>=?"); args.append(frm)
    if to:
        where.append("p.period_start<=?"); args.append(to)
    return rows(conn.execute(
        """SELECT p.*, e.name AS employee_name, e.code AS employee_code FROM payroll_records p JOIN employees e ON e.id=p.employee_id
           WHERE %s ORDER BY p.period_end DESC, p.id DESC LIMIT 500""" % " AND ".join(where), args))


def pay_create(conn, actor, d):
    eid = d.get("employee_id")
    emp_get(conn, eid)
    frm, to = _date(d.get("period_start"), "Period start"), _date(d.get("period_end"), "Period end")
    if to < frm:
        raise ApiError(400, "invalid_date", "The end date is before the start date")
    gross, tax, ni, other = (_pence(d.get(k), k, 0) for k in ("gross_p", "tax_p", "ni_p", "other_p"))
    if tax + ni + other > gross:
        raise ApiError(400, "deductions_exceed_gross", "Deductions are more than the gross pay")
    with tx(conn):
        if conn.execute("SELECT 1 FROM payroll_records WHERE employee_id=? AND period_start<=? AND period_end>=?", (eid, to, frm)).fetchone():
            raise ApiError(409, "pay_overlap", "This employee already has a record for part of this period")
        cur = conn.execute("""INSERT INTO payroll_records(employee_id,period_start,period_end,gross_p,tax_p,ni_p,other_p,net_p,note,created_by,created_at)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (eid, frm, to, gross, tax, ni, other, gross - tax - ni - other,
                                                               (d.get("note") or "").strip()[:200] or None, actor["id"], now_iso()))
        log_event(conn, actor["id"], "payroll.create", "payroll", cur.lastrowid, employee=eid, gross_p=gross)
    return pay_get(conn, cur.lastrowid)


def pay_mark_paid(conn, actor, pid):
    r = pay_get(conn, pid)
    if r["status"] != "draft":
        raise ApiError(409, "bad_status", "Already marked paid")
    with tx(conn):
        conn.execute("UPDATE payroll_records SET status='paid', paid_at=? WHERE id=?", (now_iso(), pid))
        log_event(conn, actor["id"], "payroll.paid", "payroll", pid)
    return pay_get(conn, pid)


def pay_delete(conn, actor, pid):
    r = pay_get(conn, pid)
    if r["status"] != "draft":
        raise ApiError(409, "bad_status", "Only a draft can be deleted")
    with tx(conn):
        conn.execute("DELETE FROM payroll_records WHERE id=?", (pid,))
        log_event(conn, actor["id"], "payroll.delete", "payroll", pid)
    return {"ok": True}


def pay_csv(conn, frm=None, to=None):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Employee", "Code", "Period start", "Period end", "Gross GBP", "Tax GBP", "NI GBP", "Other GBP", "Net GBP", "Status"])
    m = lambda v: "%.2f" % (v / 100.0)
    for r in pay_list(conn, None, frm, to):
        w.writerow([r["employee_name"], r["employee_code"], r["period_start"], r["period_end"], m(r["gross_p"]), m(r["tax_p"]), m(r["ni_p"]), m(r["other_p"]), m(r["net_p"]), r["status"]])
    return buf.getvalue()


def staff_cost(conn, year=None):
    year = year or today()[:4]
    return rows(conn.execute(
        """SELECT substr(period_end,1,7) AS month, COUNT(*) AS records, SUM(gross_p) AS gross_p, SUM(tax_p+ni_p+other_p) AS deductions_p, SUM(net_p) AS net_p
           FROM payroll_records WHERE substr(period_end,1,4)=? GROUP BY month ORDER BY month""", (str(year),)))


# ---------------------------------------------------------------- self service and summary
def me(conn, actor):
    e = employee_of(conn, actor["id"])
    if not e:
        return {"linked": False}
    yr = today()[:4]
    return {"linked": True, "employee": emp_get(conn, e["id"], with_pay=False), "balance": leave_balance(conn, e["id"], yr),
            "leave": leave_list(conn, None, e["id"])[:20], "clocked_in": bool(_open_shift(conn, e["id"])),
            "open_since": (_open_shift(conn, e["id"]) or {}).get("clock_in"),
            "attendance": attendance_list(conn, e["id"], date_plus(-14), today())["items"][:14],
            "payslips": [{k: r[k] for k in ("id", "period_start", "period_end", "gross_p", "net_p", "status")} for r in pay_list(conn, e["id"]) if r["status"] == "paid"][:12]}


def summary(conn):
    c = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    t = today()
    return {"active": c("SELECT COUNT(*) FROM employees WHERE status='active'"),
            "leave_pending": c("SELECT COUNT(*) FROM leave_requests WHERE status='pending'"),
            "on_leave_today": c("SELECT COUNT(*) FROM leave_requests WHERE status='approved' AND from_date<=? AND to_date>=?", t, t),
            "clocked_in": c("SELECT COUNT(*) FROM attendance WHERE clock_out IS NULL"),
            "payroll_draft": c("SELECT COUNT(*) FROM payroll_records WHERE status='draft'")}
