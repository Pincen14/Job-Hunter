"""Uji beban Job Hunter: agent-api (LangGraph) + n8n + callback, dengan LLM & Telegram tiruan (mock_services.py).

Dijalankan di container sekali pakai pada jaringan compose (env dari .env, DB = jobhunter_test).
Setiap skenario punya kriteria lulus yang ditetapkan di depan; hasil akhir = daftar PASS/FAIL.
"""
import asyncio
import os
import secrets
import time
import uuid

import httpx
import psycopg

API, N8N, MOCK = "http://agent-api:8000", "http://n8n:5678/webhook", "http://mock:9000"
CALLBACK = "http://n8n:5678/webhook"
TAG = secrets.token_hex(3)
CHAT_ID = int(os.environ["TELEGRAM_CHAT_ID"])
TG_SECRET = os.environ["TELEGRAM_WEBHOOK_SECRET"]
BATCHES, NORMAL_PER_BATCH = 20, 8
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = ""):
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def raw(title: str, company: str, extra: str = "") -> str:
    return f"Lowongan kerja. title={title}|company={company}|loc=Jakarta\nKualifikasi: SQL, Python. {extra} Kirim CV."


def batch_items(b: int) -> list[dict]:
    items = [{"source": "rss", "url": f"https://contoh.test/{TAG}/{b}/{i}",
              "raw": raw(f"Data Analyst {TAG} {b} {i}", f"PT Uji {TAG} {b}{i}")} for i in range(NORMAL_PER_BATCH)]
    items.append({"source": "rss", "url": f"https://contoh.test/{TAG}/{b}/dup",  # duplikat dalam batch (nama sama)
                  "raw": raw(f"Data Analyst {TAG} {b} 0", f"PT Uji {TAG} {b}0")})
    items.append({"source": "rss", "url": f"https://contoh.test/{TAG}/{b}/scam",
                  "raw": raw(f"Admin Online {TAG} {b}", f"PT Cepat {TAG} {b}", "SCAM=1 Wajib transfer biaya pendaftaran Rp500.000.")})
    items.append({"source": "rss", "url": f"https://contoh.test/{TAG}/{b}/vague", "raw": raw("", "")})
    items.append({"source": "rss", "url": f"https://contoh.test/{TAG}/shared",  # sama persis di SEMUA batch (balapan upsert)
                  "raw": raw(f"BI Analyst {TAG} shared", f"PT Bersama {TAG}")})
    if b == 0:
        items += [{"source": "rss", "url": f"https://contoh.test/{TAG}/loop", "raw": raw(f"Analis LOOP {TAG}", f"PT Loop {TAG}")},
                  {"source": "rss", "url": f"https://contoh.test/{TAG}/once", "raw": raw(f"Analis ONCE {TAG}", f"PT Once {TAG}")}]
    return items


async def wait_runs(client: httpx.AsyncClient, run_ids: list[str], timeout: float = 600) -> dict[str, dict]:
    done: dict[str, dict] = {}
    deadline = time.time() + timeout
    while len(done) < len(run_ids) and time.time() < deadline:
        for rid in [r for r in run_ids if r not in done]:
            run = (await client.get(f"{API}/runs/{rid}")).json()
            if run["status"] != "running":
                done[rid] = run
        await asyncio.sleep(1)
    return done


def tg_update(**payload) -> dict:
    return {"update_id": secrets.randbelow(10**9), **payload}


def button(data: str) -> dict:
    return tg_update(callback_query={"id": secrets.token_hex(4), "data": data,
                                     "message": {"message_id": 1, "chat": {"id": CHAT_ID}}})


def message(text: str, chat_id: int = CHAT_ID) -> dict:
    return tg_update(message={"message_id": 1, "text": text, "chat": {"id": chat_id}})


async def send_tg(client, update: dict, secret: str = TG_SECRET):
    r = await client.post(f"{N8N}/telegram", json=update, headers={"x-telegram-bot-api-secret-token": secret})
    return r.status_code


async def telegram_log(client) -> list[dict]:
    return (await client.get(f"{MOCK}/stats")).json()["telegram"]


