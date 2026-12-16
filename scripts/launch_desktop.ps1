$Host.UI.RawUI.WindowTitle = "RuiC-MusicDock · 音乐坞"
$ErrorActionPreference = "SilentlyContinue"

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$PythonExe = Join-Path $Root ".venv\Scripts\python.exe"
$CandidatePorts = @(8765, 18765, 18766, 18767, 18768, 18769)

if (-not (Test-Path $PythonExe)) {
    Write-Host "未找到虚拟环境 Python: $PythonExe" -ForegroundColor Red
    Read-Host "按回车键退出"
    exit 1
}

function Test-MusicDockHealth {
    param([int]$Port)
    try {
        $resp = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/api/health" -f $Port) -TimeoutSec 1
        return ($resp -and $resp.app -eq "MusicDock")
    } catch {
        return $false
    }
}

function Test-PortInUse {
    param([int]$Port)
    $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($listeners) { return $true }
    foreach ($addr in @("127.0.0.1", "::1")) {
        try {
            $client = New-Object System.Net.Sockets.TcpClient
            $iar = $client.BeginConnect($addr, $Port, $null, $null)
            $wait = $iar.AsyncWaitHandle.WaitOne(200, $false)
            if ($wait -and $client.Connected) {
                $client.EndConnect($iar)
                $client.Close()
                return $true
            }
            $client.Close()
        } catch {}
    }
    return $false
}

foreach ($p in $CandidatePorts) {
    if (Test-MusicDockHealth -Port $p) {
        $runningUrl = "http://127.0.0.1:$p"
        Write-Host "检测到 RuiC-MusicDock 服务已在运行，正在打开浏览器: $runningUrl" -ForegroundColor Green
        Start-Process $runningUrl
        Start-Sleep -Seconds 2
        exit 0
    }
}

$ChosenPort = $null
foreach ($p in $CandidatePorts) {
    if (-not (Test-PortInUse -Port $p)) {
        $ChosenPort = $p
        break
    }
}

if (-not $ChosenPort) {
    Write-Host "候选端口均被占用，无法启动服务。" -ForegroundColor Red
    Read-Host "按回车键退出"
    exit 1
}

$Url = "http://127.0.0.1:$ChosenPort"

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  正在启动 RuiC-MusicDock · 音乐坞..." -ForegroundColor Cyan
if ($ChosenPort -ne 8765) {
    Write-Host "  注意: 默认端口 8765 已被其他程序占用，已自动切换为端口 $ChosenPort" -ForegroundColor Yellow
}
Write-Host "  工作目录: $Root" -ForegroundColor Gray
Write-Host "  访问地址: $Url" -ForegroundColor Green
Write-Host "  提示: 请勿关闭此窗口，关闭窗口将停止服务" -ForegroundColor Yellow
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host ""

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:MUSICDOCK_PORT = "$ChosenPort"
Set-Location $Root

& $PythonExe -m musicdock serve --port $ChosenPort
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "服务异常退出 (ExitCode=$LASTEXITCODE)" -ForegroundColor Red
    Read-Host "按回车键退出"
}