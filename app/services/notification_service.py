"""站内提醒投递（业务模块 → 消息中心）。

所有提醒都走 MESSAGE 表：按收件人一人一行，写前按
(MSG_TYPE, REF_TYPE, REF_ID, TARGET_USERID) 去重，避免 worker 重启或重复触发
产生重复提醒。投递失败只记日志，不影响调用方的业务事务。
"""
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime
from typing import Iterable, Optional, Sequence

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.logging import logger
from app.core.permissions import MODULES, MODULE_BY_CODE, is_admin_grant, is_disabled_grant, levels_from_values
from app.models.message_db import Message, db_now
from app.models.user_db import User

# (user_id, username)
Target = tuple[str, str]


def _uid(value) -> str:
    return (value or "").strip()


async def _module_users(
    db: AsyncSession,
    code: str,
    min_level: int = 1,
    *,
    section: Optional[str] = None,
    exclude: Iterable[str] = (),
) -> list[Target]:
    """按模块档位筛选收件人；section 非空时只取该科别。"""
    MODULE_BY_CODE[code]  # 未知模块直接 KeyError，暴露调用方拼写错误
    excluded = {_uid(item) for item in exclude if _uid(item)}
    rows = (await db.execute(select(User))).scalars().all()
    found: list[Target] = []
    for user in rows:
        user_id = _uid(user.USERID)
        if not user_id or user_id in excluded or is_disabled_grant(user.USERGRANT):
            continue
        if section is not None and _uid(user.USERSECTION) != section:
            continue
        levels = levels_from_values(
            {module.code: getattr(user, module.column) for module in MODULES},
            is_admin=is_admin_grant(user.USERGRANT),
            disabled=False,
        )
        if levels[code] >= min_level:
            found.append((user_id, _uid(user.USERNAME)))
    return found


async def admin_users(db: AsyncSession, *, exclude: Iterable[str] = ()) -> list[Target]:
    excluded = {_uid(item) for item in exclude if _uid(item)}
    rows = (await db.execute(select(User))).scalars().all()
    return [
        (_uid(user.USERID), _uid(user.USERNAME))
        for user in rows
        if is_admin_grant(user.USERGRANT) and _uid(user.USERID) and _uid(user.USERID) not in excluded
    ]


def _merge(*groups: Iterable[Target], exclude: Iterable[str] = ()) -> dict[str, str]:
    excluded = {_uid(item) for item in exclude if _uid(item)}
    merged: dict[str, str] = {}
    for group in groups:
        for user_id, name in group:
            user_id = _uid(user_id)
            if not user_id or user_id in excluded:
                continue
            if not merged.get(user_id):
                merged[user_id] = name
    return merged


async def deliver(
    db: AsyncSession,
    *,
    msg_type: str,
    recipients: Iterable[Target] | dict[str, str],
    title: str,
    content: str,
    ref_type: Optional[str] = None,
    ref_id: Optional[str] = None,
    sender_userid: Optional[str] = None,
    sender_name: Optional[str] = None,
    dedupe: bool = True,
) -> int:
    targets = dict(recipients) if isinstance(recipients, dict) else _merge(recipients)
    if not targets:
        return 0
    if dedupe and ref_id:
        stmt = select(Message.TARGET_USERID).where(
            Message.MSG_TYPE == msg_type,
            Message.TARGET_USERID.in_(list(targets)),
        )
        stmt = stmt.where(Message.REF_ID == ref_id)
        if ref_type is None:
            stmt = stmt.where(Message.REF_TYPE.is_(None))
        else:
            stmt = stmt.where(Message.REF_TYPE == ref_type)
        already = {_uid(row[0]) for row in (await db.execute(stmt)).all()}
        for user_id in already:
            targets.pop(user_id, None)
        if not targets:
            return 0

    now = db_now()
    for user_id, name in targets.items():
        db.add(Message(
            MSG_TYPE=msg_type[:20],
            TARGET_USERID=user_id[:8],
            SENDER_USERID=(_uid(sender_userid) or None) if sender_userid else None,
            SENDER_NAME=(sender_name or None) if sender_name else None,
            TITLE=title[:100],
            CONTENT=content[:4000],
            REF_TYPE=ref_type[:20] if ref_type else None,
            REF_ID=ref_id[:50] if ref_id else None,
            STATUS="open",
            CREATED_AT=now,
        ))
    await db.commit()
    return len(targets)


