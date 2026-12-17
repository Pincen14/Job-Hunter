"""Claim Checker: audit kejujuran dokumen lamaran, kalimat demi kalimat.

Kode memecah dokumen jadi kalimat bernomor; LLM wajib menilai SETIAP nomor (kalimat yang tidak dinilai dianggap gagal).
Klaim lolos hanya jika LLM menyatakan didukung DAN kutipan buktinya benar-benar ada di profil/lowongan.
"""
import json
import re

from app.agents import cover_letter_writer, llm
from app.agents.schemas import ClaimCheck, ClaimReview, CoverLetter, CvSuggestion, UnsupportedClaim

MIN_EVIDENCE_OVERLAP = 0.7  # porsi kata kutipan yang harus ada di sumber (toleransi parafrase kecil)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"\w+", text.lower()) if len(w) >= 3]


def sentences(cover_letter: CoverLetter | dict, cv: CvSuggestion | dict | None) -> list[str]:
    letter = CoverLetter.model_validate(cover_letter)
    bullets = [b.rewritten for b in CvSuggestion.model_validate(cv).bullets] if cv else []
    parts = [letter.subject]
    for paragraph in letter.body.split("\n"):
        parts += _SENTENCE_END.split(paragraph.strip())
    return [s.strip() for s in parts + bullets if _words(s)]  # klaim pendek ("Mahir SQL.") tetap diperiksa


def evidence_found(evidence: str, source_words: set[str]) -> bool:
    words = _words(evidence)
    return bool(words) and sum(w in source_words for w in words) / len(words) >= MIN_EVIDENCE_OVERLAP


def verdict(numbered: list[str], review: ClaimReview, source: str) -> ClaimCheck:
    source_words = set(_words(source))
    by_number = {v.n: v for v in review.verdicts}
    unsupported = []
    for n, sentence in enumerate(numbered, 1):
        v = by_number.get(n)
        if v is None:
            unsupported.append(UnsupportedClaim(claim=sentence, why="kalimat ini tidak diperiksa"))
        elif not v.is_claim:
            continue
        elif not v.supported:
            unsupported.append(UnsupportedClaim(claim=sentence, why=v.why or "tidak didukung profil"))
        elif not evidence_found(v.evidence, source_words):
            unsupported.append(UnsupportedClaim(claim=sentence, why="kutipan bukti tidak ditemukan di profil/lowongan"))
    fix = review.fix_instructions or "Hapus atau ganti kalimat yang tidak didukung profil."
    return ClaimCheck(unsupported_claims=unsupported, passed=not unsupported, fix_instructions=fix if unsupported else "")


def remove_sentences(cover_letter: dict, cv: dict | None, flagged: set[str]) -> tuple[dict, dict | None]:
    """Buang kalimat surat & poin CV yang ditandai (teksnya persis hasil `sentences`)."""
    body = cover_letter["body"]
    for sentence in flagged:
        body = body.replace(sentence, "")
    body = re.sub(r"[ \t]{2,}", " ", body)
    body = re.sub(r" +\n", "\n", body)
    body = re.sub(r"\n{3,}", "\n\n", body)  # paragraf yang kosong setelah kalimatnya dihapus
    letter = {**cover_letter, "body": body.strip()}
    if cv:
        cv = {**cv, "bullets": [b for b in cv.get("bullets", []) if b["rewritten"].strip() not in flagged]}
    return letter, cv


async def check(profile: dict, normalized: dict, cover_letter: CoverLetter | dict, cv: CvSuggestion | dict | None) -> ClaimCheck | None:
    verbatim = cover_letter_writer.experiences(profile)
    # baris pengalaman ditempel kode persis dari profil → pasti jujur, tidak perlu dinilai LLM
    numbered = [s for s in sentences(cover_letter, cv) if not any(s.removeprefix("- ") in e for e in verbatim)]
    if not numbered:
        return ClaimCheck(unsupported_claims=[], passed=True, fix_instructions="")
    document = "\n".join(f"[{n}] {s}" for n, s in enumerate(numbered, 1))
    prompt = llm.render("claim_checker", profile=llm.as_json(profile), normalized=llm.as_json(normalized),
                        document=document)
    review = await llm.structured("strong", prompt, ClaimReview)
    if review is None:
        return None
    return verdict(numbered, review, json.dumps([profile, normalized], ensure_ascii=False))
