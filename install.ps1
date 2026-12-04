# MuseBridge 安装脚本（Windows 11）
# 作用：建虚拟环境、装依赖、建目录、生成配置模板、把 MCP 注册到 WorkBuddy/ZCode
# 安全：修改任何既有 MCP 配置前先备份，采用合并方式，不覆盖其他服务。

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Venv = Join-Path $Root ".venv"
$Py = Join-Path $Venv "Scripts\python.exe"

Write-Host "========== MuseBridge 安装 ==========" -ForegroundColor Cyan
Write-Host "项目目录：$Root"

# 1. Python 检查
$SysPy = Get-Command python -ErrorAction SilentlyContinue
if (-not $SysPy) { throw "未找到 python，请先安装 Python 3.11+ 并加入 PATH。" }
Write-Host "系统 Python：$($SysPy.Source)"

# 2. 虚拟环境（继承系统 site-packages，避免离线/代理环境下重复下载）
if (-not (Test-Path -LiteralPath $Py -PathType Leaf)) {
    Write-Host "创建虚拟环境（继承系统已装依赖）..." -ForegroundColor Yellow
    & $SysPy.Source -m venv --system-site-packages $Venv
    if ($LASTEXITCODE -ne 0) { throw "创建虚拟环境失败。" }
}

# 3. 依赖：先校验；缺失时才尝试联网安装（网络失败时给出明确指引，不静默通过）
# bs4/docx/reportlab/markdown 用于本机真实读取 HTML 与生成 HTML/DOCX/PDF。
& $Py -c "import mcp, httpx, pypdf, bs4, docx, reportlab, markdown" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "系统缺少依赖，尝试 pip 安装 mcp / httpx / pypdf / bs4 / docx / reportlab / markdown ..." -ForegroundColor Yellow
    & $Py -m pip install "mcp>=1.9" "httpx>=0.27" "pypdf>=5.0" "beautifulsoup4>=4.12" "python-docx>=1.1" "reportlab>=4.0" "markdown>=3.5" --quiet
}
& $Py -c "import mcp, httpx, pypdf, bs4, docx, reportlab, markdown" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "依赖校验失败：需要 mcp / httpx / pypdf / beautifulsoup4 / python-docx / reportlab / markdown。请在网络可用时运行：$Py -m pip install mcp httpx pypdf beautifulsoup4 python-docx reportlab markdown"
}
Write-Host "依赖校验通过。" -ForegroundColor Green

# 4. 目录
foreach ($d in @("input\images","input\documents","input\other","output\images","output\videos","output\documents","output\markdown","temp")) {
    $p = Join-Path $Root $d
    if (-not (Test-Path -LiteralPath $p)) { New-Item -ItemType Directory -Path $p -Force | Out-Null }
}

# 5. 配置
$Cfg = Join-Path $Root "config.json"
if (-not (Test-Path -LiteralPath $Cfg -PathType Leaf)) {
    throw "缺少 config.json。本安装包应已附带；如使用 config.example.json，请填入 API_KEY 与 BRIDGE_TOKEN。"
}
$CfgData = Get-Content -LiteralPath $Cfg -Raw -Encoding UTF8 | ConvertFrom-Json
$Token = $CfgData.BRIDGE_TOKEN

# 6. MCP 配置合并函数

# PowerShell 5.1 的 Set-Content -Encoding UTF8 会写入 BOM，而 ZCode / WorkBuddy
# 用 JSON.parse 读取配置：BOM 会导致「Unexpected token」并让整份配置失效（含其他已注册服务）。
# 因此统一走 .NET 写入「无 BOM」UTF-8。
function Write-JsonNoBom {
    param(
        [string]$Path,
        [object]$Object
    )
    $text = $Object | ConvertTo-Json -Depth 30
    [System.IO.File]::WriteAllText($Path, $text, (New-Object System.Text.UTF8Encoding($false)))
}

