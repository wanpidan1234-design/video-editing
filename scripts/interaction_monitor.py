"""Local-only Bilibili interaction monitor. Launch under the Windows user."""

import argparse
from contextlib import contextmanager, closing
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

if __package__:
    from .interaction_bili import Interactions, Public, registered
    from .interaction_ledger import Ledger
    from .interaction_repost import Reposts
else:
    from interaction_bili import Interactions, Public, registered
    from interaction_ledger import Ledger
    from interaction_repost import Reposts


ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
STATE = WORK / "interactions"
DB = STATE / "activity.sqlite3"
PROFILE = Path(os.environ.get("LOCALAPPDATA", str(STATE))) / "InterviewActivity" / "browser"


def read(file):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def settings():
    return str(read(WORK / "qa-settings.json")["expected_uid"])


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def warn_local(source):
    labels = {"like": "点赞", "coin": "投币", "repost": "公开转发",
              "public": "视频计数", "browser": "后台浏览器"}
    text = labels[source] + "连续检查失败，请检查网络和登录状态。"
    task = Path(__file__).with_name("interaction_task.ps1")
    try:
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(task),
                        "warn", text], timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        pass


def report(file, **values):
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(time=stamp(), pid=os.getpid(), **values),
                              ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(file)


@contextmanager
def exclusive():
    import msvcrt
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "monitor.lock").open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
            return
        yield True


def interval(published, views, now):
    return 20 if now - published < 48 * 3600 or views >= 500 else 120


def counters(uid, halt, once=False):
    client = Public(uid)
    with closing(Ledger(DB, uid)) as ledger:
        due, failures, last, titles = {}, {}, {}, {}
        if (STATE / "public.json").exists():
            titles = read(STATE / "public.json").get("titles", {})
        refresh = backoff = summary_due = 0
        while not halt.is_set():
            now = time.time()
            if now >= summary_due and not once:
                try:
                    ledger.write_summary(STATE / "汇总.html")
                    summary_due = now + 30
                except OSError:
                    summary_due = now + 10
            if now >= refresh:
                videos = registered(ROOT)
                due = {k: due.get(k, 0) for k in videos}
                refresh = now + 45
            bv = min(due, key=due.get)
            if due[bv] > now:
                if once:
                    return int(bool(failures))
                halt.wait(min(2, due[bv] - now))
                continue
            delay = 0.9
            try:
                title, counts, published, views = client.fetch(bv)
                ledger.record_counts(bv, title, counts, time.time())
                titles[bv] = title
                last[bv] = int(time.time())
                due[bv] = float("inf") if once else now + interval(published, views, now)
                failures.pop(bv, None)
                backoff = 0
            except Exception as exc:
                failures[bv] = type(exc).__name__
                due[bv] = float("inf") if once else now + 150
                if not isinstance(exc, (LookupError, ValueError)):
                    backoff = min(600, 2 * backoff or 30)
                    if backoff == 120:
                        warn_local("public")
                    delay = backoff
            report(STATE / "public.json", registered=len(due), sampled=len(last),
                   failures=failures, last_ok=max(last.values(), default=0),
                   titles=titles, counts=ledger.counts(), delay=delay)
            halt.wait(delay)


def browser_context(engine, visible=False):
    context = engine.chromium.launch_persistent_context(
        PROFILE, channel="chrome", headless=not visible, no_viewport=visible,
        args=["--disable-background-mode", "--disable-sync", "--no-default-browser-check",
              "--mute-audio"], timezone_id="Asia/Shanghai", locale="zh-CN")
    context.set_default_timeout(8000)
    context.set_default_navigation_timeout(15000)
    return context


def login(engine, uid):
    with closing(browser_context(engine, True)) as context:
        bili = context.pages[0] if context.pages else context.new_page()
        bili.goto("https://passport.bilibili.com/login", wait_until="commit")
        bili.bring_to_front()
        while not bili.is_closed():
            if bili.locator(f'a[href*="space.bilibili.com/{uid}"]').count():
                bili.wait_for_timeout(2000)
                return
            bili.wait_for_timeout(1500)


