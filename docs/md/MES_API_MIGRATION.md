# 料架报错清理 API 移植文档

## 概述

已将 Flask 项目 `Z:\Program\PythonProgram\MES_API` 中的料架报错服务移植到 FastAPI 项目中，实现了相同的功能逻辑，但采用 RESTful API 风格。

## 架构改进

### Flask 原项目
- **框架**: Flask
- **端口**: 8000（独立服务）
- **接口风格**: 传统 RPC 风格（所有接口都是 POST）
- **响应格式**: 自定义 JSON 格式

### FastAPI 新项目
- **框架**: FastAPI（集成到现有 SMT_WEB 服务）
- **端口**: 复用主服务端口
- **接口风格**: RESTful API
- **响应格式**: 统一 ApiResponse 格式
- **依赖管理**: 使用懒加载连接池，避免启动时连接数据库

## API 对照表

### 1. 查询红灯储位

| 项目 | Flask 原接口 | FastAPI 新接口 |
|------|-------------|---------------|
| 方法 | POST | GET |
| 路径 | `/api/errors/get_rack_errors` | `/api/v1/rack-error-clean/rack-errors` |
| 请求体 | `{}` | 无 |
| 响应 | `{"success": true, "message": "...", "data": [...]}` | `{"code": 200, "message": "...", "data": [...]}` |

### 2. 清除红灯状态

| 项目 | Flask 原接口 | FastAPI 新接口 |
|------|-------------|---------------|
| 方法 | POST | DELETE |
| 路径 | `/api/errors/clear_error` | `/api/v1/rack-error-clean/rack-errors/{loc_barcode}` |
| 请求体 | `{"locBarcode": "xxx", "userId": "system"}` | `{"userId": "system"}` |
| 路径参数 | 无 | `loc_barcode` |

### 3. 查询 Pangu 错误

| 项目 | Flask 原接口 | FastAPI 新接口 |
|------|-------------|---------------|
| 方法 | POST | GET |
| 路径 | `/api/errors/get_pangu_errors` | `/api/v1/rack-error-clean/pangu-errors` |
| 请求体 | `{"rack_no": "xxx", "db_type": "oracle"}` | Query 参数: `?rack_no=xxx&db_type=oracle` |

### 4. 清除 Pangu 错误

| 项目 | Flask 原接口 | FastAPI 新接口 |
|------|-------------|---------------|
| 方法 | POST | DELETE |
| 路径 | `/api/errors/clear_pangu_error` | `/api/v1/rack-error-clean/pangu-errors/{error_id}` |
| 请求体 | `{"error_id": "xxx", "user_id": "xxx", "db_type": "oracle"}` | `{"userId": "xxx", "dbType": "oracle"}` |
| 路径参数 | 无 | `error_id` |

### 5. 记录用户操作日志

| 项目 | Flask 原接口 | FastAPI 新接口 |
|------|-------------|---------------|
| 方法 | POST | POST |
| 路径 | `/api/logs/user_action` | `/api/v1/rack-error-clean/logs` |
| 请求体 | `{"user_id": "xxx", "action": "xxx", "details": "xxx", "db_type": "mysql"}` | `{"userId": "xxx", "action": "xxx", "details": "xxx", "dbType": "mysql"}` |

## 功能特性

### 保持不变的功能
1. MySQL 连接池（5个连接）
2. Oracle 瘦模式连接（线程锁保护）
3. Pangu API 调用（重试机制、超时处理）
4. 用户操作日志记录
5. 完整的错误处理和日志记录

### 新增/改进的功能
1. **RESTful API 设计**: 使用 HTTP 动词（GET/DELETE/POST）表达操作意图
2. **路径参数**: 资源 ID 通过 URL 路径传递，更符合 REST 规范
3. **Query 参数**: 查询条件通过 URL 参数传递
4. **Pydantic 验证**: 请求体自动验证和类型转换
5. **统一响应格式**: 使用项目现有的 ApiResponse 格式
6. **懒加载连接池**: 首次使用时才创建连接池，避免启动失败
7. **异步支持**: Service 层使用 async/await

## 配置说明

在 `.env` 文件中添加以下配置：

```env
# MES API 数据库配置（料架报错服务）
MES_MYSQL_HOST=mes-mysql.example.com
MES_MYSQL_PORT=3306
MES_MYSQL_USER=root
MES_MYSQL_PASSWORD=root
MES_MYSQL_DATABASE=is_rack_demo

MES_ORACLE_HOST=mes-oracle.example.com
MES_ORACLE_PORT=1521
MES_ORACLE_USER=mes_readonly
MES_ORACLE_PASSWORD=CHANGE_ME
MES_ORACLE_SERVICE_NAME=mesdb

# Pangu API URL（料架控制接口）
PANGU_API_URL=http://pangu-api.example.com:85/api/panguCall
```

## 依赖包

新增依赖已添加到 `requirements.txt`:
- `mysql-connector-python==26.7.0` - MySQL 驱动
- `oracledb==4.0.2` - Oracle 瘦模式驱动
- `requests==2.33.1` - HTTP 客户端（调用 Pangu API）
- `aioodbc==0.5.0` - 异步 ODBC 驱动（主项目需要）

## 测试建议

### 1. 查询红灯储位
```bash
curl http://localhost:8000/api/v1/rack-error-clean/rack-errors
```

### 2. 清除红灯状态
```bash
curl -X DELETE http://localhost:8000/api/v1/rack-error-clean/rack-errors/A01-01-01 \
  -H "Content-Type: application/json" \
  -d '{"userId": "test_user"}'
```

### 3. 查询 Pangu 错误
```bash
curl "http://localhost:8000/api/v1/rack-error-clean/pangu-errors?rack_no=RACK001&db_type=oracle"
```

### 4. 清除 Pangu 错误
```bash
curl -X DELETE http://localhost:8000/api/v1/rack-error-clean/pangu-errors/12345 \
  -H "Content-Type: application/json" \
  -d '{"userId": "test_user", "dbType": "oracle"}'
```

### 5. 记录用户操作日志
```bash
curl -X POST http://localhost:8000/api/v1/rack-error-clean/logs \
  -H "Content-Type: application/json" \
  -d '{"userId": "test_user", "action": "TEST", "details": "测试日志", "dbType": "mysql"}'
```

## 文件清单

新增文件：
- `app/services/mes_service.py` - 业务逻辑层
- `app/routers/mes_api.py` - API 路由层（导出为 `rack_error_clean_api`）

修改文件：
- `.env` - 添加数据库配置
- `app/core/config.py` - 添加配置项
- `app/main.py` - 注册 `rack_error_clean_api` 路由
- `app/routers/__init__.py` - 导出 `rack_error_clean_api`
- `requirements.txt` - 添加依赖包

## 迁移完成

Flask 项目的所有功能已成功移植到 FastAPI 项目中，可以停用原来的 Flask 服务（端口 8000），统一使用 FastAPI 服务。
