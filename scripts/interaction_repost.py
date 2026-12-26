"""Read public reposts from the space feed and its visible reaction lists."""

import json
import re
import time
from contextlib import closing, contextmanager
from pathlib import Path


VIDEO = re.compile(r"https?://(?:www\.)?bilibili\.com/video/(BV[\da-zA-Z]{10})(?:[/?#]|$)")
DYNAMIC = re.compile(r"https?://t\.bilibili\.com/(\d+)(?:[/?#]|$)")
PROFILE = re.compile(r"https?://space\.bilibili\.com/(\d+)(?:[/?#]|$)")


def _batches(items):
    from playwright.sync_api import TimeoutError

    seen = 0
    for _ in range(60):
        try:
            items.nth(seen).wait_for(state="attached", timeout=2500 if seen else 10000)
        except TimeoutError:
            if seen:
                return
            raise
        end = items.count()
        yield seen, end
        items.nth(end - 1).scroll_into_view_if_needed()
        seen = end


@contextmanager
def _popup(trigger, pattern):
    with trigger.page.expect_popup(timeout=6000) as popup:
        trigger.click(timeout=5000)
    with closing(popup.value) as page:
        page.wait_for_url(pattern, wait_until="commit", timeout=6000)
        yield page, pattern.match(page.url)[1]


def _reactions(card, expected):
    from playwright.sync_api import Error

    try:
        with _popup(card.locator(".bili-dyn-time").first, DYNAMIC) as (page, post):
            page.get_by_text(re.compile(r"^\s*赞与转发")).first.click(timeout=8000)
            page.set_default_timeout(5000)
            items = page.locator(".reaction-item")
            users = []
            for start, end in _batches(items):
                for i in range(start, end):
                    item = items.nth(i)
                    action = item.locator(".reaction-item__action", has_text=re.compile(r"^\s*转发了\s*$"))
                    if not action.count():
                        continue
                    name = item.locator(".reaction-item__name").first.inner_text().strip()
                    name = name.removesuffix("转发了").strip()
                    if not name:
                        return None
                    with _popup(item.locator(".reaction-item__face").first, PROFILE) as (_, uid):
                        users.append((name, uid))
                if len(users) >= expected:
                    return post, users
    except Error:
        return None
    return None


class Reposts:
    def __init__(self, context, uid: str, path: Path | None = None):
        if not re.fullmatch(r"[0-9]+", uid):
            raise ValueError("Invalid space UID")
        self.context = context
        self.uid = uid
        default_dir = Path(__file__).resolve().parents[1] / "work" / "interactions"
        self.path = path or default_dir / f"reposts-{uid}.json"
        self.state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _cards(self, videos):
        remaining = set(videos)
        with closing(self.context.new_page()) as page:
            page.goto(f"https://space.bilibili.com/{self.uid}/dynamic", wait_until="domcontentloaded",
                      timeout=15000)
            cards = page.locator(".bili-dyn-item__main")
            for start, end in _batches(cards):
                rows = cards.evaluate_all("""(cards, start) => cards.slice(start).map(card => [
                    card.querySelector('a.bili-dyn-card-video')?.href,
                    card.querySelector('.bili-dyn-action.forward')?.innerText
                ])""", start)
                for i, (url, label) in enumerate(rows[:end - start], start):
                    match = VIDEO.match(url or "")
                    if not match or match[1] not in remaining or not label:
                        continue
                    value = label.strip().removeprefix("转发").strip().replace(",", "")
                    if not value.isdecimal() and label.strip() != "转发":
                        continue
                    bv = match[1]
                    remaining.remove(bv)
                    yield bv, int(value or 0), cards.nth(i)
                    if not remaining:
                        return

    def scan(self, videos: dict[str, str], ledger) -> int:
        """Return the number of video cards checked with a complete baseline."""
        if not videos:
            return 0
        checked = 0
        updated = self.state.copy()
        with closing(self._cards(videos)) as cards:
            for bv, count, card in cards:
                key = f"repost:{self.uid}:{bv}"
                previous = self.state.get(bv, {})
                post = previous.get("post")
                seeded = ledger.seeded(key)
                if seeded and previous.get("count") == count:
                    checked += 1
                    continue
                if count:
                    result = _reactions(card, count)
                    if result is None:
                        continue
                    observed, users = result
                    current = seeded and post in (None, observed)
                    stamp = time.time() if current else 0
                    for name, uid in users:
                        ledger.record_event("repost", f"{observed}:{uid}", bv, videos[bv], stamp, name, uid)
                    post = observed
                if not seeded:
                    ledger.seed(key)
                updated[bv] = {"post": post, "count": count}
                checked += 1
        if updated != self.state:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(updated), encoding="utf-8")
            tmp.replace(self.path)
            self.state = updated
        return checked
