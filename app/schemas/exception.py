from typing import Optional,Any

class BusinessException(Exception):
    """
    业务异常类
    """
    def __init__(self, code: int, message: str, data: Optional[Any] = None,status_code:int=200):
        self.code = code
        self.message = message
        self.data = data
        self.status_code = status_code
        super().__init__(self.message)

class ErrorCode:
    """
    错误码
    """
    SUCCESS = 200        # 成功
    PARAM_ERROR =400   # 参数错误
    UNAUTHORIZED =401    # 未授权
    NOT_FOUND =404       # 未找到
    SERVER_ERROR =500    # 服务器错误
    FORBIDDEN =403       # 禁止访问
    NOT_IMPLEMENTED = 501  # 接口尚未实现（RESTful 规范占位）

    # 业务错误码
    USER_NOT_EXIST = 1001  # 用户不存在
    PASSWORD_ERROR = 1002  # 密码错误
    TOKEN_ERROR = 1003     # token错误
    TOKEN_EXPIRED = 1004   # token过期
    USER_NOT_LOGIN = 1005  # 用户未登录
    USER_NOT_AUTHORIZED = 1006  # 用户未授权
    USER_NOT_PERMISSION = 1007  # 用户无权限

