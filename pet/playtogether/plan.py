"""计划表：模型用 `plan` 工具写下的步骤与状态；会话持有，每轮注入，按游戏名存在 `pet.db`。"""

import json
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass

from pet.db import get_conn

logger = logging.getLogger(__name__)

# 步骤状态：模型只能写这三个值
PLAN_STATUSES = ("pending", "in_progress", "completed")

# 一份计划最多几步；超出时让模型合并步骤
PLAN_MAX_ITEMS = 5

_STATUS_LABELS = {"pending": "待办", "in_progress": "进行中", "completed": "已完成"}


@dataclass
class PlanItem:
    """一步计划。`id` 由模型给，同一份计划里唯一。"""

    id: str
    text: str
    status: str


class PlanBoard:
    """当前计划；工具线程写、回合线程读，内部加锁。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._items: list[PlanItem] = []
        self._notice = ""
        self._game = ""
        self._conn: sqlite3.Connection | None = None

    def load(self, game: str, db_path: str | None = None) -> None:
        """绑定游戏名并读回库里这一份计划；库不可用时按空计划继续。"""
        with self._lock:
            self._close_conn()
            self._game = str(game or "")
            self._notice = ""
            self._items = self._read(db_path) if self._game else []

    def set(self, items) -> str:
        """整体覆盖当前计划；入参不合法时返回错误说明，状态保持原样。"""
        error = self._check(items)
        if error:
            return error
        with self._lock:
            self._items = [PlanItem(str(item["id"]).strip(), str(item["text"]).strip(),
                                    str(item["status"]).strip()) for item in items]
            self._write()
        return ""

    def text(self) -> str:
        """注入用的计划正文；没有计划返回空串。"""
        with self._lock:
            items = list(self._items)
        if not items:
            return ""
        rows = [f"{item.id}. {_STATUS_LABELS.get(item.status, item.status)}｜{item.text}"
                for item in items]
        return "当前计划（用 plan 工具更新）：\n" + "\n".join(rows)

    def take_notice(self) -> str:
        """取走并清空附带提示。"""
        with self._lock:
            notice, self._notice = self._notice, ""
        return notice

    def note_wish_closed(self, texts: list[str]) -> None:
        """记下已达成或已过期的心愿，提示模型复核计划。"""
        listed = "、".join(text for text in texts if text)
        if not listed:
            return
        with self._lock:
            self._notice = f"心愿已达成或过期：{listed}；复核计划"

    def snapshot(self) -> list[dict]:
        """面板与工具回执用的只读副本。"""
        with self._lock:
            return [{"id": item.id, "text": item.text, "status": item.status}
                    for item in self._items]

    def clear(self) -> None:
        """清空内存里的计划与提示，并删掉库里这一份。"""
        with self._lock:
            self._items = []
            self._notice = ""
            if not self._game or self._conn is None:
                return
            try:
                self._conn.execute("DELETE FROM playtogether_plan WHERE game=?", (self._game,))
                self._conn.commit()
            except sqlite3.Error as e:
                logger.warning(f"[PlanBoard] delete failed: {e}")

    def close(self) -> None:
        """关闭库连接；内存里的计划保留。"""
        with self._lock:
            self._close_conn()

    def _close_conn(self) -> None:
        """关闭连接并清掉引用。"""
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.close()

    def _read(self, db_path: str | None) -> list[PlanItem]:
        """读回库里这一份计划；表不存在或内容损坏时按空计划处理。"""
        conn = self._connect(db_path)
        if conn is None:
            return []
        try:
            row = conn.execute("SELECT items FROM playtogether_plan WHERE game=?",
                               (self._game,)).fetchone()
            raw = json.loads(row["items"] or "[]") if row is not None else []
        except (sqlite3.Error, TypeError, ValueError) as e:
            logger.warning(f"[PlanBoard] read failed: {e}")
            return []
        return [PlanItem(str(item.get("id") or ""), str(item.get("text") or ""),
                         str(item.get("status") or ""))
                for item in raw if isinstance(item, dict)]

    def _write(self) -> None:
        """把当前计划整份写回库里；没绑定游戏名或库不可用时只留内存。"""
        if not self._game or self._conn is None:
            return
        payload = json.dumps([{"id": item.id, "text": item.text, "status": item.status}
                              for item in self._items], ensure_ascii=False)
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO playtogether_plan (game, items, updated) VALUES (?, ?, ?)",
                (self._game, payload, time.time()))
            self._conn.commit()
        except sqlite3.Error as e:
            logger.warning(f"[PlanBoard] write failed: {e}")

    def _connect(self, db_path: str | None) -> sqlite3.Connection | None:
        """首次使用时建连接与表；失败后不再重试，按内存态运行。"""
        if self._conn is None:
            try:
                conn = get_conn(db_path)
                conn.row_factory = sqlite3.Row
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS playtogether_plan (
                        game    TEXT PRIMARY KEY,
                        items   TEXT NOT NULL,
                        updated REAL NOT NULL
                    )
                """)
                conn.commit()
                self._conn = conn
            except Exception as e:
                logger.warning(f"[PlanBoard] init failed: {e}")
                self._conn = None
        return self._conn

    @staticmethod
    def _check(items) -> str:
        """入参校验；返回空串表示可以写入。"""
        if not isinstance(items, list):
            return "items 必须是数组"
        if len(items) > PLAN_MAX_ITEMS:
            return f"最多 {PLAN_MAX_ITEMS} 步，收到 {len(items)} 步"
        seen: set[str] = set()
        running = 0
        for index, item in enumerate(items, 1):
            if not isinstance(item, dict):
                return f"第 {index} 步不是对象"
            ident = str(item.get("id") or "").strip()
            text = str(item.get("text") or "").strip()
            status = str(item.get("status") or "").strip()
            if not ident or not text:
                return f"第 {index} 步缺 id 或 text"
            if status not in PLAN_STATUSES:
                return f"第 {index} 步的 status 必须是 {'/'.join(PLAN_STATUSES)}"
            if ident in seen:
                return f"id {ident} 重复"
            seen.add(ident)
            if status == "in_progress":
                running += 1
        if running > 1:
            return "同时只能有一步 in_progress"
        return ""
