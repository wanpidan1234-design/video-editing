import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import operations


START = "2000-01-01T18:00:00+08:00"
END = "2000-01-02T18:00:00+08:00"
REPORT = ("report", "--end", END, "--expired")
BV = "BV0000000000"


class BriefTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.log = self.work / "interview-scan-log.jsonl"

    def cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(operations, "WORK", self.work), patch.object(operations.history, "LIBRARY", self.work), \
                patch("sys.argv", ["operations.py", *args]), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(operations.main(), status, err.getvalue() or out.getvalue())
        return err.getvalue() if status == 2 else json.loads(out.getvalue())

    def test_scan_preserves_pending_and_validation(self):
        records = self.work / "records"
        records.mkdir()
        record = dict(id="sample", date="2000-01-01", status="制作中", source="https://example.org",
                      guest="a", event="b", kind="c", quality="d", rights="e", memo="f")
        (records / "sample.json").write_text(json.dumps(record), encoding="utf-8")
        cursors = dict(latest=dict(last_success=START, queued=["a", "b"]), historical={},
                       feed_snapshot="work/previous/feeds.json")
        (self.work / "interview-scan-cursors.json").write_text(json.dumps(cursors), encoding="utf-8")
        full = self.cli("scan")["result"]
        self.assertNotIn("cursors", full)
        self.assertIn("recent_bvs", full["selection"])
        brief = self.cli("scan", "--brief")["result"]
        self.assertEqual(brief["pending"], [["sample", "制作中", None]])
        self.assertEqual(brief["feed_snapshot"], "work/previous/feeds.json")
        self.assertEqual(brief["cursors"]["latest"], dict(last_success=START, queued_count=2))
        self.assertIsNone(brief["cursors"]["historical"]["queued_count"])
        for k in ("recent_bvs", "older_bvs"):
            full["selection"].pop(k)
        self.assertEqual(brief["selection"], full["selection"])
        self.log.write_text(json.dumps(dict(time=START)), encoding="utf-8")
        args = ("scan", "--since", START)
        full = self.cli(*args, status=1)
        brief = self.cli(*args, "--brief", status=1)
        for k in ("errors", "warnings"):
            self.assertEqual(full[k], brief[k])

    def test_report_rounds_only_at_preparation(self):
        rows = [dict(time=START, latest=["one", "two"], historical="a" * 300, candidate_ids=["abc"]),
                dict(time=START, event="published", published=[BV]), dict(time=END, latest="excluded")]
        self.log.write_text("\n" + "\n".join(map(json.dumps, rows)), encoding="utf-8")
        full = self.cli(*REPORT)["result"]
        self.assertNotIn("rounds", full)
        brief = self.cli(*REPORT, "--brief")["result"]
        for k in ("window", "suggested_lines", "published", "updated"):
            self.assertEqual(brief[k], full[k])
        first, second = brief["rounds"]
        self.assertEqual(first["line"], 2)
        self.assertEqual(first["candidate_ids"], ["abc"])
        self.assertIn("two", first["latest"])
        self.assertTrue(first["historical"].endswith("…"))
        self.assertEqual(second["published"], [BV])
        text = self.work / "draft.txt"
        text.write_text("\n".join(brief["suggested_lines"]), encoding="utf-8")
        self.assertNotIn("rounds", self.cli(*REPORT, "--brief", "--text", str(text))["result"])
        failed = self.cli(*REPORT, "--brief", "--sent", "1", status=1)
        self.assertNotIn("rounds", failed["result"])
        self.assertEqual(failed["errors"][0][0], "report.receipt")

    def test_invalid_log_still_fails(self):
        self.log.write_text("{", encoding="utf-8")
        self.assertEqual(self.cli(*REPORT, status=2), self.cli(*REPORT, "--brief", status=2))

    def test_configured_scheduled_commands_and_full_override(self):
        (self.work / "qa-settings.json").write_text('{"brief_operations":true}', encoding="utf-8")
        self.log.write_text(json.dumps(dict(time=START, latest="a", historical="b")), encoding="utf-8")
        for args, field in ((("scan",), "cursors"), (REPORT, "rounds")):
            self.assertEqual(self.cli(*args), self.cli(*args, "--brief"))
            self.assertIn(field, self.cli(*args)["result"])
            full = self.cli(*args, "--full")["result"]
            self.assertNotIn(field, full)
            self.assertIn("recent_bvs", full["selection"])
