import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock
from datetime import datetime

from scripts.interaction_bili import Interactions, CHINA, coin_events, moment, Public
from scripts.interaction_ledger import Ledger
from scripts.interaction_monitor import interval, send_one
from scripts.interaction_telegram import BeforeSendError

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

BV = "BV0000000000"
VIDEOS = {BV: "演示标题"}
NOW = datetime(2025, 1, 1, 0, 1, tzinfo=CHINA)


class SourceTests(unittest.TestCase):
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


class DeliveryTests(unittest.TestCase):
    def test_retry_then_reconcile_never_resend(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = Ledger(Path(tmp) / "test.db", "scope")
            try:
                book.record_event("like", "k", BV, "标题", time.time() + 1, "用户", "42")
                source = Mock()
                responses = iter([BeforeSendError(), RuntimeError(), None, "24"])
                def deliver(_body, _marker, *, before_enter, reconcile_only):
                    result = next(responses)
                    if isinstance(result, BeforeSendError):
                        raise result
                    if not reconcile_only:
                        self.assertTrue(before_enter())
                    if isinstance(result, RuntimeError):
                        raise result
                    return result
                source.deliver.side_effect = deliver
                with self.assertRaises(BeforeSendError):
                    send_one(source, book)
                self.assertEqual(book.next()["status"], "pending")
                with self.assertRaises(RuntimeError):
                    send_one(source, book)
                self.assertEqual(send_one(source, book), "unconfirmed")
                self.assertEqual(send_one(source, book, reconcile=False), "empty")
                self.assertEqual(send_one(source, book), "confirmed")
                self.assertEqual([call.kwargs["reconcile_only"] for call in source.deliver.call_args_list],
                                 [False, False, True, True])
                self.assertEqual(book.counts()["sent"], 1)
            finally:
                book.close()
