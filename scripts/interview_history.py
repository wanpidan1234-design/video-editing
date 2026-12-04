"""Maintain the interview register, knowledge base and production casebook."""

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "library"
STATES = {"候选", "待授权", "制作中", "提交中", "已送审", "已发布", "已退回", "已搁置"}


def save(path, content):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as tmp:
        tmp.write(content)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def source_key(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if host == "youtu.be":
        return "youtube:" + parsed.path.strip("/")
    if host == "youtube.com":
        code = parse_qs(parsed.query).get("v", [""])[0]
        if not code and parsed.path.startswith(("/live/", "/embed/", "/shorts/")):
            code = parsed.path.split("/")[2]
        if code:
            return "youtube:" + code
    return url.split("#", 1)[0].rstrip("/")


def validate(record):
    for key in ("id", "date", "kind", "guest", "event", "source", "status", "rights", "quality", "memo"):
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ValueError(f"Missing field: {key}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", record["id"]):
        raise ValueError("Invalid record id")
    date.fromisoformat(record["date"])
    if record["status"] not in STATES or not record["source"].startswith("https://"):
        raise ValueError("Invalid status or source")
    if record.get("bv") and not re.fullmatch(r"BV[A-Za-z0-9]{10}", record["bv"]):
        raise ValueError("Invalid BV")
    if record["status"] in {"已送审", "已发布"} and not record.get("bv"):
        raise ValueError("Submission receipt required")
    if record["status"] == "已发布" and not record.get("verified"):
        raise ValueError("Record the public playback verification first")
    for field in ("notes", "topics"):
        values = record.get(field, [])
        if not isinstance(values, list) or not all(isinstance(n, str) and n.strip() for n in values):
            raise ValueError(f"Invalid {field}")
    if record.get("track") not in {None, "最新访谈", "历史补档", "其他历史项目"}:
        raise ValueError("Unknown editorial track")
    lessons = record.get("lessons", [])
    if not isinstance(lessons, list) or not all(
        isinstance(l, dict) and all(isinstance(l.get(k), str) and l[k].strip() for k in ("issue", "fix", "verify"))
        for l in lessons
    ):
        raise ValueError("Each production lesson needs an issue, fix and verification")


def records():
    return [json.loads(f.read_text(encoding="utf-8-sig")) for f in sorted((LIBRARY / "records").glob("*.json"))]


def cell(s):
    return s.replace("|", "&#124;").replace("\n", " ")


def rebuild(items):
    table = ["# 视频历史", "", "按活动日期倒序排列。播放链接在公开核验后出现。", "",
             "| 活动日期 | 选题线 | 人物与场次 | 进度 | 画质 | 播放或稿号 |", "|---|---|---|---|---|---|"]
    notes = ["# 访谈内容知识库", "", "这里收录访谈主题、术语与可定位到原片的观点。预测和行业数字保留发言者与时间背景。"]
    topic_index = {}
    for r in sorted(items, key=lambda i: i["date"]):
        for topic in dict.fromkeys(r.get("topics", [])):
            topic_index.setdefault(topic, []).append(f'[{r["guest"]} · {r["date"]}](records/{r["id"]}.json)')
    if topic_index:
        notes += ["", "## 按主题查找", ""]
        notes.extend(f'- **{topic}**　' + "、".join(links) for topic, links in sorted(topic_index.items()))
    cases = ["# 视频制作经验", "", "按具体场次保留问题、处理和验证方法。每条经验只适用于说明的条件。"]
    for r in sorted(items, key=lambda i: (i["date"], i["id"]), reverse=True):
        bv = r.get("bv", "")
        watch = f"[B 站播放](https://www.bilibili.com/video/{bv}/)" if r["status"] == "已发布" else bv or "—"
        title = cell(r["guest"] + " · " + r["event"])
        table.append(f'| {r["date"]} | {r.get("track", "待归类")} | [{title}](records/{r["id"]}.json) | {r["status"]} | {cell(r["quality"])} | {watch} |')
        notes += ["", f'## {r["date"]} · {r["guest"]} · {r["event"]}', "",
                  f'{r["memo"]} [原始来源]({r["source"]})', "", f'- 使用依据：{r["rights"]}']
        notes.extend("- " + n for n in r.get("notes", []))
        if r.get("lessons"):
            cases += ["", f'## {r["date"]} · {title}', "", f'[节目记录](records/{r["id"]}.json) · [原始来源]({r["source"]})', "",
                      "| 现场问题 | 处理办法 | 如何验证 |", "|---|---|---|"]
            for lesson in r["lessons"]:
                cases.append("| " + " | ".join(cell(lesson[k]) for k in ("issue", "fix", "verify")) + " |")
    save(LIBRARY / "视频历史.md", "\n".join(table) + "\n")
    save(LIBRARY / "内容知识库.md", "\n".join(notes) + "\n")
    save(LIBRARY / "制作经验.md", "\n".join(cases) + "\n")


def run(args):
    (LIBRARY / "records").mkdir(parents=True, exist_ok=True)
    work = ROOT / "work"
    work.mkdir(exist_ok=True)
    # A short cross-process write lock protects check-and-set and index regeneration.
    with closing(sqlite3.connect(work / "interview-register-lock.sqlite", timeout=20)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        items = records()
        if args.action != "rebuild":
            r = json.loads(args.file.read_text(encoding="utf-8-sig"))
            validate(r)
            prev = next((v for v in items if v["id"] == r["id"]), None)
            if args.action == "add" and prev:
                raise ValueError("Record already exists")
            if args.action == "update" and (not prev or prev["status"] != args.expected):
                raise ValueError("Status has changed or the record does not exist")
            for other in items:
                if other["id"] != r["id"] and (source_key(other["source"]) == source_key(r["source"])
                        or (r.get("bv") and other.get("bv") == r["bv"])):
                    raise ValueError("Source or submission already registered: " + other["id"])
            if prev and prev.get("bv") and r.get("bv") != prev["bv"]:
                raise ValueError("Existing submission must retain its BV")
            save(LIBRARY / "records" / (r["id"] + ".json"), json.dumps(r, ensure_ascii=False, indent=2) + "\n")
            items = records()
        rebuild(items)
        lock.commit()
    print(f"{len(items)} records")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="action", required=True)
    subs.add_parser("rebuild")
    subs.add_parser("add").add_argument("file", type=Path)
    update = subs.add_parser("update")
    update.add_argument("file", type=Path)
    update.add_argument("--expected", required=True, choices=sorted(STATES))
    try:
        run(p.parse_args())
    except (OSError, ValueError, sqlite3.Error) as exc:
        sys.exit(str(exc))
