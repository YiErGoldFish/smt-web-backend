# FastAPI 架构设计教学（Flask → FastAPI 迁移视角）

> 本文档结合本项目（SMT_WEB）的真实代码编写，每一条原则都对应项目中已落地的实现或本次修复的反面案例。
> 目标：让你理解 FastAPI "怎么样架构最合理"，以及哪些通用设计值得在所有项目中复用。

---

## 1. 心智模型转变：Flask vs FastAPI

| 维度 | Flask 思维 | FastAPI 思维 |
|------|-----------|-------------|
| 参数校验 | 手动 `request.json` + if 判断 | 函数签名声明 Pydantic 模型，框架自动校验 |
| 公共逻辑 | `before_request` 钩子、装饰器 | **依赖注入 `Depends()`**（核心差异） |
| 错误返回 | 每个视图手动 `jsonify` | 抛异常 + 全局异常处理器统一出口 |
| 文档 | 手写 / flask-swagger 插件 | 类型注解自动生成 OpenAPI，**签名即契约** |
| 异步 | 默认同步 | `async def` + `await`，漏写 await 不会报错但逻辑不执行 |

**最重要的认知**：FastAPI 的函数签名不是普通 Python 签名，它是**对外 API 契约**。
签名里出现的每个东西（参数类型、`Depends`、默认值）都会被解析成接口行为并写进 OpenAPI 文档。
本项目踩过的坑：`get_filetypes(response: ApiResponse = Depends())` —— 把响应模型当依赖注入，
FastAPI 把 `ApiResponse` 的 `code`、`message` 字段解析成了**必填查询参数**，接口契约直接损坏。

---

## 2. 推荐分层架构（本项目已采用）

```
app/
├── main.py               # 应用装配：只做"注册"，不写业务
├── core/                 # 基础设施层（无业务语义）
│   ├── config.py         #   配置（pydantic-settings）
│   ├── context.py        #   零依赖上下文变量（ContextVar）★ 本次新增
│   ├── logging.py        #   统一日志（loguru）
│   ├── middleware.py     #   请求日志中间件
│   ├── rate_limit.py     #   限流中间件
│   ├── auth.py           #   Token 签发/验证（纯技术）
│   ├── response.py       #   统一响应信封 ApiResponse
│   └── exceptions_handler.py  # 全局异常处理器
├── models/               # 数据层：ORM 模型（表结构）
├── schemas/              # 契约层：请求/响应/异常的 Pydantic 模型
├── services/             # 业务层：业务逻辑，唯一允许碰数据库的地方
├── routers/              # 路由层：只做参数接收 → 调用 service → 返回信封
└── dependencies/         # 依赖注入：DB 会话、当前用户、分页参数
```

### 依赖方向规则（架构的"宪法"）

```
routers → services → models
   ↓          ↓
schemas / dependencies / core
```

- **单向依赖**：上层可以 import 下层，下层永远不能 import 上层。
  `core/` 是最底层基础设施，理想情况下不 import 项目内任何模块。
- **路由层薄、服务层厚**：路由函数里不应出现 SQL、`select()`、事务提交；
  业务逻辑全部放 service，这样 service 可以被测试、被其他入口复用。
- **契约即 Schema**：进出的数据结构必须有 Pydantic 模型定义，
  禁止在路由里手拼 dict 返回（`return {"message": "Hello, World!"}` 是反面教材）。

### 循环导入的解法（本次修复）

原来 `logging.py` 导入 `middleware.request_id_context_var`，`middleware.py` 又导入 `logging.logger`，
形成循环，仅靠导入顺序侥幸运行。

**通用解法：把被双方共享的"叶子定义"抽到零依赖模块。**
```python
# app/core/context.py —— 不 import 项目内任何模块
from contextvars import ContextVar
request_id_context_var: ContextVar[str] = ContextVar("request_id", default="")
```
logging 和 middleware 都从 context 导入，环就断开了。
**经验**：出现循环导入几乎总是设计问题（共享状态放错了位置），不要用"调整导入顺序"绕过。

