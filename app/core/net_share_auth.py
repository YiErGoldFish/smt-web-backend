"""
网盘共享自动认证（Windows SMB）
================
后端以 UNC 路径直接访问共享（app/routers/file_api.py 的 /api/v1/files）。
当运行账号对共享没有权限时，Path.is_file()/FileResponse 会抛 PermissionError
（WinError 5 Access is denied），文件接口整体 500。

本模块在应用启动阶段做一次「探测 → 清理旧凭据 → 写入凭据 → 复验」：
1. os.stat 探测共享根目录，成功说明凭据已就绪（含上次启动写入的），直接返回
2. 失败则清掉可能残留的旧 SMB 会话与旧凭据（net use /delete、cmdkey /delete），
   否则 Windows 会继续复用失败的会话而不采用新凭据
3. 用 .env 中的账号执行 cmdkey /add 写入 Windows 凭据管理器
4. 复验探测并把结果写日志；认证失败不阻断启动，仅告警
   （此时文件接口仍会 500，但应用其余功能不受影响）

说明：
- cmdkey 的凭据与运行本进程的 Windows 账号绑定（写入该账号的凭据管理器），
  而后端进程的 SMB 访问使用的正是同一账号身份，因此无需手工 net use
- 密码会短暂出现在子进程命令行中（内网单机场景可接受）；
  账号建议使用只读最小权限的专用账号，不要用个人/管理员账号
- 共享名留空时无法探测（裸主机名不可 stat），此时只写凭据不验证
- 全程为阻塞调用，调用方（main.py 启动事件）需放线程池执行
"""
import os
import subprocess

from loguru import logger

from app.core.config import settings

_CMD_TIMEOUT_SECONDS = 30


def _probe(unc_root: str) -> bool:
    try:
        os.stat(unc_root)
        return True
    except OSError as e:
        logger.debug(f"共享探测失败 {unc_root}: {e}")
        return False


def _run(cmd: list[str]) -> None:
    """执行 Windows 凭据命令；失败仅记录不抛出（清理类命令失败可忽略）"""
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=_CMD_TIMEOUT_SECONDS
        )
        if proc.returncode != 0:
            logger.warning(
                f"网盘认证命令执行失败（忽略）: {cmd[0]} {cmd[1]} "
                f"rc={proc.returncode} {proc.stderr.strip()}"
            )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning(f"网盘认证命令执行异常（忽略）: {e}")


def ensure_net_share_auth() -> bool:
    """探测并按需写入共享凭据；返回最终探测是否通过（无共享名可探测时恒为 False）"""
    host = settings.NET_SHARE_HOST.strip()
    share = settings.NET_SHARE_SHARE.strip()
    user = settings.NET_SHARE_USER.strip()
    password = settings.NET_SHARE_PASSWORD
    domain = settings.NET_SHARE_DOMAIN.strip()
    if not host or not user or not password:
        logger.warning("NET_SHARE_ENABLED=true 但 NET_SHARE_HOST/USER/PASSWORD 配置不完整，跳过网盘自动认证")
        return False

    unc_root = f"\\\\{host}\\{share}" if share else ""
    if unc_root and _probe(unc_root):
        logger.info(f"网盘共享凭据已可用: {unc_root}")
        return True

    account = f"{domain}\\{user}" if domain else user
    if unc_root:
        _run(["net", "use", unc_root, "/delete", "/y"])
    _run(["cmdkey", f"/delete:{host}"])
    _run(["cmdkey", f"/add:{host}", f"/user:{account}", f"/pass:{password}"])

    if not unc_root:
        logger.info(f"已写入主机凭据（未配置共享名，跳过探测）: {host} (账号 {account})")
        return False

    ok = _probe(unc_root)
    if ok:
        logger.info(f"网盘共享自动认证成功: {unc_root} (账号 {account})")
    else:
        logger.error(
            f"网盘共享自动认证后仍无法访问: {unc_root} (账号 {account})，"
            f"请检查账号/密码是否有效及共享 ACL 是否授权该账号"
        )
    return ok
