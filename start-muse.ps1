# MuseBridge 一键启动（Windows 11）
# 用一个入口控制两个进程：Muse2API(18610) + MuseBridge(18611)
# 不修改 Muse2API 的部署方式、账号、Cookie、数据。

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$MuseRoot = "D:\muse2api"
$MuseStart = Join-Path $MuseRoot "start.ps1"
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$BridgeScript = Join-Path $Root "muse_bridge.py"

function Test-Port {
    param([int]$Port)
    $c = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $c.BeginConnect("127.0.0.1", $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(800, $false)
        if ($ok) { $c.EndConnect($iar); return $true }
        return $false
    } catch { return $false }
    finally { $c.Close() }
}

Write-Host "========== Muse2API + MuseBridge ==========" -ForegroundColor Cyan

if (-not (Test-Path -LiteralPath $Py -PathType Leaf)) {
    throw "未找到 Bridge 虚拟环境：$Py。请先运行 install.ps1。"
}
if (-not (Test-Path -LiteralPath $MuseStart -PathType Leaf)) {
    throw "未找到 Muse2API 启动脚本：$MuseStart"
}

# 1. Muse2API：已在运行则复用，否则按原方式启动
if (Test-Port 18610) {
    Write-Host "Muse2API 已在 18610 运行，复用现有进程。" -ForegroundColor Green
} else {
    Write-Host "启动 Muse2API（沿用原 start.ps1）..." -ForegroundColor Yellow
    Start-Process -FilePath "powershell.exe" -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$MuseStart`""
    ) -WorkingDirectory $MuseRoot -WindowStyle Normal
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Seconds 2
        if (Test-Port 18610) { break }
    }
    if (-not (Test-Port 18610)) {
        throw "Muse2API 未能在 18610 启动，请检查 $MuseStart"
    }
    Write-Host "Muse2API 已就绪。" -ForegroundColor Green
}

# 2. Bridge：已在运行则复用，否则启动
if (Test-Port 18611) {
    Write-Host "MuseBridge 已在 18611 运行，复用现有进程。" -ForegroundColor Green
} else {
    Write-Host "启动 MuseBridge（18611）..." -ForegroundColor Yellow
    Start-Process -FilePath $Py -ArgumentList @("`"$BridgeScript`"") `
        -WorkingDirectory $Root -WindowStyle Normal
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Port 18611) { break }
    }
    if (-not (Test-Port 18611)) {
        throw "MuseBridge 未能在 18611 启动，请检查日志。"
    }
}

# 3. 健康检查
try {
    $h = Invoke-RestMethod -Uri "http://127.0.0.1:18611/health" -TimeoutSec 5
    Write-Host "Bridge /health：$h" -ForegroundColor Green
} catch {
    Write-Host "Bridge /health 暂不可用（不影响 MCP 握手）：$_" -ForegroundColor DarkYellow
}

Write-Host ""
Write-Host "两个服务均已就绪：" -ForegroundColor Cyan
Write-Host "  Muse2API   http://127.0.0.1:18610"
Write-Host "  MuseBridge http://127.0.0.1:18611/mcp"
Write-Host "  ZCode / WorkBuddy 中直接 @ 本地文件并调用 muse_* 工具即可。"
