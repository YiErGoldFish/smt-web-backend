"""
Agent 技能服务
==============
把磁盘上的 Anthropic Agent Skills 格式技能包（每个技能一个文件夹，内含 SKILL.md，
头部 YAML frontmatter 提供 name/description）装载给两个 Agent：

- 每个技能放进 AGENT_SKILLS_DIR/<skills_dir>/<skill-name>/，两个 agent 各有独立子目录；
- 扫描出的「清单」（技能名 + 描述）由 agent_service 注入 system prompt（渐进式披露），
  正文由模型在需要时通过 read_skill 工具按需读取（function calling）；
- 技能目录内其余文本文件（references/、assets 文档等）可用 path 参数读取，
  脚本（scripts/）不执行——纯聊天后端，工具只有「读文件」。

目录与缓存设计：
- 清单只依赖「技能目录列表 + 各自 SKILL.md 的 frontmatter」，指纹取二者的 mtime_ns，
  丢技能进文件夹/改 SKILL.md 都免重启生效；references 等正文文件不进指纹无妨，
  read_skill 每次实时读盘，不存在陈旧问题。
- 扫描与读文件全部是纯同步函数（无 await 点），FastAPI 单进程 asyncio 下不会被
  事件循环切换，模块级缓存的 check-then-set 天然原子，无需加锁；
  若将来改成 asyncio.to_thread 执行扫描，必须按 skills_dir 配 asyncio.Lock。
"""
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from app.core.config import settings
from app.core.logging import logger
from app.core.prompts import SKILL_MANIFEST_TEMPLATE
from app.core.storage import AGENT_SKILLS_ROOT

SKILL_FILE = "SKILL.md"

# 技能目录名/技能名的合法性：防止把奇怪的目录当成技能，也是 read_skill 的第一道校验
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

# read_skill 允许读取的文本扩展名；无扩展名一律拒绝（SKILL.md 之外的资料也应带后缀）
_ALLOWED_EXTS = {
    ".md", ".markdown", ".txt", ".json", ".csv", ".tsv",
    ".yaml", ".yml", ".xml", ".html", ".py", ".js", ".ts", ".sh", ".sql",
}

SKILL_READ_TOOL_NAME = "read_skill"

# 缓存：skills_dir → (指纹, {技能名: SkillMeta})，指纹见 _fingerprint
_cache: Dict[str, Tuple[Tuple, Dict[str, "SkillMeta"]]] = {}


class SkillError(Exception):
    """read_skill 的可预期失败。str(exc) 会作为 tool 结果文本回传给模型，请保持中文可读。"""


@dataclass(frozen=True)
class SkillMeta:
    name: str        # 唯一键 = 磁盘目录名（frontmatter.name 仅作一致性参考）
    description: str  # frontmatter.description，已压缩空白并截断
    dir_path: Path   # 已 resolve() 的技能目录绝对路径


# ---------- 扫描与缓存 ----------

def _fingerprint(type_dir: Path) -> Tuple:
    """技能清单的输入指纹：每个技能子目录的名字 + 目录 mtime + SKILL.md mtime

    新增/删除/重命名技能目录、SKILL.md 新建/删除/编辑都会改变指纹；
    变化才重扫，命中则 O(n) stat，避免每轮对话都读 frontmatter。
    """
    entries = []
    if not type_dir.is_dir():
        return ()
    for child in sorted(type_dir.iterdir()):
        if not child.is_dir() or not _NAME_RE.fullmatch(child.name):
            continue
        skill_file = child / SKILL_FILE
        try:
            entries.append((child.name, child.stat().st_mtime_ns, skill_file.stat().st_mtime_ns))
        except OSError:
            continue
    return tuple(entries)


def _parse_frontmatter(text: str) -> Tuple[Optional[dict], str]:
    """解析「首行 --- 到下一个 --- 行」的 YAML frontmatter，返回 (元数据, 正文)"""
    if not text.startswith("---"):
        return None, text
    lines = text.splitlines()
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            raw = "\n".join(lines[1:index])
            body = "\n".join(lines[index + 1:])
            try:
                return yaml.safe_load(raw) or {}, body
            except yaml.YAMLError as exc:
                raise SkillError(f"SKILL.md frontmatter 解析失败: {exc}") from exc
    return None, text


def _compress(text: str) -> str:
    return " ".join(str(text or "").split())


def _scan_skill(child: Path) -> Optional[SkillMeta]:
    """解析单个技能目录，不可用（无 SKILL.md、无描述等）返回 None"""
    text = (child / SKILL_FILE).read_text(encoding="utf-8", errors="replace")
    meta, body = _parse_frontmatter(text)
    if not isinstance(meta, dict):
        meta = {}

    description = _compress(meta.get("description"))
    if not description:
        # frontmatter 缺 description 时回退为正文第一段非空非标题行
        for line in body.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                description = _compress(stripped)
                break
    if not description:
        return None

    fm_name = _compress(meta.get("name"))
    if fm_name and fm_name != child.name:
        logger.debug(f"技能 {child.name} 的 frontmatter.name={fm_name} 与目录名不一致，以目录名为准")

    max_chars = settings.AGENT_SKILL_DESC_MAX_CHARS
    return SkillMeta(
        name=child.name,
        description=description[:max_chars],
        dir_path=child.resolve(),
    )


