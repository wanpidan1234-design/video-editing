from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.interaction_summary import write_summary


BV = "BV0000000000"
MIDNIGHT = datetime(2024, 1, 1, 16, tzinfo=timezone.utc).timestamp()


class SummaryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "local" / "summary.html"
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE events(id INTEGER PRIMARY KEY, kind TEXT, bv TEXT, title TEXT,
                                at REAL, name TEXT, uid TEXT, amount TEXT);
            CREATE TABLE videos(bv TEXT, likes INTEGER, coins INTEGER,
                                favorite INTEGER, share INTEGER, observed REAL);
        """)

    def add(self, kind, offset=0, bv=BV, title="示例", name="", uid="", amount=""):
        self.db.execute("INSERT INTO events VALUES(NULL, ?, ?, ?, ?, ?, ?, ?)",
                        (kind, bv, title, MIDNIGHT + offset, name, uid, amount))

    def render(self):
        with patch("socket.socket", side_effect=AssertionError("network access")):
            write_summary(self.db, self.path, MIDNIGHT + 60)
        return self.path.read_text(encoding="utf-8")

    def test_empty_and_coverage_only(self):
        self.assertIn("暂无互动记录", self.render())
        self.db.execute("INSERT INTO videos VALUES (?, 9876, 9876, 9876, 9876, 0)", (BV,))
        page = self.render()
        self.assertIn("监测 1 条稿件", page)
        self.assertNotIn("9876", page)
        self.assertEqual(re.findall(r"<td>(.*?)</td>", page), ["0"] * 10)

    def test_beijing_boundaries_and_per_video_counts(self):
        self.add("like", -0.5, title="旧标题")
        self.add("coin", amount="0.2")
        self.add("repost", 30)
        self.add("share", 30)
        self.add("favorite", 60, bv="BV0000000001", title="另一条")
        self.add("like", 61, title="未来")
        page = self.render()
        self.assertIn("入账时间 2024-01-02 00:00:00", page)
        self.assertIn("硬币收入 0.2", page)
        self.assertIn("发现时间 2024-01-02 00:01:00", page)
        self.assertIn("记录时间 2024-01-01 23:59:59", page)
        self.assertNotIn("未来", page)
        self.assertLess(page.index("发现时间"), page.index("入账时间"))
        tables = re.findall(r"<table>(.*?)</table>", page)
        self.assertEqual(len(tables), 3)
        self.assertEqual(re.findall(r"<th scope=\"col\">(.*?)</th>", tables[0]),
                         ["点赞", "投币", "收藏", "分享", "转发"])
        counts = [[int(n) for n in re.findall(r"<td>(.*?)</td>", t)] for t in tables]
        self.assertEqual(counts[0], [0, 1, 1, 1, 1, 1, 1, 1, 1, 1])
        self.assertCountEqual(counts[1:], [[0, 0, 1, 0, 0] * 2, [0, 1, 0, 1, 1, 1, 1, 0, 1, 1]])

    def test_escaped_text_and_only_valid_bilibili_links(self):
        uid = "123"
        self.add("like", name='<script>"&', title="甲 <img> 乙", uid=uid)
        self.add("coin", bv='"><iframe>', uid='"><script>', amount="<script>")
        page = self.render()
        self.assertIn("&lt;script&gt;&quot;&amp;", page)
        self.assertIn("甲 &lt;img&gt; 乙", page)
        self.assertNotRegex(page, r"<(?:script|iframe|img|link)\b|@import|url\(")
        self.assertEqual(set(re.findall(r'href="([^"]*)"', page)),
                         {f"https://www.bilibili.com/video/{BV}/", f"https://space.bilibili.com/{uid}"})

    def test_recent_limit_does_not_cap_totals(self):
        self.add("repost", name="最早")
        for offset in range(1, 51):
            self.add("repost", offset, name="稍后")
        page = self.render()
        self.assertNotIn("最早", page)
        self.assertEqual(page.count("稍后"), 50)
        self.assertIn("<td>51</td>", page)

    def test_replace_failure_preserves_previous_page(self):
        previous = self.render()
        self.add("like")
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.render()
        self.assertEqual(self.path.read_text(encoding="utf-8"), previous)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertNotEqual(self.render(), previous)
