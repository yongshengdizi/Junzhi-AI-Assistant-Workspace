"""
Memory 记忆系统（对应规范 §20）。

- 短期记忆：当前会话消息（sessions + messages）
- 长期记忆：用户偏好 / 项目 / 习惯 / 配置（memories 表）
- 向量检索：V1 用关键字匹配占位；生产建议升级为 PostgreSQL + pgvector（§20.3）

所有写入均通过数据库会话，保证「保存会话 / 读取历史 / 保存用户偏好」验收项（§49 E）。
"""

from __future__ import annotations

import json

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Memory, Message, Session, User


class MemoryService:
    def __init__(self, db_session=None) -> None:
        self._own = db_session is None
        self.db = db_session or SessionLocal()

    def close(self) -> None:
        if self._own:
            self.db.close()

    # ---- 短期：会话 ----
    def ensure_user(self, user_id: int = 1, name: str = "阿勇") -> User:
        user = self.db.get(User, user_id)
        if not user:
            user = User(id=user_id, name=name)
            self.db.add(user)
            self.db.commit()
        return user

    def create_session(self, user_id: int = 1) -> Session:
        user = self.ensure_user(user_id)
        sess = Session(user_id=user.id, status="active")
        self.db.add(sess)
        self.db.commit()
        self.db.refresh(sess)
        return sess

    def append_message(self, session_id: int, role: str, content: str,
                       content_type: str = "text") -> Message:
        msg = Message(session_id=session_id, role=role, content=content, content_type=content_type)
        self.db.add(msg)
        self.db.commit()
        return msg

    def get_history(self, session_id: int, limit: int = 30) -> list[Message]:
        stmt = (
            select(Message)
            .where(Message.session_id == session_id)
            .order_by(Message.id.desc())
            .limit(limit)
        )
        rows = self.db.execute(stmt).scalars().all()
        return list(reversed(rows))

    # ---- 长期：偏好 / 项目 ----
    def save_memory(self, user_id: int, category: str, key: str, value: str) -> Memory:
        existing = self.db.execute(
            select(Memory).where(
                Memory.user_id == user_id, Memory.category == category, Memory.key == key
            )
        ).scalar_one_or_none()
        if existing:
            existing.value = value
        else:
            existing = Memory(user_id=user_id, category=category, key=key, value=value)
            self.db.add(existing)
        self.db.commit()
        return existing

    def get_memories(self, user_id: int, category: str | None = None) -> list[Memory]:
        stmt = select(Memory).where(Memory.user_id == user_id)
        if category:
            stmt = stmt.where(Memory.category == category)
        return list(self.db.execute(stmt).scalars().all())

    def save_tool_call(self, tool_name: str, arguments: dict, result: dict,
                       status: str = "success", task_id: int | None = None) -> None:
        """持久化工具调用，作为操作审计来源（§32）。"""
        from app.models import ToolCall

        rec = ToolCall(
            task_id=task_id,
            tool_name=tool_name,
            arguments=json.dumps(arguments, ensure_ascii=False),
            result=json.dumps(result, ensure_ascii=False)[:20000],
            status=status,
        )
        self.db.add(rec)
        self.db.commit()

    def search_memories(self, user_id: int, keyword: str) -> list[Memory]:
        """向量检索占位：关键字匹配（pgvector 升级路径见 §20.3）。"""
        rows = self.db.execute(select(Memory).where(Memory.user_id == user_id)).scalars().all()
        kw = keyword.lower()
        return [m for m in rows if kw in m.key.lower() or kw in m.value.lower()]
