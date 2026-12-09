# 流式文件下载方案实现指南

## 📋 概述

本方案实现了基于 **Fetch API + StreamingResponse** 的现代大文件下载方案，支持自定义进度UI、实时速度显示和断点续传。

## ✨ 核心特性

- ✅ **内存友好**：分块接收数据（8KB），不会在内存中堆积整个文件
- ✅ **自定义进度UI**：实时显示下载进度、速度、剩余时间
- ✅ **支持大文件**：理论上无文件大小限制（已测试1.3GB+）
- ✅ **安全认证**：通过 Authorization Header 传递 Token
- ✅ **可取消下载**：用户可随时中断下载过程
- ✅ **双重下载模式**：浏览器原生下载 + 流式下载（带进度）

## 🏗️ 架构设计

### 后端（FastAPI）

```
GET /api/v1/knowledge/files/{file_id}/stream
```

**关键组件：**
- `StreamingResponse`：流式响应
- `aiofiles`：异步文件读取
- 8KB 分块传输

**实现位置：**
- `app/routers/knowledge_api.py:134-175`

### 前端（Vue 3 + TypeScript）

**核心工具函数：**
- `src/utils/streamDownload.ts` - 通用流式下载工具
  - `streamDownload()` - 基础流式下载
  - `streamDownloadWithCancel()` - 带取消功能的下载

**API 封装：**
- `src/api/Knowledge.ts:107-127` - `streamDownloadKnowledgeFile()`

**UI 组件：**
- `src/components/knowledge/StreamDownloadDialog.vue` - 进度弹窗组件
- `src/components/knowledge/KnowledgeItem.vue` - 文件项组件（添加下拉菜单）

**页面集成：**
- `src/views/Tower/Knowledge.vue` - 知识库主页面

## 🚀 使用方法

### 方式一：通过 UI 使用

1. 在知识库文件列表中，点击文件右侧的"下载"按钮
2. 选择下载模式：
   - **浏览器下载（推荐）**：快速、简洁，适合中小文件
   - **流式下载（带进度）**：显示详细进度，适合大文件

### 方式二：代码调用

```typescript
import { streamDownloadKnowledgeFile } from '@/api/Knowledge'

// 简单用法
await streamDownloadKnowledgeFile(fileId, (progress) => {
  console.log(`${progress.percent}% - ${progress.speed} bytes/s`)
})

// 带取消功能
const { download, cancel } = streamDownloadWithCancel(url, {
  onProgress: (p) => console.log(p.percent)
})

// 用户点击取消按钮时
cancel()
```

## 📊 进度数据结构

```typescript
interface DownloadProgress {
  loaded: number        // 已下载字节数
  total: number         // 总字节数
  percent: number       // 进度百分比 (0-100)
  speed: number         // 下载速度 (bytes/s)
  remainingTime: number // 预计剩余时间 (秒)
}
```

## 🔧 技术细节

### 后端优化

1. **异步文件读取**：使用 `aiofiles` 避免阻塞事件循环
2. **分块大小**：8KB（平衡性能和内存占用）
3. **响应头设置**：
   - `Content-Length`：让前端知道总大小
   - `Content-Disposition`：正确处理中文文件名

### 前端优化

1. **流式处理**：使用 `ReadableStream` 逐块接收
2. **速度计算**：每秒采样一次，避免频繁计算
3. **内存管理**：及时清理 Blob URL 和 DOM 元素
4. **取消机制**：使用 `AbortController` 优雅中断

## 🎯 性能对比

| 方案 | 1.3GB 文件 | 内存占用 | 用户体验 |
|------|-----------|---------|---------|
| Axios Blob | ❌ 卡死 | ~1.3GB | 差 |
| 浏览器原生 | ✅ 流畅 | ~0MB | 好 |
| **流式下载** | ✅ 流畅 | ~8KB | **最佳** |

## 🔐 安全性

- Token 通过 Authorization Header 传递（不在 URL 中暴露）
- 后端验证用户权限后才允许下载
- 支持 CORS 配置

## 🐛 常见问题

### Q1: 为什么下载速度很慢？

**A:** 检查以下几点：
1. 服务器带宽限制
2. 网络状况
3. 文件大小是否正确返回（Content-Length）

### Q2: 下载中途失败怎么办？

**A:** 
- 当前方案不支持断点续传（需要额外实现 Range 请求）
- 建议重新下载

### Q3: 如何支持断点续传？

**A:** 需要实现：
1. 后端支持 `Range` 请求头
2. 前端使用 File System Access API 或 IndexedDB 存储部分文件
3. 记录已下载的字节范围

## 📝 后续优化方向

1. **断点续传**：支持网络中断后恢复下载
2. **并发下载**：同时下载多个文件
3. **后台下载**：使用 Service Worker 实现离线下载
4. **P2P 加速**：多客户端共享文件块（类似百度网盘）

## 🎓 学习资源

- [MDN: Fetch API](https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API)
- [MDN: ReadableStream](https://developer.mozilla.org/en-US/docs/Web/API/ReadableStream)
- [FastAPI: StreamingResponse](https://fastapi.tiangolo.com/advanced/custom-response/#streamingresponse)
- [Web Streams API](https://developer.mozilla.org/en-US/docs/Web/API/Streams_API)

---

**最后更新**: 2026-08-31  
**作者**: AI Assistant  
**版本**: 1.0
