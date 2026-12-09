# RESTful 接口规范（SMT_WEB）

> 旧 Flask 项目 61 个接口 → 新 FastAPI 项目 52 个（合并/删除 12 个，新增 3 个资源端点）。
> 第一批与第二批均已实现；仅剩生产数据三端点（cards/output/downtime）因数据表未迁移保持 501 占位。
> 全部接口文档由 FastAPI 自动生成：启动后访问 `/docs`。前端对接细节见 `docs/API接口文档.md`。

---

## 一、通用约定

### 1.1 URL 设计原则
1. **版本前缀**：所有接口统一挂 `/api/v1`，破坏性变更时启用 `/api/v2` 并行过渡。
2. **资源用复数名词**：`/samples`、`/glasses`、`/inquiries`；URL 中不出现动词（`getlist`、`delete`、`update` 这类命名全部废除），操作语义交给 HTTP 动词。
3. **子资源表达从属关系**：`DELETE /users/{userId}/tokens`（撤销某用户的令牌）。
4. **无法建模为资源的动作**：收敛到最少，用 `POST /资源/动作名` 表达（如 `POST /files/batch-download`）。

### 1.2 HTTP 动词语义
| 动词 | 语义 | 幂等 |
|---|---|---|
| GET | 读取资源（列表/单条） | 是 |
| POST | 创建资源 / 不可幂等的动作 | 否 |
| PATCH | 部分更新（只改传入字段） | 否 |
| PUT | 整体替换 | 是 |
| DELETE | 删除 | 是 |

旧项目中所有"GET 删除 / GET 更新 / GET 业务动作"（`/line/sample/delete`、`/tower/glass/apply` 等）一律归位到正确动词。**GET 必须无副作用**——它可能被浏览器预取、被缓存、被爬虫重复访问。

### 1.3 响应信封（保留）
所有接口统一返回 `ApiResponse` 信封，错误由全局异常处理器产出：

```json
{ "code": 200, "message": "请求成功", "data": ... }
```

- 成功：HTTP 200 + `code=200`
- 业务失败：抛 `BusinessException`，HTTP 状态码有语义（401/403/404/501…），`code` 为细分业务码
- 未实现接口：HTTP 501 + `code=501`（仅限数据表未迁移的端点：生产 cards/output/downtime）
- 列表响应统一结构：`data = { "total": 总数, "items": [...] }`
- 分页参数统一：`page_number`（从 1 起）、`page_size`（默认 50，上限 500）

### 1.4 认证约定
- Access Token：`Authorization: Bearer <token>`
- Refresh Token：HttpOnly Cookie，`path=/api/v1/auth/refresh`
- 旧项目 GET `/common/login`（Query 传密码）永久废除，密码只允许出现在 POST body

---

## 二、第一批：已实现接口

### 2.1 认证资源（/api/v1/auth）
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| POST `/api/v1/auth/login` | POST `/api/user/login` | 登录，返回 token + HttpOnly Cookie |
| POST `/api/v1/auth/refresh` | POST `/api/user/refresh` | 刷新（双 Token 轮转） |
| POST `/api/v1/auth/logout` | POST `/api/user/logout` | 登出，撤销令牌并清 Cookie |

### 2.2 用户资源（/api/v1/users）
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/users/me` | GET `/api/user/me` | 当前登录用户信息 |
| DELETE `/api/v1/users/{userId}/tokens` | POST `/api/user/revoke-all` | 管理员撤销用户全部令牌；无权限返回 403 |

### 2.3 一键查询资源（/api/v1/inquiries）
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/inquiries` | GET `/line/inquire/query` + GET `/line/inquire/querynoid` | **二合一**：`id` / `btime` / `etime` / `station` / `type` 全部作为查询参数，附分页 |
| GET `/api/v1/inquiries/{id}` | （query 的按 ID 场景） | 单条查询，不存在返回 404 |
| GET `/api/v1/inquiries/filters` | GET `/line/inquire/sitekind` + GET `/line/inquire/typekind` | **二合一**：一次返回 `{file_types, site_types}` |