---

## 3. 依赖注入（Depends）：FastAPI 最值得掌握的特性

### 3.1 三种典型用法（本项目都有）

```python
# ① 生成器依赖：资源生命周期管理（数据库会话）
async def get_db():
    async with async_session() as session:
        yield session          # 请求结束后自动关闭，不用手写 try/finally

# ② 可调用对象依赖：服务类注入（本项目模式）
class UserService:
    def __init__(self, db: AsyncSession = Depends(get_db)):  # 依赖可以嵌套依赖
        self.db = db

@router.get("/items")
async def get_items(service: UserService = Depends()):       # Depends() 不传参 = 实例化该类
    ...

# ③ 纯函数依赖：认证、分页
async def get_current_user(token: str = Depends(oauth2_scheme)) -> dict: ...
def get_page_params(page_number: int = Query(1, ge=1), ...) -> PaginationParams: ...
```

### 3.2 为什么这比 Flask 的 g / before_request 好

- **作用域清晰**：依赖的输入输出都写在签名里，可测试（用 `dependency_overrides` 一键替换）。
- **可组合**：`get_current_user_info` 依赖 `get_current_user`，形成依赖树，框架自动解析并缓存（同一请求内只执行一次）。
- **权限控制就是依赖**：
  ```python
  # 推荐模式：把权限检查做成依赖，而不是在每个路由里写 if
  async def require_admin(user: CurrentUser = Depends(get_current_user_info)):
      if not user.is_admin:
          raise BusinessException(code=ErrorCode.USER_NOT_PERMISSION, message="无权限", status_code=403)
      return user

  @router.post("/revoke-all")
  async def revoke_all(admin: CurrentUser = Depends(require_admin)): ...
  ```

### 3.3 Depends 的红线

- **Pydantic 响应模型绝对不能写进 `Depends()`**——它的字段会变成必填查询参数。
  响应模型只有两个正确位置：`return` 的值，或路由装饰器的 `response_model=`。
- 依赖里不要做与请求无关的重操作（如首次调用时生成 RSA 密钥文件），副作用应放到启动阶段。

---

## 4. 中间件 vs 异常处理器：理解请求处理栈（本次修复的核心教训）

ASGI 应用是洋葱模型，FastAPI 的栈大致是：

```
请求 → ServerErrorMiddleware          ← 最外层兜底（未被捕获异常 → 500）
     → 自定义中间件（add_middleware）  ← 你的限流/日志中间件在这里
     → ExceptionMiddleware            ← @app.exception_handler 注册的处理器在这里
     → Router / 依赖注入 / 端点函数
```

**关键结论：在中间件里 `raise HTTPException`，异常不会经过你注册的异常处理器**，
它位于 ExceptionMiddleware 之外，会一路冒泡到 ServerErrorMiddleware 变成裸 500。

本项目限流中间件原来就是 `raise HTTPException(429)`，客户端实际收到 500。修复方式：

```python
# 中间件拒绝请求的正确姿势：直接构造响应返回
return JSONResponse(
    status_code=429,
    content=ErrorResponse(code=429, message="请求过于频繁，请稍后再试").dict(),
)
```

### 中间件注册顺序

`add_middleware` **后注册的在外层**（先执行）。本项目顺序：
CORS（最先，保证预检请求不被限流/日志干扰）→ 请求日志 → 限流。
设计时问自己：这个中间件的判断是否应该在日志之前/之后执行？

### 中间件里的共享状态要当心

限流的 `_requests` 字典是进程内状态，有两个通用教训：
1. **必须有过期回收机制**，否则内存无界增长（本次已加惰性清理）；
2. **多 worker 部署时进程内状态不共享**，生产环境限流/会话应放 Redis。

---

## 5. 错误处理：单一出口 + 语义正确的状态码

### 5.1 三级异常体系（本项目已实现，是推荐模式）

