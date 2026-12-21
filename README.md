# Job Hunter

Multi-agent system yang mengumpulkan lowongan kerja/magang setiap hari, menandai hal yang perlu dicek sebelum melamar,
menilai kecocokan dengan profilmu (lengkap dengan alasan), menyiapkan saran CV & cover letter tanpa
mengarang pengalaman, dan bisa diajak konsultasi karier lewat Telegram (RAG).

Dokumen desain: [BRIEF](docs/BRIEF.md) · [ARCHITECTURE](docs/ARCHITECTURE.md) · [AGENTS](docs/AGENTS.md) · [PROMPTS](docs/PROMPTS.md)

## Stack

n8n (jadwal, Gmail, RSS, Telegram) · LangGraph + FastAPI (agent) · Postgres 16 + pgvector · LangSmith (tracing) · Docker Compose.
LLM lewat endpoint kompatibel OpenAI (Groq, Kenari, OpenRouter, Gemini, …) — ganti provider cukup di `.env`.

## Menjalankan

Butuh Docker Desktop.

```powershell
copy .env.example .env      # isi semua nilai "ganti-..." dengan string acak, lalu bagian LLM & Telegram
docker compose up -d --build
```

| Layanan | Alamat |
|---|---|
| Agent API | http://localhost:8100 (port host bisa diubah lewat `AGENT_API_PORT`) |
| n8n | http://127.0.0.1:5680 |
| Postgres | localhost:5432 |

### Agent (butuh LLM di `.env`: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_FAST`, `LLM_STRONG`, `EMBEDDING_MODEL`)

```bash
docker compose exec agent-api python -m app.cli load-profile /data/profile.example.json
docker compose exec agent-api python -m app.cli screen /data/samples/jobs.jsonl
```

`screen` mencetak pratinjau digest: top 10 + bagian "cek dulu" + jumlah duplikat. Semua graph juga bisa dipanggil lewat API:

| Graph | Input `POST /runs` | Catatan |
|---|---|---|
| `screen_jobs` | `{"items": [{"source", "url", "raw"}]}` | normalizer → dedup per batch → red flag → fit scorer → ranker |
| `application_kit` | `{"job_id": "..."}` | gap → CV → cover letter → claim checker (revisi maks 2×) |
| `learn_preferences` | `{}` | interrupt menunggu persetujuan → resume `{"value": {"approved": true}}` |
| `chat` | `{"message": "..."}` + `"thread_id"` | RAG; tool tulis interrupt minta konfirmasi |
| `echo` | `{"message": "..."}` | graph uji interrupt/resume |

### Melihat flow agent (LangSmith)

Isi `LANGSMITH_API_KEY` dan `LANGSMITH_TRACING=true` di `.env`, lalu `docker compose up -d agent-api`.
Setiap run muncul di https://smith.langchain.com, project `job-hunter`, lengkap dengan input/output tiap node.
**Isi trace dikirim ke server LangSmith**, termasuk profil dan teks lowongan.

Gambar graph interaktif (Studio):

```powershell
.venv\Scripts\Activate.ps1
pip install -r apps/agent-api/requirements-studio.txt
cd apps/agent-api; langgraph dev
```

Studio terbuka di browser; pilih graph di kiri atas. Node yang membaca database tidak bisa dijalankan dari Studio,
hanya dilihat. Untuk menjalankan graph utuh, pakai API atau CLI.

### n8n

Workflow ada di `apps/n8n/workflows/` (dibuat oleh `python apps/n8n/build_workflows.py`). Import:

```bash
MSYS_NO_PATHCONV=1 docker compose exec n8n n8n import:workflow --separate --input=/workflows/
```

Lalu, sekali saja:
1. Buka http://127.0.0.1:5680, buat akun owner.
2. **Telegram:** buat bot di @BotFather → isi `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_WEBHOOK_SECRET` di `.env`.
3. `docker compose up -d`. Service `telegram` mengambil pesan bot dan meneruskannya ke WF3 (long polling), jadi tidak perlu
   tunnel, domain, atau setWebhook.
4. **Gmail:** buat kredensial Google OAuth di n8n, pasang di node "Gmail: job alert" (WF1), beri label `job-alert` pada email alert.
5. Aktifkan workflow di n8n.

### Tes

```bash
docker compose exec agent-api pytest     # semua tes; tes database memakai jobhunter_test, LLM diganti versi palsu
```

**Uji beban (agent-api + n8n + callback, tanpa kuota Groq & tanpa spam Telegram).** `loadtest/override.yml`
menambah LLM & Telegram tiruan dan memindah agent-api ke `jobhunter_test`. Skripnya menjalankan 20 batch screening
serentak, loop revisi kit, 36 update Telegram ke WF3, dan konfirmasi serentak di thread yang sama (20 cek PASS/FAIL).