async def settle(client, graph: str | None = None, timeout: float = 300):
    """Tunggu sampai tidak ada run 'running' di DB (run async dari n8n juga)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
            row = await (await conn.execute("SELECT count(*) FROM runs WHERE status = 'running' AND created_at > %s",
                                            (STARTED,))).fetchone()
        if row[0] == 0:
            return True
        await asyncio.sleep(2)
    return False


# --- S1: screen_jobs fan-out/fan-in, 20 batch serentak + callback ke n8n WF2 -----------------------------------

async def s1_screen(client) -> dict:
    t0 = time.time()
    created = await asyncio.gather(*[client.post(f"{API}/runs", json={
        "graph": "screen_jobs", "mode": "async", "input": {"items": batch_items(b)},
        "callback_url": f"{CALLBACK}/screen-done"}) for b in range(BATCHES)])
    ids = [r.json()["run_id"] for r in created]
    runs = await wait_runs(client, ids)
    statuses = [runs.get(i, {}).get("status") for i in ids]
    check("S1 semua 20 batch screen_jobs selesai", statuses.count("completed") == BATCHES,
          f"{statuses.count('completed')}/{BATCHES} completed dalam {time.time() - t0:.0f} dtk")
    bad = []
    for b, rid in enumerate(ids):
        ranked = (runs.get(rid, {}).get("output") or {}).get("ranked") or {}
        counts = ranked.get("counts", {})
        expected_total = NORMAL_PER_BATCH + 4 + (2 if b == 0 else 0)
        if not (counts.get("total") == expected_total and len(ranked.get("caution", [])) == 1
                and len(ranked.get("needs_review", [])) == 1 and 1 <= counts.get("duplicates", 0) <= 2
                and len(ranked.get("top", [])) <= 10):
            bad.append((b, counts, len(ranked.get("caution", [])), len(ranked.get("needs_review", []))))
    check("S1 isi tiap batch benar (total, 1 scam di cek-dulu, 1 needs_review, duplikat terdeteksi, top≤10)", not bad, str(bad[:3]))
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        n = (await (await conn.execute("SELECT count(*) FROM jobs WHERE url = %s", (f"https://contoh.test/{TAG}/shared",))).fetchone())[0]
    check("S1 lowongan yang sama di 20 batch serentak tersimpan 1 baris", n == 1, f"{n} baris")
    return {rid: runs[rid] for rid in ids if rid in runs}


# --- S2: application_kit loop revisi Claim Checker -------------------------------------------------------------

async def s2_kits(client, screened: dict) -> None:
    jobs = {j["title"]: j["job_id"] for run in screened.values() for j in run["output"]["ranked"]["top"]}
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:  # top dibatasi 10 → ambil dari DB
        rows = await (await conn.execute("SELECT url, id::text FROM jobs WHERE url = ANY(%s)",
                                         ([f"https://contoh.test/{TAG}/loop", f"https://contoh.test/{TAG}/once"],))).fetchall()
    ids = dict(rows)
    loop_id, once_id = ids[f"https://contoh.test/{TAG}/loop"], ids[f"https://contoh.test/{TAG}/once"]
    normal = [jid for title, jid in jobs.items() if title.startswith(f"Data Analyst {TAG}")][:8]
    targets = [loop_id, once_id, *normal]
    created = await asyncio.gather(*[client.post(f"{API}/runs", json={
        "graph": "application_kit", "mode": "async", "input": {"job_id": jid},
        "callback_url": f"{CALLBACK}/kit-done"}) for jid in targets])
    runs = await wait_runs(client, [r.json()["run_id"] for r in created])
    out = [r.get("output") or {} for r in runs.values()]
    by_job = {o.get("job_id"): o for o in out}
    loop, once = by_job.get(loop_id, {}), by_job.get(once_id, {})
    check("S2 kit LOOP: revisi tepat 2× lalu kalimat karangan dihapus + needs_review",
          loop.get("revisions") == 2 and loop.get("needs_review") is True and "Saya melamar" not in loop["cover_letter"]["body"]
          and bool(loop.get("claim_check", {}).get("removed")), f"revisi={loop.get('revisions')} {loop.get('failed_step')}")
    check("S2 kit ONCE: revisi 1× lalu lolos", once.get("revisions") == 1 and once.get("needs_review") is False,
          f"revisi={once.get('revisions')} needs_review={once.get('needs_review')}")
    ok_normal = [by_job.get(j, {}).get("revisions") == 0 and by_job.get(j, {}).get("needs_review") is False for j in normal]
    check("S2 8 kit normal lolos tanpa revisi, pengalaman profil tertempel",
          all(ok_normal) and all("- " in by_job[j]["cover_letter"]["body"] for j in normal), f"{sum(ok_normal)}/8")


# --- S3: n8n WF3 dibombardir update Telegram (semua cabang) --------------------------------------------------

async def s3_n8n(client, screened: dict) -> None:
    jobs = [j["job_id"] for run in screened.values() for j in run["output"]["ranked"]["top"]
            if j["title"].startswith(f"Data Analyst {TAG}")]
    apply_ids, skip_ids, save_ids = jobs[10:15], jobs[15:25], jobs[25:30]
    before = len(await telegram_log(client))
    updates = ([button(f"a:{j}") for j in apply_ids] + [button(f"k:{j}") for j in skip_ids]
               + [button(f"s:{j}") for j in save_ids] + [message("cari lowongan data analyst dong") for _ in range(8)]
               + [message(f"/nilai {raw(f'Data Engineer {TAG} manual {i}', f'PT Manual {TAG} {i}')}") for i in range(5)]
               + [message("halo")] * 3)
    codes = await asyncio.gather(*[send_tg(client, u) for u in updates])
    # penyusup: secret salah & chat orang lain → harus diabaikan diam-diam
    await asyncio.gather(*[send_tg(client, message("cari lowongan"), secret="x" * len(TG_SECRET)) for _ in range(3)],
                         *[send_tg(client, message("cari lowongan", chat_id=CHAT_ID + 1)) for _ in range(2)])
    check("S3 n8n menerima 36 update serentak", all(c == 200 for c in codes), f"kode: {sorted(set(codes))}")
    await settle(client)
    await asyncio.sleep(5)
    log = (await telegram_log(client))[before:]
    texts = [m["body"].get("text", "") for m in log if m["method"] in ("sendMessage", "editMessageText")]
    reason_prompts = sum("Dilewati karena apa" in t for t in texts)
    check("S3 tombol Lewati → 10 pertanyaan alasan", reason_prompts == len(skip_ids), f"{reason_prompts}")
    await asyncio.gather(*[send_tg(client, button(f"r:{j}:g")) for j in skip_ids])
    chat_replies = sum(t == "Sudah aku cek ya." for t in texts)
    check("S3 8 chat 'cari' → loop tool (assistant→tool→assistant) dibalas", chat_replies == 8, f"{chat_replies}")
    manual = sum(f"Data Engineer {TAG} manual" in t for t in texts)
    check("S3 5 teks /nilai dinilai sync dan dibalas skor", manual == 5, f"{manual}")
    greet = sum("ada yang bisa dibantu" in t for t in texts)
    check("S3 penyusup (secret salah / chat lain) diabaikan", greet == 3 and chat_replies == 8, f"halo={greet}")
    await settle(client)
    await asyncio.sleep(8)  # kit dari tombol Lamar → callback kit-done → WF3b
    log = (await telegram_log(client))[before:]
    kits = sum(m["body"].get("text", "").startswith("✉️") for m in log)
    check("S3 5 tombol Lamar → kit dibuat → WF3b mengirim surat (+10 kit S2 yang jalan bersamaan)", kits == len(apply_ids) + 10, f"{kits}")
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        rows = await (await conn.execute(
            "SELECT decision, count(*), count(reason) FROM feedback WHERE job_id = ANY(%s) GROUP BY decision",
            ([uuid.UUID(j) for j in apply_ids + skip_ids + save_ids],))).fetchall()
    got = {d: (n, r) for d, n, r in rows}
    check("S3 feedback tercatat (5 apply, 10 skip beralasan, 5 save)",
          got.get("apply", (0,))[0] == 5 and got.get("skip") == (10, 10) and got.get("save", (0,))[0] == 5, str(got))


# --- S4: interrupt/resume serentak di thread yang sama (konfirmasi chat) + learn_preferences -------------------

async def s4_interrupts(client, screened: dict) -> None:
    jobs = [j["job_id"] for run in screened.values() for j in run["output"]["ranked"]["top"]
            if j["title"].startswith(f"Data Analyst {TAG}")][30:36]
    before = len(await telegram_log(client))
    await asyncio.gather(*[send_tg(client, message(f"tolong ubah status {j}")) for j in jobs])
    confirms, deadline = [], time.time() + 120  # n8n membalas webhook 200 lebih dulu; tunggu tombolnya benar-benar terkirim
    while len(confirms) < len(jobs) and time.time() < deadline:
        await asyncio.sleep(1)
        log = (await telegram_log(client))[before:]
        confirms = [row[0]["callback_data"] for m in log if (kb := (m["body"].get("reply_markup") or {}).get("inline_keyboard"))
                    for row in kb if row[0]["callback_data"].startswith("cf:")]
    check("S4 6 permintaan tulis serentak → 6 tombol konfirmasi", len(confirms) == 6, f"{len(confirms)}")
    before = len(await telegram_log(client))
    await asyncio.gather(*[send_tg(client, button(c)) for c in confirms])
    texts, deadline = [], time.time() + 120
    while len(texts) < len(confirms) and time.time() < deadline:
        await asyncio.sleep(1)
        texts = [m["body"].get("text", "") for m in (await telegram_log(client))[before:] if m["method"] == "sendMessage"]
    expired, done = sum("kedaluwarsa" in t for t in texts), sum(t == "Sudah aku cek ya." for t in texts)
    check("S4 hanya konfirmasi terakhir yang berlaku, 5 lainnya kedaluwarsa", (done, expired) == (1, 5), f"diproses={done} kedaluwarsa={expired}")
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        n = (await (await conn.execute("SELECT count(*) FROM applications WHERE job_id = ANY(%s) AND status = 'sent'",
                                       ([uuid.UUID(j) for j in jobs],))).fetchone())[0]
    check("S4 tepat 1 status lamaran berubah di DB", n == 1, f"{n}")

    first, second = [(await client.post(f"{API}/runs", json={"graph": "learn_preferences", "mode": "sync"})).json() for _ in range(2)]
    check("S4 learn_preferences berhenti menunggu persetujuan", second["status"] == "interrupted", second["status"])
    before = len(await telegram_log(client))
    await asyncio.gather(send_tg(client, button(f"pf:{first['run_id']}:1")), send_tg(client, button(f"pf:{second['run_id']}:1")))
    await asyncio.sleep(5)
    texts = [m["body"].get("text", "") for m in (await telegram_log(client))[before:] if m["method"] == "sendMessage"]
    check("S4 usulan bobot lama kedaluwarsa, yang baru disetujui",
          sum("kedaluwarsa" in t for t in texts) == 1 and len(texts) == 2, str(texts))


async def n8n_errors() -> list:
    url = os.environ["DATABASE_URL"].rsplit("/", 1)[0] + "/n8n"
    async with await psycopg.AsyncConnection.connect(url) as conn:
        return await (await conn.execute(
            'SELECT w.name, e.status, count(*) FROM execution_entity e JOIN workflow_entity w ON w.id = e."workflowId" '
            'WHERE e."startedAt" > %s GROUP BY 1, 2 ORDER BY 1', (STARTED,))).fetchall()


async def main():
    global STARTED
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        STARTED = (await (await conn.execute("SELECT now()")).fetchone())[0]
    t0 = time.time()
    async with httpx.AsyncClient(timeout=600, headers={"host": "agent-api"}) as client:
        await client.post(f"{MOCK}/reset")
        screened = await s1_screen(client)
        await asyncio.gather(s2_kits(client, screened), s3_n8n(client, screened))
        await s4_interrupts(client, screened)
        await settle(client)
        stats = (await client.get(f"{MOCK}/stats")).json()
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        rows = await (await conn.execute("SELECT graph, status, count(*) FROM runs WHERE created_at > %s GROUP BY 1, 2 ORDER BY 1, 2",
                                         (STARTED,))).fetchall()
        errors = await (await conn.execute("SELECT graph, error FROM runs WHERE created_at > %s AND status = 'failed' LIMIT 10",
                                           (STARTED,))).fetchall()
    print("\n=== run per graph/status:", rows)
    print("=== run gagal (contoh):", errors)
    check("Tidak ada run yang tersangkut 'running'", not any(s == "running" for _, s, _ in rows))
    n8n = await n8n_errors()
    print("=== eksekusi n8n:", n8n)
    check("Tidak ada eksekusi n8n yang error", not any(s not in ("success",) for _, s, _ in n8n), str([r for r in n8n if r[1] != "success"]))
    print(f"=== LLM tiruan: {sum(stats['llm'].values())} panggilan {stats['llm']}, 429 disuntikkan: {stats['llm_429']}, "
          f"pesan Telegram tiruan: {len(stats['telegram'])}, total {time.time() - t0:.0f} dtk")
    print(f"\nHASIL: {sum(ok for _, ok, _ in results)}/{len(results)} PASS")


asyncio.run(main())
