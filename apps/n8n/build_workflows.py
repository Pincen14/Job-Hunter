"""Generator file workflow n8n (apps/n8n/workflows/*.json).

Workflow ditulis sebagai kode supaya bisa di-review & di-diff; hasilnya di-import ke n8n:
    python apps/n8n/build_workflows.py
    docker compose exec n8n n8n import:workflow --separate --input=/workflows
Setelah di-import, workflow bisa diedit visual di n8n (lalu export ulang jika ingin disimpan).

Env n8n yang dipakai: AGENT_API_URL, CALLBACK_SECRET, TELEGRAM_API_URL (tiruan saat uji), TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
TELEGRAM_WEBHOOK_SECRET, RSS_FEEDS (dipisah koma).
"""
import json
import uuid
from pathlib import Path

OUT = Path(__file__).parent / "workflows"
CALLBACK_BASE = "http://n8n:5678/webhook"

# --- potongan JavaScript bersama -------------------------------------------------

TG = r"""
const tg = (method, body) => this.helpers.httpRequest({
  method: 'POST', url: `${$env.TELEGRAM_API_URL || 'https://api.telegram.org'}/bot${$env.TELEGRAM_BOT_TOKEN}/${method}`,
  body: { chat_id: $env.TELEGRAM_CHAT_ID, ...body }, json: true,
});
const api = (method, path, body) => this.helpers.httpRequest({
  method, url: `${$env.AGENT_API_URL}${path}`, body, json: true, timeout: 300000,
});
const clip = (text, max = 3900) => (text.length > max ? text.slice(0, max) + '…' : text);
"""

VERIFY_HMAC = r"""
// Callback dari agent-api ditandatangani HMAC-SHA256 atas body mentah (docs/ARCHITECTURE.md §13).
const crypto = require('crypto');
const raw = await this.helpers.getBinaryDataBuffer(0, 'data');
const expected = 'sha256=' + crypto.createHmac('sha256', $env.CALLBACK_SECRET).update(raw).digest('hex');
const given = $input.first().json.headers['x-signature'] || '';
if (given.length !== expected.length || !crypto.timingSafeEqual(Buffer.from(given), Buffer.from(expected))) {
  throw new Error('Signature callback tidak valid, diabaikan');
}
const run = JSON.parse(raw.toString('utf8'));
"""

# Menangani hasil run chat (dipakai saat pesan baru & saat tombol konfirmasi ditekan).
CHAT_REPLY = r"""
async function replyChat(run) {
  if (run.status === 'interrupted') {
    const ask = run.interrupt || {};
    const detail = ask.sebelum !== undefined ? `\n\nSebelum: ${JSON.stringify(ask.sebelum)}\nSesudah: ${JSON.stringify(ask.sesudah)}` : '';
    return tg('sendMessage', {
      text: clip(`${ask.summary || 'Lanjutkan?'}${detail}`),
      reply_markup: { inline_keyboard: [[
        { text: '✅ Ya', callback_data: `cf:${run.run_id}:1` },
        { text: '❌ Batal', callback_data: `cf:${run.run_id}:0` },
      ]] },
    });
  }
  if (run.status === 'completed') return tg('sendMessage', { text: clip(run.output.reply) });
  return tg('sendMessage', { text: 'Maaf, ada error saat memproses pesanmu. Coba lagi sebentar lagi.' });
}
"""


# --- pembangun node ---------------------------------------------------------------

def node(name, type_, version, params, x, y, **extra):
    return {"parameters": params, "id": str(uuid.uuid5(uuid.NAMESPACE_URL, name)), "name": name,
            "type": f"n8n-nodes-base.{type_}", "typeVersion": version, "position": [x, y], **extra}


def code(name, js, x, y):
    return node(name, "code", 2, {"jsCode": js.strip()}, x, y)


def schedule(name, cron, x, y):
    return node(name, "scheduleTrigger", 1.2,
                {"rule": {"interval": [{"field": "cronExpression", "expression": cron}]}}, x, y)


