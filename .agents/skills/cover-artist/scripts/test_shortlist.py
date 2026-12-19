import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image


class ShortlistTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.prefer = self.root / "priority"
        self.prefer.mkdir()
        self.image = self.prefer / "frame.png"
        image = Image.new("RGB", (320, 180), "white")
        image.paste("black", (0, 0, 160, 180))
        image.save(self.image)
        image.resize((640, 360)).save(self.root / "copy.jpg")
        self.other = self.root / "another.png"
        image.transpose(Image.Transpose.ROTATE_180).save(self.other)
        self.output = self.root / "selection.json"

    def run_cli(self, count):
        return subprocess.run([
            sys.executable, "-X", "utf8", Path(__file__).with_name("shortlist.py"),
            self.root, self.output, "--count", str(count), "--prefer", self.prefer,
        ], capture_output=True, text=True, encoding="utf-8")

    def test_dedup_and_priority(self):
        result = self.run_cli(2)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(self.output.read_bytes())
        self.assertEqual(data["candidates"], 3)
        self.assertEqual(list(map(Path, data["selected"])), [self.image.resolve(), self.other.resolve()])

    def test_shortfall_and_overwrite_protection(self):
        self.assertIn("Shortfall", self.run_cli(3).stderr)
        original = self.output.read_bytes()
        self.assertEqual(len(json.loads(original)["selected"]), 2)
        self.assertNotEqual(self.run_cli(1).returncode, 0)
        self.assertEqual(self.output.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
