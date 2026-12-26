import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from datetime import datetime

from scripts.interaction_bili import Interactions, CHINA, coin_events, moment, Public
from scripts import interaction_monitor as monitor
from scripts.interaction_monitor import interval

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

BV = "BV0000000000"
VIDEOS = {BV: "演示标题"}
NOW = datetime(2025, 1, 1, 0, 1, tzinfo=CHINA)


class SourceTests(unittest.TestCase):
    def test_local_monitor_needs_only_bili_account(self):
        with patch.object(monitor, "read", return_value={"expected_uid": 42}) as read:
            self.assertEqual(monitor.settings(), "42")
            read.assert_called_once_with(monitor.WORK / "qa-settings.json")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(monitor, "STATE", root), patch.object(monitor, "DB", root / "test.db"), \
                    patch.object(monitor, "settings", return_value="42"), \
                    patch("sys.argv", ["interaction_monitor.py", "summary"]):
                self.assertEqual(monitor.main(), 0)
                self.assertIn("暂无互动记录", (root / "汇总.html").read_text(encoding="utf-8"))

    def test_china_time(self):
        self.assertEqual(moment("今天 00:01\n删除该通知", NOW), NOW.timestamp())
        self.assertEqual(moment("昨天 23:59", NOW), NOW.timestamp() - 120)
        self.assertEqual(moment("2024年12月31日 23:59", NOW), NOW.timestamp() - 120)
        self.assertIsNone(moment("时间未知", NOW))

    def test_coin_rows(self):
        valid = f"2025-01-01 00:01:00\n\t0.1\n给视频 {BV} 打赏"
        rows = [valid, "2025-01-01 00:01:00 1 登录奖励", valid.replace(BV, "BV0000000001"), valid]
        items = list(coin_events(rows, VIDEOS))
        self.assertEqual(len(items), 2)
        self.assertNotEqual(items[0][1], items[1][1])
        self.assertEqual(items[0][4:], (NOW.timestamp(), "", "", "0.1"))

    def test_invalid_owner_or_incomplete_stat(self):
        public = Public("123")
        public.session = Mock()
        data = dict(bvid=BV, owner={"mid": 456}, state=0, stat={})
        public.session.get.return_value.json.return_value = dict(code=0, data=data)
        with self.assertRaises(ValueError):
            public.fetch(BV)
        data["owner"]["mid"] = 123
        with self.assertRaises(KeyError):
            public.fetch(BV)
        self.assertEqual(interval(99, 1, 100), 20)
        self.assertEqual(interval(1, 501, 500000), 20)
        self.assertEqual(interval(1, 10, 500000), 120)

    @unittest.skipUnless(sync_playwright, "Playwright is optional")
    def test_visible_like_and_income(self):
        owner, viewer = "12", "42"
        header = f'<header><a href="//space.bilibili.com/{owner}">owner</a></header>'
        like = f"""
          <div class="interaction-item">
            <button class="interaction-item__action" onclick="document.querySelector('section').hidden=false">赞了我的视频</button>
            <div class="interaction-item__metadata">今天 00:00</div>
          </div>
          <section hidden>
            <div>视频：演示标题</div>
            <div class="love-item"><a class="love-item__uname" href="//space.bilibili.com/{viewer}">观众</a>
              <div>赞了我</div><div>今天 00:00</div></div>
          </section>"""
        coin = f"""<table><tr><td>时间</td><td>变化</td><td>原因</td></tr>
            <tr><td>2025-01-01 00:01:00</td><td>0.1</td><td>给视频 {BV} 打赏</td></tr></table>"""

        def serve(route):
            body = coin * 2 if "account.bilibili.com/" in route.request.url else like
            route.fulfill(content_type="text/html; charset=utf-8", body=header + body)

        with sync_playwright() as pw:
            exe = os.environ.get("TEST_CHROMIUM")
            if not exe and not Path(pw.chromium.executable_path).exists():
                self.skipTest("No test browser")
            with pw.chromium.launch(executable_path=exe) as browser:
                ctx = browser.new_context(offline=True)
                ctx.route("**/*", serve)
                feeds = Interactions(ctx, "12")
                ledger = Mock(baseline_at=0)
                self.assertEqual(feeds.coins(VIDEOS, ledger), 1)
                self.assertEqual(feeds.likes(VIDEOS, ledger), 1)
                self.assertEqual(ledger.record_event.call_count, 2)
                self.assertEqual(ledger.record_event.call_args.args[5:], ("观众", "42"))
                feeds.likes(VIDEOS, ledger)
                self.assertEqual(ledger.record_event.call_count, 2)
                ledger.reset_mock()
                ledger.baseline_at = time.time()
                Interactions(ctx, "12").likes(VIDEOS, ledger)
                ledger.record_event.assert_not_called()
