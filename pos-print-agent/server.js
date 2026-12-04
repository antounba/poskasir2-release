// POSKasir Local Print Agent (Windows Client - Port 5100)
// Menjalankan cetak langsung tanpa dialog ke printer USB / LAN / Bluetooth Windows client.
// Tidak memerlukan library eksternal (cukup Node.js bawaan).

const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');
const { execFile } = require('child_process');

const PORT = Number(process.env.PORT) || 5100;
const HOST = process.env.HOST || '127.0.0.1';

const THERMAL_NAME_PATTERN = /(pos|kasir|thermal|58|80|bp-?lite|epson\s*tm|xprinter|xp-|rp-|vsc|eppos|bluetooth|bt)/i;

const runExecFile = (cmd, args, timeout = 30000) => new Promise((resolve, reject) => {
    execFile(cmd, args, { windowsHide: true, maxBuffer: 10 * 1024 * 1024, timeout }, (error, stdout, stderr) => {
        if (error) {
            reject(new Error(String(stderr || error.message).trim()));
            return;
        }
        resolve(String(stdout || '').trim());
    });
});

const runPowerShell = async (script, timeout = 30000) => {
    const tmpFile = path.join(os.tmpdir(), `pos_agent_${Date.now()}_${Math.random().toString(36).slice(2)}.ps1`);
    try {
        fs.writeFileSync(tmpFile, '\ufeff' + script, 'utf8');
        return await runExecFile(
            'powershell.exe',
            ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', tmpFile],
            timeout
        );
    } finally {
        try { fs.unlinkSync(tmpFile); } catch {}
    }
};

async function detectSystemPrinters() {
    if (process.platform !== 'win32') {
        return { platform: process.platform, printers: [], printerDetails: [], defaultPrinter: '', preferredThermalPrinter: '' };
    }

    let defaultPrinter = '';
    try {
        const defOut = await runExecFile('reg.exe', [
            'query',
            'HKCU\\Software\\Microsoft\\Windows NT\\CurrentVersion\\Windows',
            '/v',
            'Device'
        ]);
        const defLine = defOut.split(/\r?\n/).map(l => l.trim()).find(l => /^Device\s+REG_SZ\s+/i.test(l));
        if (defLine) {
            defaultPrinter = defLine.replace(/^Device\s+REG_SZ\s+/i, '').trim().split(',')[0].trim();
        }
    } catch {}

    const rawPrintersList = [];
    try {
        const devOut = await runExecFile('reg.exe', [
            'query',
            'HKCU\\Software\\Microsoft\\Windows NT\\CurrentVersion\\Devices'
        ]);
        for (const rawLine of devOut.split(/\r?\n/)) {
            const line = rawLine.trim();
            if (!line || line.startsWith('HKEY_')) continue;
            const match = line.match(/^(.+?)\s+REG_SZ\s+(.+)$/i);
            if (match) {
                const name = match[1].trim();
                const port = match[2].trim();
                rawPrintersList.push({ name, port, isRedirected: /\(redirected\s*\d*\)/i.test(name) });
            }
        }
    } catch {}

    try {
        const hklmOut = await runExecFile('reg.exe', [
            'query',
            'HKLM\\SYSTEM\\CurrentControlSet\\Control\\Print\\Printers'
        ]);
        const prefix = 'HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Control\\Print\\Printers\\';
        for (const rawLine of hklmOut.split(/\r?\n/)) {
            const line = rawLine.trim();
            if (line.toUpperCase().startsWith(prefix.toUpperCase())) {
                const name = line.slice(prefix.length).trim();
                if (name && !name.includes('\\')) {
                    rawPrintersList.push({ name, port: 'Local', isRedirected: false });
                }
            }
        }
    } catch {}

    const getBaseName = (n) => n.replace(/\s*\(redirected\s*\d*\)/gi, '').trim();
    const localBaseNames = new Set(rawPrintersList.filter(p => !p.isRedirected).map(p => getBaseName(p.name).toLowerCase()));
    const printerMap = new Map();

    for (const item of rawPrintersList) {
        const baseLower = getBaseName(item.name).toLowerCase();
        if (item.isRedirected && localBaseNames.has(baseLower)) continue;
        if (!printerMap.has(item.name)) {
            const alreadyHasBase = Array.from(printerMap.values()).some(p => getBaseName(p.name).toLowerCase() === baseLower);
            if (item.isRedirected && alreadyHasBase) continue;
            printerMap.set(item.name, {
                name: item.name,
                isDefault: item.name.toLowerCase() === defaultPrinter.toLowerCase(),
                isThermalCandidate: THERMAL_NAME_PATTERN.test(item.name),
                isRedirected: item.isRedirected,
                port: item.port
            });
        }
    }

    const sortedDetails = Array.from(printerMap.values()).sort((a, b) => {
        if (a.isRedirected !== b.isRedirected) return a.isRedirected ? 1 : -1;
        if (a.isThermalCandidate !== b.isThermalCandidate) return a.isThermalCandidate ? -1 : 1;
        if (a.isDefault !== b.isDefault) return a.isDefault ? -1 : 1;
        return a.name.localeCompare(b.name, 'id-ID');
    });

    const preferredThermal =
        sortedDetails.find(p => !p.isRedirected && p.isThermalCandidate)?.name ||
        sortedDetails.find(p => p.isThermalCandidate)?.name ||
        defaultPrinter ||
        sortedDetails[0]?.name ||
        '';

    return {
        platform: 'windows',
        printers: sortedDetails.map(p => p.name),
        printerDetails: sortedDetails,
        defaultPrinter,
        preferredThermalPrinter: preferredThermal
    };
}

