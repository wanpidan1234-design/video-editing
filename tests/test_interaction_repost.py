import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import interaction_repost as repost

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


BV = "BV0000000000"
OTHER = "BV0000000001"
VIDEOS = {BV: "示例", OTHER: "新投稿"}


class Ledger:
    def __init__(self):
        self.seeds = set()
        self.events = {}

    def seeded(self, key):
        return key in self.seeds

    def seed(self, key):
        self.seeds.add(key)

    def record_event(self, kind, key, bv, title, at, name, uid):
        self.events.setdefault((kind, key), (bv, title, bool(at), name, uid))


class RepostTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "state.json"
        self.ledger = Ledger()

    def scan(self, counts, details):
        feed = repost.Reposts(None, "1", self.path)
        cards = ((bv, count, bv) for bv, count in counts.items())
        with patch.object(feed, "_cards", return_value=cards), patch.object(
                repost, "_reactions", side_effect=lambda bv, _: details[bv]):
            return feed.scan(VIDEOS, self.ledger)

    def test_zero_reposts_then_new_user_and_new_video_after_restart(self):
        self.assertEqual(self.scan({BV: 0}, {}), 1)
        self.assertEqual(self.scan({BV: 1, OTHER: 1}, {
            BV: ("11", [("甲", "2")]), OTHER: ("12", [("乙", "3")])
        }), 2)
        self.assertEqual(self.scan({BV: 1, OTHER: 1}, {}), 2)
        self.assertCountEqual(self.ledger.events.values(), [
            (BV, "示例", True, "甲", "2"), (OTHER, "新投稿", False, "乙", "3")])
        self.assertNotIn("甲", self.path.read_text(encoding="utf-8"))

    def test_retry_before_and_after_first_complete_read(self):
        self.assertEqual(self.scan({BV: 1}, {BV: None}), 0)
        self.assertFalse(self.ledger.seeds)
        old = ("同名", "2")
        self.assertEqual(self.scan({BV: 1}, {BV: ("11", [old])}), 1)
        self.assertEqual(self.scan({BV: 2}, {BV: None}), 0)
        self.assertEqual(self.scan({BV: 2}, {BV: ("11", [old, ("同名", "3")])}), 1)
        self.assertCountEqual(self.ledger.events.values(), [
            (BV, "示例", False, "同名", "2"), (BV, "示例", True, "同名", "3")])

    def test_different_post_or_missing_ledger_reseeds(self):
        self.scan({BV: 2}, {BV: ("11", [("甲", "2"), ("乙", "3")])})
        self.scan({BV: 1}, {BV: ("12", [("乙", "3")])})
        self.assertEqual(len(self.ledger.events), 3)
        self.assertFalse(any(event[2] for event in self.ledger.events.values()))
        self.ledger = Ledger()
        self.scan({BV: 1}, {BV: ("12", [("乙", "3")])})
        self.assertEqual(list(self.ledger.events.values()), [(BV, "示例", False, "乙", "3")])

    @unittest.skipUnless(sync_playwright, "Playwright is optional")
    def test_offline_feed_and_reaction_pages(self):
        count = "转发"
        opened = []

        def route(handler):
            url = handler.request.url
            if url.endswith("/dynamic"):
                body = f"""
                    <div class="bili-dyn-item__main">
                        <a class="bili-dyn-card-video" href="//www.bilibili.com/video/{BV}/"></a>
                        <span class="bili-dyn-action forward">{count}</span>
                        <button class="bili-dyn-time" onclick="window.open('https://t.bilibili.com/11')">昨天</button>
                    </div>"""
            elif url.endswith("/11"):
                opened.append("post")
                body = """
                    <button onclick="document.querySelector('section').hidden=false">赞与转发 2</button>
                    <section hidden>
                        <div class="reaction-item" style="margin-top:2000px">
                            <span class="reaction-item__action">赞了</span>
                        </div>
                    </section>
                    <script>
                        window.onscroll = () => {
                            window.onscroll = null;
                            document.querySelector("section").insertAdjacentHTML("beforeend",
                                '<div class="reaction-item"><span class="reaction-item__name">昵称 ' +
                                '<span class="reaction-item__action">转发了</span></span>' +
                                '<a class="reaction-item__face" target="_blank" ' +
                                'href="https://space.bilibili.com/' + '3">头像</a></div>');
                        }
                    </script>"""
            elif url.endswith("/3"):
                opened.append("profile")
                body = "profile"
            else:
                handler.abort()
                return
            handler.fulfill(content_type="text/html; charset=utf-8", body=body)

        with sync_playwright() as pw:
            executable = os.environ.get("TEST_CHROMIUM")
            if not executable and not Path(pw.chromium.executable_path).exists():
                self.skipTest("Chromium is optional")
            with pw.chromium.launch(executable_path=executable) as browser:
                context = browser.new_context()
                context.route("**/*", route)
                feed = repost.Reposts(context, "1", self.path)
                self.assertEqual(feed.scan({BV: "示例"}, self.ledger), 1)
                self.assertFalse(opened)
                count = "   "
                self.assertEqual(feed.scan({BV: "示例"}, self.ledger), 0)
                count = "1"
                for _ in range(2):
                    self.assertEqual(feed.scan({BV: "示例"}, self.ledger), 1)
                self.assertFalse(context.pages)
        self.assertEqual(opened, ["post", "profile"])
        self.assertEqual(list(self.ledger.events.values()), [(BV, "示例", True, "昵称", "3")])
