"""
全局返回格式
"""
from pydantic import BaseModel
from typing import Generic,TypeVar,Optional,Any

T = TypeVar('T')

class ApiResponse(BaseModel,Generic[T]):
    """
    标准返回格式
    """
    code: int                     # 状态码
    message: str                  # 提示信息
    data: Optional[T] = None      # 返回数据

def success(data:T = None,message:str = "请求成功") -> ApiResponse[T]:
    """
    成功返回
    """
    return ApiResponse(code=200,message=message,data=data)

def fail(code:int,message:str) -> ApiResponse[T]:
    """
    失败返回
    """
    return ApiResponse(code=code,message=message,data=None)

class ErrorResponse(BaseModel):
    """
    错误返回
    """
    code: int                     # 状态码
    message: str                  # 提示信息
    data: Optional[Any] = None      # 返回数据

