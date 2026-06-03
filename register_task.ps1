# 注册微信群聊日报计划任务
# 需要以管理员身份运行
# 自动检测脚本所在路径

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ScriptPath = Join-Path $ScriptDir "wechat_daily_report.py"
$PythonPath = (Get-Command python).Source

$TaskName = "WeChatDailyReport"

# 创建计划任务
$Action = New-ScheduledTaskAction -Execute $PythonPath -Argument "`"$ScriptPath`""
$Trigger = New-ScheduledTaskTrigger -Daily -At "22:00"
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries

# 以当前用户身份运行
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType S4U -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Principal $Principal `
    -Force

Write-Host "✅ 计划任务 '$TaskName' 已注册，每天 22:00 触发。"
Write-Host "脚本路径: $ScriptPath"
