"""SQLite storage for wash cycles (FDS §5).

Pure Python, no Home Assistant imports, so it can be tested on its own.
Every call opens its own connection; Home Assistant calls these functions
from the executor, never from the event loop (FDS WP-12).
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Any

SCHEMA_VERSION = 1

STATUS_RUNNING = "running"
STATUS_FINISHED = "finished"
STATUS_INCOMPLETE = "incomplete"

# Fields taken at the start of a cycle (FDS §5.1).
START_FIELDS: tuple[str, ...] = (
    "program",
    "program_type",
    "target_temp_c",
    "spin_speed_rpm",
    "planned_duration_min",
    "planned_end",
    "device_start",
    "start_delay_h",
    "energy_forecast_pct",
    "water_forecast_pct",
    "smart_grid",
    "remote_control",
    "mobile_start",
)

# Fields taken at the end of a cycle (FDS §5.1).
END_FIELDS: tuple[str, ...] = (
    "device_elapsed_min",
    "phase_end",
    "status_after",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS washes (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id            TEXT    NOT NULL,
    status               TEXT    NOT NULL,
    start_time           TEXT    NOT NULL,
    start_date           TEXT    NOT NULL,
    end_time             TEXT,
    duration_s           INTEGER,
    program              TEXT,
    program_type         TEXT,
    target_temp_c        REAL,
    spin_speed_rpm       REAL,
    planned_duration_min REAL,
    planned_end          TEXT,
    device_start         TEXT,
    start_delay_h        REAL,
    energy_forecast_pct  REAL,
    water_forecast_pct   REAL,
    smart_grid           INTEGER,
    remote_control       INTEGER,
    mobile_start         INTEGER,
    device_elapsed_min   REAL,
    energy_kwh           REAL,
    water_l              REAL,
    phase_end            TEXT,
    status_after         TEXT,
    failure              INTEGER NOT NULL DEFAULT 0,
    energy_armed         INTEGER NOT NULL DEFAULT 0,
    water_armed          INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS washes_device_date ON washes (device_id, start_date);
CREATE INDEX IF NOT EXISTS washes_device_status ON washes (device_id, status);
"""