### 2.4 文件资源（/api/v1/files）
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/files?path=&download=` | GET `/line/inquire/file` | 单文件访问/下载（MIME 自动检测） |
| POST `/api/v1/files/batch-download` | POST `/line/inquire/batch-download` | body：`{"paths": ["\\\\server\\..."]}`，返回 ZIP |
| GET `/api/v1/files/markdown/{name}` | GET `/common/file/get_markdown/<filename>` | Markdown 内容读取（防路径穿越校验） |

### 2.5 点检资源（/api/v1/samples）
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/samples?section=` | GET `/line/sample/table` | section 缺省时取当前登录用户课别 |
| GET `/api/v1/samples/{id}` | GET `/line/sample/detail` | 单条详情 |
| POST `/api/v1/samples` | POST `/line/sample/append` | body：`SampleCreate`（section/adder 缺省自动补全） |
| PATCH `/api/v1/samples/{id}` | **GET** `/line/sample/update` | 动词归位；只更新传入字段 |
| DELETE `/api/v1/samples/{id}` | **GET** `/line/sample/delete` | 动词归位；不存在返回 404 |
| POST `/api/v1/samples/import` | POST `/line/sample/excelup` | multipart：file/user/section，按模板列解析入库 |
| GET `/api/v1/samples/export?section=` | GET `/line/sample/downloaddata` | 导出 Excel 文件流 |
| GET `/api/v1/samples/template` | GET `/line/sample/excel` | 下载导入模板 |
| GET `/api/v1/samples/expiring?type=&section=&days=` | —（新增） | 到期提醒：type=all/section/warning 三视图，阈值取 max(WARNINGTIME, days) |

### 2.6 玻璃资源（/api/v1/glasses）— 数据表 GLASS_STORAGE_DATA（出入库状态机见 API 文档 7.0）
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/glasses?type=` | GET `/tower/glass/getlist` | 列表 + 分页 |
| POST `/api/v1/glasses` | POST `/tower/glass/write` | 登记，body：`GlassCreate` |
| GET `/api/v1/glasses/{codeId}` | — | 单条详情（新增） |
| PATCH `/api/v1/glasses/{codeId}` | GET `apply`/`scrap`/`pass`/`in`/`out` 五个接口 | **五合一**状态流转，body：`{"action": "apply\|scrap\|approve\|reject\|check_in\|check_out", "user_id": ..., "choice": ...}` |
| DELETE `/api/v1/glasses/{codeId}` | **GET** `/tower/glass/delete` | 动词归位 |
| GET `/api/v1/glasses/statistics` | — | 新增：各状态玻璃数量统计（按状态汇总） |
| GET `/api/v1/glasses/warehouses` | GET `/tower/glass/gethouse` | 仓库信息（按储位汇总） |
| GET `/api/v1/glasses/template` | GET `/tower/glass/excel` | 导入模板 |
| POST `/api/v1/glasses/import` | POST `/tower/glass/upload` | Excel 批量登记 |

---

## 三、第二批：已实现接口

### 3.1 生产分析资源（/api/v1/production）— 旧 7 → 新 5
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/production/cards?line=&shift=&date=` | GET `/line/zdxdata/carddata` | 自动线卡片数据（⚠️ 501，待 MES 表迁移） |
| GET `/api/v1/production/output?line=&station=&shift=&date=` | GET `/line/details/zdh/graphdata` | 产量图表数据（⚠️ 501，待 MES 表迁移） |
| GET `/api/v1/production/downtime?line=&station=&shift=&date=` | GET `/line/details/zdh/errordata` | 宕机/错误信息（⚠️ 501，待 MES 表迁移） |
| GET `/api/v1/production/targets?line_type=zdh\|sdx` | GET `zdhtarget/get` + `sdxtarget/get` | **二合一**：line_type 参数区分线体类型 |
| PUT `/api/v1/production/targets` | POST `zdhtarget/set` + `sdxtarget/set` | **二合一**：body 的 rows 整体替换数据区 |