function Merge-McpConfig {
    param(
        [string]$Path,
        [string]$ServerType,
        [string]$TimeoutKey,
        [int]$TimeoutValue
    )
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        Write-Host "跳过（文件不存在）：$Path" -ForegroundColor DarkGray
        return
    }
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $backup = "$Path.bak-$stamp"
    Copy-Item -LiteralPath $Path -Destination $backup -Force
    Write-Host "已备份：$backup" -ForegroundColor Green

    $json = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $json.mcpServers) { $json | Add-Member -NotePropertyName mcpServers -NotePropertyValue ([ordered]@{}) -Force }
    $entry = [ordered]@{
        type = $ServerType
        url = "http://127.0.0.1:18611/mcp"
        headers = [ordered]@{ "X-Bridge-Token" = $Token }
    }
    if ($TimeoutKey) { $entry[$TimeoutKey] = $TimeoutValue }
    $json.mcpServers | Add-Member -NotePropertyName "muse-bridge" -NotePropertyValue ([pscustomobject]$entry) -Force
    # 必须写成「无 BOM」的 UTF-8：ZCode/WorkBuddy 用 JSON.parse 读取，BOM 会让整个配置解析失败。
    Write-JsonNoBom -Path $Path -Object $json
    Write-Host "已注册 muse-bridge → $Path" -ForegroundColor Green
}

$WorkBuddyMcp = Join-Path $env:USERPROFILE ".workbuddy\mcp.json"
$ZCodeCli = Join-Path $env:USERPROFILE ".zcode\cli\config.json"

# WorkBuddy 与 WorkBuddy AI 都使用标准 mcpServers 结构
Merge-McpConfig -Path $WorkBuddyMcp -ServerType "streamableHttp" -TimeoutKey "timeout" -TimeoutValue 60000
$WorkBuddyAiMcp = Join-Path $env:USERPROFILE ".workbuddy-ai\mcp.json"
Merge-McpConfig -Path $WorkBuddyAiMcp -ServerType "streamableHttp" -TimeoutKey "timeout" -TimeoutValue 60000

# ZCode cli/config.json 使用 mcp.servers 结构，单独处理
if (Test-Path -LiteralPath $ZCodeCli -PathType Leaf) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $backup = "$ZCodeCli.bak-$stamp"
    Copy-Item -LiteralPath $ZCodeCli -Destination $backup -Force
    Write-Host "已备份：$backup" -ForegroundColor Green
    $zj = Get-Content -LiteralPath $ZCodeCli -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $zj.mcp) { $zj | Add-Member -NotePropertyName mcp -NotePropertyValue ([ordered]@{}) -Force }
    if (-not $zj.mcp.servers) { $zj.mcp | Add-Member -NotePropertyName servers -NotePropertyValue ([ordered]@{}) -Force }
    $entry = [ordered]@{
        type = "http"
        url = "http://127.0.0.1:18611/mcp"
        enabled = $true
        timeoutMs = 60000
        # MuseBridge 基于 FastMCP 1.27.1，握手为 MCP 2025-11-25（legacy era）。
        # ZCode 4.0.0 默认 auto 会先探测 modern，显式 legacy 可避免探测开销/误判。
        protocolVersion = "legacy"
        headers = [ordered]@{ "X-Bridge-Token" = $Token }
    }
    $zj.mcp.servers | Add-Member -NotePropertyName "muse-bridge" -NotePropertyValue ([pscustomobject]$entry) -Force
    Write-JsonNoBom -Path $ZCodeCli -Object $zj
    Write-Host "已注册 muse-bridge → $ZCodeCli" -ForegroundColor Green
} else {
    Write-Host "跳过（文件不存在）：$ZCodeCli" -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "========== 安装完成 ==========" -ForegroundColor Cyan
Write-Host "下一步：运行 start-muse.ps1 一键启动 Muse2API + Bridge。"
Write-Host "Bridge 地址：http://127.0.0.1:18611/mcp"
Write-Host "令牌已写入 config.json 与客户端配置，请勿提交到 Git。"