def webhook(name, path, x, y):
    return node(name, "webhook", 2, {"httpMethod": "POST", "path": path, "responseMode": "onReceived",
                                     "options": {"rawBody": True}}, x, y, webhookId=str(uuid.uuid5(uuid.NAMESPACE_URL, path)))


def http_json(name, method, url, body_expr, x, y):
    params = {"method": method, "url": url, "options": {"timeout": 300000}}
    if body_expr:
        params |= {"sendBody": True, "specifyBody": "json", "jsonBody": body_expr}
    return node(name, "httpRequest", 4.2, params, x, y)


def telegram_send(name, x, y):
    """Kirim tiap item {text, reply_markup?} ke chat pengguna lewat Bot API."""
    return http_json(name, "POST", "={{ $env.TELEGRAM_API_URL || 'https://api.telegram.org' }}/bot{{ $env.TELEGRAM_BOT_TOKEN }}/sendMessage",
                     "={{ { chat_id: $env.TELEGRAM_CHAT_ID, text: $json.text, reply_markup: $json.reply_markup, "
                     "disable_web_page_preview: true } }}", x, y)


def chain(*names, extra=None):
    connections = {a: {"main": [[{"node": b, "type": "main", "index": 0}]]} for a, b in zip(names, names[1:])}
    return {**connections, **(extra or {})}


def workflow(name, nodes, connections):
    return {"name": name, "nodes": nodes, "connections": connections, "active": False,
            "settings": {"executionOrder": "v1", "timezone": "Asia/Jakarta"}, "pinData": {}}


# --- WF1 Collector ------------------------------------------------------------------

EMAIL_TO_JOBS = TG + r"""
// Satu email alert bisa berisi banyak lowongan; dipecah per lowongan oleh agent-api (app/email_split.py).
const jobs = [];
for (const { json: m } of $input.all()) {
  const { items } = await api('POST', '/emails/split', {
    id: String(m.id), subject: (m.subject || '').slice(0, 1000),
    html: (m.html || m.textAsHtml || '').slice(0, 1900000), text: (m.text || m.snippet || '').slice(0, 1900000),
  });
  jobs.push(...items.map(json => ({ json })));
}
return jobs;
"""

RSS_LIST = r"""
const feeds = ($env.RSS_FEEDS || '').split(',').map(s => s.trim()).filter(Boolean);
return feeds.map(url => ({ json: { url } }));
"""

RSS_TO_JOBS = r"""
return $input.all().filter(({ json: r }) => r.link).map(({ json: r }) => ({ json: {
  source: 'rss', url: r.link,
  raw: [r.title, r.contentSnippet || r.content || ''].join('\n').slice(0, 20000),
}}));
"""

SEND_NEW_ONLY = TG + r"""
// Dedup kasar: buang URL yang sudah pernah diproses, lalu kirim sisanya ke screen_jobs (async + callback).
const items = $input.all().map(i => i.json).filter(i => i.url && i.raw);
if (!items.length) return [];
const { urls } = await api('POST', '/jobs/unknown-urls', { urls: items.map(i => i.url) });
const fresh = items.filter(i => urls.includes(i.url));
if (!fresh.length) return [{ json: { skipped: 'tidak ada lowongan baru' } }];
const run = await api('POST', '/runs', {
  graph: 'screen_jobs', mode: 'async', input: { items: fresh },
  callback_url: '""" + CALLBACK_BASE + r"""/screen-done',
});
return [{ json: { run_id: run.run_id, count: fresh.length } }];
"""


