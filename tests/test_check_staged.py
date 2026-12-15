import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import check_staged


class StagedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
             "-c", "commit.gpgSign=false", "-c", "core.hooksPath=disabled",
             "-c", "core.autocrlf=false", *args], cwd=self.root, env=self.env,
        ).decode().strip()

    def stage(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        self.git("add", "--", name)
        return path

    def audit(self, expected):
        result = subprocess.run([sys.executable, check_staged.__file__], cwd=self.root,
                                env=self.env, capture_output=True, encoding="utf-8")
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stderr

    def test_index_only(self):
        self.stage("tests/example.py", "https://example.org BV1234567890 BVabcdefghij BV0000000000")
        self.stage(".agents/skills/sample/SKILL.md", "使用方法")
        self.audit(0)
        value = "secret" + "-value"
        path = self.stage("scripts/example.py", "api_key = " + repr(value))
        path.write_text("clean", encoding="utf-8")
        output = self.audit(1)
        self.assertIn("凭据", output)
        self.assertNotIn(value, output)

    def test_existing_and_removed_urls(self):
        url = "https://youtu.be/" + "abcdefghijk"
        self.stage("README.md", url + "\nOld")
        self.git("commit", "-qm", "fixture")
        self.stage("README.md", url + "\nNew")
        self.audit(0)
        self.stage("README.md", url + "\n" + url)
        self.assertIn("节目链接", self.audit(1))
        self.stage("README.md", "New")
        self.audit(0)

    def test_invalid_paths_and_content(self):
        self.stage("library/records/private.md", "data")
        self.stage("outputs/file.md", "data")
        self.stage("docs/example.md", b"A\x00B")
        self.stage("scripts/.env", "data")
        self.stage("AGENTS.md", "BV" + "1a2b3c4d5e" + "\n-100" + "123456789")
        blob = self.git("rev-parse", ":AGENTS.md")
        self.git("update-index", "--add", "--cacheinfo", f"120000,{blob},docs/link.md")
        output = self.audit(1)
        for problem in ("private.md", "file.md", "example.md", ".env", "稿号", "私有会话", "link.md"):
            self.assertIn(problem, output)