async function resolveTargetPrinter(requestedPrinter) {
    const cleanRequested = String(requestedPrinter || '').trim();
    const detected = await detectSystemPrinters();
    const list = detected.printers || [];
    const norm = (s) => String(s || '').replace(/[\s\-_]/g, '').toLowerCase();

    if (cleanRequested) {
        const exact = list.find(p => p.toLowerCase() === cleanRequested.toLowerCase());
        if (exact) return exact;
        const normalizedMatch = list.find(p => norm(p) === norm(cleanRequested));
        if (normalizedMatch) return normalizedMatch;
        const baseName = cleanRequested.replace(/\s*\(redirected.*\)$/i, '').trim().toLowerCase();
        const partial = list.find(p => p.toLowerCase().startsWith(baseName) || norm(p).startsWith(norm(baseName)));
        if (partial) return partial;
        return cleanRequested;
    }
    return detected.preferredThermalPrinter || detected.defaultPrinter || list[0] || '';
}

async function setOsDefaultPrinter(printerName) {
    if (process.platform !== 'win32' || !printerName) return false;
    try {
        await runExecFile('rundll32.exe', ['printui.dll,PrintUIEntry', '/y', '/n', printerName]);
        return true;
    } catch {
        const encodedName = Buffer.from(JSON.stringify(printerName), 'utf8').toString('base64');
        await runPowerShell([
            '$ErrorActionPreference = "Stop"',
            `$name = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${encodedName}')) | ConvertFrom-Json`,
            '(New-Object -ComObject WScript.Network).SetDefaultPrinter([string]$name)'
        ].join('\n'));
        return true;
    }
}

const RAW_PRINTER_CSHARP = `
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;

public static class PosRawPrinter {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct DOC_INFO_1 {
        public string pDocName;
        public string pOutputFile;
        public string pDatatype;
    }

    [DllImport("winspool.drv", EntryPoint = "OpenPrinterW", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool OpenPrinter(string szPrinter, out IntPtr hPrinter, IntPtr pd);

    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool ClosePrinter(IntPtr hPrinter);

    [DllImport("winspool.drv", EntryPoint = "StartDocPrinterW", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern int StartDocPrinter(IntPtr hPrinter, int level, ref DOC_INFO_1 di);

    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool EndDocPrinter(IntPtr hPrinter);

    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool StartPagePrinter(IntPtr hPrinter);

    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool EndPagePrinter(IntPtr hPrinter);

    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool WritePrinter(IntPtr hPrinter, byte[] pBytes, int dwCount, out int dwWritten);

    public static void SendBytes(string printerName, byte[] bytes, string docName) {
        IntPtr hPrinter = IntPtr.Zero;
        if (!OpenPrinter(printerName, out hPrinter, IntPtr.Zero)) {
            throw new Win32Exception(Marshal.GetLastWin32Error(), "Gagal membuka printer: " + printerName);
        }
        try {
            DOC_INFO_1 di = new DOC_INFO_1 {
                pDocName = string.IsNullOrEmpty(docName) ? "POSKasir Print" : docName,
                pOutputFile = null,
                pDatatype = "RAW"
            };
            if (StartDocPrinter(hPrinter, 1, ref di) == 0) {
                throw new Win32Exception(Marshal.GetLastWin32Error(), "StartDocPrinter gagal.");
            }
            try {
                if (!StartPagePrinter(hPrinter)) {
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "StartPagePrinter gagal.");
                }
                try {
                    int written;
                    if (!WritePrinter(hPrinter, bytes, bytes.Length, out written) || written != bytes.Length) {
                        throw new Win32Exception(Marshal.GetLastWin32Error(), "WritePrinter gagal.");
                    }
                } finally {
                    EndPagePrinter(hPrinter);
                }
            } finally {
                EndDocPrinter(hPrinter);
            }
        } finally {
            ClosePrinter(hPrinter);
        }
    }
}
`;