def wf1():
    nodes = [
        schedule("Setiap 06:00", "0 6 * * *", 0, 200),
        node("Gmail: job alert", "gmail", 2.2,
             {"operation": "getAll", "limit": 50, "simple": False,
              "filters": {"q": "label:job-alert newer_than:1d"}, "options": {}}, 240, 100),
        code("Email → lowongan", EMAIL_TO_JOBS, 480, 100),
        code("Daftar RSS", RSS_LIST, 240, 300),
        node("Baca RSS", "rssFeedRead", 1.1, {"url": "={{ $json.url }}", "options": {}}, 480, 300),
        code("RSS → lowongan", RSS_TO_JOBS, 720, 300),
        node("Gabung", "merge", 3, {"mode": "append"}, 960, 200),
        code("Buang URL lama & kirim ke agent", SEND_NEW_ONLY, 1200, 200),
    ]
    connections = chain("Gmail: job alert", "Email → lowongan") | chain("Daftar RSS", "Baca RSS", "RSS → lowongan")
    connections["Setiap 06:00"] = {"main": [[{"node": "Gmail: job alert", "type": "main", "index": 0},
                                             {"node": "Daftar RSS", "type": "main", "index": 0}]]}
    connections["Email → lowongan"] = {"main": [[{"node": "Gabung", "type": "main", "index": 0}]]}
    connections["RSS → lowongan"] = {"main": [[{"node": "Gabung", "type": "main", "index": 1}]]}
    connections["Gabung"] = {"main": [[{"node": "Buang URL lama & kirim ke agent", "type": "main", "index": 0}]]}
    return workflow("WF1 Collector", nodes, connections)


# --- WF2 Digest ---------------------------------------------------------------------

DIGEST = VERIFY_HMAC + r"""
// Digest Composer (template, tanpa LLM): format docs/PROMPTS.md → Digest Composer.
if (run.status !== 'completed') {
  return [{ json: { text: `⚠️ Penyaringan pagi gagal (${run.status}). Cek GET /runs/${run.run_id}.` } }];
}
const { top, caution, needs_review, counts } = run.output.ranked;
const messages = [{ json: { text: `🗞️ Digest lowongan hari ini: ${top.length} pilihan dari ${counts.total} lowongan `
  + `(${counts.duplicates} duplikat dibuang).` } }];
top.forEach((job, n) => messages.push({ json: {
  text: `${n + 1}. ${job.title} — ${job.company} (${job.score}/100)\n`
    + `📍 ${job.location || '-'} · ${job.work_mode} · ⏰ deadline ${job.deadline || 'tidak disebut'}\n`
    + `💡 ${job.reason}` + (job.risk === 'medium' ? `\n🔍 ${job.risk_explanation}` : '') + (job.url?.startsWith('http') ? `\n🔗 ${job.url}` : ''),
  reply_markup: { inline_keyboard: [[
    { text: '📝 Lamar', callback_data: `a:${job.job_id}` },
    { text: '⭐ Simpan', callback_data: `s:${job.job_id}` },
    { text: '⏭️ Lewati', callback_data: `k:${job.job_id}` },
  ]] },
}}));
const clip = (text, max = 3900) => (text.length > max ? text.slice(0, max) + '…' : text);  // batas Telegram 4096
if (caution.length) {
  messages.push({ json: { text: clip('🔍 Cek dulu sebelum melamar\n' + caution.map(j =>
    `• ${j.title || 'posisi tidak disebut'} — ${j.company || 'perusahaan tidak disebut'}: ${j.risk_explanation}`).join('\n')) } });
}
if (needs_review.length) {
  const links = needs_review.map(j => j.url).filter(u => u?.startsWith('http'));
  messages.push({ json: { text: clip(`🔎 ${needs_review.length} lowongan gagal dibaca otomatis, cek manual:\n`
    + (links.length ? links.join('\n') : '(tanpa link: cek label job-alert di Gmail, atau kirim ulang teksnya)')) } });
}
return messages;
"""


def wf2():
    nodes = [webhook("Callback screen-done", "screen-done", 0, 200),
             code("Verifikasi & susun digest", DIGEST, 240, 200),
             telegram_send("Kirim ke Telegram", 480, 200)]
    return workflow("WF2 Digest", nodes, chain("Callback screen-done", "Verifikasi & susun digest", "Kirim ke Telegram"))


