import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from transcribe import make_cues, transcribe


def word(start, end, text, probability=0.9):
    return dict(start=start, end=end, word=text, probability=probability)


class TranscribeTests(unittest.TestCase):
    def test_pauses_punctuation_and_low_confidence(self):
        words = [word(0, 1, " Dr."), word(1, 2, " Jones，", 0.45),
                 word(2, 3, "好。"), word(3, 3.1, "嗯"), word(4, 4.2, " OK")]
        cues, review = make_cues(words, 4300)
        self.assertEqual([c.text for c in cues], ["Dr. Jones，", "好。", "嗯", "OK"])
        self.assertEqual([(c.start, c.end) for c in cues],
                         [(0, 2000), (2000, 3000), (3000, 3800), (4000, 4300)])
        self.assertEqual(review, [{"cue": 1, "start": "00:00:00,000",
                                   "end": "00:00:02,000", "words": ["Jones，"]}])

    def test_long_speech_and_overlapping_words(self):
        words = [word(i, i + 1.1, " next") for i in range(12)]
        cues, review = make_cues(words, 12000)
        self.assertEqual(review, [])
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].end, cues[1].start)
        self.assertEqual(" ".join(c.text for c in cues).split(), ["next"] * 12)

    def test_no_speech(self):
        with self.assertRaisesRegex(ValueError, "No speech"):
            make_cues([], 15000)

    def test_refuse_existing_files_before_loading_model(self):
        with tempfile.TemporaryDirectory() as tmp, patch("transcribe.load_model") as model:
            root = Path(tmp)
            media = root / "input.wav"
            media.touch()
            for name in ("one.srt", "two.asr.json"):
                path = root / name
                path.write_text("keep", encoding="utf-8")
                output = root / (name.split(".")[0] + ".srt")
                with self.assertRaises(FileExistsError):
                    transcribe(SimpleNamespace(output=output, media=media, audio_index=0, model="small"))
                self.assertEqual(path.read_text(encoding="utf-8"), "keep")
            model.assert_not_called()


if __name__ == "__main__":
    unittest.main()
