"""Tests for tracker.py and db.py (no Home Assistant needed).

Run: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "custom_components", "miele_wash_log"))

import db  # noqa: E402
import tracker as tr  # noqa: E402

TZ = timezone(timedelta(hours=1))
DEV = "dev1"


def t(hms: str, day: int = 4) -> datetime:
    h, m, s = (int(x) for x in hms.split(":"))
    return datetime(2026, 12, day, h, m, s, tzinfo=TZ)


START_SNAP = {
    "program": "cottons", "program_type": "normal_operation_mode",
    "target_temp_c": "40", "spin_speed_rpm": "1400",
    "planned_duration_min": "39", "planned_end": "2026-12-04T08:32:00+00:00",
    "device_start": "unknown", "start_delay_h": "unknown",
    "energy_forecast_pct": "unknown", "water_forecast_pct": "unknown",
    "smart_grid": "unknown", "remote_control": "off", "mobile_start": "off",
    "energy": "0", "water": "0", "failure": "off",
}
END_SNAP = {"device_elapsed_min": "unknown", "phase_end": "finished"}


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "w.db")
        db.init(self.path)
        self.trk = tr.WashTracker(self.path, DEV)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def status(self, s, when, snap=None):
        self.trk.on_status(s, when, snap or START_SNAP, END_SNAP)

    def rows(self):
        return list(reversed(db.recent(self.path, DEV, 100)))


class TestCycle(Base):
    def test_real_cycle_2026_12_04_with_start_jump(self):
        """Sequence measured on 2026-12-04 (PROJECT_IDEA.md)."""
        self.status("off", t("08:51:00"))          # startup resolution
        self.status("on", t("08:51:57"))
        # start jump: 0 -> previous end value -> 0, partly after begin
        self.trk.on_consumption("water", "0")
        self.status("in_use", t("08:52:58"), dict(START_SNAP, water="20.013", energy="0.1"))
        self.trk.on_consumption("water", "20.013")
        self.trk.on_consumption("energy", "0.1")
        self.trk.on_consumption("water", "0")
        self.trk.on_consumption("energy", "0")
        for v in ("3.1", "12.5", "23.646"):
            self.trk.on_consumption("water", v)
        self.trk.on_consumption("energy", "0.1")
        self.status("program_ended", t("09:33:23"))
        self.status("off", t("09:48:26"))

        rows = self.rows()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["status"], db.STATUS_FINISHED)
        self.assertAlmostEqual(r["water_l"], 23.646)
        self.assertAlmostEqual(r["energy_kwh"], 0.1)
        self.assertEqual(r["duration_s"], 40 * 60 + 25)
        self.assertEqual(r["program"], "cottons")
        self.assertEqual(r["target_temp_c"], 40.0)
        self.assertIsNone(r["device_start"])
        self.assertEqual(r["remote_control"], 0)
        self.assertEqual(r["phase_end"], "finished")
        self.assertEqual(r["status_after"], "program_ended")
        self.assertEqual(r["start_date"], "2026-12-04")

    def test_jump_before_zero_is_ignored_and_no_zero_gives_null(self):
        self.status("off", t("08:00:00"))
        self.status("in_use", t("08:01:00"), dict(START_SNAP, energy="0.4", water="50"))
        self.trk.on_consumption("water", "50")
        self.trk.on_consumption("energy", "0.4")
        self.status("program_ended", t("09:00:00"))
        r = self.rows()[0]
        self.assertIsNone(r["water_l"])
        self.assertIsNone(r["energy_kwh"])

    def test_zero_at_begin_arms(self):
        self.status("off", t("08:00:00"))
        self.status("in_use", t("08:01:00"))
        self.trk.on_consumption("water", "5")
        self.status("program_ended", t("08:30:00"))
        self.assertEqual(self.rows()[0]["water_l"], 5.0)

    def test_unknown_and_unavailable_are_no_transitions(self):
        self.status("off", t("08:00:00"))
        self.status("in_use", t("08:01:00"))
        self.status("unavailable", t("08:10:00"))
        self.status("in_use", t("08:11:00"))
        self.status("unknown", t("08:12:00"))
        self.status("program_ended", t("08:30:00"))
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["duration_s"], 29 * 60)

    def test_pause_splits_cycle_as_specified(self):
        """WP-31 without exception until O-2 is clarified."""
        self.status("off", t("08:00:00"))
        self.status("in_use", t("08:01:00"))
        self.status("pause", t("08:10:00"))
        self.status("in_use", t("08:11:00"))
        self.status("program_ended", t("08:30:00"))
        self.assertEqual(len(self.rows()), 2)

    def test_failure_during_run(self):
        self.status("off", t("08:00:00"))
        self.status("in_use", t("08:01:00"))
        self.trk.on_failure("on")
        self.trk.on_failure("off")
        self.status("program_ended", t("08:30:00"))
        self.assertEqual(self.rows()[0]["failure"], 1)

    def test_values_outside_run_ignored(self):
        self.status("off", t("08:00:00"))
        self.trk.on_consumption("water", "0")
        self.trk.on_failure("on")
        self.assertEqual(self.rows(), [])


class TestRestart(Base):
    def _start_running(self):
        self.status("off", t("08:00:00"))
        self.status("in_use", t("08:01:00"))
        self.trk.on_consumption("water", "7")

    def test_restart_while_running_continues(self):
        self._start_running()
        trk2 = tr.WashTracker(self.path, DEV)
        trk2.on_status("unavailable", t("08:20:00"), START_SNAP, END_SNAP)
        trk2.on_status("in_use", t("08:20:30"), START_SNAP, END_SNAP)
        trk2.on_consumption("water", "9")  # still armed from the DB
        trk2.on_status("program_ended", t("08:40:00"), START_SNAP, END_SNAP)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], db.STATUS_FINISHED)
        self.assertEqual(rows[0]["water_l"], 9.0)
        self.assertEqual(rows[0]["duration_s"], 39 * 60)

    def test_restart_after_cycle_ended_marks_incomplete(self):
        self._start_running()
        trk2 = tr.WashTracker(self.path, DEV)
        trk2.on_status("off", t("10:00:00"), START_SNAP, END_SNAP)
        r = self.rows()[0]
        self.assertEqual(r["status"], db.STATUS_INCOMPLETE)
        self.assertIsNone(r["end_time"])

    def test_startup_in_use_without_record_creates_nothing(self):
        self.status("in_use", t("08:00:00"))
        self.status("program_ended", t("08:30:00"))
        self.assertEqual(self.rows(), [])


class TestQueries(Base):
    def _cycle(self, day, month=12, year=2026, program="cottons", water="10",
               energy="0.5", minutes=30):
        start = datetime(year, month, day, 10, 0, 0, tzinfo=TZ)
        self.status("in_use", start, dict(START_SNAP, program=program))
        self.trk.on_consumption("water", water)
        self.trk.on_consumption("energy", energy)
        self.status("program_ended", start + timedelta(minutes=minutes))
        self.status("off", start + timedelta(minutes=minutes + 15))

    def test_summary_and_incomplete_excluded(self):
        self.status("off", t("07:00:00", day=1))
        self._cycle(4)
        self._cycle(4, program="delicates", water="20", energy="0.3", minutes=60)
        self._cycle(2)
        self._cycle(10, month=11)
        self._cycle(5, month=6, year=2025)
        # incomplete one today
        self.status("in_use", t("15:00:00"))
        tr.WashTracker(self.path, DEV).on_status("off", t("16:00:00"), START_SNAP, END_SNAP)

        s = db.summary(self.path, DEV, "2026-12-04")
        self.assertEqual(s["today"]["count"], 2)
        self.assertAlmostEqual(s["today"]["water_l"], 30)
        self.assertAlmostEqual(s["today"]["energy_kwh"], 0.8)
        self.assertEqual(s["today"]["duration_s"], 90 * 60)
        self.assertEqual(s["month"]["count"], 3)
        self.assertEqual(s["year"]["count"], 4)
        self.assertEqual(s["previous_year"]["count"], 1)

        progs = db.by_program(self.path, DEV, "2026")
        self.assertEqual(progs[0]["program"], "cottons")
        self.assertEqual(progs[0]["count"], 3)
        self.assertEqual(len(self.rows()), 6)
        self.assertEqual(db.recent(self.path, DEV, 1)[0]["status"], db.STATUS_INCOMPLETE)
        # WP-85: running number counts all records of the device, incomplete included
        self.assertEqual(db.record_count(self.path, DEV), 6)

    def test_other_device_separate(self):
        self.status("off", t("07:00:00"))
        self._cycle(4)
        self.assertEqual(db.summary(self.path, "other", "2026-12-04")["today"]["count"], 0)
        self.assertEqual(db.record_count(self.path, "other"), 0)
        self.status("in_use", t("18:00:00"))
        self.assertEqual(db.record_count(self.path, DEV), 2)  # running one included


class TestTotals(Base):
    """Live totals for the energy dashboard (WP-70..72)."""

    def _run(self, day, values):
        """One cycle with the sensor at 0 on begin; returns the totals seen."""
        self.status("in_use", t("08:16:21", day=day))
        seen = [self.trk.totals()["water"]]
        for v in values:
            self.trk.on_consumption("water", v)
            seen.append(self.trk.totals()["water"])
        self.status("program_ended", t("09:00:00", day=day))
        seen.append(self.trk.totals()["water"])
        return seen

    def test_start_jump_after_begin_is_not_published(self):
        """Measured 2026-12-14: 0 -> 23.646 (previous end value) -> 0."""
        self.status("off", t("07:00:00"))
        self.assertEqual(self.trk.totals()["water"], 0)
        self._run(4, ["1.019", "23.646"])
        seen = self._run(14, ["23.646", "0", "1.019", "23.353"])
        self.assertEqual(seen, [23.646, 23.646, 23.646, 24.665, 46.999, 46.999])

    def test_same_end_value_as_previous_cycle_counts(self):
        self.status("off", t("07:00:00"))
        self._run(4, ["10"])
        self.assertEqual(self._run(5, ["4", "10"]), [10, 14, 20, 20])
        # reported in a single step: held while running, counted at the end
        self.assertEqual(self._run(6, ["10"]), [20, 20, 30])

    def test_energy_start_jump(self):
        self.status("off", t("07:00:00"))
        self.status("in_use", t("08:00:00"))
        self.trk.on_consumption("energy", "0.808")
        self.status("program_ended", t("09:00:00"))
        self.status("in_use", t("10:00:00"))
        seen = []
        for v in ("0.808", "0", "0.001", "0.5"):
            self.trk.on_consumption("energy", v)
            seen.append(self.trk.totals()["energy"])
        self.assertEqual(seen, [0.808, 0.808, 0.809, 1.308])
        self.assertEqual(self.trk.totals()["water"], 0)

    def test_incomplete_counts_and_restart_keeps_total(self):
        self.status("off", t("07:00:00"))
        self.status("in_use", t("08:00:00"))
        self.trk.on_consumption("water", "7")
        trk2 = tr.WashTracker(self.path, DEV)
        self.assertEqual(trk2.totals()["water"], 7)
        trk2.on_status("off", t("10:00:00"), START_SNAP, END_SNAP)
        self.assertEqual(trk2.totals()["water"], 7)
        self.assertEqual(tr.WashTracker(self.path, "other").totals()["water"], 0)


class TestConvert(unittest.TestCase):
    def test_convert(self):
        self.assertIsNone(tr.convert("target_temp_c", "unavailable"))
        self.assertEqual(tr.convert("spin_speed_rpm", "1400"), 1400.0)
        self.assertIsNone(tr.convert("spin_speed_rpm", "abc"))
        self.assertEqual(tr.convert("smart_grid", "on"), 1)
        self.assertEqual(tr.convert("program", "cottons"), "cottons")


if __name__ == "__main__":
    unittest.main()
