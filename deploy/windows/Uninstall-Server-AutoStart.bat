@echo off
setlocal EnableExtensions

set "SILENT=0"
if /I "%~1"=="--silent" set "SILENT=1"

set "WIN_DIR=%~dp0"
if "%WIN_DIR:~-1%"=="\" set "WIN_DIR=%WIN_DIR:~0,-1%"
for %%I in ("%WIN_DIR%\..\..") do set "ROOT_DIR=%%~fI"

echo ==================================================================
echo   POSKASIR V2 - HENTIKAN DAN HAPUS AUTO-START SERVER WINDOWS 11
echo ==================================================================
echo.

echo [1/3] Menghapus shortcut Auto-Start Windows...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$startupLnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'POSKasir V2 Server AutoStart.lnk'; if(Test-Path $startupLnk){ Remove-Item $startupLnk -Force }; $progMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'POSKasir V2 Server'; if(Test-Path $progMenu){ Remove-Item $progMenu -Recurse -Force }"

echo [2/3] Menghentikan Watchdog, FastAPI (:8000), dan Print Agent (:5100) V2...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { ($_.CommandLine -like '*run-server-stack.ps1*') -or ($_.CommandLine -like '*poskasir_dev_v2*uvicorn*app.main:app*') -or ($_.CommandLine -like '*poskasir_dev_v2*pos-print-agent*server.js*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

echo [3/3] Menghentikan PostgreSQL 16 V2 (:5432)...
if exist "%ROOT_DIR%\stop-postgres.bat" call "%ROOT_DIR%\stop-postgres.bat"

echo.
echo [OK] Auto-Start dan proses POSKasir V2 telah dihentikan (Cloudflared, Laragon, dan V1 tidak disentuh).
if "%SILENT%"=="0" pause
exit /b 0
