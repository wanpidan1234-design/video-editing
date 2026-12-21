import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from subtitles import english_advance, timed_ranges, timed_render


SCRIPT = Path(__file__).with_name("subtitles.py")


def dialogues(text, layer=0):
    return [line.split(",", 9) for line in text.splitlines()
            if line.startswith(f"Dialogue: {layer},")]


class TimedPositionTests(unittest.TestCase):
    def test_reject_shift_that_would_wrap_or_clip_chinese(self):
        header = "PlayResX: 406\nStyle: Dual,Microsoft YaHei,35\n"
        prefix = header + "Dialogue: 0,0:00:00.00,0:00:03.00,Dual,,0,0,0,,"
        for zh, dx in (("中文" * 6, 55), (("中文 " * 5).strip(), -30)):
            with self.subTest(dx=dx), self.assertRaisesRegex(ValueError, "rewrap Chinese"):
                timed_render(prefix + zh + r"\N{\fnSegoe UI\fs26\b0}OK", [], [(100, 200, dx)], 36)

    def test_lift_requires_space_for_all_lines_at_configured_size(self):
        text = ("PlayResX: 1280\nStyle: Dual,Microsoft YaHei,45\n"
                r"Dialogue: 0,0:00:00.00,0:00:03.00,Dual,,0,0,0,,中文\N{\fnSegoe UI\fs26\b0}First\NSecond")
        with self.assertRaisesRegex(ValueError, "bottom margin"):
            timed_render(text, [(100, 200, 625)], [], 36)
        self.assertEqual(len(dialogues(timed_render(text, [(100, 200, 590)], [], 36))), 3)

    def test_shift_keeps_same_single_line_and_size_until_end_of_cue(self):
        english = "An example of a long line of English " * 3
        width = round(english_advance(english.strip()) * 23.5) + 68 + 140
        text = (f"PlayResX: {width}\nDialogue: 0,0:00:00.00,0:00:03.00,Dual,,0,0,0,,"
                r"中文\N{\fnSegoe UI\fs26\b0}" + english.strip() + "\n")
        rows = dialogues(timed_render(text, [], [(106, 196, 70)], 36))
        self.assertEqual([row[5:7] for row in rows], [["0", "0"], ["170", "0"], ["0", "0"]])
        self.assertEqual({row[9] for row in rows}, {r"中文\N{\fnSegoe UI\fs23\b0}" + english.strip()})
        with self.assertRaisesRegex(ValueError, "Reduce DX or use --lift"):
            timed_render(text, [], [(106, 196, -180)], 36)
        self.assertEqual(timed_render(text, [], [(106, 196, 180), (105, 197, 0)], 36), text)

    def test_overlapping_ranges_restore_original_margins(self):
        row = "Dialogue: 0,0:00:00.00,0:00:03.00,Dual,,0,0,70,,双语"
        card = "Dialogue: 1,0:00:00.00,0:00:03.00,Dual,,0,0,0,,画面字卡"
        lifts = [(30, 180, 130), (90, 140, 100), (140, 200, 130)]
        shifts = [(60, 220, -40), (120, 180, 30)]
        text = timed_render(row + "\n" + card + "\n", lifts, shifts, 36)
        actual = [(r[1], r[2], tuple(map(int, r[5:8]))) for r in dialogues(text)]
        expected = [
            ("0:00:00.00", "0:00:00.30", (0, 0, 70)),
            ("0:00:00.30", "0:00:00.60", (0, 0, 130)),
            ("0:00:00.60", "0:00:00.90", (0, 110, 130)),
            ("0:00:00.90", "0:00:01.20", (0, 110, 100)),
            ("0:00:01.20", "0:00:01.40", (90, 0, 100)),
            ("0:00:01.40", "0:00:01.80", (90, 0, 130)),
            ("0:00:01.80", "0:00:02.00", (0, 110, 130)),
            ("0:00:02.00", "0:00:02.20", (0, 110, 70)),
            ("0:00:02.20", "0:00:03.00", (0, 0, 70)),
        ]
        self.assertEqual(actual, expected)
        self.assertEqual(dialogues(text, 1), [card.split(",", 9)])
        self.assertTrue(all(r[9] == "双语" for r in dialogues(text)))

    def test_adjacent_overrides_and_exact_boundary(self):
        row = "Dialogue: 0,0:00:00.00,0:00:03.00,Dual,,0,0,0,,双语\n"
        lifts = timed_ranges([(1.066667, 1.5, 130), (1.5, 1.966667, 130)], "--lift", 3000, 1, 719)
        self.assertEqual(lifts, [(106, 150, 130), (150, 196, 130)])
        rows = dialogues(timed_render(row, lifts, [(106, 196, 0)], 36))
        self.assertEqual([(r[1], r[2], r[7]) for r in rows], [
            ("0:00:00.00", "0:00:01.06", "0"),
            ("0:00:01.06", "0:00:01.96", "130"),
            ("0:00:01.96", "0:00:03.00", "0"),
        ])
        self.assertEqual(timed_render(row, [(100, 200, 36)], [], 36), row)

    def test_invalid_ranges(self):
        invalid = ((-1, 1, 40), (1, 1, 40), (2.9, 3.1, 40), (1, 2, 1.2),
                   (1, 2, 720), (1, 2, float("nan")), (float("inf"), 2, 40),
                   (1.001, 1.002, 40))
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ValueError):
                timed_ranges([item], "--lift", 3000, 1, 719)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_export_shifts_on_exact_30fps_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source, draft, video, out = [folder / name for name in ("in.srt", "draft.json", "in.mp4", "out")]
            source.write_text("1\n00:00:00,000 --> 00:00:08,000\nReady?\n", encoding="utf-8")
            cli = [sys.executable, "-X", "utf8", str(SCRIPT)]
            subprocess.run([*cli, "prepare", source, draft], check=True, capture_output=True)
            data = json.loads(draft.read_bytes())
            data["rows"][0]["zh"] = "准备好了吗？"
            draft.write_text(json.dumps(data), encoding="utf-8")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=30:d=8",
                            "-f", "lavfi", "-i", "sine=duration=8", "-c:v", "libx264", "-c:a", "aac", video],
                           check=True)
            result = subprocess.run([*cli, "build", source, draft, video, out, "--shift", "3.7", "6.9", "120"],
                                    capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            final = out / "bilingual.mp4"
            probe = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                     "stream=time_base,duration,avg_frame_rate:frame=pts", "-of", "json"]
            self.assertEqual(subprocess.check_output([*probe, video]), subprocess.check_output([*probe, final]))
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", final, "-f",
                                           "rawvideo", "-pix_fmt", "gray", "-fps_mode", "passthrough", "-"])
            size = 320 * 180
            self.assertEqual(len(raw), 240 * size)
            shifted = set()
            for n in range(240):
                frame = raw[n*size:(n+1)*size]
                xs = [i % 320 for i in range(140*320, size) if frame[i] > 160]
                if (min(xs) + max(xs)) / 2 > 175:
                    shifted.add(n)
            self.assertEqual(shifted, set(range(111, 207)))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_high_rate_export_uses_frame_boundaries_and_preserves_screen_fade(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source, draft, screen, video, out = [folder / name for name in
                                                 ("in.srt", "draft.json", "screen.json", "in.mp4", "out")]
            source.write_text("1\n00:00:00,000 --> 00:00:01,000\nReady?\n\n"
                              "2\n00:00:01,000 --> 00:00:02,000\nDone\n", encoding="utf-8")
            cli = [sys.executable, "-X", "utf8", str(SCRIPT)]
            subprocess.run([*cli, "prepare", source, draft], check=True, capture_output=True)
            data = json.loads(draft.read_bytes())
            data["rows"][0]["zh"], data["rows"][1]["zh"] = "准备好了吗？", "完成"
            draft.write_text(json.dumps(data), encoding="utf-8")
            screen.write_text(json.dumps([
                dict(kind="role", start=.2, end=.5, x=640, y=120, en="Engineer", zh="工程师", fade=100),
                dict(kind="hard", cue=2, start=1, end=2, x=640, y=480, en="Done", zh="完成"),
            ]), encoding="utf-8")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=120:d=2",
                            "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264", "-c:a", "aac", video],
                           check=True)
            result = subprocess.run([*cli, "build", source, draft, video, out, "--screen-text", screen,
                                     "--shift", ".258333", ".458333", "120", "--lift", ".258333", ".458333", "80",
                                     "--shift", ".500000", ".508333", "-120", "--shift", "1.1", "1.9", "120"],
                                    capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"subtitle.position_flash", result.stderr)
            self.assertIn(b"00:00:00,500", result.stderr)
            self.assertIn(b"00:00:00,508", result.stderr)
            self.assertEqual(len(dialogues((out / "bilingual.ass").read_text(encoding="utf-8-sig"))), 2)
            self.assertIn("Done", (out / "bilingual.srt").read_text(encoding="utf-8-sig"))
            preview = (out / "render.ass").read_text(encoding="utf-8-sig")
            self.assertNotIn("Done", preview)
            self.assertTrue(all(row[1] < row[2] for row in dialogues(preview)))
            final = out / "bilingual.mp4"
            probe = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                     "stream=duration,avg_frame_rate:frame=pts_time", "-of", "json"]
            self.assertEqual(subprocess.check_output([*probe, video]), subprocess.check_output([*probe, final]))
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", final, "-f",
                                           "rawvideo", "-pix_fmt", "gray", "-fps_mode", "passthrough", "-"])
            size = 320 * 180
            self.assertEqual(len(raw), 240 * size)
            for n in range(120):
                frame = raw[n*size:(n+1)*size]
                pixels = [i for i in range(140*320, size) if frame[i] > 160]
                xs = [i % 320 for i in pixels]
                shifted = 31 <= n <= 54
                center, bottom = (min(xs) + max(xs)) / 2, max(pixels) // 320
                if n == 0:
                    x, y = center, bottom
                self.assertAlmostEqual(center - x, 30 if shifted else -30 if n == 60 else 0, delta=2, msg=n)
                self.assertAlmostEqual(y - bottom, 11 if shifted else 0, delta=2, msg=n)
            peak = max(raw[36*size:36*size + 60*320])
            self.assertGreater(peak, 160)
            for n, level in [(24, 0), (30, peak/2), (54, peak/2), (60, 0)]:
                self.assertAlmostEqual(max(raw[n*size:n*size + 60*320]), level, delta=20, msg=n)
            hard = raw[180*size:181*size]
            self.assertGreater(max(hard[110*320:130*320]), 180)
            self.assertLess(max(hard[140*320:]), 40)

            data["rows"][0]["margin_v"] = 100
            draft.write_text(json.dumps(data), encoding="utf-8")
            card = json.loads(screen.read_bytes())[0]
            screen.write_text(json.dumps([card]), encoding="utf-8")
            check = subprocess.run([*cli, "build", source, draft, video, folder / "screen-only",
                                    "--screen-text", screen, "--subs-only"], capture_output=True)
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertNotIn(b"subtitle.position_flash", check.stderr)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_cli_preserves_independent_cues_and_actual_frame_positions(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "source.srt"
            source.write_text("1\n00:00:00,000 --> 00:00:03,000\nReady?\n\n"
                              "2\n00:00:03,000 --> 00:00:04,000\nDone\n\n", encoding="utf-8")
            draft = folder / "draft.json"
            subprocess.run([sys.executable, str(SCRIPT), "prepare", str(source), str(draft)],
                           check=True, capture_output=True)
            data = json.loads(draft.read_text(encoding="utf-8"))
            data["rows"][0].update(zh="准备好了吗？", margin_v=70)
            data["rows"][1]["zh"] = "完成"
            draft.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            screen = folder / "screen.json"
            screen.write_text(json.dumps([
                {"kind": "hard", "cue": 2, "start": 3, "end": 4, "x": 640, "y": 500,
                 "en": "Done", "zh": "完成", "fade": 0},
            ], ensure_ascii=False), encoding="utf-8")
            for rate, start, end in (("30", "1.066667", "1.966667"),
                                     ("30000/1001", "1.067733", "1.968633")):
                with self.subTest(rate=rate):
                    label = rate.split("/")[0]
                    video = folder / (label + ".mp4")
                    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                                    f"color=c=black:size=320x180:rate={rate}", "-t", "4.1",
                                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
                                   check=True, capture_output=True)
                    out = folder / ("result-" + label)
                    cmd = [sys.executable, str(SCRIPT), "build", str(source), str(draft),
                           str(video), str(out), "--subs-only", "--screen-text", str(screen),
                           "--lift", start, end, "150", "--shift", start, end, "120",
                           "--lift", "3.2", "3.8", "190", "--shift", "3.2", "3.8", "-150"]
                    subprocess.run(cmd, check=True, capture_output=True)
                    dual = dialogues((out / "bilingual.ass").read_text(encoding="utf-8-sig"))
                    self.assertEqual(len(dual), 2)
                    self.assertEqual(dual[0][5:8], ["0", "0", "70"])
                    burn_text = (out / "render.ass").read_text(encoding="utf-8-sig")
                    burn = dialogues(burn_text)
                    self.assertEqual(len(burn), 3)
                    self.assertEqual(burn[1][5:8], ["270", "0", "150"])
                    self.assertEqual(burn[2][5:8], ["0", "0", "70"])
                    self.assertEqual(len(dialogues(burn_text, 1)), 1)
                    filt = r"ass=render.ass,select=eq(n\,31)+eq(n\,32)+eq(n\,58)+eq(n\,59),format=gray"
                    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(video),
                                                   "-vf", filt, "-fps_mode", "passthrough", "-f",
                                                   "rawvideo", "-pix_fmt", "gray", "pipe:1"], cwd=out)
                    size = 320 * 180
                    self.assertEqual(len(raw), 4 * size)
                    boxes = []
                    for i in range(4):
                        pixels = [(j % 320, j // 320) for j, value in enumerate(raw[i*size:(i+1)*size]) if value > 180]
                        xs, ys = zip(*pixels)
                        boxes.append(((min(xs) + max(xs)) / 2, max(ys)))
                    self.assertEqual(boxes[0], boxes[3])
                    self.assertEqual(boxes[1], boxes[2])
                    self.assertAlmostEqual(boxes[1][0] - boxes[0][0], 30, delta=2)
                    self.assertAlmostEqual(boxes[0][1] - boxes[1][1], 20, delta=2)


if __name__ == "__main__":
    unittest.main()