# --- WF3 Telegram masuk: tombol feedback (WF3), link manual (WF5), chat (WF6) ---------

ROUTE = r"""
// Satu bot Telegram = satu webhook, jadi semua update masuk ke sini lalu dirutekan.
const crypto = require('crypto');
const { headers, body: update } = $input.first().json;
const secret = $env.TELEGRAM_WEBHOOK_SECRET || '';
// Fail-closed: secret kosong/placeholder berarti siapa pun bisa menyamar jadi Telegram lewat tunnel publik.
if (secret.length < 32 || secret.startsWith('ganti') || !$env.TELEGRAM_CHAT_ID) {
  throw new Error('TELEGRAM_WEBHOOK_SECRET (min 32 karakter acak) & TELEGRAM_CHAT_ID wajib diisi');
}
const given = Buffer.from(String(headers['x-telegram-bot-api-secret-token'] || ''));
if (given.length !== secret.length || !crypto.timingSafeEqual(given, Buffer.from(secret))) return [];  // bukan dari Telegram
const chatId = String(update.callback_query?.message?.chat?.id ?? update.message?.chat?.id ?? '');
if (chatId !== String($env.TELEGRAM_CHAT_ID)) return [];  // bot pribadi: abaikan orang lain

const cb = update.callback_query;
if (cb) {
  const [kind, id, flag] = (cb.data || '').split(':');
  const route = { a: 'feedback', s: 'feedback', k: 'feedback', r: 'reason', cf: 'confirm', pf: 'preference' }[kind];
  return route ? [{ json: { route, kind, id, code: flag, approved: flag === '1', callback_id: cb.id,
    message_id: cb.message.message_id } }] : [];
}
const text = (update.message?.text || '').trim();
if (!text) return [];
const url = text.match(/https?:\/\/\S+/)?.[0];
// Teks lowongan yang ditempel: perintah /nilai, atau teks panjang dengan minimal 2 kata khas lowongan.
const pasted = text.replace(/^\/nilai(@\w+)?\s*/i, '');
const forced = pasted !== text;
const length = pasted.replace(/https?:\/\/\S+/g, '').trim().length;
const signs = ['lowongan', 'kualifikasi', 'persyaratan', 'syarat', 'tanggung jawab', 'kirim cv', 'lamar', 'dibutuhkan', 'gaji',
  'requirements', 'qualifications', 'responsibilities', 'hiring', 'apply'].filter(w => pasted.toLowerCase().includes(w));
if ((forced && length >= 40) || (length >= 300 && signs.length >= 2)) {
  const id = crypto.createHash('sha256').update(pasted).digest('hex').slice(0, 32);
  return [{ json: { route: 'link', url: url || `teks:${id}`, raw: pasted } }];
}
return [{ json: url ? { route: 'link', url } : { route: 'chat', text } }];
"""

FEEDBACK = TG + r"""
const { kind, id, callback_id } = $input.first().json;
const decision = { a: 'apply', s: 'save', k: 'skip' }[kind];
await api('POST', '/feedback', { job_id: id, decision });
const label = { apply: 'Siap! Kit lamaran sedang disiapkan…', save: 'Disimpan ⭐', skip: 'Dilewati' }[decision];
await this.helpers.httpRequest({ method: 'POST', json: true,
  url: `${$env.TELEGRAM_API_URL || 'https://api.telegram.org'}/bot${$env.TELEGRAM_BOT_TOKEN}/answerCallbackQuery`,
  body: { callback_query_id: callback_id, text: label } });
if (decision === 'skip') {
  const button = (text, code) => ({ text, callback_data: `r:${id}:${code}` });
  await tg('sendMessage', { text: 'Dilewati karena apa? (opsional, membantu penilaian berikutnya)', reply_markup: { inline_keyboard: [
    [button('💰 Gaji', 'g'), button('📍 Lokasi', 'l'), button('📈 Level', 'v')],
    [button('🧭 Bidang', 'b'), button('🏢 Perusahaan', 'p'), button('🛠️ Syarat', 's')]] } });
}
if (decision === 'apply') {
  await api('POST', '/runs', { graph: 'application_kit', mode: 'async', input: { job_id: id },
    callback_url: '""" + CALLBACK_BASE + r"""/kit-done' });
}
return [{ json: { decision } }];
"""

