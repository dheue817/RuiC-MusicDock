$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\pythonw.exe"
$LogDir = Join-Path $env:USERPROFILE ".musicdock"
$Log = Join-Path $LogDir "musicdock.log"

if (-not (Test-Path $Python)) {
  Write-Host "没找到虚拟环境，请先运行 scripts\setup.bat。" -ForegroundColor Red
  exit 1
}
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$Arguments = "-m musicdock serve --no-open --log-file `"$Log`""
$Action = New-ScheduledTaskAction -Execute $Python -Argument $Arguments -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName "MusicDock" -Action $Action -Trigger $Trigger `
  -Settings $Settings -Description "MusicDock 本地音乐坞" -Force | Out-Null
Start-ScheduledTask -TaskName "MusicDock"

for ($i = 0; $i -lt 15; $i++) {
  try {
    Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/health" -TimeoutSec 2 | Out-Null
    Write-Host "MusicDock 已注册为登录自启：http://127.0.0.1:8765" -ForegroundColor Green
    exit 0
  } catch {
    Start-Sleep -Seconds 1
  }
}
Write-Warning "任务已注册，但健康检查失败；查看日志：$Log"
exit 1
