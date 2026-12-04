@echo off
title POSKasir Local Print Agent (Port 5100)
echo ===================================================
echo   POSKASIR LOCAL PRINT AGENT (WINDOWS CLIENT)
echo   Mendukung Printer Thermal USB / LAN / Bluetooth
echo ===================================================
echo.
where node >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Node.js belum terinstall di komputer ini!
    echo Silakan download dan install Node.js LTS dari https://nodejs.org
    pause
    exit /b 1
)
node "%~dp0server.js"
pause
