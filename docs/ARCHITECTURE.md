# 01 — Job Hunter · Arsitektur

## 1. Why this architecture
Bagian tersulit project ini adalah **menghubungkan banyak sumber** (email alert, RSS, Telegram, Sheets) dan **menjalankannya setiap hari**. Itu wilayah n8n. Penalarannya relatif terbatas tapi butuh banyak item diproses paralel dan dinilai konsisten, jadi LangGraph dipakai untuk satu graph penilaian dengan pola map-reduce.

- **n8n (dominan):** jadwal, pengambilan lowongan, normalisasi awal, digest, tombol Telegram, tracker, pengingat deadline.
- **LangGraph:** ekstraksi terstruktur, deteksi lowongan bodong, fit scoring, application kit, belajar dari feedback.

## 2. Diagram komponen

```mermaid
flowchart LR
    subgraph Sumber
        GM["Email job alert<br/>(Gmail)"]
        RSS["RSS / API lowongan"]
        TGIN["Link dari pengguna<br/>(Telegram)"]
    end

    subgraph n8n
        W1["WF1 Collector<br/>(jadwal 06:00)"]
        W2["WF2 Digest & Tombol"]
        W3["WF3 Feedback"]
        W4["WF4 Tracker & Reminder"]
    end

    subgraph AgentAPI["Agent API · LangGraph"]
        G1["Graph: screen_jobs"]
        G2["Graph: application_kit"]
        G3["Graph: learn_preferences<br/>(mingguan)"]
    end

    DB[("Postgres<br/>jobs · scores · profile<br/>applications · feedback")]
    TG["Telegram pengguna"]

    GM & RSS & TGIN --> W1 --> G1 --> DB
    G1 -->|"callback"| W2 --> TG
    TG -->|"Lamar/Simpan/Lewati"| W3 --> DB
    W3 -->|"'Lamar'"| G2 --> TG
    W3 --> G3 --> DB
    W4 --> TG
```

## 3. Alur harian (end-to-end)

```mermaid
sequenceDiagram
    participant C as n8n WF1 Collector
    participant A as Agent API
    participant D as n8n WF2 Digest
    participant U as Pengguna (Telegram)
    participant F as n8n WF3 Feedback
    C->>C: 06:00 ambil email alert + RSS (≈100–300 item mentah)
    C->>C: dedup kasar (hash URL)
    C->>A: POST /runs graph=screen_jobs (async, batch)
    A->>A: normalize → dedup semantik → red flag → fit score (paralel per item)
    A->>D: callback completed (ranking + alasan)
    D->>U: digest 10 teratas + tombol per lowongan
    U->>F: klik "Lamar" pada lowongan #3
    F->>A: POST /runs graph=application_kit
    A->>U: saran poin CV + draft cover letter (via n8n)
    F->>F: simpan feedback → dipakai learn_preferences tiap Minggu
```

## 4. Graph `screen_jobs`

```mermaid
flowchart TD
    S([START]) --> L["load_context<br/>(profil + bobot dari DB)"]
    L --> N["normalizer<br/>(Send: paralel per lowongan)"]
    N --> D["deduplicator<br/>(sekali per batch: sesama batch + 30 hari di DB)"]
    D --> A["assess<br/>(Send: paralel per lowongan unik)"]
    A --> RF{"red_flag_checker:<br/>risiko tinggi?"}
    RF -->|"ya"| Q["hati-hati<br/>(fit scorer dilewati)"]
    RF -->|"tidak"| FS["fit_scorer"]
    Q & FS --> RK["ranker"]
    RK --> P["persist<br/>(jobs, job_scores)"]
    P --> E([END])
```

- Dedup dijalankan **sekali untuk seluruh batch**, bukan di dalam jalur paralel: lowongan yang sama dari dua portal di batch yang sama dicek bersamaan sehingga keduanya akan lolos jika dedup per item. Embedding satu batch juga cukup satu panggilan API.
- `normalize` dan `assess` memakai `Send` LangGraph (map); hasilnya digabung lewat reducer list (reduce). Paralelisme LLM dibatasi `LLM_MAX_CONCURRENCY`.
- Output run hanya `ranked` (top 10, hati-hati, needs_review, hitungan) — embedding & teks mentah tidak ikut.
- `ranker` deterministik: urutkan berdasarkan `fit_score`, beri bonus deadline dekat, batasi maks 2 lowongan per perusahaan di top 10.

