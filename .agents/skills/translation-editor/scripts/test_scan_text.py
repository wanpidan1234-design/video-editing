"""Exercise the text candidate CLI on a synthetic portrait clip."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import cv2
import numpy as np


SCRIPT = Path(__file__).with_name("scan_text.py")


@unittest.skipUnless(shutil.which("ffmpeg"), "Requires FFmpeg")
class ScanTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.video = cls.root / "portrait.mp4"
        # Black at 0-1 s, then a fixed heading and two consecutive captions.
        frames = []
        for line in ("", "SAMPLE TEXT", "HELLO WORLD"):
            frame = np.zeros((720, 404), np.uint8)
            if line:
                cv2.putText(frame, "PILOT", (35, 560), cv2.FONT_HERSHEY_SIMPLEX, 1, 255, 2)
            cv2.putText(frame, line, (35, 620), cv2.FONT_HERSHEY_SIMPLEX, 1, 255, 2)
            frames.append(frame.tobytes() * 12)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo",
                        "-pix_fmt", "gray", "-s", "404x720", "-r", "12", "-i", "-",
                        "-c:v", "mpeg4", str(cls.video)], input=b"".join(frames), check=True)

    def cli(self, output, *args):
        return subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT),
                               str(self.video), str(output), *args],
                              capture_output=True, encoding="utf-8")

    def test_time_layout_and_srt(self):
        srt = self.root / "sample.srt"
        srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nTest\n", encoding="utf-8-sig")
        result = self.root / "folder" / "with.json"
        run = self.cli(result, "--srt", str(srt))
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(result.read_text(encoding="utf-8"))
        self.assertIn("非 OCR", report["notice"])
        self.assertEqual(report["canvas"], [1280, 720])
        heading, first, second = sorted(report["candidates"],
                                        key=lambda item: (item["start"], item["bbox"][3]))
        self.assertEqual([heading["start"], heading["end"]], [1, 3])
        self.assertTrue(550 <= heading["bbox"][3] <= 565)
        self.assertEqual([first["start"], first["end"], second["start"], second["end"]],
                         [1, 2, 2, 3])
        self.assertIs(first["srt_overlap"], True)
        self.assertIs(second["srt_overlap"], False)
        for item in (first, second):
            self.assertLess(item["start"], item["screenshot"])
            self.assertLess(item["screenshot"], item["end"])
            x1, y1, x2, y2 = item["bbox"]
            self.assertTrue(438 <= x1 < x2 <= 842)
            self.assertTrue(585 <= y1 < y2 <= 630)

    def test_no_srt_and_no_overwrite(self):
        result = self.root / "without.json"
        run = self.cli(result)
        self.assertEqual(run.returncode, 0, run.stderr)
        original = result.read_bytes()
        self.assertIsNone(json.loads(original)["candidates"][0]["srt_overlap"])
        self.assertNotEqual(self.cli(result).returncode, 0)
        self.assertEqual(result.read_bytes(), original)

    def test_invalid_srt_does_not_leave_a_report(self):
        bad = self.root / "bad.srt"
        bad.write_text("1\ninvalid\nTest\n", encoding="utf-8")
        result = self.root / "bad.json"
        self.assertNotEqual(self.cli(result, "--srt", str(bad)).returncode, 0)
        self.assertFalse(result.exists())

    def test_decode_error_does_not_leave_a_report(self):
        self.video = self.root / "missing.mp4"
        result = self.root / "missing.json"
        self.assertNotEqual(self.cli(result).returncode, 0)
        self.assertFalse(result.exists())


if __name__ == "__main__":
    unittest.main()
