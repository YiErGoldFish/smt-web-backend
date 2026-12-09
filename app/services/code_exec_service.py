"""
Agent 代码执行服务
==================
run_python 工具的实现：把模型按技能指引写的 Python 代码放进本轮工作区，用与服务端
相同的解释器（sys.executable，保证 python-pptx/openpyxl 等依赖可用）以子进程运行，
stdout/stderr 截断后回传给模型自纠；工作区里新产生/被修改的文件由 agent_service
在本轮结束时收集为产物，持久化成聊天附件返还用户。

安全立场（内网可信环境的设计取舍，**不是安全沙箱**）：
- 模型生成的代码以服务进程同权限运行，无法阻止其写工作区外的绝对路径或调用系统 API；
- 实际防线：单次超时强杀（Windows 下必须先 kill 再收尾 communicate，否则残留进程
  锁住工作区文件导致后续收集失败）、最小化环境变量（load_dotenv 已把数据库密码、
  上游 API key 写进 os.environ，绝不带进子进程）、代码长度/输出体积/产物数量与
  产物类型黑名单（可执行/脚本类拒绝，其余任意类型按普通文件下载）、全局并发信号量；
- 禁网在 Windows 无容器环境做不到进程级隔离，此风险已知并被接受。
"""
import asyncio
import os
import re
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.logging import logger
from app.core.storage import AGENT_WORKSPACES_DIR
from app.services import attachment_service

RUN_PYTHON_TOOL_NAME = "run_python"

# 单段代码长度上限：正常生成 PPT/Word 的代码远用不了这么多，超限基本是模型失控
_MAX_CODE_CHARS = 20000

# Windows 保留文件名（不含扩展名的 stem 命中即加前缀）
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}

# 产物收集时跳过的文件/目录模式（Office 锁文件、Python 缓存、隐藏文件）
_ARTIFACT_SKIP_PREFIXES = ("~$", ".")
_ARTIFACT_SKIP_DIR_PARTS = ("__pycache__",)

# 产物类型走黑名单（可执行/脚本类拒绝），其余任意扩展名按普通文件下载返还；
# 黑名单与未知类型的兜底解析都收口在 attachment_service.persist_artifact
_ARTIFACT_DENIED_EXTS = attachment_service._ARTIFACT_DENIED_EXTS


def _sanitize_filename(name: str) -> str:
    """清洗成 Windows 安全的文件名：压空白、替换非法字符、去结尾点空格、避开保留名"""
    name = " ".join(str(name or "").split()) or "附件"
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    name = name.strip(" .") or "附件"
    if name.rsplit(".", 1)[0].upper() in _WINDOWS_RESERVED:
        name = f"_{name}"
    return name[:100]


def _snapshot(workspace: Path) -> Dict[str, Tuple[int, int]]:
    """工作区文件快照：相对路径 → (size, mtime_ns)，用于区分「输入」与「产物」"""
    out: Dict[str, Tuple[int, int]] = {}
    for path in workspace.rglob("*"):
        if path.is_file():
            try:
                stat = path.stat()
                out[path.relative_to(workspace).as_posix()] = (stat.st_size, stat.st_mtime_ns)
            except OSError:
                continue
    return out


def prepare_workspace(
    session_id: str, attachment_metas: List[Dict[str, Any]]
) -> Tuple[Path, List[Dict[str, Any]], Dict[str, Tuple[int, int]]]:
    """为本轮对话建一个一次性工作区，把非图片附件按（清洗后的）原文件名复制进去

    :returns: (工作区路径, 复制清单（原 meta + workspace_name）, 初始快照)
    """
    # session_id 是后端自生成的 uuid hex，目录名无需再校验
    workspace = AGENT_WORKSPACES_DIR / session_id / uuid.uuid4().hex
    workspace.mkdir(parents=True)

    copied: List[Dict[str, Any]] = []
    used: set[str] = set()
    for meta in attachment_metas:
        if meta.get("kind") == "image":
            continue  # 图片只作为视觉输入，不参与代码处理
        local = _sanitize_filename(meta.get("filename") or "附件")
        stem, dot, ext = local.rpartition(".")
        candidate, suffix = local, 1
        while candidate.lower() in used:
            suffix += 1
            candidate = f"{stem}({suffix}).{ext}" if dot else f"{stem}({suffix})"
        used.add(candidate.lower())
        try:
            shutil.copyfile(attachment_service.blob_file(meta), workspace / candidate)
        except OSError as exc:
            logger.warning(f"附件 {meta.get('id')} 复制进工作区失败，已跳过: {exc}")
            continue
        copied.append({**meta, "workspace_name": candidate})
    return workspace, copied, _snapshot(workspace)