async function sendRawBytesToWindowsPrinter(printerName, rawBuffer, docTitle = 'POSKasir Print') {
    const tmpBin = path.join(os.tmpdir(), `pos_raw_${Date.now()}_${Math.random().toString(36).slice(2)}.bin`);
    fs.writeFileSync(tmpBin, rawBuffer);
    const encPrinter = Buffer.from(JSON.stringify(printerName), 'utf8').toString('base64');
    const encTitle = Buffer.from(JSON.stringify(docTitle), 'utf8').toString('base64');
    const encFile = Buffer.from(JSON.stringify(tmpBin), 'utf8').toString('base64');
    const encCsharp = Buffer.from(RAW_PRINTER_CSHARP, 'utf8').toString('base64');

    try {
        await runPowerShell([
            '$ErrorActionPreference = "Stop"',
            `$printer = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${encPrinter}')) | ConvertFrom-Json`,
            `$docTitle = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${encTitle}')) | ConvertFrom-Json`,
            `$binPath = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${encFile}')) | ConvertFrom-Json`,
            `$csharp = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${encCsharp}'))`,
            'if (-not ("PosRawPrinter" -as [type])) { Add-Type -TypeDefinition $csharp -Language CSharp }',
            '$bytes = [System.IO.File]::ReadAllBytes($binPath)',
            '[PosRawPrinter]::SendBytes([string]$printer, [byte[]]$bytes, [string]$docTitle)'
        ].join('\n'));
    } finally {
        try { fs.unlinkSync(tmpBin); } catch {}
    }
}

const sanitizeAscii = (value) => String(value ?? '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^\x20-\x7E]/g, ' ');
const formatRp = (num) => Number(num || 0).toLocaleString('id-ID');
const formatTanggalIndonesia = (value) => {
    const raw = String(value || '').trim();
    if (!raw) return new Date().toLocaleDateString('id-ID', { day: '2-digit', month: '2-digit', year: 'numeric' });
    const ymd = raw.match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (ymd) return `${ymd[3]}/${ymd[2]}/${ymd[1]}`;
    const dmy = raw.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})/);
    if (dmy) return `${dmy[1].padStart(2, '0')}/${dmy[2].padStart(2, '0')}/${dmy[3]}`;
    const parsed = new Date(raw);
    if (!Number.isNaN(parsed.getTime())) {
        return parsed.toLocaleDateString('id-ID', { day: '2-digit', month: '2-digit', year: 'numeric' });
    }
    return raw;
};

const wrapText = (text, maxCols) => {
    const clean = sanitizeAscii(text).trim();
    if (!clean) return [];
    const words = clean.split(/\s+/);
    const lines = [];
    let current = '';
    for (const word of words) {
        if (!current) current = word;
        else if (current.length + 1 + word.length <= maxCols) current += ` ${word}`;
        else { lines.push(current); current = word; }
        while (current.length > maxCols) {
            lines.push(current.slice(0, maxCols));
            current = current.slice(maxCols);
        }
    }
    if (current) lines.push(current);
    return lines;
};

const pairLine = (left, right, maxCols) => {
    const cleanLeft = sanitizeAscii(left);
    const cleanRight = sanitizeAscii(right);
    const spaceCount = Math.max(1, maxCols - cleanLeft.length - cleanRight.length);
    if (cleanLeft.length + 1 + cleanRight.length > maxCols) {
        const availableLeft = Math.max(4, maxCols - cleanRight.length - 1);
        return `${cleanLeft.slice(0, availableLeft)} ${cleanRight}`;
    }
    return `${cleanLeft}${' '.repeat(spaceCount)}${cleanRight}`;
};

