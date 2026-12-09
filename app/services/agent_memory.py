"""
Agent 记忆存储（本地 JSON）
===========================
会话历史与跨会话长期记忆的落盘层，不依赖数据库。

存储布局（根目录由 .env 的 AGENT_STORAGE_DIR 控制，默认 storage/agent）：
- sessions/{session_id}.json  单会话完整消息流
    {
      "id": "...", "user_id": "...", "assistant_type": "coding", "title": "...",
      "created_at": 1767225600000, "updated_at": 1767225600000,
      "messages": [{"id": "m-...", "role": "user", "content": "...", "timestamp": 1767225600000}]
    }
- memory/{user_id}.json       【V1，已由 V2 取代】该用户的长期记忆条目（迁移后改 .bak）
- memory/{user_id}/           【V2，AGENT_MEMORY_V2=true 时启用】长期记忆档案目录
    - history.jsonl    每轮对话原文（{"cursor":n,"ts":毫秒,"role","content"}，append-only）
    - USER.md          用户偏好与习惯（后台 curator 定时整理）
    - MEMORY.md        项目事实与进行中的工作（同上）
    - .curator_cursor  curator 已整理到的游标（history 条目 cursor）

读写约定沿用 app/services/inspection_service.py：
- 读失败（文件不存在 / JSON 损坏 / OSError）降级为空结构，不抛给调用方
- 写为原子替换（tmp → replace）
- 时间戳统一为毫秒，与前端 Date.now() 对齐

并发：按文件粒度加锁（而非全局单锁），会话之间互不阻塞，同一会话内串行。

安全：session_id 与 user_id 直接用作文件名，必须通过白名单正则校验，
否则 "..%2f" 之类的输入可穿越到存储目录之外。
"""
import asyncio
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.core import llm
from app.core.config import settings
from app.core.logging import logger
from app.core.prompts import MEMORY_CURATE_PROMPT
from app.core.storage import AGENT_MEMORY_DIR, AGENT_SESSIONS_DIR
from app.schemas.exception import BusinessException, ErrorCode

# 文件名白名单：拒绝路径分隔符、点号与任何非预期字符
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# 长期记忆类型
MEMORY_TYPES = ("preference", "fact", "project")

# 每文件一把锁；_locks_guard 保护这个字典本身的读写
_locks: Dict[str, asyncio.Lock] = {}
_locks_guard = asyncio.Lock()

_DEFAULT_TITLE = "新对话"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _validate_id(value: str, field: str) -> str:
    """校验将用作文件名的标识符，阻断路径穿越"""
    if not value or not _SAFE_ID.match(value):
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"{field} 非法：只允许 1-64 位字母、数字、下划线与连字符",
            status_code=400,
        )
    return value


async def _lock_for(key: str) -> asyncio.Lock:
    async with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _locks[key] = lock
        return lock


def _fsync_dir(path: Path) -> None:
    """目录 fsync，保证 rename 的元数据落盘。

    Windows 上对目录句柄 fsync 会抛 OSError（不支持），静默跳过——
    少了目录 fsync 只损失断电瞬间「rename 已生效」的保证，不影响正常运行。
    """
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


