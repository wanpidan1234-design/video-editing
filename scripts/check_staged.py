"""Audit the Git index before sharing workflow changes. Never print matched values."""

import re
import subprocess
import sys
from collections import Counter
from pathlib import PurePosixPath


RULES = {
    "节目链接": r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?[^\s]*?v=|live/|shorts/|embed/)|"
                r"b23\.tv/|bilibili\.com/video/av|vimeo\.com/|x\.com/\w+/status/|"
                r"douyin\.com/video/|open\.spotify\.com/episode/)[\w-]+",
    "稿号": r"BV[a-z0-9]{10}(?![a-z0-9])",
    "私有会话": r"-100\d{7,}|(?:chat[_-]?id|group[_-]?id|群号|群ID)[\"']?\s*[:=：]\s*[\"']?-?\d+|"
                r"(?:t\.me/|web\.telegram\.org/\w+/#)[\w+/-]+",
    "平台标识": r"(?:uid|cid|aid|message_id)[\"']?\s*[:=：]\s*[\"']?\d{6,}|"
                r"space\.bilibili\.com/\d+",
    "凭据": r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_|sk-)[\w-]{16,}|"
            r"\d{6,}:[\w-]{30,}|\bBearer\s+[\w.-]{12,}|"
            r"(?:SESSDATA|bili_jct|password|api[_-]?key|token|secret|cookie)[\"']?\s*[:=]\s*"
            r"(?!os\.|getenv\b)[\"']?[\w%+./=-]{6,}|https?://[^/\s:@]+:[^/\s@]+@",
    "本机资料": r"(?:[a-z]:[\\/]+Users[\\/]+|/Users/|/home/)[\w.-]+|"
                r"(?:^|/)\d{4}-\d\d-\d\d-[\w-]+",
}
PATTERNS = {label: re.compile(pattern, re.I) for label, pattern in RULES.items()}
EXAMPLES = {"bv0000000000", "bv0000000001", "bv1234567890", "bvabcdefghij"}


def allowed(path):
    name = PurePosixPath(path)
    if path in {".gitignore", "LICENSE", "library/README.md"}:
        return True
    if any(part.startswith(".") for part in name.parts if part != ".agents"):
        return False
    if len(name.parts) == 1:
        return name.suffix == ".md"
    return (path.startswith(("scripts/", "tests/", "docs/", ".agents/skills/"))
            and name.suffix in {".md", ".py", ".sh", ".ps1", ".yaml", ".yml", ".toml"})


def git(*args):
    return subprocess.check_output(["git", *args])


def findings(text):
    for label, pattern in PATTERNS.items():
        for match in pattern.finditer(text):
            if match.group().lower() not in EXAMPLES:
                yield (label, match.group()), match.start()


def audit():
    # Read blob IDs from one index snapshot. Treat renames as new paths.
    raw = git("diff", "--cached", "--raw", "--no-abbrev", "--no-renames", "--diff-filter=d", "-z")
    entries = iter(raw.split(b"\0")[:-1])
    for header, filename in zip(entries, entries):
        _, mode, old, new, status = header.decode("ascii").split()
        path = filename.decode("utf-8", "replace")
        if next(findings(path), None):
            yield "文件名疑似含敏感信息"
            continue
        if mode not in ("100644", "100755") or not allowed(path):
            yield f"{path!r} 不允许提交此路径或文件类型"
            continue
        data = git("cat-file", "blob", new)
        try:
            text = data.decode("utf-8-sig")
            if any(ord(c) < 32 and c not in "\n\r\t" for c in text):
                raise ValueError
        except ValueError:
            yield f"{path!r} 需要 UTF-8 文本"
            continue
        previous = Counter()
        if status == "M":
            before = git("cat-file", "blob", old).decode("utf-8", "replace")
            previous.update(key for key, _ in findings(before))
        for key, position in findings(text):
            if previous[key]:
                previous[key] -= 1
            else:
                line = text.count("\n", 0, position) + 1
                yield f"{path!r} 第 {line} 行疑似含{key[0]}"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        issues = list(audit())
    except (OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"暂存区检查失败，{exc}")
    if issues:
        sys.exit("\n".join(issues))
    print("暂存区自动检查通过，请人工复核节目内容和敏感信息。")
