"""Background jobs. Every job is idempotent, so running twice (or after a crash) is safe."""
import threading
import time
import traceback

import backup
import billing
import db
import fleet
import maintenance
import inventory
import orders
import outbox
import support


def _backup():
    try:
        return backup.maybe_make()
    except Exception:
        traceback.print_exc()
        return "failed"


def run_once(conn):
    return {
        "expiring_warned": orders.warn_expiring(conn),
        "expired": orders.expire_due(conn),
        "overdue": billing.refresh_overdue(conn),
        "batch_alerts": inventory.check_batches(conn),
        "outbox": outbox.dispatch(conn),
        "maintenance_due": maintenance.run_schedules(conn),
        "wo_overdue": maintenance.notify_overdue(conn),
        "fleet_due": fleet.notify_due(conn),
        "ticket_breaches": support.alert_breaches(conn),
        "sessions_purged": conn.execute("DELETE FROM sessions WHERE expires_at<?", (db.now_iso(),)).rowcount,
        "backup": _backup(),
    }


def start(interval_seconds=60, path=None):
    def loop():
        conn = db.connect(path)
        while True:
            try:
                run_once(conn)
            except Exception:
                traceback.print_exc()
            time.sleep(interval_seconds)
    t = threading.Thread(target=loop, name="cron", daemon=True)
    t.start()
    return t
