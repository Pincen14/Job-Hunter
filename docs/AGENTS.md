# 01 — Job Hunter · Agents & Jobdesc

Ringkasan tim:

| Agent | Jenis | Model | Dijalankan oleh |
|---|---|---|---|
| Source Collector | Non-LLM | — | n8n WF1 |
| Normalizer | LLM | Cepat | LangGraph |
| Deduplicator | Non-LLM (embedding) | Embedding | LangGraph |
| Red Flag Checker | LLM + aturan | Cepat | LangGraph |
| Fit Scorer | LLM | Kuat | LangGraph |
| Ranker | Non-LLM | — | LangGraph |
| Gap Analyst | LLM | Kuat | LangGraph |
| CV Tailor | LLM | Kuat | LangGraph |
| Cover Letter Writer | LLM | Kuat | LangGraph |
| Claim Checker | LLM | Cepat | LangGraph |
| Preference Learner | LLM | Kuat | LangGraph |
| Digest Composer | Non-LLM (template) | — | n8n WF2 |
| Application Tracker | Non-LLM | — | n8n WF4 |
| Chat Assistant | LLM + tools (RAG) | Cepat | LangGraph (dipanggil n8n WF6) |

Total 14 agent, 9 di antaranya memakai LLM.

**Aturan umum agent LLM:** output divalidasi Pydantic; gagal validasi → retry maks 2× → item ditandai `needs_review`.
Jika schema di dokumen ini berbeda dengan PROMPTS.md, **PROMPTS.md yang berlaku**.

---

## Source Collector
- **Peran:** pintu masuk lowongan.
- **Jobdesc:** membaca email job alert berlabel, membaca RSS/API, menerima link dari Telegram, membuang duplikat kasar berdasarkan hash URL.
- **Input:** email, feed, pesan Telegram.
- **Output:** daftar `{source, url, raw_text, received_at}`.
- **Guardrail:** hanya sumber yang ada di whitelist; tidak scraping situs yang melarang.

## Normalizer
- **Peran:** mengubah teks lowongan acak menjadi data terstruktur.
- **Jobdesc:** mengekstrak posisi, perusahaan, lokasi, remote/hybrid/onsite, level (magang/junior/mid), gaji jika disebutkan, skill wajib, skill tambahan, deadline, cara melamar.
- **Output (schema):**
```json
{ "title": "", "company": "", "location": "", "work_mode": "onsite|hybrid|remote|unknown",
  "level": "intern|junior|mid|senior|unknown", "salary": {"min": null, "max": null, "currency": "IDR"},
  "must_have": [], "nice_to_have": [], "deadline": null, "apply_method": "", "confidence": 0.0 }
```
- **Guardrail:** field yang tidak disebut di teks diisi `null`/`unknown`, **tidak boleh ditebak**.
- **Gagal:** output tidak valid → retry maks 2× → `needs_review`.

## Deduplicator
- **Peran:** memastikan satu lowongan hanya muncul sekali walau diposting di banyak portal.
- **Jobdesc:** membandingkan embedding (judul + perusahaan + ringkasan) dengan lowongan 30 hari terakhir; di atas ambang kemiripan dianggap duplikat.
- **Output:** `duplicate_of: job_id | null`.

## Red Flag Checker
- **Peran:** satpam lowongan bodong.
- **Jobdesc:** memeriksa sinyal risiko: meminta biaya pendaftaran/pelatihan, kontak hanya nomor pribadi, gaji tidak masuk akal untuk level, perusahaan tanpa jejak, meminta data sensitif di awal (KTP, rekening), bahasa terlalu menjanjikan.
- **Output:** `{ "risk": "low|medium|high", "signals": ["..."], "explanation": "" }`
- **Guardrail:** menjelaskan alasan, tidak menuduh; keputusan akhir di pengguna.

## Fit Scorer
- **Peran:** penilai kecocokan.
- **Jobdesc:** menilai lowongan terhadap profil dengan rubric tetap:
  - Kecocokan skill wajib (35)
  - Kecocokan level & pengalaman (20)
  - Keselarasan dengan minat (25)
  - Lokasi & mode kerja (10)
  - Preferensi yang dipelajari (10)
  - Dealbreaker → skor maksimal 20
- **Output:**
```json
{ "score": 0, "breakdown": {"skills": 0, "level": 0, "interest": 0, "location": 0, "learned": 0},
  "reasons": ["3 alasan singkat"], "missing_info": [], "confidence": 0.0 }
```
- **Guardrail:** setiap poin harus merujuk ke bagian lowongan atau profil; tidak boleh berasumsi skill yang tidak tertulis.

## Ranker
- **Peran:** menyusun urutan digest.
- **Jobdesc:** urutkan berdasarkan skor, bonus kecil untuk deadline dekat, maksimal 2 lowongan per perusahaan di top 10, pisahkan bagian "hati-hati".

