"""
聊天附件服务
============
Agent 聊天的附件存储与多模态输入构建，纯文件系统、不进数据库。

存储布局（AGENT_ATTACHMENTS_DIR = storage/agent/attachments/）：
- {id}.{ext}   附件本体，id 为 uuid4().hex，扩展名来自上传文件名（经白名单校验）
- {id}.json    sidecar 元数据：{id, user_id, filename, mime, size, kind, ext, created_at}
               所有权必须记在 sidecar 里——附件先上传、后随消息发送，上传时消息尚不存在

类型分六档（kind）：
- image：png/jpg/jpeg/webp/gif，随最近一轮用户消息以 base64 data URL 送视觉模型
- text：txt/md/csv/log/json/代码等，读出文本注入消息
- excel：xlsx/xlsm（openpyxl 已有依赖），逐 sheet 抽取成文本
- pdf：pypdf 逐页抽取文本；word：python-docx 抽段落与表格；ppt：python-pptx 逐页抽文本框与表格
  三个解析库均为纯 Python、可离线 wheel 安装；服务器未安装时降级为提示文本，不影响其余类型
doc/xls/ppt 旧格式与压缩包仍明确拒绝（离线环境无 LibreOffice/解包风险）。

上传后未随消息发送的孤儿文件不做清理（内网低频场景，磁盘成本可忽略）。
"""
import base64
import json
import re
import shutil
import time
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import UploadFile
from openpyxl import load_workbook

from app.core.config import settings
from app.core.logging import logger
from app.core.storage import AGENT_ATTACHMENTS_DIR
from app.schemas.exception import BusinessException, ErrorCode

