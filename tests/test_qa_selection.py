from datetime import datetime
import unittest

from scripts.qa_selection import selection


def submission(bv, day, event="2024-02-29"):
    return {"bv": bv, "date": event, "status": "已发布",
            "first_published": f"2024-04-{day:02}T12:00:00+08:00"}


class SelectionTests(unittest.TestCase):
    def test_calendar_cutoff_beijing_leap_and_year_boundary(self):
        first = submission("a", 30)
        first["first_published"] = "2024-04-29T16:00:00Z"
        second = submission("b", 30, "2024-02-28")
        third = dict(submission("c", 10), first_published="2024-01-30T19:00:00Z",
                     date="2023-11-30")
        fourth = dict(submission("d", 10), first_published="2024-01-30T19:00:00Z",
                      date="2023-11-29")
        result = selection([first, second, third, fourth], {})
        self.assertEqual(result["recent_bvs"], ["a", "c"])
        self.assertEqual(result["older_bvs"], ["b", "d"])
        self.assertEqual(result["first_published"], 4)

    def test_before_exclusive_hidden_then_new_publication(self):
        hidden = {"bv": "h", "status": "已搁置", "date": "2001-01-01",
                  "submission_updates": [{"status": "已发布", "at": "2024-04-10T09:00:00+08:00"},
                                         {"status": "已发布", "at": "2024-04-01T03:00:00+08:00"}]}
        records = [submission(str(day), day) for day in range(10, 0, -1)] + [hidden]
        at = datetime.fromisoformat("2024-04-10T04:00:00+00:00")
        before = selection(records, {}, before=at)
        self.assertEqual(before["recent"], 9)
        self.assertEqual(before["older_bvs"], ["h"])
        now = selection(records, {})
        self.assertEqual(now["recent"], 10)
        self.assertEqual(now["recent_bvs"][-1], "1")
        with self.assertRaises(ValueError):
            selection(records, {}, before=at.replace(tzinfo=None))

    def test_dedup_replacements_and_derived(self):
        parent = submission("a", 1)
        parent["derived_submissions"] = {"clip": {"bv": "b", "status": "已发布"}}
        later = submission("a", 15, "2022-02-01")
        overrides = {"b": {"first_published": "2024-04-02T10:00:00+08:00"}}
        result = selection([later, parent], overrides)
        self.assertEqual(result["recent_bvs"], ["b", "a"])
        self.assertEqual(result["first_published"], 2)
        self.assertEqual(result["missing"], [])

    def test_recorded_date_wins_and_known_delay_does_not_count(self):
        records = [submission(bv, 20) for bv in ("a", "b", "c")]
        overrides = {"a": {"recorded_date": "2023-12-31", "date_basis": "premiere"},
                     "b": {"date_basis": "premiere"}, "c": {"early_recording": True}}
        result = selection(records, overrides)
        self.assertEqual(result["recent_bvs"], ["b"])
        self.assertEqual(result["premiere_bvs"], ["b"])
        self.assertEqual(result["delayed_bvs"], ["c"])
        self.assertEqual(result["older_bvs"], ["c", "a"])

    def test_no_guessing_naive_or_missing_dates(self):
        records = [dict(submission("a", 2), first_published="2024-04-02T00:00:00"),
                   submission("b", 3, None), submission("c", 4, "2025-01-01"),
                   {"bv": "d", "status": "已送审"},
                   dict(submission("e", 6), track="其他历史项目")]
        result = selection(records, {})
        self.assertEqual(set(result["missing"]), {"a", "b", "c"})
        self.assertEqual(result["first_published"], 2)
        self.assertEqual(result["recent"] + len(result["older_bvs"]), 0)
