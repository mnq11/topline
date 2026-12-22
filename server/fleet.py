"""Fleet: vehicles, fuel, services/MOT, driver daily checks, due-date alerts and running costs.
Vehicle records live in the `vehicles` table created for deliveries; this module extends it."""
import csv
import datetime as dt
import io

import maintenance
from db import ApiError, admin_ids, log_event, notify_many, now_iso, one, rows, set_code, today, tx
from maintenance import _date, _int

KINDS = ("van", "truck", "car", "other")
FUELS = ("diesel", "petrol", "electric", "hybrid", "other")
SERVICE_KINDS = ("service", "mot", "repair", "tyres", "other")
SOON_DAYS, SOON_KM = 30, 1000
FIELDS = ("plate", "name", "kind", "capacity_kg", "make", "model", "year", "vin", "fuel_type", "mot_due", "insurance_due", "tax_due",
          "service_interval_km", "service_interval_days", "odometer_km", "notes", "active")


def _vehicle(conn, vid):
    v = conn.execute("SELECT * FROM vehicles WHERE id=?", (vid,)).fetchone()
    if not v:
        raise ApiError(404, "vehicle_not_found", "Vehicle not found")
    return dict(v)


def _values(d, cur=None):
    cur = cur or {}
    g = lambda k: d[k] if k in d else cur.get(k)                                   # noqa: E731
    plate = (g("plate") or "").upper().replace("  ", " ").strip()
    name = (g("name") or "").strip()
    if not plate or not name:
        raise ApiError(400, "name_required", "Plate and name are required")
    kind = g("kind") or "van"
    fuel = g("fuel_type") or None
    if kind not in KINDS or (fuel and fuel not in FUELS):
        raise ApiError(400, "invalid_category", "Unknown vehicle or fuel type")
    return {"plate": plate, "name": name, "kind": kind, "capacity_kg": _int(g("capacity_kg"), "Capacity", 0, 100000),
            "make": g("make") or None, "model": g("model") or None, "year": _int(g("year"), "Year", 1950, 2100), "vin": g("vin") or None,
            "fuel_type": fuel, "mot_due": _date(g("mot_due"), "MOT due"), "insurance_due": _date(g("insurance_due"), "Insurance due"),
            "tax_due": _date(g("tax_due"), "Road tax due"), "service_interval_km": _int(g("service_interval_km"), "Service interval (km)", 1, 1000000),
            "service_interval_days": _int(g("service_interval_days"), "Service interval (days)", 1, 3650),
            "odometer_km": _int(g("odometer_km"), "Odometer", 0, 10**7) or 0, "notes": g("notes") or None,
            "active": 0 if g("active") in (0, False, "0") else 1}


def create(conn, actor, d):
    v = _values(d)
    with tx(conn):
        if conn.execute("SELECT 1 FROM vehicles WHERE plate=?", (v["plate"],)).fetchone():
            raise ApiError(409, "plate_exists", "A vehicle with this plate already exists")
        cols = list(v)
        cur = conn.execute("INSERT INTO vehicles(%s,created_at) VALUES(%s,?)" % (",".join(cols), ",".join("?" * len(cols))), [v[c] for c in cols] + [now_iso()])
        code = set_code(conn, "vehicles", cur.lastrowid, "VH", 3)
        log_event(conn, actor["id"], "vehicle.create", "vehicle", cur.lastrowid, code=code, plate=v["plate"])
    return get(conn, cur.lastrowid)


def update(conn, actor, vid, d):
    cur = _vehicle(conn, vid)
    v = _values(d, cur)
    if v["odometer_km"] < cur["odometer_km"]:
        raise ApiError(400, "odometer_lower", "The odometer cannot go down")
    with tx(conn):
        if conn.execute("SELECT 1 FROM vehicles WHERE plate=? AND id<>?", (v["plate"], vid)).fetchone():
            raise ApiError(409, "plate_exists", "A vehicle with this plate already exists")
        conn.execute("UPDATE vehicles SET %s WHERE id=?" % ",".join("%s=?" % c for c in v), list(v.values()) + [vid])
        log_event(conn, actor["id"], "vehicle.update", "vehicle", vid)
    return get(conn, vid)


# ---------------------------------------------------------------- alerts
def _days_left(due):
    return (dt.date.fromisoformat(due) - dt.date.fromisoformat(today())).days


