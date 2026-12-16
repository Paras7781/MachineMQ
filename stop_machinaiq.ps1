$ErrorActionPreference = "Stop"

foreach ($port in @(8000, 5173)) {
    $listeners = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    foreach ($listener in $listeners) {
        $pid = $listener.OwningProcess
        if ($pid) {
            Write-Host "Stopping PID $pid on port $port"
            Stop-Process -Id $pid -Force
        }
    }
}