async def safe_deliver(db: AsyncSession, **kwargs) -> int:
    """业务调用方使用的入口：任何异常都不外抛，尽量回滚并返回 0。"""
    try:
        return await deliver(db, **kwargs)
    except Exception as exc:
        logger.warning(f"站内提醒写入失败: type={type(exc).__name__}")
        try:
            await db.rollback()
        except Exception:
            pass
        return 0


def _local_time(value: str | None) -> str:
    """后端 snapshot 里的时间已是北京时间 ISO 串，这里只做展示简化。"""
    if not value:
        return "-"
    return str(value).replace("T", " ")[:19]


# ---------- 开班点检：开班待办摘要 ----------

async def notify_check_digest(session_factory, groups: Sequence[dict]) -> int:
    if not settings.CHECK_NOTIFY_ENABLED or not groups:
        return 0
    try:
        async with session_factory() as db:
            sent = 0
            for group in groups:
                section = _uid(group.get("section"))
                # 设备没配科别时不猜收件人，避免把摘要发给全厂
                if not section:
                    continue
                recipients = await _module_users(db, "check", 1, section=section)
                if not recipients:
                    continue
                devices = group.get("devices") or []
                shown = "、".join(devices[:10])
                more = f" 等 {len(devices)} 台" if len(devices) > 10 else f"（共 {len(devices)} 台）"
                title = f"点检开班待办：{group.get('slot_name') or group.get('slot_id')}（{len(devices)} 台）"
                content = "\n".join([
                    f"科别：{section}",
                    f"班次：{group.get('business_date')} {group.get('slot_name') or group.get('slot_id')}",
                    f"设备：{shown}{more}",
                    f"截止：{_local_time(group.get('due_at'))}",
                    "",
                    "请到「开班点检」完成本班次任务。",
                ])
                sent += await safe_deliver(
                    db,
                    msg_type="check",
                    recipients=recipients,
                    title=title,
                    content=content,
                    ref_type="check_digest",
                    ref_id=f"{group.get('business_date')}:{group.get('slot_id')}",
                )
            return sent
    except Exception as exc:
        logger.warning(f"点检开班摘要投递失败: type={type(exc).__name__}")
        return 0


# ---------- 开班点检：NG 结果 ----------

async def notify_check_ng(
    session_factory,
    *,
    task_id: str,
    record_id: str,
    submitted_by: str,
    submitted_name: Optional[str] = None,
    submitted_at: Optional[str] = None,
) -> int:
    if not settings.CHECK_NOTIFY_ENABLED:
        return 0
    try:
        from app.models.check_db import CheckTask

        async with session_factory() as db:
            task = await db.get(CheckTask, task_id)
            if task is None:
                return 0
            snapshot = json.loads(task.snapshot_json)
            section = _uid(snapshot.get("section"))
            section_users = await _module_users(db, "check", 1, section=section or None)
            admins = await admin_users(db, exclude=(submitted_by,))
            recipients = _merge(section_users, admins, exclude=(submitted_by,))
            device = snapshot.get("device_name") or snapshot.get("device_code") or task.device_id
            content = "\n".join([
                f"设备：{device}（{snapshot.get('device_code') or '-'}）",
                f"科别/线体：{section or '未设置'} / {snapshot.get('line') or '-'}",
                f"班次：{snapshot.get('business_date')} {snapshot.get('slot_name') or snapshot.get('slot_id')}",
                f"提交人：{submitted_name or submitted_by}",
                f"提交时间：{_local_time(submitted_at)}",
                "",
                "点检结果为异常（NG），请及时确认并处理。",
            ])
            return await safe_deliver(
                db,
                msg_type="check_ng",
                recipients=recipients,
                title=f"点检异常：{device}",
                content=content,
                ref_type="check_record",
                ref_id=record_id,
                sender_userid=submitted_by,
            )
    except Exception as exc:
        logger.warning(f"点检 NG 提醒投递失败: type={type(exc).__name__}")
        return 0


# ---------- 样品到期：每日摘要 ----------