REASON = TG + r"""
const { id, code, callback_id, message_id } = $input.first().json;
const reason = { g: 'gaji tidak sesuai', l: 'lokasi/mode kerja tidak cocok', v: 'level tidak sesuai',
  b: 'bidang tidak diminati', p: 'kurang cocok dengan perusahaannya', s: 'syarat tidak terpenuhi' }[code];
if (!reason) return [];
await this.helpers.httpRequest({ method: 'POST', json: true,
  url: `${$env.TELEGRAM_API_URL || 'https://api.telegram.org'}/bot${$env.TELEGRAM_BOT_TOKEN}/answerCallbackQuery`,
  body: { callback_query_id: callback_id } });
await api('POST', '/feedback/reason', { job_id: id, reason });
await tg('editMessageText', { message_id, text: `Dicatat: ${reason}.` });
return [{ json: { reason } }];
"""

LINK = TG + r"""
// Input manual: teks tempelan, atau SATU halaman yang dikirim pengguna sendiri (bukan crawling). Dinilai sync.
const { url, raw: pasted } = $input.first().json;
const MIN_PAGE_CHARS = 200;  // di bawah ini biasanya halaman login / butuh JavaScript
let raw = pasted;
if (!raw) try {
  const html = await this.helpers.httpRequest({ method: 'GET', url, timeout: 20000 });
  raw = String(html).replace(/<(script|style)[\s\S]*?<\/\1>/gi, ' ').replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ').trim().slice(0, 20000);
  if (raw.length < MIN_PAGE_CHARS) throw new Error('halaman kosong');
} catch (e) {
  await tg('sendMessage', { text: 'Halaman tidak bisa dibaca. Salin teks lowongannya ke sini, diawali /nilai.' });
  return [];
}
const run = await api('POST', '/runs', { graph: 'screen_jobs', mode: 'sync', input: { items: [{ source: 'telegram', url, raw }] } });
if (run.status !== 'completed') {
  await tg('sendMessage', { text: 'Maaf, lowongan ini gagal dinilai. Coba lagi nanti.' });
  return [];
}
const { top, caution, counts } = run.output.ranked;
const job = top[0];
let text;
if (job) text = `${job.title} — ${job.company}: ${job.score}/100\n💡 ${job.reason}`
  + (job.risk === 'medium' ? `\n🔍 ${job.risk_explanation}` : '');
else if (caution[0]) text = `🔍 Cek dulu sebelum melamar: ${caution[0].risk_explanation}`;
else if (counts.duplicates) text = 'Lowongan ini sudah pernah masuk sebelumnya (duplikat).';
else text = 'Teks lowongan kurang jelas untuk dinilai otomatis.';
const buttons = job ? { inline_keyboard: [[
  { text: '📝 Lamar', callback_data: `a:${job.job_id}` }, { text: '⭐ Simpan', callback_data: `s:${job.job_id}` },
  { text: '⏭️ Lewati', callback_data: `k:${job.job_id}` }]] } : undefined;
await tg('sendMessage', { text, reply_markup: buttons });
return [{ json: { status: run.status } }];
"""

CHAT = TG + CHAT_REPLY + r"""
const { text } = $input.first().json;
await tg('sendChatAction', { action: 'typing' });
const run = await api('POST', '/runs', { graph: 'chat', mode: 'sync', thread_id: `tg-${$env.TELEGRAM_CHAT_ID}`,
  input: { message: text.slice(0, 4000) } });
await replyChat(run);
return [{ json: { status: run.status } }];
"""

