import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import interview_history as history, operations, quality

ROOT = Path(__file__).resolve().parents[1]
SUB = ROOT / ".agents/skills/translate-video/scripts/subtitles.py"
URL = "https://example.org/source"
BV = "BV0000000000"


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.manifest = self.path / "qa.json"
        self.meta = dict(title="AI 如何验证代码？", date="2000-01-01", participants=["甲", "乙"],
                         description="2000年1月1日，主持人甲与工程师乙讨论测试方法。\n官方原片：" + URL,
                         source=URL, uid=123, account="示例", tags=["技术"], region="科技", copyright=2)
        self.cfg = dict(kind="interview", metadata=self.meta, expected_uid=123,
                        record_id="example", source=URL, reviews={}, context="已核实", rights="unmarked",
                        covers=dict(home="home.png", space="wide.png"), available_heights=[180],
                        original="source.mp4", video="final/bilingual.mp4", editable="translation.json",
                        quality_notes="仅低清测试源", form=dict(self.meta, covers_checked=True))
        for role in ["domain", "language", "editor"]:
            self.cfg["reviews"][role] = role + ".md"
            (self.path / (role + ".md")).write_text(role, encoding="utf-8")

    def write_config(self):
        self.manifest.write_text(json.dumps(self.cfg), encoding="utf-8")

    def test_documentary_submission(self):
        self.cfg["kind"] = "documentary"
        del self.cfg["record_id"]
        self.meta.update(participants=["示例制片厂"], date_basis="premiere",
                         description="2000年1月1日，示例制片厂首发这部纪录片。\n官方原片：" + URL)
        self.cfg["form"] = dict(self.meta, covers_checked=True)
        self.write_config()
        with patch.object(quality.qa_media, "check", return_value=3), \
                patch.object(quality.qa_media, "_probe", return_value=({"height": 180}, {}, 3)), \
                patch.object(quality.qa_subtitles, "check"):
            cfg = quality.load_config(self.manifest, "submit")
            self.assertEqual(quality.run("submit", cfg)["errors"], [])
            cfg.update(mode="audio", rights="restricted", source="", covers={})
            cfg["reviews"].pop("domain")
            cfg["metadata"].update(date="", participants=[], copyright=1)
            cfg["form"]["covers_checked"] = False
            errors = {i["code"] for i in quality.run("submit", cfg)["errors"]}
            self.assertTrue({"source.audio", "source", "rights", "reviews", "covers", "metadata.date",
                             "metadata.participants", "metadata.copyright", "form.covers"} <= errors)
        self.cfg["record_id"] = "example"
        self.write_config()
        with self.assertRaisesRegex(ValueError, "访谈登记不符"):
            history.gate(dict(id="example", status="提交中"), dict(status="制作中"), self.manifest)

    def test_documentary_account(self):
        work = self.path / "work"
        work.mkdir()
        (work / "qa-settings.json").write_text(json.dumps(dict(expected_uid=456)), encoding="utf-8")
        self.manifest = work / "qa.json"
        self.cfg["kind"] = "documentary"
        self.write_config()
        with patch.object(quality, "ROOT", self.path):
            for stage in ("metadata", "preflight", "submit", "published", "readback"):
                with self.subTest(stage=stage), self.assertRaisesRegex(ValueError, "UID"):
                    quality.load_config(self.manifest, stage)

    def test_local_account_inline_and_external_metadata(self):
        work = self.path / "work"
        work.mkdir()
        settings = work / "qa-settings.json"
        self.manifest = work / "qa.json"
        (work / "meta.json").write_text(json.dumps(self.meta), encoding="utf-8")
        with patch.object(quality, "ROOT", self.path):
            for kind, metadata in (("interview", self.meta), ("documentary", "meta.json")):
                self.cfg.update(kind=kind, metadata=metadata)
                self.write_config()
                for profile in (dict(expected_uid=123), dict(expected_uid=123, expected_account="示例")):
                    settings.write_text(json.dumps(profile), encoding="utf-8")
                    cfg = quality.load_config(self.manifest, "submit")
                    self.assertEqual(cfg["metadata"], self.meta)
                settings.write_text(json.dumps(dict(expected_uid=123, expected_account="示例二")), encoding="utf-8")
                for stage in ("metadata", "preflight", "submit", "published", "readback"):
                    with self.subTest(kind=kind, stage=stage), self.assertRaisesRegex(ValueError, "昵称"):
                        quality.load_config(self.manifest, stage)
                self.assertNotIn("metadata", quality.load_config(self.manifest, "media"))
            self.cfg["kind"] = "news"
            self.write_config()
            self.assertEqual(quality.load_config(self.manifest, "metadata")["metadata"], self.meta)

    def test_review_and_readback(self):
        self.cfg["form"].update(tags=["不相干"], covers_checked=False)
        self.cfg["rights"] = "restricted"
        self.cfg["reviews"].pop("language")
        self.cfg["available_heights"].append(2160)
        self.write_config()
        with patch.object(quality.qa_media, "check", return_value=3), \
                patch.object(quality.qa_media, "_probe", return_value=({"height": 180}, {}, 3)), \
                patch.object(quality.qa_subtitles, "check"):
            report = quality.run("submit", quality.load_config(self.manifest, "submit"))
        self.assertTrue({"form.tags", "form.covers", "rights", "reviews", "source.quality"}
                        <= {i["code"] for i in report["errors"]})

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg")
    def test_build_register_publish(self):
        def run(*args):
            subprocess.run(args, cwd=self.path, check=True, capture_output=True)

        for width, name in [(240, "home"), (320, "wide")]:
            run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=s={width}x180",
                "-frames:v", "1", name + ".png")
        run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=3",
            "-f", "lavfi", "-i", "sine=d=3", "-c:a", "aac", "source.mp4")
        (self.path / "a.srt").write_text("1\n00:00:00,300 --> 00:00:02,500\nGood day.\n", encoding="utf-8")
        cmd = [sys.executable, "-X", "utf8", str(SUB)]
        run(*cmd, "prepare", "a.srt", "translation.json")
        draft = quality.read(self.path / "translation.json")
        draft["rows"][0]["zh"] = "大家好。"
        (self.path / "translation.json").write_text(json.dumps(draft), encoding="utf-8")
        run(*cmd, "build", "a.srt", "translation.json", "source.mp4", "final")
        self.write_config()
        rec = dict(id="example", status="提交中", track="历史补档", source=URL, date="2000-01-01")
        with self.assertRaises(ValueError):
            history.gate(rec, dict(rec, status="制作中"), None)
        with self.assertRaisesRegex(ValueError, "历史补档"):
            history.gate(rec, dict(rec, status="制作中"), self.manifest)
        rec["track"] = "最新访谈"
        history.gate(rec, dict(rec, status="制作中"), self.manifest)
        self.assertTrue(rec["qa_required"])
        rec.update(status="已送审", bv=BV)
        pub = dict(rec, status="已发布")
        with self.assertRaises(ValueError):
            history.gate(pub, rec, None)
        self.cfg.update(bv=BV, playback_checked=True, public=dict(
            bvid=BV, cid=123, state=0, title=self.meta["title"], desc=self.meta["description"],
            duration=3, owner=dict(name="示例", mid=123), copyright=2, pubdate=946684800))
        self.write_config()
        history.gate(pub, rec, self.manifest)
        self.assertEqual(pub["first_published"], "2000-01-01T08:00:00+08:00")
        with self.assertRaises(ValueError):
            history.gate(dict(pub, first_published="2000-01-02T08:00:00+08:00"), pub, None)

    def test_news_receipt(self):
        cfg = dict(duration=2, source=URL, news=dict(title="测试", station="示例台", air_date="2000-01-01",
                   start=1, end=3, event="example", region="地区", language="en", program_id="sample",
                   caption="测试 示例台 2000-01-01 " + URL), ledger=[])
        errors = []
        quality.news(cfg, lambda k, _: errors.append(k))
        self.assertFalse(errors)
        cfg["ledger"] = [dict(cfg["news"], message_id="2")]
        quality.news(cfg, lambda k, _: errors.append(k))
        self.assertIn("news.duplicate", errors)

    def test_notification(self):
        seen = dict(cid=3, title="标题", desc="简介", telegram_message_id="5")
        public = dict(seen, bvid=BV, state=0, owner=dict(mid=123))
        ledger = dict(group_name="播报群", group_url=URL, reported={BV: seen})
        text = "新视频\nhttps://www.bilibili.com/video/" + BV + "/\n频道播报"
        errors = []

        def check(sent=None):
            operations.notify(public, ledger, "123", "播报群", URL, text, sent,
                              lambda k, _: errors.append(k))

        check("5")
        self.assertFalse(errors)
        check()
        self.assertIn("notify.duplicate", errors)
        public["cid"] = 4
        errors.clear()
        check()
        self.assertEqual(errors, ["notify.message"])
        check("5")
        self.assertIn("notify.receipt", errors)
