"""
模块权限矩阵
============
把 ICT_ADDUSER 上的各个 *GRANT 列统一成"0~N 档"的模块权限。

档位含义（各模块上限不同）：
- 0 不可访问
- 1 只读：能看列表/详情/统计
- 2 操作：新增、编辑、执行、上传
- 3 管理：删除、审核、维护配置
- 4 全局：跨课别查看、删除他人数据

约定：
- USERGRANT='admin' 隐含每个模块的最高档，与具体列值无关；
- USERGRANT='disabled' 一律按 0 档处理（登录本身已被拦下）；
- 列值为 NULL 时使用模块默认档（default_level），不当作"最高档"。

FTRECIPEGRANT（FT 配方）不在本矩阵内：该列被其他线上软件共用，本系统既不读也不写。
RACKCLEANGRANT（料架清理）暂不纳入权限体系，列即使已建好也不被读取。
"""

from dataclasses import dataclass
from typing import Mapping, Optional

# USERGRANT 全站只有"管理员"这一个有效身份值，其余取值一律按非管理员处理
ADMIN_GRANT_VALUE = "admin"
# 停用信号也放在 USERGRANT（该表不加新列的取舍）：这是"状态"不是"角色"，
# 判定必须走 is_disabled_grant()，任何按 grant 做字符串比较的新代码都要先排除它
DISABLED_GRANT_VALUE = "disabled"


def is_admin_grant(raw: Optional[str]) -> bool:
    """
    USERGRANT 判定口径的唯一入口：只有 'admin' 算管理员。
    库里有历史遗留值（如 'ICT'、'PE'），一律按非管理员处理，
    不能让它们漏进 ProfileResponse 那种只接受 admin/user 的字段（会直接 500）。
    """
    return (raw or "").strip() == ADMIN_GRANT_VALUE


def is_disabled_grant(raw: Optional[str]) -> bool:
    """账户是否被停用。停用不是角色，只是复用了 USERGRANT 这一列来存状态"""
    return (raw or "").strip() == DISABLED_GRANT_VALUE


@dataclass(frozen=True)
class ModuleDef:
    """一个可授权模块：数据库列、展示名、档位上限与各档业务含义"""

    code: str                    # 前后端统一的模块标识（也是 API 字段名）
    column: str                  # ICT_ADDUSER 上的列名
    name: str                    # 中文名
    max_level: int               # 最高档
    level_labels: tuple[str, ...]  # 下标即档位，长度必须等于 max_level + 1
    default_level: int = 0       # 列值为 NULL 时按此档处理

    def label(self, level: int) -> str:
        if 0 <= level < len(self.level_labels):
            return self.level_labels[level]
        return f"{level} 档"


MODULES: tuple[ModuleDef, ...] = (
    ModuleDef(
        "production", "PRODUCTIONGRANT", "生产数据管理", 2,
        ("不可访问", "查看卡片与图表", "维护目标值"), 1,
    ),
    ModuleDef(
        "inquire", "INQUIREGRANT", "一键查询", 2,
        ("不可访问", "查询与预览附件", "批量下载"), 1,
    ),
    ModuleDef(
        "sample", "SAMPLEGRANT", "点检维护", 4,
        ("不可访问", "查看本课记录", "登记、修改、导入", "删除", "跨课别查看"), 0,
    ),
    ModuleDef(
        "ict", "ICTADDGRANT", "ICT 数据维护", 3,
        ("不可访问", "查询与导出", "上传标准", "删除标准"), 0,
    ),
    ModuleDef(
        "check", "CHECKGRANT", "开班点检", 3,
        ("不可访问", "只读", "执行点检", "维护配置"), 0,
    ),
    ModuleDef(
        "rack", "RACKGRANT", "料塔数据管理", 2,
        ("不可访问", "只读", "维护数据"), 0,
    ),
    ModuleDef(
        "glass", "GLASSGRANT", "玻璃出入库", 4,
        ("不可访问", "查看", "登记与流转", "审核与报废", "删除记录"), 0,
    ),
    ModuleDef(
        "knowledge", "KNOWLEDGEGRANT", "工程知识仓库", 3,
        ("不可访问", "查看与下载", "上传文件", "删除他人文件"), 1,
    ),
    ModuleDef(
        "appstore", "APPSTOREGRANT", "内部应用商店", 3,
        ("不可访问", "查看与下载", "上传与发版", "删除他人应用"), 1,
    ),
)

MODULE_BY_CODE: dict[str, ModuleDef] = {m.code: m for m in MODULES}
MODULE_CODES: tuple[str, ...] = tuple(m.code for m in MODULES)


def module_max(code: str) -> int:
    """模块档位上限；未知模块直接抛错，避免写错 code 后悄悄放行"""
    return MODULE_BY_CODE[code].max_level


def levels_from_values(
    values: Mapping[str, Optional[int]],
    *,
    is_admin: bool,
    disabled: bool,
) -> dict[str, int]:
    """
    由各列原始值算出有效档位。
    admin/disabled 的判定由调用方传入，保证全站只有一种 USERGRANT 口径。
    """
    levels: dict[str, int] = {}
    for module in MODULES:
        if is_admin:
            levels[module.code] = module.max_level
        elif disabled:
            levels[module.code] = 0
        else:
            raw = values.get(module.code)
            if raw is None:
                levels[module.code] = module.default_level
            else:
                levels[module.code] = max(0, min(int(raw), module.max_level))
    return levels


# 启动期自检：标签数量与档位上限对不上会导致页面选项与后端拒绝口径不一致
for _module in MODULES:
    assert len(_module.level_labels) == _module.max_level + 1, _module.code
    assert 0 <= _module.default_level <= _module.max_level, _module.code
