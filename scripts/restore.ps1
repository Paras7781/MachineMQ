param(
    [Parameter(Mandatory = $true)][string]$BackupDir,
    [string]$DatabaseUrl = $env:DATABASE_URL,
    [string]$ContainerName = "machinaiq-dev-db",
    [string]$PostgresDb = "machinaiq",
    [string]$PostgresUser = "machinaiq"
)

$ErrorActionPreference = "Stop"

$dumpFile = Get-ChildItem $BackupDir -Filter "*.dump" | Select-Object -First 1
if (-not $dumpFile) { throw "No .dump file found in $BackupDir" }

Write-Host "[MachinaIQ Restore] Verifying dump integrity..."
if ($DatabaseUrl) {
    $cleanUrl = $DatabaseUrl -replace "^postgresql\+psycopg://", "postgresql://"
    & pg_restore --list $dumpFile.FullName | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Dump verification failed" }
    Write-Host "[MachinaIQ Restore] Restoring into target PostgreSQL DATABASE_URL..."
    & pg_restore --clean --if-exists --no-owner --no-acl --dbname=$cleanUrl $dumpFile.FullName
    if ($LASTEXITCODE -ne 0) { throw "Database restore failed" }
} else {
    cmd /c "docker exec -i $ContainerName pg_restore --list < `"$($dumpFile.FullName)`" > NUL"
    if ($LASTEXITCODE -ne 0) { throw "Dump verification failed" }
    Write-Host "[MachinaIQ Restore] Restoring PostgreSQL database..."
    cmd /c "docker exec -i $ContainerName pg_restore -U $PostgresUser -d $PostgresDb --clean --if-exists < `"$($dumpFile.FullName)`""
    if ($LASTEXITCODE -ne 0) { throw "Database restore failed" }
}

$zipFile = Get-ChildItem $BackupDir -Filter "reports_templates_*.zip" | Select-Object -First 1
if ($zipFile) {
    Write-Host "[MachinaIQ Restore] Restoring reports & templates..."
    Expand-Archive -Path $zipFile.FullName -DestinationPath ".\storage" -Force
}

Write-Host "[MachinaIQ Restore] Restore completed successfully."
