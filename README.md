# MuseBridge — 小白也能用的本地 Muse 桥

> **一句话**：装上它以后，你在 WorkBuddy 或 ZCode 里用 `@` 指一个本地文件，AI 就能真的读到这个文件的**内容**，处理完的结果会自动存回你电脑的固定文件夹。
>
> 它是**Windows 11 本地小工具**，不需要云服务器、不需要数据库、不需要 Node.js，也不会改动你已有的 Muse2API。

---

## 目录（只看前 6 节就能用起来）

- [0. 先弄明白：这是什么、为什么需要它](#0-先弄明白这是什么为什么需要它)
- [1. 你需要准备什么（依赖清单）](#1-你需要准备什么依赖清单)
- [2. 第一步：确认 Muse2API 能用](#2-第一步确认-muse2api-能用)
- [3. 第二步：拿到 API Key](#3-第二步拿到-api-key)
- [4. 第三步：拿到本项目并填写配置](#4-第三步拿到本项目并填写配置)
- [5. 第四步：一键安装（install.ps1）](#5-第四步一键安装installps1)
- [6. 第五步：一键启动（start-muse.ps1）](#6-第五步一键启动start-muse.ps1)
- [7. 第六步：让 WorkBuddy 认识它](#7-第六步让-workbuddy-认识它)
- [8. 第七步：第一次实测（照着做）](#8-第七步第一次实测照着做)
- [9. 日常怎么用（各种场景复制即可）](#9-日常怎么用各种场景复制即可)
- [10. 结果去哪找 / 文件怎么放](#10-结果去哪找--文件怎么放)
- [11. 常见名词解释（白话版）](#11-常见名词解释白话版)
- [12. 出问题了怎么办](#12-出问题了怎么办)
- [13. ZCode 用户看这里（可选）](#13-zcode-用户看这里可选)
- [14. 给懂行的人：架构与能力边界](#14-给懂行的人架构与能力边界)
- [15. 文档索引](#15-文档索引)

---

## 0. 先弄明白：这是什么、为什么需要它

### 0.1 你平时遇到的尴尬

在 WorkBuddy 里你可能会这么写：

```
@D:\我的文档\合同.pdf  帮我总结一下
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
2. **真存本地**：生成的图片/视频、改好的文档，直接落到 `D:\MuseBridge\output\`，不用手动复制。
3. **不折腾**：不改 Muse2API、不装数据库、不装 Node.js、不要 Docker。一个 Python 文件 + 两个脚本。

### 0.4 它不是什么

- 不是新的 AI 助手（继续用 WorkBuddy / ZCode）；
- 不是 Muse2API 的替代品（你原来的服务照常跑）；
- 不是跨平台工具（**目前只支持 Windows 11**）。

---

## 1. 你需要准备什么（依赖清单）

请逐项对照，缺哪个装哪个。

| 序号 | 需要什么 | 怎么确认 / 怎么装 |
|---|---|---|
| ① | **Windows 11** | 右键"此电脑"→ 属性，看系统版本 |
| ② | **Python 3.11 或更新** | 打开 PowerShell（下面教你怎么开），输入 `python --version`，显示 `Python 3.11.x` 或更高即可。没有就去 https://www.python.org/downloads/ 下载安装，**安装时一定勾选 "Add Python to PATH"** |
| ③ | **Muse2API 已安装并能用** | 你之前已经部署过（默认在 `D:\muse2api`，端口 18610）。本文第 2 节教你确认 |
| ④ | **Muse2API 的 API Key** | 在 `D:\muse2api\.env` 文件里，第 3 节教你取 |
| ⑤ | **WorkBuddy 或 ZCode** | 至少一个。本指南主用 WorkBuddy 演示 |
| ⑥ | **PowerShell** | Windows 自带，不用装 |

### 怎么打开 PowerShell

按键盘 `Win + X`，在弹出菜单里选 **"终端"** 或 **"Windows PowerShell"**。

后面所有以 `powershell` 开头的命令，都在这里执行。

### 一个小提醒：如果复制命令报错

- 路径里有中文或空格时，命令里已经加了引号，照抄即可；
- 如果提示"无法加载文件，因为在此系统上禁止运行脚本"，说明要加 `-ExecutionPolicy Bypass`，本文的命令都已经加了；
- 不要直接双击 `.ps1` 文件，一定要用本文给的命令。

---

## 2. 第一步：确认 Muse2API 能用

MuseBridge 是"搭便车"的，必须等你原来的 Muse2API 服务能跑。

### 2.1 看服务在不在

在 PowerShell 里输入：

```powershell
netstat -ano | findstr ":18610"
```

- 如果看到类似 `TCP 127.0.0.1:18610 ... LISTENING`，说明**已经在跑**，跳到 2.2。
- 如果什么都没显示，先启动它：

```powershell
powershell -ExecutionPolicy Bypass -File D:\muse2api\start.ps1
```

> 这个脚本就是你原来用的启动方式，不会动你的账号、Cookie 和数据。启动后窗口别关。

### 2.2 用浏览器确认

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

## 3. 第二步：拿到 API Key

MuseBridge 需要凭这个 Key 才能调用 Muse2API。

在 PowerShell 里输入：

```powershell
Get-Content D:\muse2api\.env | Select-String "MUSE2API_KEY"
```

会显示类似：

```
MUSE2API_KEY=muse_xxxxxxxxxxxxxxxx
```

**把 `=` 后面那一整串复制下来**，等下要填进配置里。

> ⚠️ 这个 Key 等同你的账号凭证，**不要发到群里、不要截图外传、不要提交到 GitHub**。

---

## 4. 第三步：拿到本项目并填写配置

### 4.1 项目在哪

本指南假设项目放在：

```
D:\MuseBridge\
```

里面应该有这些文件：

```
D:\MuseBridge\
├─ muse_bridge.py          ← 核心程序（不用改）
├─ config.example.json     ← 配置模板
├─ install.ps1             ← 一键安装脚本
├─ start-muse.ps1          ← 一键启动脚本
├─ README.md               ← 本说明
└─ ...（文档文件）
```

如果你是从 GitHub 下载的 zip，解压到 `D:\MuseBridge\` 即可。

### 4.2 生成自己的配置文件

第一步，复制模板。在 PowerShell 里执行：

```powershell
Copy-Item D:\MuseBridge\config.example.json D:\MuseBridge\config.json
```

第二步，用记事本打开 `D:\MuseBridge\config.json`：

```powershell
notepad D:\MuseBridge\config.json
```

你会看到这样的内容（**示例**）：

```json
{
  "API_BASE_URL": "http://127.0.0.1:18610",
  "API_KEY": "<从 D://muse2api//.env 读取，勿提交>",
  "OUTPUT_DIR": "D:/MuseBridge/output",
  "ALLOWED_INPUT_ROOTS": ["D:/MuseBridge/input", "D:/MuseBridge/temp"],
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

**只需要改两个地方**：

1. `API_KEY`：把第 3 节复制的那串 Key 粘进去，替换掉尖括号那一坨。改完类似：
   ```json
   "API_KEY": "muse_xxxxxxxxxxxxxxxx",
   ```
   > 注意：引号要保留，别把引号一起删了。

2. `BRIDGE_TOKEN`：这是**你自己定的密码**，WorkBuddy 连过来时要对上。可以随便写一段字母数字，比如：
   ```json
   "BRIDGE_TOKEN": "mybridge20261204abc",
   ```
   想自动生成也行，在 PowerShell 里执行这句，把输出结果粘进去：
   ```powershell
   "mb_" + [Convert]::ToBase64String((1..24 | ForEach-Object { Get-Random -Max 256 }) -as [byte[]])
   ```

其余字段**保持默认就行**，不用动。

保存并关闭记事本（`Ctrl + S`）。

> 提醒：`config.json` 含密钥，已经在 `.gitignore` 里排除，**永远不要上传到 GitHub**。

---

## 5. 第四步：一键安装（install.ps1）

这一步会自动装好 Python 依赖、建好文件夹、并帮你把 WorkBuddy / ZCode 配置好。

在 PowerShell 里执行：

```powershell
powershell -ExecutionPolicy Bypass -File D:\MuseBridge\install.ps1
```

正常会看到类似输出：

```
========== MuseBridge 安装 ==========
项目目录：D:\MuseBridge
系统 Python：C:\Python314\python.exe
创建虚拟环境（继承系统已装依赖）...
依赖校验通过。
已备份：C:\Users\你的用户名\.workbuddy\mcp.json.bak-20261204-101053
已注册 muse-bridge → C:\Users\你的用户名\.workbuddy\mcp.json
...
========== 安装完成 ==========
```

**看到"依赖校验通过"和"已注册 muse-bridge"就成功了。**

### 这一步做了什么（了解即可）

- 建了一个独立的 Python 小环境 `.venv`（不会污染你系统里的 Python）；
- 检查 `mcp`、`httpx`、`pypdf` 这三个依赖是否齐全；
- 建好 `input\`、`output\`、`temp\` 文件夹；
- **先备份再修改** WorkBuddy / ZCode 的配置文件，把 MuseBridge 加进去，不覆盖你已有的其他服务。

### 如果卡在下载

脚本会优先复用你系统里已装的包，一般不用下载。如果确实卡在 pip 下载（网络/代理问题），等网络好了重新运行一次上面的命令即可。

---

## 6. 第五步：一键启动（start-muse.ps1）

每次开机后，只需要运行这一个命令：

```powershell
powershell -ExecutionPolicy Bypass -File D:\MuseBridge\start-muse.ps1
```

正常输出：

```
========== Muse2API + MuseBridge ==========
Muse2API 已在 18610 运行，复用现有进程。
启动 MuseBridge（18611）...
Bridge /health：ok

两个服务均已就绪：
  Muse2API   http://127.0.0.1:18610
  MuseBridge http://127.0.0.1:18611/mcp
```

**这个窗口保持开着**，MuseBridge 就在运行了。

脚本很聪明：

- Muse2API 已经开着 → 直接复用，不重复启动；
- MuseBridge 已经开着 → 也不重复启动；
- 两个都关着 → 都帮你拉起来。

### 确认 Bridge 活着

浏览器打开：

```
http://127.0.0.1:18611/health
```

显示 `ok` 就对了。

---

## 7. 第六步：让 WorkBuddy 认识它

第 5 步的 `install.ps1` **已经自动帮你配置好了**。所以大多数情况下你不用手动改任何东西。

但建议你确认一下：

### 7.1 找到配置文件

WorkBuddy 的 MCP 配置在：

```
C:\Users\你的用户名\.workbuddy\mcp.json
```

不知道"你的用户名"是什么？在 PowerShell 里执行：

```powershell
echo $env:USERPROFILE
```

### 7.2 打开看看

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

令牌必须和第 4 步填的 `BRIDGE_TOKEN` **一模一样**。

### 7.3 让配置生效

**关掉 WorkBuddy 重新打开**，或者新开一个会话。MCP 配置通常在启动时读取。

### 7.4 看看工具在不在

在 WorkBuddy 对话框里输入：

```
请调用 muse_status 检查 Muse 服务状态
```

如果它返回了"健康检查 /healthz：HTTP 200、鉴权正常"，说明**全部接通了**。

> 注：某些客户端会把工具名显示成 `mcp__muse-bridge__muse_status`，这是正常的前缀，不是出错。

---

## 8. 第七步：第一次实测（照着做）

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
输出目录：D:\MuseBridge\output
```

✅ 通过 → 继续。

### 测试 2：存一个文件（免费）

```
请调用 muse_save_output，内容写"这是 MuseBridge 的测试"，文件名写"测试.md"
```

然后去 `D:\MuseBridge\output\markdown\` 看，应该有 `测试.md`。

再执行一次同样的话，会出现 `测试_1.md` —— **原文件不会被覆盖**，这是刻意设计。

✅ 通过 → 继续。

### 测试 3：真的读一个文档（会消耗一点文本额度）

① 用记事本建一个测试文件：

```powershell
notepad D:\MuseBridge\input\other\测试文档.md
```

在记事本里写：

```
MuseBridge 测试文档
关键结论：桥接器能真实读取本地文件并交给 Muse 处理。
```

保存关闭。

② 在 WorkBuddy 里说（**注意 `@` 后面是真实路径**）：

```
@D:\MuseBridge\input\other\测试文档.md
请调用 muse_rewrite_md，把它精简成一句话，保存到 output。
```

③ 去 `D:\MuseBridge\output\markdown\` 看，应该出现一个改写后的新文件；原文件 `测试文档.md` 一字未动。

✅ 三项全过 → 你已经会用了。

### 测试 4（可选）：生成一张图（消耗额度）

```
请调用 muse_generate_image，生成一张蓝色圆形图标，1:1，保存到 output
```

几秒到几十秒后，图片会出现在 `D:\MuseBridge\output\images\`。

---

## 9. 日常怎么用（各种场景复制即可）

> **最关键的一句话**：`@` 引用文件时，AI 必须把**真实绝对路径**传给工具。如果你只说"那个 PDF"，它没法处理。所以养成习惯：写完整路径。

把文件放到 `D:\MuseBridge\input\` 下面（分了 `images\`、`documents\`、`other\` 三个子文件夹），然后这样用：

### 场景 A：问 PDF

```
@D:\MuseBridge\input\documents\合同.pdf
请调用 muse_chat_files，总结这份合同的付款条款，结果保存到 output。
```

### 场景 B：问 Word（DOCX）

```
@D:\MuseBridge\input\documents\报告.docx
请调用 muse_chat_files，这份报告的关键结论是什么？
```

### 场景 C：改 Markdown / TXT

```
@D:\MuseBridge\input\other\文章.md
请调用 muse_rewrite_md，精简为 500 字并保留所有结论。
```

### 场景 D：编辑图片

```
@D:\MuseBridge\input\images\logo.png
请调用 muse_edit_image，改成鲜艳明亮的彩色风格，保留主体构图。
```

### 场景 E：文生图

```
请调用 muse_generate_image，生成一张 16:9 的科技主题宣传图。
```

### 场景 F：图生视频（真实案例）

```
@D:\MuseBridge\input\images\小兔子.webp
请调用 muse_generate_video，以这张图为第一帧，生成 20 秒视频：
小兔子欢天喜地唱普通话儿歌《小星星》，对口型、随节奏摇摆。
resolution 用 480p，输出到 output\videos。
```

这个案例已实测成功：生成 20.04 秒、960×960、带音效的 MP4，音频经转录确认确实是普通话《小星星》歌词。视频耗时约 3 分钟，请耐心等。

### 七个工具速查

| 工具名 | 干什么 | 花钱吗 |
|---|---|---|
| `muse_status` | 检查服务是否正常 | 免费 |
| `muse_save_output` | 把文字存到 output | 免费 |
| `muse_chat_files` | 问 PDF/DOCX/MD/TXT，或处理图片 | 消耗额度 |
| `muse_rewrite_md` | 改写 MD/TXT，另存新文件 | 消耗额度 |
| `muse_generate_image` | 文生图 | 消耗额度 |
| `muse_edit_image` | 编辑本地图片 | 消耗额度 |
| `muse_generate_video` | 生成视频（可带参考图） | 消耗额度 |

---

## 10. 结果去哪找 / 文件怎么放

### 输入放这里（只读）

```
D:\MuseBridge\input\
├─ images\       图片
├─ documents\    文档
└─ other\        其他
```

还有 `D:\MuseBridge\temp\` 也可以放。

**放其他位置会报错**：这是安全设计，防止 AI 乱读你电脑上的文件。要放宽，改 `config.json` 的 `ALLOWED_INPUT_ROOTS` 后重启 Bridge。

### 输出在这里

```
D:\MuseBridge\output\
├─ images\       生成/编辑的图片
├─ videos\       生成的视频
├─ documents\    预留
└─ markdown\     文档问答与改写结果
```

工具返回的路径就是**真实绝对路径**，直接复制去用即可。同名文件会自动加 `_1`、`_2`，**永远不会覆盖**。

---

## 11. 常见名词解释（白话版）

| 名词 | 白话解释 |
|---|---|
| **Muse2API** | 你原来就装好的服务，把 Muse.ai 包装成标准接口。Bridge 通过它调用 Muse |
| **MCP** | 一种让 AI 工具调用外部能力的标准。这里让 WorkBuddy 能调用 MuseBridge 的功能 |
| **Streamable HTTP** | Bridge 和 WorkBuddy 之间说话的方式，走本机网络，不对外 |
| **API Key** | Muse2API 的钥匙，证明"我是主人"，在 `.env` 里 |
| **BRIDGE_TOKEN** | MuseBridge 自己的小密码，WorkBuddy 连过来要对上 |
| **白名单** | 只允许读指定文件夹，其他一律拒绝 |
| **绝对路径** | 从盘符开始的完整路径，如 `D:\MuseBridge\input\a.png`；相对路径 `a.png` 不行 |
| **venv** | Python 的独立小环境，装依赖不污染系统 |
| **轮询** | 视频生成要几分钟，Bridge 每隔 3 秒去问一次"好了没" |

---

## 12. 出问题了怎么办

### 12.1 三步快速体检

```powershell
# ① 两个服务在不在
netstat -ano | findstr ":18610"
netstat -ano | findstr ":18611"

# ② Bridge 活着吗
curl http://127.0.0.1:18611/health
# 期望：ok

# ③ Muse2API 活着吗
curl http://127.0.0.1:18610/healthz
```

### 12.2 常见症状对照表

| 症状 | 原因 | 解决办法 |
|---|---|---|
| WorkBuddy 找不到工具 | 配置没生效 | 重启 WorkBuddy / 新开会话 |
| 工具调用报 401 | 令牌不对 | 核对 `config.json` 的 `BRIDGE_TOKEN` 和客户端配置，必须完全一致 |
| `muse_status` 鉴权失败 | API Key 不对 | 重新核对 `D:\muse2api\.env` 的 Key，填进 `config.json` 后重启 Bridge |
| 报"路径不在白名单" | 文件放错地方 | 把文件复制到 `D:\MuseBridge\input\` 下 |
| 报"文件不存在" | 路径写错 | 用 `@` 选文件时给完整路径 |
| 报"PDF 没有可抽取的文本层" | 扫描版 PDF | 本项目不含 OCR，先用别的工具转成可搜索 PDF |
| 报"读取 PDF 需要 pypdf" | 缺依赖 | 重新运行 `install.ps1` |
| PowerShell 中文乱码 / 脚本语法错 | `.ps1` 少了 BOM | 用编辑器另存为 UTF-8 with BOM，或重新解压项目 |
| 视频任务超时 | 超过 10 分钟 | 把 `config.json` 的 `MAX_POLL_SEC` 调大（如 1800），重启 Bridge |

### 12.3 看实时日志

关掉当前 Bridge 窗口，在 PowerShell 前台运行：

```powershell
D:\MuseBridge\.venv\Scripts\python.exe D:\MuseBridge\muse_bridge.py
```

所有日志会直接打印在窗口里，方便定位。

### 12.4 更详细的排查

见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md)。

---

## 13. ZCode 用户看这里（可选）

如果你也用 ZCode 4.0.0，`install.ps1` 同样会帮你注册。配置在：

```
C:\Users\你的用户名\.zcode\cli\config.json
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

**两个客户端共用同一个 Bridge 进程**，不复制代码、不开两套。

---

## 14. 给懂行的人：架构与能力边界

### 14.1 架构

```
一个入口 start-muse.ps1（同时管控两个进程）
   ├─ Muse2API  :18610   原有账号池 / Chromium / 生成队列（不改动）
   └─ MuseBridge :18611  单文件 MCP 服务 + 本机文件读写 + 令牌鉴权
          ↑ MCP Streamable HTTP
   WorkBuddy / ZCode
```

代码结构：`muse_bridge.py`（约 640 行）内分配置层、文件层、协议适配层、工具层、传输层。

### 14.2 真实接口（Muse2API 1.6.14 核对）

`GET /healthz`、`GET /v1/models`、`POST /v1/chat/completions`、`POST /v1/images/generations`、`POST /v1/images/edits`、`GET /v1/images/tasks/{id}`、`POST /v1/videos`、`GET /v1/videos/{id}`、`GET /v1/media/{name}`。

### 14.3 能力边界（重要，避免误会）

- 当前 Muse2API **没有** `/v1/chat/attachments`。
- PDF/DOCX/MD/TXT：本机抽真实文本 → chat 接口；扫描件无文本层会明确报错。
- 图片：走 `/v1/images/edits` **真实 multipart 上传**，返回的是**生成结果图**，不是"看图回答的文字"。工具返回值会如实说明，不虚构"已看懂附件"。
- 绝不把 Windows 路径字符串发给远端服务器；先本机读取真实内容再上传。

### 14.4 安全

只监听 `127.0.0.1`；令牌鉴权；路径白名单 + 符号链接真实目标判断 + 防穿越；扩展名与大小限制；不覆盖、不删除；不执行任意 Shell 命令。

### 14.5 当前限制

仅 Windows 11；主要验证于 WorkBuddy（ZCode 配置已按其 4.0.0 源码校验，但未做交互式端到端）；单 Muse2API 实例；无 OCR；不做额度统计。

### 14.6 验收记录

从零安装、双端注册、MCP 握手、401 鉴权、路径穿越拒绝、同名不覆盖、PDF 文本层识别（`ZCODE-PDF-42`）、DOCX 正文回答、图片真实上传且原图 hash 不变、20 秒视频（20.04s / 960×960 / H.264+AAC / 10.6MB，音频转录确认普通话歌词）——均已实际执行通过。

---

## 15. 文档索引

| 文档 | 内容 |
|---|---|
| [README.md](README.md) | 本文件：零基础 step by step 使用指南 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 架构设计、数据流、关键取舍 |
| [API_REFERENCE.md](API_REFERENCE.md) | 7 个工具的完整参数与返回值 |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | 详细故障排查 |
| [CHANGELOG.md](CHANGELOG.md) | 版本记录 |
| [config.example.json](config.example.json) | 配置模板 |

---

## License

MIT — 见 [LICENSE](LICENSE)。
