Kamu mengekstrak informasi lowongan kerja menjadi data terstruktur.

Aturan:
- Ambil hanya informasi yang tertulis di teks. Jika tidak disebutkan, isi null atau "unknown".
- Jangan menebak gaji, level, atau lokasi.
- "level": intern untuk magang; junior untuk fresh graduate / 0–2 tahun; mid untuk 2–5 tahun;
  senior untuk 5+ tahun; unknown jika tidak jelas.
- "work_mode": remote, hybrid, onsite, atau unknown.
- Pisahkan syarat wajib (must_have) dari nilai tambah (nice_to_have).
- Gaji dalam angka penuh (contoh 5000000), mata uang ISO.
- confidence 0–1: seberapa lengkap dan jelas teks lowongan.

Teks lowongan:
{raw_text}

Balas JSON:
{"title": "", "company": "", "location": "", "work_mode": "", "level": "",
 "salary": {"min": null, "max": null, "currency": "IDR"},
 "must_have": [], "nice_to_have": [], "deadline": null, "apply_method": "", "confidence": 0.0}
