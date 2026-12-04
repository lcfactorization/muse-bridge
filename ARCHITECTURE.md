# MuseBridge 架构设计

本文说明 MuseBridge 的模块划分、数据流、关键设计决策与取舍。先看 [README.md](README.md) 了解产品定位。

---

## 1. 一句话架构

> **一个本地 Python 进程，前面是 MCP（给 Agent 用），后面是 HTTP（给 Muse2API 用），中间只做一件事：把本地文件的真实内容送进去，把生成结果真实保存到本地。**

```
ZCode / WorkBuddy ──MCP──> MuseBridge ──HTTP──> Muse2API ──> Muse.ai
                              │                                  │
                              └────── 本地磁盘读写 <─────────────┘
```

---

## 2. 进程模型：一个入口，两个进程

`start-muse.ps1` 是唯一入口，控制两个独立进程：

| 进程 | 端口 | 职责 | 是否修改 |
|---|---|---|---|
| Muse2API | 18610 | 账号池、Cookie、Chromium、生成队列、调用 Muse.ai | **不改源码、不改部署** |
| MuseBridge | 18611 | Windows 文件读写、附件准备、MCP 服务、下载保存 | 本项目新建 |

**为什么不用单进程？** 把 MCP 代码嵌入 Muse2API（尤其在 Docker 内）会让它获得宿主文件系统权限，部署耦合也重。两进程通过本机 HTTP 通信，边界清晰：Muse2API 管模型与账号，MuseBridge 管本机文件。即使 Muse2API 在容器里运行，Bridge 仍在 Windows 主机上运行。

**启动幂等性**：脚本先探测端口，已运行的服务直接复用，不重复启动。

---

## 3. 代码结构（单文件内的分层）

`muse_bridge.py` 逻辑上分六层（含文件感知模型代理）：

```
┌───────────────────────────────────────────────┐
│ 5. 传输层                                     │
│    FastMCP(streamable-http/stdio) + TokenGuard│
├───────────────────────────────────────────────┤
│ 4. 工具层（11 个 @mcp.tool）                  │
│    status/chat_files/read/write/convert/...   │
├───────────────────────────────────────────────┤
│ 3. 协议适配层 + 文件感知模型代理               │
│    _chat / _image_result / _wait_task /       │
│    _download / handle_proxy（注入+落盘）      │
├───────────────────────────────────────────────┤
│ 2. 文件层                                     │
│    _validate_input/_validate_many（安全）     │
│    _extract_text（PDF/DOCX/HTML/MD/TXT/CSV）  │
│    _write_document（MD/HTML/DOCX/PDF）        │
│    _target_path（写白名单+备份）               │
├───────────────────────────────────────────────┤
│ 1. 配置层                                     │
│    config.json → 常量（白名单/限制/超时）     │
└───────────────────────────────────────────────┘
```

### 3.1 配置层

`load_config()` 在模块导入时读取 `config.json`，校验 `API_KEY` 与 `BRIDGE_TOKEN` 非空（**缺失即大声失败，不静默降级**）。所有安全限制都在这里变成模块常量。

### 3.2 文件层

- `_validate_input(raw, allowed_ext)`：路径安全的核心。`resolve(strict=True)` 要求文件真实存在并解析符号链接；再用 `is_relative_to()` 判断是否落在任一白名单根目录内；然后校验扩展名与单文件大小。
- `_validate_many()`：叠加"最多 10 个文件"与"总计 100 MiB"限制。
- `_extract_text()`：
  - MD/TXT/Markdown/CSV → 直接 `read_text(utf-8, errors=replace)`；
  - HTML/HTM → BeautifulSoup 去 `script/style/svg` 后抽正文；
  - DOCX → 用标准库 `zipfile` + `xml.etree` 解析 `word/document.xml`（生成时才用 python-docx）；
  - PDF → 用 `pypdf` 抽文本层；无文本层或缺少库时明确报错。
- `_write_document()`：按目标扩展名在本机生成真正的文件；Markdown 行内标记会转成 DOCX run，PDF 走 reportlab + 微软雅黑，HTML 自动生成完整骨架。
- `_unique_path()`：同名文件自动加 `_1`、`_2` 序号，默认**永不覆盖**；`_target_path(overwrite=True)` 才会先复制 `*_bak_时间戳` 再写。

### 3.3 协议适配层

封装 Muse2API 真实接口的差异：

- `_chat()`：调用 `/v1/chat/completions`，解析 `choices[0].message.content`。
- `_image_result()` / `_download_from_payload()`：处理两种返回形态——直接结果（`data[0].url`）与异步任务（`id` → 轮询 `/v1/images/tasks/{id}`）。
- `_wait_task()`：通用轮询，识别 `completed/succeeded/success/done` 与 `failed/error/cancelled`，超时明确抛错。
- `_download()`：把 `/v1/media/...` 相对地址拼成绝对地址，下载字节并按扩展名（或 `.bin`）保存。
- 图片上传用 multipart `files=[("image", (name, bytes, mime)), ...]`；视频参考图用 `data:<mime>;base64,...`。

### 3.4 工具层