def browser_loop(engine, uid, ledger, once=False, worker=None):
    with closing(browser_context(engine)) as context:
        feeds = Interactions(context, uid)
        shares = Reposts(context, uid, STATE / "reposts.json")
        state, due, retries = {}, {}, {}
        public_file = STATE / "public.json"
        while once or not any((STATE / flag).exists() for flag in ("stop", "login.request")):
            if worker is not None and not worker.is_alive():
                return
            if not context.pages or (context.browser is not None and not context.browser.is_connected()):
                raise ConnectionError("browser exited")
            now = time.monotonic()
            if due.get("catalog", 0) <= now:
                if settings() != uid:
                    raise ValueError("configuration changed")
                videos = registered(ROOT)
                if public_file.exists():
                    for bv, title in read(public_file)["titles"].items():
                        if bv in videos:
                            videos[bv] = title
                due["catalog"] = now + 30
            for label, period, fn in (("like", 10, lambda: feeds.likes(videos, ledger)),
                                      ("coin", 15, lambda: feeds.coins(videos, ledger)),
                                      ("repost", 60, lambda: shares.scan(videos, ledger))):
                if due.get(label, 0) > now:
                    continue
                try:
                    result = fn()
                    if not result and label != "coin":
                        raise RuntimeError("empty result")
                    state[label] = dict(ok=True, time=stamp(), result=result)
                    retries[label] = 0
                except Exception as exc:
                    state[label] = dict(ok=False, time=stamp(), error=type(exc).__name__)
                    retries[label] = min(300, 2 * retries.get(label, 0) or 20)
                    if retries[label] == 80:
                        warn_local(label)
                due[label] = time.monotonic() + max(period, retries[label])
                report(STATE / "browser.json", sources=state, counts=ledger.counts())
            if once:
                return state
            if now >= due.get("heartbeat", 0):
                report(STATE / "browser.json", sources=state, counts=ledger.counts())
                due["heartbeat"] = now + 10
            context.pages[0].wait_for_timeout(800)


def run(mode):
    from playwright.sync_api import sync_playwright
    uid = settings()
    halt = threading.Event()
    if mode == "run" and any((STATE / key).exists() for key in ("stop", "login.request")):
        return 0
    if mode == "baseline":
        return counters(uid, halt, once=True)
    with closing(Ledger(DB, uid)) as ledger, sync_playwright() as engine:
        if mode == "login":
            return login(engine, uid)
        if mode == "check":
            state = browser_loop(engine, uid, ledger, once=True)
            print(json.dumps(state))
            return 0 if state and all(v["ok"] for v in state.values()) else 1
        worker = threading.Thread(target=counters, args=(uid, halt), daemon=True)
        worker.start()
        attempts = 0
        try:
            while worker.is_alive() and not (STATE / "stop").exists():
                if (STATE / "login.request").exists():
                    return 0
                try:
                    browser_loop(engine, uid, ledger, worker=worker)
                except Exception as exc:
                    report(STATE / "browser.json", error=type(exc).__name__, counts=ledger.counts())
                    attempts += 1
                    if attempts == 3:
                        warn_local("browser")
                    for _ in range(30):
                        if (STATE / "stop").exists() or (STATE / "login.request").exists():
                            return 0
                        time.sleep(1)
            if not worker.is_alive():
                return 1
        finally:
            halt.set()
            worker.join(timeout=11)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["run", "baseline", "status", "check", "login", "summary"], default="run", nargs="?")
    mode = parser.parse_args().mode
    if mode == "status":
        for file in ("public.json", "browser.json", "fatal.json"):
            if (STATE / file).exists():
                row = read(STATE / file)
                row.pop("titles", None)
                print(file, json.dumps(row, ensure_ascii=False))
        return 0
    if mode == "summary":
        with closing(Ledger(DB, settings())) as ledger:
            ledger.write_summary(STATE / "汇总.html")
        return 0
    with exclusive() as acquired:
        if not acquired:
            return 2
        try:
            return run(mode)
        except Exception as exc:
            report(STATE / "fatal.json", error=type(exc).__name__)
            if sys.stderr:
                raise
            return 1


if __name__ == "__main__":
    sys.exit(main())
