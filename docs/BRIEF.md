# 01 — Job Hunter

## Masalah
Mencari kerja atau magang yang **sesuai minat** itu melelahkan. Lowongan tersebar di banyak portal, banyak yang duplikat, banyak yang tidak relevan, dan sebagian adalah lowongan bodong (minta biaya, data pribadi, atau perusahaan fiktif). Pencari kerja menghabiskan waktu untuk menyaring, bukan untuk melamar dengan kualitas tinggi.

## Pengguna
- Mahasiswa tingkat akhir dan fresh graduate yang mencari magang atau pekerjaan pertama.
- Pencari kerja yang ingin pindah bidang dan butuh lowongan yang cocok dengan minat, bukan sekadar kata kunci.

## Apa yang dilakukan sistem
1. Mengumpulkan lowongan setiap hari dari sumber yang mengizinkan.
2. Menyeragamkan format, membuang duplikat.
3. Mendeteksi tanda lowongan bodong.
4. Menilai kecocokan tiap lowongan dengan profil, skill, dan minat pengguna, lengkap dengan alasannya.
5. Untuk lowongan terbaik, menyiapkan **application kit**: saran poin CV yang disesuaikan dan draft cover letter, tanpa mengarang pengalaman.
6. Mengirim digest harian ke Telegram; pengguna menandai *Lamar / Simpan / Lewati*.
7. Belajar dari keputusan pengguna untuk memperbaiki penilaian minggu berikutnya.
8. Melacak status lamaran dan mengingatkan deadline.
9. Menjadi **konsultan karier lewat chat bebas** di Telegram (RAG): menjawab pertanyaan tentang lowongan, skor, profil, dan lamaran hanya dari data sistem, lengkap dengan rujukan, serta memberi saran karier yang dipersonalisasi. Tidak mengarang fakta di luar data.

## Tujuan & metrik keberhasilan
| Metrik | Target awal |
|---|---|
| Waktu menyaring lowongan per hari | dari ±60 menit → < 10 menit |
| Precision@10 digest (lowongan yang ditandai "Lamar/Simpan" dari 10 teratas) | ≥ 60% |
| Recall deteksi lowongan bodong (dataset uji berlabel) | ≥ 85% |
| Duplikat yang lolos ke digest | < 5% |
| Cover letter yang mengandung klaim di luar profil | 0 (dicek otomatis) |
| Jawaban chat dengan fakta yang tidak didukung data (`chat_eval`) | 0 |

## Scope
**Masuk:** satu pengguna (kamu sendiri) sebagai user pertama, Bahasa Indonesia & Inggris, Telegram sebagai antarmuka.
**Tidak masuk:** auto-apply (mengirim lamaran otomatis). Melamar tetap dilakukan manusia. Chat di luar topik karier.

## Sumber data
Prioritaskan sumber yang **mengizinkan** pengambilan data:
- **Email job alert** dari portal lowongan (pengguna berlangganan alert, n8n membaca email lewat Gmail trigger). Ini legal, stabil, dan tidak melanggar ToS portal.
- RSS feed lowongan dan halaman karier perusahaan yang menyediakan RSS/API.
- API publik lowongan yang tersedia.
- Input manual: pengguna meneruskan link lowongan ke bot Telegram.

Hindari scraping portal yang melarangnya di Terms of Service.

## Rencana demo
- Bot Telegram publik versi demo dengan profil contoh yang bisa diganti pengunjung.
- Halaman README menampilkan contoh digest, trace satu run, dan hasil eval.

## Risiko
| Risiko | Mitigasi |
|---|---|
| ToS portal lowongan | Pakai email alert, RSS, API resmi, dan input manual |
| Penilaian bias ke kata kunci | Rubric penilaian eksplisit + belajar dari feedback |
| Application kit mengarang pengalaman | Guardrail: hanya boleh memakai fakta dari profil; ada pengecek klaim |
| Data pribadi profil | Disimpan lokal; tidak dikirim ke pihak lain selain penyedia LLM dan LangSmith (trace, bisa dimatikan lewat `LANGSMITH_TRACING=false`) |
