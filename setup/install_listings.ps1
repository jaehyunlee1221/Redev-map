# Register a task that runs "listings.bat auto" three times a day (no admin rights needed).
param([switch]$Remove)
$name = 'RedevMapListings'
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host 'Removed.'
    return
}
$dir = Split-Path -Parent $PSScriptRoot
$bat = Join-Path $dir 'listings.bat'
$a = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c start `"RedevMapListings`" /min `"$bat`" auto" -WorkingDirectory $dir
$t = '09:30', '14:30', '21:30' | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName $name -Action $a -Trigger $t -Settings $s -Description 'Redev-map: my listings (encrypted) -> GitHub' -Force | Out-Null
Write-Host 'Installed: listings are uploaded every day at 09:30, 14:30 and 21:30. (stop: listings.bat remove)'