# 扩展名 → (kind, 默认 mime)。浏览器给的 content_type 可能是 octet-stream，此时用默认值
_EXTENSION_TABLE: Dict[str, tuple] = {
    "png": ("image", "image/png"),
    "jpg": ("image", "image/jpeg"),
    "jpeg": ("image", "image/jpeg"),
    "webp": ("image", "image/webp"),
    "gif": ("image", "image/gif"),
    "txt": ("text", "text/plain"),
    "md": ("text", "text/markdown"),
    "csv": ("text", "text/csv"),
    "tsv": ("text", "text/tab-separated-values"),
    "log": ("text", "text/plain"),
    "json": ("text", "application/json"),
    "xml": ("text", "text/xml"),
    "yaml": ("text", "text/yaml"),
    "yml": ("text", "text/yaml"),
    "html": ("text", "text/html"),
    "css": ("text", "text/css"),
    "py": ("text", "text/plain"),
    "js": ("text", "text/plain"),
    "ts": ("text", "text/plain"),
    "java": ("text", "text/plain"),
    "sql": ("text", "text/plain"),
    "bat": ("text", "text/plain"),
    "sh": ("text", "text/plain"),
    "xlsx": ("excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "xlsm": ("excel", "application/vnd.ms-excel.sheet.macroEnabled.12"),
    "pdf": ("pdf", "application/pdf"),
    "docx": ("word", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "pptx": ("ppt", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
}

# 解析库可用性（离线部署可能尚未安装 wheel，缺失时降级为提示文本而非 500）
try:
    from pypdf import PdfReader  # noqa: F401

    _HAS_PDF = True
except ImportError:
    _HAS_PDF = False

try:
    from docx import Document  # noqa: F401

    _HAS_DOCX = True
except ImportError:
    _HAS_DOCX = False

try:
    from pptx import Presentation  # noqa: F401

    _HAS_PPT = True
except ImportError:
    _HAS_PPT = False

# 明确拒绝的类型单独给提示，比笼统的"不支持"更可操作
_REJECTED_HINTS = ("doc", "xls", "ppt", "zip", "rar", "7z")

# 产物（agent 生成的文件）不允许返还的类型：Windows 下双击即执行/易被利用的
# 可执行与脚本类。其余任意扩展名（含压缩包、无扩展名）都按普通文件下载返还。
# 上传白名单不适用产物方向：上传白名单还承担"哪些类型可抽取文本进消息"的职责。
_ARTIFACT_DENIED_EXTS = frozenset({
    "exe", "dll", "msi", "com", "scr",
    "bat", "cmd", "ps1", "vbs", "vbe", "wsf", "wsh",
    "jar", "lnk", "reg", "hta",
})

# 未知扩展名产物的统一 kind/mime：永不 inline 渲染，仅触发下载
_ARTIFACT_DEFAULT_KIND = "file"
_ARTIFACT_DEFAULT_MIME = "application/octet-stream"

# 附件 ID 用作文件名，校验规则与会话/用户 ID 一致
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# 流式写盘的块大小
_CHUNK_SIZE = 1024 * 1024


def _now_ms() -> int:
    return int(time.time() * 1000)


def _sidecar_path(attachment_id: str) -> Any:
    return AGENT_ATTACHMENTS_DIR / f"{attachment_id}.json"


def _blob_path(meta: Dict[str, Any]):
    return AGENT_ATTACHMENTS_DIR / f"{meta['id']}.{meta['ext']}"


def _read_sidecar(attachment_id: str) -> Optional[Dict[str, Any]]:
    if not _SAFE_ID.match(attachment_id):
        return None
    path = _sidecar_path(attachment_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning(f"读取附件元数据 {attachment_id} 失败: {exc}")
        return None


async def save(user_id: str, upload: UploadFile) -> Dict[str, Any]:
    """保存一个上传附件，返回消息内嵌用的元数据

    :raises BusinessException: 类型不在白名单 / 超出大小上限
    """
    filename = (upload.filename or "").strip() or "未命名"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if ext in _REJECTED_HINTS:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message="暂不支持 doc/xls/ppt 旧格式与压缩包，请另存为 docx/xlsx/pptx/PDF 后再上传",
            status_code=400,
        )
    entry = _EXTENSION_TABLE.get(ext)
    if entry is None:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"不支持的附件类型 .{ext}，仅支持图片、文本类文件、Excel、PDF、Word 与 PPT",
            status_code=400,
        )
    kind, default_mime = entry
    mime = upload.content_type if upload.content_type not in (None, "", "application/octet-stream") else default_mime

    max_bytes = settings.AGENT_ATTACHMENT_MAX_SIZE_MB * 1024 * 1024
    attachment_id = uuid.uuid4().hex
    blob_path = AGENT_ATTACHMENTS_DIR / f"{attachment_id}.{ext}"

    size = 0
    try:
        with blob_path.open("wb") as out:
            while chunk := await upload.read(_CHUNK_SIZE):
                size += len(chunk)
                if size > max_bytes:
                    raise BusinessException(
                        code=ErrorCode.PARAM_ERROR,
                        message=f"附件超过大小上限 {settings.AGENT_ATTACHMENT_MAX_SIZE_MB}MB",
                        status_code=400,
                    )
                out.write(chunk)
    except BusinessException:
        blob_path.unlink(missing_ok=True)
        raise
    except OSError as exc:
        blob_path.unlink(missing_ok=True)
        logger.exception(f"附件写盘失败: {exc}")
        raise BusinessException(
            code=ErrorCode.SERVER_ERROR, message="附件保存失败", status_code=500
        )

    meta = {
        "id": attachment_id,
        "user_id": user_id,
        "filename": filename[:120],
        "mime": mime,
        "size": size,
        "kind": kind,
        "ext": ext,
        "created_at": _now_ms(),
    }
    _sidecar_path(attachment_id).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 消息里只带展示所需字段，user_id/ext 属于存储层细节
    return {k: meta[k] for k in ("id", "filename", "mime", "size", "kind")}


def resolve_owned(user_id: str, attachment_ids: List[str]) -> List[Dict[str, Any]]:
    """把前端传来的附件 ID 解析成属于该用户的元数据列表

    逐个校验：ID 合法、sidecar 存在、归属当前用户、本体文件在盘。
    任何一项不过都跳过并记日志，不阻断对话——附件只是锦上添花。
    超出 AGENT_ATTACHMENT_MAX_COUNT 的部分直接忽略。
    """
    ids = attachment_ids[: settings.AGENT_ATTACHMENT_MAX_COUNT]
    if len(attachment_ids) > len(ids):
        logger.warning(f"用户 {user_id} 单条消息附件数超上限，已截断为 {len(ids)} 个")
    metas: List[Dict[str, Any]] = []
    for attachment_id in ids:
        meta = _read_sidecar(attachment_id)
        if meta is None or meta.get("user_id") != user_id:
            logger.warning(f"附件 {attachment_id} 不存在或不属于用户 {user_id}，已跳过")
            continue
        if not _blob_path(meta).exists():
            logger.warning(f"附件 {attachment_id} 本体已丢失，已跳过")
            continue
        # ext 必须带上：后续 build_image_part / extract_text 读本体时要靠它拼文件路径
        metas.append({k: meta[k] for k in ("id", "filename", "mime", "size", "kind", "ext")})
    return metas


def get_owned(user_id: str, attachment_id: str) -> Dict[str, Any]:
    """取一个附件的完整元数据（raw 下载端点用），不存在或不属于该用户一律 404"""
    meta = _read_sidecar(attachment_id)
    if meta is None or meta.get("user_id") != user_id or not _blob_path(meta).exists():
        raise BusinessException(code=ErrorCode.NOT_FOUND, message="附件不存在", status_code=404)
    return meta


def persist_artifact(user_id: str, source: Path, filename: str) -> Dict[str, Any]:
    """把 agent 工作区产物登记为聊天附件（复用上传附件的存储布局），返回消息内嵌元数据

    归属记为会话主人 user_id，raw 下载/预览端点才能放行；
    类型侧走黑名单（可执行/脚本类拒绝），未知扩展名按普通文件下载返还。
    :raises BusinessException: 扩展名在黑名单内 / 复制失败
    """
    filename = (filename or "").strip() or "产物"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    # blob 文件名里的 ext 只保留字母数字（模型生成的文件名不可信），限长防爆名
    blob_ext = re.sub(r"[^a-z0-9]", "", ext)[:10] or "bin"
    if ext in _ARTIFACT_DENIED_EXTS:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"产物类型 .{ext} 属可执行/脚本类，不允许返还",
            status_code=400,
        )
    entry = _EXTENSION_TABLE.get(ext)
    if entry is not None:
        kind, mime = entry
    else:
        kind, mime = _ARTIFACT_DEFAULT_KIND, _ARTIFACT_DEFAULT_MIME
    attachment_id = uuid.uuid4().hex
    blob_path = AGENT_ATTACHMENTS_DIR / f"{attachment_id}.{blob_ext}"
    try:
        shutil.copyfile(source, blob_path)
    except OSError as exc:
        logger.exception(f"产物 {source} 持久化失败: {exc}")
        raise BusinessException(
            code=ErrorCode.SERVER_ERROR, message="产物保存失败", status_code=500
        ) from exc

    meta = {
        "id": attachment_id,
        "user_id": user_id,
        "filename": filename[:120],
        "mime": mime,
        "size": blob_path.stat().st_size,
        "kind": kind,
        "ext": blob_ext,
        "created_at": _now_ms(),
    }
    _sidecar_path(attachment_id).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {k: meta[k] for k in ("id", "filename", "mime", "size", "kind")}


def blob_file(meta: Dict[str, Any]):
    """附件本体路径（FileResponse 用）。调用前应先过 get_owned 校验。"""
    return _blob_path(meta)


def load_blob(meta: Dict[str, Any]) -> bytes:
    """读附件本体。调用前应已经过 resolve_owned / get_owned 校验。"""
    return _blob_path(meta).read_bytes()


def build_image_part(meta: Dict[str, Any]) -> Dict[str, Any]:
    """图片附件 → OpenAI 多模态 content part（base64 data URL）"""
    encoded = base64.b64encode(load_blob(meta)).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{meta['mime']};base64,{encoded}"}}


def extract_text(meta: Dict[str, Any]) -> str:
    """文本/Excel/PDF/Word/PPT 附件 → 注入消息用的纯文本，超长截断"""
    raw = load_blob(meta)
    kind = meta["kind"]
    if kind == "excel":
        text = _extract_excel(raw)
    elif kind == "pdf":
        text = _extract_pdf(raw)
    elif kind == "word":
        text = _extract_docx(raw)
    elif kind == "ppt":
        text = _extract_pptx(raw)
    else:
        text = raw.decode("utf-8", errors="replace")

    limit = settings.AGENT_ATTACHMENT_TEXT_MAX_CHARS
    if len(text) > limit:
        text = text[:limit] + "\n…[内容过长已截断]"
    return text


def _extract_pdf(raw: bytes) -> str:
    """PDF → 文本：逐页抽取，页间以分页标记分隔；扫描件无文本层时明确提示"""
    if not _HAS_PDF:
        return "[服务器未安装 pypdf，无法解析 PDF]"
    try:
        reader = PdfReader(BytesIO(raw))
    except Exception as exc:
        logger.warning(f"PDF 解析失败，按空内容处理: {exc}")
        return "[PDF 文件解析失败]"

    pages: List[str] = []
    for number, page in enumerate(reader.pages, 1):
        content = (page.extract_text() or "").strip()
        if content:
            pages.append(f"--- 第 {number} 页 ---\n{content}")
    if not pages:
        return "[PDF 中没有可提取的文本，可能是扫描件，请改为上传图片]"
    return "\n\n".join(pages)


def _extract_docx(raw: bytes) -> str:
    """Word（docx）→ 文本：正文段落 + 表格（行内 tab 分隔）"""
    if not _HAS_DOCX:
        return "[服务器未安装 python-docx，无法解析 Word 文档]"
    try:
        document = Document(BytesIO(raw))
    except Exception as exc:
        logger.warning(f"Word 解析失败，按空内容处理: {exc}")
        return "[Word 文件解析失败]"

    blocks: List[str] = []
    for para in document.paragraphs:
        content = para.text.strip()
        if content:
            blocks.append(content)
    for table in document.tables:
        lines = ["\t".join(cell.text.strip() for cell in row.cells) for row in table.rows]
        if any(line.strip() for line in lines):
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks) if blocks else "[Word 文档中没有可提取的文本]"


