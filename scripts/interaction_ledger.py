"""Local interaction history. Snapshot changes and deduplication commit together."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import time

if __package__:
    from .interaction_summary import write_summary
else:
    from interaction_summary import write_summary


BEIJING = timezone(timedelta(hours=8))
STAT_KEYS = ("like", "coin", "favorite", "share")
LEGACY = {"收藏计数 +1": "favorite", "分享计数 +1": "share", "新点赞": "like",
          "新投币": "coin", "新转发": "repost"}


def _validate(bv: str, at: float) -> None:
    if not isinstance(bv, str) or not re.fullmatch(r"BV[A-Za-z0-9]{10}", bv):
        raise ValueError("稿号无效")
    if type(at) not in (float, int) or not 0 <= at < 253402272000:
        raise ValueError("需要 Unix 秒时间戳")


def _import_notification(text):
    lines = text.splitlines()
    description = lines[0].removeprefix("B站 · ").split("（")[0]
    kind = LEGACY[description]
    bv = lines[-3].rstrip("/").split("/")[-1]
    title = lines[-4].removeprefix("《").removesuffix("》")
    stamp = lines[-2].split(" ", 1)[1].split("（")[0]
    at = datetime.fromisoformat(stamp).replace(tzinfo=BEIJING).timestamp()
    _validate(bv, at)
    amount = re.search(r"硬币收入 ([0-9.]+)", lines[0])
    actor = lines[1:-4]
    uid = ""
    if actor and re.fullmatch(r"https://space\.bilibili\.com/[0-9]+", actor[-1]):
        uid = actor.pop().split("/")[-1]
    return kind, bv, title, at, " ".join(actor), uid, amount[1] if amount else ""


class Ledger:
    def __init__(self, path: Path, scope: str):
        if not isinstance(scope, str) or not scope.strip():
            raise ValueError("账号标识不能为空")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, timeout=10)
        self._db.row_factory = sqlite3.Row
        try:
            with self._db as db:
                db.executescript("""
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS settings (
                        id INTEGER PRIMARY KEY CHECK (id=1), scope TEXT NOT NULL, baseline REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS seen (
                        kind TEXT, key TEXT, PRIMARY KEY (kind, key)
                    );
                    CREATE TABLE IF NOT EXISTS videos (
                        bv TEXT PRIMARY KEY, likes INTEGER, coins INTEGER,
                        favorite INTEGER, share INTEGER, observed REAL
                    );
                    CREATE TABLE IF NOT EXISTS events (
                        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, bv TEXT NOT NULL,
                        title TEXT NOT NULL, at REAL NOT NULL, name TEXT NOT NULL,
                        uid TEXT NOT NULL, amount TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS interaction_time ON events(at);
                """)
                db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?, ?)", (scope, time.time()))
                saved, self.baseline_at = db.execute("SELECT scope, baseline FROM settings").fetchone()
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='outbox'").fetchone():
                    old = json.loads(saved)
                    if not isinstance(old, list) or len(old) != 3 or old[0] != scope:
                        raise ValueError("原台账与当前账号不一致")
                    for row in db.execute("SELECT text FROM outbox ORDER BY id"):
                        self._append(*_import_notification(row[0]))
                    db.execute("ALTER TABLE outbox RENAME TO archived_notifications")
                    db.execute("UPDATE settings SET scope=? WHERE id=1", (scope,))
                elif saved != scope:
                    raise ValueError("台账绑定的账号不一致")
        except Exception:
            self.close()
            raise

    def seeded(self, key: str) -> bool:
        return self._db.execute("SELECT 1 FROM seen WHERE kind='seed' AND key=?", (key,)).fetchone() is not None

    def seed(self, key: str) -> None:
        if not key.strip():
            raise ValueError("缺少基线标识")
        with self._db as db:
            db.execute("INSERT OR IGNORE INTO seen VALUES ('seed', ?)", (key,))

    def _append(self, kind, bv, title, at, name="", uid="", amount=""):
        self._db.execute("INSERT INTO events(kind,bv,title,at,name,uid,amount) VALUES (?,?,?,?,?,?,?)",
                         (kind, bv, title, at, name, uid, amount))

    def record_counts(self, bv: str, title: str, counts: dict, at: float) -> None:
        _validate(bv, at)
        if not isinstance(counts, dict) or any(
                type(counts.get(k)) is not int or not 0 <= counts[k] < 2**63 for k in STAT_KEYS):
            raise ValueError("互动快照需要完整的非负整数统计")
        with self._db as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM videos WHERE bv=?", (bv,)).fetchone()
            values = [counts[k] for k in STAT_KEYS]
            if prior is None:
                db.execute("INSERT INTO videos VALUES (?, ?, ?, ?, ?, ?)", (bv, *values, at))
                return
            if at < prior["observed"]:
                return
            if at > self.baseline_at:
                for key in ("favorite", "share"):
                    for _ in range(prior[key], counts[key]):
                        self._append(key, bv, title, at)
            db.execute("""
                UPDATE videos SET likes=max(likes, ?), coins=max(coins, ?),
                    favorite=max(favorite, ?), share=max(share, ?), observed=? WHERE bv=?
            """, (*values, at, bv))

    def record_event(self, kind: str, key: str, bv: str, title: str, at: float | None,
                     name: str = "", uid: str = "", amount: str = "") -> None:
        _validate(bv, 0 if at is None else at)
        if kind not in ("like", "coin", "repost") or not key.strip():
            raise ValueError("无效的互动类型或标识")
        with self._db as db:
            inserted = db.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (kind, key))
            if not inserted.rowcount or at is None or at <= self.baseline_at:
                return
            if kind == "coin":
                name = uid = ""
            else:
                amount = ""
            if not re.fullmatch(r"[1-9][0-9]{0,19}", uid):
                uid = ""
            self._append(kind, bv, title, at, name, uid, amount)

    def counts(self) -> dict:
        videos, events = self._db.execute(
            "SELECT (SELECT count(*) FROM videos), (SELECT count(*) FROM events)").fetchone()
        return dict(videos=videos, events=events)

    def write_summary(self, path: Path) -> None:
        write_summary(self._db, path, time.time())

    def close(self) -> None:
        self._db.close()
