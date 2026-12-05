import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from subtitles import screen_line, write_subtitles


class ScreenPunctuationTests(unittest.TestCase):
    def test_dialogue_and_lexical_marks(self):
        cases = [
            ("测试完成。", "测试完成"), ("如果结果相同，", "如果结果相同"),
            ("他说“明天再测。”", "他说“明天再测”"), ('“Ready.”', '“Ready”'),
            ('“Ready”.', '“Ready”'), ("怎么知道？", "怎么知道？"),
            ("No.", "No"), ("Well, no.", "Well, no"), ("It works!", "It works!"),
            ("At 3:14 a.m.,", "At 3:14 a.m."), ('“U.S.”', '“U.S.”'),
            ("Wait...", "Wait..."), ("我还以为……", "我还以为……"),
            ("v2.1, 3.14.", "v2.1, 3.14"), ("结果是 1,200。", "结果是 1,200"),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(screen_line(source), expected)
                self.assertEqual(screen_line(expected), expected)

    def test_explicit_breaks_export_to_both_formats(self):
        args = SimpleNamespace(color="#FFFFFF", zh_size=35, en_size=26, margin=36)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_subtitles(out, [(1000, 2500, "稍等，\n真的？", "Wait,\nReally?")], 1280, args)
            self.assertIn("稍等\n真的？\nWait\nReally?", (out / "bilingual.srt").read_text(encoding="utf-8-sig"))
            self.assertIn(r"稍等\N真的？\N{\fnSegoe UI\fs26\b0}Wait\NReally?", (out / "bilingual.ass").read_text(encoding="utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