```python
BusinessException            # 业务可控异常 → 自定义 code/message/status_code
RequestValidationError       # 参数校验失败 → 400 + 错误明细
StarletteHTTPException       # 404/405 等 HTTP 错误
Exception                    # 兜底 → 500，详情只进日志，不返回给客户端
```

所有出口都返回同一信封 `{code, message, data}`，前端只需要一套解析逻辑。

### 5.2 本次修复的契约问题：HTTP 状态码必须有语义

```python
# 反例：认证失败返回 fail(...) → 序列化成 HTTP 200，前端 axios 无法按状态码拦截
return fail(code=ErrorCode.TOKEN_ERROR, message="未提供刷新令牌")

# 正例：抛业务异常，由全局处理器返回真正的 401
raise BusinessException(code=ErrorCode.TOKEN_ERROR, message="未提供刷新令牌，请重新登录", status_code=401)
```

**规则**：
- 成功 → 200；认证失败 → 401；权限不足 → 403；参数错误 → 400；资源不存在 → 404。
- 业务错误码（1001/1002...）放在响应体的 `code` 里做细分，**HTTP 状态码负责粗分类**，两者不能互相替代。
- `fail()` 只适合"业务意义上的失败但协议层仍算成功"的少数场景；拿不准就抛异常。

### 5.3 同一行为必须有同一契约（DRY 到函数级）

原来 `login` 签发的 Token 含 `section` 且 strip，`refresh` 重签时漏了 `section`、没 strip，
导致用户刷新令牌后权限判断和数据查询全部失效。修复：

```python
# app/services/user_service.py —— 唯一入口，login/refresh 共用
def build_token_data(user: User) -> dict:
    return {
        "sub": user.USERID,
        "username": user.USERNAME.strip() if user.USERNAME else None,
        "grant": user.USERGRANT.strip() if user.USERGRANT else None,
        "section": user.USERSECTION.strip() if user.USERSECTION else None,
    }
```
**通用原则：两处以上的相似逻辑，抽成一个函数。契约的每个"生产点"都可能漂移，生产点越少越安全。**

---

## 6. 配置管理：pydantic-settings 最佳实践

```python
class Settings(BaseSettings):
    DB_HOST: str                 # 无默认值 = 必填，缺失时启动即报错（fail-fast）
    JWT_ALGORITHM: str = "RS256" # 有默认值 = 可选项
    CORS_ORIGINS: str = "*"
```

本项目采用的通用规则：
1. **一切可变的都进 `.env`**，代码里不出现魔法值（原来 `ALGORITHM = "RS256"` 硬编码，
   改 `.env` 不生效，属于配置与行为漂移，本次已修复为 `settings.JWT_ALGORITHM`）。
2. **不要留死配置**：声明了却没人读的配置（原 `JWT_SECRET_KEY`）会误导维护者，本次已删除。
3. **单例获取**：`@lru_cache` + `get_settings()`，全应用共用一个实例。
4. **敏感值不进版本库**：生产环境凭据应由环境变量/密钥服务注入，`.env` 只放开发值。

---

## 7. 日志：统一入口 + 脱敏 + 请求串联

三个通用设计，本项目全部具备：

1. **统一入口**：全项目只用 `from app.core.logging import logger`。
   禁止 `print()`（原来 `sample_service` 用 print 打查询结果，已修复）；
   禁止函数内 `from loguru import logger` 局部导入——看起来一样，但绕过了你配置的 sink/过滤器。
2. **request_id 串联**：中间件生成 → 存 ContextVar → 日志过滤器自动附加。
   异步环境下 ContextVar 随任务传递，这是 Flask 时代 `g` 对象的正确替代品。
3. **脱敏是架构责任，不是自觉问题**：本次修复在中间件加了 `SENSITIVE_PATHS` 白名单，
   登录/刷新接口的请求体不再落盘。**密码、Token、身份证号等字段永远不允许出现在日志里。**
   同理：不要直接打印 ORM 对象（`logger.info(f"结果: {user}")` 的 repr 会带出密码字段），只打 ID。

