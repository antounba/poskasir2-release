@echo off
title POSKasir V2 - Server WhatsApp Gateway Lokal (Port 5200)
cd /d "%~dp0"
if not exist "node_modules" (
    echo Menginstal dependensi WhatsApp Gateway pertama kali...
    call npm install
)
echo Menjalankan POSKasir WhatsApp Gateway di http://127.0.0.1:5200 ...
node server.js
pause
