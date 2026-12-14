// Tes penjaga webhook Telegram (node "Validasi & tentukan rute" di WF3) memakai kode dari file workflow.
// Jalankan: docker compose exec -T n8n node - < apps/n8n/test_route.js
const assert = require('assert');
const workflow = JSON.parse(require('fs').readFileSync('/workflows/wf3_telegram_inbound.json', 'utf8'));
const js = workflow.nodes.find(n => n.name === 'Validasi & tentukan rute').parameters.jsCode;
const run = new Function('$input', '$env', 'require', js);

const SECRET = 's'.repeat(40);
const ENV = { TELEGRAM_WEBHOOK_SECRET: SECRET, TELEGRAM_CHAT_ID: '42' };
const message = (text, chat = 42) => ({ message: { text, chat: { id: chat } } });
const button = data => ({ callback_query: { id: 'cb', data, message: { chat: { id: 42 } } } });
const call = (body, { token = SECRET, env = ENV } = {}) =>
  run({ first: () => ({ json: { headers: { 'x-telegram-bot-api-secret-token': token }, body } }) }, env, require);

// Secret kosong, pendek, atau placeholder → gagal keras, walaupun penyerang mengirim nilai yang sama.
for (const bad of ['', 'pendek', 'ganti-dengan-string-acak-yang-panjang-sekali']) {
  assert.throws(() => call(message('hai'), { token: bad, env: { ...ENV, TELEGRAM_WEBHOOK_SECRET: bad } }), /wajib diisi/);
}
assert.throws(() => call(message('hai'), { env: { ...ENV, TELEGRAM_CHAT_ID: '' } }), /wajib diisi/);

// Token salah atau chat orang lain → diabaikan.
assert.deepStrictEqual(call(message('hai'), { token: 'x'.repeat(40) }), []);
assert.deepStrictEqual(call(message('hai'), { token: undefined, env: ENV }).length, 1); // default token = benar
assert.deepStrictEqual(call(message('hai', 99)), []);

// Rute yang benar.
const route = body => call(body)[0]?.json;
assert.strictEqual(route(message('ada lowongan remote?')).route, 'chat');
assert.strictEqual(route(message('cek https://contoh.id/x ya')).url, 'https://contoh.id/x');
assert.strictEqual(route(button('a:id-1')).route, 'feedback');
assert.strictEqual(route(button('cf:run-1:1')).approved, true);
assert.strictEqual(route(button('pf:run-1:0')).approved, false);
assert.strictEqual(route(button('zz:1')), undefined);
console.log('ok: penjaga & rute WF3');
