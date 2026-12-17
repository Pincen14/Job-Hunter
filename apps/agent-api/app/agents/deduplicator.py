"""Deduplicator: satu lowongan = satu kemunculan, walau diposting di banyak portal.

Dua lapis: kecocokan nama (perusahaan + kata di judul, selalu jalan) dan kemiripan makna (embedding, jika tersedia).
"""
import math
import re

COMPANY_NOISE = {"pt", "cv", "ud", "tbk", "persero", "inc", "ltd", "llc", "pte", "co"}
TITLE_SYNONYMS = {"analis": "analyst", "magang": "intern", "internship": "intern", "jr": "junior", "sr": "senior",
                  "staf": "staff", "pengembang": "developer", "insinyur": "engineer"}


def _words(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9+#]+", (text or "").lower())


def company_key(company: str | None) -> str:
    """'PT. Tirta Fintech Indonesia (startup)' dan 'Tirta Fintech Indonesia' → kunci yang sama."""
    without_notes = re.sub(r"\(.*?\)", " ", company or "")
    return " ".join(w for w in _words(without_notes) if w not in COMPANY_NOISE)


def title_key(title: str | None) -> frozenset[str]:
    """Urutan kata & bahasa diabaikan: 'Analis Data Junior' = 'Junior Data Analyst'."""
    return frozenset(TITLE_SYNONYMS.get(w, w) for w in _words(title))


def _location_conflict(a: dict, b: dict) -> bool:
    """Posisi sama di kota berbeda = lowongan berbeda."""
    if "remote" in (a.get("work_mode"), b.get("work_mode")):
        return a.get("work_mode") != b.get("work_mode") and "unknown" not in (a.get("work_mode"), b.get("work_mode"))
    words_a, words_b = set(_words(a.get("location"))), set(_words(b.get("location")))
    return bool(words_a and words_b and not words_a & words_b)


def same_job(a: dict, b: dict) -> bool:
    company, title = company_key(a.get("company")), title_key(a.get("title"))
    return bool(company and title and company == company_key(b.get("company")) and title == title_key(b.get("title"))
                and not _location_conflict(a, b))


def dedup_text(normalized: dict) -> str:
    """Teks yang di-embed: judul + perusahaan + lokasi + syarat wajib (docs/AGENTS.md)."""
    parts = [normalized.get("title"), normalized.get("company"), normalized.get("location"),
             ", ".join(normalized.get("must_have") or [])]
    return " | ".join(p for p in parts if p)


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def is_duplicate(a: dict, b: dict, threshold: float) -> bool:
    """a, b: item dengan `normalized` dan (opsional) `embedding`."""
    if same_job(a["normalized"], b["normalized"]):
        return True
    return bool(a.get("embedding") and b.get("embedding") and cosine(a["embedding"], b["embedding"]) >= threshold)