def _extract_pptx(raw: bytes) -> str:
    """PPT（pptx）→ 文本：逐页抽文本框与表格"""
    if not _HAS_PPT:
        return "[服务器未安装 python-pptx，无法解析 PPT]"
    try:
        presentation = Presentation(BytesIO(raw))
    except Exception as exc:
        logger.warning(f"PPT 解析失败，按空内容处理: {exc}")
        return "[PPT 文件解析失败]"

    blocks: List[str] = []
    for number, slide in enumerate(presentation.slides, 1):
        lines = [f"--- 第 {number} 页 ---"]
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    content = "".join(run.text for run in para.runs).strip()
                    if content:
                        lines.append(content)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    lines.append("\t".join(cell.text.strip() for cell in row.cells))
        if len(lines) > 1:
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks) if blocks else "[PPT 中没有可提取的文本]"


def _extract_excel(raw: bytes) -> str:
    """xlsx → 文本：逐 sheet 输出，行内单元格 tab 分隔，行间换行"""
    try:
        workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:
        logger.warning(f"Excel 解析失败，按空内容处理: {exc}")
        return "[Excel 文件解析失败]"

    blocks: List[str] = []
    for sheet in workbook.worksheets:
        lines = [f"--- Sheet: {sheet.title} ---"]
        for row in sheet.iter_rows(values_only=True):
            cells = ["" if v is None else str(v) for v in row]
            # 整行为空则跳过，避免稀疏表格刷出大片空行
            if any(cell.strip() for cell in cells):
                lines.append("\t".join(cells).rstrip())
        blocks.append("\n".join(lines))
    workbook.close()
    return "\n\n".join(blocks)
