"""Run with python -X utf8 test_covers.py."""

import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


@unittest.skipUnless(shutil.which("ffmpeg"), "requires ffmpeg")
class CoverTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.source = self.out / "source clip.mkv"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            "color=red:s=320x180:r=2:d=1,drawbox=x=160:w=160:h=180:c=blue:t=fill",
            "-c:v", "ffv1", self.source,
        ], check=True)

    def run_cli(self, *options, success=True):
        result = subprocess.run([
            sys.executable, "-X", "utf8", Path(__file__).with_name("covers.py"),
            self.source, self.out, *options,
        ], capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)

    def pixels(self, name, width, height):
        ppm = subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", self.out / name, "-c:v", "ppm",
            "-pix_fmt", "rgb24", "-f", "image2pipe", "-",
        ])
        header = f"P6\n{width} {height}\n255\n".encode()
        self.assertTrue(ppm.startswith(header))
        return ppm[len(header):]

    def test_independent_crops_and_preview(self):
        self.run_cli("--at", "0.5", "--zoom", "2", "--center", "0", "0.5",
                     "--center-4x3", "1", "0.5")
        self.pixels("source-frame.png", 320, 180)
        self.assertGreater(min(self.pixels("cover-16x9.jpg", 1280, 720)[::3]), 230)
        self.assertGreater(min(self.pixels("cover-4x3.jpg", 1200, 900)[2::3]), 230)
        self.pixels("preview.jpg", 880, 400)

    def test_single_jpeg(self):
        image = self.out / "still.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-i", self.source,
                        "-frames:v", "1", "-update", "1", image], check=True)
        self.source = image
        self.run_cli("--at", "0")
        self.pixels("source-frame.png", 320, 180)
        self.pixels("cover-4x3.jpg", 1200, 900)

    def test_candidates_and_existing_output(self):
        self.run_cli("--candidates", "0", "0.5")
        self.pixels("candidates.jpg", 652, 188)
        cover = self.out / "cover-4x3.jpg"
        cover.write_bytes(b"keep")
        self.run_cli("--at", "0", success=False)
        self.assertEqual(cover.read_bytes(), b"keep")
        self.assertFalse((self.out / "source-frame.png").exists())

    def test_invalid_input_leaves_no_exports(self):
        for options in [("--at", "10"), ("--at", "nan"), ("--at", "0", "--zoom", "0"),
                        ("--at", "0", "--center", "0", "1.1"), ("--candidates", "0", "10")]:
            self.run_cli(*options, success=False)
            self.assertEqual(list(self.out.iterdir()), [self.source])


if __name__ == "__main__":
    unittest.main()
