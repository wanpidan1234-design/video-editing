"""Prepare and check a Beijing 18:00 daily bulletin without sending it."""

import re
from datetime import datetime, timedelta, timezone

BJ = timezone(timedelta(hours=8))
LABELS = dict(view="播放", like="点赞", coin="投币", favorite="收藏", danmaku="弹幕", reply="评论")
BV = r"BV[a-zA-Z0-9]{10}"
LINK = rf"https?://(?:(?:www|m)\.)?bilibili\.com/video/({BV})(?![a-zA-Z0-9])"


def _time(value):
    try:
        t = datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else ""))
        return t.astimezone(BJ) if t.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError, AttributeError):
        return None


def _number(n):
    return type(n) is int and n >= 0


def _events(events, start, end, error):
    result = {"published": [], "updated": []}
    if not isinstance(events, list):
        error("report.events", "缺少本期巡检记录列表")
        return result
    for row in events:
        if not isinstance(row, dict):
            error("report.events", "巡检记录须为对象")
            continue
        if "time" in row and not start <= (_time(row["time"]) or end) < end:
            error("report.events", "巡检记录时间无效或不在本期窗口")
            continue
        for kind, ids in result.items():
            values = row.get(kind, [])
            if not isinstance(values, list):
                error("report.events", f"{kind} 应为链接或稿号列表")
                continue
            for value in values:
                match = re.fullmatch(BV, str(value)) or re.match(LINK, str(value))
                if not match:
                    error("report.events", f"{kind} 含无效稿号")
                else:
                    bv = match[1] if match.lastindex else match[0]
                    if bv not in ids:
                        ids.append(bv)
    return result


def _selection(data, text, lines, error, warn):
    recent, count = data.get("recent"), data.get("first_published", data.get("total"))
    if not (_number(recent) and _number(count) and recent <= count <= 10):
        error("report.selection", "近期与首次公开稿件数须满足 0 ≤ 近期 ≤ 总数 ≤ 10")
        return
    if data.get("missing") or not count:
        lines.append("近期占比暂无完整数据，待核实。目标 70%。")
        warn("report.selection", "暂无可核实的近期占比")
        if text and not re.search(r"近期.*(?:暂无|待核|缺).*70%", text):
            error("report.selection", "请注明近期占比暂缺及 70% 目标")
        return
    share = recent / count * 100
    lines.append(f"最近首次公开的 {count} 条访谈中，近期 {recent} 条，占 {share:.2f}%，目标 70%。")
    if not text:
        return
    text = re.sub(r"(\d+)([场条])属近期", r"近期\1\2", text)
    match = re.search(r"近[^\n。]*?(\d+)[场条][^\n。]*?近期(\d+)[场条]，?占(\d+(?:\.\d+)?)%([^\n。]*)", text)
    if (not match or int(match[1]) != count or int(match[2]) != recent
            or abs(float(match[3]) - share) > 0.0051):
        error("report.selection", "请核对最近首次公开条数、近期条数和实际占比")
    elif not re.search(r"目标.{0,6}(?<!\d)70(?:\.0+)?%|(?<!\d)70(?:\.0+)?%目标", match[4]):
        error("report.target", "近期目标应为 70%")


def _sample(snap):
    """Recompute from unique public videos. Incomplete totals are never zero."""
    if not isinstance(snap, dict) or snap.get("complete") is not True or snap.get("missing_ids"):
        return None
    rows, targets, stamp = snap.get("videos"), snap.get("targets"), _time(snap.get("captured"))
    if not stamp or not isinstance(rows, list) or not isinstance(targets, dict):
        return None
    seen, good = set(), []
    for row in rows:
        if not isinstance(row, dict) or "error" in row or not re.fullmatch(BV, str(row.get("bv"))):
            return None
        if row["bv"] in seen:
            return None
        seen.add(row["bv"])
        if "unavailable" not in row:
            good.append(row)
    if not good or any(not _number(targets.get(k)) or not targets[k] or
           any(not _number(row.get(k)) for row in good) for k in LABELS):
        return None
    return stamp, len(good), {k: sum(row[k] for row in good) for k in LABELS}


