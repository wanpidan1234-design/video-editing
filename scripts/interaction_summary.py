"""Render the local interaction ledger as one offline HTML file."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory


BEIJING = timezone(timedelta(hours=8))
LABELS = {"like": "点赞", "coin": "投币", "favorite": "收藏", "share": "分享", "repost": "转发"}
HEAD = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta http-equiv="x-dns-prefetch-control" content="off">
<meta name="referrer" content="no-referrer">
<title>B站互动汇总</title>
<style>
body{margin:0;background:#f2f5f8;color:#193047;font:16px/1.6 system-ui,sans-serif}
main{max-width:840px;margin:auto;padding:24px 14px;overflow-wrap:anywhere}
h1,h2,p{margin:0}h1{font-size:26px}h2{font-size:18px;margin:24px 0 8px}
p,small{color:#53667b;font-size:14px}
section{background:white;border-radius:14px;padding:16px;margin:10px 0}
a{color:#036882;text-underline-offset:3px}
table{table-layout:fixed;width:100%;text-align:center;font-variant-numeric:tabular-nums}
th,td{padding:4px 0}th{font-size:14px;font-weight:500}
th:first-child{width:3em}tbody th{text-align:left}
thead{color:#53667b}tbody tr:first-child{color:#007564;font-weight:700;background:#ecfaf6}
article{padding:12px 0}article+article{border-top:1px solid #e1e7ed}
article b{color:#244b65;margin-right:10px}article div{margin-top:4px}
@media(max-width:480px){section{padding:12px}table{font-size:14px}th{font-size:13px}}
</style></head><body><main><h1>B站互动汇总</h1>"""


def _video(bv, title):
    label = escape(title or bv or "未命名视频")
    if re.fullmatch(r"BV[A-Za-z0-9]{10}", bv or ""):
        return f'<a href="https://www.bilibili.com/video/{bv}/">{label}</a>'
    return label


def _table(today, total):
    headings = "".join(f'<th scope="col">{label}</th>' for label in LABELS.values())
    rows = []
    for period, counts in (("今天", today), ("累计", total)):
        cells = "".join(f"<td>{counts[key]}</td>" for key in LABELS)
        rows.append(f'<tr><th scope="row">{period}</th>{cells}</tr>')
    return f'<table><thead><tr><th>时段</th>{headings}</tr></thead><tbody>{"".join(rows)}</tbody></table>'


def _detail(kind, bv, title, at, name, uid, amount):
    stamp = datetime.fromtimestamp(at, BEIJING).strftime("%Y-%m-%d %H:%M:%S")
    clock = "发现时间" if kind in ("favorite", "share") else "记录时间"
    actor = escape(name or "")
    if re.fullmatch(r"[1-9][0-9]{0,19}", uid or ""):
        actor = f'<a href="https://space.bilibili.com/{uid}">{actor or "UID " + uid}</a>'
    income = ""
    if kind == "coin":
        clock = "入账时间"
        if amount:
            income = f" 硬币收入 {escape(amount)}"
    return (f"<article><b>{LABELS[kind]}</b>{actor}{income}<div>{_video(bv, title)}</div>"
            f"<small>{clock} {stamp}</small></article>")


def write_summary(db: sqlite3.Connection, path: Path, now: float) -> None:
    local = datetime.fromtimestamp(now, BEIJING)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    coverage = db.execute("SELECT count(*) FROM videos").fetchone()[0]
    today, total = Counter(), Counter()
    videos = {}
    # With one MAX(), SQLite takes the title from the latest row in each group.
    for bv, kind, title, recent, count, _ in db.execute("""
        SELECT bv, kind, title, sum(at >= ?), count(*), max(id)
        FROM events WHERE at <= ? GROUP BY bv, kind ORDER BY max(id) DESC
    """, (midnight, now)):
        today[kind] += recent
        total[kind] += count
        _, daily, cumulative = videos.setdefault(bv, (title, Counter(), Counter()))
        daily[kind] = recent
        cumulative[kind] = count

    parts = [HEAD, f"<p>更新于 {local:%Y-%m-%d %H:%M:%S}（北京时间） · 监测 {coverage} 条稿件</p>",
             "<h2>今天（北京时间）与累计</h2><section>", _table(today, total),
             "<p>累计自开始记录之日起计算。投币按收入笔数统计，硬币收入见明细。"
             "收藏和分享按发现的计数增量统计。分享与转发可能重叠，分别列出。</p></section>",
             "<h2>分稿件汇总</h2>"]
    for bv, (title, daily, cumulative) in videos.items():
        parts.append(f"<section>{_video(bv, title)}{_table(daily, cumulative)}</section>")
    if not videos:
        parts.append("<p>暂无互动记录</p>")
    else:
        parts.append("<h2>最近互动</h2><p>按时间倒序，最多显示 50 条。</p><section>")
        for row in db.execute("""
            SELECT kind, bv, title, at, name, uid, amount FROM events
            WHERE at <= ? ORDER BY at DESC, id DESC LIMIT 50
        """, (now,)):
            parts.append(_detail(*row))
        parts.append("</section>")
    parts.append("</main></body></html>")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as tmp:
        pending = Path(tmp) / path.name
        pending.write_text("\n".join(parts), encoding="utf-8")
        pending.replace(path)
