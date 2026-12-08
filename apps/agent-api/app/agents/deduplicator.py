"""Deduplicator: satu lowongan = satu kemunculan, walau diposting di banyak portal (embedding + pgvector)."""
import math


def dedup_text(normalized: dict) -> str:
    """Teks yang di-embed: judul + perusahaan + lokasi + syarat wajib (docs/AGENTS.md)."""
    parts = [normalized.get("title"), normalized.get("company"), normalized.get("location"),
             ", ".join(normalized.get("must_have") or [])]
    return " | ".join(p for p in parts if p)


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def batch_duplicates(vectors: list[list[float]], threshold: float) -> list[int | None]:
    """Untuk tiap vektor: indeks item unik sebelumnya di batch yang sama jika mirip ≥ threshold, else None."""
    # ponytail: O(n²) dalam satu batch; cukup untuk ratusan lowongan per hari.
    result: list[int | None] = []
    for i, vector in enumerate(vectors):
        match = next((j for j in range(i) if result[j] is None and cosine(vector, vectors[j]) >= threshold), None)
        result.append(match)
    return result
