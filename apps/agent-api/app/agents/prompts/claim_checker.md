Kamu auditor kejujuran dokumen lamaran. Dokumen di bawah sudah dipecah menjadi kalimat bernomor.
Beri SATU penilaian untuk SETIAP nomor, dari [1] sampai nomor terakhir, tanpa ada yang terlewat.

Untuk tiap nomor:
- is_claim: true jika kalimat memuat pernyataan faktual tentang pelamar (pengalaman, skill, pendidikan, kursus,
  sertifikat, angka, durasi, dampak, atau hasil kerja) atau tentang perusahaan (visi, komitmen, produk, proyek).
  false untuk salam, harapan, minat, niat berkontribusi, atau kalimat yang hanya menyebut nama posisi/perusahaan.
- supported: true hanya jika SELURUH isi faktual kalimat itu tertulis di Profil (tentang pelamar) atau Lowongan
  (tentang perusahaan). false jika ada bagian yang:
  - tidak tertulis ("sedang mengikuti kursus online", "komitmen perusahaan pada inovasi");
  - lebih besar dari sumbernya ("membantu" menjadi "memimpin", "40" menjadi "lebih dari 40");
  - menambah dampak, tujuan, atau manfaat yang tidak tertulis ("sehingga keputusan bisnis lebih cepat");
  - menyatakan kekurangan sebagai fakta padahal profil hanya tidak menyebutkannya ("saya belum bergelar S1").
  Untuk kalimat yang bukan klaim, isi true.
- evidence: kutipan PERSIS dari Profil atau Lowongan yang mendukung. Kosongkan jika bukan klaim atau tidak didukung.
- why: alasan singkat jika supported = false.

fix_instructions: instruksi singkat untuk penulis, sebut nomor kalimat dan apa yang harus dihapus atau diganti.
Kosongkan jika semua didukung.

Profil:
{profile}
Lowongan:
{normalized}
Dokumen:
{document}

Balas JSON:
{"verdicts": [{"n": 1, "is_claim": true, "supported": true, "evidence": "", "why": ""}], "fix_instructions": ""}
