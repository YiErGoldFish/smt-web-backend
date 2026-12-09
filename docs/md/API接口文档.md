# Smart_Web 前端接口文档（API v1）

> 基于 FastAPI 项目 `app/` 当前代码整理，供前端项目对接参考。
> 设计背景与新旧接口映射见 `docs/RESTful接口规范.md`；架构说明见 `docs/FastAPI架构教学.md`。
>
> - **Base URL**：`http://{host}:8000`（开发环境见 `.env` 的 `SERVER_HOST/SERVER_PORT`）
> - **版本前缀**：所有接口统一挂在 `/api/v1` 下
> - **在线文档**：启动后访问 `/docs`（Swagger UI）或 `/redoc`；在线文档仅反映已注册接口，不包含本文的待实现设计稿
> - **接口状态**：各节分别标明现有接口与设计稿；新版开班点检 `/api/v1/check` 见 11.4～11.13，尚未实现，不计入已注册端点

---

## 一、通用约定

### 1.1 响应信封（所有接口统一）

```json
{
  "code": 200,
  "message": "请求成功",
  "data": ...
}
```

- 成功：HTTP `200` + `code=200`
- 失败：HTTP 状态码带语义（401/403/404/501/500…）+ `code` 为细分业务码，`message` 可直接展示给用户
- **前端建议**：拦截器先按 HTTP 状态码分流，再读 `code` 做细分支；不要只判断 `code`
- **例外**：文件下载类端点（Excel/ZIP/单文件）成功时直接返回文件流，不带信封；失败仍为信封 JSON

### 1.2 错误码表

| HTTP | code | 含义 | 前端处理建议 |
|---|---|---|---|
| 200 | 200 | 成功 | — |
| 400 | 400 | 参数错误（含 Pydantic 校验失败、非法文件名、Excel 解析失败） | 表单回显 `message` |
| 401 | 1003/1004/1005 | 未登录 / token 错误或过期 | 尝试 `/auth/refresh`，失败则跳登录页 |
| 401 | 1007 | 账户已停用（登录与刷新均此码，见 3.8） | 直接显示 `message`，不要提示"密码错误" |
| 403 | 1007 | 无权限（如非管理员调用管理端点） | 提示无权限 |
| 404 | 404 | 资源不存在（记录/文件/配置表） | 提示"记录不存在" |
| 429 | — | 触发登录/刷新限流 | 提示操作过于频繁 |
| 501 | 501 | 数据层未迁移（生产数据三端点） | 按"功能开发中"处理 |
| 500 | 500 | 服务器内部错误 | 通用错误提示 |

### 1.3 认证方式

- **Access Token**：登录后放入请求头 `Authorization: Bearer <token>`
- **Refresh Token**：HttpOnly Cookie（名为 `refresh_token`，仅 `/api/v1/auth/refresh` 路径可见），前端无需也无法手动存取，浏览器自动携带
- 登录/刷新端点需开启凭证跨域：axios 需设置 `withCredentials: true`（仅认证相关请求即可）
- 各端点认证以资源章节为准：旧 inspection 管理端点需管理员 token；新版 check 端点按 `ICT_ADDUSER.CHECKGRANT` 梯度鉴权，查看/执行/维护三档见 11.5，安卓认证见 11.4，不能沿用旧点检免登录行为
- **模块权限**：除认证与管理员专属端点外，业务端点按"模块 + 档位"鉴权（模块矩阵见 3.9）。档位是 0~N 的整数，`0` 表示无权限，数字越大能力越强；管理员自动视为各模块最高档，停用账户一律按 0 处理。前端应以 `GET /api/v1/users/me` 返回的 `permissions` 为准渲染入口，不要自行硬编码
- **灰度开关**：后端 `.env` 的 `PERMISSION_ENFORCE` 为 `shadow`（默认，越权只记警告日志、仍放行）或 `on`（真正拦截，越权返回 403 `code=1007`）。当前值通过 3.1 的 `permission_enforce` 下发给前端

### 1.4 分页约定

列表接口统一使用查询参数：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `page_number` | int | 1 | 页码，从 1 开始 |
| `page_size` | int | 50 | 每页数量，上限 500 |

分页列表响应统一结构：`data = { "total": 总数, "items": [...] }`

### 1.5 CORS

跨域已在后端开启（`.env` 的 `CORS_ORIGINS` 控制；`*` 时允许全部来源）。
⚠️ 注意：`CORS_ORIGINS=*` 时浏览器不允许携带 Cookie，生产环境请配置具体前端域名。

---

## 二、认证资源（/api/v1/auth）

### 2.1 登录

- **POST** `/api/v1/auth/login`
- Body（JSON）：

```json
{ "useraccount": "工号", "password": "密码" }
```

- 成功响应：

```json
{
  "code": 200,
  "message": "登录成功",
  "data": {
    "token": "eyJhbGciOi...",
    "user": { "...": "用户信息（user_id/username/grant/section 等）" }
  }
}
```

- 同时通过 `Set-Cookie` 下发 `refresh_token`（HttpOnly，有效期 7 天）
- 失败：401（`code=1001` 用户不存在 / `code=1002` 密码错误 / `code=1007` 账户已停用）；限流触发时 429
- 停用判定在密码校验**之前**：已停用账户即使密码输对也返回 `该账户已停用，请联系管理员`，不会误导成"密码错误"
- 旧项目 GET 方式登录已废除，密码只允许走 POST body

### 2.2 刷新令牌

- **POST** `/api/v1/auth/refresh`
- 无 Body；Refresh Token 由 Cookie 自动携带（必须 `withCredentials`）
- 成功：返回新的 `token`，同时**轮转**刷新新的 `refresh_token` Cookie
- 失败：401（Cookie 缺失或令牌无效）→ 前端跳转登录页
- 账户被停用后本接口一律 401（`code=1007`）：刷新是"长期在线"的唯一通道，堵住它，对方只剩手里那张 Access Token
- 典型用法：请求拦截器遇到 401 时调用本接口重放原请求

### 2.3 登出

- **POST** `/api/v1/auth/logout`
- 无 Body；服务端撤销 Refresh Token 并清除 Cookie
- 成功：`{ "code": 200, "message": "已退出登录", "data": null }`

### 2.4 修改密码（登录页，免登录）

- **POST** `/api/v1/auth/change-password`
- Body（JSON）：

```json
{ "useraccount": "工号", "old_password": "原密码", "new_password": "新密码" }
```

- 校验规则与 3.5 一致：新密码非空白、长度 ≤ 20、不得与原密码相同
- 成功：`{ "code": 200, "message": "密码已修改，请使用新密码登录", "data": null }`，同时撤销该用户全部刷新令牌（所有设备需重新登录）
- 失败：400 —— `code=1002` 工号或原密码不正确 / `code=1007` 账户已停用 / 其他 400 为新密码为空、超长或与原密码相同
- 工号不存在与原密码错误统一提示"工号或原密码不正确"，防止账号枚举；**不返回 401**，避免前端把 401 当成令牌过期去刷新重放
- 限流：同一 IP 60 秒内最多 5 次

### 2.5 申请账号（登录页，免登录）

- **POST** `/api/v1/auth/account-apply`
- 用途：系统为申请制，未开通账号的人从登录页提交申请，无需登录
- Body（JSON）：

```json
{ "user_id": "E12345", "username": "张伟", "section": "ME", "reason": "新入职，需要查询产线数据" }
```

- 校验：工号非空、≤ 8 位、不含空格；姓名非空、≤ 20 位；科别 ≤ 8 位；申请理由 ≤ 200 位
- 工号已存在 → 400（`工号 xxx 已有账户，请直接登录（初始密码为工号）或联系管理员重置密码`）
- 行为：给每位管理员（`USERGRANT=admin`）各发一条站内消息，`MSG_TYPE=account_apply`、`REF_ID=申请人工号`，内容包含申请人、科别、申请理由与提交时间；管理员在消息中心「账号申请」Tab 查看后，到权限分配页建号（见 3.6，初始密码=工号）
- 成功：`{ "code": 200, "message": "申请已提交，已通知 N 位管理员", "data": null }`
- 失败：400（参数不合法 / 工号已存在）、500（系统暂无管理员）
- 限流：同一 IP 10 分钟内最多 3 次

---

## 三、用户资源（/api/v1/users）

### 3.1 当前登录用户信息（个人中心）

- **GET** `/api/v1/users/me`
- Header：`Authorization: Bearer <token>`
- 响应：

