# MuseBridge

> 一个 Windows 11 本地极简 MCP 桥：把 **ZCode / WorkBuddy 中 `@` 引用的真实本地文件**交给已部署的 [Muse2API](https://github.com/czg86389-hub/muse2api) 处理，并把生成/修改后的结果自动保存到 Windows 固定目录。
>
> 不新造 Agent、不改 Muse2API 源码、不建数据库、不做 Web 前端、不跑后台任务队列。一个 Python 文件 + 两个 PowerShell 脚本 + 一份 JSON 配置。

English summary: a minimal local MCP bridge on Windows 11. It reads real local files referenced with `@` in ZCode/WorkBuddy, sends their **actual content** (not a path string) to an existing Muse2API instance, and saves results to a fixed local output directory. Single-file Python MCP server over Streamable HTTP, token-protected, no changes to Muse2API.

---

## 目录

- [1. 它解决什么问题](#1-它解决什么问题)
- [2. 架构与数据流](#2-架构与数据流)
- [3. 已验证环境](#3-已验证环境)
- [4. 安装](#4-安装)
- [5. 启动](#5-启动)
- [6. 客户端接入（WorkBuddy / ZCode）](#6-客户端接入workbuddy--zcode)
- [7. 七个 MCP 工具](#7-七个-mcp-工具)
- [8. 实际用法示例](#8-实际用法示例)
- [9. 配置参考](#9-配置参考)
- [10. 安全设计](#10-安全设计)
- [11. 能力边界（重要）](#11-能力边界重要)
- [12. 当前限制](#12-当前限制)
- [13. 验收记录](#13-验收记录)
- [14. 文档索引](#14-文档索引)

---

## 1. 它解决什么问题

在 ZCode 或 WorkBuddy 里，用户习惯用 `@` 引用本地文件，例如：

```
@D:\MuseBridge\input\documents\合同.pdf  总结付款条款
```

但 Agent 默认只能拿到**文件名或路径字符串**：

- 它不会自动读取 PDF/DOCX 的真实内容；
- 它无法把 Windows 本地路径直接交给远端 Muse.ai —— 远端服务器读不到你的磁盘；
- Muse2API 虽然提供了 chat / 文生图 / 图生图 / 视频接口，但**没有"聊天附件上传"接口**，也没有"把结果写回 Windows 目录"的能力。

MuseBridge 补的正是这一段：

1. **本地读取**：Python 在 Windows 本机读取 `@` 引用的真实文件内容（图片读二进制，PDF/DOCX 抽文本，MD/TXT 读全文）。
2. **真实上传**：图片以 multipart 文件、视频参考图以 data URL 传给 Muse2API；从不把路径字符串发给远端。
3. **落盘保存**：生成的图片/视频、改写后的文档，统一写入固定 `output\` 目录，返回**真实绝对路径**给 Agent。
4. **安全边界**：路径白名单、扩展名/大小限制、令牌鉴权、只监听 localhost、永不覆盖原文件。

一句话：**Muse 只负责模型处理，MuseBridge 负责本机文件读写。**

---

## 2. 架构与数据流

```
                       一个 Windows 启动入口
                start-muse.ps1（同时管控两个进程）
                              │
              ┌───────────────┴───────────────┐
              ▼                               ▼
   ┌─────────────────────┐         ┌──────────────────────────┐
   │  Muse2API  :18610   │  HTTP   │  MuseBridge  :18611      │
   │  现有部署，不改动    │◄────────│  muse_bridge.py          │
   │  账号池 / Cookie    │  Bearer │  文件读写 + MCP 服务     │
   │  Chromium / 额度    │         │  TokenGuard 鉴权         │
   └──────────┬──────────┘         └────────────┬─────────────┘
              │                                 │
              ▼                                 │ Streamable HTTP
        Muse.ai 网页                              │ /mcp
        （模型处理 / 生成）                        │
                                       ┌─────────┴─────────┐
                                       ▼                   ▼
                                  WorkBuddy            ZCode CLI
                                  @ 本地文件           @ 本地文件
```

**为什么是两个进程而不是把 MCP 塞进 Muse2API？**

Muse2API 继续维护自己的账号池、Chromium 会话和生成队列；MuseBridge 直接操作 Windows 文件系统。两者通过本机 HTTP 通信。这样即使 Muse2API 跑在 Docker 里，也不需要把整个 Windows 磁盘暴露给容器。所谓"一起启动"是指**一个 PowerShell 入口控制两个进程**，不是塞进同一个进程。

**典型调用链（以 PDF 为例）：**

```
Agent 识别 @ 文件  →  得到真实绝对路径 D:\MuseBridge\input\documents\合同.pdf
        ↓
muse_chat_files(paths, question)
        ↓
Python 校验白名单/扩展名/大小 → pypdf 抽取真实文本层
        ↓
POST /v1/chat/completions（文本 + 问题）
        ↓
Muse2API → Muse.ai 回答 → 返回文本
        ↓
Python 写入 output\markdown\合同.md（不覆盖原名）
        ↓
返回真实绝对路径给 Agent
```

详细设计见 [ARCHITECTURE.md](ARCHITECTURE.md)。

---

## 3. 已验证环境

本项目在以下真实环境中安装、运行并验收通过（2026-12-04）：

| 组件 | 版本 / 事实 |
|---|---|
| 操作系统 | Windows 11 |
| Python | 3.14（3.11+ 均可） |
| mcp SDK | 1.27.1（FastMCP） |
| Muse2API | 1.6.14，本机 `D:\muse2api`，端口 18610 |
| ZCode | 4.0.0（依据其源码文档校正确认 MCP 配置） |
| WorkBuddy | 通过 `~/.workbuddy/mcp.json` 接入 |
| 传输协议 | MCP Streamable HTTP；握手版本 `2025-11-25`（legacy era） |

**关于 Muse2API 的关键事实**：1.6.14 版本**没有** `/v1/chat/attachments`。现有接口只有：

| 操作 | 实际接口 |
|---|---|
| 健康检查 | `GET /healthz` |
| 鉴权检查 | `GET /v1/models` |
| 文本对话 | `POST /v1/chat/completions`（**不支持图片附件**） |
| 文生图 | `POST /v1/images/generations` |
| 图像编辑/附件上传 | `POST /v1/images/edits`（multipart，`image`/`file` 字段可重复） |
| 图片任务轮询 | `GET /v1/images/tasks/{id}` |
| 视频生成 | `POST /v1/videos`（参考图用 data URL） |
| 视频任务轮询 | `GET /v1/videos/{id}` |
| 下载结果 | `GET /v1/media/{name}` |

本项目只调用这些真实存在的接口，不做任何"假装支持"的封装。若未来 Muse2API 增加附件聊天接口，可在 `muse_chat_files` 中平滑扩展。

---

## 4. 安装

前置条件：

- Windows 11；
- Python 3.11+ 已加入 PATH；
- 已部署并正在运行 Muse2API（默认 `http://127.0.0.1:18610`），且知道其 API Key（在 `D:\muse2api\.env` 的 `MUSE2API_KEY`）；
- WorkBuddy 或 ZCode 至少其一。

```powershell
cd D:\MuseBridge
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

`install.ps1` 会：

1. 检查系统 Python；
2. 创建 `.venv`（`--system-site-packages`，继承系统已装依赖，**离线/代理环境也不会因为重复下载而失败**）；
3. 校验 `mcp` / `httpx` / `pypdf` 是否可用，缺失时才尝试 pip 安装，并最终再次校验；
4. 建立 `input\` / `output\` / `temp\` 子目录；
5. 读取 `config.json` 中的令牌；
6. **先备份、再合并** WorkBuddy 与 ZCode 的 MCP 配置——绝不覆盖已有服务器（备份文件名带时间戳，如 `mcp.json.bak-20261204-101053`）。

> 首次使用：从 `config.example.json` 复制出 `config.json`，填入 `API_KEY`（Muse2API 的 Key）与 `BRIDGE_TOKEN`（可用任意随机串，如 `mb_` + 一段随机字符）。`config.json` 含密钥，已在 `.gitignore` 中排除，**不要提交或分享**。

---

## 5. 启动

```powershell
powershell -ExecutionPolicy Bypass -File D:\MuseBridge\start-muse.ps1
```

脚本行为：

1. 检测 18610 端口：Muse2API 已在运行则**复用现有进程**；否则调用其原有 `D:\muse2api\start.ps1` 启动；
2. 等待 Muse2API 健康；
3. 检测 18611 端口：Bridge 未在运行则用 `.venv\Scripts\python.exe` 启动 `muse_bridge.py`；
4. 访问 `http://127.0.0.1:18611/health` 做健康检查；
5. 打印两个服务的地址。

以后日常只需运行这一个脚本，**不需要单独启动 Bridge**。

手动启动（调试用）：

```powershell
D:\MuseBridge\.venv\Scripts\python.exe D:\MuseBridge\muse_bridge.py
# stdio 模式（某些只支持 stdio 的客户端）：
D:\MuseBridge\.venv\Scripts\python.exe D:\MuseBridge\muse_bridge.py --stdio
```

---

## 6. 客户端接入（WorkBuddy / ZCode）

两者共用**同一个** Bridge 进程，不复制代码、不跑两套。

### WorkBuddy

配置文件：`C:\Users\stere\.workbuddy\mcp.json`

```json
{
  "mcpServers": {
    "muse-bridge": {
      "type": "streamableHttp",
      "url": "http://127.0.0.1:18611/mcp",
      "headers": { "X-Bridge-Token": "<config.json 中的 BRIDGE_TOKEN>" },
      "timeout": 60000
    }
  }
}
```

### ZCode CLI 4.0.0

配置文件：`C:\Users\stere\.zcode\cli\config.json`

```json
{
  "mcp": {
    "servers": {
      "muse-bridge": {
        "type": "http",
        "url": "http://127.0.0.1:18611/mcp",
        "enabled": true,
        "timeoutMs": 60000,
        "protocolVersion": "legacy",
        "headers": { "X-Bridge-Token": "<同上>" }
      }
    }
  }
}
```

**为什么写 `protocolVersion: "legacy"`？** ZCode 4.0.0 支持 dual-era 协商，默认 `auto` 会先探测 modern（`2026-07-28`）协议。MuseBridge 基于 FastMCP 1.27.1，握手协商为 `2025-11-25`（legacy era）。显式写 `legacy` 可让 ZCode 跳过 modern 探测、直接走旧握手，避免误判为"协议不兼容"。该字段在其 schema 中是合法枚举值（`auto` / `legacy` / `2026-07-28`）。

`features.mcp` 在 ZCode 4.0.0 中默认为 `true`，无需显式开启。

**工具名带命名空间前缀**：ZCode 会把工具呈现为 `mcp__muse-bridge__<工具名>`。这是正常的，不是工具找不到。

**重要**：工具能注册不等于鉴权通过。客户端必须带正确的 `X-Bridge-Token`，否则请求被 401 拒绝。配置修改后，一般需要在新会话中生效。

---

## 7. 七个 MCP 工具

| 工具 | 用途 | 是否消耗额度 |
|---|---|---|
| `muse_status` | 检查 Muse2API 连通性与鉴权，报告输出目录 | 否 |
| `muse_chat_files` | 把本地文件真实读入并交给 Muse 处理 | 是（文本类按 chat 计费） |
| `muse_rewrite_md` | 读取 MD/TXT，Muse 修改后另存新文件 | 是 |
| `muse_generate_image` | 文生图并下载 | 是 |
| `muse_edit_image` | 上传本地图片真实内容并编辑，下载新图 | 是 |
| `muse_generate_video` | 可选本地参考图，轮询任务并下载 MP4 | 是 |
| `muse_save_output` | 把文本保存到 output 固定目录 | 否 |

每个工具的参数、返回值、内部调用链与错误行为，见 [API_REFERENCE.md](API_REFERENCE.md)。

---

## 8. 实际用法示例

> 关键：`@` 只是 Agent 的文件引用方式，**必须让 Agent 把真实绝对路径传给工具**，不能只传文件名或描述。MuseBridge 会先在本地读取真实内容再上传。

**场景 1 — PDF 提问**

```
@D:\MuseBridge\input\documents\合同.pdf
请调用 muse_chat_files，总结这份合同的付款条款，结果保存到 output。
```

**场景 2 — DOCX 提问**

```
@D:\MuseBridge\input\documents\报告.docx
请调用 muse_chat_files，这份报告的关键结论是什么？
```

**场景 3 — 修改本地 Markdown（不覆盖原件）**

```
@D:\MuseBridge\input\other\文章.md
请调用 muse_rewrite_md，精简为 500 字并保留所有结论。
```

**场景 4 — 编辑本地图片**

```
@D:\MuseBridge\input\images\logo.png
请调用 muse_edit_image，改成鲜艳明亮的彩色风格，保留主体构图。
```

**场景 5 — 图生视频（真实案例）**

```
@D:\MuseBridge\input\images\小兔子.webp
请调用 muse_generate_video，以这张图为第一帧，生成 20 秒视频：
小兔子欢天喜地唱普通话儿歌《小星星》，对口型、随节奏摇摆。
resolution 用 480p，输出到 output\videos。
```

该案例已实测：生成 20.04 秒、960×960、H.264 + AAC、10.6 MB 的 MP4；音频经转录确认确实是普通话《小星星》歌词。

**场景 6 — 纯文生图**

```
请调用 muse_generate_image，生成一张 16:9 科技主题宣传图。
```

---

## 9. 配置参考

`config.json` 字段（模板见 `config.example.json`）：

| 字段 | 默认值 | 说明 |
|---|---|---|
| `API_BASE_URL` | `http://127.0.0.1:18610` | 现有 Muse2API 地址 |
| `API_KEY` | 必填 | Muse2API 的 Key，从 `D:\muse2api\.env` 读取 |
| `OUTPUT_DIR` | `<项目>\output` | 唯一写入根目录 |
| `ALLOWED_INPUT_ROOTS` | `input`、`temp` | 允许读取的根目录白名单 |
| `BRIDGE_TOKEN` | 必填 | MCP 访问令牌 |
| `BRIDGE_HOST` | `127.0.0.1` | 只监听本机 |
| `BRIDGE_PORT` | `18611` | MCP 端口 |
| `REQUEST_TIMEOUT_SEC` | `180` | 单次 HTTP 超时 |
| `POLL_INTERVAL_SEC` | `3` | 任务轮询间隔 |
| `MAX_POLL_SEC` | `600` | 任务最长等待（视频建议 ≥600） |
| `MAX_FILE_BYTES` | `41943040` | 单文件上限 40 MiB |
| `MAX_TOTAL_BYTES` | `104857600` | 单次总计上限 100 MiB |
| `MAX_FILES` | `10` | 单次最多文件数 |

这些上限与 Muse2API 自身的附件限制一致。

---

## 10. 安全设计

- **网络**：只监听 `127.0.0.1`，不对外暴露；MCP 每个请求都要带正确令牌（`Authorization: Bearer` 或 `X-Bridge-Token`），否则 401。未带令牌的连接已实测被拒绝。
- **路径白名单**：只接受 `ALLOWED_INPUT_ROOTS` 下的真实文件；`Path.resolve()` 按符号链接的真实目标判断，阻止逃逸；已实测 `C:\Windows\win.ini` 和 `D:\MuseBridge\..\muse2api\app.py` 均被拒绝。
- **类型与大小**：扩展名白名单、单文件 40 MiB / 总计 100 MiB / 单次 10 个文件。
- **不覆盖、不删除**：同名输出自动加 `_1`、`_2` 序号；原文件只读；工具集中没有删除能力。
- **不执行任意命令**：不调用 Shell，不做进程注入，不 hook 运行中的程序。
- **密钥隔离**：`config.json` 含 API Key 与令牌，已加入 `.gitignore`；示例文件只放占位符。

---

## 11. 能力边界（重要）

当前 Muse2API（1.6.14）没有聊天附件接口，因此：

- **PDF / DOCX / MD / TXT**：由 MuseBridge 在本机抽取**真实文本**，再走 `/v1/chat/completions`。答案来自文本层；扫描版 PDF 无文本层会**明确报错**，不会假装"已看懂"。
- **JPG / PNG / WebP**：走 `/v1/images/edits` 的**真实 multipart 上传**——Muse 确实收到了文件字节，返回的是**生成结果图**，不是"基于图片的文字问答"。工具返回值会如实说明处理方式。
- **不把路径字符串发给远端**：所有文件都在本机读取后才上传。
- **不要把"上传成功"等同于"模型理解"**：`muse_chat_files` 的返回值明确区分了这两种情况。

若日后 Muse2API 增加 `/v1/chat/attachments`，可在 `muse_chat_files` 里增加原生附件分支，无需改动其他工具。

---

## 12. 当前限制

诚实说明本项目**现在不做什么**：

- 仅支持 **Windows 11**（路径、PowerShell 脚本、venv 布局均为 Windows 设计）。
- 目前主要验证于 **WorkBuddy**；ZCode 4.0.0 的配置已按其源码校验，但尚未在 ZCode 会话中做交互式端到端验证。
- 仅对接一个 Muse2API 实例；不做账号池管理、不做额度统计。
- 不支持扫描版 PDF 的 OCR（无文本层即报错）。
- 不解析 DOCX 的批注/页眉页脚/复杂版式，只抽正文文本；PDF 的"修改"不等于无损重建原 PDF。
- 视频最长等待 600 秒；超长任务可调大 `MAX_POLL_SEC`。
- 不支持任意程序执行、不提供插件系统。

---

## 13. 验收记录

以下均在本项目上**实际执行**通过：

- 从零删除 `.venv` 后运行 `install.ps1`：干净安装、依赖校验、双端 MCP 注册与备份。
- `start-muse.ps1` 一键启动：复用已有 Muse2API，从 venv 拉起 Bridge。
- MCP 握手与 7 个工具列表；`muse_status` 真连 18610（鉴权正常，3 个模型）。
- 无令牌 / 错令牌 → HTTP 401；路径穿越 / 白名单外路径 → 明确拒绝。
- 同名保存 → 自动另存 `_1`，原文件不变。
- PDF：真实文本层 `ZCODE-PDF-42` 被 Muse 正确回答；DOCX：正文被正确回答。
- `muse_edit_image`：真实 multipart 上传，原图 SHA-256 前后一致，返回新图。
- `muse_generate_image`：真实下载 1600×1600 WebP。
- `muse_generate_video`：20 秒小兔子唱《小星星》MP4，ffprobe 实测 20.04s / 960×960 / H.264+AAC；抽帧确认画面延续；音频转录确认普通话歌词。

> 测试额度提示：真实生成测试请先只做一张图 / 一段短视频，确认链路后再扩大。

---

## 14. 文档索引

| 文档 | 内容 |
|---|---|
| [README.md](README.md) | 本文件：目的、安装、启动、接入、工具概览、示例、限制 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 架构设计、数据流、模块划分、关键设计决策与取舍 |
| [API_REFERENCE.md](API_REFERENCE.md) | 7 个工具的完整参数/返回值/调用链/错误处理 |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | 常见故障与排查命令 |
| [config.example.json](config.example.json) | 配置模板（密钥用占位符） |

---

## License

MIT — 见 [LICENSE](LICENSE)。
