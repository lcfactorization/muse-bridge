# MuseBridge 故障排查

按"先确认服务、再确认鉴权、最后确认工具"的顺序排查。

本文中的 `$B` 指你的 Bridge 安装目录（可任意盘符）。先设置一次：

```powershell
$B = "你的实际 Bridge 路径"
```

`$M` 指 Muse2API 安装目录（可从 `config.json` 的 `MUSE2API_HOME` 获得）。

---

## 快速体检

```powershell
# 1. 两个端口是否监听
netstat -ano | findstr ":18610"
netstat -ano | findstr ":18611"

# 2. Bridge 健康检查（无需令牌）
curl http://127.0.0.1:18611/health
# 期望输出：ok

# 3. Muse2API 健康检查
curl http://127.0.0.1:18610/healthz
```

在 WorkBuddy / ZCode 中调用 `muse_status`，期望看到 `/healthz: HTTP 200` 且 `/v1/models: 正常`。

---

## 问题清单

### 1. 客户端看不到工具 / 连接失败

| 可能原因 | 排查 |
|---|---|
| Bridge 没启动 | `netstat` 看 18611；没有就运行 `start-muse.ps1` |
| 客户端配置未生效 | 改完 MCP 配置后，新开一个会话再试 |
| 地址写错 | 必须是 `http://127.0.0.1:18611/mcp`，不是根路径 |
| 鉴权失败 | 用 `curl -H "X-Bridge-Token: <你的令牌>" http://127.0.0.1:18611/mcp` 测试；无令牌应为 401 |
| 令牌不一致 | 客户端 header 必须与 `config.json` 的 `BRIDGE_TOKEN` 完全一致 |

手工验证鉴权：

```powershell
# 期望 401
curl -X POST http://127.0.0.1:18611/mcp
# 期望 200/SSE
curl -X POST http://127.0.0.1:18611/mcp -H "X-Bridge-Token: <你的令牌>" `
  -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" `
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'
```

### 2. ZCode 里工具名带 `mcp__muse-bridge__` 前缀

这是正常的命名空间前缀，不是工具找不到。以本次注册结果为准。如果 `muse_status` 能调用，说明注册成功。

### 3. ZCode 报"协议不兼容 / 协议协商失败"

ZCode 4.0.0 默认 `auto` 会先探测 modern 协议；MuseBridge 是 legacy era（`2025-11-25`）。确认配置里有：

```json
"protocolVersion": "legacy"
```

该字段在 ZCode 4.0.0 schema 中是合法枚举值。

### 4. `muse_status` 显示鉴权失败

`config.json` 的 `API_KEY` 与 Muse2API 不一致。查看 Muse2API 的 Key：

`$M` 为你的 Muse2API 安装目录（可从 `config.json` 的 `MUSE2API_HOME` 获得）：

```powershell
$M = "<你的 Muse2API 安装目录>"
# 只显示前 4 位，避免泄露
(Get-Content "$M\.env" | Where-Object { $_ -like 'MUSE2API_KEY=*' }) -replace '=(.{4}).*','=$1****'
```

把它完整填入 `config.json`，重启 Bridge。

### 5. 路径被拒绝

```
ValueError: 路径不在 ALLOWED_INPUT_ROOTS 白名单内
```

把文件复制到 `<Bridge 目录>\input\` 下再 `@` 引用。也可以修改 `config.json` 的 `ALLOWED_INPUT_ROOTS` 增加目录（改后重启 Bridge）。

写入时若报 `写入路径不在 ALLOWED_WRITE_ROOTS 白名单内`，说明读白名单与写白名单是分开的：把目标目录加进 `config.json` 的 `ALLOWED_WRITE_ROOTS` 后重启 Bridge。显式 `overwrite=true` 会先留 `*_bak_时间戳` 备份。

注意：`<Bridge 目录>\..\某个其它目录\app.py` 这类穿越路径会被 `resolve()` 解析后拒绝，属预期行为。

### 6. PDF 报"没有可抽取的文本层"

扫描版 PDF 没有文字层。本项目不含 OCR，需先用其他工具 OCR 成可搜索 PDF，或改用其他方式。

### 7. PDF 报"读取 PDF 需要 pypdf"

虚拟环境缺 `pypdf`：

```powershell
& "$B\.venv\Scripts\python.exe" -m pip install pypdf
```

或重新运行 `install.ps1`。

### 8. PowerShell 脚本中文乱码 / 语法错误

两个 `.ps1` 必须是 **UTF-8 with BOM**。如果用编辑器另存为无 BOM，PowerShell 5.1 会把中文读成乱码并报语法错。修复：

```powershell
# 用支持 BOM 的编辑器另存，或用 Python 重新写入：
python -c "from pathlib import Path; p=Path(r'$B/install.ps1'); t=p.read_text(encoding='utf-8-sig'); p.write_bytes(b'\xef\xbb\xbf'+t.encode('utf-8'))"
```

### 9. install.ps1 卡在 pip 下载

脚本已改为优先继承系统 site-packages。若仍卡住，说明系统 Python 本身缺依赖，且网络/代理不通。可在网络正常时手动安装：

```powershell
& "$B\.venv\Scripts\python.exe" -m pip install mcp httpx pypdf
```

### 10. 视频任务超时

默认 `MAX_POLL_SEC = 600`（10 分钟）。视频生成可能更久。调大 `config.json` 的 `MAX_POLL_SEC` 后重启 Bridge。也可去 Muse2API 管理页 `/admin/tasks` 查看任务是否仍在 `processing`。

### 11. 输出文件找不到

所有输出都在 `OUTPUT_DIR`（默认 `<Bridge 目录>\output\`）的子目录：

| 子目录 | 内容 |
|---|---|
| `images\` | 生成/编辑的图片 |
| `videos\` | 生成的视频 |
| `markdown\` | 文档问答与改写结果 |
| `documents\` | 预留 |

工具返回值里包含**真实绝对路径**，直接复制即可。

### 12. 担心覆盖原文件

不会。工具只读输入文件，输出同名自动加 `_1`、`_2`。工具集中没有删除能力。

---

## 诊断命令速查

```powershell
# 查看端口占用进程
Get-NetTCPConnection -LocalPort 18611 -State Listen |
  ForEach-Object { Get-Process -Id $_.OwningProcess }

# 查看 Bridge 进程命令行
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -like '*muse_bridge*' } |
  Select-Object ProcessId, CommandLine

# 前台启动看实时日志（调试）
& "$B\.venv\Scripts\python.exe" "$B\muse_bridge.py"

# 检查配置（注意会显示令牌，勿外传）
Get-Content "$B\config.json"
```

---

##  Still stuck?

确认以下信息后再求助：

1. `muse_status` 的完整输出；
2. Bridge 前台启动的日志尾部；
3. 客户端配置文件中 `muse-bridge` 条目（**请打码令牌**）；
4. 具体调用的工具和参数；
5. Windows / Python / Muse2API / ZCode 版本。
