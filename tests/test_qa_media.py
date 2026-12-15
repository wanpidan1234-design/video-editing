import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.qa_media import check


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg")
class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.source = cls.root / "source.mp4"
        cls.second = cls.root / "second.mp4"
        cls.render(cls.source, "-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=2",
                   "-f", "lavfi", "-i", "sine=frequency=400:d=2",
                   "-f", "lavfi", "-i", "sine=frequency=800:d=2",
                   "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "mpeg4")
        cls.render(cls.second, "-i", cls.source, "-map", "0:v", "-map", "0:a:1", "-c", "copy")

    @staticmethod
    def render(dest, *args):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *args, dest], check=True)

    def inspect(self, **kwargs):
        errors, warnings = [], []
        config = {"original": self.source, "video": self.second, **kwargs}
        length = check(config, lambda code, _: errors.append(code), lambda code, _: warnings.append(code))
        return length, errors, warnings

    def test_audio_selection_and_unburned_cue(self):
        srt = self.root / "sample.srt"
        srt.write_text("1\n00:00:00,250 --> 00:00:01,750\nSample\n", encoding="utf-8")
        self.assertEqual(self.inspect(audio_index=1, srt=srt), (2.0, [], ["burn_in"]))
        self.assertEqual(self.inspect(), (2.0, ["audio_hash"], []))
        self.assertIn("media", self.inspect(audio_index=-1)[1])
        self.assertEqual(self.inspect(mode="transcode"), (2.0, [], []))

    def test_cut_and_audio_duration(self):
        self.assertIn("expected_duration", self.inspect(mode="cut")[1])
        self.assertIn("duration", self.inspect(mode="cut", expected_duration=5)[1])
        sound = self.root / "sound.m4a"
        self.render(sound, "-i", self.second, "-vn", "-c:a", "copy")
        self.assertEqual(self.inspect(mode="audio", original=sound), (2.0, [], []))
        self.assertIsNone(self.inspect(video=sound)[0])

    def test_geometry_rate_count(self):
        altered = self.root / "altered.mp4"
        self.render(altered, "-i", self.second, "-vf", "scale=160:120,setsar=1,fps=5",
                    "-c:v", "mpeg4", "-c:a", "copy")
        self.assertEqual(set(self.inspect(video=altered, mode="transcode")[1]),
                         {"geometry", "fps", "frame_count"})

    def test_padding_and_black_frames(self):
        altered = self.root / "border.mp4"
        self.render(altered, "-i", self.second, "-vf",
                    "scale=256:144,pad=320:180:32:18,drawbox=color=black:t=fill:enable='gt(t,1)'",
                    "-c:v", "mpeg4", "-c:a", "copy")
        length, errors, warnings = self.inspect(video=altered, mode="transcode", deep=True)
        self.assertEqual((length, errors), (2.0, []))
        self.assertIn("padding", warnings)
        self.assertIn("black_frame", warnings)

    def test_covers(self):
        covers = {}
        for key, size in (("home", "160x120"), ("space", "160x90")):
            covers[key] = self.root / f"{key}.png"
            self.render(covers[key], "-f", "lavfi", "-i", f"color=s={size}", "-frames:v", "1")
        self.assertEqual(self.inspect(mode="cut", expected_duration=2, covers=covers)[1], [])
        invalid = {"home": covers["space"], "space": self.root / "missing.png"}
        self.assertEqual(self.inspect(mode="cut", expected_duration=2, covers=invalid)[1],
                         ["cover_ratio", "cover_decode"])
