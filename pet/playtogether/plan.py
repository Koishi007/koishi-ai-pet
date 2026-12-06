"""计划表：模型用 plan 工具建计划并逐节点推进，按游戏名存在 pet.db。"""

import logging
import sqlite3
import threading
import time
from dataclasses import dataclass

from pet.db import get_conn

logger = logging.getLogger(__name__)

# 节点状态：模型只能写这三个值
PLAN_STATUSES = ("pending", "in_progress", "completed")

# 一份计划最多几步；超出时让模型合并步骤
PLAN_MAX_ITEMS = 5

_STATUS_LABELS = {"pending": "待办", "in_progress": "进行中", "completed": "已完成"}


@dataclass
class PlanNode:
    """一步计划。`seq` 同时是注入时显示的编号与 `update` 的定位键，从 1 起。"""

    seq: int
    text: str
    status: str
    created: float
    updated: float


class PlanBoard:
    """当前计划；工具线程写、回合线程读，内部加锁。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._nodes: list[PlanNode] = []
        self._goal = ""
        self._created = 0.0
        self._notice = ""
        self._game = ""
        self._conn: sqlite3.Connection | None = None

    def load(self, game: str, db_path: str | None = None) -> None:
        """绑定游戏名并读回库里这一份计划；库不可用时按空计划继续。"""
        with self._lock:
            self._close_conn()
            self._game = str(game or "")
            self._notice = ""
            self._nodes, self._goal, self._created = self._read(db_path) if self._game else ([], "", 0.0)

    def create(self, steps, goal: str = "") -> str:
        """新建一份计划并覆盖旧的；第一步直接置为进行中。入参不合法时返回错误说明。"""
        texts, error = self._check_steps(steps)
        if error:
            return error
        now = time.time()
        with self._lock:
            self._goal = str(goal or "").strip()
            self._created = now
            self._nodes = [
                PlanNode(seq=index, text=text,
                         status="in_progress" if index == 1 else "pending",
                         created=now, updated=now)
                for index, text in enumerate(texts, 1)
            ]
            self._notice = ""
            self._write()
        return ""

    def update(self, seq: int | str | None = None, status: str | None = None,
               text: str | None = None, add: str | None = None) -> str:
        """推进单个节点；`add` 追加一步。入参不合法或不属于本计划时返回错误说明。"""
        if add is not None:
            return self._append(add)
        if seq is None:
            return "update 要给 id，或用 add 追加一步"
        try:
            wanted = int(str(seq).strip())
        except (TypeError, ValueError):
            return f"id 要是数字，收到 {seq!r}"
        if status is not None and status not in PLAN_STATUSES:
            return f"status 必须是 {'/'.join(PLAN_STATUSES)}"
        new_text = None if text is None else str(text).strip()
        if text is not None and not new_text:
            return "text 不能为空"
        if status is None and new_text is None:
            return "update 至少要给 status 或 text"
        now = time.time()
        with self._lock:
            node = next((item for item in self._nodes if item.seq == wanted), None)
            if node is None:
                have = "、".join(str(item.seq) for item in self._nodes) or "无"
                return f"没有第 {wanted} 步；现有编号：{have}"
            if status == "in_progress":
                busy = next((item for item in self._nodes
                             if item.status == "in_progress" and item.seq != wanted), None)
                if busy is not None:
                    return f"第 {busy.seq} 步还在进行中，先把它标成 completed 再推进第 {wanted} 步"
            if status is not None:
                node.status = status
            if new_text is not None:
                node.text = new_text
            node.updated = now
            self._write()
        return ""

    def text(self) -> str:
        """注入用的计划正文；没有计划返回空串。"""
        with self._lock:
            nodes = list(self._nodes)
            goal = self._goal
        if not nodes:
            return ""
        done = sum(1 for node in nodes if node.status == "completed")
        head = f"当前计划（{self._overall(nodes)}；{done}/{len(nodes)} 完成"
        head += f"；目标：{goal}）：" if goal else "）："
        rows = [f"{node.seq}. {_STATUS_LABELS.get(node.status, node.status)}｜{node.text}"
                for node in nodes]
        if done == len(nodes):
            rows.append("这份计划已全部完成，可制定新计划。")
        return head + "\n" + "\n".join(rows)

    @staticmethod
    def _overall(nodes: list[PlanNode]) -> str:
        """整份计划的总体状态，由节点状态推出。"""
        if not nodes:
            return ""
        if all(node.status == "completed" for node in nodes):
            return "已完成"
        if all(node.status == "pending" for node in nodes):
            return "未开始"
        return "进行中"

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

    def snapshot(self) -> dict:
        """面板与工具回执用的只读副本：计划头加节点列表。"""
        with self._lock:
            nodes = list(self._nodes)
            return {
                "goal": self._goal,
                "status": self._overall(nodes),
                "created": self._created,
                "nodes": [{"id": str(node.seq), "text": node.text, "status": node.status,
                           "created": node.created, "updated": node.updated}
                          for node in nodes],
            }

    def clear(self) -> None:
        """清空内存里的计划与提示，并删掉库里这一份。"""
        with self._lock:
            self._nodes = []
            self._goal = ""
            self._created = 0.0
            self._notice = ""
            if not self._game or self._conn is None:
                return
            try:
                self._conn.execute("DELETE FROM playtogether_plan_node WHERE game=?", (self._game,))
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

    def _append(self, text) -> str:
        """在末尾追加一步，状态为待办。"""
        value = str(text).strip()
        if not value:
            return "add 要给这一步要做什么"
        now = time.time()
        with self._lock:
            if len(self._nodes) >= PLAN_MAX_ITEMS:
                return f"最多 {PLAN_MAX_ITEMS} 步，先合并或删掉一步再加"
            seq = max((node.seq for node in self._nodes), default=0) + 1
            self._nodes.append(PlanNode(seq=seq, text=value, status="pending",
                                        created=now, updated=now))
            self._write()
        return ""

    def _read(self, db_path: str | None) -> tuple[list[PlanNode], str, float]:
        """读回库里这一份计划；表不存在或内容损坏时按空计划处理。"""
        conn = self._connect(db_path)
        if conn is None:
            return [], "", 0.0
        try:
            head = conn.execute("SELECT goal, created FROM playtogether_plan WHERE game=?",
                                (self._game,)).fetchone()
            rows = conn.execute(
                "SELECT seq, text, status, created, updated FROM playtogether_plan_node "
                "WHERE game=? ORDER BY seq ASC", (self._game,)).fetchall()
        except sqlite3.Error as e:
            logger.warning(f"[PlanBoard] read failed: {e}")
            return [], "", 0.0
        nodes = [PlanNode(int(row["seq"]), str(row["text"]), str(row["status"]),
                          float(row["created"]), float(row["updated"])) for row in rows]
        if head is None:
            return nodes, "", 0.0
        return nodes, str(head["goal"] or ""), float(head["created"] or 0.0)

    def _write(self) -> None:
        """把计划头与节点整份写回库里；没绑定游戏名或库不可用时只留内存。"""
        if not self._game or self._conn is None:
            return
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO playtogether_plan (game, goal, created, updated) "
                "VALUES (?, ?, ?, ?)", (self._game, self._goal, self._created, time.time()))
            self._conn.execute("DELETE FROM playtogether_plan_node WHERE game=?", (self._game,))
            self._conn.executemany(
                "INSERT INTO playtogether_plan_node (game, seq, text, status, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(self._game, node.seq, node.text, node.status, node.created, node.updated)
                 for node in self._nodes])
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
                        goal    TEXT NOT NULL DEFAULT '',
                        created REAL NOT NULL,
                        updated REAL NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS playtogether_plan_node (
                        game    TEXT NOT NULL,
                        seq     INTEGER NOT NULL,
                        text    TEXT NOT NULL,
                        status  TEXT NOT NULL,
                        created REAL NOT NULL,
                        updated REAL NOT NULL,
                        PRIMARY KEY (game, seq)
                    )
                """)
                conn.commit()
                self._conn = conn
            except Exception as e:
                logger.warning(f"[PlanBoard] init failed: {e}")
                self._conn = None
        return self._conn

    @staticmethod
    def _check_steps(steps) -> tuple[list[str], str]:
        """建计划的入参校验；返回步骤正文与错误说明，错误优先。"""
        if not isinstance(steps, list):
            return [], "steps 必须是数组"
        if not steps:
            return [], "steps 至少一步"
        if len(steps) > PLAN_MAX_ITEMS:
            return [], f"最多 {PLAN_MAX_ITEMS} 步，收到 {len(steps)} 步"
        texts = []
        for index, step in enumerate(steps, 1):
            value = str(step.get("text") if isinstance(step, dict) else step).strip()
            if not value:
                return [], f"第 {index} 步是空的"
            texts.append(value)
        return texts, ""
