# POSKasir V2 Release (Public)

Repository rilis resmi **POSKasir V2** (`React + Vite + Python FastAPI + PostgreSQL 16`) untuk instalasi maupun pembaruan pada **PC Server Windows 11 (+ Cloudflare Tunnel)** maupun **Linux VPS / aaPanel**.

- **Versi Terbaru:** `v2.8.28-v2`
- **Manifest URL:** `https://raw.githubusercontent.com/antounba/poskasir2-release/main/manifest.json`
- **Paket ZIP:** `poskasir2-v2.8.28-v2.zip`
- **SHA-256:** `f89e6ac16e7f317e2cda607836118ecb492cfd7d31268b5721cb1952e341bb40`
- **\n- **Aplikasi Android (APK):** [POSKasir-V2-v2.8.28.apk](https://raw.githubusercontent.com/antounba/poskasir2-release/main/apk/POSKasir-V2-v2.8.28.apk)

## Instalasi Cepat Server aaPanel (Linux VPS)
```bash
git clone https://github.com/antounba/poskasir2-release.git /www/wwwroot/poskasir_v2
cd /www/wwwroot/poskasir_v2
sudo bash deploy/aapanel/install_aapanel_v2.sh
```

## Instalasi Cepat PC Client Kasir Windows
1. Download dan jalankan `installer/windows/Setup-POSKasir-V2.exe`.
2. Masukkan URL server Anda (contoh: `https://pos.domainanda.com`), lalu klik **Install Sekarang**.
3. Mode **Offline + Auto-Sync** otomatis menyimpan transaksi di lokal (IndexedDB) saat internet terputus dan mengirim ke server saat koneksi pulih.
