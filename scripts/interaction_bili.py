"""Collect only the configured UP's public counters and visible interactions."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import requests


CHINA = timezone(timedelta(hours=8))
LOVE = "https://message.bilibili.com/#/love"
COIN = "https://account.bilibili.com/account/coin"
BV = re.compile(r"BV[A-Za-z0-9]{10}")
INCOME = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \+?(\d+(?:\.\d+)?) 给视频 (BV[A-Za-z0-9]{10}) 打赏")


def registered(root: Path) -> dict[str, str]:
    videos = {}
    for path in (root / "library" / "records").glob("*.json"):
        record = json.loads(path.read_text(encoding="utf-8-sig"))
        bv = record.get("bv", "")
        if record.get("status") == "已发布" and BV.fullmatch(bv):
            videos[bv] = record.get("submission_title") or record.get("title") or bv
    if not videos:
        raise ValueError("empty register")
    return videos


class Public:
    def __init__(self, uid):
        self.uid = uid
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                     "AppleWebKit/537.36 Chrome/136.0.0.0 Safari/537.36",
                                     "Referer": "https://www.bilibili.com/"})

    def fetch(self, bv):
        if not BV.fullmatch(bv):
            raise ValueError("invalid video")
        response = self.session.get("https://api.bilibili.com/x/web-interface/view",
                                    params={"bvid": bv}, timeout=9, allow_redirects=False)
        response.raise_for_status()
        payload = response.json()
        if payload["code"] != 0:
            if payload["code"] in (-404, 62002, 62004):
                raise LookupError("unavailable video")
            raise RuntimeError("view not available")
        data = payload["data"]
        if data["state"] or data["bvid"] != bv or str(data["owner"]["mid"]) != self.uid:
            raise ValueError("unexpected video or owner")
        counts = {k: data["stat"][k] for k in ("like", "coin", "favorite", "share")}
        if not all(type(v) is int and v >= 0 for v in counts.values()):
            raise ValueError("invalid counters")
        return data["title"], counts, data["pubdate"], data["stat"]["view"]


def moment(label, now):
    stamp = re.search(r"(今天|昨天|\d{4}年\d{1,2}月\d{1,2}日)\s+(\d\d:\d\d)(:\d\d)?", label)
    if not stamp:
        return None
    day, hhmm, seconds = stamp.groups()
    if day in ("今天", "昨天"):
        date = now - timedelta(days=int(day == "昨天"))
    else:
        date = datetime.strptime(day, "%Y年%m月%d日")
    return datetime.fromisoformat(f"{date.date()}T{hhmm}{seconds or ':00'}+08:00").timestamp()


def coin_events(rows, videos):
    multiplicity = Counter()
    for row in rows:
        m = INCOME.fullmatch(" ".join(row.split()))
        if m:
            stamp, amount, bv = m.groups()
            if bv in videos:
                multiplicity[m.groups()] += 1
                key = f"{bv}:{stamp}:{amount}:{multiplicity[m.groups()]}"
                at = datetime.fromisoformat(stamp).replace(tzinfo=CHINA).timestamp()
                yield "coin", key, bv, videos[bv], at, "", "", amount


def verify_page(page, url, uid):
    if page.url == url:
        page.reload(wait_until="domcontentloaded")
    else:
        page.goto(url, wait_until="domcontentloaded")
    if urlsplit(page.url).hostname != urlsplit(url).hostname:
        raise PermissionError("unexpected redirect")
    page.locator(f'header a[href$="space.bilibili.com/{uid}"], '
                 f'header a[href$="space.bilibili.com/{uid}/"], '
                 f'a.header-entry-avatar[href$="space.bilibili.com/{uid}"]').first.wait_for(
        state="attached", timeout=6000)


class Interactions:
    def __init__(self, context, uid):
        self.uid = uid
        self.love = context.new_page()
        self.coin = context.new_page()
        self.cache = set()

    def coins(self, videos, ledger):
        verify_page(self.coin, COIN, self.uid)
        rows = self.coin.locator("table:visible").filter(has_text="打赏").first.locator("tr:visible")
        self.coin.locator("table:visible tr:visible").nth(1).wait_for(timeout=4500)
        values = rows.all_inner_texts()
        if not values and "打赏" in self.coin.locator("body").inner_text():
            raise ValueError("coin table changed")
        matches = list(coin_events(values, videos))
        for event in matches:
            ledger.record_event(*event)
        return len(matches)

    def likes(self, videos, ledger):
        verify_page(self.love, LOVE, self.uid)
        actions = self.love.locator(".interaction-item__action").filter(has_text="赞了我的视频")
        actions.first.wait_for(timeout=6500)
        now = datetime.now(CHINA)
        cards = actions.evaluate_all("""els => els.map(e => {
            const p=e.closest('.interaction-item');
            return [e.innerText,p.querySelector('.interaction-item__metadata').innerText,
                    p.querySelector('.interaction-item__cover img')?.src.split('@')[0],
                    Array.from(p.querySelectorAll('.interaction-item__uname'),a=>a.href)];
        })""")
        error = None
        for index, (label, meta, img, users) in enumerate(cards):
            at = moment(meta, now)
            if at is None or at <= ledger.baseline_at:
                continue
            signature = (label, at, img, tuple(users))
            if signature in self.cache:
                continue
            if index >= actions.count():
                break
            try:
                actions.nth(index).click(timeout=3000)
                detail = self.love.locator(".love-item")
                detail.first.wait_for(timeout=4000)
                heading = self.love.get_by_text(re.compile("^视频[：:]")).first.inner_text(timeout=3000)
                title = re.sub("^视频[：:]", "", heading).strip()
                ids = [k for k, v in videos.items() if v.strip() == title]
                if len(ids) != 1:
                    raise LookupError("video ambiguous")
                bv = ids[0]
                for _ in range(30):
                    data = detail.evaluate_all("""els=>els.map(el=>{
                        const a=el.querySelector('.love-item__uname');
                        return [a?.getAttribute('href'),a?.innerText,el.innerText];
                    })""")
                    for href, name, text in data:
                        match = re.fullmatch(r"(?:https?:)?//space\.bilibili\.com/(\d+)/?", href or "")
                        stamp = moment(text.replace(name or "", "", 1), now)
                        if match and name and stamp and stamp <= time.time() + 60:
                            actor = match[1]
                            ledger.record_event("like", f"{bv}:{actor}:{int(stamp)}", bv,
                                                title, stamp, name, actor)
                    if not data or len(data) % 20 or (moment(data[-1][-1], now) or 0) <= ledger.baseline_at:
                        break
                    detail.last.scroll_into_view_if_needed(timeout=1500)
                    try:
                        detail.nth(len(data)).wait_for(state="attached", timeout=2000)
                    except Exception:
                        break
                if len(self.cache) > 1500:
                    self.cache.clear()
                self.cache.add(signature)
            except Exception as exc:
                error = exc
            finally:
                self.love.goto(LOVE, wait_until="domcontentloaded")
                actions.first.wait_for(timeout=6000)
            if not error:
                break
        if error:
            raise error
        return len(cards)