11 个工具的设计原则：**每个工具只暴露 Agent 需要的语义，绝不把路径字符串当作"已处理文件"**。工具返回值都是可读文本，含真实绝对路径和所用处理方式。详见 [API_REFERENCE.md](API_REFERENCE.md)。

### 3.5 传输层

- 默认 Streamable HTTP：`mcp.streamable_http_app()` 挂载在 `/mcp`，监听 `127.0.0.1:18611`。
- 同一端口还提供 OpenAI 兼容的 `/v1/chat/completions` 与 `/v1/responses`：把 ZCode/WorkBuddy 的模型 base URL 指到这里即可用 muse.spark 当主模型；代理先把消息里的本地文件真实读进来，转发前强制 `stream=false`，拿到完整回复后按"保存到 <路径>"意图在本机落盘。端点必须是 `async def`，同步 lambda 返回 coroutine 会被 Starlette 当成普通返回值而不 await（曾导致 500）。
- `TokenGuard` 是一个极简 ASGI 中间件：检查 `Authorization: Bearer <token>` 或 `X-Bridge-Token`；`/health` 免鉴权用于探活。
- `--stdio` 参数切换到 stdio 传输，供只支持 stdio 的客户端使用。

---

## 4. 关键设计决策与取舍

### 4.1 不改 Muse2API 源码

文档最初设想过给 Muse2API 增加 `/v1/chat/attachments`。实测确认 1.6.14 没有该接口。为坚持最小路径，选择**不动 Muse2API**，改由 Bridge 在本机抽取文本。代价：图片无法做"文字问答"，只能走生图接口返回图片；这一点在工具返回值和 README 中如实说明。

### 4.2 真实上传，不发路径

远端服务器读不到 Windows 磁盘。所有工具都是**先在本地读取真实内容**（字节或文本），再上传。这是整个项目存在的根本理由。

### 4.3 两个客户端共用一份 Bridge

WorkBuddy 用 `mcpServers` + `streamableHttp`；ZCode CLI 用 `mcp.servers` + `type: http`。两者指向同一个 `http://127.0.0.1:18611/mcp`，用同一个令牌。不复制代码、不跑两套进程。

### 4.4 ZCode 4.0.0 的协议版本

依据 ZCode 4.0.0 源码：

- `features.mcp` 默认 `true`；
- `protocolVersion` 枚举为 `auto` / `legacy` / `2026-07-28`，默认 `auto`；
- FastMCP 1.27.1 握手为 `2025-11-25`（legacy era）。

因此在其配置中显式写 `"protocolVersion": "legacy"`，避免 ZCode 先探测 modern 协议造成误判。

### 4.5 依赖极简

运行依赖：`mcp`、`httpx`、`starlette`/`uvicorn`（随 mcp 而来）、`pypdf`（PDF 抽取）、`beautifulsoup4`（HTML）、`python-docx` + `reportlab`（本机生成 DOCX/PDF）、`markdown`（MD→HTML）。DOCX **读取**仍用标准库 zipfile+XML，不依赖 python-docx；生成才用。install.ps1 用 `--system-site-packages` 继承系统已装依赖，规避离线/代理环境下 pip 反复下载失败的问题。

### 4.6 默认不覆盖、不删除

原文件默认只读，输出同名自动改名；只有显式 `overwrite=true` 才覆盖，且会先复制 `*_bak_时间戳`。工具集里没有删除能力。

---

## 5. 安全边界

| 威胁 | 防护 |
|---|---|
| 任意本地文件读取 | `ALLOWED_INPUT_ROOTS` 白名单 + `resolve()` 后判断 |
| 任意本地文件写入 | `ALLOWED_WRITE_ROOTS` 独立白名单；默认不覆盖、覆盖前备份 |
| 符号链接逃逸 | 按解析后的真实目标判断 |
| 路径穿越（`..`） | `resolve()` + `is_relative_to()` |
| 超大文件 | 单 40 MiB / 总 100 MiB / 最多 10 个 |
| 恶意文件名 | `_safe_name()` 过滤非法字符并限长 |
| 未授权访问 MCP | TokenGuard 令牌校验 + 仅监听 localhost |
| 密钥泄露 | config.json 在 .gitignore 中；示例文件用占位符 |
| 误删/覆盖 | 无删除工具；输出自动改名 |

---

## 6. 扩展性

- **新文件类型**：在 `ALL_EXT` / `MIME_BY_EXT` 注册，并在 `_extract_text()` 加解析分支。
- **新 Muse2API 接口**：在协议适配层加封装，再在工具层暴露。
- **原生聊天附件**：若 Muse2API 日后提供 `/v1/chat/attachments`，只需在 `muse_chat_files` 增加分支，其他工具不受影响。
- **额度/配额管理**：当前不做；可在协议适配层统一拦截请求并统计。

---

## 7. 与非目标的对照

本项目明确不是：

- 新的 Agent（不替代 ZCode / WorkBuddy 的调度）；
- Muse2API 的替代品或修改版；
- 任务队列系统、Web 前端、数据库；
- 跨平台工具（当前仅 Windows 11）；
- OCR 引擎或 PDF/DOCX 无损编辑器。