---

## 8. 异步正确性（Flask 迁移者最容易踩的坑）

```python
# 反例：漏写 await —— 不报错，只得到从未执行的协程对象（本次修复的 sample 接口）
data = service.get_sample(section)      # data 是 coroutine，数据库根本没查

# 正例
data = await service.get_sample(section)
```

规则清单：
- `async def` 里调用另一个 `async def`，**必须 `await`**；IDE 提示 "coroutine never awaited" 要当成错误对待。
- 路由用 `async def` 时，内部不能调用阻塞库（如 `requests`、同步 DB 驱动），会卡死事件循环；
  本项目用 `aioodbc` + SQLAlchemy AsyncSession，是正确搭配。
- 纯 CPU 或必须用同步库的场景，路由可以写普通 `def`，FastAPI 会自动丢进线程池。

---

## 9. 本次架构修复清单（对照学习）

| # | 修复 | 文件 | 对应原则 |
|---|------|------|---------|
| 1 | 抽取零依赖 `context.py`，解除 logging↔middleware 循环导入 | `app/core/context.py` | §2 依赖方向 |
| 2 | 限流超限改为直接返回 429 响应 + 状态惰性回收 | `app/core/rate_limit.py` | §4 中间件栈 |
| 3 | `build_token_data()` 统一 login/refresh 的 Token 载荷 | `app/services/user_service.py` | §5.3 单一生产点 |
| 4 | refresh 缺 Cookie / 无权限改为抛异常返回 401/403 | `app/routers/user_api.py` | §5.2 状态码语义 |
| 5 | 移除 `Depends(ApiResponse)` 误用，端点统一走 `success()` 信封 | `app/routers/inquire_api.py` | §1 签名即契约 |
| 6 | sample 接口补 `await`，服务层返回数据替代 print | `app/routers/sample_api.py`、`app/services/sample_service.py` | §8 异步、§7 日志 |
| 7 | CORS 白名单配置化，通配符与凭据互斥；登录/刷新请求体日志脱敏 | `app/main.py`、`app/core/middleware.py` | §6、§7 |
| 8 | 删除死配置 `JWT_SECRET_KEY`，接入 `JWT_ALGORITHM`；`exp` 缺失的 Token 一律拒绝 | `app/core/config.py`、`app/core/auth.py` | §6 fail-fast |

---

## 10. 架构自检清单（写新模块时逐条过）

- [ ] 路由函数是否只做：接参 → 调 service → 返回 `success(...)`？
- [ ] 新数据结构是否定义了 Schema？是否误把 Schema 写进了 `Depends()`？
- [ ] 所有 `async` 调用是否都 `await` 了？
- [ ] 错误是否抛 `BusinessException` 而不是返回 `fail()`？状态码语义对吗？
- [ ] 是否引入了新的跨模块共享变量？它会不会造成循环导入？
- [ ] 日志里会不会出现密码/Token？是否直接打印了 ORM 对象？
- [ ] 新配置项是否进了 `Settings` 和 `.env`？代码里有没有新的魔法值？
- [ ] 中间件/依赖里的内存状态有没有过期回收？多 worker 下还成立吗？

---

## 11. 后续建议（本次未动的部分）

- **密码哈希**：明文比对应迁移到 bcrypt/argon2（需要数据库配合，属业务改造）。
- **测试基建**：venv 中补齐 `pytest / httpx / pytest-cov`，用 `dependency_overrides` 注入测试会话，
  不要让测试直连生产库；修正 `LoginRequest(useraccount=...)` 等与 Schema 脱节的用例。
- **requirements.txt**：用 `pip freeze` 生成并提交，让环境可复现。
- **生产部署**：密钥预生成（去掉运行期自动生成 RSA 的副作用）、限流换 Redis、
  Cookie 在反代后依据 `X-Forwarded-Proto` 强制 `secure=True`。
