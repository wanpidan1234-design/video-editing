"""Read-only checks for a local scan, the reporting window and delivery receipts."""
import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sys

if __package__:
    from . import interview_history as history
    from .qa_selection import selection, BEIJING
    from .quality import read
else:
    import interview_history as history
    from qa_selection import selection, BEIJING
    from quality import read

WORK = history.ROOT / "work"


def local(name, default):
    path = WORK / name
    return read(path) if path.exists() else default


def timestamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("时间须含时区")
    return dt.astimezone(BEIJING)


def events(start, end):
    path = WORK / "interview-scan-log.jsonl"
    if not path.exists():
        raise ValueError("没有巡检日志，不能断言本期没有新片")
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if line.strip():
            try:
                row = json.loads(line)
                if start <= timestamp(row["time"]) < end:
                    yield row
            except (KeyError, ValueError, TypeError, AttributeError) as exc:
                raise ValueError(f"巡检日志第 {n} 行缺少有效时间或 JSON 格式错误") from exc


def recent(records, before=None):
    summary = selection(records, local("qa-history.json", {}), before)
    summary["target"] = .7
    summary["below_target"] = 10 * summary["recent"] < 7 * summary["first_published"]
    return summary


def scan(records, since, error, warn):
    seen, pending = {}, []
    for r in records:
        history.validate(r)
        if r["status"] in {"制作中", "提交中", "已送审", "已退回"}:
            pending.append([r["id"], r["status"], r.get("bv")])
        for key in (history.source_key(r["source"]), r.get("bv"), "id:" + r["id"]):
            if key:
                if key in seen:
                    error("duplicate", f"{r['id']} 与 {seen[key]} 标识、片源或稿号重复")
                seen[key] = r["id"]
    summary = recent(records)
    if summary["missing"]:
        warn("selection", "首次公开时间或录制日期缺失，统计未核全")
    if summary["below_target"]:
        warn("recent", "优先近期访谈，滚动占比低于目标")
    result = {"selection": summary, "pending": pending, "records": len(records)}
    if since:
        rows = list(events(timestamp(since), datetime.now(BEIJING) + timedelta(seconds=1)))
        scans = [r for r in rows if r.get("latest") and r.get("historical")]
        if not scans or not any(r.get("sources") for r in scans):
            error("scan.tracks", "本轮缺少双线结果或可追溯来源")
        people = json.dumps([r.get("people", []) for r in scans], ensure_ascii=False).casefold()
        priorities = WORK / "ai-interview-priorities.md"
        if priorities.exists():
            core = priorities.read_text(encoding="utf-8-sig").split("## 扩展人物")[0]
            names = []
            for row in core.splitlines():
                if not row.startswith("|") or "---" in row or "检索名" in row:
                    continue
                fields = row.split("|")
                names.append(fields[2].strip().split("、")[0])
            missing = [name for name in names if name.casefold() not in people]
            if not names or missing:
                error("scan.people", "缺少核心全名或名单无法识别 " + "、".join(missing))
        else:
            warn("scan.people", "无本机名单，按任务核实人物覆盖")
        cursors = local("interview-scan-cursors.json", {})
        for track in ("latest", "historical"):
            cur = cursors.get(track, {})
            if not cur.get("last_success") or timestamp(cur["last_success"]) < timestamp(since):
                warn("scan.cursor", f"{track} 未推进，核查是否有待重试来源")
        result["entries"] = len(rows)
    return result


def notify(public, ledger, uid, group, url, text, sent, error, signature="频道播报"):
    bv = public["bvid"]
    if not re.fullmatch(r"BV[A-Za-z0-9]{10}", bv) or public.get("state") != 0 or (
            str(public["owner"]["mid"]) != str(uid) or not public.get("cid")
            or not public.get("title") or not public.get("desc")):
        error("notify.public", "稿件未公开、版本缺失或 UP 主不符")
    if not group or not url or (ledger.get("group_name"), ledger.get("group_url")) != (group, url):
        error("notify.group", "目标群名称或网址不符")
    prior = ledger["reported"].get(bv)
    same = bool(prior) and all(str(public[k]).strip() == str(prior.get(k)).strip()
                               for k in ("cid", "title", "desc"))
    if sent:
        if not same or not str(sent).isdigit() or int(sent) <= 0 or str(prior.get("telegram_message_id")) != str(sent):
            error("notify.receipt", "消息 ID 或已播报版本不一致")
    elif same:
        error("notify.duplicate", "同一版本已记录，请勿重发")
    action = "视频更新" if prior else "新视频"
    if text is not None:
        if (not sent and action not in text) or signature not in text.splitlines() or not re.search(
                rf"https://www\.bilibili\.com/video/{bv}(?:/|\b)", text):
            error("notify.message", "检查消息类型、署名与稿件链接")
    elif not sent:
        error("notify.message", "待发播报缺少正文")
    return {"bv": bv, "action": "核对回执" if sent else action}


