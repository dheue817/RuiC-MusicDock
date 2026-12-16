$ErrorActionPreference = "SilentlyContinue"
Stop-ScheduledTask -TaskName "MusicDock"
Unregister-ScheduledTask -TaskName "MusicDock" -Confirm:$false
Write-Host "已取消 MusicDock 登录自启。" -ForegroundColor Green
