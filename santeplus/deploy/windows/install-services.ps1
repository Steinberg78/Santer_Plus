#Requires -RunAsAdministrator
param(
    [string]$AppDir = (Resolve-Path "$PSScriptRoot\..\.."),
    [string]$Listen = "127.0.0.1",
    [int]$Port = 8000
)

$python = Join-Path $AppDir ".venv\Scripts\python.exe"
$manage = Join-Path $AppDir "manage.py"
if (-not (Test-Path $python)) { throw "Environnement virtuel introuvable : $python" }

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
$trigger = New-ScheduledTaskTrigger -AtStartup

$tasks = @(
    @{ Name = "SantePlus-Cluster"; Args = "`"$manage`" mysql_cluster start"; Delay = "PT0S" },
    @{ Name = "SantePlus-Worker";  Args = "`"$manage`" run_worker"; Delay = "PT45S" },
    @{ Name = "SantePlus-Web";     Args = "`"$manage`" serve --host $Listen --port $Port --no-worker"; Delay = "PT60S" }
)

foreach ($task in $tasks) {
    $action = New-ScheduledTaskAction -Execute $python -Argument $task.Args -WorkingDirectory $AppDir
    $taskTrigger = $trigger.Clone()
    $taskTrigger.Delay = $task.Delay
    Register-ScheduledTask -TaskName $task.Name -Action $action -Trigger $taskTrigger -Principal $principal `
        -Settings $settings -Description "Sante Plus - $($task.Name)" -Force | Out-Null
    Write-Host "Tache enregistree : $($task.Name)"
}

Write-Host "Demarrage immediat des services..."
foreach ($task in $tasks) { Start-ScheduledTask -TaskName $task.Name; Start-Sleep -Seconds 5 }
Write-Host "Sante Plus est servi sur http://${Listen}:$Port (placer Caddy ou IIS en frontal pour HTTPS)."
