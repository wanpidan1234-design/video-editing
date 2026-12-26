from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from batches import collect, split
from subtitles import Cue, translated_events


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "batches"
        self.out = Path(temp.name) / "translation.json"
        self.cues = [Cue(i * 1000, (i + 1) * 1000, str(i + 1)) for i in range(3)]
        split(self.cues, self.folder, 2)
        self.first = self.folder / "0001.reply.json"
        self.last = self.folder / "0002.reply.json"
        self.last.write_text('{"3":{"zh":"三","en":"Three"}}', encoding="utf-8")

    def test_context_and_resume(self):
        task = json.loads((self.folder / "0002.json").read_text(encoding="utf-8"))
        self.assertEqual(task["before"], ["1", "2"])
        self.assertEqual(list(task["lines"]), ["3"])
        with self.assertRaises(ValueError):
            collect(self.cues, self.folder, self.out)
        self.assertFalse(self.out.exists())
        self.first.write_text('{"2":"二","1":"一"}', encoding="utf-8")
        collect(self.cues, self.folder, self.out)
        self.assertEqual(translated_events(self.cues, self.out, 3000),
                         [(0, 1000, "一", "1"), (1000, 2000, "二", "2"), (2000, 3000, "三", "Three")])
        with self.assertRaises(FileExistsError):
            collect(self.cues, self.folder, self.out)
        with self.assertRaises(ValueError):
            split(self.cues, self.folder, 1)
        with self.assertRaisesRegex(ValueError, "时间轴"):
            collect([Cue(0, 950, "1"), *self.cues[1:]], self.folder)

    def test_invalid_replies_do_not_create_output(self):
        for reply in ['{"1":"一","1":"重复","2":"二"}', '{"1":"一"}', '{"1":"一","2":" "}',
                      '{"1":"一","2":"二","3":"三"}', '{"1":"一","2":{"en":"Two"}}', '{']:
            with self.subTest(reply=reply):
                self.first.write_text(reply, encoding="utf-8")
                with self.assertRaises(ValueError):
                    collect(self.cues, self.folder, self.out)
                self.assertFalse(self.out.exists())

    def test_compact_input_keeps_times_context_and_reply_contract(self):
        compact = self.folder.parent / "compact"
        split(self.cues, compact, 2, compact=True)
        for name in ("0001.json", "0002.json"):
            original = (self.folder / name).read_bytes()
            task = (compact / name).read_bytes()
            self.assertLess(len(task), len(original))
            self.assertEqual(json.loads(task), json.loads(original))
        (compact / self.first.name).write_text('{"1":"一","2":"二"}', encoding="utf-8")
        (compact / self.last.name).write_bytes(self.last.read_bytes())
        collect(self.cues, compact, self.out)
        self.assertEqual(translated_events(self.cues, self.out, 3000)[-1], (2000, 3000, "三", "Three"))

    def test_hints_use_original_numbers_and_do_not_reject_localized_values(self):
        cues = [Cue(0, 1000, "20%"), Cue(1000, 2000, "100%"), Cue(2000, 3000, "3.2")]
        folder = self.folder.parent / "localized"
        split(cues, folder, 3)
        (folder / "0001.reply.json").write_text(
            '{"1":"２０％","2":"百分之百","3":{"en":"3.3","zh":"3.3"}}', encoding="utf-8")
        log = io.StringIO()
        with redirect_stdout(log):
            collect(cues, folder, hints=True)
        self.assertEqual(json.loads(log.getvalue().splitlines()[-1]),
                         {"english_edits": [3], "number_differences": [2]})
        collect(cues, folder, self.out)
        self.assertEqual(json.loads(self.out.read_bytes())["rows"][1]["zh"], "百分之百")
