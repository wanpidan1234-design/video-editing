import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest


class ScreenTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.input = self.base / "bilingual.ass"
        self.spec = self.base / "screen.json"
        self.output = self.base / "render.ass"
        self.input.write_text(
            "[Script Info]\nPlayResX: 1280\nPlayResY: 720\n[V4+ Styles]\n"
            "Style: Dual,Arial,39,&H00FFFFFF,&H00FFFFFF,&H30000000,&H55000000,-1,0,0,0,100,100,0,0,1,2,1,2,30,30,36,1\n"
            "[Events]\n"
            r"Dialogue: 0,0:00:01.00,0:00:02.00,Dual,,0,0,0,,准备好了吗？\N{\fnSegoe UI\fs28\b0}Ready?" "\n"
            r"Dialogue: 0,0:00:02.00,0:00:04.00,Dual,,0,0,190,,好了\N{\fnSegoe UI\fs28\b0}Yes" "\n",
            encoding="utf-8-sig")
        self.hard = dict(kind="hard", cue=1, start=1, end=2, en="Ready?", zh="准备好了吗？", x=640, y=590)
        self.role = dict(kind="role", start=2.1, end=3.9, en="Engineer", zh="工程师", x=1200, y=670, align=6)

    def run_cli(self, items):
        self.spec.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        return subprocess.run([sys.executable, "-X", "utf8", Path(__file__).with_name("screen_ass.py"),
                               self.input, self.spec, self.output], capture_output=True)

    def test_build(self):
        original = self.input.read_bytes()
        result = self.run_cli([self.hard, self.role])
        self.assertEqual(result.returncode, 0, result.stderr)
        screen = self.output.read_text(encoding="utf-8-sig")
        self.assertEqual(screen.count("准备好了吗？"), 1)
        self.assertNotIn("Ready?", screen)
        self.assertIn(r"\an6\pos(1200,670)", screen)
        self.assertIn("工程师", screen)
        self.assertIn("Yes", screen)
        self.assertEqual(self.input.read_bytes(), original)
        self.assertNotEqual(self.run_cli([self.hard]).returncode, 0)
        self.assertEqual(self.output.read_text(encoding="utf-8-sig"), screen)

    def test_numeric_caption_and_reject_reprocessing(self):
        numbered = self.input.read_text(encoding="utf-8-sig").replace("准备好了吗？", "3").replace("Ready?", "Three")
        self.input.write_text(numbered, encoding="utf-8-sig")
        item = dict(self.hard, zh="3", en="Three")
        self.assertEqual(self.run_cli([item]).returncode, 0)
        rendered = self.output.read_text(encoding="utf-8-sig")
        self.output = self.base / "retry.ass"
        for text in (rendered, numbered + "\n[Fonts]\n"):
            self.input.write_text(text, encoding="utf-8-sig")
            self.assertNotEqual(self.run_cli([self.role]).returncode, 0)
            self.assertFalse(self.output.exists())

    def test_bad_plan_must_keep_both_languages(self):
        for bad in [dict(end=1.7), dict(start=1.3), dict(en="Other"), dict(zh="别的"),
                    dict(cue=2), dict(cue=0), dict(y=800), dict(kind="role"), dict(font="A{B}"),
                    dict(size=0), dict(start=float("nan"))]:
            with self.subTest(bad=bad):
                self.assertNotEqual(self.run_cli([{**self.hard, **bad}]).returncode, 0)
                self.assertFalse(self.output.exists())
        self.assertNotEqual(self.run_cli([self.hard, self.hard]).returncode, 0)
        self.assertFalse(self.output.exists())

    def test_auto_wrapped_hard_caption_preserves_strict_validation(self):
        tool = Path(__file__).resolve().parents[2] / "translate-video/scripts/subtitles.py"
        renderer = runpy.run_path(str(tool))
        en = " ".join(["This is a fairly long caption to preserve"] * 7)
        args = SimpleNamespace(color="#FFFFFF", zh_size=35, en_size=26, margin=36)
        renderer["write_subtitles"](self.base, [(1000, 2000, self.hard["zh"], en)], 1280, args)
        generated = self.input.read_text(encoding="utf-8-sig")
        self.assertEqual(generated.count(r"\N"), 2)
        hard = dict(self.hard, en=en)
        for bad in (dict(en=en.replace("preserve", "destroy", 1)),
                    dict(en=en.replace("caption to", "caption\nto", 1)),
                    dict(zh="其他译文"), dict(end=1.99)):
            with self.subTest(bad=bad):
                self.assertNotEqual(self.run_cli([{**hard, **bad}]).returncode, 0)
                self.assertFalse(self.output.exists())
        self.assertEqual(self.run_cli([hard]).returncode, 0)
        burned = self.output.read_text(encoding="utf-8-sig")
        self.assertEqual(burned.count(self.hard["zh"]), 1)
        self.assertNotIn("This is a fairly long caption", burned)
        self.assertIn(r"\fs39\fsp0", burned)
        self.assertEqual(self.input.read_text(encoding="utf-8-sig"), generated)

    def test_manual_hard_caption_break_cannot_be_replaced_with_other_break(self):
        text = self.input.read_text(encoding="utf-8-sig").replace("Ready?", r"Ready\Nnow?")
        self.input.write_text(text, encoding="utf-8-sig")
        for en in ("Ready now?", "Ready\nnow!"):
            self.assertNotEqual(self.run_cli([dict(self.hard, en=en)]).returncode, 0)
            self.assertFalse(self.output.exists())
        self.assertEqual(self.run_cli([dict(self.hard, en="Ready\nnow?")]).returncode, 0)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg")
    def test_video_build_with_screen_text(self):
        tool = Path(__file__).resolve().parents[2] / "translate-video/scripts/subtitles.py"
        cmd = [sys.executable, "-X", "utf8", tool]
        srt, draft, src = [self.base / n for n in ("source.srt", "translation.json", "test.mp4")]
        srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nReady?\n", encoding="utf-8")
        subprocess.run([*cmd, "prepare", srt, draft], check=True, capture_output=True)
        data = json.loads(draft.read_bytes())
        data["rows"][0]["zh"] = self.hard["zh"]
        draft.write_text(json.dumps(data), encoding="utf-8")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=640x360:d=4",
                        "-f", "lavfi", "-i", "sine=duration=4", "-c:v", "libx264", "-c:a", "aac", src],
                       check=True)
        out = self.base / "result"
        build = [*cmd, "build", srt, draft, src, out, "--screen-text", self.spec]
        self.spec.write_text(json.dumps([dict(self.role, end=7)]), encoding="utf-8")
        self.assertNotEqual(subprocess.run(build, capture_output=True).returncode, 0)
        self.assertFalse(out.exists())
        self.spec.write_text(json.dumps([self.hard, self.role]), encoding="utf-8")
        result = subprocess.run(build, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Ready?", (out / "bilingual.srt").read_text(encoding="utf-8-sig"))
        self.assertNotIn("Ready?", (out / "render.ass").read_text(encoding="utf-8-sig"))
        frame = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", "3", "-i", out / "bilingual.mp4",
                                         "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"])
        self.assertGreater(max(frame), 180)


if __name__ == "__main__":
    unittest.main()