function buildDrawerCommandBuffer(settings = {}) {
    const mode = String(settings.commandMode || 'rj11_4pin').toLowerCase();
    const rawOn = Number(settings.pulseOnMs);
    const rawOff = Number(settings.pulseOffMs);
    const pulseOnMs = Number.isFinite(rawOn) && rawOn >= 10 && rawOn <= 500 ? rawOn : 60;
    const pulseOffMs = Number.isFinite(rawOff) && rawOff >= 20 && rawOff <= 510 ? rawOff : 240;

    if (mode === 'custom_hex') {
        const cleanHex = String(settings.customHex || '').replace(/[^0-9a-fA-F]/g, '');
        if (cleanHex.length >= 2 && cleanHex.length % 2 === 0) return Buffer.from(cleanHex, 'hex');
    }
    if (mode === 'star') {
        const t1 = Math.max(1, Math.min(255, Math.round(pulseOnMs / 10)));
        const t2 = Math.max(1, Math.min(255, Math.round(pulseOffMs / 10)));
        const pin = Number(settings.pulsePin) === 5 ? 2 : 1;
        return Buffer.from([0x1B, 0x07, pin, t1, t2]);
    }
    const t1 = Math.max(5, Math.min(255, Math.round(pulseOnMs / 2)));
    const t2 = Math.max(10, Math.min(255, Math.round(pulseOffMs / 2)));
    const pulsePin = String(settings.pulsePin || 'both').toLowerCase();
    if (mode === 'rj11_4pin' || pulsePin === 'both' || pulsePin === '4pin') {
        return Buffer.from([0x1B, 0x70, 0x00, t1, t2, 0x1B, 0x70, 0x01, t1, t2]);
    }
    return Buffer.from([0x1B, 0x70, Number(pulsePin) === 5 ? 1 : 0, t1, t2]);
}

