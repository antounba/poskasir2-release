// File: pos-wa-gateway/server.js
// Lightweight built-in WhatsApp Gateway for POSKasir V2 (Baileys, zero browser/Chrome needed)
const http = require('http');
const fs = require('fs');
const path = require('path');
const pino = require('pino');
const QRCode = require('qrcode');

let baileysMod = null;
async function loadBaileys() {
    if (!baileysMod) {
        baileysMod = await import('@whiskeysockets/baileys');
    }
    return baileysMod;
}

const PORT = Number(process.env.WA_GATEWAY_PORT || 5250);
const HOST = process.env.WA_GATEWAY_HOST || '0.0.0.0';
const AUTH_DIR = path.join(__dirname, 'auth_info');

const state = {
    status: 'disconnected', // disconnected | connecting | qr | connected
    qrDataUrl: '',
    phone: '',
    name: '',
    lastError: '',
    updatedAt: new Date().toISOString()
};

let sock = null;
let connectingPromise = null;
let reconnectTimer = null;

function updateState(patch) {
    Object.assign(state, patch, { updatedAt: new Date().toISOString() });
}

function normalizeIndoPhone(raw) {
    let digits = String(raw || '').replace(/\D/g, '');
    if (!digits) return '';
    if (digits.startsWith('0')) digits = '62' + digits.slice(1);
    else if (digits.startsWith('8')) digits = '62' + digits;
    return digits;
}

function clearAuthDir() {
    try {
        if (fs.existsSync(AUTH_DIR)) {
            fs.rmSync(AUTH_DIR, { recursive: true, force: true });
        }
    } catch (err) {
        console.warn('[WA-GW] Gagal hapus auth_info:', err.message);
    }
}

async function startSocket({ fresh = false } = {}) {
    if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
    }

    if (fresh) {
        if (sock) {
            try { sock.end(); } catch {}
            sock = null;
        }
        clearAuthDir();
    }

    if (sock && (state.status === 'connected' || state.status === 'qr')) {
        return sock;
    }

    if (connectingPromise) {
        return connectingPromise;
    }

    connectingPromise = (async () => {
        try {
            updateState({ status: 'connecting', lastError: '', qrDataUrl: '' });
            fs.mkdirSync(AUTH_DIR, { recursive: true });
            const baileys = await loadBaileys();
            const makeWASocket = baileys.default || baileys.makeWASocket;
            const { useMultiFileAuthState, DisconnectReason, fetchLatestBaileysVersion, Browsers } = baileys;
            const { state: authState, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
            let version;
            try {
                const latest = await fetchLatestBaileysVersion();
                version = latest.version;
            } catch {
                version = undefined;
            }

            const logger = pino({ level: 'silent' });
            const ws = makeWASocket({
                auth: authState,
                version,
                logger,
                printQRInTerminal: false,
                browser: Browsers ? Browsers.ubuntu('Chrome') : ['Chrome', 'Desktop', '1.0.0'],
                syncFullHistory: false,
                markOnlineOnConnect: false
            });

            sock = ws;
            ws.ev.on('creds.update', saveCreds);

            ws.ev.on('connection.update', async (update) => {
                const { connection, lastDisconnect, qr } = update;

                if (qr) {
                    try {
                        const dataUrl = await QRCode.toDataURL(qr, { width: 320, margin: 2 });
                        updateState({ status: 'qr', qrDataUrl: dataUrl, lastError: '' });
                    } catch (err) {
                        updateState({ lastError: 'Gagal membuat gambar QR: ' + err.message });
                    }
                }

                if (connection === 'open') {
                    const jid = ws.user?.id || '';
                    const phone = jid.split(':')[0].split('@')[0] || '';
                    const name = ws.user?.name || 'WhatsApp POSKasir';
                    updateState({
                        status: 'connected',
                        qrDataUrl: '',
                        phone,
                        name,
                        lastError: ''
                    });
                    console.log(`[WA-GW] Terhubung ke WhatsApp: ${phone} (${name})`);
                } else if (connection === 'close') {
                    const statusCode = lastDisconnect?.error?.output?.statusCode;
                    const loggedOut = statusCode === DisconnectReason.loggedOut || statusCode === 401;
                    sock = null;
                    if (loggedOut) {
                        clearAuthDir();
                        updateState({
                            status: 'disconnected',
                            qrDataUrl: '',
                            phone: '',
                            name: '',
                            lastError: 'Sesi WhatsApp keluar. Silakan scan QR kembali.'
                        });
                    } else {
                        updateState({
                            status: 'disconnected',
                            qrDataUrl: '',
                            lastError: lastDisconnect?.error?.message || 'Koneksi terputus, mencoba sambung ulang...'
                        });
                        reconnectTimer = setTimeout(() => {
                            startSocket().catch(() => {});
                        }, 3000);
                    }
                }
            });

            return ws;
        } catch (err) {
            updateState({ status: 'disconnected', lastError: err.message || 'Gagal memulai layanan WA.' });
            throw err;
        } finally {
            connectingPromise = null;
        }
    })();

    return connectingPromise;
}

