"""Wash cycle detection (FDS §4, §5.2, §6).

Pure Python, no Home Assistant imports. Home Assistant feeds it raw state
strings; all methods do blocking SQLite I/O and must run in the executor.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

try:
    from . import db
except ImportError:  # standalone tests
    import db  # type: ignore[no-redef]

_LOGGER = logging.getLogger(__name__)

IN_USE = "in_use"
# States that carry no information about the appliance (FDS WP-35).
INVALID_STATES = frozenset({None, "", "unknown", "unavailable"})

# Field -> converter for the raw Home Assistant state string.
_FLOAT_FIELDS = {
    "target_temp_c",
    "spin_speed_rpm",
    "planned_duration_min",
    "start_delay_h",
    "energy_forecast_pct",
    "water_forecast_pct",
    "device_elapsed_min",
}
_BOOL_FIELDS = {"smart_grid", "remote_control", "mobile_start"}


def to_float(raw: Any) -> float | None:
    """Parse a numeric state; invalid -> None (FDS WP-20)."""
    if raw in INVALID_STATES:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def convert(field: str, raw: Any) -> Any:
    """Convert a raw state string for storage (FDS WP-20, WP-21)."""
    if raw in INVALID_STATES:
        return None
    if field in _FLOAT_FIELDS:
        return to_float(raw)
    if field in _BOOL_FIELDS:
        if raw == "on":
            return 1
        if raw == "off":
            return 0
        return None
    return str(raw)


class WashTracker:
    """State machine for one appliance."""

    def __init__(self, db_path: str, device_id: str) -> None:
        self._db = db_path
        self._device_id = device_id
        self._last_status: str | None = None
        self._resolved_startup = False
        self._running: dict[str, Any] | None = None
        # Value of the running cycle kept out of the totals, per kind (WP-72).
        self._held: dict[str, float] = {}

    def totals(self) -> dict[str, float]:
        """Running totals for the energy dashboard (FDS WP-70..72)."""
        return {
            kind: round(total - self._held.get(kind, 0.0), 3)
            for kind, total in db.totals(self._db, self._device_id).items()
        }

    @property
    def running_id(self) -> int | None:
        return self._running["id"] if self._running else None

    def on_status(
        self,
        status: str | None,
        when: datetime,
        start_snapshot: dict[str, Any],
        end_snapshot: dict[str, Any],
    ) -> None:
        """Handle a (possibly unchanged) status of the appliance.

        ``when`` is the local, timezone-aware time of the state change.
        ``start_snapshot`` holds the raw states of START_FIELDS plus
        ``energy``, ``water`` and ``failure``; ``end_snapshot`` the raw
        states of END_FIELDS (``status_after`` is filled in here).
        """
        if status in INVALID_STATES:
            return  # WP-35: unknown/unavailable is not a transition

        if not self._resolved_startup:
            self._resolve_startup(status)
            self._last_status = status
            return

        prev = self._last_status
        self._last_status = status
        if prev == status:
            return
        if status == IN_USE and prev != IN_USE:
            self._begin(when, start_snapshot)
        elif prev == IN_USE and status != IN_USE:
            self._end(when, status, end_snapshot)

    def _resolve_startup(self, status: str) -> None:
        """First valid status after (re)start (FDS §6, WP-52)."""
        self._resolved_startup = True
        open_rec = db.get_running(self._db, self._device_id)
        if open_rec is None:
            # A cycle already in progress without a record is not logged (WP-36).
            return
        if status == IN_USE:
            self._running = open_rec
            _LOGGER.info("Continuing wash %s after restart", open_rec["id"])
        else:
            db.mark_incomplete(self._db, open_rec["id"])
            _LOGGER.info("Wash %s marked incomplete (ended while not tracked)",
                         open_rec["id"])

    def _begin(self, when: datetime, snap: dict[str, Any]) -> None:
        if self._running is not None:
            return  # WP-34
        open_rec = db.get_running(self._db, self._device_id)
        if open_rec is not None:
            self._running = open_rec  # WP-34
            return
        fields = {f: convert(f, snap.get(f)) for f in db.START_FIELDS}
        energy = to_float(snap.get("energy"))
        water = to_float(snap.get("water"))
        wash_id = db.insert_start(
            self._db,
            self._device_id,
            when.isoformat(),
            when.date().isoformat(),
            fields,
            failure=snap.get("failure") == "on",
            energy_armed=energy == 0,
            water_armed=water == 0,
        )
        self._running = db.get_running(self._db, self._device_id)
        _LOGGER.info("Wash %s started", wash_id)

    def _end(self, when: datetime, status_after: str, snap: dict[str, Any]) -> None:
        if self._running is None:
            return
        rec = self._running
        self._running = None
        self._held.clear()
        start = datetime.fromisoformat(rec["start_time"])
        fields = {f: convert(f, snap.get(f)) for f in db.END_FIELDS}
        fields["status_after"] = status_after
        duration = int(round((when - start).total_seconds()))
        db.finish(self._db, rec["id"], when.isoformat(), duration, fields)
        _LOGGER.info("Wash %s finished (%s s)", rec["id"], duration)

    def on_consumption(self, kind: str, raw: Any) -> None:
        """Energy/water value changed (FDS WP-41, WP-42).

        A value counts only after the sensor has shown 0 during the cycle,
        so the previous cycle's value reappearing at the start is ignored.
        """
        if self._running is None:
            return
        value = to_float(raw)
        if value is None:
            return
        armed_key = f"{kind}_armed"
        if value == 0:
            self._running[armed_key] = 1
        elif not self._running.get(armed_key):
            return
        self._hold_start_jump(kind, value)
        db.set_consumption(self._db, self._running["id"], kind, value)

    def _hold_start_jump(self, kind: str, value: float) -> None:
        """Keep the start jump out of the totals (FDS WP-72).

        At the start a sensor may go 0 -> end value of the previous cycle
        -> 0. The record itself is right in the end, but the totals are
        published live. So the first value after 0 is held back if it equals
        the previous cycle's end value, until the next value or the end.
        """
        assert self._running is not None
        column = {"energy": "energy_kwh", "water": "water_l"}[kind]
        is_jump = (
            value > 0
            and not self._running.get(column)
            and value == db.previous_consumption(
                self._db, self._device_id, self._running["id"], kind
            )
        )
        self._held[kind] = value if is_jump else 0.0
        self._running[column] = 0.0 if is_jump else value

    def on_failure(self, raw: Any) -> None:
        """Problem sensor changed: remember a failure during the cycle."""
        if self._running is not None and raw == "on" and not self._running.get("failure"):
            self._running["failure"] = 1
            db.set_failure(self._db, self._running["id"])
