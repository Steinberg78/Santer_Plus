#Requires -RunAsAdministrator
foreach ($name in "SantePlus-Web", "SantePlus-Worker", "SantePlus-Cluster") {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $name
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "Tache supprimee : $name"
    }
}
