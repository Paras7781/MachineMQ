param(
    [Parameter(Mandatory = $true)][string]$BackupDir,
    [string]$ContainerName = "machinaiq-prod-db",
    [string]$PostgresDb = "machinaiq",
    [string]$PostgresUser = "machinaiq"
)

$ErrorActionPreference = "Stop"

$dumpFile = Get-ChildItem $BackupDir -Filter "*.dump" | Select-Object -First 1
if (-not $dumpFile) { throw "No .dump file found in $BackupDir" }

Write-Host "[MachinaIQ Restore] Verifying dump integrity..."
cmd /c "docker exec -i $ContainerName pg_restore --list < `"$($dumpFile.FullName)`" > NUL"
if ($LASTEXITCODE -ne 0) { throw "Dump verification failed" }

Write-Host "[MachinaIQ Restore] Restoring PostgreSQL database..."
cmd /c "docker exec -i $ContainerName pg_restore -U $PostgresUser -d $PostgresDb --clean --if-exists < `"$($dumpFile.FullName)`""
if ($LASTEXITCODE -ne 0) { throw "Database restore failed" }

$zipFile = Get-ChildItem $BackupDir -Filter "reports_templates_*.zip" | Select-Object -First 1
if ($zipFile) {
    Write-Host "[MachinaIQ Restore] Restoring reports & templates..."
    Expand-Archive -Path $zipFile.FullName -DestinationPath ".\storage" -Force
}

Write-Host "[MachinaIQ Restore] Restore completed successfully."

