import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.qa_subtitles import check
from scripts.quality import load_config, run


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

    def render_result(self, *parts):
        folder = self.paths["ass"].parent
        self.paths["srt"].write_text(self.srt, encoding="utf-8")
        self.paths["ass"].write_text(self.ass, encoding="utf-8")
        burn = HEADER.replace("Panel", "Dual") + "".join(
            f"Dialogue: {part}" + r"中文\N{\fnSegoe UI\fs26\b0}English" + "\n" for part in parts)
        (folder / "render.ass").write_text(burn, encoding="utf-8-sig")
        manifest = folder / "qa.json"
        manifest.write_text(json.dumps({"srt": "test.srt", "ass": "test.ass", "render_ass": "render.ass"}),
                            encoding="utf-8")
        return run("subtitles", load_config(manifest, "subtitles"))

    def test_render_flash_warns_once_for_actual_position_and_times(self):
        result = self.render_result(
            "0,0:00:00.00,0:00:01.00,Dual,,0,0,0,,",
            "0,0:00:01.00,0:00:01.02,Dual,,110,0,0,,",
            "1,0:00:01.00,0:00:01.04,Dual,,0,0,999,,",
            "0,0:00:01.02,0:00:01.04,Dual,,110,30,36,,",
            "0,0:00:01.04,0:00:03.00,Dual,,0,0,130,,")
        self.assertEqual(result["errors"], [])
        self.assertEqual([w["code"] for w in result["warnings"]], ["subtitle.position_flash"])
        for stamp in ("0:00:01.00", "0:00:01.04"):
            self.assertIn(stamp, result["warnings"][0]["message"])

    def test_render_center_hold_and_isolated_positions_do_not_flash(self):
        result = self.render_result(
            "0,0:00:00.00,0:00:00.06,Dual,,0,0,130,,",
            "0,0:00:00.06,0:00:00.12,Dual,,30,30,130,,",
            r"0,0:00:00.12,0:00:00.15,Dual,,0,0,0,,{\pos(640,684)}",
            "0,0:00:00.15,0:00:02.00,Dual,,0,110,0,,",
            "0,0:00:02.50,0:00:02.54,Dual,,0,0,130,,")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["warnings"], [])

    def test_render_layout_only_checks_ordinary_dialogue(self):
        result = self.render_result("1,0:00:00.00,0:00:03.00,Dual,,0,0,999,,",
                                    "0,0:00:00.00,0:00:03.00,Card,,0,0,999,,")
        self.assertEqual(result["errors"] + result["warnings"], [])
        result = self.render_result("0,0:00:00.00,0:00:03.00,Dual,,0,0,999,,")
        self.assertEqual([e["code"] for e in result["errors"]], ["subtitle.layout"])
        result = self.render_result("0,0:00:00.00,0:00:03.00,Dual,,700,700,0,,")
        self.assertEqual([e["code"] for e in result["errors"]], ["subtitle.layout"])

    def test_render_default_skips_duplicate_warnings_but_checks_position_tags(self):
        self.ass = self.ass.replace(r"\fs26", r"\fs18")
        result = self.render_result(
            r"0,0:00:00.00,0:00:02.00,Dual,,0,0,0,,{\fs18}",
            r"0,0:00:02.00,0:00:03.00,Dual,,0,0,0,,{\pos(1600,640)}")
        self.assertEqual([w["code"] for w in result["warnings"]], ["subtitle.size"])
        self.assertEqual([e["code"] for e in result["errors"]], ["subtitle.position"])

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
