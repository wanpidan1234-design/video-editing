from pathlib import Path
import json
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.interaction_ledger import Ledger


BV = "BV0000000000"
OTHER = "BV0000000001"
COUNTS = dict(like=5, coin=2, favorite=3, share=10)
SCOPE = "42"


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

    def rows(self):
        return list(self.book._db.execute("SELECT * FROM events ORDER BY id"))

    def test_scope_and_seed_persist(self):
        self.assertFalse(self.book.seeded("reposts"))
        self.book.seed("reposts")
        self.book.seed("reposts")
        self.reopen()
        self.assertTrue(self.book.seeded("reposts"))
        self.assertFalse(self.book.seeded("other"))
        self.assertEqual(self.book.baseline_at, self.start)
        for scope in (" ", "43"):
            with self.assertRaises(ValueError):
                Ledger(self.path, scope)

    def test_no_history_or_repeat_after_restart(self):
        for key, at in enumerate((0, None, self.start - 1, self.start)):
            self.book.record_event("repost", str(key), BV, "旧稿", at)
            self.book.record_event("repost", str(key), BV, "旧稿", self.start + 1)
        self.assertFalse(self.rows())
        self.book.record_event("repost", "fresh", BV, "样例", self.start + 1, "小明", "123")
        self.reopen()
        self.book.record_event("repost", "fresh", BV, "新标题", self.start + 2)
        row, = self.rows()
        self.assertEqual((row["kind"], row["title"], row["uid"], row["name"]),
                         ("repost", "样例", "123", "小明"))

    def test_high_water_and_separate_increments(self):
        self.book.record_counts(BV, "样例", COUNTS, self.start + 1)
        self.book.record_counts(OTHER, "另一条", dict(COUNTS, favorite=999), self.start + 1)
        self.book.record_counts(BV, "样例", dict(COUNTS, favorite=2), self.start + 2)
        self.reopen()
        self.book.record_counts(BV, "样例", dict(COUNTS, like=10, coin=20), self.start + 3)
        self.book.record_counts(BV, "样例", dict(COUNTS, favorite=999), self.start + 2)
        self.assertFalse(self.rows())
        for _ in range(2):
            self.book.record_counts(BV, "样例", dict(COUNTS, favorite=5, share=11), self.start + 4)
        self.assertEqual(self.book.counts(), dict(videos=2, events=3))
        self.assertEqual([r["kind"] for r in self.rows()], ["favorite", "favorite", "share"])
        self.assertFalse(any(r["name"] or r["uid"] for r in self.rows()))

    def test_invalid_snapshot_does_not_create_or_advance_baseline(self):
        for snapshot in [None, {}, *[dict(COUNTS, favorite=v) for v in (-1, 0.0, False, "3", None, 2**64)]]:
            with self.subTest(snapshot=snapshot), self.assertRaises(ValueError):
                self.book.record_counts(BV, "样例", snapshot, self.start)
        self.assertEqual(self.book.counts()["videos"], 0)
        self.book.record_counts(BV, "样例", COUNTS, self.start)
        with self.assertRaises(ValueError):
            self.book.record_counts(BV, "样例", dict(COUNTS, share=20, coin=None), self.start + 1)
        self.book.record_counts(BV, "样例", dict(COUNTS, share=11), self.start + 2)
        self.assertEqual(self.book.counts()["events"], 1)

    def test_predeployment_snapshots_only_raise_baseline(self):
        self.book.record_counts(BV, "样例", COUNTS, self.start - 1)
        for at in (self.start, self.start + 1):
            self.book.record_counts(BV, "样例", dict(COUNTS, share=100), at)
        self.assertFalse(self.rows())
        self.book.record_counts(BV, "样例", dict(COUNTS, share=101), self.start + 2)
        self.assertEqual(len(self.rows()), 1)

    def test_interruption_rolls_back_whole_snapshot(self):
        self.book.record_counts(BV, "样例", COUNTS, self.start)
        newer = dict(COUNTS, share=12)
        self.book._db.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON events
            WHEN (SELECT count(*) FROM events)>0 BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.book.record_counts(BV, "样例", newer, self.start + 1)
        self.reopen()
        self.assertFalse(self.rows())
        self.book._db.execute("DROP TRIGGER fail_second")
        self.book.record_counts(BV, "样例", newer, self.start + 1)
        self.assertEqual(len(self.rows()), 2)

    def test_coin_income_and_name(self):
        for kind in ("like", "coin"):
            self.book.record_event(kind, "same", BV, "样例", self.start + 1, "观众", "123", "0.1")
        like, coin = self.rows()
        self.assertEqual((like["name"], like["amount"]), ("观众", ""))
        self.assertEqual((coin["name"], coin["uid"], coin["amount"]), ("", "", "0.1"))

    def test_upgrade_preserves_old_data_once_including_unsent(self):
        db = self.book._db
        self.book.seed("original")
        uid = "123"
        with db:
            db.execute("UPDATE settings SET scope=?", (json.dumps([SCOPE, "room", "test"]),))
            db.execute("CREATE TABLE outbox(id INTEGER PRIMARY KEY, text TEXT, status TEXT)")
            for i, (status, first) in enumerate([
                ("sent", f"新点赞\n名字\nhttps://space.bilibili.com/{uid}"),
                ("sending", "新投币（硬币收入 0.1）"),
                ("pending", "收藏计数 +1"),
            ]):
                body = (f"B站 · {first}\n《标题》\nhttps://www.bilibili.com/video/{BV}/\n"
                        "记录时间 2025-03-01 08:00:00（北京时间）\nHDsample")
                db.execute("INSERT INTO outbox VALUES (?,?,?)", (i, body, status))
        with self.assertRaises(ValueError):
            Ledger(self.path, "43")
        self.reopen()
        self.reopen()
        self.assertTrue(self.book.seeded("original"))
        self.assertEqual(self.book.baseline_at, self.start)
        like, coin, favorite = self.rows()
        self.assertEqual((like["uid"], like["name"], like["at"]), (uid, "名字", 1740787200))
        self.assertEqual(coin["amount"], "0.1")
        self.assertEqual(favorite["kind"], "favorite")
        self.assertFalse(self.book._db.execute("SELECT 1 FROM sqlite_master WHERE name='outbox'").fetchone())
        self.assertEqual(self.book._db.execute("SELECT count(*) FROM archived_notifications").fetchone()[0], 3)
