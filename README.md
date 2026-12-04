# MuseBridge — 小白也能用的本地 Muse 桥

> **一句话**：装上它以后，你在 WorkBuddy / WorkBuddy AI / ZCode 里用 `@` 指一个本地文件，AI 就能真的读到这个文件的**内容**；muse.spark 负责写内容，**MD / HTML / DOCX / PDF 全在你本机生成并落盘**，不用再去 muse.ai 的 workspace 下载。
>
> 它是**Windows 11 本地小工具**，安装在任意盘符都可以，不需要云服务器、不需要数据库、不需要 Node.js，也不会改动你已有的 Muse2API。

English summary: a minimal local MCP bridge on Windows 11. It reads real local files referenced with `@` in ZCode/WorkBuddy, sends their **actual content** (not a path string) to an existing [Muse2API](https://github.com/czg86389-hub/muse2api) instance, and saves results to a fixed local output directory. Single-file Python MCP server over Streamable HTTP, token-protected, no changes to Muse2API. Drive-letter agnostic.

---

## 目录（只看前 8 节就能用起来）

- [0. 先弄明白：这是什么、为什么需要它](#0-先弄明白这是什么为什么需要它)
- [1. 你需要准备什么（依赖清单）](#1-你需要准备什么依赖清单)
- [2. Muse2API 上游项目与使用中发现的问题](#2-muse2api-上游项目与使用中发现的问题)
- [3. 第一步：确认 Muse2API 能用](#3-第一步确认-muse2api-能用)
- [4. 第二步：拿到 API Key](#4-第二步拿到-api-key)
- [5. 第三步：放置项目并填写配置](#5-第三步放置项目并填写配置)
- [6. 第四步：一键安装（install.ps1）](#6-第四步一键安装installps1)
- [7. 第五步：一键启动（start-muse.ps1）](#7-第五步一键启动start-museps1)
- [7.1 网页控制面板：双击即用、可随时重开与退出](#71-网页控制面板双击即用可随时重开与退出)
- [8. 第六步：让 WorkBuddy 认识它](#8-第六步让-workbuddy-认识它)
- [9. 第七步：第一次实测（照着做）](#9-第七步第一次实测照着做)
- [10. 日常怎么用（各种场景复制即可）](#10-日常怎么用各种场景复制即可)
- [11. 路径放在哪 / 结果去哪找](#11-路径放在哪--结果去哪找)
- [12. 常见名词解释（白话版）](#12-常见名词解释白话版)
- [13. 出问题了怎么办](#13-出问题了怎么办)
- [14. ZCode 用户看这里（可选）](#14-zcode-用户看这里可选)
- [15. 给懂行的人：架构与能力边界](#15-给懂行的人架构与能力边界)
- [16. 文档索引](#16-文档索引)

---

## 0. 先弄明白：这是什么、为什么需要它

### 0.1 你平时遇到的尴尬

在 WorkBuddy 里你可能会这么写：

```
@C:\我的文档\合同.pdf  帮我总结一下
```

看起来你"给了文件"，但实际上很多 Agent 只拿到了**一串文件路径文字**，并没有真的打开 PDF 读里面的字。它可能会编内容，或者说"我看不到这个文件"。

原因很简单：**AI 模型在远端服务器上，它读不到你 Windows 电脑磁盘上的文件。**

### 0.2 MuseBridge 帮你补上这一段

```
你 @ 一个本地文件
      ↓
MuseBridge 在【你的电脑】上把文件真实打开、读取内容   ← 关键一步
      ↓
把真实内容传给 Muse.ai（通过你已有的 Muse2API）
      ↓
Muse.ai 处理完，把结果传回
      ↓
MuseBridge 把结果保存到【你的电脑】的 output 文件夹，并告诉 AI 确切路径
```

### 0.3 三个好处

1. **真读文件**：PDF/DOCX 抽真实文本，图片读真实字节，不是只传文件名。
2. **真存本地**：生成的图片/视频、改好的文档，直接落到 `<Bridge 目录>\output\`，不用手动复制。
3. **不折腾**：不改 Muse2API、不装数据库、不装 Node.js、不要 Docker。**项目可以放在任意盘符**（C:、D:、E:、移动硬盘都行），Muse2API 的安装目录会自动探测。

### 0.4 它不是什么

- 不是新的 AI 助手（继续用 WorkBuddy / ZCode）；
- 不是 Muse2API 的替代品或修改版（你原来的服务照常跑）；
- 不是跨平台工具（**目前只支持 Windows 11**）。

---

## 1. 你需要准备什么（依赖清单）

请逐项对照，缺哪个装哪个。

| 序号 | 需要什么 | 怎么确认 / 怎么装 |
|---|---|---|
| ① | **Windows 11** | 右键"此电脑"→ 属性，看系统版本 |
| ② | **Python 3.11 或更新** | 打开 PowerShell（下面教你怎么开），输入 `python --version`，显示 `Python 3.11.x` 或更高即可。没有就去 https://www.python.org/downloads/ 下载安装，**安装时一定勾选 "Add Python to PATH"** |
| ③ | **Muse2API 已安装并能用** | 你之前已经部署过（上游项目见第 2 节），默认端口 18610。第 3 节教你确认 |
| ④ | **Muse2API 的 API Key** | 在 Muse2API 安装目录的 `.env` 文件里，第 4 节教你取 |
| ⑤ | **WorkBuddy 或 ZCode** | 至少一个。本指南主用 WorkBuddy 演示 |
| ⑥ | **PowerShell** | Windows 自带，不用装 |
| ⑦ | **文档生成依赖** | `pypdf / beautifulsoup4 / python-docx / reportlab / markdown`，第 6 步 `install.ps1` 会自动检查并安装 |

### 怎么打开 PowerShell

按键盘 `Win + X`，在弹出菜单里选 **"终端"** 或 **"Windows PowerShell"**。

后面所有以 `powershell` 开头的命令，都在这里执行。

### 一个约定：下文用 `<Bridge 目录>` 代表你解压本项目的文件夹

本文不会写死盘符。你自己解压到哪里，就把 `<Bridge 目录>` 换成那个实际路径。

想省事，可以在 PowerShell 里先设一个变量，后面直接引用：

```powershell
$B = "你的实际路径"   # 例如 "E:\tools\MuseBridge"，改成你自己的
```

---

## 2. Muse2API 上游项目与使用中发现的问题

MuseBridge **依赖** Muse2API，它本身不提供模型能力。请先了解你要接的这个上游。

### 2.1 上游项目

| 名称 | 地址 | 说明 |
|---|---|---|
| Muse2API（上游） | https://github.com/czg86389-hub/muse2api | 把 muse.ai 网页封装成 OpenAI 兼容接口：对话、文生图、文生视频/图生视频、多账号池、Cookie 续期 |
| MuseBridge（本项目） | https://github.com/lcfactorization/muse-bridge | 在 Muse2API 之上补本地文件读写与 MCP 接入 |

Muse2API 采用 FastAPI + uvicorn，默认监听 `127.0.0.1:18610`，通过 CDP 操作一个 Chromium 浏览器实例调用 muse.ai 网页。它负责账号池、Cookie、生成队列；**本项目不修改它的任何源码**。

### 2.2 实际使用中碰到的问题（本项目为什么要这么设计）

以下是核对 Muse2API 1.6.14 的真实源码与 README 后确认的事实，不是猜测。理解它们，就能明白 MuseBridge 为什么在某些地方"绕了一圈"。

**问题 1：没有聊天附件接口 `/v1/chat/attachments`。**

Muse2API 的路由里有 `/v1/chat/completions`、`/v1/images/generations`、`/v1/images/edits`、`/v1/videos` 等，但**没有**普通聊天上传附件的接口。`/v1/images/edits` 虽然支持 multipart 真实上传（`image`/`file` 字段可重复），但那是**生图**接口，返回图片，不是文字回答。

→ MuseBridge 的应对：PDF/DOCX/MD/TXT 由本机抽取真实文本后走 chat 接口；图片才走 `images/edits` 真实上传并返回结果图。工具返回值会如实说明用了哪条路，**不谎称"已看懂附件"**。

**问题 2：`/v1/chat/completions` 遇到 `image_url` 只返回占位符 `[图片]`。**

其源码 `_content_text()` 对 `image_url` 类型直接写入 `[图片]`，不读取图片内容。所以"把图片塞进 chat 消息"并不能让模型看图。

→ MuseBridge 的应对：从不把图片放进 chat 消息。

**问题 3：参考图不让用本机/内网地址（防 SSRF）。**

Muse2API README 明确：参考图 URL 只允许公网地址，把 `http://127.0.0.1:18610/v1/media/xxx.webp` 这类本机地址传给 `/v1/videos` 会被拒绝。

→ MuseBridge 的应对：本地参考图先在 Python 里读成字节，转成 `data:image/...;base64,...` 再传（这是官方推荐做法）。

**问题 4：异步任务返回 HTTP 202 是正常受理，不是失败。**

`POST /v1/images/tasks` 返回 202 + `id`，`POST /v1/videos` 返回 200 + `status: queued`，都必须再轮询 `GET /v1/images/tasks/{id}` 或 `GET /v1/videos/{id}`。

→ MuseBridge 的应对：内置 `_wait_task()` 通用轮询，识别 `completed/succeeded/success/done` 与失败状态，默认每 3 秒问一次、最长 10 分钟。

**问题 5：工具调用（function calling）是模拟协议，不保证可靠。**

Muse2API 源码注释写明：工具调用协议默认不注入，因为实测 muse.ai 助手会明确拒绝输出"伪工具调用"，注入反而污染正常回答。也就是说，**不能把 Muse 当成一定会调 MCP 的 Agent**。

→ MuseBridge 的应对：所有文件读写都在本地 Python 里做，Muse 只负责模型处理。**不依赖 Muse 自己去调工具**，因此整套流程不因 Function Calling 不稳定而失效。

**问题 6：本机代理会干扰 CDP 通信。**

Muse2API 的 `start.ps1` 专门处理 `NO_PROXY`，确保 `127.0.0.1:19210`（CDP 端点）不走代理；若代理没绕开，会直接报错。

→ MuseBridge 的应对：完全沿用 Muse2API 原有的启动脚本，不另起一套，因此这份处理被保留。

**问题 7：附件"上传成功"不等于"上游已解析"。**

Muse2API README 提醒：附件显示在输入框里不代表 muse.ai 一定能正确解析该文件。

→ MuseBridge 的应对：扫描版 PDF 无文本层时明确报错，不用"上传成功"冒充"理解成功"。

**问题 8：文件大小/数量限制。**

单次最多 10 个参考素材、单文件 40 MiB、总计 100 MiB。

→ MuseBridge 的应对：在 Python 侧用完全相同的限制做前置校验，超限直接给出清晰错误，不必等远端拒绝。

### 2.3 版本核对结论

上述结论在 Muse2API **1.6.14**（2026-11-24）上核对。若你用的是其它版本，接口可能有变化；可用 `muse_status` 检查连通性，再按需调整 `config.json`。

---

## 3. 第一步：确认 Muse2API 能用

MuseBridge 是"搭便车"的，必须等你原来的 Muse2API 服务能跑。

### 3.1 看服务在不在

在 PowerShell 里输入：

```powershell
netstat -ano | findstr ":18610"
```

- 如果看到类似 `TCP 127.0.0.1:18610 ... LISTENING`，说明**已经在跑**，跳到 3.2。
- 如果什么都没显示，需要先启动 Muse2API。找到它的安装目录（就是含 `start.ps1` 和 `app.py` 的那个文件夹），例如变量记为 `$M`：

```powershell
$M = "你的 Muse2API 安装路径"   # 例如 "<Muse2API 目录>" 或 "<任意目录>\muse2api"
powershell -ExecutionPolicy Bypass -File "$M\start.ps1"
```

> 这个脚本就是你原来用的启动方式，不会动你的账号、Cookie 和数据。启动后窗口别关。
>
> 不想记路径的话，也可以直接运行本项目的 `start-muse.ps1`，它会自动探测并启动（见第 7 节）。

### 3.2 用浏览器确认

打开浏览器访问：

```
http://127.0.0.1:18610/healthz
```

看到 `ok` 或类似正常响应就对了。

也可以在 PowerShell 里试：

```powershell
curl http://127.0.0.1:18610/healthz
```

---

## 4. 第二步：拿到 API Key

MuseBridge 需要凭这个 Key 才能调用 Muse2API。Key 在 **Muse2API 安装目录**的 `.env` 文件里。

在 PowerShell 里输入（`$M` 用上一节的路径）：

```powershell
Get-Content "$M\.env" | Select-String "MUSE2API_KEY"
```

会显示类似：

```
MUSE2API_KEY=muse_xxxxxxxxxxxxxxxx
```

**把 `=` 后面那一整串复制下来**，等下要填进配置里。

> ⚠️ 这个 Key 等同你的账号凭证，**不要发到群里、不要截图外传、不要提交到 GitHub**。

---

## 5. 第三步：放置项目并填写配置

### 5.1 项目放哪都行

从 GitHub 下载本项目并解压到你喜欢的任意位置，比如：

```
E:\tools\MuseBridge\
```

或 `%USERPROFILE%\MuseBridge\`。**不要求 D 盘**。里面应该有：

```
<Bridge 目录>\
├─ muse_bridge.py          ← 核心程序（不用改）
├─ config.example.json     ← 配置模板
├─ install.ps1             ← 一键安装脚本
├─ start-muse.ps1          ← 一键启动脚本
├─ README.md               ← 本说明
└─ ...（其它文档）
```

### 5.2 生成自己的配置文件

第一步，复制模板（`$B` 用第 1 节约定的 Bridge 目录变量）：

```powershell
Copy-Item "$B\config.example.json" "$B\config.json"
```

第二步，用记事本打开：

```powershell
notepad "$B\config.json"
```

你会看到这样的内容（**示例，路径留空表示自动使用 Bridge 目录下的默认位置**）：

```json
{
  "API_BASE_URL": "http://127.0.0.1:18610",
  "MUSE2API_HOME": "",
  "API_KEY": "<从你的 Muse2API 安装目录\\.env 读取，勿提交>",
  "OUTPUT_DIR": "",
  "ALLOWED_INPUT_ROOTS": [],
  "BRIDGE_TOKEN": "<自动生成，勿提交>",
  "BRIDGE_HOST": "127.0.0.1",
  "BRIDGE_PORT": 18611,
  "REQUEST_TIMEOUT_SEC": 180,
  "POLL_INTERVAL_SEC": 3,
  "MAX_POLL_SEC": 600,
  "MAX_FILE_BYTES": 41943040,
  "MAX_TOTAL_BYTES": 104857600,
  "MAX_FILES": 10
}
```

**只需要改两个必填项**：

1. `API_KEY`：把第 4 节复制的那串 Key 粘进去，替换掉尖括号那一坨。改完类似：
   ```json
   "API_KEY": "muse_xxxxxxxxxxxxxxxx",
   ```
   > 注意：引号要保留，别把引号一起删了。

2. `BRIDGE_TOKEN`：这是**你自己定的密码**，WorkBuddy 连过来时要对上。可以随便写一段字母数字：
   ```json
   "BRIDGE_TOKEN": "mybridge20261204abc",
   ```
   想自动生成也行，在 PowerShell 里执行这句，把输出结果粘进去：
   ```powershell
   "mb_" + [Convert]::ToBase64String((1..24 | ForEach-Object { Get-Random -Max 256 }) -as [byte[]])
   ```

**几个可选项（不填也能用）**：

| 字段 | 留空时的行为 | 什么时候填 |
|---|---|---|
| `MUSE2API_HOME` | 自动探测 Muse2API 目录（推荐） | 探测不到时，填 Muse2API 安装路径 |
| `OUTPUT_DIR` | 用 `<Bridge 目录>\output` | 想把结果存到别处 |
| `ALLOWED_INPUT_ROOTS` | 用 `<Bridge 目录>\input` 和 `<Bridge 目录>\temp` | 想允许读取其它目录 |

路径可以写任意盘符，例如 `"E:\\tools\\MuseBridge\\output"`（JSON 里反斜杠要写成两个）。

保存并关闭记事本（`Ctrl + S`）。

> 提醒：`config.json` 含密钥，已经在 `.gitignore` 里排除，**永远不要上传到 GitHub**。

---

## 6. 第四步：一键安装（install.ps1）

这一步会自动装好 Python 依赖、建好文件夹、并帮你把 WorkBuddy / ZCode 配置好。

在 PowerShell 里执行：

```powershell
powershell -ExecutionPolicy Bypass -File "$B\install.ps1"
```

正常会看到类似输出：

```
========== MuseBridge 安装 ==========
项目目录：E:\tools\MuseBridge
系统 Python：C:\Python314\python.exe
创建虚拟环境（继承系统已装依赖）...
依赖校验通过。
已备份：%USERPROFILE%\.workbuddy\mcp.json.bak-20261204-101053
已注册 muse-bridge → %USERPROFILE%\.workbuddy\mcp.json
...
========== 安装完成 ==========
```

**看到"依赖校验通过"和"已注册 muse-bridge"就成功了。**

### 这一步做了什么（了解即可）

- 在 `<Bridge 目录>` 下建独立的 Python 小环境 `.venv`（不会污染系统 Python）；
- 检查 `mcp`、`httpx`、`pypdf` 三个依赖是否齐全；
- 建好 `input\`、`output\`、`temp\` 文件夹；
- **先备份再修改** WorkBuddy / ZCode 的配置文件，把 MuseBridge 加进去，不覆盖你已有的其他服务。

### 如果卡在下载

脚本会优先复用你系统里已装的包，一般不用下载。如果确实卡在 pip 下载（网络/代理问题），等网络好了重新运行一次上面的命令即可。

---

## 7. 第五步：一键启动（start-muse.ps1）

每次开机后，只需要运行这一个命令：

```powershell
powershell -ExecutionPolicy Bypass -File "$B\start-muse.ps1"
```

正常输出：

```
========== Muse2API + MuseBridge ==========
Bridge 目录：E:\tools\MuseBridge
Muse2API 已在 18610 运行，复用现有进程。
启动 MuseBridge（18611）...
Bridge /health：ok

两个服务均已就绪：
  Muse2API   http://127.0.0.1:18610
  MuseBridge http://127.0.0.1:18611/mcp
```

**这个窗口保持开着**，MuseBridge 就在运行了。

### Muse2API 目录是怎么找到的（不用你记盘符）

`start-muse.ps1` 按以下顺序自动探测，命中第一个"同时含 `start.ps1` 和 `app.py`"的目录就用它：

1. `config.json` 里的 `MUSE2API_HOME`（你显式指定时优先）；
2. 环境变量 `MUSE2API_HOME`；
3. Bridge 目录自身、以及它的父目录下的 `muse2api` / `Muse2API`；
4. **扫描所有盘符根目录**下的 `muse2api` / `Muse2API` / `muse2api-windows`；
5. 用户目录、LocalAppData、Program Files 下的 `muse2api`。

如果 Muse2API **已经在 18610 跑着**，脚本直接复用，连探测都省了。如果配的是**远端 Muse2API**（`API_BASE_URL` 不是本机），脚本也不会去本机找。

探测不到时会给出明确提示，让你在 `config.json` 里填 `MUSE2API_HOME`。

### 确认 Bridge 活着

浏览器打开：

```
http://127.0.0.1:18611/health
```

显示 `ok` 就对了。

---

## 7.1 网页控制面板：双击即用、可随时重开与退出

**最简单的用法：双击 `start.bat`。** 它会自动完成安装检查、启动一个常驻的本地面板后台，并打开控制页面：

```
http://127.0.0.1:18612/
```

脚本**没有任何命令行参数**，路径、端口、等待时间都写在脚本/配置里。第一次运行如果缺依赖，会先自动跑 `install.ps1`。

页面上的按钮：启动全部 / 重启服务 / 停止服务 / 刷新状态 / 打开输出目录 / 退出面板（保留服务）/ 关闭全部并退出。状态灯和日志每 2～5 秒自动刷新。

关键点：

- 面板后台是独立常驻进程（`pythonw.exe`，无黑窗口）。**关掉浏览器页面不会影响 Muse2API 与 MuseBridge**。
- 以后要重新操控，双击 `open-panel.bat`（或直接收藏 `http://127.0.0.1:18612/`），状态、按钮、退出功能都还在。
- “退出面板（保留服务）”只关后台控制进程；两个服务继续跑。“关闭全部并退出”会先停两个服务再退出面板。
- 面板只在 `127.0.0.1` 监听，不对外网开放。
- 状态与日志走 **SSE 事件推送**：页面订阅一次，后端只在状态变化或日志文件真变时推送；端口检测直接用 Windows API，日志监听用目录变更事件。**不启动 netstat、不定时轮询、不会弹 cmd 窗口**；`taskkill` 也已设为静默。

> 老方式 `start-muse.ps1` 仍然可用；`start.bat` 只是把它做成了“双击一次、之后用网页管”的形式。

---

## 8. 第六步：让 WorkBuddy 认识它

第 6 步的 `install.ps1` **已经自动帮你配置好了**。所以大多数情况下你不用手动改任何东西。

但建议你确认一下：

### 8.1 找到配置文件

WorkBuddy / WorkBuddy AI 的 MCP 配置分别在：

```
%USERPROFILE%\.workbuddy\mcp.json
%USERPROFILE%\.workbuddy-ai\mcp.json
```

`install.ps1` 会把两项都注册（文件不存在则跳过），ZCode 走单独的 `.zcode\cli\config.json`。

不知道"你的用户名"是什么？在 PowerShell 里执行：

```powershell
echo $env:USERPROFILE
```

### 8.2 打开看看

```powershell
notepad "$env:USERPROFILE\.workbuddy\mcp.json"
```

里面应该有一项长这样：

```json
"muse-bridge": {
  "type": "streamableHttp",
  "url": "http://127.0.0.1:18611/mcp",
  "headers": { "X-Bridge-Token": "你在 config.json 里写的 BRIDGE_TOKEN" },
  "timeout": 60000
}
```

令牌必须和第 5 步填的 `BRIDGE_TOKEN` **一模一样**。

### 8.3 让配置生效

**关掉 WorkBuddy 重新打开**，或者新开一个会话。MCP 配置通常在启动时读取。

### 8.4 看看工具在不在

在 WorkBuddy 对话框里输入：

```
请调用 muse_status 检查 Muse 服务状态
```

如果它返回了"健康检查 /healthz：HTTP 200、鉴权正常"，说明**全部接通了**。返回值里还会显示 Bridge 目录和输出目录，方便你确认路径。

> 注：某些客户端会把工具名显示成 `mcp__muse-bridge__muse_status`，这是正常的前缀，不是出错。

---

## 9. 第七步：第一次实测（照着做）

按顺序做这三个测试，**先不花钱（不消耗生成额度）**，确认链路通。

### 测试 1：服务体检（免费）

在 WorkBuddy 里说：

```
请调用 muse_status
```

期望看到：

```
健康检查 /healthz：HTTP 200
鉴权 /v1/models：正常，模型数 3
Bridge 目录：<你的 Bridge 目录>
输出目录：<Bridge 目录>\output
```

✅ 通过 → 继续。

### 测试 2：存一个文件（免费）

```
请调用 muse_save_output，内容写"这是 MuseBridge 的测试"，文件名写"测试.md"
```

然后去 `<Bridge 目录>\output\markdown\` 看，应该有 `测试.md`。

再执行一次同样的话，会出现 `测试_1.md` —— **原文件不会被覆盖**，这是刻意设计。

✅ 通过 → 继续。

### 测试 3：真的读一个文档（会消耗一点文本额度）

① 用记事本建一个测试文件：

```powershell
notepad "$B\input\other\测试文档.md"
```

在记事本里写：

```
MuseBridge 测试文档
关键结论：桥接器能真实读取本地文件并交给 Muse 处理。
```

保存关闭。

② 在 WorkBuddy 里说（**注意 `@` 后面是你实际的完整路径**）：

```
@<你的 Bridge 目录>\input\other\测试文档.md
请调用 muse_rewrite_md，把它精简成一句话，保存到 output。
```

③ 去 `<Bridge 目录>\output\markdown\` 看，应该出现一个改写后的新文件；原文件 `测试文档.md` 一字未动。

✅ 三项全过 → 你已经会用了。

### 测试 4（可选）：生成一张图（消耗额度）

```
请调用 muse_generate_image，生成一张蓝色圆形图标，1:1，保存到 output
```

几秒到几十秒后，图片会出现在 `<Bridge 目录>\output\images\`。

---

## 10. 日常怎么用（各种场景复制即可）

> **最关键的一句话**：`@` 引用文件时，AI 必须把**真实绝对路径**传给工具。如果你只说"那个 PDF"，它没法处理。下面示例里的 `<B>` 请换成你的实际 Bridge 目录。

把文件放到 `<Bridge 目录>\input\` 下面（分了 `images\`、`documents\`、`other\` 三个子文件夹），然后这样用：

### 场景 A：问 PDF

```
@<B>\input\documents\合同.pdf
请调用 muse_chat_files，总结这份合同的付款条款，结果保存到 output。
```

### 场景 B：问 Word（DOCX）

```
@<B>\input\documents\报告.docx
请调用 muse_chat_files，这份报告的关键结论是什么？
```

### 场景 C：改 Markdown / TXT

```
@<B>\input\other\文章.md
请调用 muse_rewrite_md，精简为 500 字并保留所有结论。
```

### 场景 D：编辑图片

```
@<B>\input\images\logo.png
请调用 muse_edit_image，改成鲜艳明亮的彩色风格，保留主体构图。
```

### 场景 E：文生图

```
请调用 muse_generate_image，生成一张 16:9 的科技主题宣传图。
```

### 场景 F：图生视频（真实案例）

```
@<B>\input\images\小兔子.webp
请调用 muse_generate_video，以这张图为第一帧，生成 20 秒视频：
小兔子欢天喜地唱普通话儿歌《小星星》，对口型、随节奏摇摆。
resolution 用 480p，输出到 output\videos。
```

这个案例已实测成功：生成 20.04 秒、960×960、带音效的 MP4，音频经转录确认确实是普通话《小星星》歌词。视频耗时约 3 分钟，请耐心等。

### 场景 G：让 muse.spark 直接写成本地文档（最常用）

不用写“请调用工具”，也不用写“保存到哪里”——直接说你要什么：

```
帮我写一份《2026 年度复盘》，带标题和小结表格。
```

Bridge 会自动把“生成文档”的提示词和保存路径打包进请求：模型只返回正文，**文件由 Bridge 在本机真实生成**。默认存到 `output\markdown\muse_auto_时间戳.md`；你提到 PDF / Word / HTML 就自动换成 `.pdf` / `.docx` / `.html` 并存到 `output\documents\`。不需要从 muse.ai workspace 下载。

### 场景 H：读 HTML、改 HTML

```
@<Bridge 目录>\input\other\网页.html
把它改成一页正式说明。
```

Bridge 会先在本机用 BeautifulSoup 抽出 HTML 正文，再交给 Muse 改写，最后在本机写回真正的 `.html`（新文件带 `_muse_时间戳` 后缀，原文件不动）。除非你说“覆盖原文件”，否则不会改原件。

### 场景 I：本机格式转换（不花额度）

```
请调用 muse_convert_file，把 <路径>\网页.html 转成 <路径>\网页.pdf
```

支持 MD/TXT/HTML/DOCX/PDF 之间的读取与再生成；不需要模型参与。

### 场景 J：直接编辑到指定路径（可覆盖，自动备份）

```
请调用 muse_write_file，把这段正文写到 <Bridge 目录>\output\documents\说明.docx，overwrite=true
```

目标必须在 `ALLOWED_WRITE_ROOTS` 内；`overwrite=true` 时会先把旧文件复制成 `*_bak_时间戳`，再写新文件。不传 `overwrite` 则永远另存新文件。

### 工具速查

| 工具名 | 干什么 | 花钱吗 |
|---|---|---|
| `muse_status` | 检查服务是否正常 | 免费 |
| `muse_save_output` | 把文字存成 MD/TXT/HTML/DOCX/PDF | 免费 |
| `muse_read_file` | 本机真实读取 MD/TXT/CSV/HTML/DOCX/PDF | 免费 |
| `muse_write_file` | 按路径写本地文件（可覆盖，自动备份） | 免费 |
| `muse_convert_file` | 本机格式转换 | 免费 |
| `muse_generate_document` | **muse.spark 写正文 + 本机生成文件** | 消耗额度 |
| `muse_chat_files` | 问 PDF/DOCX/HTML/MD/TXT，或处理图片 | 消耗额度 |
| `muse_rewrite_md` | 改写 MD/TXT/CSV/HTML，另存新文件 | 消耗额度 |
| `muse_generate_image` | 文生图 | 消耗额度 |
| `muse_edit_image` | 编辑本地图片 | 消耗额度 |
| `muse_generate_video` | 生成视频（可带参考图） | 消耗额度 |

> 用 Muse 当主模型（OpenAI 兼容）时：把客户端的 base URL 指向 `http://127.0.0.1:18611/v1`，Key 填 `config.json` 的 `API_KEY`。**你什么都不用额外写**：只要话里是“写/生成/修改/编辑/润色/改写/转成”这类意图，代理就自动触发落盘技能，自己选路径和格式，回复尾部告诉你文件在哪。只有当你明确写了“保存到 <路径>\某文件.docx”时，才按你给的路径走。问“怎么写”“什么是”“只输出口令”这类问题不会触发写盘。支持 MD/TXT/CSV/HTML/SVG/JSON/YAML/XML/TOML/INI/LOG/PY/JS/TS/CSS/DOCX/PDF 的真实读写；图片走 `/v1/images/edits|generations`，落盘的是真 PNG/JPG。不想自动落盘可把 `config.json` 的 `AUTO_WRITE_SKILL` 设为 `false`。

---

## 11. 路径放在哪 / 结果去哪找

### 输入放这里（只读）

```
<Bridge 目录>\
├─ input\
│   ├─ images\       图片
│   ├─ documents\    文档
│   └─ other\        其他
└─ temp\             也可以放
```

**放其他位置会报错**：这是安全设计，防止 AI 乱读你电脑上的文件。要放宽，改 `config.json` 的 `ALLOWED_INPUT_ROOTS` 后重启 Bridge。示例配置还可额外放开某个盘符根目录、桌面与下载目录，方便直接编辑既有文件；不需要时把它从配置里删掉即可。

### 输出在这里

```
<Bridge 目录>\output\
├─ images\       生成/编辑的图片
├─ videos\       生成的视频
├─ documents\    本机生成的 HTML/DOCX/PDF
└─ markdown\     文档问答与改写结果（MD/TXT）
```

工具返回的路径就是**真实绝对路径**，直接复制去用即可。同名文件会自动加 `_1`、`_2`，**不会覆盖**；只有显式传 `overwrite=true` 才会覆盖，且会先留 `*_bak_时间戳` 备份。

> 想改输出位置？在 `config.json` 里设置 `OUTPUT_DIR` 为任意路径（任意盘符），重启 Bridge 即可。
>
> 想让工具写到 Bridge 目录之外的既有文件？把那个目录加进 `ALLOWED_WRITE_ROOTS`（读写白名单可以分开配置），重启 Bridge。

---

## 12. 常见名词解释（白话版）

| 名词 | 白话解释 |
|---|---|
| **Muse2API** | 你原来就装好的服务（[上游](https://github.com/czg86389-hub/muse2api)），把 Muse.ai 包装成标准接口。Bridge 通过它调用 Muse |
| **MCP** | 一种让 AI 工具调用外部能力的标准。这里让 WorkBuddy 能调用 MuseBridge 的功能 |
| **Streamable HTTP** | Bridge 和 WorkBuddy 之间说话的方式，走本机网络，不对外 |
| **API Key** | Muse2API 的钥匙，证明"我是主人"，在它的 `.env` 里 |
| **BRIDGE_TOKEN** | MuseBridge 自己的小密码，WorkBuddy 连过来要对上 |
| **白名单** | 只允许读指定文件夹，其他一律拒绝 |
| **绝对路径** | 从盘符开始的完整路径，如 `E:\tools\MuseBridge\input\a.png`；相对路径 `a.png` 不行 |
| **venv** | Python 的独立小环境，装依赖不污染系统 |
| **轮询** | 视频生成要几分钟，Bridge 每隔几秒去问一次"好了没" |
| **data URL** | 把本地文件的内容编码成文本直接传，避免远端去读你的磁盘 |

---

## 13. 出问题了怎么办

### 13.1 三步快速体检

```powershell
# ① 两个服务在不在
netstat -ano | findstr ":18610"
netstat -ano | findstr ":18611"

# ② Bridge 活着吗（$B 是你的 Bridge 目录）
& "$B\.venv\Scripts\python.exe" "$B\muse_bridge.py"
#   前台运行看日志；另开窗口 curl：
curl http://127.0.0.1:18611/health
#   期望：ok

# ③ Muse2API 活着吗
curl http://127.0.0.1:18610/healthz
```

### 13.2 常见症状对照表

| 症状 | 原因 | 解决办法 |
|---|---|---|
| WorkBuddy 找不到工具 | 配置没生效 | 重启 WorkBuddy / 新开会话 |
| 工具调用报 401 | 令牌不对 | 核对 `config.json` 的 `BRIDGE_TOKEN` 和客户端配置，必须完全一致 |
| `muse_status` 鉴权失败 | API Key 不对 | 重新核对 Muse2API 目录 `.env` 的 Key，填进 `config.json` 后重启 Bridge |
| 启动脚本说"未找到 Muse2API 安装目录" | 自动探测没命中 | 在 `config.json` 填 `MUSE2API_HOME`，或设环境变量 `MUSE2API_HOME` |
| 报"路径不在白名单" | 文件放错地方 | 把文件复制到 `<Bridge 目录>\input\` 下 |
| 报"文件不存在" | 路径写错 | 用 `@` 选文件时给完整路径 |
| 报"PDF 没有可抽取的文本层" | 扫描版 PDF | 本项目不含 OCR，先用别的工具转成可搜索 PDF |
| 报"读取 PDF 需要 pypdf" | 缺依赖 | 重新运行 `install.ps1` |
| PowerShell 中文乱码 / 脚本语法错 | `.ps1` 少了 BOM | 用编辑器另存为 UTF-8 with BOM，或重新解压项目 |
| 视频任务超时 | 超过 10 分钟 | 把 `config.json` 的 `MAX_POLL_SEC` 调大（如 1800），重启 Bridge |

### 13.3 看实时日志

关掉当前 Bridge 窗口，在 PowerShell 前台运行：

```powershell
& "$B\.venv\Scripts\python.exe" "$B\muse_bridge.py"
```

所有日志会直接打印在窗口里，方便定位。

### 13.4 更详细的排查

见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md)。

---

## 14. ZCode 用户看这里（可选）

如果你也用 ZCode 4.0.0，`install.ps1` 同样会帮你注册。配置在：

```
%USERPROFILE%\.zcode\cli\config.json
```

对应条目：

```json
"muse-bridge": {
  "type": "http",
  "url": "http://127.0.0.1:18611/mcp",
  "enabled": true,
  "timeoutMs": 60000,
  "protocolVersion": "legacy",
  "headers": { "X-Bridge-Token": "<同上>" }
}
```

`protocolVersion: "legacy"` 不要删：MuseBridge 用的是 `2025-11-25` 握手，显式写 legacy 可避免 ZCode 先探测新协议造成误判。

ZCode 里工具名会是 `mcp__muse-bridge__<工具名>`，正常现象。

**把 muse.spark 切到桥接代理**：ZCode 4.x 的模型供应商配置在
`%USERPROFILE%\.zcode\v2\provider_config.json`，WorkBuddy 在
`%USERPROFILE%\.workbuddy\models.json`。把 `muse-spark` 那一项的 `url` / `baseUrl`
从 `http://127.0.0.1:18610/v1` 改成 `http://127.0.0.1:18611/v1`，Key 不变，重启客户端。
否则模型还是直连 Muse2API，文件感知代理不会生效，生成物仍要回 muse.ai workspace 取。

**两个客户端共用同一个 Bridge 进程**，不复制代码、不开两套。

---

## 15. 给懂行的人：架构与能力边界

### 15.1 架构

```
双击 start.bat（零参数）
   └─ bridge_ctl.py :18612  常驻面板后台 + HTML 控制页
        ├─ Muse2API   :18610   上游项目的账号池 / Chromium / 生成队列（不改动）
        └─ MuseBridge :18611  单文件 MCP 服务 + 本机文件读写 + 自动落盘 + 令牌鉴权
               ↑ MCP Streamable HTTP
        WorkBuddy / ZCode
```

代码结构：`muse_bridge.py` 内分配置层、文件层、协议适配层、工具层、传输层。所有路径相对脚本自身推导，项目放任意盘符均可。

### 15.2 真实接口（Muse2API 1.6.14 核对）

`GET /healthz`、`GET /v1/models`、`POST /v1/chat/completions`、`POST /v1/images/generations`、`POST /v1/images/edits`、`GET /v1/images/tasks/{id}`、`POST /v1/videos`、`GET /v1/videos/{id}`、`GET /v1/media/{name}`。**没有** `/v1/chat/attachments`。

### 15.3 能力边界（重要，避免误会）

- MD/TXT/CSV/HTML/DOCX/PDF：本机抽真实文本 → chat 接口；扫描件无文本层会明确报错。
- 生成物：MD/TXT 直接写文本；HTML 用 BeautifulSoup + Markdown 转换；DOCX 用 python-docx；PDF 用 reportlab + 微软雅黑中文字体。**全部在本机生成，不访问 muse.ai workspace**。
- 图片：走 `/v1/images/edits` **真实 multipart 上传**，返回的是**生成结果图**，不是"看图回答的文字"。工具返回值会如实说明，不虚构"已看懂附件"。
- 绝不把 Windows 路径字符串发给远端服务器；先本机读取真实内容再上传。模型代理强制 `stream=false`，拿到完整回复后才按"保存到 <路径>"意图落盘。
- 更多上游限制见 [第 2 节](#2-muse2api-上游项目与使用中发现的问题)。

### 15.4 安全

只监听 `127.0.0.1`；令牌鉴权；读/写两套路径白名单 + 符号链接真实目标判断 + 防穿越；扩展名与大小限制；默认不覆盖，显式覆盖会先备份；不删除用户文件；不执行任意 Shell 命令。

### 15.5 当前限制

仅 Windows 11；主要验证于 WorkBuddy（ZCode 配置已按其 4.0.0 源码校验，但未做交互式端到端）；单 Muse2API 实例；无 OCR；不做额度统计。

### 15.6 验收记录

从零安装、双端注册、MCP 握手、401 鉴权、路径穿越拒绝、同名不覆盖、PDF 文本层识别（`ZCODE-PDF-42`）、DOCX 正文回答、图片真实上传且原图 hash 不变、20 秒视频（20.04s / 960×960 / H.264+AAC / 10.6MB，音频转录确认普通话歌词）——均已实际执行通过。新增本地文档链路由 `tests/test_local_docs.py` 覆盖：代理/MCP 工具均在本机生成可打开的 MD/HTML/DOCX/PDF，PDF 中文文本可由 PyMuPDF 抽出，HTML 正文可被真实读回。

---

## 16. 文档索引

| 文档 | 内容 |
|---|---|
| [README.md](README.md) | 本文件：零基础 step by step 使用指南 + Muse2API 上游与踩坑 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 架构设计、数据流、关键取舍 |
| [API_REFERENCE.md](API_REFERENCE.md) | 7 个工具的完整参数与返回值 |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | 详细故障排查 |
| [CHANGELOG.md](CHANGELOG.md) | 版本记录 |
| [config.example.json](config.example.json) | 配置模板（含读写白名单与 PDF 字体设置） |
| [bridge_ctl.py](bridge_ctl.py) / [control.html](control.html) | 常驻控制面板后台与网页界面 |
| [start.bat](start.bat) / [open-panel.bat](open-panel.bat) | 零参数一键启动 / 重新打开面板 |
| [tests/test_local_docs.py](tests/test_local_docs.py) | 回归测试：模拟 Muse 上游，验证自动落盘、MD/HTML/DOCX/PDF 本机生成与 HTML 读取 |

---

## License

MIT — 见 [LICENSE](LICENSE)。上游 Muse2API 见其[各自仓库](https://github.com/czg86389-hub/muse2api)的许可声明。
