"""Persistent Bilibili interaction baselines and delivery receipts."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import secrets
import sqlite3
import time


BEIJING = timezone(timedelta(hours=8))
STAT_KEYS = ("like", "coin", "favorite", "share")
COUNTERS = {"favorite": "收藏", "share": "分享"}
EVENTS = {"like": "点赞", "coin": "投币", "repost": "转发"}


def _line(value: str, limit: int) -> str:
    value = "".join(c if c.isprintable() else " " for c in value)
    value = " ".join(value.split()).replace("@", "＠").replace("://", "：／／")
    value = re.sub(r"(?<=[\w-])\.(?=[^\W\d_]{2}|[0-9]+\.)", "·", value)
    return value if len(value) <= limit else value[:limit - 1] + "…"


def _validate(bv: str, at: float) -> None:
    if not isinstance(bv, str) or not re.fullmatch(r"BV[A-Za-z0-9]{10}", bv):
        raise ValueError("稿号无效")
    if type(at) not in (float, int) or not 0 <= at < 253402272000:
        raise ValueError("需要 Unix 秒时间戳")


class Ledger:
    def __init__(self, path: Path, scope: str):
        if not isinstance(scope, str) or not scope.strip():
            raise ValueError("账号和群标识不能为空")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._last_check = 0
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
                    CREATE TABLE IF NOT EXISTS outbox (
                        id INTEGER PRIMARY KEY, text TEXT NOT NULL, marker TEXT UNIQUE NOT NULL,
                        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sending','sent')),
                        message_id TEXT UNIQUE
                    );
                    CREATE INDEX IF NOT EXISTS delivery_queue ON outbox(status, id);
                """)
                db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?, ?)", (scope, time.time()))
                saved, self.baseline_at = db.execute("SELECT scope, baseline FROM settings").fetchone()
                if saved != scope:
                    raise ValueError("台账绑定的账号或目标群不一致")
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

    def _queue(self, bv: str, title: str, at: float, detail: str, label: str) -> None:
        marker = "HD" + secrets.token_hex(6)
        stamp = datetime.fromtimestamp(at, BEIJING).strftime("%Y-%m-%d %H:%M:%S")
        text = (f"{detail}\n《{_line(title, 120) or '未命名视频'}》\n"
                f"https://www.bilibili.com/video/{bv}/\n{label} {stamp}（北京时间）\n{marker}")
        self._db.execute("INSERT INTO outbox(text, marker) VALUES (?, ?)", (text, marker))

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
                for key, label in COUNTERS.items():
                    for _ in range(prior[key], counts[key]):
                        self._queue(bv, title, at, f"B站 · {label}计数 +1", "发现时间")
            db.execute("""
                UPDATE videos SET likes=max(likes, ?), coins=max(coins, ?),
                    favorite=max(favorite, ?), share=max(share, ?), observed=? WHERE bv=?
            """, (*values, at, bv))

    def record_event(self, kind: str, key: str, bv: str, title: str, at: float | None,
                     name: str = "", uid: str = "", amount: str = "") -> None:
        _validate(bv, 0 if at is None else at)
        if kind not in EVENTS or not key.strip():
            raise ValueError("无效的互动类型或标识")
        with self._db as db:
            inserted = db.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (kind, key))
            if not inserted.rowcount or at is None or at <= self.baseline_at:
                return
            detail = f"B站 · 新{EVENTS[kind]}"
            if kind == "coin" and re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,8})?", amount):
                detail += f"（硬币收入 {amount}）"
            actor = _line(name, 64)
            if actor:
                detail += f"\n{actor}"
            if re.fullmatch(r"[1-9][0-9]{0,19}", uid):
                detail += f"\nhttps://space.bilibili.com/{uid}"
            self._queue(bv, title, at, detail, "记录时间")

    def next(self, skip_sending: bool = False) -> dict | None:
        for status in (("pending",) if skip_sending else ("sending", "pending")):
            row = self._db.execute("""
                SELECT id, text, marker, status FROM outbox WHERE status=?
                ORDER BY id <= ?, id LIMIT 1
            """, (status, self._last_check if status == "sending" else 0)).fetchone()
            if row:
                if status == "sending":
                    self._last_check = row["id"]
                return dict(row)
        return None

    def sending(self, id: int) -> bool:
        with self._db as db:
            return db.execute("UPDATE outbox SET status='sending' WHERE id=? AND status='pending'",
                              (id,)).rowcount == 1

    def retry(self, id: int) -> None:
        with self._db as db:
            db.execute("UPDATE outbox SET status='pending' WHERE id=? AND status='sending'", (id,))

    def sent(self, id: int, message_id: str | int) -> None:
        receipt = str(message_id)
        if not re.fullmatch(r"[1-9][0-9]*", receipt):
            raise ValueError("消息回执无效")
        with self._db as db:
            updated = db.execute("""
                UPDATE outbox SET status='sent', message_id=?
                WHERE id=? AND (status='sending' OR message_id=?)
            """, (receipt, id, receipt))
            if not updated.rowcount:
                raise ValueError("消息未领取或原回执不符")

    def counts(self) -> dict:
        result = dict(pending=0, sending=0, sent=0)
        result.update(self._db.execute("SELECT status, count(*) FROM outbox GROUP BY status"))
        result["videos"] = self._db.execute("SELECT count(*) FROM videos").fetchone()[0]
        return result

    def close(self) -> None:
        self._db.close()
