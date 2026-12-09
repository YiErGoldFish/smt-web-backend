"""
分页参数处理
"""
from typing import NamedTuple
from fastapi import Query


class PaginationParams(NamedTuple):
    """
    分页参数类
    包含页码、每页数量和偏移量
    """
    page_number: int
    page_size: int
    offset: int


def get_page_params(
    page_number: int = Query(1, ge=1, description="页码,从1开始"),
    page_size: int = Query(50, ge=1, le=500, description="每页数量,最大500")
) -> PaginationParams:
    """
    分页参数依赖注入
    :param page_number: 页码
    :param page_size: 每页数量
    :return: PaginationParams实例
    """
    # 计算数据库偏移量offset
    offset = (page_number - 1) * page_size

    return PaginationParams(
        page_number=page_number,
        page_size=page_size,
        offset=offset
    )