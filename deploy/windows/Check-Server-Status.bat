@echo off
setlocal EnableExtensions

set "SILENT=0"
if /I "%~1"=="--silent" set "SILENT=1"

echo ==================================================================
echo   STATUS LAYANAN SERVER POSKASIR V2 (WINDOWS 11)
echo ==================================================================
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$startupLnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'POSKasir V2 Server AutoStart.lnk'; Write-Output ('Auto-Start Windows : ' + $(if(Test-Path $startupLnk){'AKTIF (' + $startupLnk + ')'}else{'TIDAK AKTIF'})); $pgOk=$false; $c=New-Object System.Net.Sockets.TcpClient; try{ $iar=$c.BeginConnect('127.0.0.1',5432,$null,$null); if($iar.AsyncWaitHandle.WaitOne(500,$false)){ $c.EndConnect($iar); $pgOk=$true } }catch{}finally{$c.Close()}; Write-Output ('PostgreSQL (:5432) : ' + $(if($pgOk){'ONLINE'}else{'OFFLINE'})); try{ $api=Invoke-RestMethod 'http://127.0.0.1:8000/api/system/status' -TimeoutSec 4; Write-Output ('FastAPI (:8000)    : ' + $api.server.ToUpper() + ' (DB: ' + $api.database + ')') }catch{ Write-Output 'FastAPI (:8000)    : OFFLINE' }; try{ $pa=Invoke-RestMethod 'http://127.0.0.1:5100/health' -TimeoutSec 3; $pr=Invoke-RestMethod 'http://127.0.0.1:5100/printers' -TimeoutSec 4; Write-Output ('Print Agent (:5100): ONLINE (Printer: ' + $pr.preferredThermalPrinter + ')') }catch{ Write-Output 'Print Agent (:5100): OFFLINE' }; try{ $cf=Get-Service -Name 'Cloudflared' -ErrorAction SilentlyContinue; Write-Output ('Cloudflare Tunnel  : ' + $(if($cf){$cf.Status.ToString().ToUpper() + ' (' + $cf.StartType + ')'}else{'Tidak terdeteksi'})) }catch{}"
echo ==================================================================
if "%SILENT%"=="0" pause
exit /b 0