function buildThermalBuffer(payload = {}) {
    const {
        mode = 'thermal',
        transactionData = {},
        template = {},
        openDrawer = false,
        drawerSettings = {},
        receiptRasterHex = '',
        logoRasterHex = '',
        qrRasterHex = '',
        barcodeRasterHex = ''
    } = payload;

    const paperWidthMm = Number(template.paperWidth) || 58;
    const cols = paperWidthMm >= 80 ? 48 : 32;
    const divider = '-'.repeat(cols);
    const doubleDivider = '='.repeat(cols);
    const storeInfo = transactionData.storeInfo || {};
    const customer = transactionData.customer || {};
    const user = transactionData.user || {};
    const items = Array.isArray(transactionData.items) ? transactionData.items : [];

    const namaToko = template.storeName || storeInfo.nama_toko || 'TOKO POS KASIR';
    const alamatToko = storeInfo.alamat_toko || '';
    const teleponToko = storeInfo.telepon_toko || '';
    const headerStruk = template.headerText || storeInfo.header_struk || '';
    const footerStruk = template.footerText || storeInfo.footer_struk || 'Barang yang sudah dibeli tidak dapat ditukar/dikembalikan';
    const noFaktur = transactionData.no_faktur || 'KSR-0000';
    const tanggal = formatTanggalIndonesia(transactionData.tanggal);
    const kasirNama = user.name || user.nama || 'Kasir';
    const pelangganNama = customer.nama || 'Umum';
    const metodePembayaran = transactionData.metode_pembayaran || 'Tunai';
    const isCashbon = String(transactionData.status_pembayaran || '').toLowerCase() === 'cashbon'
        || String(metodePembayaran || '').toLowerCase().includes('cashbon');

    const subtotal = Number(transactionData.subtotal || 0);
    const diskon = Number(transactionData.diskon || 0);
    const totalBayar = Number(transactionData.total_bayar || 0);
    const jumlahUang = Number(transactionData.jumlah_uang || 0);
    const kembalian = Number(transactionData.kembalian || 0);

    const chunks = [];
    const pushEsc = (...b) => chunks.push(Buffer.from(b));
    const pushText = (t = '') => chunks.push(Buffer.from(`${sanitizeAscii(t)}\n`, 'ascii'));
    const getEscAlign = (a = 'center') => (String(a).toLowerCase() === 'left' ? 0 : String(a).toLowerCase() === 'right' ? 2 : 1);
    const feedCount = Math.max(1, Math.min(8, Number(template.feedLines) || 3));

    if (openDrawer) chunks.push(buildDrawerCommandBuffer(drawerSettings));

    pushEsc(0x1B, 0x40);
    pushEsc(0x1B, 0x74, 0x00);

    const cleanReceiptHex = String(receiptRasterHex || '').replace(/[^0-9a-fA-F]/g, '');
    if (cleanReceiptHex.length >= 16 && cleanReceiptHex.length % 2 === 0) {
        pushEsc(0x1B, 0x33, 0x00, 0x1B, 0x61, 0x01);
        chunks.push(Buffer.from(cleanReceiptHex, 'hex'));
        pushEsc(0x1B, 0x32, 0x1B, 0x61, 0x00);
        for (let i = 0; i < feedCount; i++) pushText('');
        if (template.autoCut !== false) pushEsc(0x1D, 0x56, 0x42, 0x00);
        return Buffer.concat(chunks);
    }

    const emitQr = () => {
        if (template.showQr && qrRasterHex && /^[0-9a-fA-F]+$/.test(qrRasterHex)) {
            pushEsc(0x1B, 0x61, getEscAlign(template.qrAlign || 'center'));
            chunks.push(Buffer.from(qrRasterHex, 'hex'));
            pushEsc(0x0A);
            pushEsc(0x1B, 0x61, 0x00);
        }
    };
    const emitBarcode = () => {
        if (template.showBarcode && barcodeRasterHex && /^[0-9a-fA-F]+$/.test(barcodeRasterHex)) {
            pushEsc(0x1B, 0x61, getEscAlign(template.barcodeAlign || 'center'));
            chunks.push(Buffer.from(barcodeRasterHex, 'hex'));
            pushEsc(0x0A);
            pushEsc(0x1B, 0x61, 0x00);
        }
    };

    const isDuplicate = Boolean(transactionData.isDuplicate) || mode === 'duplicate_thermal' || mode === 'duplicate';
    if (isDuplicate) {
        pushEsc(0x1B, 0x61, 0x01, 0x1B, 0x45, 0x01);
        pushText('*** DUPLICATE ***');
        pushEsc(0x1B, 0x45, 0x00, 0x1B, 0x61, 0x00);
    }

    if (template.showLogo !== false && logoRasterHex && /^[0-9a-fA-F]+$/.test(logoRasterHex)) {
        pushEsc(0x1B, 0x61, getEscAlign(template.logoPosition || 'center'));
        chunks.push(Buffer.from(logoRasterHex, 'hex'));
        pushEsc(0x0A);
        pushEsc(0x1B, 0x61, 0x00);
    }

    const storeSize = Number(template.storeNameFontSize) || 13;
    const storeDoubleWh = storeSize >= 14;
    const storeCols = storeDoubleWh ? Math.max(12, Math.floor(cols / 2)) : cols;
    const storeBold = template.storeNameBold !== false ? 0x01 : 0x00;
    pushEsc(
        0x1B, 0x61, getEscAlign(template.storeNameAlign || 'center'),
        0x1B, 0x45, storeBold,
        0x1D, 0x21, storeDoubleWh ? 0x11 : 0x01
    );
    for (const line of wrapText(namaToko.toUpperCase(), storeCols)) pushText(line);
    pushEsc(0x1D, 0x21, 0x00, 0x1B, 0x45, 0x00);

    if (template.showStoreDetails !== false) {
        pushEsc(0x1B, 0x61, getEscAlign(template.storeDetailsAlign || 'center'));
        if (alamatToko) for (const line of wrapText(alamatToko, cols)) pushText(line);
        if (teleponToko) pushText(`Telp: ${sanitizeAscii(teleponToko)}`);
    }
    if (template.showHeader !== false && headerStruk) {
        pushEsc(0x1B, 0x61, getEscAlign(template.headerAlign || 'center'));
        for (const line of wrapText(headerStruk, cols)) pushText(line);
    }
    pushEsc(0x1B, 0x61, 0x00);
    pushText(divider);

    if (template.qrPosition === 'top') emitQr();

    if (template.showTransactionInfo !== false) pushText(pairLine(`No: ${noFaktur}`, tanggal, cols));
    if (template.showCashier !== false || template.showCustomerInfo !== false) {
        pushText(pairLine(template.showCashier !== false ? `Kasir: ${kasirNama}` : '', template.showCustomerInfo !== false ? `Plg: ${pelangganNama}` : '', cols));
    }
    if (template.showCustomerInfo !== false && (isCashbon || customer.alamat || customer.telepon)) {
        if (customer.alamat || isCashbon) {
            for (const line of wrapText(`Alamat: ${customer.alamat || '-'}`, cols)) pushText(line);
        }
        if (customer.telepon || isCashbon) {
            pushText(`Telp: ${sanitizeAscii(customer.telepon || '-')}`);
        }
    }
    if (template.showPayment !== false && metodePembayaran) pushText(`Metode: ${sanitizeAscii(metodePembayaran)}`);
    pushText(divider);

    for (const item of items) {
        const itemName = item.nama || item.nama_barang || 'Barang';
        const qty = Number(item.qty || item.jumlah || 1);
        const unitLabel = template.showItemUnit !== false ? ` ${item.satuan || 'PCS'}` : '';
        const harga = Number(item.harga_satuan ?? item.harga ?? 0);
        const sub = Number(item.subtotal ?? item.total ?? (qty * harga));
        const itemCode = template.showItemCode && (item.barcode || item.kode_barang) ? `[${item.barcode || item.kode_barang}] ` : '';
        pushEsc(0x1B, 0x45, 0x01);
        for (const line of wrapText(`${itemCode}${itemName}`, cols)) pushText(line);
        pushEsc(0x1B, 0x45, 0x00);
        pushText(pairLine(`  ${qty}${unitLabel} x ${formatRp(harga)}`, `Rp ${formatRp(sub)}`, cols));
    }
    pushText(divider);

    if (template.qrPosition === 'before_totals') emitQr();

    const subtotalLabel = transactionData.subtotal_label || 'Subtotal:';
    const totalLabel = transactionData.total_label || 'TOTAL:';
    const tenderLabel = transactionData.tender_label || 'Bayar:';
    const changeLabel = transactionData.change_label || 'Kembali:';

    pushText(pairLine(subtotalLabel, `Rp ${formatRp(subtotal)}`, cols));
    if (template.showDiscount !== false && diskon > 0) pushText(pairLine('Diskon:', `- Rp ${formatRp(diskon)}`, cols));
    const totalSize = Number(template.totalFontSize) || 13;
    const totalStr = `Rp ${formatRp(totalBayar)}`;
    const canDoubleTotalWidth = totalSize >= 17 && (`${totalLabel} ${totalStr}`.length <= Math.floor(cols / 2));
    const totalSizeByte = canDoubleTotalWidth ? 0x11 : (totalSize >= 12 ? 0x01 : 0x00);
    const totalLineCols = canDoubleTotalWidth ? Math.max(12, Math.floor(cols / 2)) : cols;
    pushEsc(0x1B, 0x45, 0x01, 0x1D, 0x21, totalSizeByte);
    pushText(pairLine(totalLabel, totalStr, totalLineCols));
    pushEsc(0x1D, 0x21, 0x00, 0x1B, 0x45, 0x00);

    if (template.showTender !== false) {
        pushText(pairLine(tenderLabel, `Rp ${formatRp(jumlahUang)}`, cols));
        if (!transactionData.hide_change) pushText(pairLine(changeLabel, `Rp ${formatRp(kembalian)}`, cols));
    }
    if (transactionData.keterangan) {
        pushText(divider);
        for (const line of wrapText(`Ket: ${transactionData.keterangan}`, cols)) pushText(line);
    }
    pushText(doubleDivider);

    if (template.qrPosition === 'before_footer') emitQr();
    if (template.barcodePosition === 'before_footer') emitBarcode();

    if (template.showFooter !== false) {
        pushEsc(0x1B, 0x61, getEscAlign(template.footerAlign || 'center'), 0x1B, 0x45, 0x01);
        pushText('*** TERIMA KASIH ***');
        pushEsc(0x1B, 0x45, 0x00);
        if (footerStruk) for (const line of wrapText(footerStruk, cols)) pushText(line);
        pushEsc(0x1B, 0x61, 0x00);
    }

    if ((template.barcodePosition || 'bottom') === 'bottom') emitBarcode();
    if ((template.qrPosition || 'bottom') === 'bottom') emitQr();

    if (isCashbon) {
        pushEsc(0x1B, 0x61, 0x01, 0x1B, 0x45, 0x01);
        pushText('*** CASHBON ***');
        pushText('STATUS PEMBAYARAN: CASHBON');
        pushEsc(0x1B, 0x45, 0x00, 0x1B, 0x61, 0x00);
    }

    for (let i = 0; i < feedCount; i++) pushText('');
    if (template.autoCut !== false) pushEsc(0x1D, 0x56, 0x42, 0x00);

    return Buffer.concat(chunks);
}