def _goal(cfg, text, end, result, error, warn):
    lines = result["suggested_lines"]
    if cfg.get("goal_active") is False:
        lines.append("互动目标已到期，尚未续设。")
        if text and not re.search("互动目标.*(?:到期|过期|未续|未设|暂无)|暂无.*互动目标", text):
            error("report.expired", "注明互动目标已到期或暂无有效目标")
        return
    if cfg.get("goal_active") is not True:
        error("report.goal", "请明确本期互动目标是否有效")
        return
    snap = cfg.get("snapshot")
    sample = _sample(snap)
    if not sample or sample[0] < end:
        lines.append("互动目标六项缺数，待补采。")
        warn("report.missing", "整点快照缺失或不完整，可注明缺项后按时发报")
        if text and (not re.search(r"(?:目标|互动).*(?:缺|待补采|暂缺|不全)", text)
                     or re.search(r"(?:" + "|".join(LABELS.values()) + r")[：:]?\d", text)):
            error("report.missing", "注明互动数据缺项及待补采，不可用零或局部累计代替")
        return
    stamp, covered, totals = sample
    targets = snap["targets"]
    result.update(captured=stamp.isoformat(), covered=covered, totals=totals)
    if totals != snap.get("totals") or not all(_number(n) for n in snap["totals"].values()):
        error("report.totals", "快照累计与逐稿合计不一致")
    previous = cfg.get("previous")
    delta = snap.get("delta") or {}
    if not isinstance(delta, dict) or any(x is not None and type(x) is not int for x in delta.values()):
        error("report.delta", "快照变化值格式错误")
        delta = {}
    if previous is not None:
        prior = previous.get("totals") if isinstance(previous, dict) else None
        if (not isinstance(prior, dict) or previous.get("complete") is False
                or str(previous.get("uid")) != str(snap.get("uid"))
                or (_time(previous.get("captured")) or stamp) >= stamp
                or not isinstance(previous.get("targets", {}), dict)
                or any(targets.get(k) != n for k, n in previous.get("targets", {}).items())
                or (snap.get("previous") and _time(snap["previous"]) != _time(previous.get("captured")))):
            error("report.previous", "上期快照不完整、账号或采样时间不可比")
        else:
            changes = {k: totals[k] - prior[k] if _number(prior.get(k)) else None for k in LABELS}
            if delta and delta != changes:
                error("report.delta", "快照变化值与前后两次累计不符")
            delta = changes
    result["delta"] = delta
    clock = stamp.strftime("%H:%M:%S")
    action = "补采" if stamp.replace(second=0, microsecond=0) > end else "实采"
    lines.append(f"目标进度（{stamp.month}月{stamp.day}日 {clock} {action}，覆盖 {covered} 条公开稿）")
    if text:
        if not re.search(rf"(?<!\d){covered}条公开(?:稿|访谈)", text):
            error("report.covered", "请注明实际采样的公开稿件数")
        sample_day = rf"(?<!\d)0?{stamp.month}月0?{stamp.day}日"
        dated = re.search(r"\d+月\d+日" + clock, text)
        if (clock not in text or (action == "补采" and "补采" not in text)
                or ((dated or stamp.date() != end.date()) and not re.search(sample_day + clock, text))):
            error("report.captured", "请注明实际采样时间，补采时明确标注")
    for key, label in LABELS.items():
        total, target = totals[key], targets[key]
        gap, pct = max(0, target - total), total / target * 100
        change = delta.get(key)
        suffix = f"，变化{change:+d}" if type(change) is int else "，首次采样" if key in delta else ""
        lines.append(f"{label} {total}/{target}（{pct:.2f}%，差{gap}{suffix}）")
        if not text:
            continue
        matches = re.findall(label + r"(\d+)/(\d+)[（(](\d+(?:\.\d+)?)%[，,](?:还)?差(\d+)([^）)]*)[）)]", text)
        if len(matches) != 1:
            error("report.metric", f"{label} 应列一次累计、目标、完成率和差额")
            continue
        n, goal, rate, diff, note = matches[0]
        if (int(n), int(goal), int(diff)) != (total, target, gap) or abs(float(rate) - pct) > 0.0051:
            error("report.metric", f"{label} 数字与快照不符")
        if suffix and note.replace(",", "，") != suffix:
            error("report.delta", f"{label} 变化值不符")


