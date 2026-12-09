# POSKasir V2 Release (Public)

Repository rilis resmi **POSKasir V2** (`React + Vite + Python FastAPI + PostgreSQL 16`) untuk instalasi maupun pembaruan pada **PC Server Windows 11 (+ Cloudflare Tunnel)** maupun **Linux VPS / aaPanel**.

- **Versi Terbaru:** `v2.8.17-v2`
- **Manifest URL:** `https://raw.githubusercontent.com/antounba/poskasir2-release/main/manifest.json`
- **Paket ZIP:** `poskasir2-v2.8.17-v2.zip`
- **SHA-256:** `a6b6e4c4abf7e04bd8902bf45c7d1aee6112d55c55e3ec29d07405a8ebd3bf44`
- **Installer Client Windows (GUI Wizard):** [Setup-POSKasir-V2.exe](https://raw.githubusercontent.com/antounba/poskasir2-release/main/installer/windows/Setup-POSKasir-V2.exe)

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