async function waitForQrOrConnect(timeoutMs = 10000) {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
        if (state.status === 'connected' || (state.status === 'qr' && state.qrDataUrl)) {
            return;
        }
        await new Promise((r) => setTimeout(r, 250));
    }
}

function readJsonBody(req) {
    return new Promise((resolve) => {
        let raw = '';
        req.on('data', (chunk) => {
            raw += chunk;
            if (raw.length > 1024 * 1024) req.destroy();
        });
        req.on('end', () => {
            try {
                resolve(raw ? JSON.parse(raw) : {});
            } catch {
                resolve({});
            }
        });
        req.on('error', () => resolve({}));
    });
}

function sendJson(res, statusCode, payload) {
    res.writeHead(statusCode, {
        'Content-Type': 'application/json; charset=utf-8',
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type, Authorization'
    });
    res.end(JSON.stringify(payload));
}

const server = http.createServer(async (req, res) => {
    if (req.method === 'OPTIONS') {
        res.writeHead(204, {
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
            'Access-Control-Allow-Headers': 'Content-Type, Authorization'
        });
        res.end();
        return;
    }

    const urlPath = (req.url || '/').split('?')[0];

    if (req.method === 'GET' && (urlPath === '/' || urlPath === '/health' || urlPath === '/status')) {
        return sendJson(res, 200, {
            ok: true,
            service: 'pos-wa-gateway',
            connected: state.status === 'connected',
            status: state.status,
            phone: state.phone,
            name: state.name,
            qr_data_url: state.qrDataUrl,
            last_error: state.lastError,
            updated_at: state.updatedAt
        });
    }

    if (req.method === 'POST' && urlPath === '/connect') {
        try {
            const body = await readJsonBody(req);
            await startSocket({ fresh: Boolean(body.fresh) });
            await waitForQrOrConnect(10000);
            return sendJson(res, 200, {
                ok: true,
                connected: state.status === 'connected',
                status: state.status,
                phone: state.phone,
                name: state.name,
                qr_data_url: state.qrDataUrl,
                last_error: state.lastError
            });
        } catch (err) {
            return sendJson(res, 500, { ok: false, message: err.message || 'Gagal memulai koneksi WA.' });
        }
    }

    if (req.method === 'POST' && urlPath === '/disconnect') {
        try {
            if (reconnectTimer) {
                clearTimeout(reconnectTimer);
                reconnectTimer = null;
            }
            if (sock) {
                try { await sock.logout(); } catch {}
                try { sock.end(); } catch {}
                sock = null;
            }
            clearAuthDir();
            updateState({ status: 'disconnected', qrDataUrl: '', phone: '', name: '', lastError: '' });
            return sendJson(res, 200, { ok: true, message: 'Sesi WhatsApp berhasil diputuskan.' });
        } catch (err) {
            return sendJson(res, 500, { ok: false, message: err.message || 'Gagal memutuskan WA.' });
        }
    }

    if (req.method === 'POST' && urlPath === '/send') {
        try {
            const body = await readJsonBody(req);
            const target = normalizeIndoPhone(body.target || body.phone || body.targetPhone);
            const message = String(body.message || '').trim();
            if (!target || !message) {
                return sendJson(res, 400, { ok: false, message: 'Nomor tujuan dan pesan wajib diisi.' });
            }
            if (!sock || state.status !== 'connected') {
                return sendJson(res, 503, { ok: false, message: 'Server WhatsApp lokal belum terhubung. Silakan scan QR di Pengaturan Toko terlebih dahulu.' });
            }
            let jid = `${target}@s.whatsapp.net`;
            try {
                if (typeof sock.onWhatsApp === 'function') {
                    const checked = await sock.onWhatsApp(target);
                    const first = Array.isArray(checked) ? checked[0] : null;
                    if (first && first.exists === false) {
                        return sendJson(res, 400, { ok: false, message: `Nomor ${target} tidak terdaftar di WhatsApp.` });
                    }
                    if (first && first.jid) {
                        jid = first.jid;
                    }
                }
            } catch (checkErr) {
                console.warn('[WA-GW] onWhatsApp check skipped:', checkErr?.message || checkErr);
            }
            await sock.sendMessage(jid, { text: message });
            return sendJson(res, 200, { ok: true, message: 'Pesan WhatsApp berhasil dikirim!', target, jid });
        } catch (err) {
            console.error('[WA-GW] Gagal sendMessage:', err);
            return sendJson(res, 500, { ok: false, message: err.message || 'Gagal mengirim pesan WhatsApp.' });
        }
    }

    sendJson(res, 404, { ok: false, message: 'Endpoint tidak ditemukan.' });
});

server.listen(PORT, HOST, () => {
    console.log(`========================================================`);
    console.log(`  POSKasir V2 - Built-in WhatsApp Gateway (Baileys)`);
    console.log(`  Berjalan di http://${HOST}:${PORT}`);
    console.log(`========================================================`);
    // Otomatis sambung ulang jika sesi auth_info sudah pernah login sebelumnya
    if (fs.existsSync(AUTH_DIR) && fs.readdirSync(AUTH_DIR).length > 0) {
        console.log('[WA-GW] Sesi tersimpan ditemukan, menyambung otomatis...');
        startSocket().catch(() => {});
    }
});