实现说明：`production_api.py` + `production_service.py`（原 product_api.py 空壳已删除）；targets 数据源沿用旧项目的 `static/TargetSetting_{ZDH|SDX}.xlsx`。

### 3.2 ICT 资源（/api/v1/ict）— 旧 5 → 新 5
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/ict/standards?model=&station=` | GET `/line/ict/search` | ICT 标准信息查询 |
| GET `/api/v1/ict/standards/export?model=&station=` | GET `/line/ict/download` | 导出 Excel |
| POST `/api/v1/ict/standards` | POST `/line/ict/upload` | multipart：file/user/cover/model/station |
| GET `/api/v1/ict/models` | GET `/line/ict/modellist` | 现存机种列表 |
| DELETE `/api/v1/ict/standards/{model}/{station}` | **GET** `/line/ict/delete` | 动词归位；机种+站点复合定位 |

实现说明：数据源沿用旧项目 `static/newdata.xlsx`（MODEL/STATION 为定位列），见 `ict_api.py` + `ict_service.py`。

### 3.3 知识库资源（/api/v1/knowledge）— 旧 10 → 新 7
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/knowledge/files?type=&page_number=&page_size=` | GET `/tower/knowledge/getlist` | 文件列表；type 为查看视角：all=全部/section=本课/personal=个人上传 |
| POST `/api/v1/knowledge/files` | POST `/tower/knowledge/upload` | 整体上传（multipart） |
| POST `/api/v1/knowledge/files/chunks` | POST `/tower/knowledge/upload/chunk` | 分片上传：multipart + fileId/chunkIndex/totalChunks |
| POST `/api/v1/knowledge/files/{fileId}/complete` | POST `/tower/knowledge/merge` | 合并分片并入库 |
| GET `/api/v1/knowledge/usage?user=` | GET `/tower/knowledge/getuserinformation` | 个人使用信息 |
| GET `/api/v1/knowledge/files/{fileId}/content` | GET `/tower/knowledge/open` | 文件流下载；用 fileId 定位，替代 filename+filetype 组合 |
| DELETE `/api/v1/knowledge/files/{fileId}` | **GET** `/tower/knowledge/delete` | 动词归位 |

**删除项**：旧项目 `create` / `update` / `getcontent` 三个占位接口（函数体为 pass）不再迁移；内容获取由 `/content` 端点覆盖。

实现说明：元数据读写 SQL Server 表 `Knowledge_Information`（与旧系统共用，fileId 即表主键 ID），文件实体存本地 `{KNOWLEDGE_STORAGE_DIR}/files/{ID}`（根目录由 .env 配置，默认 `storage/knowledge`，分片暂存 `temp/`），见 `knowledge_api.py` + `knowledge_service.py`。全部端点挂登录鉴权，上传人取自 Token，删除限上传人本人或管理员。

### 3.4 日常点检资源 — 旧 11 → 新 10
APP 端与管理端共用同一套 items 资源，**用权限依赖区分角色，不再用 `/admin` 路径分叉**（管理写操作挂 `require_admin` 依赖，非管理员 403）：

| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/inspections` | GET `/line/pointcheck/getlist` | Web 端点检列表 |
| GET `/api/v1/inspection-items` | GET `/api/inspection/items` + GET `/api/inspection/admin/items` | **二合一**：所有检查项（含步骤、total） |
| GET `/api/v1/inspection-items/{itemId}/steps` | GET `/api/inspection/items/<id>/steps` | 检查项步骤 |
| POST `/api/v1/inspection-records` | POST `/api/inspection/submit` | 提交点检结果，body：`{item_id, employee_id, results:[{step_id,...}]}`（snake_case） |
| POST `/api/v1/inspection-items` | POST `/api/inspection/admin/item` | 创建检查项（管理员权限依赖） |
| PUT `/api/v1/inspection-items/{itemId}` | PUT `/api/inspection/admin/item/<id>` | 更新检查项（含 status 启停） |
| DELETE `/api/v1/inspection-items/{itemId}` | DELETE `/api/inspection/admin/item/<id>` | 删除检查项及关联步骤 |
| POST `/api/v1/inspection-items/{itemId}/steps` | POST `/api/inspection/admin/item/<id>/step` | 添加步骤 |
| PUT `/api/v1/inspection-steps/{stepId}` | PUT `/api/inspection/admin/step/<id>` | 更新步骤 |
| DELETE `/api/v1/inspection-steps/{stepId}` | DELETE `/api/inspection/admin/step/<id>` | 删除步骤 |

旧响应"风格 B"（`code=0/-1`）随重构废弃，APP 端统一对接新信封。

实现说明：数据落盘 `storage/inspection/data.json`（items 含 steps + records），待数据库表建立后可平滑迁移，见 `inspection_api.py` + `inspection_service.py`。

### 3.5 公共内容
| 新接口 | 旧接口 | 说明 |
|---|---|---|
| GET `/api/v1/files/markdown/{name}` | GET `/common/file/get_markdown/<filename>` | Markdown 内容读取，归入 files 资源 |

---

## 四、收敛统计

| 模块 | 旧数量 | 新数量 | 主要合并/删除 |
|---|---|---|---|
| 认证与用户 | 2 + 5 | 5 | GET login 废除；revoke-all 子资源化 |
| 一键查询 | 6 | 4 | query/querynoid 合并；sitekind/typekind 合并 |
| 点检 Sample | 8 | 9 | GET 更新/删除动词归位；新增到期提醒 |
| 玻璃 | 11 | 8 | 五个业务动词合并为 PATCH 状态流转 |
| 生产分析 | 7 | 5 | zdh/sdx 目标值 get/set 四合二 |
| ICT | 5 | 5 | 删除动词归位 |
| 知识库 | 10 | 7 | 删除 3 个占位接口；open 改为 fileId 定位 |
| 日常点检 | 11 | 10 | APP/管理端 items 合并，权限靠依赖区分 |
| **合计** | **61** | **约 52（含新增单条详情）** | — |

---

## 五、实现指引（剩余 501 端点与后续模块）

两批模块已按下述模式落地，剩余 501 端点（生产 cards/output/downtime、玻璃整组）在数据表迁移后按同样四件套填充：

1. `app/models/<name>_db.py` —— SQLModel 表模型（从旧项目表结构迁移）
2. `app/schemas/<name>.py` —— 请求/响应 Schema（面向 API 使用者的小写字段名）
3. `app/services/<name>_service.py` —— 业务逻辑 + Schema 字段到数据库列的映射（唯一碰数据库的层）
4. `app/routers/<name>_api.py` —— 资源路由，prefix `/api/v1/<resources>`，只做接参 → 调 service → `return success(...)`

第二批新增的公共基建（后续模块直接复用）：
- `app/core/storage.py` —— 静态资源与本地存储路径常量（static/ 与 storage/）
- `app/core/excel.py` —— openpyxl 读写助手（read_sheet/build_workbook_bytes/write_sheet）
- `app/dependencies/auth.py` 的 `require_admin` —— 管理员权限依赖

检查清单（与 `docs/FastAPI架构教学.md` 第 10 节一致）：
- 路由层不出现 SQL；Schema 不进 `Depends()`；async 调用全部 await
- 错误抛 `BusinessException` + 语义化状态码；列表返回 `{total, items}`
- 未实现的端点用 501 占位而不是不注册（契约先行，前端可提前联调错误处理）
