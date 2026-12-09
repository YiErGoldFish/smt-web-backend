"""
通用邮件发送工具
================
基于公司统一邮件 API 封装，提供异步邮件发送能力。

使用示例：
    from app.core.mail import send_mail, build_html_table

    # 简单文本邮件
    await send_mail(
        title="系统通知",
        content="这是一条测试邮件",
        recipients="user1@example.com,user2@example.com"
    )

    # 带表格的邮件
    headers = ["批次号", "站点", "状态"]
    data = [["LOT001", "AOI", "OK"], ["LOT002", "SPI", "NG"]]
    table_html = build_html_table(headers, data)
    await send_mail(
        title="生产报告",
        content=f"今日生产数据如下：<br/>{table_html}",
        recipients="manager@example.com"
    )
"""
import json
import urllib.parse
from typing import List, Optional

import httpx

from app.core.config import settings
from app.core.logging import logger


def build_html_table(headers: List[str], data: List[List[str]], style: Optional[str] = None) -> str:
    """
    生成 HTML 表格字符串

    :param headers: 表头列名列表
    :param data: 数据行列表，每行为字符串列表
    :param style: 自定义表格 CSS 样式（可选）
    :return: HTML 表格字符串

    示例：
        >>> build_html_table(["姓名", "年龄"], [["张三", "25"], ["李四", "30"]])
        '<table border="1" style="..."><tr><th>姓名</th>...</tr>...</table>'
    """
    default_style = (
        "border-collapse: collapse; "
        "width: 100%; "
        "font-family: Microsoft YaHei, Arial, sans-serif; "
        "font-size: 14px;"
    )
    table_style = style or default_style

    # 接口缺陷（2026-09-04 探针实测）：正文含半角单引号的邮件会被静默吞掉
    # （接口返回 OK 但不投递），属性引号必须用双引号，style 值内也不能有单引号
    html = f'<table border="1" style="{table_style}">'

    # 表头
    html += '<tr style="background-color: #f2f2f2; font-weight: bold;">'
    for header in headers:
        html += f'<th style="padding: 8px; text-align: left;">{header}</th>'
    html += "</tr>"

    # 数据行
    for row in data:
        html += "<tr>"
        for cell in row:
            html += f'<td style="padding: 8px;">{cell}</td>'
        html += "</tr>"

    html += "</table>"
    return html


def _is_ok_body(body: str) -> bool:
    """接口约定返回 {"result":"OK"}（见 webapi.xlsx）
    实测响应可能是双序列化（JSON 字符串里再套一层 JSON），两种都兼容；
    非 JSON 响应退化为包含 OK 判断
    """
    text = body.strip()
    try:
        data = json.loads(text)
        if isinstance(data, str):
            data = json.loads(data)
    except ValueError:
        return "OK" in body
    return isinstance(data, dict) and str(data.get("result", "")).strip().upper() == "OK"


def build_request_url(title: str, content: str, recipients: str) -> str:
    """按接口文档（webapi.xlsx）构造完整请求 URL（send_mail 与排查脚本共用）"""
    # 包装层固定 sender="auto"（接口不需要指定发件人），arguments 只含 msg/title/users；
    # 序列化用默认 ensure_ascii（中文转 \uXXXX 转义），避免服务端查询串解码不一致损坏中文
    mail_params = {
        "msg": content,
        "title": title,
        "users": recipients,
    }
    api_message = {
        "assemblyName": "SMTSmartTowerAPI",
        "className": "SMTSmartTowerAPI.SendMail",
        "sender": "auto",
        "arguments": mail_params,
    }

    # 序列化并 URL 编码，替换进 MAIL_API_URL 的 {encoded_args}（即文档中的 message 参数值）
    serialized = json.dumps(api_message)
    encoded = urllib.parse.quote(serialized)
    return settings.MAIL_API_URL.format(encoded_args=encoded)