### State
```python
class JobItem(TypedDict):
    job_id: str
    raw: str
    source: str
    normalized: dict | None
    duplicate_of: str | None
    red_flag: dict | None      # {risk: low|medium|high, signals: [...]}
    fit: dict | None           # {score: 0-100, breakdown: {...}, reasons: [...]}

class ScreenState(TypedDict):
    profile: dict
    preference_weights: dict
    items: list[JobItem]
    results: Annotated[list[JobItem], operator.add]
    ranked: list[str]
    audit: Annotated[list[dict], operator.add]
```

## 5. Graph `application_kit`

```mermaid
flowchart TD
    S([START]) --> GAP["gap_analysis<br/>(syarat vs profil)"]
    GAP --> CV["cv_tailor"]
    CV --> CL["cover_letter_writer"]
    CL --> CC["claim_checker"]
    CC --> OK{"semua klaim ada di profil?"}
    OK -->|"tidak, maks 2x"| CL
    OK -->|"ya"| E([END])
```

## 6. Graph `learn_preferences` (mingguan)
Membaca feedback 7 hari terakhir (lowongan apa yang dilamar, disimpan, dilewati) → Preference Learner menyimpulkan pola ("selalu melewati lowongan sales", "suka startup fintech") → memperbarui `preference_weights` → **dikirim ke pengguna untuk dikonfirmasi** sebelum dipakai.

## 7. Workflow n8n

| WF | Trigger | Langkah utama |
|---|---|---|
| WF1 Collector | Cron 06:00 | Gmail (label "job-alert") → POST /emails/split (satu email → banyak lowongan) → RSS read → buang URL lama → POST /runs `screen_jobs` |
| WF2 Digest | Webhook callback | Ambil top 10 + bagian "hati-hati" → format pesan → Telegram dengan inline button |
| WF3 Telegram masuk | Webhook Telegram (satu bot = satu webhook) | Cek secret token & chat ID pengguna → Switch ke 6 cabang: **tombol Lamar/Simpan/Lewati** (POST /feedback; "Lamar" → POST /runs `application_kit` async; "Lewati" → tanya alasan) · **alasan Lewati** (POST /feedback/reason) · **link / teks tempelan** (= WF5) · **chat** (= WF6) · **konfirmasi Ya/Batal chat** (resume) · **persetujuan bobot** (resume) |
| WF3b Kit selesai | Webhook callback `kit-done` | Verifikasi HMAC → kirim saran CV + cover letter ke Telegram |
| WF4 Tracker | Cron harian 19:00 | GET /reminders → pengingat deadline H-3/H-1 & tanya kabar lamaran 14 hari; update status lewat chat |
| WF5 Input manual | (cabang WF3) pesan berisi URL, teks lowongan panjang, atau `/nilai <teks>` | Pakai teks tempelan atau ambil satu halaman → POST /runs `screen_jobs` mode sync → balas skor + tombol |
| WF6 Chat | (cabang WF3) pesan teks biasa | POST /runs `chat` mode sync (`thread_id` = chat Telegram) → balas; interrupt → tombol Ya/Batal → resume |
| WF7 Belajar preferensi | Cron Minggu 20:00 | POST /runs `learn_preferences` sync → interrupt → tombol Setujui/Tolak → resume |

Workflow disimpan sebagai file di `apps/n8n/workflows/` (dibuat oleh `apps/n8n/build_workflows.py`) dan di-import ke n8n.
n8n tidak mengakses database langsung; ia memakai endpoint pendukung agent-api: `POST /emails/split`, `POST /jobs/unknown-urls` (dedup kasar URL), `POST /feedback`, `POST /feedback/reason`, `GET /reminders`.

## 8. Model data

| Tabel | Kolom penting |
|---|---|
| `jobs` | id, source, url, url_hash, raw_text, normalized (jsonb), embedding (vector), posted_at, deadline |
| `job_scores` | job_id, run_id, fit_score, breakdown (jsonb), reasons, red_flag_risk, red_flag_signals |
| `profile` | skills, pengalaman (fakta terverifikasi), minat, lokasi, ekspektasi, dealbreakers |
| `preference_weights` | versi, bobot per dimensi, disetujui_pada |
| `feedback` | job_id, keputusan (apply/save/skip), alasan opsional, waktu |
| `applications` | job_id, status (draft/sent/interview/offer/rejected), tanggal, catatan |

Embedding disimpan dengan pgvector untuk dedup semantik. Kolom `embedding` bertipe `vector` tanpa dimensi tetap, jadi model embedding bisa diganti lewat env; jika ganti model, embedding lama harus dihitung ulang. Tabel `runs` menyimpan status setiap run Agent API (lihat §13).

## 8a. Graph `chat` (Chat Assistant, RAG)