def vehicle_alerts(conn, v):
    """Every date or distance on this vehicle that is overdue or coming up soon."""
    out = []
    for kind, key in (("mot", "mot_due"), ("insurance", "insurance_due"), ("tax", "tax_due")):
        if v.get(key):
            left = _days_left(v[key])
            if left <= SOON_DAYS:
                out.append({"kind": kind, "due": v[key], "days_left": left, "severity": "overdue" if left < 0 else "soon"})
    last = conn.execute("SELECT date, odometer_km FROM vehicle_services WHERE vehicle_id=? AND kind='service' ORDER BY date DESC, id DESC LIMIT 1", (v["id"],)).fetchone()
    if v.get("service_interval_days"):
        base = last["date"] if last else (v.get("created_at") or now_iso())[:10]
        due = (dt.date.fromisoformat(base) + dt.timedelta(days=v["service_interval_days"])).isoformat()
        left = _days_left(due)
        if left <= SOON_DAYS:
            out.append({"kind": "service_date", "due": due, "days_left": left, "severity": "overdue" if left < 0 else "soon"})
    if v.get("service_interval_km") and last and last["odometer_km"] is not None:
        due_km = last["odometer_km"] + v["service_interval_km"]
        left_km = due_km - v["odometer_km"]
        if left_km <= SOON_KM:
            out.append({"kind": "service_km", "due": str(due_km), "km_left": left_km, "severity": "overdue" if left_km < 0 else "soon"})
    return out


def alerts(conn):
    res = []
    for v in rows(conn.execute("SELECT * FROM vehicles WHERE active=1 ORDER BY plate")):
        for a in vehicle_alerts(conn, v):
            res.append(dict(a, vehicle_id=v["id"], plate=v["plate"], name=v["name"]))
    res.sort(key=lambda a: (a["severity"] != "overdue", a.get("days_left", a.get("km_left", 0) / 50.0)))
    return res


def notify_due(conn):
    """Tell the admins once per (vehicle, kind, due date)."""
    n = 0
    for a in alerts(conn):
        with tx(conn):
            cur = conn.execute("INSERT OR IGNORE INTO fleet_alert_log(vehicle_id,kind,due,notified_at) VALUES(?,?,?,?)", (a["vehicle_id"], a["kind"], a["due"], now_iso()))
            if cur.rowcount:
                notify_many(conn, admin_ids(conn), "fleet_due", {"plate": a["plate"], "what": a["kind"], "due": a["due"], "severity": a["severity"]}, "#/fleet")
                n += 1
    return n


# ---------------------------------------------------------------- reading
def _checked_today(conn, vid):
    r = conn.execute("SELECT passed FROM vehicle_checks WHERE vehicle_id=? AND date=? ORDER BY id DESC LIMIT 1", (vid, today())).fetchone()
    return None if r is None else bool(r[0])


def listing(conn, all_=False):
    out = []
    for v in rows(conn.execute("SELECT * FROM vehicles WHERE (? OR active=1) ORDER BY active DESC, plate", (1 if all_ else 0,))):
        a = vehicle_alerts(conn, v)
        v["alerts"] = len(a)
        v["overdue"] = sum(1 for x in a if x["severity"] == "overdue")
        v["checked_today"] = _checked_today(conn, v["id"])
        v["open_orders"] = one(conn.execute("SELECT COUNT(*) n FROM work_orders WHERE vehicle_id=? AND status IN ('open','in_progress')", (v["id"],)))["n"]
        out.append(v)
    return out