# 子进程最小环境：Windows 下缺 PATH/SYSTEMROOT 会导致解释器无法启动或行为异常，
# 缺 TEMP 影响临时文件；除此之外的环境变量（含 .env 注入的数据库密码、上游 key）一律不带
_CHILD_ENV_KEYS = (
    "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",
    "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "USERNAME",
)


def _child_env() -> Dict[str, str]:
    env = {key: os.environ[key] for key in _CHILD_ENV_KEYS if key in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"        # 输出统一 utf-8，防 Windows 默认 cp936 乱码
    env["PYTHONDONTWRITEBYTECODE"] = "1"     # 不在工作区留 __pycache__
    return env


# 全局并发上限：防止同瞬间多个会话各起子进程拖垮服务机
_semaphore = asyncio.Semaphore(settings.AGENT_CODE_EXEC_MAX_CONCURRENCY)


def _clip(text: str, limit: int) -> Tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + f"\n…[已截断，原始长度 {len(text)} 字符]", True


async def execute_python(workspace: Path, code: str) -> str:
    """run_python 工具的执行入口，返回回传给模型的文本

    文本依次包含：退出码/超时标记、stdout、stderr、本轮工作区中发生变化的文件清单。
    任何失败（启动失败、超时）都转成可读文本回传，让模型自行修正，绝不向上抛。
    """
    code = (code or "").strip()
    if not code:
        return "代码为空，未执行。请重新调用并给出完整代码。"
    if len(code) > _MAX_CODE_CHARS:
        return f"代码过长（{len(code)} 字符，上限 {_MAX_CODE_CHARS}），请精简后重试。"

    before = _snapshot(workspace)
    timed_out = False
    async with _semaphore:
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-c", code,
                cwd=str(workspace),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=_child_env(),
            )
        except OSError as exc:
            logger.warning(f"run_python 子进程启动失败: {exc}")
            return f"进程启动失败：{exc}"
        try:
            stdout_raw, stderr_raw = await asyncio.wait_for(
                proc.communicate(), timeout=settings.AGENT_CODE_EXEC_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            timed_out = True
            proc.kill()
            try:
                stdout_raw, stderr_raw = await proc.communicate()
            except Exception:
                stdout_raw, stderr_raw = b"", b""

    limit = settings.AGENT_CODE_EXEC_OUTPUT_MAX_CHARS
    stdout, stdout_cut = _clip(stdout_raw.decode("utf-8", errors="replace").strip(), limit)
    stderr, stderr_cut = _clip(stderr_raw.decode("utf-8", errors="replace").strip(), limit)

    sections = [f"执行{'超时（已强制终止，超过 ' + str(settings.AGENT_CODE_EXEC_TIMEOUT_SECONDS) + ' 秒）' if timed_out else f'结束，退出码 {proc.returncode}'}"]
    sections.append(f"--- stdout ---\n{stdout or '（无输出）'}")
    if stdout_cut:
        sections.append("（stdout 过长已截断）")
    if stderr:
        sections.append(f"--- stderr ---\n{stderr}")
        if stderr_cut:
            sections.append("（stderr 过长已截断）")

    changed = collect_artifacts(workspace, before)
    if changed:
        listing = "\n".join(f"- {item['filename']}（{item['size']} 字节）" for item in changed)
        sections.append(f"--- 工作区新增/变更的文件 ---\n{listing}\n这些文件会在本轮结束后作为附件返还给用户。")
    else:
        sections.append("工作区没有产生可返还的文件。如需生成文件，请把产物保存到当前目录。")
    return "\n\n".join(sections)


def collect_artifacts(
    workspace: Path, before: Dict[str, Tuple[int, int]]
) -> List[Dict[str, Any]]:
    """收集工作区里的产物：相对快照「新增或被修改」的文件

    类型走黑名单（可执行/脚本类拒绝），其余任意扩展名按普通文件下载返还；
    超出单附件大小上限或数量上限的丢弃并记日志。
    """
    after = _snapshot(workspace)
    skipped: List[str] = []
    artifacts: List[Dict[str, Any]] = []
    max_bytes = settings.AGENT_ATTACHMENT_MAX_SIZE_MB * 1024 * 1024
    for rel, (size, _mtime) in after.items():
        name = rel.rsplit("/", 1)[-1]
        if name.startswith(_ARTIFACT_SKIP_PREFIXES):
            continue
        if any(part in _ARTIFACT_SKIP_DIR_PARTS for part in rel.split("/")):
            continue
        if before.get(rel) == (size, _mtime):
            continue  # 未变更的输入文件
        if not size:
            continue
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext in _ARTIFACT_DENIED_EXTS:
            skipped.append(f"{rel}（.{ext} 属可执行/脚本类，不允许返还）")
            continue
        if size > max_bytes:
            skipped.append(f"{rel}（超过 {settings.AGENT_ATTACHMENT_MAX_SIZE_MB}MB）")
            continue
        artifacts.append({"path": workspace / rel, "filename": name, "size": size})

    for item in skipped:
        logger.info(f"工作区产物未收作附件: {item}")
    artifacts.sort(key=lambda item: (item["path"].stat().st_mtime_ns, item["filename"]))
    max_count = settings.AGENT_ATTACHMENT_MAX_COUNT
    if len(artifacts) > max_count:
        logger.warning(f"工作区产物 {len(artifacts)} 个超出上限，仅保留最新 {max_count} 个")
        artifacts = artifacts[-max_count:]
    return artifacts


def cleanup_workspace(workspace: Optional[Path]) -> None:
    """删除本轮工作区（产物已另行持久化）。失败只记日志，不影响回复。"""
    if workspace is None:
        return
    shutil.rmtree(workspace, ignore_errors=True)


RUN_PYTHON_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": RUN_PYTHON_TOOL_NAME,
        "description": (
            "在服务器的工作区里执行一段 Python 代码，stdout/stderr 会返回给你，"
            "代码在当前目录保存的文件会作为附件返还给用户。"
            "当任务需要实际生成或转换文件（制作 PPT/Word/Excel、处理表格数据等）时必须使用本工具："
            "先调用 read_skill 读取相关技能获得写法与规范，再按说明写代码执行。"
            "执行目录即工作区：本轮消息中列出的附件文件已按原文件名放在工作区里，"
            "代码中直接用相对路径读取，例如 openpyxl.load_workbook('销售数据.xlsx')。"
            "产物保存到当前目录，文件名要表意（如 季度汇报.pptx）。"
            "可用第三方库以项目 requirements.txt 的安装结果为准"
            "（python-pptx、python-docx、openpyxl、pypdf、pymupdf、reportlab、pandas、numpy、matplotlib、Pillow 等）；"
            "导入报 ModuleNotFoundError 说明当前部署缺该库，改用已装库或如实告知用户，不要 pip 安装；"
            "图表优先用 python-pptx / openpyxl 原生图表或 matplotlib。"
            "代码必须一次写完整：读取附件 → 处理 → 保存产物 → print 关键结果；"
            "执行报错时根据 stderr 修改代码重试。"
            "不要执行与用户任务无关的代码，不要尝试访问网络或工作区之外的文件。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "完整可执行的 Python 代码文本，纯代码，不要 markdown 代码块包裹",
                },
            },
            "required": ["code"],
        },
    },
}