CONFIRM = TG + CHAT_REPLY + r"""
const { id: runId, approved, callback_id } = $input.first().json;
await this.helpers.httpRequest({ method: 'POST', json: true,
  url: `${$env.TELEGRAM_API_URL || 'https://api.telegram.org'}/bot${$env.TELEGRAM_BOT_TOKEN}/answerCallbackQuery`,
  body: { callback_query_id: callback_id, text: approved ? 'Diproses…' : 'Dibatalkan' } });
let run;
try {
  run = await api('POST', `/runs/${runId}/resume`, { value: { approved }, mode: 'sync' });
  if (run.status === 'failed' && String(run.error).includes('digantikan')) throw new Error('kedaluwarsa');
} catch (e) {
  await tg('sendMessage', { text: 'Konfirmasi ini sudah kedaluwarsa atau sudah diproses.' });
  return [];
}
await replyChat(run);
return [{ json: { status: run.status } }];
"""

PREFERENCE = TG + r"""
const { id: runId, approved, callback_id } = $input.first().json;
await this.helpers.httpRequest({ method: 'POST', json: true,
  url: `${$env.TELEGRAM_API_URL || 'https://api.telegram.org'}/bot${$env.TELEGRAM_BOT_TOKEN}/answerCallbackQuery`,
  body: { callback_query_id: callback_id, text: approved ? 'Disetujui' : 'Ditolak' } });
try {
  const run = await api('POST', `/runs/${runId}/resume`, { value: { approved }, mode: 'sync' });
  await tg('sendMessage', { text: run.output?.message || `Status: ${run.status}` });
} catch (e) {
  await tg('sendMessage', { text: 'Usulan ini sudah kedaluwarsa atau sudah diputuskan.' });
}
return [];
"""

ROUTES = ["feedback", "link", "chat", "confirm", "preference", "reason"]


def wf3():
    switch = node("Rute", "switch", 3.2, {
        "mode": "expression", "numberOutputs": len(ROUTES),
        "output": "={{ " + json.dumps({r: i for i, r in enumerate(ROUTES)}) + "[$json.route] }}",
    }, 480, 300)
    branches = [("Tombol Lamar/Simpan/Lewati (WF3)", FEEDBACK), ("Link / teks lowongan manual (WF5)", LINK),
                ("Chat Assistant (WF6)", CHAT), ("Konfirmasi Ya/Batal chat", CONFIRM),
                ("Persetujuan bobot mingguan", PREFERENCE), ("Alasan Lewati", REASON)]
    nodes = [webhook("Telegram webhook", "telegram", 0, 300), code("Validasi & tentukan rute", ROUTE, 240, 300), switch]
    nodes += [code(name, js, 760, 60 + i * 120) for i, (name, js) in enumerate(branches)]
    connections = chain("Telegram webhook", "Validasi & tentukan rute", "Rute")
    connections["Rute"] = {"main": [[{"node": name, "type": "main", "index": 0}] for name, _ in branches]}
    return workflow("WF3 Telegram masuk (tombol, link, chat)", nodes, connections)


# --- WF3b Kit lamaran selesai ---------------------------------------------------------

KIT = VERIFY_HMAC + r"""
if (run.status !== 'completed') {
  return [{ json: { text: `⚠️ Kit lamaran gagal dibuat (${run.status}).` } }];
}
const kit = run.output;
const messages = [];
if (kit.needs_review) {
  messages.push({ json: { text: `⚠️ Kit perlu kamu cek manual: ${kit.failed_step}. `
    + 'Jangan kirim sebelum memastikan semua klaim sesuai pengalamanmu.' } });
}
if (kit.cv?.bullets?.length) {
  const text = '📄 Saran poin CV\n' + kit.cv.bullets.map(b => `• ${b.rewritten}`).join('\n')
    + (kit.cv.keywords?.length ? `\n\nKata kunci: ${kit.cv.keywords.join(', ')}` : '');
  messages.push({ json: { text: text.slice(0, 4000) } });
}
if (kit.cover_letter) {
  messages.push({ json: { text: (`✉️ ${kit.cover_letter.subject}\n\n${kit.cover_letter.body}`).slice(0, 4000) } });
}
return messages.length ? messages : [{ json: { text: 'Kit lamaran kosong; coba lagi.' } }];
"""


