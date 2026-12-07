# Register Indian Stock Dashboard to auto-start at Windows Login
# Run this script ONCE (as administrator NOT required - uses current user)

$ProjectDir = "C:\Users\HP\.gemini\antigravity\scratch\indian-stock-analysis-dashboard"
$BatchFile  = Join-Path $ProjectDir "start_dashboard.bat"
$TaskName   = "IndianStockDashboard"

# Remove old task if present
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue

$action  = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$BatchFile`"" -WorkingDirectory $ProjectDir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 24) `
            -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
            -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Description "Indian Stock Analysis Dashboard - Auto Start" `
    -RunLevel Limited -Force

Write-Host "✅ Task registered: '$TaskName'"
Write-Host "   Dashboard will auto-start next time you log in to Windows."
Write-Host "   To remove: Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"