# Columns returned to callers (internal bookkeeping columns left out).
PUBLIC_COLUMNS: tuple[str, ...] = (
    "id",
    "status",
    "start_time",
    "start_date",
    "end_time",
    "duration_s",
    *START_FIELDS,
    *END_FIELDS,
    "energy_kwh",
    "water_l",
    "failure",
)


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init(path: str) -> None:
    """Create the database file and schema if needed."""
    with closing(_connect(path)) as conn, conn:
        conn.executescript(_SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def insert_start(
    path: str,
    device_id: str,
    start_time: str,
    start_date: str,
    fields: dict[str, Any],
    failure: bool,
    energy_armed: bool,
    water_armed: bool,
) -> int:
    """Create a running record (FDS WP-1, WP-30). Returns its id."""
    cols = ["device_id", "status", "start_time", "start_date", "failure",
            "energy_armed", "water_armed"]
    vals: list[Any] = [device_id, STATUS_RUNNING, start_time, start_date,
                       int(failure), int(energy_armed), int(water_armed)]
    if energy_armed:
        cols.append("energy_kwh")
        vals.append(0.0)
    if water_armed:
        cols.append("water_l")
        vals.append(0.0)
    for name in START_FIELDS:
        cols.append(name)
        vals.append(fields.get(name))
    sql = f"INSERT INTO washes ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
    with closing(_connect(path)) as conn, conn:
        cur = conn.execute(sql, vals)
        return int(cur.lastrowid)


def get_running(path: str, device_id: str) -> dict[str, Any] | None:
    """Return the open record of a device, if any."""
    with closing(_connect(path)) as conn:
        row = conn.execute(
            "SELECT * FROM washes WHERE device_id = ? AND status = ? "
            "ORDER BY id DESC LIMIT 1",
            (device_id, STATUS_RUNNING),
        ).fetchone()
    return dict(row) if row else None


def set_consumption(path: str, wash_id: int, kind: str, value: float) -> None:
    """Store the latest valid consumption value and mark it armed (FDS WP-41/42)."""
    if kind == "energy":
        sql = "UPDATE washes SET energy_kwh = ?, energy_armed = 1 WHERE id = ?"
    elif kind == "water":
        sql = "UPDATE washes SET water_l = ?, water_armed = 1 WHERE id = ?"
    else:
        raise ValueError(kind)
    with closing(_connect(path)) as conn, conn:
        conn.execute(sql, (value, wash_id))


def set_failure(path: str, wash_id: int) -> None:
    with closing(_connect(path)) as conn, conn:
        conn.execute("UPDATE washes SET failure = 1 WHERE id = ?", (wash_id,))


def finish(
    path: str,
    wash_id: int,
    end_time: str,
    duration_s: int,
    fields: dict[str, Any],
) -> None:
    """Complete a running record as finished (FDS WP-31, §6)."""
    sets = ["status = ?", "end_time = ?", "duration_s = ?"]
    vals: list[Any] = [STATUS_FINISHED, end_time, duration_s]
    for name in END_FIELDS:
        sets.append(f"{name} = ?")
        vals.append(fields.get(name))
    vals.append(wash_id)
    with closing(_connect(path)) as conn, conn:
        conn.execute(
            f"UPDATE washes SET {', '.join(sets)} WHERE id = ? AND status = ?",
            (*vals, STATUS_RUNNING),
        )


def mark_incomplete(path: str, wash_id: int) -> None:
    """Close a running record without end data (FDS WP-52/53)."""
    with closing(_connect(path)) as conn, conn:
        conn.execute(
            "UPDATE washes SET status = ? WHERE id = ? AND status = ?",
            (STATUS_INCOMPLETE, wash_id, STATUS_RUNNING),
        )


def _totals(conn: sqlite3.Connection, device_id: str, prefix: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT COUNT(*) AS count, SUM(energy_kwh) AS energy_kwh, "
        "SUM(water_l) AS water_l, SUM(duration_s) AS duration_s "
        "FROM washes WHERE device_id = ? AND status = ? AND start_date LIKE ?",
        (device_id, STATUS_FINISHED, prefix + "%"),
    ).fetchone()
    return {
        "count": row["count"],
        "energy_kwh": row["energy_kwh"],
        "water_l": row["water_l"],
        "duration_s": row["duration_s"],
    }


def summary(path: str, device_id: str, today: str) -> dict[str, Any]:
    """Totals for today / month / year / previous year (FDS WP-60, WP-61).

    ``today`` is the local date as ``YYYY-MM-DD``.
    """
    year = today[:4]
    prev_year = str(int(year) - 1)
    with closing(_connect(path)) as conn:
        return {
            "today": _totals(conn, device_id, today),
            "month": _totals(conn, device_id, today[:7]),
            "year": _totals(conn, device_id, year),
            "previous_year": _totals(conn, device_id, prev_year),
        }


def record_count(path: str, device_id: str) -> int:
    """Number of records of a device in all states, running one included (FDS WP-85)."""
    with closing(_connect(path)) as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM washes WHERE device_id = ?", (device_id,)
        ).fetchone()[0])


def totals(path: str, device_id: str) -> dict[str, float]:
    """Energy and water of all records in all states, running one included (FDS WP-70)."""
    with closing(_connect(path)) as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(energy_kwh), 0) AS energy, COALESCE(SUM(water_l), 0) AS water "
            "FROM washes WHERE device_id = ?",
            (device_id,),
        ).fetchone()
    return {"energy": float(row["energy"]), "water": float(row["water"])}


def previous_consumption(path: str, device_id: str, wash_id: int, kind: str) -> float | None:
    """Energy/water of the record right before ``wash_id`` (FDS WP-72)."""
    with closing(_connect(path)) as conn:
        row = conn.execute(
            "SELECT energy_kwh AS energy, water_l AS water FROM washes "
            "WHERE device_id = ? AND id < ? ORDER BY id DESC LIMIT 1",
            (device_id, wash_id),
        ).fetchone()
    return row[kind] if row else None


def recent(path: str, device_id: str, limit: int) -> list[dict[str, Any]]:
    """Latest records of all states, newest first (FDS WP-65)."""
    with closing(_connect(path)) as conn:
        rows = conn.execute(
            f"SELECT {', '.join(PUBLIC_COLUMNS)} FROM washes WHERE device_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (device_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def by_program(path: str, device_id: str, year: str) -> list[dict[str, Any]]:
    """Per program in a year: count and averages (FDS WP-64)."""
    with closing(_connect(path)) as conn:
        rows = conn.execute(
            "SELECT program, COUNT(*) AS count, AVG(energy_kwh) AS avg_energy_kwh, "
            "AVG(water_l) AS avg_water_l, AVG(duration_s) AS avg_duration_s "
            "FROM washes WHERE device_id = ? AND status = ? AND start_date LIKE ? "
            "GROUP BY program ORDER BY count DESC, program",
            (device_id, STATUS_FINISHED, year + "%"),
        ).fetchall()
    return [dict(r) for r in rows]