async def run_sample_expiry_digest(session_factory, *, today: Optional[date] = None) -> int:
    if not settings.SAMPLE_EXPIRY_NOTIFY_ENABLED:
        return 0
    from app.models.sample_db import Sample
    from app.services.sample_service import parse_date_loose

    today = today or date.today()
    try:
        async with session_factory() as db:
            rows = (await db.execute(select(Sample))).scalars().all()
            grouped: dict[str, list[tuple[int, str, object]]] = defaultdict(list)
            for row in rows:
                section = _uid(row.SAMP_SECTION)
                etime = parse_date_loose(_uid(row.SAMP_ETIME)) if _uid(row.SAMP_ETIME) else None
                if not section or etime is None:
                    continue
                remaining = (etime - today).days
                threshold = row.WARNINGTIME or 30
                if remaining < 0:
                    status = "已过期"
                elif remaining <= threshold:
                    status = "即将到期"
                else:
                    continue
                grouped[section].append((remaining, status, row))

            sent = 0
            for section, items in grouped.items():
                items.sort(key=lambda item: item[0])
                expired = sum(1 for _, status, _ in items if status == "已过期")
                expiring = len(items) - expired
                recipients = await _module_users(db, "sample", 1, section=section)
                if not recipients:
                    continue
                lines = [
                    f"统计日期：{today:%Y-%m-%d}",
                    f"已过期 {expired} 项，即将到期 {expiring} 项。",
                    "",
                ]
                for remaining, status, row in items[:10]:
                    lines.append(
                        f"· {row.SAMP_MODEL or '未命名'} / SN {row.SAMP_SN or '-'} / "
                        f"{row.SAMP_OWNER or '未指定'} / {status}（剩余 {remaining} 天）"
                    )
                if len(items) > 10:
                    lines.append(f"… 另有 {len(items) - 10} 项，请到「点检维护」查看。")
                sent += await safe_deliver(
                    db,
                    msg_type="sample",
                    recipients=recipients,
                    title=f"样品到期提醒：{section}（过期 {expired} / 临期 {expiring}）",
                    content="\n".join(lines),
                    ref_type="sample_expiry",
                    ref_id=f"{today:%Y%m%d}:{section}",
                )
            return sent
    except Exception as exc:
        logger.warning(f"样品到期摘要投递失败: type={type(exc).__name__}")
        return 0


# ---------- 玻璃：审核申请与结果 ----------

async def find_glass_applicant(db: AsyncSession, code_id: str) -> Optional[str]:
    stmt = (
        select(Message.SENDER_USERID)
        .where(
            Message.MSG_TYPE == "glass",
            Message.REF_TYPE == "glass_apply",
            Message.REF_ID == code_id,
        )
        .order_by(Message.ID.desc())
    )
    row = (await db.execute(stmt)).first()
    return _uid(row[0]) if row and row[0] else None


async def notify_glass_applied(
    db: AsyncSession,
    *,
    code_id: str,
    section: Optional[str],
    applicant_id: str,
    applicant_name: Optional[str] = None,
) -> int:
    if not settings.GLASS_NOTIFY_ENABLED:
        return 0
    reviewers = await _module_users(db, "glass", 3, section=section or None, exclude=(applicant_id,))
    admins = await admin_users(db, exclude=(applicant_id,))
    recipients = reviewers or admins
    return await safe_deliver(
        db,
        msg_type="glass",
        recipients=recipients,
        title=f"玻璃审核申请：{code_id}",
        content="\n".join([
            f"玻璃条码：{code_id}",
            f"申请人：{applicant_name or applicant_id}（{applicant_id}）",
            f"科别：{section or '未设置'}",
            "",
            "请到「玻璃出入库」审核该申请。",
        ]),
        ref_type="glass_apply",
        ref_id=code_id,
        sender_userid=applicant_id,
        sender_name=applicant_name,
        dedupe=False,
    )


async def notify_glass_result(
    db: AsyncSession,
    *,
    code_id: str,
    approved: bool,
    applicant_id: str,
    operator_id: Optional[str],
    operator_name: Optional[str] = None,
) -> int:
    if not settings.GLASS_NOTIFY_ENABLED or not applicant_id or applicant_id == operator_id:
        return 0
    label = "已通过" if approved else "已驳回"
    return await safe_deliver(
        db,
        msg_type="glass",
        recipients=[(applicant_id, "")],
        title=f"玻璃审核{label}：{code_id}",
        content="\n".join([
            f"玻璃条码：{code_id}",
            f"审核人：{operator_name or operator_id or '系统'}",
            f"审核结果：{label}",
            "",
            "可到「玻璃出入库」查看最新状态。",
        ]),
        ref_type="glass",
        ref_id=code_id,
        sender_userid=operator_id,
        sender_name=operator_name,
        dedupe=False,
    )


# ---------- 知识库：上传后通知本科室 ----------

