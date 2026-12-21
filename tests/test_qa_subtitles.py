import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.qa_subtitles import check


HEADER = """[Script Info]
PlayResX: 1280
PlayResY: 720
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, ScaleX, Alignment, MarginL, MarginR, MarginV
Style: Panel,Microsoft YaHei,35,&H00FFFFFF,100,2,30,30,36
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


class SubtitleTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.paths = {k: Path(folder.name) / ("test." + k) for k in ("srt", "ass", "editable")}
        self.srt = '1\n00:00:00,004 --> 00:00:02,999\n“明天能复现吗？”\nCan we test it\nin the U.S.?\n'
        self.ass = HEADER + (
            r"Dialogue: 0,0:00:00.00,0:00:03.00,Panel,,23,0,107,,"
            r"{\an1\fscx93}“明天能复现吗？”\N{\fnSegoe UI\fs26\b0}Can we test it\Nin the U.S.?" "\n"
        )
        self.row = {"zh": "“明天能复现吗？”", "en": "Can we test it, in the U.S.?",
                    "start": .004, "end": 2.999}

    def run_check(self, editable=None, duration=3):
        config = {"duration": duration}
        for key, value in (("srt", self.srt), ("ass", self.ass), ("editable", editable)):
            if value is not None:
                self.paths[key].write_text(json.dumps(value) if key == "editable" else value,
                                           encoding="utf-8-sig")
                config[key] = str(self.paths[key])
        errors, warnings = set(), set()
        check(config, lambda c, m: errors.add(c), lambda c, m: warnings.add(c))
        return errors, warnings

    def test_legal_adjustments_both_editable_formats(self):
        self.assertEqual(self.run_check([self.row]), (set(), set()))
        row = dict(first=1, last=2, zh=self.row["zh"], en=self.row["en"])
        self.assertEqual(self.run_check({"source_sha256": "", "rows": [row]}), (set(), set()))

    def test_desync_and_out_of_bounds(self):
        self.ass = self.ass.replace("0:00:03.00", "0:00:03.01").replace("test it", "test me")
        self.row.update(start=.1, zh="明天")
        errors, _ = self.run_check([self.row], duration=2.98)
        self.assertTrue({"subtitle.ass_time", "subtitle.text", "subtitle.timeline",
                         "subtitle.editable_time", "subtitle.editable_text"} <= errors)

    def test_punctuation_before_closing_quote_and_manual_break(self):
        self.srt = self.srt.replace("吗？”", "吗。”")
        self.ass = self.ass.replace("test it", "test it,")
        self.assertIn("subtitle.punctuation", self.run_check()[0])

    def test_abbreviation_and_ellipsis(self):
        for text in ("U.S.", "a.m.", "Dr.", "Wait..."):
            with self.subTest(text=text):
                self.srt = self.srt.replace(self.srt.splitlines()[-1], text)
                self.ass = self.ass.rsplit(r"\N", 1)[0] + r"\N" + text
                self.assertEqual(self.run_check()[0], set())

    def test_order_and_missing_lines(self):
        self.srt = self.srt.split("\n", 2)[0] + "\n00:00:00,004 --> 00:00:02,999\nHello\n你好\n"
        self.assertIn("subtitle.order", self.run_check()[0])
        self.srt = self.srt.replace("Hello\n", "")
        self.assertIn("subtitle.bilingual", self.run_check()[0])

    def test_count_overlap_and_invalid_input(self):
        self.srt += "\n" + self.srt.replace("1\n", "2\n", 1)
        errors, _ = self.run_check()
        self.assertTrue({"subtitle.count", "subtitle.timeline"} <= errors)
        self.srt = ""
        self.assertIn("subtitle.invalid", self.run_check()[0])

    def test_layout_and_density(self):
        self.ass = self.ass.replace(r"\an1", r"\pos(1360,200)").replace(",107,", ",720,")
        self.assertIn("subtitle.layout", self.run_check()[0])
        self.ass = self.ass.replace(",720,", ",4,").replace("0:00:03.00", "0:00:00.20")
        self.srt = self.srt.replace("00:00:02,999", "00:00:00,200")
        errors, warnings = self.run_check()
        self.assertIn("subtitle.position", errors)
        self.assertTrue({"subtitle.density", "subtitle.occlusion"} <= warnings)

    def test_undefined_style(self):
        self.ass = self.ass.replace(",Panel,", ",Missing,")
        self.assertIn("subtitle.style", self.run_check()[0])

    def test_standard_dual_uses_segoe_metrics_and_warns_manual_two_lines(self):
        self.ass = self.ass.replace("Panel", "Dual")
        narrow = "i" * 100
        prefix = self.ass.split(r"\b0}", 1)[0] + r"\b0}"
        self.srt = "1\n00:00:00,004 --> 00:00:02,999\n中文\n" + narrow + "\n"
        self.ass = prefix.replace("“明天能复现吗？”", "中文") + narrow
        self.assertNotIn("subtitle.width", self.run_check()[1])
        self.srt = self.srt.replace(narrow, "U.S.\n3.14")
        self.ass = self.ass.replace(narrow, r"U.S.\N3.14")
        errors, warnings = self.run_check()
        self.assertEqual(errors, set())
        self.assertIn("subtitle.english_wrap", warnings)
        self.assertNotIn("subtitle.width", warnings)

    def test_three_english_lines_require_retiming(self):
        self.ass = self.ass.replace("Panel", "Dual").replace("Can we", r"Can\Nwe")
        self.srt = self.srt.replace("Can we", "Can\nwe")
        self.assertIn("subtitle.english_lines", self.run_check()[0])

    def test_bad_source_range_and_colour(self):
        row = dict(first=2, last=2, zh=self.row["zh"], en=self.row["en"])
        self.assertIn("subtitle.invalid", self.run_check({"source_sha256": "", "rows": [row]})[0])
        self.ass = self.ass.replace("&H00FFFFFF", "&H00000000")
        self.assertIn("subtitle.colour", self.run_check()[1])
