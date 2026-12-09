"""
认证模块
========
实现双Token认证机制：Access Token (JWT RS256) + Refresh Token (安全随机字符串)

认证流程：
---------
1. 用户登录：
   - 验证用户名和密码
   - 生成Access Token（JWT，有效期30分钟）
   - 生成Refresh Token（随机字符串，有效期7天）
   - Refresh Token存储在数据库中，并通过HttpOnly Cookie下发

2. 访问受保护资源：
   - 客户端在请求头携带Access Token（Authorization: Bearer <token>）
   - 服务端验证JWT签名和过期时间
   - 验证通过后返回用户信息

3. Token刷新：
   - Access Token过期后，客户端使用Refresh Token请求新Token
   - 服务端验证Refresh Token（检查数据库中的记录）
   - 生成新的Access Token和Refresh Token（轮转机制）
   - 旧的Refresh Token被标记为已撤销

4. 登出：
   - 撤销Refresh Token
   - 清除Cookie

安全特性：
---------
- RS256签名：使用RSA非对称加密，私钥签名，公钥验证
- HttpOnly Cookie：防止XSS攻击窃取Refresh Token
- Token轮转：每次刷新都生成新的Refresh Token，防止Token重放攻击
- 单设备登录：可选功能，新登录会使旧设备下线

使用示例：
    # 创建Access Token
    token_data = {"sub": "user123", "username": "张三", "grant": "admin"}
    access_token = create_access_token(token_data)
    
    # 验证Access Token
    payload = decode_access_token(access_token)
    user_id = payload["sub"]
    
    # 在API中使用认证
    @router.get("/protected")
    async def protected_route(current_user: dict = Depends(get_current_user)):
        return {"user_id": current_user["sub"]}
"""

import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jose import JWTError, ExpiredSignatureError, jwt
from fastapi import Depends, HTTPException, Query, status
from fastapi.security import OAuth2PasswordBearer


class TokenExpiredException(HTTPException):
    """Token 过期异常，返回 401 状态码（前端已有拦截逻辑），但 detail 不同以便后端日志区分"""
    def __init__(self):
        super().__init__(
            status_code=401,
            detail="Token已过期",
            headers={"WWW-Authenticate": "Bearer"},
        )

from app.core.config import settings

# ==================== RSA 密钥管理 ====================

# RSA密钥文件路径配置
# 密钥文件存储在项目根目录的keys文件夹中
_KEY_DIR = Path(__file__).resolve().parent.parent.parent / "keys"
_PRIVATE_KEY_PATH = _KEY_DIR / "private.pem"
_PUBLIC_KEY_PATH = _KEY_DIR / "public.pem"


def _ensure_rsa_keys():
    """
    确保 RSA 密钥对存在，不存在则自动生成
    
    RSA密钥用于JWT的RS256签名算法：
    - 私钥（private.pem）：用于签名JWT，必须保密
    - 公钥（public.pem）：用于验证JWT，可以公开
    
    密钥生成参数：
    - public_exponent: 65537 (标准RSA公钥指数)
    - key_size: 2048 (密钥长度，足够安全)
    
    密钥格式：
    - 私钥：PKCS8格式，无加密
    - 公钥：SubjectPublicKeyInfo格式
    
    注意：
        此函数在首次使用认证功能时自动调用，
        生成的密钥文件应妥善保管，生产环境建议使用预生成的密钥。
    """
    if _PRIVATE_KEY_PATH.exists() and _PUBLIC_KEY_PATH.exists():
        return

    _KEY_DIR.mkdir(parents=True, exist_ok=True)

    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    # 写入私钥
    _PRIVATE_KEY_PATH.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )

    # 写入公钥
    public_key = private_key.public_key()
    _PUBLIC_KEY_PATH.write_bytes(
        public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )


def get_private_key() -> str:
    """
    获取RSA私钥内容
    
    返回：
        str: PEM格式的私钥字符串
        
    注意：
        私钥用于签名JWT，必须严格保密，
        不要在客户端或日志中暴露私钥内容。
    """
    _ensure_rsa_keys()
    return _PRIVATE_KEY_PATH.read_text()


def get_public_key() -> str:
    """
    获取RSA公钥内容
    
    返回：
        str: PEM格式的公钥字符串
        
    注意：
        公钥用于验证JWT，可以公开分发，
        客户端可以使用公钥验证Token的合法性。
    """
    _ensure_rsa_keys()
    return _PUBLIC_KEY_PATH.read_text()


# ==================== JWT 配置 ====================

# JWT算法和过期时间配置（算法统一从配置读取，避免代码与 .env 漂移）
ALGORITHM = settings.JWT_ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES = settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES
REFRESH_TOKEN_EXPIRE_DAYS = settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS

# OAuth2密码模式，指定Token获取的URL
# 客户端使用此URL获取Token（FastAPI自动生成的OAuth2流程）
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/user/login")

# ==================== Access Token ====================


def create_access_token(data: dict, expires_delta: timedelta = None) -> str:
    """
    创建访问令牌（JWT RS256签名）
    :param data: 载荷数据，需包含 sub（用户ID）
    :param expires_delta: 自定义过期时间
    :return: JWT字符串
    """
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "iat": int(now.timestamp()), "type": "access"})
    return jwt.encode(to_encode, get_private_key(), algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    """
    解码并验证访问令牌
    :param token: JWT字符串
    :return: 载荷字典
    :raises HTTPException: 令牌无效或过期
    """
    from app.schemas.exception import ErrorCode

    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效的认证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(token, get_public_key(), algorithms=[ALGORITHM])
        if payload.get("type") != "access":
            raise credentials_exception
        # 防御性校验：缺少 exp 声明的 Token 一律拒绝，避免永不过期
        exp = payload.get("exp")
        if exp is None or datetime.fromtimestamp(exp, tz=timezone.utc) < datetime.now(timezone.utc):
            raise TokenExpiredException()
        return payload
    except ExpiredSignatureError:
        raise TokenExpiredException()
    except JWTError:
        raise credentials_exception


# ==================== Refresh Token ====================


def create_refresh_token_string() -> str:
    """
    生成刷新令牌（安全随机字符串，64字节 = 128十六进制字符）
    """
    return secrets.token_hex(64)


# ==================== 当前用户依赖 ====================


async def get_current_user(token: str = Depends(oauth2_scheme)) -> dict:
    """
    从请求中提取并验证当前用户信息
    :return: 用户载荷字典，包含 sub, username, grant 等
    """
    payload = decode_access_token(token)
    return payload


async def get_current_user_from_query(token: str = Query(..., description="Access Token（用于 <a> 标签下载等无法设置 Authorization Header 的场景）")) -> dict:
    """
    从 query 参数 token 提取并验证当前用户信息

    适用场景：浏览器原生下载（<a href="/api/.../download?token=xxx">）无法设置
    Authorization Header，改用 query 参数携带 Access Token。复用 decode_access_token
    校验逻辑，与 Header 方式同等安全（Access Token 本身 30 分钟过期）。
    :return: 用户载荷字典，包含 sub, username, grant 等
    """
    payload = decode_access_token(token)
    return payload
