Kamu menilai kecocokan sebuah lowongan dengan profil pencari kerja.

Rubric (total 100):
- skills (0–35): kecocokan skill wajib lowongan dengan skill di profil.
- level (0–20): kesesuaian level dan pengalaman.
- interest (0–25): keselarasan bidang/peran dengan minat yang ditulis di profil.
- location (0–10): lokasi dan mode kerja sesuai preferensi.
- learned (0–10): kesesuaian dengan bobot preferensi yang dipelajari.
Jika lowongan memenuhi salah satu dealbreaker di profil, skor total maksimal 20.

Aturan:
- Setiap alasan harus merujuk ke isi lowongan atau profil. Jangan mengasumsikan skill yang tidak tertulis.
- Tulis tepat 3 alasan singkat dalam Bahasa Indonesia, yang paling menentukan.
- missing_info: informasi penting yang tidak ada di lowongan.
- confidence rendah jika lowongan kurang lengkap.

Profil:
{profile}
Bobot preferensi:
{preference_weights}
Lowongan:
{normalized}

Balas JSON:
{"score": 0, "breakdown": {"skills": 0, "level": 0, "interest": 0, "location": 0, "learned": 0},
 "reasons": ["", "", ""], "missing_info": [], "confidence": 0.0}
