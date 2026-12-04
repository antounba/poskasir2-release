# POSKasir Local Print Agent (Windows Client)

Agent ringan untuk PC Windows kasir agar bisa **cetak langsung tanpa dialog** ke printer lokal (**USB, LAN/Ethernet, maupun Bluetooth**) serta membuka **Laci Kasir RJ11**, meskipun server backend (`pos-backend`) berada di cloud / aaPanel / Cloudflare Tunnel.

## Cara Menjalankan di PC Windows Kasir
1. Pastikan **Node.js** sudah terinstall di PC Windows kasir.
2. Salin folder `pos-print-agent` ini ke PC Windows kasir (tidak perlu `npm install` karena tidak memakai library eksternal).
3. Jalankan double-click **`start-print-agent.bat`** (akan berjalan di `http://127.0.0.1:5100`).
4. Di aplikasi web kasir, buka **Setting Printer**, pilih mode **PC Windows Client (Local Print Agent)**, klik **Deteksi Printer**, lalu pilih printer thermal milik PC tersebut.

*(Opsional: Buat shortcut `start-print-agent.bat` ke folder `shell:startup` Windows agar otomatis berjalan setiap komputer dinyalakan.)*

======================
## Cara Pakai Singkat
Di Server aaPanel: Jalankan pos-app (dist/) dan pos-backend seperti biasa.
Di PC Windows Kasir: Salin folder pos-print-agent ke PC kasir, jalankan start-print-agent.bat, lalu di web kasir buka Setting Printer → pilih PC Windows Client (Local Print Agent) → klik Deteksi Printer → pilih printer thermal PC tersebut.
Di HP/Tablet Android: Buka Setting Printer di web kasir → pilih Android Bluetooth (RawBT) (jika printer Bluetooth Classic/SPP) atau Android Bluetooth BLE Langsung lalu klik Hubungkan Printer BLE.