def wf3b():
    nodes = [webhook("Callback kit-done", "kit-done", 0, 200), code("Verifikasi & susun kit", KIT, 240, 200),
             telegram_send("Kirim ke Telegram", 480, 200)]
    return workflow("WF3b Kit lamaran selesai", nodes, chain("Callback kit-done", "Verifikasi & susun kit", "Kirim ke Telegram"))


# --- WF4 Tracker ----------------------------------------------------------------------

TRACKER = r"""
const { deadlines, stale } = $input.first().json;
const messages = deadlines.map(j => ({ json: {
  text: `⏰ H-${j.days_left}: ${j.title} — ${j.company} (deadline ${j.deadline}). Sudah dilamar?`
    + (j.url?.startsWith('http') ? `\n🔗 ${j.url}` : '') } }));
stale.forEach(j => messages.push({ json: {
  text: `📬 Lamaran ${j.title} — ${j.company} sudah 14 hari tanpa kabar. Ada update? `
    + 'Balas saja di chat, misalnya "lamaran itu sudah interview".' } }));
return messages;
"""


def wf4():
    nodes = [schedule("Setiap 19:00", "0 19 * * *", 0, 200),
             http_json("Ambil pengingat", "GET", "={{ $env.AGENT_API_URL }}/reminders", None, 240, 200),
             code("Susun pengingat", TRACKER, 480, 200), telegram_send("Kirim ke Telegram", 720, 200)]
    return workflow("WF4 Tracker & pengingat", nodes,
                    chain("Setiap 19:00", "Ambil pengingat", "Susun pengingat", "Kirim ke Telegram"))


# --- WF7 Belajar preferensi (mingguan) -----------------------------------------------

LEARN = r"""
const run = $input.first().json;
if (run.status === 'interrupted') {
  const p = run.interrupt;
  return [{ json: {
    text: `🧠 Usulan mingguan\n${p.message}\n\nBobot baru: ${JSON.stringify(p.proposed_weights)}`,
    reply_markup: { inline_keyboard: [[
      { text: '✅ Setujui', callback_data: `pf:${run.run_id}:1` },
      { text: '❌ Tolak', callback_data: `pf:${run.run_id}:0` }]] },
  } }];
}
return [{ json: { text: `🧠 ${run.output?.message || 'Belajar preferensi gagal: ' + run.error}` } }];
"""


def wf7():
    nodes = [schedule("Minggu 20:00", "0 20 * * 0", 0, 200),
             http_json("Jalankan learn_preferences", "POST", "={{ $env.AGENT_API_URL }}/runs",
                       '={"graph": "learn_preferences", "mode": "sync", "input": {}}', 240, 200),
             code("Susun usulan", LEARN, 480, 200), telegram_send("Kirim ke Telegram", 720, 200)]
    return workflow("WF7 Belajar preferensi mingguan", nodes,
                    chain("Minggu 20:00", "Jalankan learn_preferences", "Susun usulan", "Kirim ke Telegram"))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for filename, build in [("wf1_collector", wf1), ("wf2_digest", wf2), ("wf3_telegram_inbound", wf3),
                            ("wf3b_kit_done", wf3b), ("wf4_tracker", wf4), ("wf7_learn_preferences", wf7)]:
        data = build()
        data["id"] = uuid.uuid5(uuid.NAMESPACE_URL, filename).hex[:16]
        (OUT / f"{filename}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print("ok", filename, len(data["nodes"]), "node")