def costs(conn, vid, frm=None, to=None):
    frm, to = frm or "0000-01-01", to or "9999-12-31"
    f = one(conn.execute("SELECT COALESCE(SUM(cost_p),0) cost, COALESCE(SUM(litres),0) litres, MIN(odometer_km) lo, MAX(odometer_km) hi, COUNT(*) n "
                         "FROM fuel_logs WHERE vehicle_id=? AND date BETWEEN ? AND ?", (vid, frm, to)))
    s = one(conn.execute("SELECT COALESCE(SUM(cost_p),0) cost, COUNT(*) n FROM vehicle_services WHERE vehicle_id=? AND date BETWEEN ? AND ?", (vid, frm, to)))
    w = one(conn.execute("SELECT COALESCE(SUM(cost_p),0) cost FROM work_orders WHERE vehicle_id=? AND status='done' AND substr(completed_at,1,10) BETWEEN ? AND ?", (vid, frm, to)))
    odo = [r[0] for r in conn.execute("SELECT odometer_km FROM (SELECT odometer_km, date FROM fuel_logs WHERE vehicle_id=? UNION ALL "
                                      "SELECT odometer_km, date FROM vehicle_services WHERE vehicle_id=? UNION ALL SELECT odometer_km, date FROM vehicle_checks WHERE vehicle_id=?) "
                                      "WHERE odometer_km IS NOT NULL AND date BETWEEN ? AND ?", (vid, vid, vid, frm, to))]
    km = (max(odo) - min(odo)) if len(odo) > 1 else 0
    d = one(conn.execute("SELECT COUNT(*) n FROM deliveries WHERE vehicle_id=? AND status='delivered' AND scheduled_date BETWEEN ? AND ?", (vid, frm, to)))
    total = f["cost"] + s["cost"] + w["cost"]
    return {"fuel_p": f["cost"], "litres": round(f["litres"], 1), "service_p": s["cost"], "work_orders_p": w["cost"], "total_p": total, "km": km,
            "cost_per_km_p": round(total / km, 1) if km else None, "l_per_100km": round(f["litres"] * 100.0 / km, 1) if km and f["litres"] else None,
            "deliveries": d["n"], "cost_per_delivery_p": round(total / d["n"]) if d["n"] else None}


def get(conn, vid):
    v = _vehicle(conn, vid)
    v["alerts"] = vehicle_alerts(conn, v)
    v["fuel"] = rows(conn.execute("SELECT f.*, a.name driver_name FROM fuel_logs f LEFT JOIN accounts a ON a.id=f.driver_id WHERE f.vehicle_id=? ORDER BY f.date DESC, f.id DESC LIMIT 30", (vid,)))
    v["services"] = rows(conn.execute("SELECT * FROM vehicle_services WHERE vehicle_id=? ORDER BY date DESC, id DESC LIMIT 30", (vid,)))
    v["checks"] = rows(conn.execute("SELECT c.*, a.name driver_name FROM vehicle_checks c JOIN accounts a ON a.id=c.driver_id WHERE c.vehicle_id=? ORDER BY c.date DESC, c.id DESC LIMIT 30", (vid,)))
    v["orders"] = maintenance.work_orders(conn, vehicle_id=vid, limit=30)
    v["costs_30d"] = costs(conn, vid, (dt.date.fromisoformat(today()) - dt.timedelta(days=30)).isoformat(), today())
    v["costs_all"] = costs(conn, vid)
    return v


def costs_report(conn, frm, to):
    out = []
    for v in rows(conn.execute("SELECT id, code, plate, name FROM vehicles ORDER BY plate")):
        out.append(dict(v, **costs(conn, v["id"], frm, to)))
    return out


def costs_csv(items):
    o = io.StringIO()
    w = csv.writer(o)
    w.writerow(["code", "plate", "name", "fuel_gbp", "service_gbp", "work_orders_gbp", "total_gbp", "km", "gbp_per_km", "litres_per_100km", "deliveries", "gbp_per_delivery"])
    g = lambda p: "%.2f" % (p / 100.0) if p is not None else ""                      # noqa: E731
    for r in items:
        w.writerow([r["code"], r["plate"], r["name"], g(r["fuel_p"]), g(r["service_p"]), g(r["work_orders_p"]), g(r["total_p"]), r["km"],
                    g(r["cost_per_km_p"]), r["l_per_100km"] or "", r["deliveries"], g(r["cost_per_delivery_p"])])
    return o.getvalue()


# ---------------------------------------------------------------- writing logs
def _bump_odometer(conn, vid, odo, cur_odo):
    if odo is None:
        return
    if odo < cur_odo:
        raise ApiError(400, "odometer_lower", "The odometer cannot go down (last reading %d km)" % cur_odo)
    conn.execute("UPDATE vehicles SET odometer_km=? WHERE id=?", (odo, vid))


