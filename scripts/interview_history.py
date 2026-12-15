"""Maintain the interview register, knowledge base and production casebook."""

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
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
    if record.get("recorded_date"):
        date.fromisoformat(record["recorded_date"])
    if record.get("first_published"):
        stamp = datetime.fromisoformat(record["first_published"].replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("首次公开时间须含时区")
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


def gate(record, previous, manifest):
    """Bind release checks to the state change, including resubmissions."""
    state = record["status"]
    if previous:
        if previous.get("qa_required"):
            record["qa_required"] = True
        if previous.get("first_published") and previous["first_published"] != record.get("first_published"):
            raise ValueError("首次公开时间不可因换片或修订变更")
        if state == previous["status"] and not manifest:
            return
        if state == "已送审" and previous["status"] != "提交中":
            raise ValueError("送审前须登记提交中")
    if state not in {"提交中", "已发布", "已送审"}:
        return
    if not previous or (state == "提交中" and previous["status"] not in
                        {"制作中", "已退回", "已发布", "已送审", "已搁置", "提交中"}):
        raise ValueError("请先登记并认领制作，已有稿件在原稿修改")
    if state == "已送审":
        return
    if not manifest and state == "已发布" and previous["status"] == "已送审" and not previous.get("qa_required"):
        print("旧流程在审稿件，请补验公开页并保留原回执", file=sys.stderr)
        return
    if not manifest:
        raise ValueError("提交或发布需提供 --qa 本期清单")
    if __package__:
        from . import quality
    else:
        import quality
    stage = "submit" if state == "提交中" else "published"
    cfg = quality.load_config(manifest, stage)
    if cfg.get("kind") != "interview" or cfg.get("record_id") != record["id"]:
        raise ValueError("本期检查清单和访谈登记不符")
    if not record.get("track") or record["track"] == "其他历史项目":
        raise ValueError("访谈须明确最新或历史选题线")
    meta = cfg.get("metadata")
    if not isinstance(meta, dict):
        raise ValueError("缺少投稿信息")
    if record["track"] == "历史补档" and not meta.get("historical"):
        raise ValueError("历史补档须校验标题年份")
    if cfg.get("bv") != record.get("bv"):
        raise ValueError("检查清单和登记的稿号不符")
    if not any(source_key(record["source"]) == source_key(v) for v in
               (cfg.get("source"), meta.get("source")) if isinstance(v, str)):
        raise ValueError("原片或发布直链须与登记一致")
    quality.require(stage, cfg)
    record["qa_required"] = True
    if meta.get("date_basis") == "premiere":
        record["date_basis"] = "premiere"
    if meta.get("date") != (record.get("recorded_date") or record["date"]):
        raise ValueError("文案日期与登记不符，请核对录制日或首发日")
    if state == "已发布" and not record.get("first_published"):
        if previous.get("bv") and any(u.get("status") == "已发布" for u in previous.get("submission_updates", [])):
            raise ValueError("旧稿修订须沿用首次公开时间，请从历史回执补入")
        stamp = cfg["public"].get("pubdate")
        if type(stamp) is not int or stamp <= 0:
            raise ValueError("须保留首次公开时间或提供公开页 pubdate")
        record["first_published"] = datetime.fromtimestamp(stamp, timezone(timedelta(hours=8))).isoformat()


def run(args):
    (LIBRARY / "records").mkdir(parents=True, exist_ok=True)
    work = ROOT / "work"
    work.mkdir(exist_ok=True)
    # Probe files before the short cross-process lock, then recheck the old record.
    if args.action != "rebuild":
        r = json.loads(args.file.read_text(encoding="utf-8-sig"))
        validate(r)
        path = LIBRARY / "records" / (r["id"] + ".json")
        prior = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else None
        gate(r, prior, getattr(args, "qa", None))
    with closing(sqlite3.connect(work / "interview-register-lock.sqlite", timeout=20)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        items = records()
        if args.action != "rebuild":
            prev = next((v for v in items if v["id"] == r["id"]), None)
            if prior != prev:
                raise ValueError("Record changed during validation")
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
    update.add_argument("--qa", type=Path, help="提交中与已发布需要对应的本地质量检查清单")
    try:
        run(p.parse_args())
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError, AttributeError) as exc:
        sys.exit(str(exc))