# 正文投递安全线：接口在 2000~3000 字之间开始静默不投递（2026-09-04 探针实测）
MAIL_BODY_SAFE_CHARS = 2000


def truncate_html_content(content: str, limit: int = MAIL_BODY_SAFE_CHARS) -> str:
    """超长正文自动截断并追加省略标记（接口超长会静默吞信），截断点回退到完整标签结束"""
    if len(content) <= limit:
        return content
    marker = "<br/>……（內容過長，已自動截斷）"
    cut = content[: limit - len(marker)]
    if cut.count("<") > cut.count(">"):
        cut = cut[: cut.rfind(">") + 1]
    return cut + marker


def _sanitize_single_quotes(text: str) -> str:
    """半角单引号替换为弯引号（接口缺陷：含单引号的邮件受理但不投递）"""
    return text.replace("'", "’")


async def send_mail(
    title: str,
    content: str,
    recipients: str,
    timeout: float = 30.0,
) -> bool:
    """
    发送邮件（异步）

    :param title: 邮件标题
    :param content: 邮件正文（支持 HTML）
    :param recipients: 收件人邮箱，多人用逗号分隔（如 "a@x.com,b@x.com"）
    :param timeout: 请求超时时间（秒），默认 30 秒
    :return: 发送成功返回 True，失败返回 False

    接口约束（2026-09-04 探针实测）：
    - 正文/标题含半角单引号会被静默吞掉（返回 OK 但不投递），此处统一替换为弯引号
    - 正文限长约 2000~3000 字，超限自动截断（避免静默不投递）
    - 收件人必须用全域名 @example.com（短域名 @example 受理但不投递）

    示例：
        >>> await send_mail("测试", "你好", "user@example.com")
        True
    """
    if "'" in title or "'" in content:
        logger.warning("邮件标题/正文含半角单引号，已替换为弯引号（接口缺陷：含单引号邮件会被静默吞掉）")
        title = _sanitize_single_quotes(title)
        content = _sanitize_single_quotes(content)
    if len(content) > MAIL_BODY_SAFE_CHARS:
        logger.warning(
            f"邮件正文 {len(content)} 字符超出安全线 {MAIL_BODY_SAFE_CHARS}，已自动截断"
            f"（接口超长会静默不投递）"
        )
        content = truncate_html_content(content)

    url = build_request_url(title, content, recipients)

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url)

        # 接口约定：HTTP 200 且返回 {"result":"OK"} 才算发送成功
        if response.status_code == 200 and _is_ok_body(response.text):
            logger.info(f"邮件发送成功 | 标题={title} | 收件人={recipients}")
            return True
        logger.error(
            f"邮件发送失败 | 标题={title} | 状态码={response.status_code} | "
            f"响应={response.text[:200]}"
        )
        return False

    except httpx.TimeoutException:
        logger.error(f"邮件发送超时 | 标题={title} | 超时={timeout}s")
        return False
    except Exception as e:
        logger.exception(f"邮件发送异常 | 标题={title} | 错误={e}")
        return False


async def send_mail_with_table(
    title: str,
    content: str,
    headers: List[str],
    data: List[List[str]],
    recipients: str,
) -> bool:
    """
    发送带表格的邮件（便捷方法）

    :param title: 邮件标题
    :param content: 邮件正文（表格前的说明文字）
    :param headers: 表格表头
    :param data: 表格数据
    :param recipients: 收件人（逗号分隔）
    :return: 发送成功返回 True

    示例：
        >>> await send_mail_with_table(
        ...     title="日报",
        ...     content="今日数据：",
        ...     headers=["产线", "产量"],
        ...     data=[["SMT-1", "1000"], ["SMT-2", "800"]],
        ...     recipients="manager@example.com"
        ... )
        True
    """
    table_html = build_html_table(headers, data)
    full_content = f"{content}<br/>{table_html}" if content else table_html
    return await send_mail(title=title, content=full_content, recipients=recipients)
