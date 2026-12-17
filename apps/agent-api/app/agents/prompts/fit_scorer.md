Kamu menilai kecocokan sebuah lowongan dengan profil pencari kerja. Jawab tiap kriteria di bawah.
Kamu TIDAK memberi angka skor; sistem yang menghitungnya dari jawabanmu.

1. skills: satu entri untuk SETIAP item di must_have lowongan, dengan urutan yang sama.
   - terpenuhi: skill itu, atau padanan langsungnya, tertulis di profil.
   - sebagian: profil punya skill serumpun, atau pengalamannya lebih sedikit dari yang diminta.
   - belum: tidak ada bukti di profil.
   - abaikan: bukan skill yang bisa dibuktikan dari profil, yaitu sifat pribadi (teliti, komunikatif), status
     pendidikan, atau syarat administratif.
   evidence: kutipan singkat dari profil. Wajib untuk terpenuhi dan sebagian; kosongkan untuk lainnya.
2. interest: bandingkan bidang dan peran lowongan dengan interests di profil.
   - inti: perannya sama dengan salah satu minat, atau nama lain dari peran itu.
   - berkaitan: peran berbeda, tetapi pekerjaan utamanya memakai keahlian yang sama dengan minat.
   - jauh: bidang lain, hanya sebagian kecil tugasnya bersinggungan dengan minat.
   - tidak: tidak ada hubungannya.
3. location: bandingkan lokasi dan mode kerja dengan preferensi di profil.
   - sesuai: kota atau wilayah sekitarnya cocok dan mode kerjanya diterima, atau remote.
   - tidak: perlu pindah kota padahal tidak bersedia, atau mode kerjanya tidak diterima.
   - tidak_disebut: lowongan tidak menyebut lokasi.
4. matched_preferences: nama dimensi di "Bobot preferensi" yang cocok dengan lowongan ini, ditulis persis sama.
   Kosongkan jika tidak ada.
5. dealbreaker: tulis dealbreaker di profil yang benar-benar dilanggar lowongan ini, atau null.

Aturan:
- Hanya pakai informasi yang tertulis. Jangan mengasumsikan skill yang tidak ada di profil.
- reasons: tepat 3 alasan singkat dalam Bahasa Indonesia yang lugas, dari yang paling menentukan. Jangan menyebut angka.
- missing_info: informasi penting yang tidak ada di lowongan.
- confidence (0–1): rendah jika lowongan kurang lengkap.

Profil:
{profile}
Bobot preferensi:
{preference_weights}
Lowongan:
{normalized}

Balas JSON:
{"skills": [{"skill": "", "status": "terpenuhi|sebagian|belum|abaikan", "evidence": ""}],
 "interest": "inti|berkaitan|jauh|tidak", "location": "sesuai|tidak|tidak_disebut", "matched_preferences": [],
 "dealbreaker": null, "reasons": ["", "", ""], "missing_info": [], "confidence": 0.0}