def report(args, error, warn):
    if __package__:
        from . import qa_report
    else:
        import qa_report
    end = timestamp(args.end)
    if end.hour != 18 or end.minute or end.second or end.microsecond:
        raise ValueError("日报窗口截止须为北京时间 18:00")
    rows = list(events(end - timedelta(days=1), end))
    stats = recent(history.records(), end)
    if stats["missing"]:
        warn("selection", "首次公开时间待核，请注明统计覆盖")
    settings = local("qa-settings.json", {})
    data = dict(end=end.isoformat(), selection=stats, events=rows, signature=settings.get("signature"),
                ledger=local("telegram-daily-reports.json", {"reports": {}}),
                goal_active=args.active, text=args.text.read_text(encoding="utf-8-sig") if args.text else "")
    for k in ("snapshot", "previous"):
        if getattr(args, k):
            data[k] = read(getattr(args, k))
    if not rows:
        warn("coverage", "窗口日志为空，请在报告注明覆盖情况")
    if args.text and not data["text"].strip():
        error("report.empty", "待发正文为空")
    if args.sent:
        data["sent"] = args.sent
    if args.active and args.snapshot and str(data["snapshot"].get("uid")) != args.uid:
        error("report.uid", "请提供与目标快照一致的授权 --uid")
    if args.active and args.snapshot and str(settings.get("expected_uid", args.uid)) != args.uid:
        error("report.uid", "目标快照账号与本机配置不符")
    result = qa_report.check(data, error, warn)
    reported = local("telegram-video-reports.json", {}).get("reported", {})
    for bv in set(result["published"] + result["updated"]):
        if not reported.get(bv, {}).get("telegram_message_id"):
            warn("report.notify", f"{bv} 缺少即时播报回执，先核对群消息")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("scan").add_argument("--since", help="本轮启动时刻，提供后检查双线巡检记录")
    n = sub.add_parser("notify")
    n.add_argument("public", type=Path)
    for k in ("uid", "group", "url"):
        n.add_argument("--" + k, required=True)
    n.add_argument("--text", type=Path)
    n.add_argument("--sent", help="核对已入账的消息 ID")
    r = sub.add_parser("report")
    r.add_argument("--end", required=True)
    r.add_argument("--sent", help="发送后核对日报回执")
    r.add_argument("--uid", help="目标账号，提供采样数据时必填")
    goal = r.add_mutually_exclusive_group(required=True)
    goal.add_argument("--active", action="store_true")
    goal.add_argument("--expired", action="store_true")
    for k in ("text", "snapshot", "previous"):
        r.add_argument("--" + k, type=Path)
    args = p.parse_args()
    issues = {"errors": [], "warnings": []}

    def error(code, message):
        issues["errors"].append([code, message])

    def warn(code, message):
        issues["warnings"].append([code, message])

    try:
        if args.command == "scan":
            data = scan(history.records(), args.since, error, warn)
        elif args.command == "notify":
            settings = local("qa-settings.json", {})
            if str(settings.get("expected_uid", args.uid)) != args.uid:
                error("notify.uid", "目标账号与本机配置不符")
            data = notify(read(args.public), read(WORK / "telegram-video-reports.json"), args.uid,
                          args.group, args.url, args.text.read_text(encoding="utf-8-sig") if args.text else None,
                          args.sent, error, settings.get("signature") or "频道播报")
        else:
            data = report(args, error, warn)
        print(json.dumps({**issues, "result": data}, ensure_ascii=False, indent=2))
        return int(bool(issues["errors"]))
    except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError) as exc:
        print(f"检查输入错误 {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
