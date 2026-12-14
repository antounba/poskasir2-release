# POSKasir V2 - Windows 11 Silent Server Watchdog (PostgreSQL 16 + FastAPI + Local Print Agent)
$ErrorActionPreference = "SilentlyContinue"

$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "Local\POSKasirV2ServerWatchdog", [ref]$createdNew)
if (-not $createdNew) {
    exit 0
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$rootDir = (Resolve-Path (Join-Path $scriptDir "..\..")).Path
$logDir = Join-Path $rootDir "logs"
if (-not (Test-Path $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}
$watchdogLog = Join-Path $logDir "server-autostart.log"

function Write-WatchdogLog([string]$msg) {
    try {
        if ((Test-Path $watchdogLog) -and ((Get-Item $watchdogLog).Length -gt 1048576)) {
            Set-Content -Path $watchdogLog -Value "" -Encoding UTF8
        }
        $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
        Add-Content -Path $watchdogLog -Value "[$ts] $msg" -Encoding UTF8
    } catch {}
}

function Test-TcpPort([int]$port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect("127.0.0.1", $port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(400, $false)) {
            $client.EndConnect($iar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Find-NodeExe {
    $cmd = Get-Command node -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and (Test-Path $cmd.Source)) { return $cmd.Source }
    $prog64 = if ($env:ProgramW6432) { $env:ProgramW6432 } else { [Environment]::GetFolderPath("ProgramFiles") }
    $prog86 = [Environment]::GetFolderPath("ProgramFilesX86")
    foreach ($candidate in @((Join-Path $prog64 "nodejs\node.exe"), (Join-Path $prog86 "nodejs\node.exe"))) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    return ""
}

function Ensure-Postgres {
    if ((Test-TcpPort 5433) -and (Test-TcpPort 9000) -and (Test-TcpPort 80)) { return $true }
    $pgBat = Join-Path $rootDir "start-postgres.bat"
    if (-not (Test-Path $pgBat)) {
        Write-WatchdogLog "[ERROR] start-postgres.bat tidak ditemukan di $pgBat"
        return $false
    }
    Write-WatchdogLog "Menjalankan EnvKit stack (nginx, php, mariadb, postgres port 5433)..."
    Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "`"$pgBat`"" -WorkingDirectory $rootDir -WindowStyle Hidden
    for ($i = 0; $i -lt 90; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-TcpPort 5433) {
            Write-WatchdogLog "[OK] PostgreSQL 18 (EnvKit) aktif di port 5433."
            return $true
        }
    }
    Write-WatchdogLog "[WARN] Port 5433 belum merespons setelah 45 detik."
    return $false
}

function Ensure-Backend {
    if (Test-TcpPort 8000) { return }
    $backendDir = Join-Path $rootDir "backend"
    $pyExe = Join-Path $backendDir ".venv\Scripts\python.exe"
    if (-not (Test-Path $pyExe)) {
        Write-WatchdogLog "[ERROR] Python venv tidak ditemukan di $pyExe"
        return
    }
    $outLog = Join-Path $logDir "backend-stdout.log"
    $errLog = Join-Path $logDir "backend-stderr.log"
    Write-WatchdogLog "Menjalankan FastAPI Backend V2 (0.0.0.0:8000)..."
    Start-Process -FilePath $pyExe `
        -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1" `
        -WorkingDirectory $backendDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput $outLog `
        -RedirectStandardError $errLog

    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-TcpPort 8000) {
            Write-WatchdogLog "[OK] FastAPI Backend V2 aktif di 0.0.0.0:8000."
            return
        }
    }
    Write-WatchdogLog "[WARN] FastAPI port 8000 belum merespons setelah 20 detik."
}

function Ensure-PrintAgent {
    if (Test-TcpPort 5100) { return }
    $nodeExe = Find-NodeExe
    if (-not $nodeExe) {
        Write-WatchdogLog "[WARN] Node.js tidak ditemukan; Local Print Agent (:5100) dilewati."
        return
    }
    $agentDir = Join-Path $rootDir "pos-print-agent"
    $agentJs = Join-Path $agentDir "server.js"
    if (-not (Test-Path $agentJs)) {
        Write-WatchdogLog "[WARN] File $agentJs tidak ditemukan."
        return
    }
    $outLog = Join-Path $logDir "print-agent.log"
    $errLog = Join-Path $logDir "print-agent-err.log"
    Write-WatchdogLog "Menjalankan Local Print Agent (127.0.0.1:5100)..."
    Start-Process -FilePath $nodeExe `
        -ArgumentList "`"$agentJs`"" `
        -WorkingDirectory $agentDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput $outLog `
        -RedirectStandardError $errLog

    for ($i = 0; $i -lt 10; $i++) {
        Start-Sleep -Milliseconds 400
        if (Test-TcpPort 5100) {
            Write-WatchdogLog "[OK] Local Print Agent aktif di 127.0.0.1:5100."
            return
        }
    }
}

Write-WatchdogLog "=== Watchdog POSKasir V2 Server dimulai (root: $rootDir) ==="

try {
    while ($true) {
        $pgReady = Ensure-Postgres
        if ($pgReady) {
            Ensure-Backend
        }
        Ensure-PrintAgent
        Start-Sleep -Seconds 15
    }
} finally {
    try { $mutex.ReleaseMutex() } catch {}
    $mutex.Dispose()
}