def _load(skills_dir: str) -> Dict[str, SkillMeta]:
    """按需刷新缓存并返回该 agent 的技能清单（同步、无 await，天然原子）"""
    type_dir = AGENT_SKILLS_ROOT / skills_dir
    fp = _fingerprint(type_dir)
    cached = _cache.get(skills_dir)
    if cached and cached[0] == fp:
        return cached[1]

    skills: Dict[str, SkillMeta] = {}
    children = sorted(type_dir.iterdir()) if type_dir.is_dir() else []
    for child in children:
        if not child.is_dir() or not _NAME_RE.fullmatch(child.name):
            continue
        if not (child / SKILL_FILE).is_file():
            logger.debug(f"跳过技能目录 {child.name}：缺少 {SKILL_FILE}")
            continue
        try:
            meta = _scan_skill(child)
        except (SkillError, OSError) as exc:
            logger.warning(f"技能 {skills_dir}/{child.name} 解析失败，已跳过: {exc}")
            continue
        if meta is not None:
            skills[child.name] = meta

    _cache[skills_dir] = (fp, skills)
    logger.info(f"已装载 {skills_dir} 技能 {len(skills)} 个: {', '.join(skills) or '（无）'}")
    return skills


def list_skills(skills_dir: str) -> List[SkillMeta]:
    """该 agent 已装载的技能清单，按技能名排序（保证注入 prompt 的顺序稳定）"""
    return sorted(_load(skills_dir).values(), key=lambda s: s.name)


# ---------- system prompt 清单与工具定义 ----------

def render_manifest(skills_dir: str) -> str:
    """渲染注入 system prompt 的技能清单块；无技能返回空串（不渲染空壳，同 MEMORY 惯例）"""
    skills = list_skills(skills_dir)
    if not skills:
        return ""
    items = "\n".join(f"- {s.name}：{s.description}" for s in skills)
    return SKILL_MANIFEST_TEMPLATE.format(items=items)


# 工具描述面向本地量化模型：四段式（是什么 → 何时必须调 → path 用法带示例 → 负面清单），
# 短句加「必须/不要」硬约束比长描述服从率高；不用 enum（技能热插拔 + 吃上下文），
# skill_name 的原文由 system prompt 清单提供，参数描述强调逐字照抄。
READ_SKILL_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": SKILL_READ_TOOL_NAME,
        "description": (
            "读取服务器上技能包内的文档正文。技能清单中列出的每个技能都有更详细的操作指南，"
            "存放在技能文件里，本工具是获取这些内容的唯一途径。"
            "当用户的问题、任务或请求与技能清单中某个技能的描述相关时，必须先调用本工具（省略 path）"
            "读取该技能的完整说明，再按说明回答；之后如需更多细节，可再用 path 参数读取该技能目录内的"
            "其他文本文件，例如 references/checklist.md。"
            "不要凭记忆猜测或编造技能内容。用户的问题与技能清单无关时，不要调用本工具，直接回答。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "skill_name": {
                    "type": "string",
                    "description": "技能名称，必须逐字照抄技能清单中列出的技能名，不要翻译、改写或自行补全",
                },
                "path": {
                    "type": "string",
                    "description": "可选。技能目录内的相对路径，用正斜杠，如 references/checklist.md；"
                                   "省略时读取该技能的 SKILL.md",
                },
            },
            "required": ["skill_name"],
        },
    },
}


# ---------- read_skill 工具执行 ----------

def read_skill(skills_dir: str, skill_name: str, path: Optional[str] = None) -> str:
    """read_skill 工具的执行入口，返回文件正文（校验失败抛 SkillError）

    校验链顺序：名字合法性 → 清单白名单 → 相对路径形态 → resolve 后不越界
    → 扩展名白名单 → 存在性 → 大小上限。清单命中即保证是真实目录名，
    后续各步是纵深防御（拦符号链接逃逸、盘符、反斜杠等）。
    """
    skill_name = str(skill_name or "").strip()
    if not _NAME_RE.fullmatch(skill_name):
        raise SkillError(f"skill_name 非法：{skill_name!r}，必须是技能清单中列出的技能名")

    skill = _load(skills_dir).get(skill_name)
    if skill is None:
        raise SkillError(
            f"技能 {skill_name} 不存在或未装载，可用技能见系统提示中的清单"
        )

    rel = path or SKILL_FILE
    rel = str(rel).strip()
    target = Path(rel)
    if target.is_absolute() or target.drive or ".." in target.parts or "\\" in rel:
        raise SkillError(
            f"path 必须是技能目录内的相对路径（正斜杠），不接受绝对路径、盘符、反斜杠或 ..：{rel!r}"
        )
    candidate = (skill.dir_path / target).resolve()
    if not candidate.is_relative_to(skill.dir_path):
        raise SkillError(f"path 越出技能目录：{rel!r}")

    if candidate.suffix.lower() not in _ALLOWED_EXTS:
        allowed = ", ".join(sorted(_ALLOWED_EXTS))
        raise SkillError(f"只允许读取文本文件（扩展名白名单：{allowed}），拒绝：{rel!r}")
    if not candidate.is_file():
        raise SkillError(f"文件不存在：{rel!r}")

    max_chars = settings.AGENT_SKILL_FILE_MAX_CHARS
    try:
        size = candidate.stat().st_size
        if size > max_chars * 4:
            # utf-8 中文 3 字节/字符，×4 留裕量，兼防误读二进制大文件
            raise SkillError(f"文件过大（{size} 字节），上限 {max_chars * 4} 字节：{rel!r}")
        body = candidate.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise SkillError(f"文件读取失败：{exc}") from exc

    if not body.strip():
        return "（文件为空）"
    if candidate.name == SKILL_FILE:
        # SKILL.md 剥掉 frontmatter 只回正文：清单已提供 name/description，正文回传省 token
        _, body = _parse_frontmatter(body)
    if len(body) > max_chars:
        body = body[:max_chars] + f"\n\n[内容过长，已在 {max_chars} 字符处截断]"
    return body