function sendJson(res, statusCode, data) {
    const body = JSON.stringify(data);
    res.writeHead(statusCode, {
        'Content-Type': 'application/json; charset=utf-8',
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type, x-api-key',
        'Access-Control-Allow-Private-Network': 'true'
    });
    res.end(body);
}

function readJsonBody(req) {
    return new Promise((resolve, reject) => {
        const chunks = [];
        req.on('data', chunk => chunks.push(chunk));
        req.on('end', () => {
            try {
                const raw = Buffer.concat(chunks).toString('utf8');
                resolve(raw ? JSON.parse(raw) : {});
            } catch (err) {
                reject(err);
            }
        });
        req.on('error', reject);
    });
}

const server = http.createServer(async (req, res) => {
    if (req.method === 'OPTIONS') {
        res.writeHead(204, {
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
            'Access-Control-Allow-Headers': 'Content-Type, x-api-key',
            'Access-Control-Allow-Private-Network': 'true'
        });
        res.end();
        return;
    }

    const urlPath = (req.url || '/').split('?')[0];

    try {
        if (req.method === 'GET' && urlPath === '/health') {
            return sendJson(res, 200, { success: true, status: 'online', agent: 'pos-print-agent', version: '1.0.0' });
        }

        if (req.method === 'GET' && urlPath === '/printers') {
            const info = await detectSystemPrinters();
            return sendJson(res, 200, { success: true, ...info });
        }

        if (req.method === 'POST' && urlPath === '/default-printer') {
            const body = await readJsonBody(req);
            const target = await resolveTargetPrinter(body.printerName);
            if (!target) return sendJson(res, 400, { success: false, message: 'Nama printer tidak ditemukan.' });
            await setOsDefaultPrinter(target);
            return sendJson(res, 200, { success: true, printer: target });
        }

        if (req.method === 'POST' && urlPath === '/cash-drawer') {
            const body = await readJsonBody(req);
            const targetPrinter = await resolveTargetPrinter(body.printerName);
            if (!targetPrinter) return sendJson(res, 400, { success: false, message: 'Printer thermal belum terdeteksi di Windows client.' });
            const rawBuf = body.commandHex && /^[0-9a-fA-F]+$/.test(body.commandHex)
                ? Buffer.from(body.commandHex, 'hex')
                : buildDrawerCommandBuffer(body.settings || {});
            await sendRawBytesToWindowsPrinter(targetPrinter, rawBuf, 'POSKasir Cash Drawer');
            return sendJson(res, 200, { success: true, printer: targetPrinter });
        }

        if (req.method === 'POST' && urlPath === '/print-thermal') {
            const body = await readJsonBody(req);
            const targetPrinter = await resolveTargetPrinter(body.printerName);
            if (!targetPrinter) return sendJson(res, 400, { success: false, message: 'Printer thermal belum terdeteksi di Windows client.' });
            const rawBuffer = buildThermalBuffer(body);
            const docTitle = `Struk POS ${body.transactionData?.no_faktur || ''}`.trim();
            await sendRawBytesToWindowsPrinter(targetPrinter, rawBuffer, docTitle);
            return sendJson(res, 200, {
                success: true,
                printer: targetPrinter,
                drawerOpened: Boolean(body.openDrawer)
            });
        }

        return sendJson(res, 404, { success: false, message: 'Endpoint tidak ditemukan.' });
    } catch (err) {
        console.error('[PrintAgent Error]', err.message);
        return sendJson(res, 500, { success: false, message: err.message || 'Gagal memproses print lokal.' });
    }
});

server.listen(PORT, HOST, () => {
    console.log(`POSKasir Local Print Agent aktif di http://${HOST}:${PORT}`);
});
