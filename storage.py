"""SQLite storage with an audit log. Every create, update and delete is recorded."""
import datetime
import json
import os
import sqlite3
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "claims.db")


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""CREATE TABLE IF NOT EXISTS intakes (
        id TEXT PRIMARY KEY, created_at TEXT, updated_at TEXT, payload TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, action TEXT,
        intake_id TEXT, actor TEXT, detail TEXT)""")
    return conn


def _audit(conn, action, intake_id, actor, detail=""):
    conn.execute("INSERT INTO audit (ts, action, intake_id, actor, detail) VALUES (?,?,?,?,?)",
                 (_now(), action, intake_id, actor, detail))


def save_intake(payload, actor):
    intake_id = "intake_" + uuid.uuid4().hex[:12]
    now = _now()
    with _conn() as conn:
        conn.execute("INSERT INTO intakes VALUES (?,?,?,?)",
                     (intake_id, now, now, json.dumps(payload)))
        _audit(conn, "create", intake_id, actor)
    return intake_id


def update_intake(intake_id, payload, actor):
    with _conn() as conn:
        conn.execute("UPDATE intakes SET payload=?, updated_at=? WHERE id=?",
                     (json.dumps(payload), _now(), intake_id))
        _audit(conn, "update", intake_id, actor)


def list_intakes():
    with _conn() as conn:
        rows = conn.execute("SELECT id, created_at, updated_at, payload FROM intakes "
                            "ORDER BY created_at DESC").fetchall()
    out = []
    for intake_id, created, updated, payload in rows:
        p = json.loads(payload)
        out.append({
            "id": intake_id,
            "patient": (p.get("patient") or {}).get("name"),
            "date of service": (p.get("service") or {}).get("date_of_service"),
            "codes": len((p.get("service") or {}).get("cdt_codes") or []),
            "created": created,
            "updated": updated,
        })
    return out


def get_intake(intake_id):
    with _conn() as conn:
        row = conn.execute("SELECT payload FROM intakes WHERE id=?", (intake_id,)).fetchone()
    return json.loads(row[0]) if row else None


def delete_intake(intake_id, actor):
    with _conn() as conn:
        conn.execute("DELETE FROM intakes WHERE id=?", (intake_id,))
        _audit(conn, "delete", intake_id, actor)


def audit_rows(limit=300):
    with _conn() as conn:
        rows = conn.execute("SELECT ts, action, intake_id, actor FROM audit "
                            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"time (UTC)": r[0], "action": r[1], "record": r[2], "by": r[3]} for r in rows]
