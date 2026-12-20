import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from service_analytics import InputError, ROOT, Ticket, metrics, read_csv, report, timestamp, trend

AS_OF = timestamp("2026-12-18T12:00:00Z")


class MetricTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tickets = read_csv(ROOT/"data"/"tickets.csv")
        cls.data = report(cls.tickets, AS_OF, 4)

    def test_exact_counts(self):
        m = self.data["overall"]
        self.assertEqual(self.data["source_rows"], 10)
        self.assertEqual(self.data["excluded_future_openings"], 1)
        self.assertEqual((m["tickets_opened"], m["resolved"], m["backlog"]), (9, 5, 4))

    def test_ground_truth_sla(self):
        m = self.data["overall"]
        self.assertEqual((m["sla_met"], m["sla_breached_closed"], m["sla_breached_open"], m["sla_pending"]), (3, 2, 2, 2))
        self.assertEqual(m["sla_breached_total"], 4)
        self.assertEqual(m["sla_assessed"], 7)
        self.assertEqual(m["breach_rate_pct"], 57.14)
        self.assertEqual(m["resolution_met_rate_pct"], 60)

    def test_ground_truth_mttr(self):
        m = self.data["overall"]
        self.assertEqual(m["mttr_hours"], 11.0)
        self.assertEqual(m["median_resolution_hours"], 6.0)
        self.assertEqual(m["oldest_backlog_age_hours"], 74)

    def test_queue_priority(self):
        groups = self.data["by_queue"]
        self.assertEqual(groups["Hardware"]["sla_breached_open"], 1)
        self.assertEqual(groups["Network"]["backlog"], 1)
        self.assertEqual(self.data["by_priority"]["P2"]["backlog"], 3)
        self.assertEqual(sum(g["backlog"] for g in groups.values()), 4)

    def test_trend_ground_truth(self):
        self.assertEqual([(row["opened"], row["resolved"], row["backlog_end"])
                          for row in self.data["daily_utc"]], [(1, 0, 1), (1, 0, 2), (3, 3, 2), (4, 2, 4)])
        self.assertTrue(self.data["daily_utc"][-1]["partial_day"])

    def test_trend_initial_backlog(self):
        self.assertEqual(trend(self.tickets, AS_OF, 1)[0]["backlog_end"], 4)

    def test_exact_deadline_open_is_pending_and_closed_is_met(self):
        a = Ticket("A", "P1", "Network", timestamp("2026-12-18T08:00:00Z"), None)
        b = Ticket("B", "P1", "Network", a.opened, AS_OF)
        m = metrics([a, b], AS_OF)
        self.assertEqual((m["sla_pending"], m["sla_met"], m["sla_breached_total"]), (1, 1, 0))

    def test_future_resolution_is_open(self):
        t = next(t for t in self.tickets if t.ticket_id == "T-010")
        self.assertEqual(metrics([t], AS_OF)["backlog"], 1)

    def test_empty_metrics(self):
        m = metrics([], AS_OF)
        self.assertIsNone(m["mttr_hours"])
        self.assertIsNone(m["breach_rate_pct"])
        self.assertEqual(m["backlog"], 0)

    def test_timezone_normalization_and_day_boundary(self):
        self.assertEqual(timestamp("2026-12-18T09:00:00-03:00"), AS_OF)
        opened = timestamp("2026-12-17T22:00:00-03:00")
        ticket = Ticket("A", "P2", "Network", opened, None)
        rows = trend([ticket], AS_OF, 2)
        self.assertEqual([r["opened"] for r in rows], [0, 1])


class ValidationTests(unittest.TestCase):
    def make_csv(self, content):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        file = Path(tmp.name)/"test.csv"
        file.write_text(content, encoding="utf-8")
        return file

    def test_naive_time_rejected(self):
        with self.assertRaisesRegex(InputError, "time-zone"):
            timestamp("2026-12-18T12:00:00")

    def test_invalid_offset_rejected(self):
        # fromisoformat pode normalizar +00:60 para +01:00.
        for bad in ("2026-12-18T12:00:00+00:60", "2026-12-18T12:00:00-02:99"):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                timestamp(bad)

    def test_invalid_priority(self):
        p = self.make_csv("ticket_id,priority,queue,opened_at,resolved_at\nA,P0,Net,2026-12-18T12:00:00Z,\n")
        with self.assertRaisesRegex(InputError, "line 2.*priority"):
            read_csv(p)

    def test_negative_duration_rejected(self):
        p = self.make_csv("ticket_id,priority,queue,opened_at,resolved_at\nA,P1,Net,2026-12-18T12:00:00Z,2026-12-18T11:00:00Z\n")
        with self.assertRaisesRegex(InputError, "precedes"):
            read_csv(p)

    def test_duplicate_rejected(self):
        p = self.make_csv("ticket_id,priority,queue,opened_at,resolved_at\nA,P1,Net,2026-12-18T12:00:00Z,\nA,P2,Net,2026-12-18T12:00:00Z,\n")
        with self.assertRaisesRegex(InputError, "line 3.*duplicate"):
            read_csv(p)

    def test_bad_header(self):
        p = self.make_csv("id,priority,queue,opened_at,resolved_at\n")
        with self.assertRaisesRegex(InputError, "exactly"):
            read_csv(p)

    def test_missing_column_field(self):
        p = self.make_csv("ticket_id,priority,queue,opened_at,resolved_at\nA,P1,Net,2026-12-18T12:00:00Z\n")
        with self.assertRaisesRegex(InputError, "columns"):
            read_csv(p)

    def test_cli_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, trends = Path(tmp)/"result.json", Path(tmp)/"trend.csv"
            r = subprocess.run([sys.executable, str(ROOT/"service_analytics.py"), "--as-of", AS_OF.isoformat(),
                                "--trend-days", "4", "--format", "json", "--export-json", str(out),
                                "--export-trends", str(trends)], capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(r.stdout), json.loads(out.read_text()))
            with trends.open(newline="") as f:
                self.assertEqual(list(csv.DictReader(f))[-1]["backlog_end"], "4")

    def test_cli_rejects_input_overwrite(self):
        p = self.make_csv("ticket_id,priority,queue,opened_at,resolved_at\n")
        initial = p.read_text()
        r = subprocess.run([sys.executable, str(ROOT/"service_analytics.py"), "--input", str(p),
                            "--export-json", str(p)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(p.read_text(), initial)

    def test_cli_rejects_hardlink_to_input_and_between_outputs(self):
        p = self.make_csv("ticket_id,priority,queue,opened_at,resolved_at\n")
        initial = p.read_bytes()
        alias = p.with_name("alias.json")
        try:
            os.link(p, alias)
        except OSError as exc:
            self.skipTest(f"Filesystem does not support hardlinks: {exc}")
        cmd = [sys.executable, str(ROOT/"service_analytics.py"), "--input", str(p)]
        proc = subprocess.run(cmd + ["--export-json", str(alias)], capture_output=True, text=True)
        self.assertEqual((proc.returncode, p.read_bytes()), (2, initial))
        out = p.with_name("result.json")
        out.write_text("prior report")
        duplicate = out.with_name("trend.csv")
        os.link(out, duplicate)
        proc = subprocess.run(cmd + ["--export-json", str(out), "--export-trends", str(duplicate)], capture_output=True, text=True)
        self.assertEqual((proc.returncode, out.read_text()), (2, "prior report"))

    def test_invalid_trend_days(self):
        with self.assertRaises(InputError):
            trend([], AS_OF, 0)


if __name__ == "__main__":
    unittest.main()
