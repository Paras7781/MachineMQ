param(
    [string]$BackupRoot = ".\storage\backups",
    [string]$DatabaseUrl = $env:DATABASE_URL,
    [string]$ContainerName = "machinaiq-dev-db",
    [string]$PostgresDb = "machinaiq",
    [string]$PostgresUser = "machinaiq",
    [int]$RetentionDays = 30
)

$ErrorActionPreference = "Stop"
$ts = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss")
$outDir = Join-Path $BackupRoot $ts
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

Write-Host "[MachinaIQ Backup] Starting backup $ts..."

$dumpPath = Join-Path $outDir "machinaiq_$ts.dump"
if ($DatabaseUrl) {
    $cleanUrl = $DatabaseUrl -replace "^postgresql\+psycopg://", "postgresql://"
    & pg_dump $cleanUrl -Fc --no-owner --no-acl -f $dumpPath
    if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }
    & pg_restore --list $dumpPath | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "pg_restore verification failed; backup is NOT valid" }
} else {
    cmd /c "docker exec $ContainerName pg_dump -U $PostgresUser -d $PostgresDb -Fc > `"$dumpPath`""
    if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }
    cmd /c "docker exec -i $ContainerName pg_restore --list < `"$dumpPath`" > NUL"
    if ($LASTEXITCODE -ne 0) { throw "pg_restore verification failed; backup is NOT valid" }
}
Write-Host "[MachinaIQ Backup] PostgreSQL dump verified."

$zipPath = Join-Path $outDir "reports_templates_$ts.zip"
Compress-Archive -Path ".\storage\reports", ".\storage\templates" -DestinationPath $zipPath -Force
Write-Host "[MachinaIQ Backup] Reports & templates archive created."

if (Test-Path ".env") {
    Get-Content ".env" | Where-Object { $_ -notmatch "^(SECRET_KEY|POSTGRES_PASSWORD|DATABASE_URL)=" } | Set-Content (Join-Path $outDir "env.sanitized.txt")
}

Get-ChildItem $outDir -File | ForEach-Object {
    $h = (Get-FileHash $_.FullName -Algorithm SHA256).Hash
    "$h  $($_.Name)"
} | Set-Content (Join-Path $outDir "SHA256SUMS.txt")

$cutoff = (Get-Date).AddDays(-$RetentionDays)
Get-ChildItem $BackupRoot -Directory | Where-Object { $_.CreationTime -lt $cutoff } | Remove-Item -Recurse -Force

Write-Host "[MachinaIQ Backup] Completed and verified at $outDir"
Write-Host "[MachinaIQ Backup] Store $outDir safely outside the server."