```json
{
  "code": 200,
  "message": "请求成功",
  "data": {
    "user_id": "工号",
    "username": "姓名",
    "section": "课别",
    "grant": "admin",
    "permissions": {
      "production": 1,
      "inquire": 1,
      "sample": 2,
      "ict": 2,
      "check": 3,
      "rack": 1,
      "glass": 2,
      "knowledge": 2,
      "appstore": 2
    },
    "permission_enforce": true,
    "login_time": "2026-08-19 09:00:00",
    "token_expire": "2026-08-19 11:00:00"
  }
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `user_id` | string | 工号 |
| `username` | string | 姓名 |
| `section` | string | 课别 |
| `grant` | string | 角色：`admin` 为管理员，普通用户为 `user` |
| `permissions` | object | 各模块**有效档位**（已叠加管理员/停用/NULL 默认值规则，见 3.9） |
| `permissions.production` | number | 生产数据管理 0~2 |
| `permissions.inquire` | number | 一键查询（含附件批量下载） 0~2 |
| `permissions.sample` | number | 点检维护 0~4 |
| `permissions.ict` | number | ICT 数据维护 0~3 |
| `permissions.check` | number | 开班点检 0~3 |
| `permissions.rack` | number | 料塔数据管理 0~2 |
| `permissions.glass` | number | 玻璃出入库 0~4 |
| `permissions.knowledge` | number | 工程知识仓库 0~3 |
| `permissions.appstore` | number | 内部应用商店 0~3 |
| `permission_enforce` | bool | 后端是否已开启强制拦截（对应 `PERMISSION_ENFORCE=on`）；`false` 时后端仍在灰度放行 |
| `login_time` | string | 本次登录时间 |
| `token_expire` | string | Access Token 过期时间 |

- 不存在返回 401（Token 无效或过期）

### 3.2 撤销用户全部令牌（管理员）

- **DELETE** `/api/v1/users/{userId}/tokens`
- 路径参数：`userId`（目标用户工号）
- 非管理员调用返回 403（`code=1007`）

### 3.3 用户权限列表（管理员）

- **GET** `/api/v1/users`
- Query：`page_number`（默认 1）、`page_size`（默认 50，最大 500）、`keyword`（工号或姓名模糊）、`section`（科别精确）
- 仅管理员，非管理员返回 403（`code=1007`）
- 响应 `data`：

```json
{
  "total": 3,
  "page_number": 1,
  "page_size": 50,
  "items": [
    {
      "user_id": "A0000001",
      "username": "姓名",
      "section": "课别",
      "admin": true,
      "disabled": false,
      "production": 1,
      "inquire": 1,
      "sample": 2,
      "ict": 2,
      "check": 3,
      "rack": 1,
      "glass": 2,
      "knowledge": 2,
      "appstore": 2
    }
  ]
}
```

| 字段 | 类型 | 数据库列 | 说明 |
|---|---|---|---|
| `admin` | bool | `USERGRANT` | `USERGRANT == "admin"` 为 true。只读：管理员只能由程序员在数据库设置，页面不可授予或吊销 |
| `disabled` | bool | `USERGRANT` | `USERGRANT == "disabled"` 为 true，即 3.8 的停用状态 |
| `production` | number | `PRODUCTIONGRANT` | 0~2 |
| `inquire` | number | `INQUIREGRANT` | 0~2 |
| `sample` | number | `SAMPLEGRANT` | 0~4 |
| `ict` | number | `ICTADDGRANT` | 0~3 |
| `check` | number | `CHECKGRANT` | 0~3，含义见 11.5 |
| `rack` | number | `RACKGRANT` | 0~2 |
| `glass` | number | `GLASSGRANT` | 0~4 |
| `knowledge` | number | `KNOWLEDGEGRANT` | 0~3 |
| `appstore` | number | `APPSTOREGRANT` | 0~3 |

- 列表返回的是**数据库原值**，不做管理员/默认值折算（`admin` 用户各档位可能仍是 0，实际能力按 3.9 规则以管理员视为最高档）
- `FTRECIPEGRANT` **不在本接口读写**：该列被其他线上软件共用，本系统不展示、不修改
- 响应**不含密码字段**（列表按列 select，刻意不读 `USERPASS`）
- ⚠️ `USERGRANT` 一列同时承载"角色"与"状态"，值域为 `admin` / `disabled` / 空串，另有历史脏值（`ICT`、`PE` 等）。判定必须走后端的 `is_admin_grant()` / `is_disabled_grant()`，**新代码不要直接对它做字符串比较**，也不要假设它只有 `admin`/`user` 两种值 —— 曾有遗留值撞上前端类型导致整页 500

### 3.4 修改指定用户权限（管理员）

- **PATCH** `/api/v1/users/{userId}/grants`
- 请求体（全量覆盖，9 个模块档位都要传；省略按 0 处理）：

```json
{
  "production": 1,
  "inquire": 1,
  "sample": 2,
  "ict": 2,
  "check": 3,
  "rack": 1,
  "glass": 2,
  "knowledge": 2,
  "appstore": 2
}
```

- 校验：逐模块按 3.9 的上限校验，超出上限或为负 → 400 + `message=参数错误`（明细在 `data`）。旧的 0/1 两档已被多档位取代，前端必须按档位选择器渲染，不能再用 `=== 1` 判断能力
- `ftrecipe` **不接受**：请求体带该字段会被忽略，`FTRECIPEGRANT` 列保持原值（其他线上软件在用）
- **管理员档位不在本接口范围内**：`USERGRANT` 一律不写，提/降管理员只能由程序员在数据库设置。请求体保留的 `admin` 字段仅用于识别误传 —— 与库中现状相同则忽略（兼容旧前端包），不同则整次请求 400（`管理员权限不能通过页面变更，请联系程序员在数据库设置`），且拒绝发生在写库之前，不会留下改了一半的档位。
- 改自己返回 400（`不能修改自己的权限`）；目标用户不存在返回 404（`code=1001`）；非管理员返回 403；目标账户已停用返回 400（`该账户已停用，请先启用后再分配权限`，见 3.8）
- 保存成功后会撤销目标用户的全部刷新令牌。**注意**：Access Token 是无状态 JWT（默认 30 分钟），对方当前会话在有效期内仍按旧权限工作，重新登录后彻底生效

### 3.5 修改自己的密码

- **PUT** `/api/v1/users/me/password`
- Header：`Authorization: Bearer <token>`
- 请求体：

```json
{ "old_password": "旧密码", "new_password": "新密码" }
```

- 校验规则（暂无强度策略）：新密码非空白、长度 ≤ 20（对齐 `USERPASS varchar(20)`）、不得与旧密码相同
- 旧密码不正确 → **400** + `code=1002`。这里用 400 而不是 401，因为 Access Token 本身有效，错的只是请求体里的旧密码；前端拦截器把 401 当作令牌过期，会先静默 refresh 再重放
- 成功后服务端撤销本人全部刷新令牌，前端需清空登录态并跳回登录页
- 密码目前仍为明文存储（本轮未改哈希）

### 3.6 创建普通账户（管理员）

- **POST** `/api/v1/users`
- 请求体（模块档位可整体省略，省略即为 0）：

```json
{
  "user_id": "E12345",
  "username": "张伟",
  "section": "ME",
  "production": 1,
  "inquire": 1,
  "sample": 2,
  "ict": 2,
  "check": 2,
  "rack": 0,
  "glass": 0,
  "knowledge": 1,
  "appstore": 1
}
```

- **初始密码 = 工号**：服务端直接写 `USERPASS = USERID`（`USERPASS char(20)` 容得下 `USERID char(8)`），请求体不接受密码字段。请提醒本人登录后立刻用 3.5 改密码
- `username` 留空时默认与工号一致；建出来的一律是普通账户（`USERGRANT` 固定空串），请求体多带 `admin` 会被忽略 —— 页面造不出管理员
- 校验：工号非空、≤ 8 位、不含空格；姓名 ≤ 20 位、科别 ≤ 8 位；档位范围同 3.4
- 工号已存在 → 400（`工号已存在: E12345`）；并发建同号靠主键冲突兜住，同样返回 400
- 成功返回 `data` 为 3.3 的单行结构（`GrantUserItem`），前端可直接刷新列表
- 非管理员 403（`code=1007`）

### 3.7 记录规模清单（管理员，只读）

- **GET** `/api/v1/users/{userId}/record-summary`
- 用途：停用确认框要先让管理员看到"这个人往系统里留了多少数据"，再决定停不停
- **本接口不删任何东西**，也不提供删除账户/删除记录的接口 —— 按产品决定账户只做停用，历史数据一律保留
- 只统计**条数**，不返回明细内容；条数为 0 的类别不出现在 `items` 里

```json
{
  "user_id": "A0000002",
  "username": "王五",
  "section": "生产科",
  "admin": false,
  "disabled": false,
  "items": [
    { "key": "check_device", "label": "点检设备", "count": 1 },
    { "key": "check_record", "label": "点检记录", "count": 26 },
    { "key": "ict_cal", "label": "ICT 校准标准值", "count": 2 },
    { "key": "glass", "label": "玻璃出入库经手记录", "count": 8 },
    { "key": "sample", "label": "样品点检添加记录", "count": 3 },
    { "key": "message", "label": "站内消息", "count": 5 }
  ],
  "total": 45,
  "active_tokens": 1
}
```

| `key` | 统计范围 | 关联列 |
|---|---|---|
| `check_device` / `check_template` / `check_plan` | 创建的设备、模板、计划 | `Check_*.created_by` |
| `check_version` | 发布的模板版本 | `Check_TemplateVersion.published_by` |
| `check_task` | 经手取消的点检任务 | `Check_Task.cancelled_by` |
| `check_record` / `check_image` | 提交的点检记录、上传的证据图 | `submitted_by` / `uploaded_by` |
| `app` / `app_version` | 应用商店上传的应用与版本 | `AppStore_*.USERID` |
| `knowledge` | 知识库上传的文件 | `Knowledge_Information.USERID` |
| `ict_cal` | ICT 校准标准值 | `ICT_Cal.ADDUSER` |
| `glass` | 玻璃出入库经手记录 | `GLASS_STORAGE_DATA.USERID` |
| `sample` | 样品点检添加记录 | `Sample_Maintain.SAMP_ADDER` |
| `message` | 站内消息（本人发的 + 发给本人的） | `MESSAGE.TARGET_USERID` / `SENDER_USERID` |

- `total` = 以上各类条数之和；**登录令牌不计入 `total`**，单独放在 `active_tokens`（它是会话不是留痕，混进去会让确认框和成功提示的数对不上）
- 目标用户不存在 404；非管理员 403

### 3.8 停用 / 启用账户（管理员）

- **PATCH** `/api/v1/users/{userId}/status`
- 请求体：

```json
{ "disabled": true }
```

- 成功返回 `data` 同 3.7（停用后 `disabled=true`、`active_tokens=0`），`message` 如 `已停用账户 A0000002，45 条记录保留在系统里`
- **状态复用 `USERGRANT` 这一列**（`ICT_ADDUSER` 不加新列的取舍）：停用写入 `disabled`，启用统一恢复为空串（即普通用户）
- 停用后的效果，按生效速度从快到慢：
  1. 全部刷新令牌**当场作废**，对方无法再续发新 Access Token
  2. 登录被拒（401 `code=1007`，判定在密码校验之前，提示"该账户已停用，请联系管理员"）
  3. 已签发的 Access Token 是无状态 JWT，**最长还能用 30 分钟**（`ACCESS_TOKEN_EXPIRE_MINUTES`），期间只能读、不能改他人权限（管理端点仍按 grant 判 403）
- 保护性拒绝（全部 400）：不能停用/启用**自己**；不能停用/启用**管理员**（避免唯一管理入口被误关）；状态已经是想要的值时提示"该账户已处于停用状态 / 本来就是可用的"
- 停用账户后**不能**再对它调 3.4 改权限，返回 400 `该账户已停用，请先启用后再分配权限`
- ⚠️ 已知取舍：停用会覆盖 `USERGRANT` 的原值。库里遗留的 `ICT`、`PE` 这类角色值无法自动还原 —— 后端日志会记下 `停用前 USERGRANT=ICT`，需要时由程序员按日志在数据库改回；空串（普通用户）则恢复即无损
- 非管理员调用 403；目标不存在 404
- 前端（权限分配页）配合：状态列显示「已停用」标签，停用确认框带 3 秒冷静期，启用为可逆操作只走一步确认

### 3.9 模块权限档位（0~N）与端点要求

**档位含义**：`0` 不可访问，`1` 查看，`2` 操作，`3` 管理，`4` 全局/跨范围。各模块上限不同，超出上限的档位不存在。

| 模块 code | 名称 | 数据库列 | 上限 | 档位含义 | 未配置时默认 |
|---|---|---|---|---|---|
| `production` | 生产数据管理 | `PRODUCTIONGRANT` | 2 | 0 不可访问 / 1 查看卡片与图表 / 2 维护目标值 | 1 |
| `inquire` | 一键查询 | `INQUIREGRANT` | 2 | 0 不可访问 / 1 查询与预览附件 / 2 批量下载 | 1 |
| `sample` | 点检维护 | `SAMPLEGRANT` | 4 | 0 不可访问 / 1 查看本课记录 / 2 登记、修改、导入 / 3 删除 / 4 跨课别查看 | 0 |
| `ict` | ICT 数据维护 | `ICTADDGRANT` | 3 | 0 不可访问 / 1 查询与导出 / 2 上传标准 / 3 删除标准 | 0 |
| `check` | 开班点检 | `CHECKGRANT` | 3 | 0 不可访问 / 1 只读 / 2 执行点检 / 3 维护配置 | 0 |
| `rack` | 料塔数据管理 | `RACKGRANT` | 2 | 0 不可访问 / 1 只读 / 2 维护数据 | 0 |
| `glass` | 玻璃出入库 | `GLASSGRANT` | 4 | 0 不可访问 / 1 查看 / 2 登记与流转 / 3 审核与报废 / 4 删除记录 | 0 |
| `knowledge` | 工程知识仓库 | `KNOWLEDGEGRANT` | 3 | 0 不可访问 / 1 查看与下载 / 2 上传文件 / 3 删除他人文件 | 1 |
| `appstore` | 内部应用商店 | `APPSTOREGRANT` | 3 | 0 不可访问 / 1 查看与下载 / 2 上传与发版 / 3 删除他人应用 | 1 |

**有效档位计算规则**（3.1 的 `permissions` 即计算结果）：

1. `USERGRANT == "disabled"` → 全部模块 0
2. `USERGRANT == "admin"` → 全部模块取该模块上限
3. 列值为 `NULL` → 取"未配置时默认"一列
4. 其余取列值，并夹到 `[0, 上限]`

**端点要求**（`1` 表示最低档位；未列出的公开端点如知识库/应用的下载、应用商店列表不受此限）：

| 资源 | 端点 | 最低档位 |
|---|---|---|
| 生产数据 | `GET /production/*` | `production` 1；`PUT` 目标值 2 |
| 一键查询 | `GET /inquiries`、`POST /inquiries/search`、`POST /inquiries/ids/parse`、`GET /files` | `inquire` 1；`POST /files/batch-download`、`POST /files/batch-download-by-query` 2 |
| 点检维护 | 列表/详情/导出/模板/到期提醒 | `sample` 1，跨课别或 `all_sections` 需 4 |
| 点检维护 | 新增/导入/修改 | `sample` 2 |
| 点检维护 | 删除 | `sample` 3 |
| ICT | 查询/导出/机种/工位/筛选项 | `ict` 1 |
| ICT | 上传/更新标准 | `ict` 2 |
| ICT | 删除标准 | `ict` 3 |
| 玻璃 | 列表/详情 | `glass` 1 |
| 玻璃 | 登记/导入/申请/入库/出库 | `glass` 2 |
| 玻璃 | 审核通过/驳回/报废 | `glass` 3 |
| 玻璃 | 删除记录 | `glass` 4 |
| 知识仓库 | 列表/文件下载（`token` 走 query） | `knowledge` 1 |
| 知识仓库 | 上传/分片/完成 | `knowledge` 2 |
| 知识仓库 | 删除（非本人上传的文件需 3） | `knowledge` 1 |
| 应用商店 | 列表/版本 | `appstore` 1 |
| 应用商店 | 上传/发版 | `appstore` 2 |
| 应用商店 | 删除（非本人上传需 3） | `appstore` 1 |
| 料塔 / 料架清理 | 旧端点 | 本轮**不设权限**，保持原行为 |

- 灰度期（`permission_enforce=false`）上述拦截只写 `[permission:shadow]` 警告日志，请求照常放行；正式开启后越权统一返回 403 `code=1007`
- **料架清理（`RACKCLEANGRANT`）本轮不接入权限体系**，前端不展示、后端不校验

---

## 四、一键查询资源（/api/v1/inquiries）

### 4.1 条件查询（合并旧 query/querynoid 两个接口）

- **GET** `/api/v1/inquiries`
- Query 参数（全部可选，附分页参数）：

| 参数 | 说明 |
|---|---|
| `id` | 按 LOTID 查询；多个 ID 用换行或逗号分隔，结果汇总在同一个 `items` 列表中 |
| `btime` / `etime` | 工作时间下界/上界（只填一个按单边过滤） |
| `station` | 站点 |
| `type` | 文件类型 |
| `page_number` / `page_size` | 分页 |

- 响应：`data = { "total": n, "items": [...] }`
- `items` 内所有字符串字段返回前已 `strip()`：`HistoryWork_Search` 全是定宽列，尾随空格会让前端把扩展名判成 `jpg   `（预览失效、点击直接下载），也会让下载文件名结尾非法、被浏览器换成一串分隔符

**POST 变体（大批量 ID）**：`POST /api/v1/inquiries/search`

- 请求体（JSON）：`{ "id": "...", "btime": "...", "etime": "...", "station": "...", "type": "...", "page_number": 1, "page_size": 50 }`
- 存在原因：GET 的 `id` 拼在 URL 上，约 70~80 个 ID 就会触达 URL 长度上限（截断或 414）；本端点用请求体承载，可支持数千个 ID
- 过滤条件、分页语义、响应结构与 GET `/api/v1/inquiries` 完全一致
- 超过 `INQUIRY_ID_CHUNK_SIZE`（默认 1000，避开 SQL Server 单语句 2100 参数上限）个 ID 时，后端分批 `IN` 查询后按同一排序规则合并，`total` 为全量命中数，任意页数据与单次查询一致
- ID 总数上限 `INQUIRY_MAX_IDS`（默认 20000），超出返回 400（跨批合并会全量载入内存）

### 4.2 筛选项（合并旧 sitekind/typekind）

- **GET** `/api/v1/inquiries/filters` —— 无参数
- 响应：

```json
{ "code": 200, "message": "请求成功",
  "data": { "file_types": ["..."], "site_types": ["..."] } }
```

### 4.3 单条详情

- **GET** `/api/v1/inquiries/{id}`
- 不存在返回 404

### 4.4 ID 文件解析（大批量输入入口）

- **POST** `/api/v1/inquiries/ids/parse`
- Content-Type：`multipart/form-data`，字段 `file`（`.txt` / `.csv`）
- 文件内一行一个 ID，也兼容逗号/分号/空格分隔；UTF-8（含 BOM）与 GBK 自动识别；去重并保持文件中的顺序
- 大小上限 `INQUIRY_ID_FILE_MAX_MB`（默认 5MB）；ID 数量上限 `INQUIRY_MAX_IDS`（默认 20000）；无有效 ID 返回 400
- 响应：

```json
{ "code": 200, "message": "请求成功",
  "data": { "ids": ["A1", "A2"], "count": 2 } }
```

- 用法：前端把 `ids` 填入查询框，再调用 `POST /inquiries/search`（或作为 5.2.1 一键全部下载的 `id` 条件）

---

## 五、文件资源（/api/v1/files）

### 5.1 访问/下载单个文件

- **GET** `/api/v1/files?path=\\server\share\a.png&download=true`
- `download=true`（默认）附件下载；`false` 在线预览（自动检测 MIME）
- 附件下载只下发 RFC 5987 的 `filename*=UTF-8''<百分号编码>`：`NETPATH` 是 nvarchar，中文文件名直接拼进 `filename="..."` 会让 Starlette 按 latin-1 编码响应头时抛 `UnicodeEncodeError`，整个响应变 500（预览分支不带该头所以看不出问题）
- 成功：文件流；文件不存在返回 404 信封

### 5.2 批量下载

- **POST** `/api/v1/files/batch-download`
- Body：`{ "paths": ["\\\\server\\a.png", "..."] }`（至少 1 项）
- 小批量：增量流式返回 ZIP（`batch_files_{时间戳}.zip`），边压缩边下发；单个文件失败跳过不中断；全部失败返回 404
- 超阈值（默认 >200 个有效文件或源总大小 >500MB，见 `.env` 的 `BATCH_ASYNC_FILE_COUNT`/`BATCH_ASYNC_TOTAL_MB`）：转后台打包任务，返回 **202** 信封 `{ "code": 202, "data": { "job_id", "total_files", "total_bytes" } }`；完成后消息中心通知（`msg_type=file_pack`），产物经 5.4 下载
- 单用户同时排队/打包中的任务上限默认 3 个（`PACK_JOB_MAX_ACTIVE`），超出返回 400

### 5.2.1 按查询条件一键全部下载

- **POST** `/api/v1/files/batch-download-by-query`
- Body：`{ "id": "...", "btime": "...", "etime": "...", "station": "...", "type": "..." }`（全部可选，语义与 4.1 查询条件一致，不含分页）
- `id` 可承载数千个 ID（内部分批 `IN` 查询，上限 `INQUIRY_MAX_IDS`），适合配合 4.4 的 ID 文件解析使用
- 后端按条件一次查出**全部**命中记录的 NETPATH（去尾随空格、去重、跳过空值），下载范围与查询结果严格一致，不受前端当前页/每页条数影响
- 后续流程与 5.2 完全相同：小批量流式 ZIP；超阈值 202 转后台打包；无有效文件 404；活跃任务超限 400
- 前端「一键全部下载」按钮使用本接口，提交最近一次成功查询的条件快照

### 5.3 打包任务状态

- **GET** `/api/v1/files/jobs/{job_id}`（`inquire` 1 档，仅发起人可见，非本人任务一律 404）
- 响应 `data`：`{ job_id, status(pending/packing/ready/failed), total_files, packed_files, skipped_files, total_bytes, zip_name, zip_size, error, created_at, ready_at, expires_at }`

### 5.4 打包产物下载

- **GET** `/api/v1/files/jobs/{job_id}/download`（`inquire` 2 档，仅发起人，ID 为不可猜的 uuid）
- 成功：ZIP 文件流（带 Content-Length）；未完成 409；打包失败 410（信封含原因）；产物已过期清理 404
- 产物保留 `PACK_JOB_TTL_HOURS`（默认 72 小时），期间可重复下载，到期由后台 worker 清理；建表脚本 `docs/sql/File_PackJob.sql`

### 5.5 Markdown 内容读取

- **GET** `/api/v1/files/markdown/{name}`
- `name` 不含 `.md` 后缀，仅允许字母/数字/`-`/`_`（防路径穿越）；读取 `static/markdown/{name}.md`
- 响应：`data` 为 markdown 原文字符串；文档不存在返回 404

---

## 六、点检资源（/api/v1/samples）

以下接口需登录（`Authorization: Bearer <token>`）。

### 6.1 列表

- **GET** `/api/v1/samples?section=`
- `section` 缺省时自动取当前登录用户的课别
- 响应：`data` 为点检记录数组（本接口未分页，按课别全量返回）

### 6.2 单条详情

- **GET** `/api/v1/samples/{sampleId}`
- 不存在返回 404

### 6.3 新增

- **POST** `/api/v1/samples`
- Body（JSON，全部字段可选；`section`/`adder` 不传时自动用登录用户信息补全）：

```json
{
  "model": "机种名称", "sn": "Sample SN", "station": "站点",
  "result": "点检结果", "btime": "20260101", "etime": "20260601",
  "owner": "负责人", "state": "状态", "warningtime": 30,
  "vtime": "20260101", "section": "课别", "adder": "添加人"
}
```

> 📅 日期字段 `btime`/`etime`/`vtime` 存库统一为 `yyyyMMdd`（如 `20260101`）；传入 `2026-01-01` 等写法会自动归一，无法识别的格式返回 400。`SAMP_CTIME` 由后端自动记录创建时间，Excel 批量导入同样生效。

### 6.4 更新（只改传入的字段）

- **PATCH** `/api/v1/samples/{sampleId}`
- Body（JSON，全部可选）：`btime`、`etime`、`owner`、`state`、`warningtime`、`vtime`
- 记录不存在返回 404；日期字段归一规则同 6.3
- 🕐 更新 `etime`（维护延长有效期）时，后端自动把 `vtime` 写为当天日期（`yyyyMMdd`），保留最近一次延长操作的日期，无需传入

### 6.5 删除

- **DELETE** `/api/v1/samples/{sampleId}`
- 记录不存在返回 404

### 6.6 Excel 导入/导出/模板

| 接口 | 说明 |
|---|---|
| **POST** `/api/v1/samples/import` | multipart：`file`(Excel)、`user`、`section`。表头驱动解析：旧模板（`SAMP_*` 库列名）与现行模板（繁体中文列名）都支持，列顺序任意、未知列（如导出的 ID 列）忽略，空行跳过；日期列（開始使用時間/結束使用時間）为 Excel 日期类型或任意常见写法时统一归一为 `yyyyMMdd`，无法识别返回 400（含行号）；找不到 `Sample SN` 列返回 400；响应 `data={inserted_count, user, section}` |
| **GET** `/api/v1/samples/export?section=` | 返回 Excel 文件流 `sample_data_{时间戳}.xlsx`；列：Sample機種名稱、Sample SN、站點、點檢結果、開始使用時間、結束使用時間、負責人、狀態、逾期提醒天數、ID |
| **GET** `/api/v1/samples/template` | 下载导入模板（`sample-template.xlsx` 文件流） |

导入模板列顺序（不含 ID）：`Sample機種名稱 | Sample SN | 站點 | 點檢結果 | 開始使用時間 | 結束使用時間 | 負責人 | 狀態 | 逾期提醒天數`

### 6.7 到期提醒（前端“到期提醒”界面）

- **GET** `/api/v1/samples/expiring?type=&section=&days=`
- 参数：
  - `type`（可选，默认 `warning`）：视图类型，三类页签对应关系：

    | type | 含义 | 范围 |
    |---|---|---|
    | `all` | 全部记录 | 全部课别（忽略 `section` 参数），含正常/未设置 |
    | `section` | 本课记录 | 指定课别的全部记录，含正常/未设置 |
    | `warning` | 告警记录 | 指定课别中仅 即将到期 + 已过期 |

  - `section`（可选）：课别，缺省时自动取当前登录用户的课别（`type=all` 时忽略）
  - `days`（可选，默认 30）：全局默认提醒阈值（天），仅对未设置 `WARNINGTIME` 的记录生效
- 计算规则（基于表 `Sample_MainTain` 的 `SAMP_ETIME` 使用有效期与 `WARNINGTIME` 逾期提醒天数）：
  - `etime` 兼容 `yyyyMMdd`（生产库实际格式，如 `20260826`）/ `yyyy-MM-dd` / `yyyy/MM/dd` / 带时分秒等写法；响应中 `btime`/`etime`/`vtime` 统一输出 `yyyyMMdd`
  - `remaining_days = 到期日 - 今天`（负数表示已过期）
  - 阈值以记录自身 `WARNINGTIME` 为准，未设置时回退到全局默认 `days`（默认 30）
  - `status` 取值：`remaining_days < 0` → `已过期`；`0 ≤ remaining_days ≤ 阈值` → `即将到期`；其余 → `正常`；未设置/解析不了有效期 → `未设置`（`remaining_days=null`，仅 all/section 视图返回）
  - 结果按 `remaining_days` 升序（最紧急在前，`未设置` 排最后）
- 响应示例：

```json
{
  "code": 200, "message": "请求成功",
  "data": {
    "expired_count": 1,
    "expiring_count": 1,
    "items": [
      {
        "id": 3, "model": "X100", "sn": "SN0003", "station": "AOI",
        "btime": "20260101", "etime": "20260801", "vtime": "20260801", "owner": "张三",
        "state": "使用中", "warningtime": 15, "remaining_days": -18, "status": "已过期"
      },
      {
        "id": 5, "model": "X200", "sn": "SN0005", "station": "SPI",
        "btime": "20260301", "etime": "20260829", "vtime": null, "owner": "李四",
        "state": "使用中", "warningtime": 30, "remaining_days": 10, "status": "即将到期"
      }
    ]
  }
}
```

---

## 七、玻璃资源（/api/v1/glasses）

数据读写 SQL Server 表 `GLASS_STORAGE_DATA`（与旧系统共用，玻璃条码即表主键 `ID`，varchar(13)）。

> 🔓 鉴权：沿用旧项目行为，免登录；操作人通过参数传入（登记 Body 的 `user_id` / 导入表单的 `user`）。

### 7.0 状态定义与流转规则

`state` 沿用旧表 STATE 语义：

| state | 含义 | state | 含义 |
|---|---|---|---|
| 0 | 待入库 | 3 | 报废 |
| 1 | 在库 | 4 | 审核中 |
| 2 | 出库 | 5 | 过审核 |

状态机（源状态不满足时返回 400，`message` 含当前状态与允许状态提示）：

| 动作 | 允许的源状态 | 目标状态 | 副作用 |
|---|---|---|---|
| 登记（POST） | — | 0 待入库 | 写 `INDATE` |
| `apply` 申请 | 1 | 4 审核中 | 记操作人 |
| `approve` 通过 | 4 | 5 过审核 | — |
| `reject` 驳回 | 4 | 1 在库 | 回到申请前状态 |
| `check_in` 入库 | 0、5 | 1 在库 | 刷新 `INDATE`，需操作人 |
| `check_out` 出库 | 1 | 2 出库 | 写 `OUTDATE`，需操作人 |
| `scrap` 报废 | 0、1、4、5 | 3 报废 | 写 `SCRAPDATE` |

### 7.1 端点清单

| 接口 | 说明 |
|---|---|
| **GET** `/api/v1/glasses?type=&page_number=&page_size=` | 列表 + 分页，type 区分前端三视图（见 7.2） |
| **POST** `/api/v1/glasses` | 登记（Body 见 7.3） |
| **GET** `/api/v1/glasses/{codeId}` | 单条详情 |
| **PATCH** `/api/v1/glasses/{codeId}` | 状态流转（Body 见 7.4，合并旧 apply/scrap/pass/in/out 五个接口） |
| **DELETE** `/api/v1/glasses/{codeId}` | 删除（报废管理视图的彻底删除；任意状态可删，记录不存在返回 404） |
| **GET** `/api/v1/glasses/statistics` | 各状态玻璃数量统计（按状态汇总，见 7.5） |
| **GET** `/api/v1/glasses/warehouses` | 仓库信息（按储位汇总，见 7.6） |
| **GET** `/api/v1/glasses/template` | 导入模板文件流（`glass-template.xlsx`） |
| **POST** `/api/v1/glasses/import` | multipart：`file`(Excel)、`user`（见 7.7） |

### 7.2 列表

- **GET** `/api/v1/glasses?type=&page_number=&page_size=`
- `type`：视图过滤（对应前端三个视图，默认 `all`）：
  - `all` “全部玻璃”视图：除报废（state=3）外的所有玻璃，提供申请玻璃（`apply`）与报废（`scrap`）操作
  - `review` “玻璃审核”视图：仅审核中（state=4），审核员执行 `approve`/`reject`
  - `scrap` “报废管理”视图：仅报废（state=3），提供彻底删除（DELETE）
  - 状态码 `0`~`5`：精确过滤单一状态；非法值返回 400
- 响应：`data = { "total": n, "items": [...] }`，按入库日期倒序；单条记录结构：

```json
{
  "code_id": "GL01", "model": "機種", "panel_id": "料号ID", "panel_describe": "料号描述",
  "storage": "A01", "state": 1, "state_text": "在库",
  "in_date": "2026-08-19 09:00:00", "out_date": null, "scrap_date": null,
  "user_id": "操作人工号", "section": "课别"
}
```

### 7.3 登记

- **POST** `/api/v1/glasses`，Body（GlassCreate）：

```json
{
  "code_id": "条码前缀（必填，≤8 字符）",
  "model": "机种（≤15）", "panel_id": "料号ID（≤15）", "panel_describe": "料号描述（≤13）",
  "storage": "储位（≤6）", "number": 1, "state": 0,
  "user_id": "操作人工号（≤8）", "section": "课别（≤8）"
}
```

- `state` 可选（0~5），缺省 `0`（待入库）；传 `1` 可直接登记为在库状态
- **条码生成规则**（后端自动）：`code_id` 作为前缀，查询数据库中以该前缀开头的最大 ID，取末 5 位为当前最大序号，从 max+1 开始生成 `number` 条新条码，格式 `{前缀}{序号:05d}`
  - 例：前缀 `GL001`，数据库已有 `GL00100002`，登记 3 条 → 生成 `GL00100003`、`GL00100004`、`GL00100005`
  - 前缀上限 8 字符（拼接 5 位序号后总长 ≤ 13）
- 成功响应：`data = { "code_ids": ["GL00100003", "GL00100004", "GL00100005"], "count": 3 }`

### 7.4 状态流转

- **PATCH** `/api/v1/glasses/{codeId}`，Body（GlassTransition）：

```json
{ "action": "check_in", "user_id": "操作人工号", "choice": "审核意见（可选）" }
```

| action | 含义 | 附参 |
|---|---|---|
| `apply` | 申请玻璃（转入审核） | 需 `user_id` |
| `approve` | 审核通过 | `choice` 可选 |
| `reject` | 审核驳回 | `choice` 可选 |
| `check_in` | 入库 | 需 `user_id` |
| `check_out` | 出库 | 需 `user_id` |
| `scrap` | 报废 | `user_id` 可选 |

- 流转规则见 7.0 状态机表；记录不存在 404，源状态不允许 / 缺操作人 400
- 成功响应：`data` 为流转后的完整记录（结构同 7.2）

### 7.5 状态数量统计

- **GET** `/api/v1/glasses/statistics`
- 按状态汇总玻璃数量（区别于 7.6 的按储位汇总），供前端展示各视图待办数：

```json
{
  "total": 120,
  "view_all": 105,
  "view_review": 5,
  "view_scrap": 15,
  "by_state": [
    { "state": 0, "state_text": "待入库", "count": 20 },
    { "state": 1, "state_text": "在库", "count": 40 },
    { "state": 2, "state_text": "出库", "count": 30 },
    { "state": 3, "state_text": "报废", "count": 15 },
    { "state": 4, "state_text": "审核中", "count": 5 },
    { "state": 5, "state_text": "过审核", "count": 10 }
  ]
}
```

- `view_all` = 除报废外总数（对应 `type=all` 列表）；`view_review`/`view_scrap` 同理对应另两个视图

### 7.6 仓库信息

- **GET** `/api/v1/glasses/warehouses`
- 按储位汇总，`data = [{ "storage": "A01", "total": 10, "in_stock": 6 }]`

### 7.7 导入模板与批量登记

- **GET** `/api/v1/glasses/template`：下载 `glass-template.xlsx` 文件流；模板不存在返回 404
- **POST** `/api/v1/glasses/import`：multipart：`file`（Excel，必填）、`user`（操作人工号，必填）；可用于历史数据批量迁移
- 模板列：`玻璃条码 | 机种 | 料号ID | 料号描述 | 储位号 | 玻璃数量 | 状态`（第 2 行为填写说明示例行，导入时自动跳过）
- 解析规则（给前端用户最大自由度）：
  - 按**表头列名**映射字段：列顺序无关，新旧模板列名（玻璃條碼/玻璃編碼、機種/机种、儲位號/庫位 等简繁体）均接受，未识别的多余列自动忽略
  - 除条码外其余列均可留空；`状态`列可选（0~5，缺省 0 待入库，报废 3 会同时写报废日期）
  - 条码列智能识别：数量=1 且条码长度>8 → 视为完整条码直接使用；数量>1 或条码长度≤8 → 视为前缀，按前缀+5位序号生成多条
  - 空行自动跳过
- 库内已存在的条码自动跳过并汇总；条码为空/数量非整数/状态非法/文件为空/缺条码列返回 400（`message` 含行号）
- 成功响应：`data = { "imported": 8, "skipped": 2, "skipped_ids": ["GL01", "GL02"], "demo_skipped": 1 }`（`demo_skipped` 为跳过的模板说明行数）

---

## 八、生产分析资源（/api/v1/production）

### 8.1 目标值读取（合并旧 zdhtarget/get + sdxtarget/get）

- **GET** `/api/v1/production/targets?line_type=zdh`
- `line_type`：`zdh`=自动线，`sdx`=手动线（必填）
- 响应：

```json
{ "code": 200, "message": "请求成功",
  "data": {
    "line_type": "zdh",
    "headers": ["線體", "機種", "目標產量", "目標良率"],
    "rows": [["ZDH-1", "SAMPLE", 1000, 98.5]]
  } }
```

### 8.2 目标值更新（合并旧 zdhtarget/set + sdxtarget/set）

- **PUT** `/api/v1/production/targets?line_type=zdh`
- Body（JSON）：`{ "rows": [["ZDH-1", "MODEL_X", 1200, 99.0]] }`
- 语义：`rows` 整体替换数据区，表头保持不变；至少 1 行

### 8.3 ⚠️ 501 占位（待 MES 产量数据表迁移）

| 接口 | 说明 |
|---|---|
| **GET** `/api/v1/production/cards?line=&shift=&date=` | 自动线卡片数据 |
| **GET** `/api/v1/production/output?line=&station=&shift=&date=` | 产量图表数据 |
| **GET** `/api/v1/production/downtime?line=&station=&shift=&date=` | 宕机/错误信息（date 缺省为当天） |

---

## 九、ICT 资源（/api/v1/ict）

数据读写 SQL Server 表 `ICT_Cal`（与旧系统共用，字段见 `docs/ICT_Cal.sql`），支持分页查询、导入导出。

上传支持 **DCL/TXT 文本格式**（自动检测 Big5/GBK/UTF-8 编码，解决乱码问题）及 Excel 格式。

> 🔒 鉴权：查询/导出免登录；导入/删除需登录（`Authorization: Bearer <access_token>`）。
>
> 📧 邮件通知：导入/删除操作完成后**自动发送**邮件给 `ICT_NOTIFY_RECIPIENTS` 配置的人员，无需前端单独调用。
> - 该机种+站点**无旧数据** → 通知「新增資料」，附全部导入明细
> - **有旧数据** → 通知「資料變更」，按 (STEP, PARTNAME) 对比出 修改（原值→新值）/ 新增 / 刪除 明细
> - **删除** → 通知「資料刪除」，附被删数据明细
>
> 明细表按正文安全长度自动截行，超出部分以「其餘 N 筆已省略」提示。

### 9.1 端点清单

| 接口 | 说明 |
|---|---|
| **GET** `/api/v1/ict/standards?model=&station=&page_number=&page_size=` | 分页查询标准信息，支持动态列（见 9.2） |
| **GET** `/api/v1/ict/standards/export?model=&station=` | 导出 Excel 文件流（`ict_standards.xlsx`）；无数据返回 404 |
| **POST** `/api/v1/ict/standards` | multipart：`file`(DCL/TXT/Excel)、`user`、`cover`(bool)、`model`、`station`。导入数据（见 9.3），完成后自动发邮件 |
| **GET** `/api/v1/ict/models` | 现存机种列表（从数据文件去重排序） |
| **GET** `/api/v1/ict/stations` | 现存站点列表（从数据文件去重排序） |
| **GET** `/api/v1/ict/filters` | 筛选项配置（从 `.env` 读取，见 9.5） |
| **DELETE** `/api/v1/ict/standards/{model}/{station}` | 删除指定机种+站点标准；`data={removed: n}`；无数据返回 404；完成后自动发邮件 |

### 9.2 分页查询

- **GET** `/api/v1/ict/standards?model=&station=&page_number=&page_size=`
- 参数：
  - `model`（可选）：按机种过滤
  - `station`（可选）：按站点过滤
  - `page_number`（可选，默认 1）：页码
  - `page_size`（可选，默认 50）：每页数量
- 响应：`data = { "total": n, "items": [...] }`
- `items` 为记录数组，每条记录字段固定（对应 `ICT_Cal` 表列）：

```json
{
  "code": 200,
  "message": "请求成功",
  "data": {
    "total": 120,
    "items": [
      {
        "MODEL": "X100", "STEP": 1, "PARTNAME": "R1",
        "BOMVALUE": "100Ω", "STANDVALUE": "100Ω", "COMPVALUE": "0",
        "UPLIMIT": "105", "LOLIMIT": "95", "TYPE": "SMD",
        "SITE": "A1", "STATION": "ICT-1",
        "ADDUSER": "user01", "UPDATETIME": "2026-08-20 10:00:00", "SOURCE": "BOM"
      }
    ]
  }
}
```

- **字段说明**：MODEL(機種) / STEP(步驟) / PARTNAME(零件) / BOMVALUE(BOM值) / STANDVALUE(标准值) / COMPVALUE(補償值) / UPLIMIT(上限) / LOLIMIT(下限) / TYPE(形態) / SITE(位置) / STATION(类型) / ADDUSER(用户) / UPDATETIME(更新时间) / SOURCE(来源)

### 9.3 导入数据

- **POST** `/api/v1/ict/standards`
- multipart 字段：

| 字段 | 必填 | 说明 |
|---|---|---|
| `file` | ✅ | ICT 标准文件：`.dcl` / `.txt`（文本）或 `.xlsx`（Excel） |
| `user` | ✅ | 操作人工号 |
| `model` | — | 机种名称（DCL 文件头自动提取，Excel 上传时必填） |
| `station` | ✅ | 站点名称 |
| `cover` | — | 是否覆盖模式（默认 false）。true 时先清空该机种+站点的旧数据再导入 |

- 成功响应：

```json
{
  "code": 200,
  "message": "导入成功",
  "data": {
    "user": "工号",
    "model": "6B01M002XU90T",
    "station": "ICT01",
    "cover": true,
    "imported": 12,
    "removed": 0
  }
}
```

- `imported` 为实际导入的记录数，`removed` 为覆盖模式下清除的旧数据条数
- **上传完成后自动发送邮件通知**给 `ICT_NOTIFY_RECIPIENTS` 配置的人员：
  - 该机种+站点无旧数据 → 通知「新增資料」，附全部导入明细表
  - 有旧数据且为覆盖模式 → 通知「資料變更（覆蓋匯入）」，按 (STEP, PARTNAME) 对比新旧数据，分「修改 / 新增 / 刪除」三区展示（修改行显示变更字段的 原值 → 新值）
  - 有旧数据且为追加模式 → 通知「資料變更（追加匯入）」，仅列与现有数据不同的新增行（完全重复的行计入重复数，不重复展示）

#### DCL/TXT 文件格式

DCL/TXT 为逗号分隔的纯文本文件，由旧 ICT 系统导出，编码可能为 Big5 / GBK / UTF-8（服务端自动检测，解决乱码问题）。

**第 1 行（header）**：逗号分隔元数据，第 4 列（index 3）为机种 MODEL

```
PASS,ICT01,577,6B01M002XU90T,DX1S78JBT363404AYT4824,20260820,003409,P,0,1,0000,PPPPPPPPNNNN,1,P,0
```

**第 2 行起（data）**：每行 21 列逗号分隔，按位置映射到 ICT_Cal 字段：

| 列号 | 0 | 1 | 2 | 3 | 4 | 8 | 11 | 12 | 13 |
|---|---|---|---|---|---|---|---|---|---|
| DB 字段 | STEP | PARTNAME | BOMVALUE | STANDVALUE | COMPVALUE | TYPE | SITE | UPLIMIT | LOLIMIT |

- 其余列（5/6/7/9/10/14–20）为旧系统辅助字段（测试条件、脚位数、偏差等），不写入 ICT_Cal
- MODEL / STATION 由 header 或表单参数填充，ADDUSER 写为 `user` 参数值，SOURCE 固定为 `"2"`（网页端上传；桌面端为 `"1"`）
- 文件无法解析 / 无有效数据行返回 400

#### Excel 格式

- 表头列名需与 `ICT_Cal` 表字段名一致（大写）：`MODEL` / `STEP` / `PARTNAME` / `BOMVALUE` / `STANDVALUE` / `COMPVALUE` / `UPLIMIT` / `LOLIMIT` / `TYPE` / `SITE` / `STATION` / `ADDUSER` / `SOURCE`
- 其中 `MODEL` 和 `STATION` 由表单参数强制覆盖，`ADDUSER` 自动写为 `user` 参数值
- Excel 解析失败 / 文件格式非法 / 缺少必要列返回 400

### 9.4 筛选项配置

- **GET** `/api/v1/ict/filters`
- 无参数，从 `.env` 配置读取（`ICT_STATIONS`，逗号分隔），避免每次查询数据库
- 响应：

```json
{
  "code": 200, "message": "请求成功",
  "data": {
    "stations": ["ICT-1", "ICT-2", "ICT-3"]
  }
}
```

- 前端站点下拉框数据源：取 `data.stations`
- 机种下拉框使用 `/api/v1/ict/models` 接口（从数据文件去重排序）

### 9.6 导出与删除

- **GET** `/api/v1/ict/standards/export?model=&station=`
  - 成功返回 Excel 文件流（`ict_standards.xlsx`），文件名由响应头 `Content-Disposition` 指定
  - 无数据返回 404
- **DELETE** `/api/v1/ict/standards/{model}/{station}?user=`
  - 删除指定机种+站点的全部标准数据
  - `user`（可选）：操作人工号，用于邮件通知
  - 成功响应：`data = { "removed": 12 }`（删除的记录数）
  - 无数据返回 404
  - **删除完成后自动发送邮件通知**：附被删数据明细表（超长自动截行）

### 9.7 前端页面说明

ICT 维护页面（`/line/ict`）提供以下功能：

1. **查询与筛选**：按机种/站点下拉筛选，支持分页浏览
2. **数据导出**：将当前筛选结果导出为 Excel 文件
3. **数据导入**：上传 DCL/TXT 或 Excel 文件导入新数据，支持覆盖模式（先清空旧数据）
4. **数据删除**：一键删除当前查询的机种+站点全部数据（需编辑权限，通常用于机种停产下线；只想调整部分数据时请使用覆盖导入）
5. **自动邮件通知**：导入/删除操作完成后系统自动发送邮件给指定人员，无需前端额外操作

权限控制：导入/删除操作需要 `permissions.ict = 1`（编辑权限），查询/导出免权限

---

## 十、知识库资源（/api/v1/knowledge）

元数据读写 SQL Server 表 `Knowledge_Information`（与旧系统共用，fileId 即表主键 ID，int）；
文件实体存本地 `{KNOWLEDGE_STORAGE_DIR}/files/{ID}`。

> 📁 存储目录可配置：`.env` 的 `KNOWLEDGE_STORAGE_DIR`（默认 `storage/knowledge`，
> 相对路径基于项目根目录，也支持绝对路径如 `D:/data/knowledge` 指向大容量磁盘）；
> 其下自动派生 `files/`（成品）与 `temp/`（分片暂存），启动时自动创建。

> 🔒 鉴权：全部端点需登录（`Authorization: Bearer <access_token>`）；
> 上传人（工号/姓名）一律从 Token 提取，前端不再传递；删除仅限上传人本人或管理员。

### 10.1 文件列表

- **GET** `/api/v1/knowledge/files?type=&page_number=&page_size=`
- `type` 为查看视角（沿用旧系统契约，默认 `all`）：
  - `all` 全部知识（不过滤）
  - `section` 本课知识（按登录用户课别过滤）
  - `personal` 个人上传知识（按登录用户工号过滤）
  - 非法值返回 400
- 响应：`data = { "total": n, "items": [{file_id, filename, filetype, user, username, section, file_class, size, upload_time}] }`
- `size` 为格式化字符串（如 `"1.2MB"`/`"2.0GB"`，沿用旧表 FileSize 契约）；文件名上限 30 字符

### 10.2 整体上传

- **POST** `/api/v1/knowledge/files`
- multipart：`file`（必填，支持最大 2GB，服务端 1MB 块流式写入不占内存）、`section`（缺省用登录用户课别）、`file_class`
- 上传人工号/姓名取自登录 Token
- **文件名校验**：
  - 不能为空或纯空格
  - 长度上限 30 字符
  - 禁止包含非法字符：`/\:*?"<>|`
  - 同一用户不允许上传同名文件（重复检查）
- 响应：`data = { file_id(表主键 ID), filename, size }`
- ⚠️ 上传方式说明：服务端已改为**流式接收**（不再一次性读入内存），接口契约不变；前端无需修改

### 10.3 分片上传（两步，可选）

> FastAPI 流式上传已支持单文件 2GB，分片上传**非必需**；
> 但大文件场景仍推荐分片（断点续传、失败重传、进度显示更友好）。

1. **POST** `/api/v1/knowledge/files/chunks` —— 每片一次
   - multipart：`chunk`（分片文件，建议每片 5-10MB）、`fileId`（前端生成的临时唯一ID）、`chunkIndex`（从 0 起）、`totalChunks`
   - ⚠️ 表单字段名为驼峰（沿用旧 APP 契约）
2. **POST** `/api/v1/knowledge/files/{fileId}/complete` —— 全部上传完后调用
   - Body（JSON）：`{ "filename": "a.pdf", "total_chunks": 3, "section": "...", "file_class": "..." }`
   - **文件名校验**：同整体上传（非空、≤30 字符、无非法字符、不重复）
   - 分片不完整返回 400；合并时服务端 1MB 块流式读写，响应 `file_id` 为表主键 ID

### 10.4 其他端点

| 接口 | 说明 |
|---|---|
| **GET** `/api/v1/knowledge/usage` | 个人使用信息（按 Token 工号统计）：`data = { user, file_count }`（旧表 FileSize 为字符串，不提供精确总量） |
| **GET** `/api/v1/knowledge/files/{fileId}/content` | 文件流下载（按表主键 ID，响应带原始文件名）；不存在返回 404 |
| **DELETE** `/api/v1/knowledge/files/{fileId}` | 删除表记录与文件实体；不存在返回 404；非上传人且非管理员返回 403 |

---

## 十一、开班点检资源（旧 /api/v1/inspection*；新版 /api/v1/check）

> 2026-09-22：11.1～11.3 是现有旧接口；11.4～11.13 是新版设计稿，尚未实现、尚未注册路由，不代表 Swagger 已可调用。
> 新版采用设备台账、流程模板、点检计划、应检任务、实际记录的独立模型；Web 与安卓共用接口，不按客户端拆分管理能力。

旧版使用本地 JSON 存储（`storage/inspection/data.json`）。**仅旧版读接口与提交记录免登录**；旧版检查项/步骤写操作需管理员 token（非管理员返回 403）。

### 11.1 查询类（旧版，已实现）

| 接口 | 说明 |
|---|---|
| **GET** `/api/v1/inspections` | Web 端点检记录列表 |
| **GET** `/api/v1/inspection-items` | 所有检查项含步骤：`data = { total, items:[{id, name, description, sort_order, status, steps:[...]}] }` |
| **GET** `/api/v1/inspection-items/{itemId}/steps` | 检查项步骤（按 step_order 排序）；不存在返回 404 |

### 11.2 提交点检结果

- **POST** `/api/v1/inspection-records`
- Body（JSON）：

```json
{
  "item_id": "检查项ID",
  "employee_id": "员工工号",
  "results": [ { "step_id": "步骤ID", "...": "其他结果字段" } ]
}
```

- 校验：`item_id` 对应检查项必须存在；`results` 非空且每项必须含 `step_id`（否则 400）

### 11.3 管理类（需管理员）

| 接口 | Body | 说明 |
|---|---|---|
| **POST** `/api/v1/inspection-items` | `{name(必填), description, sort_order}` | 创建检查项，初始 status=1 |
| **PUT** `/api/v1/inspection-items/{itemId}` | `{name, description, sort_order, status}` 全可选 | 只改传入字段；status：1=启用/0=禁用 |
| **DELETE** `/api/v1/inspection-items/{itemId}` | — | 删除检查项及关联步骤 |
| **POST** `/api/v1/inspection-items/{itemId}/steps` | `{step_name(必填), step_order, sample_image_url, key_points, check_standard}` | 添加步骤 |
| **PUT** `/api/v1/inspection-steps/{stepId}` | 同步骤字段全可选 | 更新步骤（stepId 全局唯一定位） |
| **DELETE** `/api/v1/inspection-steps/{stepId}` | — | 删除步骤 |

### 11.4 新版范围与通用契约（设计稿，未实现）

**首期闭环**：维护设备和模板 → 发布模板版本 → 配置计划 → 后台按设备生成任务 → Web/安卓拍照或选图并提交 → 查询完成情况、现场照片及人工结果。

| 资源 | 职责 | 关键关系 |
|---|---|---|
| 设备 `device` | 名称、唯一编号、课别/线体/位置、启停 | 一台实物设备一个 ID；数量来自台账统计，不单独填写可漂移的数量字段 |
| 模板 `template` | 名称、步骤、SOP、验收标准、标准图片 | 同类设备共享模板；维护草稿与不可变的已发布版本分离 |
| 计划 `plan` | 选设备、绑定模板版本、周期、开始时间及截止时间 | 一个计划可关联多台设备；人员不是生成任务的维度 |
| 任务 `task` | 某设备在某个周期内应完成的一次点检 | 唯一键为 `(plan_id, device_id, business_date, slot_id)` |
| 记录 `record` | 一次任务的最终提交、逐步结果及照片 | 首期每个任务最多一条最终记录；未提交的任务也必须可查询 |
| 图片 `image` | 标准图或现场证据 | 数据库保存元数据及引用，文件独立存储，不在业务 JSON 中放 Base64 |

- 本节新路径均以 `/api/v1/check` 开头；下方清单省略此前缀。现有 `/samples` 是另一业务，不与本模块混用。
- 所有新版接口，包括列表与图片内容，都要求 `Authorization: Bearer <token>`；创建人、上传人、提交人和服务端时间取自服务端，拒绝客户端伪造操作人工号。
- Web 沿用认证接口；安卓需配置 CookieJar 接收登录/刷新接口的 Cookie 并回传、保存轮转结果，不能只保存 Access Token；不新增点检专用登录。客户端令牌存储使用平台安全机制，生产传输使用 HTTPS。
- JSON 字段使用 `snake_case`；资源 ID 为不透明字符串（示例中的 `dev_001` 等仅为演示），不得依赖 ID 的数字顺序。`client_request_id`、新增步骤的 `step_id`、时段的 `slot_id` 使用客户端生成的 UUID。
- 成功仍为 HTTP 200、`code=200`，本节示例除特别说明均为信封内的 `data` 或请求 Body；图片内容成功时返回二进制流。
- 所有列表沿用 `page_number=1`、`page_size=50`（上限 500），响应 `{total, items}`；`total` 是当前筛选条件下分页前的数量。步骤等单个资源的子数组不另分页。
- 日期为 `YYYY-MM-DD`，钟点为 24 小时制 `HH:mm`；时间戳为带偏移量的 ISO 8601，精确到秒，如 `2026-09-22T08:30:00+08:00`。首期计划时区固定 `Asia/Shanghai`，提交其他时区返回 400。
- 设备、模板、计划返回整数 `revision`（从 1 开始）；修改及发布必须带 `expected_revision`，成功加 1，过期返回 409，防止 Web 与安卓相互覆盖。PATCH 仅改变传入字段，PUT 草稿整体替换；数组字段传入即整体替换，未传不改。
- 未列出的请求字段返回 400；字符串去除首尾空白，必填字符串不能空白；可选文本可传 `null` 清空，必填字段/数组不能用 `null` 清空。
- 首期不提供通用流程引擎、任意 Cron、按上次完成时间滚动的周期、法定节假日自动识别、离线自动补报、记录覆盖修改；休假/停线日通过 `schedule.excluded_dates` 显式配置并按业务日期排除。AI、复核和邮件见 11.13，不作为已实现功能。

### 11.5 权限梯度（`ICT_ADDUSER.CHECKGRANT`）

点检权限由 `ICT_ADDUSER.CHECKGRANT`（可空整数列）单列控制，语义与本模块其他 `*GRANT` 字段一致。服务端每个请求实时读库计算，前端隐藏按钮不能代替鉴权。

| 取值 | 角色 | 能做什么 |
|---|---|---|
| `0` / `NULL` | 无权限 | 不能访问点检模块；仅 `/access` 可调，返回三个 `false` |
| `1` | 查看者 | 查询设备、已发布模板、计划、任务、记录与统计 |
| `2` | 执行者 | 在 1 之上提交点检结果、上传现场证据图 |
| `3` | 维护者 | 在 2 之上维护设备、模板与步骤、计划，取消任务，上传标准图 |

- `USERGRANT='admin'` 隐含 3 档，不需要逐人配置 `CHECKGRANT`；处理他人上传的证据图片仍是管理员专属能力，与梯度无关。
- 模板未发布的草稿只对维护者可见。课别和线体是筛选字段，不构成数据隔离权限。应检任务按设备与计划生成，不按人员分别生成，任何执行者都可抢先提交。
- `docs/sql/Check.sql` 只包含 `ALTER TABLE … ADD CHECKGRANT INT NOT NULL DEFAULT 0` 与逐人 `UPDATE` 示例，由管理员评审后手工执行；**加列后既有账号全部落到 0 档**，除管理员外都需显式开通。
- 原 `Check_Maintainer` 名单表已随权限模型改为单列梯度而废弃，本模块不再提供维护者增删接口（建表脚本已移除删表语句，历史表由管理员另行评审处置）。

| 接口 | 权限 | 请求与响应 |
|---|---|---|
| **GET** `/access` | 任意登录用户（含 0 档） | `{can_view:true, can_execute:true, can_manage:true}`，布尔值按当前 `CHECKGRANT` 与是否管理员实时计算 |

### 11.6 设备台账（设计稿，未实现）

| 接口 | 权限 | 说明 |
|---|---|---|
| **GET** `/devices` | 查看者 | 筛选 `keyword`（编号/名称）、`section`、`line`、`status=active/inactive`；按编号升序；数量使用对应筛选下的 `total` |
| **POST** `/devices` | 维护者 | Body 为 `{items:[设备字段]}`，1～200 台；单台也使用数组；同一事务全成功或全失败 |
| **GET** `/devices/{device_id}` | 查看者 | 返回设备详情 |
| **PATCH** `/devices/{device_id}` | 维护者 | `expected_revision` 必填；可改 `name/section/line/location/status`，编号不可修改 |

设备字段：`code`（必填，1～64 字符，仅字母、数字、点、下划线、连字符，统一大写且全局唯一）、`name`（必填，≤100 字符）、`section/line/location`（可选，各≤100 字符）、`status`（默认 `active`）。

```json
{
  "items": [
    {"code": "A001", "name": "贴片机 1", "section": "SMT", "line": "L01", "location": "一楼", "status": "active"},
    {"code": "A002", "name": "贴片机 2", "section": "SMT", "line": "L01", "location": "一楼", "status": "active"}
  ]
}
```

创建响应：`{created_count:2, items:[设备详情...]}`；设备详情包括上述字段及 `id/revision/created_by/created_at/updated_at`。重复编号（包括已停用设备）返回 409，批量内部重复返回 400，不静默跳过。

设备数量由逐台编号形成：前端可根据维护者输入的数量辅助生成编号，再调用批量接口；不允许只登记“10 台”而没有 10 个设备身份。停用阻止新的周期任务，不抹掉历史任务、漏检或照片；已开始任务仍保留，确实免检时显式取消。重新启用不补发停用期间任务。首期不硬删除设备、不回收旧编号。

### 11.7 模板、步骤与发布版本（设计稿，未实现）

| 接口 | 权限 | 请求与响应 |
|---|---|---|
| **GET** `/templates` | 查看者 | 筛选 `keyword/archived`；非维护者仅见有发布版本且未归档的模板，维护者可见草稿；按 `updated_at` 倒序、ID 升序 |
| **POST** `/templates` | 维护者 | `{name, description?}`；创建空步骤草稿，返回模板详情，`revision=1` |
| **GET** `/templates/{template_id}` | 查看者 | 返回模板详情；非维护者不返回 `draft`，未发布模板返回 404；归档版本可通过已有任务或版本 ID 查看 |
| **PUT** `/templates/{template_id}/draft` | 维护者 | `{expected_revision, name, description, steps}`；整体保存草稿，返回更新后的模板详情 |
| **PATCH** `/templates/{template_id}` | 维护者 | `{expected_revision, archived}`；归档/恢复，返回模板详情；被启用计划使用时不得归档（409） |
| **GET** `/templates/{template_id}/versions` | 查看者 | 发布历史分页，按 `version_number` 倒序，items 为版本摘要（不含步骤正文） |
| **POST** `/templates/{template_id}/versions` | 维护者 | `{expected_revision}`；校验并发布当前草稿，返回不可变版本详情及 `template_revision` |
| **GET** `/templates/{template_id}/versions/{version_id}` | 查看者 | 返回指定版本详情；版本必须属于路径中的模板，否则 404 |

模板详情：`{id, revision, archived, latest_version_id, latest_version_number, name, description, created_by, created_at, updated_at, draft?}`；`draft={name, description, steps}`。维护者看到草稿名称，普通用户看到最新发布名称；历史显示始终使用绑定版本名称，不依赖当前模板名称。

草稿保存示例：

```json
{
  "expected_revision": 1,
  "name": "贴片机开班点检",
  "description": "开班前检查设备外观和安全装置",
  "steps": [
    {
      "step_id": "e0909c68-2619-4e55-859f-93d516395c61",
      "name": "检查设备外观",
      "sop": "观察机身、防护罩和设备标识，按标准图角度拍摄。",
      "acceptance_criteria": "机身无明显破损，防护罩完整，设备标识清晰。",
      "standard_image_ids": ["img_standard_001"],
      "min_photo_count": 1
    }
  ]
}
```

- `name` ≤100 字符，模板 `description` ≤2000 字符；每步 `sop` ≤8000 字符、`acceptance_criteria` ≤4000 字符、标准图≤10 张、`min_photo_count` 为 0～10（默认 1）；步骤总数≤100。
- 新步骤由客户端生成 `step_id`，后续修改和排序保持该 ID；`steps` 数组顺序就是执行顺序，响应增加从 1 开始的 `step_order`，客户端不提交双重排序字段；禁止同一草稿内 ID 重复。
- 草稿允许空步骤，以及空的步骤名称/SOP/验收标准/标准图，便于“Web 编写 → 安卓补拍”；其他类型与长度校验仍执行。发布要求至少 1 步，每步名称、SOP、验收标准非空且至少 1 张可用标准图，图片必须属于该模板。
- 发布版本详情：`{id, template_id, version_number, name, description, steps, published_by, published_at}`；摘要为相同字段但不含 `steps`；`steps` 包含发布时的完整内容及标准图引用。发布响应额外带 `template_revision`，便于下一次编辑。
- 发布、保存草稿共用模板 `revision`，事务校验版本号并冻结内容。发布后草稿保留、可继续编辑，旧版本不改变；归档模板不可编辑或发布，恢复后可继续维护。
- 计划必须显式绑定某个 `version_id`，不会自动追随最新发布版本；标准图文件只要被已发布版本/历史任务引用就不得覆盖或删除。

### 11.8 点检计划与自定义周期（设计稿，未实现）

| 接口 | 权限 | 请求与响应 |
|---|---|---|
| **GET** `/plans` | 查看者 | 筛选 `keyword/status/template_id/device_id`，按 `updated_at` 倒序、ID 升序，返回计划摘要 |
| **POST** `/plans` | 维护者 | Body 为下述计划字段，初始只能 `paused`；返回计划详情，`revision=1` |
| **GET** `/plans/{plan_id}` | 查看者 | 返回完整配置、设备 ID、绑定版本及设备计数 |
| **PATCH** `/plans/{plan_id}` | 维护者 | `expected_revision` 必填，其余字段可选；可改名称、设备列表、模板版本、周期、状态；返回计划详情 |
| **POST** `/schedule-previews` | 维护者 | 只计算、不保存、不生成任务；预览草稿周期，见本节末尾 |

计划字段：`name`（必填，≤100 字符）、`template_id`、`template_version_id`、`device_ids`（1～1000 个不重复 ID）、`schedule`、`status=active/paused`（创建固定 `paused`）。无硬删除接口，停用计划使用 `paused`。

新页面将白班/夜班选择映射到现有 `schedule.slots`，通过 `schedule.start_date/end_date/excluded_dates` 配置业务日期范围和休假，不新增班次字段。排程配置仍存于现有 `Check_Plan` 及 `Check_PlanEvent.config_json`，不新增列或表。

| UI 班次选择 | `slot.start_time`（开窗/生成批次） | 默认 `due_time` | 默认 `due_day_offset` |
|---|---|---|---|
| 白班 08:00～20:00 | `07:00` | `08:00` | `0` |
| 夜班 20:00～次日 08:00 | `19:00` | `20:00` | `0` |

任务生成后即可提前于正式开班时间点检；截止时间可调整，但仍须满足下述通用时段校验，不能把班次结束时间直接当成点检截止时间。夜班业务日期按开始日归属，即使跨日截止或提交也不改归属。

每日白夜班计划示例（业务日期范围内排除休假日）：

```json
{
  "name": "L01 贴片机白夜班点检",
  "template_id": "tpl_001",
  "template_version_id": "ver_001",
  "device_ids": ["dev_001", "dev_002"],
  "status": "paused",
  "schedule": {
    "mode": "shift",
    "timezone": "Asia/Shanghai",
    "start_date": "2026-09-23",
    "end_date": "2026-09-30",
    "excluded_dates": ["2026-09-25"],
    "interval_days": 1,
    "slots": [
      {"slot_id": "deba1ae2-0391-4e22-b64a-f423d07265ba", "name": "白班", "start_time": "07:00", "due_time": "08:00", "due_day_offset": 0},
      {"slot_id": "b514250c-e36c-4c56-9008-33ab6e9062b7", "name": "夜班", "start_time": "19:00", "due_time": "20:00", "due_day_offset": 0}
    ]
  }
}
```

`schedule`（Schedule）保留旧通用 `mode=shift/day_interval` 与 `slots` 字段的读取兼容；新页面的白夜班选项不代表 API 已移除通用时段能力。当前 API 仍执行以下通用时段校验：

| 字段 | 规则 |
|---|---|
| `mode` | `shift`（自定义班次）或 `day_interval`（每 N 个自然日） |
| `timezone` | 首期只允许 `Asia/Shanghai` |
| `start_date/end_date` | 起始业务日期为周期锚点；结束日期可空，非空须不早于起始日，两端均包含 |
| `excluded_dates` | `string[]`，默认 `[]`，最多 3660 项；每项为合法 `YYYY-MM-DD`，须不早于 `start_date`，且在 `end_date` 非空时不晚于结束日；必须唯一，重复日期返回 400，不能静默去重；按业务日期排除该日全部时段，不移动 `interval_days` 的起始锚点 |
| `interval_days` | `shift` 固定为 1；`day_interval` 为 1～365 的整数；每天即 1，每两天即 2 |
| `slots` | `shift` 为 1～8 个时段；`day_interval` 恰好 1 个时段；`slot_id` 全部唯一 |
| `slot_id/name` | ID 为 UUID，时段改名、调时保留原 ID，新增时段生成新 ID；name 非空且≤50 字符 |
| `start_time/due_time` | 开始/截止钟点必填；`due_day_offset` 为 0 或 1，明确截止时间是否属于次日 |
| 时间窗口 | `due_at` 必须晚于 `opens_at`，且跨度≤24 小时；同一计划的时段不可重叠，包括跨日和相邻有效业务日期；窗口相接允许 |

业务日期 `D` 满足 `D >= start_date`、未超过 `end_date`、`(D-start_date).days % interval_days == 0`，且 `D` 不在 `excluded_dates` 中时有效；对每个时段计算 `opens_at=D+start_time`、`due_at=D+due_day_offset+due_time`，按计划时区解释，不使用提交时间重新起算。排除日期按业务日期而非截止日或提交日判断；例如排除 9 月 25 日时，不生成该日白班和该日开始的夜班，不影响 9 月 24 日开始、跨到 25 日的夜班。

例如“每两天 09:00 前”：`mode=day_interval`、`interval_days=2`、起始日 `2026-09-23`、结束日 `2026-09-30`，唯一时段 `07:00→09:00`、偏移 0，原业务日期为 9 月 23、25、27、29 日；设置 `excluded_dates=["2026-09-25"]` 后仅保留 23、27、29 日，不顺延到 26 日。夜班 `19:00→次日01:00` 使用偏移 1，记录仍归开始日；截止时刻恰好提交算按时。

计划详情返回请求字段及 `id/revision/effective_at/created_by/created_at/updated_at/device_count/active_device_count`；计数分别为关联设备总数、其中当前启用设备数。摘要不含 `device_ids`，其他字段相同。

- 设备及模板版本必须存在，版本须属于指定模板；启用计划时模板不可归档，且至少有一台启用设备。未发布模板不能被绑定。
- 在新页面选择白夜班并保存、预览，再用 PATCH 启用。计划启用、设备重新启用、改周期/设备列表/模板版本，只影响生效时刻及以后开始的新时段；不会补发此前已开始的窗口，也不会修改已生成任务。要参加当日白班/夜班，须在对应的 07:00/19:00 批次前创建并启用；未提前创建并启用的计划不会补到已开放班次，即使尚未到 08:00/20:00 正式开班时间也不补发。
- 旧计划和已有任务不自动改写；旧配置缺少 `excluded_dates` 时按 `[]` 读取，不回写历史配置。旧计划需在新页面重新选择白夜班、保存、预览并启用，才使用新的开窗时间；保留旧自定义开始时间的计划在正常运行时只能等下一次固定批次补建，可能因截止已过而迟检。
- 后端保存计划修订和启停的生效时间，并保存设备启停历史；`effective_at` 为服务端变更时间。计划暂停阻止新的时段任务，已开始任务仍须完成或由维护者取消，不能借暂停抹去漏检。
- 调整 `device_ids/schedule` 时是整个数组/对象替换，不是增量合并；配置变更（包括修改休假日期）不撤销已有任务，不改变已有任务中的设备、模板版本、时段和截止时间等历史快照。
- 同一任务唯一键在多次修订下出现多个合法开窗时，以最早合法 `opens_at` 对应的修订为准，后续调时不再生成同设备/业务日期/slot_id 的第二个任务。例：旧通用时段 08:00 已开窗，08:30 将同一时段推迟到 09:00，仍保留 08:00 对应快照；即使生成器延迟，也必须按生效历史得出同一结果，不以哪个事务先插入决定。
- 同一设备可参加不同用途的多个计划，但同一设备＋模板在两个启用计划的有效日期范围内不得重复配置；即使时段不同也返回 409，白夜班应放到同一计划的 slots。启用与修改均检查，避免重复派检。
- 休假/停线日期通过 `excluded_dates` 显式排除，不自动识别法定节假日；也可暂停未来计划。已生成任务如需免检，仍须显式取消并注明原因，不能通过修改日期范围或休假抹掉历史。

预览请求：`{schedule, device_ids, from_date, to_date}`，配置校验同上（含休假日期数量、唯一性及范围校验），日期跨度≤31 个自然日，设备数量上限同计划；不需要先保存计划。

预览响应：`{timezone, active_device_count, expected_task_count, items:[{business_date, slot_id, slot_name, opens_at, due_at, device_count}]}`，items 为逐时段展开、不按设备复制，最多 248 项，不分页；按 `start_date/end_date`、周期和 `excluded_dates` 过滤后计算条目及任务数。计算按当前设备启用状态假定未来不变，不应用尚未保存计划的启用时刻；只是时间规则演算，不证明任务已生成，也不表示可以补入已开放班次。

### 11.9 应检任务、漏检与统计（设计稿，未实现）

| 接口 | 权限 | 请求与响应 |
|---|---|---|
| **GET** `/tasks` | 查看者 | 分页筛选见下；默认业务日期为今天，按 `due_at` 升序、ID 升序 |
| **GET** `/tasks/{task_id}` | 查看者 | 返回任务详情及完整设备、时段、步骤/SOP/标准图快照，执行端以此为准，不拉取最新模板代替 |
| **PATCH** `/tasks/{task_id}` | 维护者 | 只支持 `{expected_revision, status:"cancelled", reason}`，reason 非空且≤500 字符；仅待完成任务可取消，返回任务详情 |
| **GET** `/statistics` | 查看者 | 对同一筛选全集计算统计，不受分页影响，见下 |

列表字段：`id, revision, plan_id, plan_revision, plan_name, device_id, device_code, device_name, section, line, template_id, template_version_id, template_name, business_date, slot_id, slot_name, opens_at, due_at, status, is_overdue, completed_at, is_late, record_id, cancelled_by, cancelled_at, cancel_reason`。

详情增加 `device_location` 和 `steps`，后者为任务绑定版本的完整步骤对象（含 `step_order` 及 11.10 的 `standard_images`）；列表不携带 SOP 正文和照片数组。任务的编号、名称、位置归属、规则及步骤内容均固定为创建时的历史快照。

- `status` 只取 `pending/completed/cancelled`；完成不代表合格。首期不提供服务端抢占/占用状态，多人可查看同一任务，只有第一份合法最终提交会成功。
- 任务初始 `revision=1`，最终提交或取消成功后递增；逾期派生字段、生成水位变化和幂等回放不递增。取消须检查 `expected_revision`，提交通过任务状态与请求幂等键控制并发，无需客户端提供 revision。
- `is_overdue = status为pending 且 服务端now > due_at`；待完成及取消任务的 `is_late/completed_at/record_id` 为 `null`。完成后 `is_overdue=false`，`is_late` 根据最终提交时间是否超过截止时间计算；非取消任务的三个取消字段为 `null`。取消任务不计入应检分母。
- 截止后仍可提交，但记为迟检；必须提交指定的旧 `task_id`，不自动挪到最新周期。照片客户端时间不能改变迟检判断。
- 服务端 worker 正常仅在每天 `Asia/Shanghai` 的 `07:00`、`19:00` 固定批次及服务启动时执行任务生成；失败后每 5 分钟重试。每次只生成已到 `opens_at` 且本应生成的任务，不预建未来窗口；旧自定义时段不会在其开窗钟点另行触发生成。派检与是否有人打开页面无关；GET 列表、统计和预览不能写库或创建任务。`CHECK_WORKER_INTERVAL_SECONDS` 已废弃，无须设置，不再控制派检频率。
- 后台在启动、固定批次及失败重试时补建停机期间本应生成的任务，依据当时生效的计划修订（含日期范围、休假配置）与设备启停历史，而不是用最新配置回填；暂停/停用期间不生成，也不把未提前创建并启用的计划补到已开放班次。生成唯一键不包含 `plan_revision`，数据库唯一约束防止多进程和重试重复派检。
- 生成器进度持久化。任务和统计响应在信封中增加 `data.generation_checked_through`（已确认完成派检的时间水位）及 `data.generation_delayed`。令 `B` 为按 `Asia/Shanghai` 计算的、不晚于服务端 `now` 的最近一次 07:00/19:00 批次（当天 07:00 前取前一天 19:00）：有水位时，若 `generation_checked_through < B - 12小时`，说明更早批次已漏生成，始终为 true；否则仅当 `generation_checked_through < B` 且 `now - B > 120秒` 才为 true。当前批次的两分钟宽限不会掩盖上一批次的欠账；没有水位时两字段仍为 null/true。水位已覆盖最近批次时，两批次之间不因水位距当前时间超过 120 秒而误报。例：水位为当日 07:00，18:00 查询为 false；19:02:00 尚为 false，19:02:01 仍未覆盖 19:00 批次才为 true。存在延迟时前端显示“应检数据生成中”，不能把空列表当作无人漏检。
- 任务、记录、取消理由禁止硬删除。取消和最终提交均使用事务争用同一任务状态，只有一个成功，失败方返回 409。

列表 `data={total, items, generation_checked_through, generation_delayed}`。`generation_checked_through` 在详情响应中也返回，代表全局生成进度而非单任务时间。

筛选参数：`date_from/date_to`（含首尾，按业务日期而非提交日期）、`plan_id/device_id/template_id/section/line`、`status`、`overdue_only`（默认 false）。日期均省略时取今天，只传一端按该日查询；跨度上限 366 天。`overdue_only=true` 只能与未传 status 或 `pending` 一起使用，否则 400；查询历史漏检需显式传历史日期范围。

统计使用相同日期及资源筛选，但不接受 `status/overdue_only`；返回：

```json
{
  "expected_count": 20,
  "pending_count": 5,
  "overdue_count": 2,
  "completed_count": 15,
  "late_count": 1,
  "pass_count": 12,
  "fail_count": 2,
  "undetermined_count": 1,
  "cancelled_count": 1,
  "completion_rate": 0.75,
  "generation_checked_through": "2026-09-23T07:00:00+08:00",
  "generation_delayed": false
}
```

`expected=pending+completed`，不含 cancelled；overdue 是 pending 的子集，late 是 completed 的子集；pass/fail/undetermined 仅统计 completed 的人工结果且三者之和等于 completed。`completion_rate=completed/expected`，0～1，分母为 0 时返回 `null`，不返回伪造的 100%。尚未开始的未来窗口只在预览中出现，不计入应检数。

### 11.10 图片上传、访问与引用（设计稿，未实现）

| 接口 | 权限 | 请求与响应 |
|---|---|---|
| **POST** `/images` | 标准图需维护者；现场图需执行者 | multipart：`file`、`purpose=standard/evidence`，标准图必传 `template_id`，现场图必传 `task_id`，二者不能同时传 |
| **GET** `/images/{image_id}/content` | 按引用范围授权 | 返回图片二进制，不带信封；不存在/已清理返回 404，无权限返回 403 |
| **DELETE** `/images/{image_id}` | 上传人或管理员，标准图还需维护权限 | 仅删除没有草稿/版本/记录引用的图片；有引用返回 409；成功返回 `null`，不存在返回 404 |

统一图片对象 `ImageMetadata={id, purpose, template_id, task_id, filename, content_type, size_bytes, width, height, content_path, uploaded_by, uploaded_at, expires_at}`；上传接口返回此对象，不适用的 scope ID 为 null；`content_path` 如 `/api/v1/check/images/img_001/content`，不是磁盘路径或永久公开 URL。

模板草稿、发布版本、任务及记录快照的步骤响应保留 `standard_image_ids`，并增加 `standard_images: ImageMetadata[]`；记录详情每步结果保留 `image_ids`，并增加 `images: ImageMetadata[]`，分别与 ID 数组按顺序一一对应。无图片返回空数组；这些元数据对象及 `step_order` 均为只读展示字段，保存草稿/提交结果时只传规定的输入字段，不回传展示对象。

图片建立引用与手工删除、到期清理必须以同一数据库状态进行互斥判定：引用先成功则不能删除；删除先成功则禁止再引用并返回 404。删除操作先提交不可引用的删除状态，再清理实体文件，文件清理失败可重试；不能在未提交删除事务前移除文件，也不能仅凭一次“无引用”查询就删除。

- 仅接收真实可解码的 JPEG/PNG/WebP；单张≤10 MiB、解码后≤4000 万像素，不只检查扩展名/MIME。非法图片返回 400，超出大小/像素上限返回 413；首期不收 SVG、GIF、HEIC 和任意远程图片 URL。
- 服务端生成存储名，流式限额接收并验证内容，失败不留下可访问半成品；图片一经上传不允许原地覆盖。返回适配 MIME 的内容和 `X-Content-Type-Options: nosniff`。
- 标准图只能上传到可编辑模板，草稿可被不同维护者在双端继续编辑；未发布标准图仅维护者可读，被发布版本引用后查看者及执行者可读。
- 现场图只能上传到待完成任务，上传和提交人必须是同一用户，且图片归属必须与提交的 `task_id` 一致；提交前只有上传人和管理员能读，提交后点检记录读者能读。
- 草稿、版本、记录引用的图片不自动清理；未被这些对象引用的上传按保留期清理（默认 7 天，可由管理员在 `.env` 配置 `CHECK_IMAGE_RETENTION_DAYS` 调整，重启生效；后台 worker 的图片清理独立于 07:00/19:00 派检批次计时，默认每日一次，即每 24 小时执行一次，保留 `CHECK_IMAGE_CLEANUP_INTERVAL_HOURS` 调整清理间隔）。`expires_at` 表示仍未引用时的预计清理时间，已引用图片不受该时间限制；过期图片需重新上传，不能作为提交依据。
- Web 使用带 Authorization 的请求获取 Blob 再展示，安卓图片加载器同样带 Header；不把 Access Token 拼进 URL，也不通过公开静态目录绕过图片鉴权。
- 同一标准图可在所属模板的多个步骤/版本复用；现场图不得跨任务引用，也不能重复用于同一份提交的多个步骤。上传失败可单张重试，最终提交只携带已成功上传的 ID。

### 11.11 最终提交与记录查询（设计稿，未实现）

| 接口 | 权限 | 请求与响应 |
|---|---|---|
| **POST** `/tasks/{task_id}/submissions` | 执行者 | 下述 Body；原子生成记录并完成任务，返回 `{task_id, record_id, task_status, submitted_at, is_late, overall_result}` |
| **GET** `/records` | 查看者 | 分页，按 `submitted_at` 倒序、ID 升序；筛选见下；返回记录摘要 |
| **GET** `/records/{record_id}` | 查看者 | 返回不可变的原始记录、任务快照、每步标准图/现场图及人工判定 |

```json
{
  "client_request_id": "26d8b3f5-ed3c-46b9-93ed-d588d2f79cf6",
  "source": "android",
  "results": [
    {
      "step_id": "e0909c68-2619-4e55-859f-93d516395c61",
      "result": "pass",
      "note": null,
      "image_ids": ["img_evidence_001"],
      "captured_at": "2026-09-23T08:25:00+08:00"
    }
  ]
}
```

- `client_request_id` 必填 UUID；同一用户的该 ID 全局唯一并随记录长期保存。相同任务和规范化后的相同请求重复提交，返回首次成功的相同结果、不新增记录；同一 ID 用于不同任务或不同内容返回 409。幂等回放先于“任务已完成”的冲突检查，但仍须通过登录与记录访问鉴权。
- `source` 为 `web/android`，仅作客户端来源标记，不用于权限判定；`captured_at` 可为 null，是客户端声明时间，不是可信的按时点检证明。
- `results` 必须恰好覆盖任务版本的所有步骤，不能缺步、重复或夹带其他步骤；每步 `result=pass/fail/undetermined`，`note` 可空且≤2000 字符，fail/undetermined 时必填原因。
- 每步 `image_ids` 数量介于该步骤的 `min_photo_count` 与 10 之间，ID 不重复，且符合 11.10 的所有权、用途、任务归属和可用性校验；不能传标准图冒充现场证据。
- `overall_result` 由后端汇总：任一步 fail 则 fail；否则存在 undetermined 则 undetermined；全部 pass 才 pass。三种结果都会完成任务，“是否点检”与“是否合格”独立。
- `submitted_at` 取服务端成功受理并在事务内完成任务的时间；客户端不得传 `employee_id/submitted_at/overall_result/is_late`。记录保存提交人工号与姓名快照。
- 数据库必须同时约束 `record.task_id` 唯一及 `(submitted_by, client_request_id)` 唯一；校验步骤、绑定图片、写记录、更新任务在同一事务完成，失败不得留下半完成任务。
- 别人已完成、已取消或非可提交状态返回 409；已经生成的旧任务不因设备停用或计划暂停而拒绝补检。不同幂等键竞争同一任务时，第一份事务成功，其余返回 `TASK_ALREADY_COMPLETED`，不得覆盖证据；同用户同键同内容的并发重试适用成功回放，同键不同内容返回 `IDEMPOTENCY_CONFLICT`。
- 首期不提供修改/删除最终记录或失败后覆盖重交接口。误检、更正、复检及复核需要独立追加式业务设计，不能直接 UPDATE 原记录或借新请求 ID 绕过每任务一条记录约束。

记录摘要字段：`id, task_id, plan_id, plan_name, device_id, device_code, device_name, section, line, template_id, template_version_id, template_name, business_date, slot_id, slot_name, due_at, submitted_by, submitted_by_name, submitted_at, source, is_late, overall_result`。

详情额外返回 `client_request_id`、`task_snapshot` 及 `results`。`task_snapshot={task_id, plan_id, plan_revision, plan_name, device_id, device_code, device_name, device_location, section, line, template_id, template_version_id, template_name, business_date, slot_id, slot_name, opens_at, due_at, steps}`，仅含固定任务内容，不含动态状态/生成水位；steps 含当时的 SOP、标准和 `standard_images`。`results` 保留逐步提交字段并补充 11.10 定义的 `images`；图片原文件仍通过鉴权内容接口访问，不返回服务器磁盘路径。

记录筛选支持 `date_from/date_to`（业务日期，默认及跨度规则同任务）、`plan_id/device_id/template_id/section/line/submitted_by`、`overall_result`、`is_late`。查询只有已完成记录，**漏检必须查询 tasks/statistics，不能由 records 列表推断**。

### 11.12 错误、双端协作与交付边界（设计稿，未实现）

新版沿用失败信封，并允许 `data={error_key, field_errors?, current_revision?, existing_record_id?}`；`field_errors` 是 `{field, message}` 数组，使用 `results[0].image_ids` 等字段路径。只在调用人有访问权限时返回冲突资源 ID，不泄露其他业务数据。

| HTTP / code | error_key 示例 | 处理 |
|---|---|---|
| 400 / 400 | `VALIDATION_ERROR`、`INVALID_SCHEDULE`、`INCOMPLETE_STEPS`、`IMAGE_SCOPE_MISMATCH` | 显示字段错误，不盲重试 |
| 401 / 现有认证业务码 | 沿用认证响应，不强制有 error_key | 刷新令牌后重试，失败则登录 |
| 403 / 1007 | `PERMISSION_DENIED` | 权限不足 |
| 404 / 404 | `RESOURCE_NOT_FOUND` | 资源不存在、版本归属不符或图片已清理 |
| 409 / 409 | `REVISION_CONFLICT`、`DEVICE_CODE_EXISTS`、`PLAN_CONFLICT`、`IMAGE_IN_USE` | 刷新数据或修改配置 |
| 409 / 409 | `TASK_ALREADY_COMPLETED`、`TASK_CANCELLED`、`IDEMPOTENCY_CONFLICT`、`INVALID_STATE` | 不覆盖已完成任务，不重复造记录 |
| 413 / 413 | `IMAGE_TOO_LARGE` | 降低图片文件大小或像素后重传 |
| 503 / 503 | `SERVICE_UNAVAILABLE` | 暂时不能可靠写入，保留本地数据后重试，不能返回成功占位结果 |

协作示例：

1. Web 创建模板、保存草稿并记录返回的 `revision`；安卓 GET 同一模板，拍摄标准图后整体保存草稿；Web 再次编辑必须基于最新 revision，冲突时由用户合并，不静默覆盖。
2. 维护者发布版本，批量登记有编号的设备，建立暂停状态计划，预览日期/跨日截止时间后启用。
3. 后台生成应检任务；执行者在任一端读取任务快照、逐步操作、上传证据，再一次性最终提交；安卓可保留本地未提交照片以便上传重试，但本设计不承诺断网时完成服务端点检。
4. Web 使用任务/统计看未检和迟检，使用记录详情对照当时的 SOP、标准图和实际图，不因后来修改模板而改变历史。

存储与上线要求：新版业务元数据设计为项目现有 SQL Server 持久化，图片单独存储；需要新表、事务/唯一约束、生成器、权限和双端调用实现后才可上线。11.4～11.13 全部是待实现契约，直接访问尚未注册的新路径当前可能返回 404，不应写成“已返回 501”。

旧 10 个端点本轮不改、不重定向，也不自动向新版双写；旧 JSON 缺少设备、计划和周期，不能直接当作新任务的完成记录。未来切换时单独确认旧数据保留/只读展示及旧安卓升级方案，不能推测设备归属后静默迁移。前端 `Inspection.ts` 当前引用的 11.1～11.3 仍对应旧契约。

### 11.13 后续 AI 与邮件扩展边界（未设计为可调用端点）

- AI 输入使用记录绑定的 SOP、验收标准、标准图及现场图快照；由后端选取经批准的模型服务，不由客户端任意指定模型 URL，也不自动向第三方上传厂内照片。
- AI 异步运行，结果至少区分合格、不合格、无法判断及调用失败；独立保存模型/提示词版本、判定依据和执行时间，不覆盖原始人工结果。调用失败不得解释成合格，人工复核也应追加留痕。
- 邮件需求包括到期提醒、逾期未检、异常结果和周期汇总；未来由服务端后台触发，不由打开页面触发。计划收件人、通知开关、频率及工号到邮箱映射尚需另行设计，首期不接受虚假的 `notify_enabled/ai_enabled` 字段。
- 可复用现有 `app.core.mail.send_mail` 的投递适配，但不能把公司接口受理当作实际送达；邮件宜只含简短摘要与内网记录入口，图片留在鉴权详情页。需持久化发送状态、重试及业务去重，不能仅用进程内定时器防重。
- 上述扩展不计入首期接口，不影响人工点检闭环；正式接入前补充各自请求/响应、权限、复核和通知防重复规则。

---

## 十二、应用商店资源（/api/v1/appstore）

内部应用商店：面向开发者与非开发者的软件上传/下载平台，支持软件版本迭代展示，
并为开发者提供客户端软件内检测新版本的更新接口。

> 📁 存储与知识库同构：应用元数据与版本记录读写 SQL Server 表 `AppStore_Information`（fileId 为应用主键），
> 文件实体存 `{APPSTORE_STORAGE_DIR}/apps/{appId}/{versionId}`；`.env` 的 `APPSTORE_STORAGE_DIR`
> 配置存储根目录（默认 `storage/appstore`），启动时自动创建。

> 🔒 鉴权：列表/上传/删除需登录（`Authorization: Bearer <access_token>`），上传人（工号/姓名）一律从 Token 提取；
> **检查更新与下载两个端点免登录**，供客户端软件直接调用。删除仅限上传人本人或管理员。

> 📦 文件格式：仅允许 `.exe` / `.apk` / `.zip` / `.7z`（可执行文件与压缩包），按扩展名校验，非法格式返回 400。

### 12.1 端点清单

| 接口 | 说明 |
|---|---|
| **GET** `/api/v1/appstore/apps?type=&page_number=&page_size=` | 应用列表（聚合最新版本信息，见 12.2） |
| **POST** `/api/v1/appstore/apps` | 上传新应用（multipart，含首个版本，见 12.3） |
| **POST** `/api/v1/appstore/apps/chunks` | 上传新应用分片（大文件，见 12.9） |
| **POST** `/api/v1/appstore/apps/chunks/{fileId}/complete` | 合并分片并创建新应用（见 12.9） |
| **POST** `/api/v1/appstore/apps/{appId}/versions` | 上传新版本（multipart，见 12.4） |
| **POST** `/api/v1/appstore/apps/{appId}/versions/chunks` | 上传新版本分片（大文件，见 12.9） |
| **POST** `/api/v1/appstore/apps/{appId}/versions/chunks/{fileId}/complete` | 合并分片并创建新版本（见 12.9） |
| **GET** `/api/v1/appstore/apps/{appId}/versions` | 版本迭代历史（分页，见 12.5） |
| **GET** `/api/v1/appstore/apps/{appId}/download?version=` | 下载指定版本（缺省最新，文件流，见 12.6） |
| **GET** `/api/v1/appstore/apps/{appId}/latest` | 检查更新（免登录，供客户端软件调用，见 12.7） |
| **DELETE** `/api/v1/appstore/apps/{appId}` | 删除应用及全部版本 |
| **DELETE** `/api/v1/appstore/apps/{appId}/versions/{versionId}` | 删除单个版本 |

### 12.2 应用列表

- **GET** `/api/v1/appstore/apps?type=&page_number=&page_size=`
- `type`（默认 `all`）：`all` 全部应用；`personal` 我上传的应用（按登录用户工号过滤）；非法值返回 400
- 响应：`data = { "total": n, "items": [...] }`，按最新版本上传时间倒序；单条应用结构：

```json
{
  "app_id": 1, "name": "应用名称", "description": "应用描述",
  "filetype": "exe",
  "latest_version": "1.2.0", "latest_version_info": "修复若干问题", "latest_version_id": 12,
  "size": "12.5MB", "version_count": 3, "download_count": 120,
  "user": "工号", "username": "姓名", "section": "课别",
  "upload_time": "2026-08-19 09:00:00", "update_time": "2026-08-19 09:00:00"
}
```

- `size` 为最新版本格式化字符串（同知识库契约）；`upload_time` 首次上传时间，`update_time` 最新版本上传时间

### 12.3 上传新应用

- **POST** `/api/v1/appstore/apps`
- multipart 字段：

| 字段 | 必填 | 说明 |
|---|---|---|
| `file` | ✅ | 安装包/压缩包，仅 `.exe`/`.apk`/`.zip`/`.7z`，上限 2GB（流式接收） |
| `name` | ✅ | 应用名称（≤30 字符，不得含 `/\:*?"<>|`，全局唯一） |
| `version` | ✅ | 首个版本号，`x.y.z` 格式（见 12.8） |
| `version_info` | — | 版本说明（≤500 字符） |
| `description` | — | 应用描述（≤200 字符） |

- 上传人工号/姓名取自登录 Token；响应：`data = { "app_id": 1, "name": "...", "version": "1.0.0" }`
- 应用重名 / 版本号格式非法 / 文件格式不支持返回 400

### 12.4 上传新版本

- **POST** `/api/v1/appstore/apps/{appId}/versions`
- multipart 字段：`file`（必填，格式同 12.3）、`version`（必填）、`version_info`（可选）
- **版本号必须大于当前最新版本**（按 12.8 逐段数值比较），否则返回 400；应用不存在返回 404
- 响应：`data = { "app_id": 1, "version": "1.3.0", "size": "13.1MB" }`

### 12.5 版本迭代历史

- **GET** `/api/v1/appstore/apps/{appId}/versions?page_number=&page_size=`
- 响应：`data = { "total": n, "items": [{ "version_id": 12, "version": "1.2.0", "version_info": "...", "size": "12.5MB", "download_count": 30, "user": "工号", "username": "姓名", "upload_time": "..." }] }`，按上传时间倒序

### 12.6 下载

- **GET** `/api/v1/appstore/apps/{appId}/download?version=1.2.0`
- `version` 缺省下载最新版本；成功返回文件流（响应带原始文件名），每次下载累加该版本 `download_count`
- 应用/版本不存在返回 404

### 12.7 检查更新（开发者软件更新接口）

- **GET** `/api/v1/appstore/apps/{appId}/latest`
- **免登录**，供客户端软件集成：软件内携带自身 `app_id` 请求本端点，对比本地版本与 `latest_version`（按 12.8 比较），发现新版本时引导用户通过 `download_url` 下载更新
- 响应：

```json
{ "code": 200, "message": "请求成功",
  "data": {
    "app_id": 1, "name": "应用名称",
    "latest_version": "1.2.0", "version_info": "修复若干问题",
    "size": "12.5MB", "download_url": "/api/v1/appstore/apps/1/download",
    "upload_time": "2026-08-19 09:00:00"
  } }
```

- 应用不存在返回 404；`download_url` 为相对 Base URL 的绝对路径，同样免登录

### 12.8 版本号与文件格式约定

- 版本号统一 `x.y.z`（如 `1.0.0`、`2.10.3`，各段为非负整数）；比较时逐段数值比较，上传的新版本必须严格大于当前最新版本
- 文件格式白名单 `.exe`/`.apk`/`.zip`/`.7z`，按扩展名校验；`filetype` 存不含点的扩展名

### 12.9 分片上传（大文件，与知识库 10.3 同构）

- 适用场景：大文件（前端约定 >500MB 时自动切换分片模式，每片 10MB，可穿透反向代理请求体限制）
- 流程：`POST chunks` 逐片上传 → 全部就绪后 `POST complete` 合并入库；`fileId` 为前端生成的临时 UUID
- **POST** `/api/v1/appstore/apps/chunks`（新应用）与 **POST** `/api/v1/appstore/apps/{appId}/versions/chunks`（新版本）：
  multipart 字段 `chunk`（分片文件）、`fileId`、`chunkIndex`（从 0 起）、`totalChunks`（驼峰命名，沿用知识库契约）
  分片序号越界返回 400；新版本分片的应用不存在返回 404
- **POST** `/api/v1/appstore/apps/chunks/{fileId}/complete`（新应用）Body（JSON）：

```json
{
  "filename": "安装包.exe", "total_chunks": 61,
  "name": "应用名称", "version": "1.0.0",
  "version_info": "版本说明（可选）", "description": "应用描述（可选）"
}
```

- **POST** `/api/v1/appstore/apps/{appId}/versions/chunks/{fileId}/complete`（新版本）Body（JSON）：
  `filename`、`total_chunks`、`version`（必须大于当前最新）、`version_info`（可选）
- 响应与 12.3 / 12.4 一致；分片不存在返回 404，分片不完整返回 400（附缺失序号）
- 元数据校验（重名/版本号/文件格式）在 complete 阶段执行，失败返回 400 且不产生孤儿记录；合并文件超 2GB 上限返回 400

---

## 十三、邮件反馈资源（/api/v1/feedback）

> ❌ **本模块尚未实现**：契约已定义（见下方），待建立 `feedback_api.py` 路由并注册到 `main.py`。
> 实现后将通过公司内部邮件接口（`SMTSmartTowerAPI.SendMail`）发送反馈邮件给系统管理员。

> 🔒 鉴权：需登录（`Authorization: Bearer <access_token>`）；反馈人信息从 Token 提取。

### 13.1 提交反馈

- **POST** `/api/v1/feedback`
- Body（JSON）：

```json
{
  "type": "feature",
  "title": "需求标题",
  "content": "需求描述内容"
}
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `type` | string | ✅ | 反馈类型：`feature`（功能需求）/ `bug`（Bug 报告）/ `other`（其他建议） |
| `title` | string | ✅ | 反馈标题（≤50 字符） |
| `content` | string | ✅ | 反馈内容（≤500 字符） |

- 收件人由后端配置（默认发送给系统管理员列表）
- 邮件标题格式：`【功能需求】/【Bug 报告】/【其他建议】 + title`
- 邮件正文包含：反馈内容 + 反馈人信息（工号/姓名）+ 反馈时间
- 成功响应：

```json
{
  "code": 200,
  "message": "反馈已发送",
  "data": null
}
```

- 失败：400（参数校验失败）/ 500（邮件发送失败）

### 13.2 后端实现说明（供开发参考）

后端调用公司内部邮件 API 的方式（参考 `MailTool.py`）：

```python
# 构造邮件参数
mail_params = {
    'msg': '邮件正文（HTML 格式）',
    'title': '邮件标题',
    'users': '收件人邮箱，逗号分隔'
}

# 调用公司内部邮件接口
api_message = {
    'assemblyName': 'SMTSmartTowerAPI',
    'className': 'SMTSmartTowerAPI.SendMail',
    'sender': 'auto',
    'arguments': mail_params
}
# 通过 HTTP GET 请求发送邮件
```

---

## 十四、接口速查总表（现有接口与设计稿分列）

| 模块 | 端点 | 状态 |
|---|---|---|
| Auth | POST `/auth/login`、POST `/auth/refresh`、POST `/auth/logout` | ✅ |
| Users | GET `/users/me`、DELETE `/users/{userId}/tokens`、GET `/users`、POST `/users`、PATCH `/users/{userId}/grants`、PUT `/users/me/password`、GET `/users/{userId}/record-summary`、PATCH `/users/{userId}/status` | ✅ |
| Inquiries | GET `/inquiries`、POST `/inquiries/search`、POST `/inquiries/ids/parse`、GET `/inquiries/filters`、GET `/inquiries/{id}` | ✅ |
| Files | GET `/files`、POST `/files/batch-download`、POST `/files/batch-download-by-query`、GET `/files/jobs/{id}`、GET `/files/jobs/{id}/download`、GET `/files/markdown/{name}` | ✅ |
| Samples | CRUD 5 端点 + import / export / template / expiring，共 9 端点 | ✅ |
| Glasses | 9 个端点（见第七节） | ⚠️ 501（待 Glass 表迁移） |
| Production | GET/PUT `/production/targets` | ✅ |
| Production | GET `/production/cards`、`/output`、`/downtime` | ⚠️ 501（待 MES 表迁移） |
| ICT | standards 查/导出/上传/删除 + models + stations + filters，共 7 端点（上传/删除自动发邮件） | ✅ |
| Knowledge | files 列表/上传/分片/合并/下载/删除 + usage，共 7 端点 | ✅ |
| Inspection（旧版） | inspections / records / items / steps，共 10 端点，见 11.1～11.3 | 已实现，保留旧契约 |
| Check（新版） | `/check` 下设备、模板版本、计划、任务、图片、记录与维护授权，见 11.4～11.12 | 设计稿，未实现、未注册；AI/邮件仅为后续方向 |
| AppStore | apps 列表/上传/删除 + versions 上传/历史/删除 + download/latest，共 8 端点 | ⚠️ 501（待 AppStore 表与存储目录就绪） |
| Feedback | POST `/feedback` | ❌ 未实现（契约已定义，待开发） |

> 所有路径省略前缀 `/api/v1`。

---

## 十五、待实现说明

以下前四项为原有待实现清单，本轮未逐项复核其状态；新增开班点检设计列于第五项，不能按本文旧统计认定新版已上线：

1. **生产数据三端点**（cards/output/downtime）：待 MES 产量数据表迁移到本项目数据库
2. **玻璃整组**：待 Glass 数据表模型迁移（契约与 Schema 已完整，见第七节）
3. **应用商店整组**：待 AppStore 元数据表建立与存储目录配置（契约与 Schema 已完整，见第十二节）
4. **邮件反馈**（POST `/feedback`）：契约已定义（见第十三节），待建立路由与邮件发送逻辑
5. **新版开班点检**（`/api/v1/check`）：11.4～11.12 已定义首期契约，待数据库、文件存储、权限、后台派检及双端实现；11.13 的 AI/邮件端点尚未定稿

其余模块数据层说明（供运维参考）：

- ICT / 生产目标值：ICT 标准数据读写 SQL Server 表 `ICT_Cal`；生产目标值 `static/TargetSetting_{ZDH|SDX}.xlsx`
- 知识库：元数据读写 `Knowledge_Information` 表，文件实体存 `{KNOWLEDGE_STORAGE_DIR}/files/{ID}`（根目录由 .env 配置，temp 为分片暂存）
- 旧版日常点检：`storage/inspection/data.json`；新版拟使用 SQL Server 元数据和独立图片存储，本轮未迁移旧数据
- 依赖提示：Excel 能力依赖 `openpyxl`，multipart 依赖 `python-multipart`
