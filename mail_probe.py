"""
邮件发送排查脚本
================
接口返回 OK 但邮箱收不到信时，用本脚本分四组用例定位问题环节：

  [1] 纯 ASCII（标题+正文全英文，排除中文因素）
  [2] 繁體中文
  [3] 简体中文
  [4] 繁體中文 + HTML 表格（生产样式）
  [5] 繁體中文 + 仅 <br/>（最小 HTML 标签）
  [6] 繁體中文 + 无样式表格（只有 border，无 style）
  [7] 繁體中文 + 生产样式小表格（build_html_table 单行）
  [8] 纯文字长内容（约 500 字单行，无任何 HTML，长度对照）
  [9] 繁體中文 + 无属性表格（<table> 纯标签，无引号等号）
  [10] 繁體中文 + 带属性的 p 标签（有引号等号，但无 table）
  [11] 繁體中文 + 正文含引号等号（无任何标签）
  [12] 繁體中文 + tr/td 片段（无 table 包裹）
  [13] 纯文字 1000 字（长度梯度）
  [14] 纯文字 2000 字（长度梯度）
  [15] 纯文字 4000 字（长度梯度）
  [16] 纯文字 8000 字（长度梯度）
  [17] 正文只有单引号 '（无其他特殊字符）
  [18] 正文只有等号 =（无其他特殊字符）
  [19] 正文只有和号 &（无其他特殊字符）
  [20] 正文只有双引号 "（无其他特殊字符）
  [21] 纯文字 3000 字（长度二分）

第一轮实测结论（2026-09-04）：1/2/3 正常送达，4 接口 OK 但不投递；
中文编码无忧；收件人必须用全域名 @example.com（@example 受理但不投递）。
第三轮+第四轮实测结论：9（裸表格無屬性）、12（tr/td 片段）、13（1000字）、14（2000字）
均送達——table 標籤無辜；10（帶屬性標籤）、11（純文本含 border='1' color=red，無任何標籤）
不投遞——真凶是正文中的引號/等號類字符；限長夾在 2000~4000 字之間。
第五輪用 17-20 逐字符定位真凶（' = & "），21 把限長二分到 1000 字區間。

URL 构造与生产代码 app.core.mail.send_mail 完全共用同一条路径。

用法（在能连通邮件接口的机器上、项目根目录执行）：
    .venv\\Scripts\\python.exe mail_probe.py 你的邮箱@example.com --only 5,6,7,8
    .venv\\Scripts\\python.exe mail_probe.py 你的邮箱@example.com --only 1,3
    .venv\\Scripts\\python.exe mail_probe.py 你的邮箱@example.com --dry-run   # 只打印请求 URL，不发信
    .venv\\Scripts\\python.exe mail_probe.py 你的邮箱@example                 # 文档示例的短域名格式，可对照测试
"""
import argparse
import asyncio
import sys
from typing import List, Optional, Tuple

import httpx

from app.core.mail import _is_ok_body, build_html_table, build_request_url


def _case4_content() -> str:
    table = build_html_table(
        ["站點", "機種", "狀態"],
        [["FQC", "SMT-A", "PASS"], ["ICT", "SMT-B", "FAIL"]],
    )
    return f"繁體中文＋HTML 表格測試郵件。<br/>{table}"


def _case7_content() -> str:
    table = build_html_table(["站點", "狀態"], [["FQC", "PASS"]])
    return f"繁體中文＋生產樣式小表格測試。<br/>{table}"


_LONG_TEXT = "點檢到期提醒系統測試用長文字，本郵件不含任何HTML標籤，用於對照郵件長度對投遞的影響。" * 12


