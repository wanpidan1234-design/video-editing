import io
import json
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import scan_changes as scan


RSS = "https://example.org/news"
BV = "BV0000000000"
OTHER = "BV0000000001"
OLD = ["old", "yesterday", None]
NEW = ["new", "today", None]
VERSION = dict(cid=1, title="private title", desc="long description")


def video(bv=BV, mid=123, **updates):
    data = dict(VERSION, state=0, owner={"mid": mid}, bvid=bv, stat={"view": 999})
    data.update(updates)
    return json.dumps(dict(code=0, data=data)).encode()


class ScanTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name) / "work"
        self.work.mkdir()
        root = patch.object(scan, "WORK", self.work)
        root.start()
        self.addCleanup(root.stop)
        self.write("feeds.json", {RSS: [OLD]})
        self.write("qa-settings.json", {"expected_uid": "123"})
        self.write("telegram-video-reports.json", {"reported": {
            BV: dict(VERSION, cid="1", stat={"view": 10}, telegram_message_id="secret")}})
        self.responses = {
            RSS: b"<rss><channel><item><title>old</title><pubDate>yesterday</pubDate>"
                 b"</item></channel></rss>",
            scan.VIEW + BV: video(),
        }

    def write(self, name, data):
        (self.work / name).write_text(json.dumps(data), encoding="utf-8-sig")

    def read(self, name):
        return json.loads((self.work / "changes" / f"{name}.json").read_text(encoding="utf-8"))

    def invoke(self, expected=0):
        def fetch(url):
            if url not in self.responses:
                raise TimeoutError("secret")
            return self.responses[url]

        output = io.StringIO()
        args = [str(self.work / "feeds.json"), str(self.work / "changes")]
        with patch.object(scan, "fetch", fetch), redirect_stdout(output):
            self.assertEqual(scan.main(args), expected)
        for value in ("secret", VERSION["desc"], VERSION["title"], "123"):
            self.assertNotIn(value, output.getvalue())
        return output.getvalue()

    def test_legacy_null_link_and_statistics_only(self):
        self.invoke()
        self.assertEqual(self.read("changes"), {"feeds": {}, "public": {}})
        self.assertEqual(self.read("feeds"), {RSS: [OLD]})
        self.assertTrue(self.read("public")[BV]["author_ok"])
        self.assertNotIn("stat", self.read("public")[BV])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.invoke()
        self.assertEqual(self.read("feeds"), {RSS: [OLD]})

    def test_partial_failure_and_changes(self):
        missing, empty, start = (RSS + s for s in ("/missing", "/empty", "/start"))
        self.write("feeds.json", {missing: [OLD], empty: [OLD], RSS: [OLD], start: []})
        self.responses[empty] = b"<rss><channel/></rss>"
        self.responses[RSS] = self.responses[start] = (
            b"<rss><channel><item><title>new</title><pubDate>today</pubDate></item>"
            b"</channel></rss>")
        self.write("telegram-video-reports.json", {"reported": {BV: VERSION, OTHER: VERSION}})
        self.responses[scan.VIEW + BV] = video(mid=987)
        self.responses[scan.VIEW + OTHER] = video(OTHER, cid=2, title="edited", desc="")
        out = self.invoke(1)
        self.assertNotIn("987", out)
        self.assertEqual(set(self.read("errors")["feeds"]), {missing, empty})
        self.assertIn(BV, self.read("errors")["public"])
        self.assertNotIn(BV, self.read("public"))
        self.assertEqual(self.read("feeds"), {missing: [OLD], empty: [OLD], RSS: [NEW], start: [NEW]})
        self.assertEqual(self.read("changes"), {
            "feeds": {RSS: dict(added=[NEW], removed=[OLD]), start: dict(added=[NEW], removed=[])},
            "public": {OTHER: ["cid", "title", "desc"]}})

    def test_nonpublic_and_wrong_video(self):
        self.write("telegram-video-reports.json", {"reported": {BV: VERSION, OTHER: VERSION}})
        self.responses[scan.VIEW + BV] = video(state=-1)
        self.responses[scan.VIEW + OTHER] = video()
        self.invoke(1)
        self.assertEqual(set(self.read("errors")["public"]), {BV, OTHER})
        self.assertEqual(self.read("public"), {})

    def test_older_tail_is_separate_from_new_head(self):
        self.responses[RSS] = self.responses[RSS].replace(
            b"</channel>", b"<item><title>archive</title></item></channel>")
        self.invoke()
        self.assertEqual(self.read("changes")["feeds"][RSS], {"tail": [["archive", None, None]]})
        self.assertEqual(len(self.read("feeds")[RSS]), 2)

    def test_new_head_and_older_tail_can_appear_together(self):
        tail = ["archive", None, None]
        self.assertEqual(scan.feed_changes([NEW, OLD, tail], [OLD]), {"added": [NEW], "tail": [tail]})

    def test_interrupted_output_can_be_retried(self):
        with patch.object(scan.json, "dump", side_effect=OSError("disk full")), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
            self.invoke()
        self.assertEqual(stopped.exception.code, 2)
        self.assertFalse((self.work / "changes").exists())
        self.invoke()
        self.assertEqual(self.read("feeds"), {RSS: [OLD]})

    def test_missing_config_preserves_feed_results(self):
        self.write("qa-settings.json", {})
        self.invoke(1)
        self.assertIn("config", self.read("errors")["public"])
        self.assertEqual(self.read("feeds"), {RSS: [OLD]})

    def test_outside_work_and_invalid_snapshot(self):
        outside = self.work.parent / "outside"
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            scan.main([str(self.work / "feeds.json"), str(outside)])
        self.assertFalse(outside.exists())
        self.write("feeds.json", {RSS: {"error": "earlier failure"}})
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.invoke()
        self.assertFalse((self.work / "changes").exists())

    def test_http_and_private_ip_are_rejected(self):
        self.write("feeds.json", {"http://example.org": [], "https://localhost": []})
        self.write("telegram-video-reports.json", {"reported": {}})
        with patch.object(scan.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("127.0.0.1", 443))]), \
                patch.object(scan, "build_opener") as opener, redirect_stdout(io.StringIO()):
            self.assertEqual(scan.main([str(self.work / "feeds.json"), str(self.work / "changes")]), 1)
            opener.assert_not_called()
        self.assertEqual(len(self.read("errors")["feeds"]), 2)

    def test_proxy_dns_supports_names_only(self):
        with patch.object(scan.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("198.18.0.1", 443))]):
            scan.validate_url(RSS)
            with self.assertRaises(scan.Invalid):
                scan.validate_url("https://198.18.0.1/")