async def notify_knowledge_uploaded(
    db: AsyncSession,
    *,
    file_id: int,
    filename: str,
    section: str,
    uploader_id: str,
    uploader_name: Optional[str] = None,
    file_class: Optional[str] = None,
) -> int:
    if not settings.KNOWLEDGE_NOTIFY_ENABLED or not _uid(section):
        return 0
    recipients = await _module_users(db, "knowledge", 1, section=_uid(section), exclude=(uploader_id,))
    if not recipients:
        return 0
    return await safe_deliver(
        db,
        msg_type="knowledge",
        recipients=recipients,
        title=f"知识库新文件：{filename}"[:100],
        content="\n".join([
            f"文件名：{filename}",
            f"分类：{file_class or '未分类'}",
            f"所属课别：{section}",
            f"上传人：{uploader_name or uploader_id}",
            f"上传时间：{datetime.now():%Y-%m-%d %H:%M}",
            "",
            "请到「知识库」查看。",
        ]),
        ref_type="knowledge",
        ref_id=str(file_id),
        sender_userid=uploader_id,
        sender_name=uploader_name,
    )


# ---------- 知识库：管理员删除文件 ----------

async def notify_knowledge_deleted(
    db: AsyncSession,
    *,
    file_id: int,
    filename: str,
    uploader_id: str,
    operator_id: str,
    operator_name: Optional[str] = None,
) -> int:
    if not settings.KNOWLEDGE_NOTIFY_ENABLED or not uploader_id or uploader_id == operator_id:
        return 0
    return await safe_deliver(
        db,
        msg_type="knowledge",
        recipients=[(uploader_id, "")],
        title=f"知识库文件已被删除：{filename}"[:100],
        content="\n".join([
            f"文件名：{filename}",
            f"操作人：{operator_name or operator_id}（{operator_id}）",
            f"删除时间：{datetime.now():%Y-%m-%d %H:%M}",
            "",
            "如需保留请联系管理员。",
        ]),
        ref_type="knowledge",
        ref_id=str(file_id),
        sender_userid=operator_id,
        sender_name=operator_name,
    )


# ---------- ICT：标准上传 / 更新 ----------

async def notify_ict_updated(
    db: AsyncSession,
    *,
    model: str,
    station: str,
    action: str,
    imported: int,
    operator_id: str,
    operator_name: Optional[str] = None,
) -> int:
    if not settings.ICT_NOTIFY_ENABLED:
        return 0
    recipients = await _module_users(db, "ict", 1, exclude=(operator_id,))
    if not recipients:
        return 0
    return await safe_deliver(
        db,
        msg_type="ict",
        recipients=recipients,
        title=f"ICT 标准更新：{model}/{station}"[:100],
        content="\n".join([
            f"机种：{model}",
            f"站点：{station}",
            f"操作类型：{action}",
            f"导入笔数：{imported}",
            f"操作人：{operator_name or operator_id}",
            f"更新时间：{datetime.now():%Y-%m-%d %H:%M}",
            "",
            "请到「ICT 维护」查看最新标准。",
        ]),
        ref_type="ict",
        ref_id=f"{model}:{station}"[:50],
        sender_userid=operator_id,
        sender_name=operator_name,
        dedupe=False,
    )


# ---------- 应用商店：新应用 / 新版本 ----------

async def notify_appstore_publish(
    db: AsyncSession,
    *,
    app_id: int,
    name: str,
    version: str,
    uploader_id: str,
    is_new_app: bool,
) -> int:
    if not settings.APPSTORE_NOTIFY_ENABLED:
        return 0
    recipients = await _module_users(db, "appstore", 1, exclude=(uploader_id,))
    label = "新应用" if is_new_app else "新版本"
    return await safe_deliver(
        db,
        msg_type="appstore",
        recipients=recipients,
        title=f"应用商店{label}：{name} v{version}"[:100],
        content="\n".join([
            f"应用：{name}",
            f"版本：{version}",
            f"类型：{label}",
            f"发布人：{uploader_id}",
            f"发布时间：{datetime.now():%Y-%m-%d %H:%M}",
            "",
            "请到「内部应用商店」查看。",
        ]),
        ref_type="appstore",
        ref_id=f"{app_id}:{version}",
        sender_userid=uploader_id,
    )


# ---------- 账号安全 ----------

async def notify_security(
    db: AsyncSession,
    user_id: str,
    title: str,
    content: str,
    *,
    ref_type: Optional[str] = None,
    ref_id: Optional[str] = None,
) -> int:
    if not settings.SECURITY_NOTIFY_ENABLED or not _uid(user_id):
        return 0
    return await safe_deliver(
        db,
        msg_type="security",
        recipients=[(_uid(user_id), "")],
        title=title,
        content=content,
        ref_type=ref_type,
        ref_id=ref_id,
        dedupe=False,
    )


def digest_key(*parts: str) -> str:
    """REF_ID 超长时的稳定摘要（当前业务未使用，保留给后续扩展）。"""
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:40]
