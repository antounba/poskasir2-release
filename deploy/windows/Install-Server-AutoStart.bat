@echo off
setlocal EnableExtensions

set "SILENT=0"
if /I "%~1"=="--silent" set "SILENT=1"

set "WIN_DIR=%~dp0"
if "%WIN_DIR:~-1%"=="\" set "WIN_DIR=%WIN_DIR:~0,-1%"
for %%I in ("%WIN_DIR%\..\..") do set "ROOT_DIR=%%~fI"

set "VBS_PATH=%WIN_DIR%\run-server-stack-hidden.vbs"
set "CHECK_BAT=%WIN_DIR%\Check-Server-Status.bat"
set "UNINSTALL_BAT=%WIN_DIR%\Uninstall-Server-AutoStart.bat"
set "ICON_PATH=%ROOT_DIR%\pos-app\public\favicon.ico"
if not exist "%ICON_PATH%" set "ICON_PATH=%SystemRoot%\System32\shell32.dll,21"

echo ==================================================================
echo   POSKASIR V2 - PASANG AUTO-START SERVER WINDOWS 11
echo   (PostgreSQL :5432 + FastAPI :8000 + Print Agent :5100)
echo ==================================================================
echo.

echo [1/3] Mendaftarkan Startup Windows dan Shortcut Menu Start...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$q = [char]34; $ws = New-Object -ComObject WScript.Shell; $startup = [Environment]::GetFolderPath('Startup'); $sc1 = $ws.CreateShortcut((Join-Path $startup 'POSKasir V2 Server AutoStart.lnk')); $sc1.TargetPath = 'wscript.exe'; $sc1.Arguments = ($q + '%VBS_PATH%' + $q); $sc1.WorkingDirectory = '%ROOT_DIR%'; $sc1.IconLocation = '%ICON_PATH%'; $sc1.Description = 'POSKasir V2 Server Auto-Start (PostgreSQL + FastAPI + Print Agent)'; $sc1.Save(); $progMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'POSKasir V2 Server'; if (-not (Test-Path $progMenu)) { New-Item -ItemType Directory -Path $progMenu -Force | Out-Null }; $oldLnk = Join-Path $progMenu 'Hentikan & Hapus AutoStart Server V2.lnk'; if (Test-Path $oldLnk) { Remove-Item $oldLnk -Force }; $sc2 = $ws.CreateShortcut((Join-Path $progMenu 'Cek Status Server POSKasir V2.lnk')); $sc2.TargetPath = '%CHECK_BAT%'; $sc2.WorkingDirectory = '%WIN_DIR%'; $sc2.IconLocation = '%ICON_PATH%'; $sc2.Save(); $sc3 = $ws.CreateShortcut((Join-Path $progMenu 'Hentikan dan Hapus AutoStart Server V2.lnk')); $sc3.TargetPath = '%UNINSTALL_BAT%'; $sc3.WorkingDirectory = '%WIN_DIR%'; $sc3.IconLocation = '%ICON_PATH%'; $sc3.Save()"
if errorlevel 1 (
    echo [ERROR] Gagal membuat shortcut Startup Windows.
    if "%SILENT%"=="0" pause
    exit /b 1
)

echo [2/3] Menyalakan Watchdog Server POSKasir V2 di background...
start "" wscript.exe "%VBS_PATH%"

echo [3/3] Memeriksa kesiapan layanan (maks. 20 detik)...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "function TestPort([int]$p){ $c=New-Object System.Net.Sockets.TcpClient; try{ $iar=$c.BeginConnect('127.0.0.1',$p,$null,$null); if($iar.AsyncWaitHandle.WaitOne(400,$false)){ $c.EndConnect($iar); return $true } }catch{}finally{$c.Close()}; return $false }; for($i=0; $i -lt 40; $i++){ if((TestPort 5432) -and (TestPort 8000) -and (TestPort 5100)){ break }; Start-Sleep -Milliseconds 500 }"

call "%CHECK_BAT%" --silent

echo.
echo [OK] Auto-Start Server POSKasir V2 AKTIF.
echo      Mulai sekarang, setiap komputer Windows 11 menyala,
echo      PostgreSQL (:5432), FastAPI (:8000), dan Print Agent (:5100)
echo      otomatis berjalan tanpa menekan tombol start apa pun.
if "%SILENT%"=="0" pause
exit /b 0