def _plain_text(length: int) -> str:
    base = "點檢到期提醒系統測試用長文字，本郵件不含任何HTML標籤，用於對照郵件長度對投遞的影響。"
    return (base * (length // len(base) + 1))[:length]


CASES: List[Tuple[int, str, str]] = [
    (1, "[MAIL-TEST-1] ASCII only", "Plain ASCII body. Point 123."),
    (2, "[郵件測試2] 繁體中文", "繁體中文測試：點檢到期提醒，這是一封測試郵件。"),
    (3, "[邮件测试3] 简体中文", "简体中文测试：点检到期提醒，这是一封测试邮件。"),
    (4, "[郵件測試4] 繁體+表格", _case4_content()),
    (5, "[郵件測試5] 繁體僅br標籤", "繁體中文測試。<br/>第二行，正文只有一個 br 標籤。"),
    (
        6,
        "[郵件測試6] 繁體無樣式表格",
        "繁體表格測試，表格只有 border 屬性。<br/>"
        "<table border='1'><tr><th>站點</th><th>狀態</th></tr>"
        "<tr><td>FQC</td><td>PASS</td></tr></table>",
    ),
    (7, "[郵件測試7] 繁體樣式表格", _case7_content()),
    (8, "[郵件測試8] 純文字長內容", _LONG_TEXT),
    (
        9,
        "[郵件測試9] 繁體無屬性表格",
        "繁體表格測試，表格無任何屬性。<br/>"
        "<table><tr><td>站點</td><td>PASS</td></tr></table>",
    ),
    (
        10,
        "[郵件測試10] 繁體帶屬性p標籤",
        "繁體測試，標籤帶屬性但不是表格。<br/>"
        "<p style='color:red'>紅色段落測試文字</p>",
    ),
    (
        11,
        "[郵件測試11] 繁體引號等號",
        "繁體測試，正文含引號等號但沒有標籤：border='1' color=red 結束。",
    ),
    (
        12,
        "[郵件測試12] 繁體trtd片段",
        "繁體測試，只有 tr/td 片段沒有 table 包裹。<br/>"
        "<tr><td>FQC</td><td>PASS</td></tr>",
    ),
    (13, "[郵件測試13] 純文字1000字", _plain_text(1000)),
    (14, "[郵件測試14] 純文字2000字", _plain_text(2000)),
    (15, "[郵件測試15] 純文字4000字", _plain_text(4000)),
    (16, "[郵件測試16] 純文字8000字", _plain_text(8000)),
    (17, "[郵件測試17] 單引號", "繁體測試：正文只有一個單引號 ' 結束。"),
    (18, "[郵件測試18] 等號", "繁體測試：正文只有等號 a=b 結束。"),
    (19, "[郵件測試19] 和號", "繁體測試：正文只有和號 a&b 結束。"),
    (20, "[郵件測試20] 雙引號", '繁體測試：正文只有一個雙引號 " 結束。'),
    (21, "[郵件測試21] 純文字3000字", _plain_text(3000)),
]


def _selected(only: Optional[str]) -> List[Tuple[int, str, str]]:
    if not only:
        return CASES
    wanted = {int(x) for x in only.split(",") if x.strip()}
    return [case for case in CASES if case[0] in wanted]


async def _send(url: str, timeout: float) -> Tuple[bool, object, str]:
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url)
    ok = resp.status_code == 200 and _is_ok_body(resp.text)
    return ok, resp.status_code, resp.text[:120]


def main() -> None:
    parser = argparse.ArgumentParser(description="邮件接口排查脚本（分用例定位收不到信的原因）")
    parser.add_argument("recipients", help="收件邮箱，如 your.name@example.com")
    parser.add_argument("--only", help="只跑指定用例，逗号分隔，如 1,3")
    parser.add_argument("--dry-run", action="store_true", help="只打印构造的请求 URL，不实际发送")
    parser.add_argument("--timeout", type=float, default=30.0, help="单次请求超时秒数，默认 30")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass

    cases = _selected(args.only)
    if not cases:
        print("--only 未匹配到任何用例")
        return

    print(f"收件人：{args.recipients}")

    if args.dry_run:
        for num, title, content in cases:
            url = build_request_url(title, content, args.recipients)
            print(f"\n[{num}] {title}")
            print(f"    URL（共 {len(url)} 字符）：{url[:300]}{'...' if len(url) > 300 else ''}")
        print("\n--dry-run 结束：未实际发送。")
        return

    results = {}

    async def run() -> None:
        for num, title, content in cases:
            url = build_request_url(title, content, args.recipients)
            try:
                ok, status, snippet = await _send(url, args.timeout)
            except Exception as e:
                ok, status, snippet = False, "-", f"{type(e).__name__}: {e}"
            results[num] = ok
            verdict = "OK" if ok else "FAIL"
            print(f"[{num}] {title}")
            print(f"     -> {verdict} | 状态码={status} | 响应={snippet}")

    asyncio.run(run())

    failed = [num for num, ok in results.items() if not ok]
    print("\n==== 判读（请对照邮箱实际收到哪几封）====")
    if failed:
        print(f"注意：用例 {failed} 接口未返回 OK（FAIL），先解决接口受理问题再谈投递。")
    print("-- 内容隔离（第一轮 1-4）--")
    print("只收到 [1]              -> 中文内容在接口服务端解码环节损坏，属编码问题")
    print("收到 [2] 没收到 [3]      -> 简体文本被丢弃/转换失败")
    print("1/2/3 都收到，[4] 没收到 -> 进入第二轮用 5/6/7/8 继续隔离")
    print("-- 表格邮件隔离（第二轮 5-8）--")
    print("[5] 没收到               -> 任何 HTML 标签都会导致不投递（接口/网关拒绝含 HTML 邮件）")
    print("[5] 到 [6] 没收到        -> table 标签是关键")
    print("[6] 到 [7] 没收到        -> style 样式属性是关键")
    print("[8] 没收到               -> 是长度问题（单行过长被丢），与 HTML 无关")
    print("5/6/7/8 全收到           -> 对比 [4] 与 [7] 的差异（单元格样式/内容长度）继续定位")
    print("-- 真凶剥离（第三轮 9-12）--")
    print("[9] 没收到               -> 裸 <table> 标签本身就是触发点")
    print("[9] 到，[6] 没收到       -> 属性/引号才是触发点，表格无辜")
    print("[10] 没收到              -> 任何带属性的标签都会触发（与表格无关）")
    print("[11] 没收到              -> 连正文里的引号/等号都触发，过滤极宽")
    print("[12] 到，[9] 没收到      -> 过滤精确针对 <table 标签")
    print("-- 长度限制（第四轮 13-16，纯文字梯度）--")
    print("收到 13/14 没收到 15/16  -> 长度限制在 2000~4000 字之间（URL 约 1.5万~3万字符）")
    print("只收到 13                -> 长度限制在 1000~2000 字之间")
    print("13-16 全收到             -> 实际限长在 8000 字以上，生产正文一般够用")
    print("有用例 FAIL 且状态码 404 -> 服务端直接拒绝超长查询串（不是静默丢弃）")
    print("-- 字符真凶（第五轮 17-20，正文各只含一个特殊字符）--")
    print("[17] 没收到              -> 单引号 ' 是真凶（服务端内部按引号拼接被破坏）")
    print("[18] 没收到              -> 等号 = 是真凶（服务端内部 key=value 解析被破坏）")
    print("[19] 没收到              -> & 也触发 -> 支持服务端解码后未再编码就二次解析")
    print("[20] 没收到              -> 双引号也触发（需找接口负责人查内部实现）")
    print("17-20 全收到             -> 与预期矛盾，把 10/11 的控制台输出发我核对")
    print("-- 长度二分（第五轮 21）--")
    print("[21] 3000字 到 / 没到    -> 限长夹到 3000~4000 / 2000~3000 字")
    print("-- 收件人格式 --")
    print("必须用全域名 @example.com；@example（文档示例）接口受理但不投递")


if __name__ == "__main__":
    main()
