# MuseBridge 一键启动（Windows 11，任意盘符）
# 用一个入口控制两个进程：Muse2API(18610) + MuseBridge(18611)
# 不修改 Muse2API 的部署方式、账号、Cookie、数据。
# Muse2API 的安装目录自动探测，不假定任何固定盘符。

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$CfgPath = Join-Path $Root "config.json"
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

function Test-MuseHome {
    param([string]$Path)
    if (-not $Path) { return $false }
    try {
        $full = [System.IO.Path]::GetFullPath($Path)
        return ((Test-Path -LiteralPath (Join-Path $full "start.ps1") -PathType Leaf) -and
                (Test-Path -LiteralPath (Join-Path $full "app.py") -PathType Leaf))
    } catch { return $false }
}

function Find-MuseHome {
    # 按优先级探测 Muse2API 安装目录，返回第一个同时含 start.ps1 与 app.py 的目录。
    $seen = @()
    $candidates = @()

    # 1) config.json 显式配置（最高优先级）
    if (Test-Path -LiteralPath $CfgPath -PathType Leaf) {
        try {
            $cfg = Get-Content -LiteralPath $CfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($cfg.MUSE2API_HOME) { $candidates += [string]$cfg.MUSE2API_HOME }
        } catch { }
    }
    # 2) 环境变量（Muse2API 自身 start.ps1 也使用这个变量）
    if ($env:MUSE2API_HOME) { $candidates += [string]$env:MUSE2API_HOME }
    # 3) 常见相对位置：Bridge 同目录、父目录
    $parent = Split-Path -Parent $Root
    $candidates += (Join-Path $Root "muse2api")
    $candidates += (Join-Path $parent "muse2api")
    $candidates += (Join-Path $parent "Muse2API")
    # 4) 每个文件系统盘符根目录及常见名字
    foreach ($drive in (Get-PSDrive -PSProvider FileSystem)) {
        $r = $drive.Root
        $candidates += (Join-Path $r "muse2api")
        $candidates += (Join-Path $r "Muse2API")
        $candidates += (Join-Path $r "muse2api-windows")
    }
    # 5) 用户目录与常见安装位置
    $candidates += (Join-Path $env:USERPROFILE "muse2api")
    $candidates += (Join-Path $env:USERPROFILE "Muse2API")
    if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA "muse2api") }
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles "muse2api") }

    foreach ($c in $candidates) {
        if (-not $c) { continue }
        try { $full = [System.IO.Path]::GetFullPath($c) } catch { continue }
        if ($seen -contains $full) { continue }
        $seen += $full
        if (Test-MuseHome $full) { return $full }
    }
    return $null
}

Write-Host "========== Muse2API + MuseBridge ==========" -ForegroundColor Cyan
Write-Host "Bridge 目录：$Root"

if (-not (Test-Path -LiteralPath $Py -PathType Leaf)) {
    throw "未找到 Bridge 虚拟环境：$Py。请先运行 install.ps1。"
}

# 读取 API 地址，判断 Muse2API 是否在本机
$ApiBase = "http://127.0.0.1:18610"
if (Test-Path -LiteralPath $CfgPath -PathType Leaf) {
    try {
        $cfg = Get-Content -LiteralPath $CfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.API_BASE_URL) { $ApiBase = [string]$cfg.API_BASE_URL }
    } catch { }
}
$uri = [Uri]$ApiBase
$localApi = ($uri.Host -in @("127.0.0.1", "localhost", "::1"))

# 1. Muse2API：已在运行则复用；否则在本机按探测到的目录启动
if (Test-Port 18610) {
    Write-Host "Muse2API 已在 18610 运行，复用现有进程。" -ForegroundColor Green
} elseif (-not $localApi) {
    Write-Host "Muse2API 配置为远端服务（$ApiBase），跳过本机启动。" -ForegroundColor Yellow
} else {
    $MuseRoot = Find-MuseHome
    if (-not $MuseRoot) {
        throw "未找到 Muse2API 安装目录（需同时含 start.ps1 与 app.py）。请在 $CfgPath 中设置 MUSE2API_HOME，或设置环境变量 MUSE2API_HOME。"
    }
    $MuseStart = Join-Path $MuseRoot "start.ps1"
    Write-Host "探测到 Muse2API 目录：$MuseRoot" -ForegroundColor Green
    Write-Host "启动 Muse2API（沿用其原 start.ps1）..." -ForegroundColor Yellow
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
$BridgeLogs = Join-Path $Root "logs"
if (-not (Test-Path -LiteralPath $BridgeLogs)) {
    New-Item -ItemType Directory -Path $BridgeLogs -Force | Out-Null
}

function Start-Bridge {
    # 带日志启动：崩溃后可从 logs\bridge.err.log 直接看到堆栈，
    # 不再出现「进程静默消失、客户端只剩 ECONNREFUSED」这种无从排查的状态。
    $outLog = Join-Path $BridgeLogs "bridge.out.log"
    $errLog = Join-Path $BridgeLogs "bridge.err.log"
    Start-Process -FilePath $Py -ArgumentList @("`"$BridgeScript`"") `
        -WorkingDirectory $Root -WindowStyle Hidden `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Port 18611) { return $true }
    }
    return $false
}

if (Test-Port 18611) {
    Write-Host "MuseBridge 已在 18611 运行，复用现有进程。" -ForegroundColor Green
} else {
    Write-Host "启动 MuseBridge（18611）..." -ForegroundColor Yellow
    if (-not (Start-Bridge)) {
        $errLog = Join-Path $BridgeLogs "bridge.err.log"
        if (Test-Path -LiteralPath $errLog) {
            Write-Host "---- bridge.err.log 末尾 ----" -ForegroundColor DarkYellow
            Get-Content -LiteralPath $errLog -Tail 20 | ForEach-Object { Write-Host $_ -ForegroundColor DarkGray }
        }
        throw "MuseBridge 未能在 18611 启动，请检查 $errLog"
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
Write-Host "  Muse2API   $ApiBase"
Write-Host "  MuseBridge http://127.0.0.1:18611/mcp"
Write-Host "  ZCode / WorkBuddy 中直接 @ 本地文件并调用 muse_* 工具即可。"