def check(config: dict, error, warn) -> dict:
    """Empty text prepares reusable lines. The caller supplies the editorial summary."""
    end = _time(config.get("end"))
    if not end or end.hour != 18 or end.minute or end.second or end.microsecond:
        error("report.end", "截止时间须含时区，且为北京时间 18:00 整")
        return {}
    start = end - timedelta(days=1)
    key = f"{start.isoformat()}/{end.isoformat()}"
    ledger = config.get("ledger")
    reports = ledger.get("reports", {}) if isinstance(ledger, dict) else None
    if not isinstance(reports, dict):
        error("report.ledger", "日报回执账本无效")
    elif config.get("sent"):
        row = reports.get(key) or {}
        when = _time(row.get("telegram_time"))
        if (not when or when < end or row.get("status") != "delivered"
                or str(row.get("telegram_message_id")) != str(config["sent"])):
            error("report.receipt", "日报回执的消息标识、状态或时间不符")
        elif when >= end + timedelta(minutes=1):
            warn("report.late", "实际送达时间晚于计划分钟")
    elif key in reports or any(
        _time(k.partition("/")[0]) == start and _time(k.partition("/")[2]) == end
        for k in reports if isinstance(k, str)
    ):
        error("report.duplicate", "本时段已有发送记录，请先对账，勿重复发送")
    raw = config.get("text", "")
    if not isinstance(raw, str):
        error("report.text", "群报正文须为字符串")
        raw = ""
    text = re.sub(r"[ \t]|(?<=\d),(?=\d{3}(?!\d))", "", raw.strip().replace("\r", ""))
    signature = config.get("signature") or "频道播报"
    result = _events(config.get("events"), start, end, error)
    published, updated = set(result["published"]), set(result["updated"])
    ids = published | updated
    heading = f"{start.month}月{start.day}日{start:%H:%M}至{end.month}月{end.day}日{end:%H:%M}"
    lines = [heading + "（北京时间）｜访谈日报",
             f"本期新发布 {len(published)} 条，旧稿更新 {len(updated - published)} 条。"]
    lines.extend(f"https://www.bilibili.com/video/{bv}/" for bv in sorted(ids))
    if text:
        if not text.startswith(heading) or "日报" not in text.splitlines()[0]:
            error("report.window", "首行窗口日期或时间与本期不符")
        if raw.strip().splitlines()[-1].strip() != signature:
            error("report.signature", "末行请单列播报署名")
        for pattern, count in ((r"新发(?:布)?(\d+)条", len(published)),
                               (r"旧稿更新(\d+)条", len(updated - published))):
            number = re.search(pattern, text)
            if not number or int(number[1]) != count:
                error("report.count", "本期新发布或旧稿更新数量与巡检记录不符")
        links = re.findall(LINK, text)
        if len(links) != len(ids) or set(links) != ids:
            error("report.links", "新发与更新的稿号应各有一个播放链接，同稿只列一次")
    selection = config.get("selection")
    result.update(window=key, suggested_lines=lines, selection=selection)
    _selection(selection if isinstance(selection, dict) else {}, text, lines, error, warn)
    _goal(config, text, end, result, error, warn)
    lines.append(signature)
    return result