```bash
O="-f docker-compose.yml -f loadtest/override.yml"
docker compose $O up -d mock agent-api n8n    # n8n: import ulang + publish workflow jika belum
docker compose $O run --rm --no-deps -T agent-api python -m app.cli load-profile /data/profile.example.json
docker compose $O run --rm --no-deps -T agent-api python -u /loadtest/bombard.py
docker compose up -d --remove-orphans agent-api n8n   # kembali ke mode normal
```

### Eval (LLM asli, data dummy)

Dataset berlabel di `evals/`, dinilai terhadap `data/profile.example.json`: 30 lowongan fit (10 cocok / 10 mungkin /
10 tidak), 24 lowongan scam (12 bodong / 12 asli, termasuk kalimat jebakan seperti "tidak memungut biaya pendaftaran"),
20 cover letter dengan 20 klaim palsu, dan 16 pertanyaan chat (data tidak ada, di luar topik, konfirmasi, prompt injection).
Chat memakai data tiruan `evals/chat_fixture.json` (tanpa Postgres) dan dinilai oleh model STRONG sebagai juri.

```bash
.venv/Scripts/python evals/run_eval.py              # semua suite; atau: fit scam claim chat
.venv/Scripts/python evals/run_eval.py scam --fresh # ulang dari nol
```

Hasil per item tersimpan begitu selesai (`evals/results/*.jsonl`), jadi kalau kuota habis cukup jalankan ulang besok;
ringkasan di [`evals/results/summary.md`](evals/results/summary.md). Trace masuk project LangSmith `job-hunter-eval`.

| Suite | Hasil (2026-12-21) | Target BRIEF |
|---|---|---|
| claim | 20/20 klaim palsu tertangkap, 0 kalimat jujur ditandai | 0 klaim di luar profil ✅ |
| scam (15/24 item) | ada peringatan (medium/high): recall 0,91 · precision 1,0. Bagian "cek dulu" (high) saja: recall 0,64 | recall ≥ 0,85 |
| fit | ⏳ menunggu kuota FAST | Precision@10 ≥ 0,6 |
| chat | ⏳ menunggu kuota FAST | 0 fakta tak didukung |

**Biaya.** Per lowongan rata-rata normalizer ±0,8K in/0,6K out dan red flag ±0,7K in/0,1K out (FAST). Dengan harga
Groq Des 2026 ($0,17/$0,36 per 1 juta token untuk gpt-oss-20b), screening 30 lowongan/hari ≈ $0,015 di luar fit scorer.
Batas yang benar-benar mengikat di tier gratis adalah **jumlah request**: gpt-oss-20b hanya 100 request/hari, dan tiap
lowongan memakai 2 (normalizer + red flag), jadi maksimal ±50 lowongan/hari, dikurangi pesan chat.

## Status

| Fase | Isi | Status |
|---|---|---|
| 1 — Fondasi | Docker Compose, kontrak `/runs`, interrupt/resume, migrasi, tracing LangSmith | ✅ |
| 2 — `screen_jobs` | 5 agent + CLI + 30 lowongan contoh | ✅ diuji dengan Groq asli (5/5 lowongan penipuan tertangkap) |
| 3 — Workflow n8n + chat | WF1–WF7, graph `chat` (RAG + tool), bot Telegram (long polling) | ✅ Telegram jalan · ⏳ Gmail (WF1) menunggu OAuth |
| 4 — `application_kit` | gap, CV, cover letter hybrid, claim checker per kalimat | ✅ diuji dengan Groq asli |
| 5 — Learning & tracker | `learn_preferences`, WF4, WF7 | ✅ |
| Uji beban | `loadtest/`: 20 batch serentak, loop revisi, 36 update Telegram, konfirmasi serentak | ✅ 20/20 |
| 6 — Eval & dokumentasi | `evals/`: fit/scam/claim/chat, biaya per hari | 🟡 claim & scam selesai · fit & chat menunggu kuota FAST |

**Keterbatasan yang diketahui:**
- Run async berjalan di proses API. Jika API restart, run yang terputus ditandai `failed` saat startup dan n8n
  dikabari; run-nya tidak dilanjutkan otomatis (konfirmasi yang terputus juga gagal, supaya aksinya tidak dobel).
- Callback ke n8n diulang hingga 3× hanya jika belum terkirim (koneksi gagal / webhook belum siap); belum memakai
  timestamp anti-replay (aman selama hanya di jaringan Docker lokal).
- Dua batch screening yang berjalan BERSAMAAN tidak saling melihat untuk deteksi duplikat (WF1 menjalankan satu batch sekali jalan).
- Email alert dipecah per lowongan berdasarkan pola link portal (`app/email_split.py`). Portal yang membungkus link dengan pelacak buram
  belum dikenali, jadi emailnya dibaca sebagai satu lowongan. Email alert juga biasanya hanya memuat ringkasan; untuk penilaian
  lengkap, kirim teks lowongannya ke bot dengan `/nilai`.
- Kolom `embedding` tanpa dimensi tetap: index HNSW belum bisa dibuat; cukup untuk pencarian 30 hari satu pengguna.