async def _atomic_write_text(path: Path, text: str) -> None:
    """原子写入文本文件（tmp → flush + fsync → replace → 目录 fsync）。

    flush + fsync 保证断电时 tmp 内容确实在磁盘上，replace 才有意义；
    Windows 下目标文件被其他句柄占用时 replace 会抛 PermissionError，重试一次。
    不加锁，由调用方在自己的临界区内调用（asyncio.Lock 不可重入）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    for attempt in (1, 2):
        try:
            with tmp.open("w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(path)
            _fsync_dir(path.parent)
            return
        except PermissionError as exc:
            if attempt == 2:
                logger.warning(f"写入 {path.name} 失败（文件被占用）: {exc}")
                raise
            await asyncio.sleep(0.05)


async def _atomic_write(path: Path, data: Dict[str, Any]) -> None:
    """原子写入 JSON 文件，复用文本写入的 fsync 流程"""
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    await _atomic_write_text(path, payload)


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    """读取 JSON，文件不存在或损坏时返回 None（降级而非抛错）"""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning(f"读取 {path.name} 失败，按空数据处理: {exc}")
        return None


class AgentMemoryService:
    """Agent 会话历史与长期记忆的读写"""

    # ---------- 路径 ----------

    def _session_path(self, session_id: str) -> Path:
        return AGENT_SESSIONS_DIR / f"{_validate_id(session_id, 'session_id')}.json"

    def _memory_path(self, user_id: str) -> Path:
        return AGENT_MEMORY_DIR / f"{_validate_id(user_id, 'user_id')}.json"

    # ---------- 会话 ----------

    async def create_session(
        self, user_id: str, assistant_type: str, title: Optional[str] = None
    ) -> Dict[str, Any]:
        """新建会话，返回完整会话对象"""
        session_id = uuid.uuid4().hex
        now = _now_ms()
        session = {
            "id": session_id,
            "user_id": user_id,
            "assistant_type": assistant_type,
            "title": (title or _DEFAULT_TITLE)[:60],
            "created_at": now,
            "updated_at": now,
            "messages": [],
        }
        await _atomic_write(self._session_path(session_id), session)
        return session

    async def get_session(self, session_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        """取会话（含消息）。不存在或不属于该用户时返回 None——不泄露他人会话是否存在。"""
        session = _read_json(self._session_path(session_id))
        if session is None or session.get("user_id") != user_id:
            return None
        session.setdefault("messages", [])
        return session

    async def list_sessions(
        self,
        user_id: str,
        assistant_type: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """列出某用户的会话摘要（不含 messages），按 updated_at 倒序分页

        实现为遍历目录逐个读文件。会话量级在数百以内可接受；
        若后续增长到需要索引，应改为维护一个 index.json 或迁到数据库。
        """
        _validate_id(user_id, "user_id")
        matched: List[Dict[str, Any]] = []
        if AGENT_SESSIONS_DIR.exists():
            for path in AGENT_SESSIONS_DIR.glob("*.json"):
                session = _read_json(path)
                if not session or session.get("user_id") != user_id:
                    continue
                if assistant_type and session.get("assistant_type") != assistant_type:
                    continue
                matched.append(
                    {
                        "id": session.get("id"),
                        "assistant_type": session.get("assistant_type"),
                        "title": session.get("title", _DEFAULT_TITLE),
                        "created_at": session.get("created_at", 0),
                        "updated_at": session.get("updated_at", 0),
                        "message_count": len(session.get("messages") or []),
                    }
                )

        matched.sort(key=lambda s: s.get("updated_at") or 0, reverse=True)
        total = len(matched)
        start = max(page - 1, 0) * page_size
        return {"sessions": matched[start:start + page_size], "total": total}

    async def delete_session(self, session_id: str, user_id: str) -> bool:
        """删除会话。不存在或不属于该用户返回 False。"""
        path = self._session_path(session_id)
        session = _read_json(path)
        if session is None or session.get("user_id") != user_id:
            return False
        async with await _lock_for(f"session:{session_id}"):
            try:
                path.unlink()
            except OSError as exc:
                logger.warning(f"删除会话 {session_id} 失败: {exc}")
                return False
        return True

    async def append_message(
        self,
        session_id: str,
        role: str,
        content: str,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        """向会话追加一条消息并刷新 updated_at，返回该消息对象；会话不存在返回 None

        :param attachments: 消息携带的附件元数据（id/filename/mime/size/kind），仅 user 消息会有
        """
        path = self._session_path(session_id)
        lock_key = f"session:{session_id}"
        async with await _lock_for(lock_key):
            session = _read_json(path)
            if session is None:
                return None
            message = {
                "id": f"m-{uuid.uuid4().hex[:12]}",
                "role": role,
                "content": content,
                "timestamp": _now_ms(),
            }
            if attachments:
                message["attachments"] = attachments
            # 单会话消息数不设上限，长对话下文件会持续变大且每轮全量读写。
            # 当前规模可接受；若成为瓶颈，改为按月分片或滚动归档旧消息。
            messages = session.setdefault("messages", [])
            messages.append(message)
            session["updated_at"] = message["timestamp"]
            await _atomic_write(path, session)
            return message

    async def update_session_agent(
        self, session_id: str, agent_id: str, reason: str, *, clear_pending: bool = False
    ) -> bool:
        """切换会话当前 Agent 并追加 agent_switches 记录（设计稿 5.3 / 6.4）

        :param clear_pending: 为 True 时同时清掉 switch_agent 留下的待切换信号
        :returns: 会话不存在返回 False；True 表示已落盘
        """
        path = self._session_path(session_id)
        async with await _lock_for(f"session:{session_id}"):
            session = _read_json(path)
            if session is None:
                return False
            previous = session.get("assistant_type")
            session["assistant_type"] = agent_id
            if clear_pending:
                session.pop("pending_agent", None)
            switches = session.get("agent_switches")
            if not isinstance(switches, list):
                switches = []
            switches.append(
                {"at": _now_ms(), "from": previous, "to": agent_id, "reason": reason}
            )
            session["agent_switches"] = switches[-50:]  # 只保留最近 50 次，防止文件无界增长
            await _atomic_write(path, session)
        return True

    async def set_pending_agent(self, session_id: str, agent_id: str, reason: str) -> bool:
        """记录 switch_agent 的待切换信号（下一轮由 resolve_session 消费）

        只写信号不改 assistant_type：本轮继续用当前 Agent 的工具集与人格，
        避免一轮内重建 system prompt 与工具表。
        """
        path = self._session_path(session_id)
        async with await _lock_for(f"session:{session_id}"):
            session = _read_json(path)
            if session is None:
                return False
            session["pending_agent"] = {
                "agent": agent_id,
                "reason": reason[:200],
                "at": _now_ms(),
            }
            await _atomic_write(path, session)
        return True

    async def clear_pending_agent(self, session_id: str) -> bool:
        """丢弃待切换信号（用户显式指定 Agent 时以显式值为准）"""
        path = self._session_path(session_id)
        async with await _lock_for(f"session:{session_id}"):
            session = _read_json(path)
            if session is None:
                return False
            if "pending_agent" not in session:
                return True
            session.pop("pending_agent", None)
            await _atomic_write(path, session)
        return True

    async def load_history(self, session_id: str, limit: int) -> List[Dict[str, Any]]:
        """取最近 limit 条消息，转为送模型的 {role, content, id} 形式（含附件元数据）

        id 供上下文压缩记账：摘要需要记录「已覆盖到哪些消息」，避免重复压缩。
        """
        session = _read_json(self._session_path(session_id))
        if not session:
            return []
        messages = session.get("messages") or []
        return [
            {
                "id": m.get("id", ""),
                "role": m.get("role", "user"),
                "content": m.get("content", ""),
                **({"attachments": m["attachments"]} if m.get("attachments") else {}),
            }
            for m in messages[-limit:]
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]

    # ---------- 会话上下文摘要（上下文压缩的持久化状态） ----------

    async def load_context_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        """读取会话的历史压缩摘要，无则返回 None

        结构：{"text": 摘要正文, "covered_ids": 已被摘要覆盖的消息 id 列表}
        """
        session = _read_json(self._session_path(session_id))
        if not session:
            return None
        summary = session.get("context_summary")
        if not isinstance(summary, dict) or not str(summary.get("text") or "").strip():
            return None
        covered = summary.get("covered_ids")
        return {
            "text": str(summary.get("text")),
            "covered_ids": [c for c in covered if isinstance(c, str)] if isinstance(covered, list) else [],
        }

    async def save_context_summary(self, session_id: str, text: str, covered_ids: List[str]) -> None:
        """把压缩摘要写回会话 JSON。会话不存在时静默忽略（即将被删的会话无需摘要）。"""
        path = self._session_path(session_id)
        async with await _lock_for(f"session:{session_id}"):
            session = _read_json(path)
            if session is None:
                return
            session["context_summary"] = {
                "text": text,
                "covered_ids": covered_ids,
                "updated_at": _now_ms(),
            }
            await _atomic_write(path, session)

    async def save_usage(self, session_id: str, usage: Dict[str, Any]) -> None:
        """把本轮结束后的上下文用量（used_tokens/max_tokens/percent）写回会话 JSON。

        会话不存在时静默忽略；字段随 GET /sessions/{id} 原样返回给前端进度条。
        """
        path = self._session_path(session_id)
        async with await _lock_for(f"session:{session_id}"):
            session = _read_json(path)
            if session is None:
                return
            session["context_usage"] = usage
            await _atomic_write(path, session)

    # ---------- 长期记忆 ----------

    async def read_memory(self, user_id: str) -> Dict[str, Any]:
        """读取用户长期记忆，不存在时返回空结构"""
        data = _read_json(self._memory_path(user_id))
        if not data:
            return {"user_id": user_id, "updated_at": 0, "items": []}
        data.setdefault("items", [])
        return data

    async def render_memory_block(self, user_id: str) -> str:
        """把长期记忆渲染成可拼进 system prompt 的文本块；无记忆时返回空串

        V2：USER.md（用户偏好）+ MEMORY.md（项目事实）两个 Markdown 文件拼接；
        V1：items JSON 条目列表（原行为）。V2 首次读取时顺带触发旧数据一次性迁移。
        """
        if not settings.AGENT_MEMORY_V2:
            items = (await self.read_memory(user_id)).get("items") or []
            if not items:
                return ""
            return "\n".join(f"- {item.get('content', '')}" for item in items if item.get("content"))

        await self._migrate_legacy_memory(user_id)
        user_dir = self._user_dir(user_id)
        user_md = _read_text_file(user_dir / _USER_MD_FILE).strip()
        memory_md = _read_text_file(user_dir / _MEMORY_MD_FILE).strip()
        sections: List[str] = []
        if user_md:
            sections.append("## 用户偏好\n" + user_md)
        if memory_md:
            sections.append("## 项目事实\n" + memory_md)
        return "\n\n".join(sections)

    async def upsert_memories(self, user_id: str, candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
        """合并写入长期记忆

        去重策略：内容归一化（去空白、转小写）后与已有条目比对，命中则更新文本与
        updated_at，未命中则新增。总数超过 settings.AGENT_MEMORY_MAX_ITEMS 时按
        updated_at 淘汰最旧，避免无界增长。
        """
        path = self._memory_path(user_id)
        lock_key = f"memory:{user_id}"

        def normalize(text: str) -> str:
            return "".join(text.split()).lower()

        async with await _lock_for(lock_key):
            memory = _read_json(path) or {"user_id": user_id, "updated_at": 0, "items": []}
            items: List[Dict[str, Any]] = memory.setdefault("items", [])
            index = {normalize(i.get("content", "")): i for i in items if i.get("content")}
            now = _now_ms()

            for candidate in candidates:
                content = str(candidate.get("content") or "").strip()
                if not content:
                    continue
                content = content[:200]
                mem_type = candidate.get("type")
                if mem_type not in MEMORY_TYPES:
                    mem_type = "fact"
                key = normalize(content)
                existing = index.get(key)
                if existing is not None:
                    existing["content"] = content
                    existing["type"] = mem_type
                    existing["updated_at"] = now
                    continue
                item = {
                    "id": f"mem-{uuid.uuid4().hex[:12]}",
                    "type": mem_type,
                    "content": content,
                    "created_at": now,
                    "updated_at": now,
                    "source": candidate.get("source", "extract"),
                }
                items.append(item)
                index[key] = item

            if len(items) > settings.AGENT_MEMORY_MAX_ITEMS:
                items.sort(key=lambda i: i.get("updated_at") or 0, reverse=True)
                del items[settings.AGENT_MEMORY_MAX_ITEMS:]

            memory["updated_at"] = now
            await _atomic_write(path, memory)
            return memory

    async def clear_memory(self, user_id: str) -> bool:
        """清空某用户的长期记忆（联调用）。V1 的 items JSON 与 V2 的档案一并清理。"""
        return await self.delete_memory_docs(user_id)

    # ---------- 会话遍历（后台 autocompact 用） ----------

    def iter_sessions(self) -> Iterator[Dict[str, Any]]:
        """遍历所有会话 JSON（原始读取，不加锁），供后台 autocompact 扫描

        只读用途：读到损坏文件时降级跳过。文件读取是同步阻塞的，
        调用方应放线程池执行（见 agent_service.autocompact_idle_sessions）。
        """
        if not AGENT_SESSIONS_DIR.exists():
            return
        for path in sorted(AGENT_SESSIONS_DIR.glob("*.json")):
            data = _read_json(path)
            if data and data.get("id"):
                yield data

    async def get_updated_at(self, session_id: str) -> int:
        """读取会话的最后更新时间（毫秒）；会话不存在返回 0"""
        session = _read_json(self._session_path(session_id))
        return int((session or {}).get("updated_at") or 0)

    # ---------- 记忆 V2（两阶段记忆） ----------

    def _user_dir(self, user_id: str) -> Path:
        return _user_memory_dir(user_id)

    async def append_history(self, user_id: str, role: str, content: str) -> None:
        """把本轮对话原文追加进 history.jsonl（V2 关闭或内容为空时跳过）

        append-only：不重写旧内容；cursor 取最后一条 +1，同一用户的两次追加
        由用户级锁串行化，保证游标单调。追加失败只告警——记忆是锦上添花，
        绝不能影响对话本身。
        """
        if not settings.AGENT_MEMORY_V2:
            return
        text = (content or "").strip()
        if not text:
            return
        path = self._user_dir(user_id) / _HISTORY_FILE
        async with await _lock_for(f"uhist:{user_id}"):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                entry = {
                    "cursor": _last_history_cursor(path) + 1,
                    "ts": _now_ms(),
                    "role": role if role in ("user", "assistant") else "user",
                    "content": text[:_HISTORY_ENTRY_MAX_CHARS],
                }
                with path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
            except OSError as exc:
                logger.warning(f"用户 {user_id} history.jsonl 追加失败（不影响对话）: {exc}")

    def _read_history_after(self, user_id: str, after_cursor: int) -> List[Dict[str, Any]]:
        """读取 cursor 大于 after_cursor 的历史条目（按文件顺序即最旧在前）

        超出单次上限时保留**最早**的条目：游标按顺序稳步推进，积压不会越滚越大。
        损坏行直接跳过（写入端是整行落盘 + fsync，半行只可能是外力破坏）。
        """
        path = self._user_dir(user_id) / _HISTORY_FILE
        if not path.exists():
            return []
        entries: List[Dict[str, Any]] = []
        try:
            with path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    cursor = item.get("cursor")
                    if not isinstance(cursor, int) or cursor <= after_cursor:
                        continue
                    entries.append({
                        "cursor": cursor,
                        "role": item.get("role") or "user",
                        "content": str(item.get("content") or ""),
                    })
        except OSError as exc:
            logger.warning(f"读取用户 {user_id} history.jsonl 失败: {exc}")
            return []
        return entries[:_CURATE_MAX_ENTRIES]

    async def _migrate_legacy_memory(self, user_id: str) -> None:
        """旧版 memory/{user_id}.json 一次性迁移为 USER.md / MEMORY.md，原文件改 .bak

        进程内缓存 + 迁移锁防并发重入；仅当目标 Markdown 不存在时才写入内容，
        旧 JSON 无论是否成功迁移都会改名为 .bak（避免下次又读到它）。
        """
        if user_id in _migrated_users:
            return
        async with await _lock_for(f"migrate:{user_id}"):
            if user_id in _migrated_users:
                return
            _migrated_users.add(user_id)
            legacy_path = AGENT_MEMORY_DIR / f"{_validate_id(user_id, 'user_id')}.json"
            if not legacy_path.exists():
                return
            data = _read_json(legacy_path)
            if data is None:
                logger.warning(f"旧记忆文件 {legacy_path.name} 损坏，仅改名留档不迁移")
                await _rename_quietly(legacy_path)
                return
            items = [i for i in (data.get("items") or []) if isinstance(i, dict) and i.get("content")]
            pref_lines = [f"- {i['content']}" for i in items if i.get("type") == "preference"]
            fact_lines = [f"- {i['content']}" for i in items if i.get("type") in ("fact", "project")]
            user_dir = self._user_dir(user_id)
            user_md = user_dir / _USER_MD_FILE
            memory_md = user_dir / _MEMORY_MD_FILE
            if pref_lines and not user_md.exists():
                await _atomic_write_text(user_md, "\n".join(pref_lines) + "\n")
            if fact_lines and not memory_md.exists():
                await _atomic_write_text(memory_md, "\n".join(fact_lines) + "\n")
            await _rename_quietly(legacy_path)
            logger.info(
                f"用户 {user_id} 旧长期记忆已迁移：偏好 {len(pref_lines)} 条、事实 {len(fact_lines)} 条"
            )

    async def curate_user(self, user_id: str) -> bool:
        """整理单个用户的新历史条目进 USER.md / MEMORY.md（返回是否实际执行）

        流程：读游标 → 取新条目（无则返回 False）→ 读现有档案 → 一次 LLM
        最小化修改 → 原子重写两个 Markdown → 推进游标。整理失败（LLM 异常/
        输出不可解析）时游标不推进，下个周期用同样的内容重试，不会丢也不会滚大。
        """
        user_dir = self._user_dir(user_id)
        async with await _lock_for(f"curate:{user_id}"):
            cursor_path = user_dir / _CURSOR_FILE
            raw_cursor = _read_text_file(cursor_path).strip()
            cursor = int(raw_cursor) if raw_cursor.isdigit() else 0
            entries = self._read_history_after(user_id, cursor)
            if not entries:
                return False
            user_md = _read_text_file(user_dir / _USER_MD_FILE).strip()
            memory_md = _read_text_file(user_dir / _MEMORY_MD_FILE).strip()

            if settings.LLM_MOCK:
                # mock 模式不请求上游：推进游标让调度链路离线可验证，档案保持原样
                await _atomic_write_text(cursor_path, str(entries[-1]["cursor"]))
                logger.info(
                    f"[mock] 用户 {user_id} curator 跳过 LLM，游标推进至 {entries[-1]['cursor']}"
                )
                return True

            transcript = "\n".join(
                f"{'用户' if e['role'] == 'user' else '助手'}：{e['content']}" for e in entries
            )[:_CURATE_SOURCE_MAX_CHARS]
            prompt = MEMORY_CURATE_PROMPT.format(
                user_md=user_md[:_CURATE_DOC_MAX_CHARS] or "（暂无）",
                memory_md=memory_md[:_CURATE_DOC_MAX_CHARS] or "（暂无）",
                entries=transcript,
            )
            try:
                raw = await llm.complete([{"role": "user", "content": prompt}], max_tokens=2000)
            except Exception as exc:
                logger.warning(f"用户 {user_id} 记忆整理请求失败（游标不推进，下周期重试）: {exc}")
                return False

            docs = _parse_curate_reply(raw)
            if docs is None:
                logger.warning(
                    f"用户 {user_id} 记忆整理输出解析失败（游标不推进，下周期重试）: {raw[:120]}"
                )
                return False

            new_user_md = (docs.get(_USER_MD_FILE) or "").strip()[:_CURATE_DOC_MAX_CHARS]
            new_memory_md = (docs.get(_MEMORY_MD_FILE) or "").strip()[:_CURATE_DOC_MAX_CHARS]
            if new_user_md and new_user_md != "（暂无）":
                await _atomic_write_text(user_dir / _USER_MD_FILE, new_user_md + "\n")
            if new_memory_md and new_memory_md != "（暂无）":
                await _atomic_write_text(user_dir / _MEMORY_MD_FILE, new_memory_md + "\n")
            await _atomic_write_text(cursor_path, str(entries[-1]["cursor"]))
            logger.info(
                f"用户 {user_id} 记忆整理完成：消费 {len(entries)} 条历史，游标推进至 {entries[-1]['cursor']}"
            )
            return True

    async def curate_all_users(self) -> int:
        """遍历记忆目录下所有有新历史的用户逐一整理（返回实际整理的用户数）"""
        if not settings.AGENT_MEMORY_V2 or not AGENT_MEMORY_DIR.exists():
            return 0
        processed = 0
        for child in sorted(AGENT_MEMORY_DIR.iterdir()):
            if not child.is_dir() or not _SAFE_ID.fullmatch(child.name):
                continue
            if not (child / _HISTORY_FILE).exists():
                continue
            try:
                if await self.curate_user(child.name):
                    processed += 1
            except Exception as exc:
                logger.warning(f"用户 {child.name} 记忆整理异常（跳过）: {exc}")
        return processed

    # ---------- 记忆档案 API（GET/PUT/DELETE /api/v1/agent/memory） ----------

    async def read_memory_docs(self, user_id: str) -> Dict[str, str]:
        """读取当前用户的两个记忆 Markdown 原文（记忆面板展示/编辑用）"""
        await self._migrate_legacy_memory(user_id)
        user_dir = self._user_dir(user_id)
        return {
            "user_md": _read_text_file(user_dir / _USER_MD_FILE),
            "memory_md": _read_text_file(user_dir / _MEMORY_MD_FILE),
        }

    async def write_memory_docs(
        self, user_id: str, user_md: Optional[str], memory_md: Optional[str]
    ) -> None:
        """手动更新记忆 Markdown（None 表示不修改该文件）。与 curator 共用一把锁，
        避免手动编辑被并发整理覆盖。"""
        user_dir = self._user_dir(user_id)
        async with await _lock_for(f"curate:{user_id}"):
            if user_md is not None:
                text = user_md.strip()[:_CURATE_DOC_MAX_CHARS]
                if text:
                    await _atomic_write_text(user_dir / _USER_MD_FILE, text + "\n")
            if memory_md is not None:
                text = memory_md.strip()[:_CURATE_DOC_MAX_CHARS]
                if text:
                    await _atomic_write_text(user_dir / _MEMORY_MD_FILE, text + "\n")

    async def delete_memory_docs(self, user_id: str) -> bool:
        """删除当前用户的全部记忆档案（Markdown + history.jsonl + 游标 + 旧版 JSON）

        返回是否实际删除了至少一个文件。
        """
        user_dir = self._user_dir(user_id)
        legacy_path = AGENT_MEMORY_DIR / f"{_validate_id(user_id, 'user_id')}.json"
        async with await _lock_for(f"curate:{user_id}"):
            existed = False
            for path in (
                user_dir / _USER_MD_FILE,
                user_dir / _MEMORY_MD_FILE,
                user_dir / _HISTORY_FILE,
                user_dir / _CURSOR_FILE,
                legacy_path,
            ):
                try:
                    if path.exists():
                        path.unlink()
                        existed = True
                except OSError as exc:
                    logger.warning(f"删除 {path.name} 失败: {exc}")
            try:
                if user_dir.exists() and not any(user_dir.iterdir()):
                    user_dir.rmdir()
            except OSError:
                pass
            return existed


# ---------- 记忆 V2 模块级实现 ----------

# memory/{user_id}/ 目录下的文件名
_USER_MD_FILE = "USER.md"          # 用户偏好与习惯
_MEMORY_MD_FILE = "MEMORY.md"      # 项目事实与进行中的工作
_HISTORY_FILE = "history.jsonl"    # 每轮对话原文（append-only）
_CURSOR_FILE = ".curator_cursor"   # curator 已整理到的游标

# 旧版 items JSON 迁移后的留档后缀
_LEGACY_BAK_SUFFIX = ".bak"

# history 单条正文的截断长度：curator 只需要事实要点，不需要完整长文
_HISTORY_ENTRY_MAX_CHARS = 4000
# 单次整理最多消费的历史条数：超出部分留到下个周期，防止单次提示词过长
_CURATE_MAX_ENTRIES = 40
# curator 输出与手动编辑的单个 Markdown 长度上限
_CURATE_DOC_MAX_CHARS = 8000
# 送入整理提示词的历史原文上限
_CURATE_SOURCE_MAX_CHARS = 20000

# 旧版迁移已完成的用户集合（进程内缓存，避免每轮渲染都 stat 旧文件）
_migrated_users: set[str] = set()


def _user_memory_dir(user_id: str) -> Path:
    """用户的记忆目录：memory/{user_id}/（user_id 过白名单防穿越）"""
    return AGENT_MEMORY_DIR / _validate_id(user_id, "user_id")


def _read_text_file(path: Path) -> str:
    """读文本文件，不存在或读取失败返回空串（记忆是锦上添花，降级不抛错）"""
    try:
        return path.read_text(encoding="utf-8") if path.exists() else ""
    except OSError as exc:
        logger.warning(f"读取 {path.name} 失败，按空内容处理: {exc}")
        return ""


async def _rename_quietly(path: Path) -> None:
    """把文件改名为 .bak 留档；失败只告警（旧文件残留不影响 V2 读取路径）"""
    try:
        path.rename(path.with_suffix(path.suffix + _LEGACY_BAK_SUFFIX))
    except OSError as exc:
        logger.warning(f"改名 {path.name} 失败: {exc}")


def _last_history_cursor(path: Path) -> int:
    """读 history.jsonl 最后一条的 cursor（只读文件尾部，避免整文件扫描）"""
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 8192))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return 0
    last_line = ""
    for line in tail.splitlines():
        if line.strip():
            last_line = line
    if not last_line:
        return 0
    try:
        return int(json.loads(last_line).get("cursor") or 0)
    except (json.JSONDecodeError, ValueError, AttributeError):
        return 0


def _parse_curate_reply(raw: str) -> Optional[Dict[str, str]]:
    """解析 curator 输出的 {"USER.md": "...", "MEMORY.md": "..."}；不可解析返回 None

    容忍 markdown 代码块包裹与前后多余文字：只取第一个 '{' 到最后一个 '}'。
    """
    text = (raw or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    return {key: value for key, value in parsed.items() if isinstance(value, str)}


async def memory_curator_loop(memory: "AgentMemoryService") -> None:
    """记忆 curator 后台循环：周期性把 history.jsonl 新条目整理进 Markdown 档案

    每个周期对每个用户至多一次 LLM 调用；启动后先缓冲 30 秒，避开应用启动期。
    """
    interval = max(settings.AGENT_MEMORY_CURATE_INTERVAL_MINUTES, 1) * 60
    await asyncio.sleep(30)
    logger.info(f"记忆 curator 已启动，整理周期 {interval // 60} 分钟")
    while True:
        try:
            count = await memory.curate_all_users()
            if count:
                logger.info(f"记忆 curator 本轮整理了 {count} 个用户")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"记忆 curator 周期执行失败（下周期重试）: {exc}")
        await asyncio.sleep(interval)
