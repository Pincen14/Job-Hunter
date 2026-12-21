# Hasil eval (2026-12-21)

Model: FAST `openai/gpt-oss-20b` · STRONG `openai/gpt-oss-120b`

## scam

```json
{
 "n": 15,
 "gagal": 9,
 "cek_dulu (high)": {
  "precision": 1.0,
  "recall": 0.64,
  "lolos": [
   "s02 (low)",
   "s06 (medium)",
   "s09 (medium)",
   "s12 (medium)"
  ],
  "salah_tandai": []
 },
 "ada_peringatan (medium/high)": {
  "precision": 1.0,
  "recall": 0.91,
  "lolos": [
   "s02 (low)"
  ],
  "salah_tandai": []
 }
}
```

## claim

```json
{
 "n": 20,
 "gagal": 0,
 "klaim_palsu": 20,
 "tertangkap": 1.0,
 "lolos": [],
 "kalimat_jujur_ditandai": []
}
```

## biaya

```json
{
 "token_rata2_per_langkah [in, out]": {
  "normalizer": {
   "openai/gpt-oss-20b": [
    784,
    628
   ]
  },
  "red_flag": {
   "openai/gpt-oss-20b": [
    666,
    116
   ]
  },
  "fit": {},
  "claim": {
   "openai/gpt-oss-120b": [
    1242,
    992
   ]
  },
  "chat": {}
 },
 "token_screening_per_hari (30 lowongan)": {
  "openai/gpt-oss-20b": [
   43500,
   22320
  ]
 },
 "usd_screening_per_hari": 0.0154,
 "usd_per_pesan_chat": 0
}
```
