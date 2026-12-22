"""Consistent online backups of the SQLite database (safe while the server is running).

  python server/backup.py              make a backup now
  python server/backup.py --list       list backups
  python server/backup.py --restore FILE   restore (STOP the server first; the current DB is kept as .before-restore)

Environment: TOPLINE_BACKUP_DIR (default <data>/backups), TOPLINE_BACKUP_KEEP (14), TOPLINE_BACKUP_HOURS (24;
the scheduler makes one when the newest is older than this; 0 = off. Default on in production, off in development).
A backup on the same disk does not survive a dead disk: copy the folder off-site (see docs/DEPLOY.md).
"""
import datetime as dt
import glob
import os
import shutil
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db  # noqa: E402

PREFIX = "topline-"


def backup_dir():
    return os.environ.get("TOPLINE_BACKUP_DIR") or os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "backups")


def keep():
    return max(1, int(os.environ.get("TOPLINE_BACKUP_KEEP", "14")))


def interval_hours():
    default = "24" if os.environ.get("TOPLINE_PRODUCTION") == "1" else "0"
    return float(os.environ.get("TOPLINE_BACKUP_HOURS", default))


def listing():
    out = []
    for f in sorted(glob.glob(os.path.join(backup_dir(), PREFIX + "*.db")), reverse=True):
        st = os.stat(f)
        out.append({"name": os.path.basename(f), "bytes": st.st_size,
                    "at": dt.datetime.fromtimestamp(st.st_mtime, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    return out


def make(path=None):
    """Copy the live database with SQLite's backup API, verify the copy, prune old ones. Returns the new file's name."""
    os.makedirs(backup_dir(), exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(backup_dir(), "%s%s.db" % (PREFIX, stamp))
    n = 1
    while os.path.exists(dest):
        n += 1
        dest = os.path.join(backup_dir(), "%s%s-%d.db" % (PREFIX, stamp, n))
    tmp = dest + ".part"
    src = sqlite3.connect(path or db.DB_PATH)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    chk = sqlite3.connect(tmp)
    try:
        ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        chk.close()
    if ok != "ok":
        os.remove(tmp)
        raise RuntimeError("backup failed its integrity check: %s" % ok)
    os.replace(tmp, dest)
    for old in listing()[keep():]:
        os.remove(os.path.join(backup_dir(), old["name"]))
    return os.path.basename(dest)


def maybe_make():
    """Called by the scheduler: make a backup when the newest one is too old. Returns its name or None."""
    hrs = interval_hours()
    if hrs <= 0:
        return None
    files = listing()
    if files:
        newest = dt.datetime.strptime(files[0]["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        if dt.datetime.now(dt.timezone.utc) - newest < dt.timedelta(hours=hrs):
            return None
    return make()


def restore(name_or_path):
    src = name_or_path if os.path.isabs(name_or_path) else os.path.join(backup_dir(), os.path.basename(name_or_path))
    if not os.path.isfile(src):
        raise SystemExit("no such backup: %s" % src)
    chk = sqlite3.connect(src)
    try:
        if chk.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit("that backup is damaged")
    finally:
        chk.close()
    if os.path.exists(db.DB_PATH):
        shutil.copy2(db.DB_PATH, db.DB_PATH + ".before-restore")
    for ext in ("-wal", "-shm"):
        if os.path.exists(db.DB_PATH + ext):
            os.remove(db.DB_PATH + ext)
    shutil.copy2(src, db.DB_PATH)
    return db.DB_PATH


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["--list"]:
        for b in listing():
            print("%s  %8d bytes  %s" % (b["name"], b["bytes"], b["at"]))
    elif a[:1] == ["--restore"] and len(a) == 2:
        print("restored into", restore(a[1]), "(previous database kept as .before-restore)")
    else:
        print("backup written:", os.path.join(backup_dir(), make()))
