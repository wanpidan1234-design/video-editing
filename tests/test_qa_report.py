import unittest
from copy import deepcopy

from scripts.qa_report import check


END = "2000-01-02T18:00:00+08:00"
START = "2000-01-01T18:00:00+08:00"
BV = "BV0000000000"
LINK = f"https://www.bilibili.com/video/{BV}/"


def draft():
    return dict(end=END, selection=dict(recent=2, first_published=3), goal_active=False,
                events=[dict(time=START, published=[BV, LINK], updated=[LINK])],
                text="", ledger={"reports": {}})


def run_check(cfg):
    errors, warnings = [], []
    result = check(cfg, lambda code, msg: errors.append(code), lambda code, msg: warnings.append(code))
    return result, errors, warnings


def prepare(cfg):
    result, errors, _ = run_check(cfg)
    assert not errors, errors
    return "\n".join(result["suggested_lines"])


def active():
    cfg = draft()
    stats = dict(view=9, like=8, coin=7, favorite=6, danmaku=0, reply=1)
    cfg["goal_active"] = True
    cfg["snapshot"] = dict(captured=END, complete=True, uid=123, totals=stats,
                           targets={k: 10 for k in stats},
                           videos=[dict(bv=BV, **stats), dict(bv="BV0000000001", unavailable="hidden")])
    cfg["previous"] = dict(captured=START, uid=123, totals=dict(view=7, like=9, coin=7, favorite=0))
    return cfg


class ReportTest(unittest.TestCase):
    def test_ledger_and_links(self):
        cfg = draft()
        cfg["text"] = prepare(cfg)
        self.assertEqual(cfg["text"].count(LINK), 1)
        original = deepcopy(cfg)
        result, errors, warnings = run_check(cfg)
        self.assertEqual(cfg, original)
        self.assertEqual((errors, warnings), ([], []))
        self.assertEqual(result["window"], START + "/" + END)
        cfg["ledger"]["reports"][result["window"]] = {"status": "delivered"}
        cfg["text"] = ""
        self.assertIn("report.duplicate", run_check(cfg)[1])
        cfg["ledger"]["reports"] = {"2000-01-01T10:00Z/2000-01-02T10:00Z": {"status": "delivered"}}
        self.assertIn("report.duplicate", run_check(cfg)[1])

    def test_bad_text(self):
        cfg = draft()
        text = prepare(cfg)
        for old, new in [(LINK, ""), (LINK, LINK + "\n" + LINK), ("66.67%", "60%"),
                         ("目标 70%", "目标 80%"), ("1月1日", "1月2日"), ("新发布 1", "新发布 0"),
                         ("互动目标已到期", "其他"), ("播报", "记录")]:
            with self.subTest(old=old):
                cfg["text"] = text.replace(old, new)
                self.assertTrue(run_check(cfg)[1])

    def test_boundary(self):
        cfg = draft()
        cfg["events"].append(dict(time=END, published=["BV0000000001"]))
        result, errors, _ = run_check(cfg)
        self.assertEqual(result["published"], [BV])
        self.assertIn("report.events", errors)
        for end in ["2000-01-02T06:00", "2000-01-02T06:01:00+08:00"]:
            cfg["end"] = end
            self.assertIn("report.end", run_check(cfg)[1])

    def test_daily_only_and_receipt(self):
        cfg = draft()
        cfg.update(end="2000-01-02T06:00:00+08:00")
        self.assertIn("report.end", run_check(cfg)[1])
        cfg.update(end=END, sent="123")
        self.assertIn("report.receipt", run_check(cfg)[1])
        cfg["ledger"]["reports"][START + "/" + END] = dict(
            telegram_message_id="123", telegram_time=END, status="delivered")
        self.assertEqual(run_check(cfg)[1], [])

    def test_metrics(self):
        cfg = active()
        text = cfg["text"] = prepare(cfg)
        result, errors, warnings = run_check(cfg)
        self.assertEqual((errors, warnings), ([], []))
        self.assertEqual(result["covered"], 1)
        self.assertEqual(result["delta"]["like"], -1)
        self.assertIsNone(result["delta"]["reply"])
        for old, new in [("9/10", "8/10"), ("90.00%", "0%"), ("差1", "差2"), ("变化+2", "变化+20"),
                         ("18:00:00", "18:01:00"), ("1 条公开稿", "2 条公开稿"), ("弹幕", "缺项")]:
            with self.subTest(old=old):
                cfg["text"] = text.replace(old, new)
                self.assertTrue(run_check(cfg)[1])
        cfg["text"] = text
        cfg["snapshot"]["totals"]["view"] += 1
        self.assertIn("report.totals", run_check(cfg)[1])
        cfg["previous"]["uid"] += 1
        self.assertIn("report.previous", run_check(cfg)[1])

    def test_missing_and_backfill(self):
        for snapshot in [None, {"complete": False}, dict(active()["snapshot"], captured=START)]:
            cfg = dict(active(), snapshot=snapshot)
            cfg["text"] = prepare(cfg)
            result, errors, warnings = run_check(cfg)
            self.assertEqual(errors, [])
            self.assertIn("report.missing", warnings)
            self.assertNotIn("totals", result)
            cfg["text"] = cfg["text"].replace("待补采", "播放 0/10")
            self.assertIn("report.missing", run_check(cfg)[1])
        cfg = active()
        cfg["snapshot"]["captured"] = "2000-01-02T18:11:33+08:00"
        cfg["text"] = prepare(cfg)
        self.assertIn("补采", cfg["text"])
        self.assertEqual(run_check(cfg)[1], [])
        cfg["text"] = cfg["text"].replace("1月2日 18:11", "1月1日 18:11")
        self.assertIn("report.captured", run_check(cfg)[1])