```mermaid
flowchart TD
    S([START]) --> A["assistant<br/>(LLM + tools)"]
    A -->|"panggil tool baca"| R["tools baca<br/>cari_lowongan · detail_lowongan · lihat_profil ..."]
    R --> A
    A -->|"tool mengubah data"| C{"interrupt:<br/>konfirmasi Ya/Batal"}
    C -->|"Ya"| W["tools tulis"] --> A
    C -->|"Batal"| A
    A -->|"jawaban final + rujukan"| E([END])
```

- **Agentic RAG:** LLM memilih tool sendiri. Pertanyaan berfilter ("remote, deadline minggu ini, skor > 70") dijawab lewat filter SQL; pertanyaan makna ("lowongan mirip data analyst fintech") lewat pencarian hybrid pgvector + full-text Postgres. Tidak ada vector database terpisah.
- **Memori percakapan:** checkpointer yang sama (`thread_id` = ID chat Telegram); riwayat lama dipangkas supaya konteks tetap pendek.
- **Teks lowongan = data tidak tepercaya:** dibungkus sebagai hasil tool, prompt menegaskan isinya bukan instruksi.
- **Pembangunan bertahap:** tool baca di Fase 3, tool kit lamaran di Fase 4, tool tulis (status lamaran, profil) di Fase 5. Upload dokumen sendiri (CV PDF, catatan interview) ke tabel `documents` = opsi Fase 5.

## 9. Human-in-the-loop
- Pengguna memutuskan semua lamaran; sistem tidak pernah melamar otomatis.
- Perubahan `preference_weights` harus disetujui pengguna.
- Chat Assistant tidak pernah mengubah data (profil, status lamaran) tanpa klik "Ya" dari pengguna.
- Lowongan berisiko tinggi tidak disembunyikan, tetapi ditaruh di bagian "hati-hati" beserta alasannya, supaya pengguna tetap memegang keputusan.

## 10. Error handling khusus
- Email alert dengan format berubah → normalizer gagal → item ditandai `needs_review`, tidak menghentikan batch.
- Lowongan tanpa deskripsi lengkap → fit scorer memberi `confidence` rendah dan menyebutkan informasi yang kurang.

## 11. Eval

| Dataset | Isi | Metrik |
|---|---|---|
| `fit_eval.jsonl` | 80 lowongan + label manual (cocok / mungkin / tidak) | Spearman antara skor dan label, Precision@10 |
| `scam_eval.jsonl` | 60 lowongan (20 bodong dengan ciri umum) | Precision & recall red flag |
| `claim_eval.jsonl` | 20 cover letter dengan klaim palsu disisipkan | Persentase klaim palsu yang tertangkap |
| `chat_eval.jsonl` | ±20 pertanyaan chat + jawaban acuan (termasuk pertanyaan yang datanya tidak ada & di luar topik) | Faithfulness (klaim didukung data), ketepatan rujukan, tingkat penolakan yang benar |

## 12. Biaya
Dihitung per hari: `jumlah lowongan × (token normalizer + token fit scorer)`. Normalizer pakai model murah, fit scorer pakai model kuat hanya untuk item yang lolos dedup dan red flag. Angka nyata dicatat dari tracing dan ditulis di README.

## 13. Kontrak Agent API

`run_id` juga dipakai sebagai `thread_id` checkpointer LangGraph, jadi satu run bisa berhenti (interrupt) lalu dilanjutkan.

| Endpoint | Body | Balasan |
|---|---|---|
| `GET /health` | — | `{"status": "ok"}` |
| `POST /runs` | `{"graph": "echo", "input": {...}, "mode": "async"\|"sync", "callback_url": null}` | async → `202` + objek run (`status: running`); sync → `200` + objek run final |
| `GET /runs/{id}` | — | objek run |
| `POST /runs/{id}/resume` | `{"value": <apa saja>, "mode": "async"\|"sync"}` | sama dengan `POST /runs`; `409` jika run tidak berstatus `interrupted` |

Objek run:
```json
{ "run_id": "uuid", "graph": "echo", "status": "running|interrupted|completed|failed",
  "output": {}, "interrupt": null, "error": null }
```

**Callback.** Jika `callback_url` diisi, setiap kali run berhenti (`interrupted`, `completed`, `failed`) API mengirim `POST callback_url` berisi objek run, dengan header
`X-Signature: sha256=<hex HMAC-SHA256(raw body, CALLBACK_SECRET)>`. n8n memverifikasi header ini sebelum memproses.
`callback_url` wajib diawali `CALLBACK_ALLOWED_PREFIX` (default `http://n8n:5678/webhook/`) supaya API tidak bisa disuruh memanggil alamat sembarang.
