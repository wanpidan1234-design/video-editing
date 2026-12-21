import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from subtitles import available_width, english_advance, fit_english, write_subtitles


class EnglishFitTests(unittest.TestCase):
    def test_short_cue_keeps_original_size(self):
        self.assertEqual(fit_english("Yes, of course?", 1280, 26), ("Yes, of course?", 26))

    def test_narrow_and_wide_glyphs_are_distinguished(self):
        narrow = "i" * 100
        wide = "W" * 100
        self.assertEqual(fit_english(narrow, 1280, 26), (narrow, 26))
        self.assertGreater(english_advance(wide), english_advance(narrow) * 2)
        with self.assertRaisesRegex(ValueError, "split the editable cue"):
            fit_english(wide, 1280, 26)

    def test_slightly_long_english_is_shrunk_without_wrapping(self):
        text = ("A useful method for solving a hard problem " * 3).strip()
        width = round(english_advance(text) * 24.5) + 68
        self.assertEqual(fit_english(text, width, 26), (text, 24))

    def test_longer_text_gets_two_lines_at_largest_readable_size(self):
        text = ("A useful method for solving a hard problem " * 4).strip()
        width = round(english_advance(text) * 13) + 70
        result, size = fit_english(text, width, 26)
        self.assertEqual(size, 26)
        self.assertEqual(len(result.splitlines()), 2)
        self.assertEqual(result.replace("\n", " "), text)
        self.assertTrue(all(english_advance(line) * size <= available_width(width)
                            for line in result.splitlines()))

    def test_too_long_even_for_two_lines_provides_retiming_hint(self):
        with self.assertRaisesRegex(ValueError, "source caption and rerun prepare"):
            fit_english("This cannot be read " * 100, 1280, 26)

    def test_manual_break_is_preserved_even_when_one_line_fits(self):
        self.assertEqual(fit_english("U.S. and Dr. Lee\nAt 3:14 a.m.", 1280, 26),
                         ("U.S. and Dr. Lee\nAt 3:14 a.m.", 26))

    def test_legacy_explicit_size_below_readable_target_is_respected(self):
        self.assertEqual(fit_english("A short example", 1280, 20), ("A short example", 20))

    def test_optional_pillow_fallback(self):
        with patch("subtitles._font", return_value=None):
            self.test_short_cue_keeps_original_size()
            self.test_narrow_and_wide_glyphs_are_distinguished()
            self.test_slightly_long_english_is_shrunk_without_wrapping()
            self.test_longer_text_gets_two_lines_at_largest_readable_size()
            self.test_too_long_even_for_two_lines_provides_retiming_hint()
            self.test_manual_break_is_preserved_even_when_one_line_fits()

    def test_srt_and_ass_keep_chinese_timing_and_all_english_words(self):
        args = SimpleNamespace(color="#FFFFFF", zh_size=35, en_size=26, margin=36)
        text = ("A useful method for solving a hard problem " * 4).strip()
        width = round(english_advance(text) * 13) + 70
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_subtitles(out, [(1000, 3400, "保持中文。", text)], width, args, margins=[100])
            srt = (out / "bilingual.srt").read_text(encoding="utf-8-sig")
            ass = (out / "bilingual.ass").read_text(encoding="utf-8-sig")
            self.assertIn("00:00:01,000 --> 00:00:03,400\n保持中文\n", srt)
            self.assertEqual(" ".join(srt.splitlines()[3:]).strip(), text)
            self.assertIn(r"Dialogue: 0,0:00:01.00,0:00:03.40,Dual,,0,0,100,,保持中文\N{\fnSegoe UI\fs26\b0}", ass)
            self.assertEqual(" ".join(ass.split(r"\b0}", 1)[1].strip().split(r"\N")), text)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg")
    def test_cli_build_uses_per_cue_font_and_two_line_fallback(self):
        tool = Path(__file__).with_name("subtitles.py")
        command = [sys.executable, "-X", "utf8", str(tool)]
        short = "Yes, we can."
        unit = "A useful method for solving a hard problem "
        slight = (unit * 3).strip()
        long = (unit * 5).strip()
        width = round(english_advance(slight) * 24.5) + 68
        width += width % 2
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            src, draft, video, result = [out / name for name in ("src.srt", "draft.json", "source.mp4", "result")]
            src.write_text("\n\n".join(f"{i}\n00:00:0{i},000 --> 00:00:0{i+1},000\n{line}"
                                      for i, line in enumerate((short, slight, long), 1)) + "\n",
                           encoding="utf-8")
            subprocess.run([*command, "prepare", str(src), str(draft)], check=True, capture_output=True)
            data = json.loads(draft.read_bytes())
            for row in data["rows"]:
                row["zh"] = "中文保持"
            draft.write_text(json.dumps(data), encoding="utf-8")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            f"color=black:s={width}x720:r=1:d=5",
                            "-c:v", "libx264", str(video)], check=True, capture_output=True)
            process = subprocess.run([*command, "build", str(src), str(draft), str(video), str(result), "--subs-only"],
                                     capture_output=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            ass = (result / "bilingual.ass").read_text(encoding="utf-8-sig")
            self.assertEqual([int(size) for size in re.findall(r"\\fs(\d+)\\b0", ass)], [26, 24, 26])
            en_lines = [line.split(r"\b0}", 1)[1] for line in ass.splitlines() if line.startswith("Dialogue: ")]
            self.assertEqual([len(line.split(r"\N")) for line in en_lines], [1, 1, 2])


if __name__ == "__main__":
    unittest.main()