def add_fuel(conn, actor, vid, d):
    v = _vehicle(conn, vid)
    try:
        litres = float(d.get("litres"))
    except (TypeError, ValueError):
        litres = 0
    if not 0 < litres <= 1000:
        raise ApiError(400, "invalid_number", "Litres must be between 0 and 1000")
    odo = _int(d.get("odometer_km"), "Odometer", 0, 10**7)
    day = _date(d.get("date") or today(), "Date", True)
    with tx(conn):
        _bump_odometer(conn, vid, odo, v["odometer_km"])
        cur = conn.execute("INSERT INTO fuel_logs(vehicle_id,date,litres,cost_p,odometer_km,driver_id,note,created_at) VALUES(?,?,?,?,?,?,?,?)",
                           (vid, day, litres, _int(d.get("cost_p"), "Cost", 0, 10**8) or 0, odo, actor["id"], d.get("note") or None, now_iso()))
        log_event(conn, actor["id"], "vehicle.fuel", "vehicle", vid, litres=litres)
    return {"id": cur.lastrowid}


def add_service(conn, actor, vid, d):
    v = _vehicle(conn, vid)
    kind = d.get("kind", "service")
    if kind not in SERVICE_KINDS:
        raise ApiError(400, "invalid_category", "Unknown service type")
    odo = _int(d.get("odometer_km"), "Odometer", 0, 10**7)
    day = _date(d.get("date") or today(), "Date", True)
    nxt_mot = _date(d.get("next_mot_due"), "Next MOT due") if kind == "mot" else None
    with tx(conn):
        _bump_odometer(conn, vid, odo, v["odometer_km"])
        cur = conn.execute("INSERT INTO vehicle_services(vehicle_id,date,kind,odometer_km,cost_p,supplier,note,created_by_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                           (vid, day, kind, odo, _int(d.get("cost_p"), "Cost", 0, 10**8) or 0, d.get("supplier") or None, d.get("note") or None, actor["id"], now_iso()))
        if nxt_mot:
            conn.execute("UPDATE vehicles SET mot_due=? WHERE id=?", (nxt_mot, vid))
        log_event(conn, actor["id"], "vehicle.service", "vehicle", vid, kind=kind)
    return {"id": cur.lastrowid}


def add_check(conn, actor, vid, d):
    """Driver's daily walk-round check. A failed check tells the admins and opens a high-priority work order."""
    v = _vehicle(conn, vid)
    if not v["active"]:
        raise ApiError(400, "invalid_vehicle", "Pick an active vehicle")
    passed = bool(d.get("passed"))
    defects = (d.get("defects") or "").strip()
    if not passed and not defects:
        raise ApiError(400, "defects_required", "Describe what is wrong")
    odo = _int(d.get("odometer_km"), "Odometer", 0, 10**7)
    with tx(conn):
        _bump_odometer(conn, vid, odo, v["odometer_km"])
        wo = None
        if not passed:
            wo = maintenance.wo_create(conn, actor, {"title": "Vehicle defect: %s" % v["plate"], "description": defects, "vehicle_id": vid, "priority": "high"}, _in_tx=True)["id"]
        cur = conn.execute("INSERT INTO vehicle_checks(vehicle_id,driver_id,date,odometer_km,passed,defects,work_order_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
                           (vid, actor["id"], today(), odo, 1 if passed else 0, defects or None, wo, now_iso()))
        log_event(conn, actor["id"], "vehicle.check", "vehicle", vid, passed=passed)
        if not passed:
            notify_many(conn, admin_ids(conn), "vehicle_defect", {"plate": v["plate"], "defects": defects[:120]}, "#/fleet")
    return {"id": cur.lastrowid, "work_order_id": wo}


def checks_today(conn):
    return rows(conn.execute("""SELECT v.id vehicle_id, v.plate, v.name, c.passed, c.defects, a.name driver_name, c.created_at
                                FROM vehicles v LEFT JOIN vehicle_checks c ON c.id=(SELECT MAX(id) FROM vehicle_checks WHERE vehicle_id=v.id AND date=?)
                                LEFT JOIN accounts a ON a.id=c.driver_id WHERE v.active=1 ORDER BY v.plate""", (today(),)))


def summary(conn):
    a = alerts(conn)
    return {"vehicles": one(conn.execute("SELECT COUNT(*) n FROM vehicles WHERE active=1"))["n"], "alerts": len(a),
            "overdue": sum(1 for x in a if x["severity"] == "overdue"),
            "unchecked_today": sum(1 for r in checks_today(conn) if r["passed"] is None)}
