from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.interaction_ledger import Ledger


BV = "BV0000000000"
OTHER = "BV0000000001"
COUNTS = dict(like=5, coin=2, favorite=3, share=10)
SCOPE = "account:group"


class LedgerTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state" / "ledger.db"
        self.book = Ledger(self.path, SCOPE)
        self.addCleanup(lambda: self.book.close())
        self.start = self.book.baseline_at

    def reopen(self):
        self.book.close()
        self.book = Ledger(self.path, SCOPE)

    def take(self, message_id):
        item = self.book.next()
        self.assertEqual(item["status"], "pending")
        self.assertIn(item["marker"], item["text"])
        self.assertTrue(self.book.sending(item["id"]))
        self.book.sent(item["id"], message_id)
        return item

    def test_scope_and_seed_persist(self):
        self.assertFalse(self.book.seeded("reposts"))
        self.book.seed("reposts")
        self.book.seed("reposts")
        self.reopen()
        self.assertTrue(self.book.seeded("reposts"))
        self.assertFalse(self.book.seeded("other"))
        self.assertEqual(self.book.baseline_at, self.start)
        for scope in (" ", "other:group", "account:other"):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                Ledger(self.path, scope)

    def test_no_history_or_repeat_after_restart(self):
        for key, at in enumerate((0, None, self.start - 1, self.start)):
            self.book.record_event("repost", str(key), BV, "旧稿", at)
            self.book.record_event("repost", str(key), BV, "旧稿", self.start + 1)
        self.assertIsNone(self.book.next())
        self.book.record_event("repost", "fresh", BV, "样例", self.start + 1, "小明", "123")
        first = self.book.next()
        self.reopen()
        self.book.record_event("repost", "fresh", BV, "新标题", self.start + 2)
        self.assertEqual(self.take(1), first)
        self.assertIn("转发", first["text"])
        self.assertIn("小明", first["text"])
        self.assertIn("https://space.bilibili.com/" + "123", first["text"])
        self.assertIn(f"https://www.bilibili.com/video/{BV}/", first["text"])
        self.reopen()
        self.book.record_event("repost", "fresh", BV, "样例", self.start + 1)
        self.assertIsNone(self.book.next())

    def test_high_water_and_separate_count_messages(self):
        self.book.record_counts(BV, "样例", COUNTS, self.start + 1)
        self.book.record_counts(OTHER, "另一条", dict(COUNTS, favorite=999), self.start + 1)
        self.book.record_counts(BV, "样例", dict(COUNTS, favorite=2), self.start + 2)
        self.reopen()
        self.book.record_counts(BV, "样例", dict(COUNTS, like=10, coin=20), self.start + 3)
        self.book.record_counts(BV, "样例", dict(COUNTS, favorite=999), self.start + 2)
        self.assertIsNone(self.book.next())
        for _ in range(2):
            self.book.record_counts(BV, "样例", dict(COUNTS, favorite=5, share=11), self.start + 4)
        self.assertEqual(self.book.counts(), dict(videos=2, pending=3, sending=0, sent=0))
        rows = [self.take(i) for i in range(1, 4)]
        self.assertEqual(len({row["marker"] for row in rows}), 3)
        for row, label in zip(rows, ("收藏", "收藏", "分享")):
            self.assertIn(label + "计数 +1", row["text"])
            self.assertIn("发现时间", row["text"])
            self.assertNotRegex(row["text"], r"space\.bilibili|转发|用户|点赞|投币")
        self.reopen()
        self.book.record_counts(BV, "样例", dict(COUNTS, favorite=5, share=11), self.start + 5)
        self.assertIsNone(self.book.next())

    def test_invalid_snapshot_does_not_create_or_advance_baseline(self):
        for snapshot in [None, {}, *[dict(COUNTS, favorite=v) for v in (-1, 0.0, False, "3", None, 2**64)]]:
            with self.subTest(snapshot=snapshot), self.assertRaises(ValueError):
                self.book.record_counts(BV, "样例", snapshot, self.start)
        self.assertEqual(self.book.counts()["videos"], 0)
        self.book.record_counts(BV, "样例", COUNTS, self.start)
        with self.assertRaises(ValueError):
            self.book.record_counts(BV, "样例", dict(COUNTS, share=20, coin=None), self.start + 1)
        self.book.record_counts(BV, "样例", dict(COUNTS, share=11), self.start + 2)
        self.assertEqual(self.book.counts()["pending"], 1)

    def test_predeployment_snapshots_only_raise_baseline(self):
        self.book.record_counts(BV, "样例", COUNTS, self.start - 1)
        for at in (self.start, self.start + 1):
            self.book.record_counts(BV, "样例", dict(COUNTS, share=100), at)
        self.assertIsNone(self.book.next())
        self.book.record_counts(BV, "样例", dict(COUNTS, share=101), self.start + 2)
        self.assertEqual(self.book.counts()["pending"], 1)

    def test_interruption_rolls_back_whole_snapshot(self):
        self.book.record_counts(BV, "样例", COUNTS, self.start)
        newer = dict(COUNTS, share=12)
        with patch("scripts.interaction_ledger.secrets.token_hex", side_effect=["abc", OSError()]):
            with self.assertRaises(OSError):
                self.book.record_counts(BV, "样例", newer, self.start + 1)
        self.reopen()
        self.assertIsNone(self.book.next())
        self.book.record_counts(BV, "样例", newer, self.start + 2)
        self.assertEqual(self.book.counts()["pending"], 2)

    def test_coin_income_and_printable_name(self):
        name = "一位普通的测试观众_1234567890🎤"
        for kind in ("like", "coin"):
            self.book.record_event(kind, "same", BV, "样例", self.start + 1, name, "123", "0.1")
        like = self.take(1)["text"]
        coin = self.take(2)["text"]
        self.assertIn("点赞", like)
        self.assertIn(name, like)
        self.assertNotIn("收入", like)
        self.assertIn("投币", coin)
        self.assertIn("硬币收入 0.1", coin)
        self.assertNotIn("投了", coin)

    def test_hostile_text_cannot_add_links_mentions_or_lines(self):
        self.book.record_event("like", "a", BV, "标题\r\n@admin\u202e https://example.org点此 " + "长" * 500,
                               self.start + 1, "@someone\nsite.example\x00", "12/other")
        text = self.take(1)["text"]
        self.assertNotRegex(text, r"@|\r|\u202e|\x00|example\.org|site\.example|space\.bilibili")
        self.assertEqual(text.count("https://"), 1)
        self.assertEqual(len(text.splitlines()), 6)
        self.assertLess(len(text), 300)

    def test_uncertain_delivery_recovery_and_safe_retry(self):
        for key in ("first", "second"):
            self.book.record_event("like", key, BV, "样例", self.start + 1)
        first = self.book.next()
        self.assertTrue(self.book.sending(first["id"]))
        self.reopen()
        self.assertEqual(self.book.next(), dict(first, status="sending"))
        self.assertFalse(self.book.sending(first["id"]))
        second = self.book.next(skip_sending=True)
        self.assertNotEqual(second["id"], first["id"])
        self.assertTrue(self.book.sending(second["id"]))
        self.assertIsNone(self.book.next(skip_sending=True))
        self.book.retry(second["id"])
        self.assertEqual(self.book.next(skip_sending=True), second)
        self.book.sent(first["id"], 7)
        self.book.sent(first["id"], "7")
        self.book.retry(first["id"])
        with self.assertRaises(ValueError):
            self.book.sent(first["id"], 8)
        self.assertTrue(self.book.sending(second["id"]))
        with self.assertRaises(sqlite3.IntegrityError):
            self.book.sent(second["id"], 7)
        self.book.sent(second["id"], 8)
        self.assertEqual(self.book.counts(), dict(videos=0, pending=0, sending=0, sent=2))

    def test_rotate_outstanding_receipt_checks(self):
        for key in ("first", "second"):
            self.book.record_event("like", key, BV, "样例", self.start + 1)
            self.book.sending(self.book.next(skip_sending=True)["id"])
        self.assertEqual([self.book.next()["id"] for _ in range(4)], [1, 2, 1, 2])

    def test_second_connection_cannot_claim_same_message(self):
        peer = Ledger(self.path, SCOPE)
        self.addCleanup(peer.close)
        for book in (self.book, peer):
            book.record_event("like", "one", BV, "样例", self.start + 1)
        item = peer.next()
        self.assertTrue(self.book.sending(item["id"]))
        self.assertFalse(peer.sending(item["id"]))
        self.assertIsNone(peer.next(skip_sending=True))