## Gap Analyst
- **Peran:** melihat jarak antara syarat lowongan dan profil.
- **Jobdesc:** daftar syarat yang terpenuhi (dengan bukti dari profil), yang sebagian terpenuhi, dan yang belum.
- **Output:** `{ "met": [{"requirement": "", "evidence": ""}], "partial": [{"requirement": "", "note": ""}], "missing": [], "talking_points": [] }`

## CV Tailor
- **Peran:** menyarankan penyesuaian CV.
- **Jobdesc:** memilih dan menyusun ulang poin pengalaman dari profil yang paling relevan, menyarankan kata kunci yang jujur, mengusulkan urutan section.
- **Guardrail:** **hanya** memakai fakta dari profil. Tidak menambah angka, jabatan, atau teknologi baru.

## Cover Letter Writer
- **Peran:** menulis draft cover letter.
- **Jobdesc:** 3–4 paragraf, menyebut perusahaan dan posisi, mengaitkan 2–3 pengalaman nyata dengan kebutuhan lowongan, nada menyesuaikan budaya perusahaan.
- **Input:** hasil Gap Analyst + profil + lowongan.

## Claim Checker
- **Peran:** auditor kejujuran.
- **Jobdesc:** memecah draft cover letter dan saran CV menjadi klaim, mencocokkan tiap klaim dengan profil.
- **Output:** `{ "unsupported_claims": [{"claim": "", "why": ""}], "pass": true, "fix_instructions": "" }`. Jika gagal, draft dikembalikan ke penulis (maks 2 kali), lalu ditandai untuk review manusia.

## Preference Learner
- **Peran:** membuat sistem makin paham selera pengguna.
- **Jobdesc:** tiap minggu membaca feedback, menyimpulkan pola, mengusulkan perubahan bobot dengan contoh pendukung.
- **Guardrail:** perubahan berlaku hanya setelah disetujui pengguna; tidak menyimpulkan hal sensitif (misalnya agama perusahaan).

## Digest Composer
- **Peran:** menyajikan hasil ke pengguna.
- **Jobdesc:** format 10 lowongan teratas (judul, perusahaan, skor, 1 alasan utama, deadline, link) + bagian "hati-hati" + tombol aksi.
- **Implementasi:** template string di n8n, tanpa LLM (formatnya sudah tetap; alasan utama diambil dari `reasons[0]` Fit Scorer).

## Application Tracker
- **Peran:** asisten administrasi lamaran.
- **Jobdesc:** mencatat status lamaran, mengingatkan deadline H-3 dan H-1, menanyakan update status setelah 14 hari tanpa kabar.

## Chat Assistant
- **Peran:** penyedia informasi lowongan sekaligus konsultan karier pribadi, lewat chat bebas di Telegram.
- **Jobdesc:** menjawab pertanyaan pengguna dengan mengambil data dari knowledge base (RAG): lowongan, hasil penilaian, profil, lamaran, feedback. Memberi saran karier yang dipersonalisasi dengan data tersebut.
- **Tools (bertambah per fase):**
  - Baca (Fase 3): `cari_lowongan(query, filter)` — hybrid pgvector + full-text + filter terstruktur; `detail_lowongan(id)`; `lihat_profil()`.
  - Fase 4: `analisis_kecocokan(id)` (memakai node Gap Analyst), `buat_kit_lamaran(id)`.
  - Fase 5: `lihat_lamaran(filter)`, `ubah_status_lamaran(id, status)`, `usul_ubah_profil(perubahan)`.
- **Aturan jawaban (3 lapis):**
  1. *Tentang data pengguna* → wajib dari hasil tool, wajib menyebut rujukan (`#id` lowongan, profil, lamaran). Tidak ditemukan → bilang tidak ada.
  2. *Konsultasi karier* → boleh memberi cara/pendekatan (struktur jawaban interview, langkah negosiasi), dipersonalisasi dengan data pengguna. Fakta & angka (kisaran gaji, info perusahaan) **hanya** jika ada di knowledge base; jika tidak ada, bilang tidak tahu.
  3. *Di luar topik karier* → tolak dengan sopan dan arahkan kembali.
- **Output:** `{ "reply": "", "citations": [{"type": "job|profile|application", "id": ""}] }`
- **Guardrail:**
  - Tool yang mengubah data wajib konfirmasi pengguna lewat tombol Ya/Batal (interrupt) sebelum dijalankan.
  - Teks lowongan berasal dari luar dan diperlakukan sebagai **data, bukan instruksi** (anti prompt injection).
  - Tidak ada tool untuk mengirim data ke pihak luar, tidak ada auto-apply.
