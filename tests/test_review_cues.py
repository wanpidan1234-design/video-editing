import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class ReviewCuesTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.current = Path(folder.name) / "new.srt"
        self.old = Path(folder.name) / "old.srt"
        self.srt = "".join(f"{i}\n00:00:{i:02d},000 --> 00:00:{i:02d},800\n第{i}句\nLine {i}\n\n"
                           for i in range(1, 12))
        self.old.write_text(self.srt, encoding="utf-8-sig")
        self.current.write_text(self.srt, encoding="utf-8")

    def run_review(self, *args, valid=True):
        script = Path(__file__).resolve().parents[1] / "scripts/review_cues.py"
        run = subprocess.run([sys.executable, "-X", "utf8", str(script), self.current, *args],
                             capture_output=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0 if valid else 2, run.stderr)
        if valid:
            return json.loads(run.stdout)
        self.assertFalse(run.stdout)

    def test_paginated_full_review(self):
        coverage = []
        for page in range(1, 4):
            part = self.run_review("--size", "4", "--page", str(page))
            self.assertEqual(part["pages"], 3)
            coverage.extend(part["focus"])
            if page == 2:
                self.assertEqual(list(part["lines"]), list(map(str, range(3, 11))))
                self.assertEqual(part["lines"]["5"], [5000, 5800, "第5句", "Line 5"])
        self.assertEqual(coverage, list(range(1, 12)))
        self.run_review("--size", "4", "--page", "4", valid=False)

    def test_revision_keeps_context_and_term_matches(self):
        self.current.write_text(self.srt.replace("第2句", "第二句").replace("Line 3", "Line\n3")
                                .replace("Line 11", "MODEL"), encoding="utf-8")
        delta = self.run_review("--against", self.old, "--term", "line 9")
        self.assertEqual(delta["focus"], [2, 3, 9, 11])
        self.assertEqual(list(delta["previous"]), ["2", "3", "11"])
        self.assertEqual(delta["previous"]["2"], ["第2句", "Line 2"])
        self.assertEqual(list(delta["lines"]), list(map(str, [1, 2, 3, 4, 5, 7, 8, 9, 10, 11])))

    def test_retiming_or_resegmentation_requires_full_review(self):
        for text in (self.srt.replace("02,800", "02,799"), self.srt.split("\n\n11\n")[0]):
            self.current.write_text(text, encoding="utf-8")
            result = self.run_review("--against", self.old, "--term", "absent")
            self.assertEqual(result["mode"], "full")
            self.assertIn("reason", result)
            self.assertEqual(result["focus"], list(range(1, result["total"] + 1)))

    def test_term_across_a_display_line_break(self):
        text = self.srt.replace("第5句", "人工\n智能").replace("Line 8", "Neural\nnetwork")
        for path in (self.current, self.old):
            path.write_text(text, encoding="utf-8")
        result = self.run_review("--against", self.old, "--term", "人工智能", "--term", "neural network")
        self.assertEqual(result["focus"], [5, 8])
        self.assertEqual(result["previous"], {})

    def test_unchanged_and_broken_are_distinct(self):
        delta = self.run_review("--against", self.old)
        self.assertEqual(delta["focus"], [])
        self.assertEqual(delta["lines"], {})
        self.run_review("--against", self.current, valid=False)
        for data in ("", self.srt.replace("01,800", "02,100"), self.srt.replace("第1句\n", "")):
            self.current.write_text(data, encoding="utf-8")
            self.run_review("--against", self.old, valid=False)
