"""Claim Checker: daftar SEMUA klaim di dokumen lamaran beserta kutipan sumbernya. Klaim tanpa kutipan = tidak didukung.

LLM diminta mencari bukti tiap klaim, bukan menjawab "lolos atau tidak": versi lama meloloskan fakta karangan.
"""
from app.agents import llm
from app.agents.schemas import ClaimCheck, ClaimReview, CoverLetter, CvSuggestion, UnsupportedClaim


def document_text(cover_letter: CoverLetter | dict, cv: CvSuggestion | dict | None) -> str:
    letter = CoverLetter.model_validate(cover_letter)
    bullets = CvSuggestion.model_validate(cv).bullets if cv else []
    cv_text = "\n".join(f"- {b.rewritten}" for b in bullets)
    return f"COVER LETTER\n{letter.subject}\n\n{letter.body}\n\nSARAN POIN CV\n{cv_text}"


def verdict(review: ClaimReview) -> ClaimCheck:
    unsupported = [UnsupportedClaim(claim=c.claim, why=c.why or "tidak ada kutipan pendukung")
                   for c in review.claims if not c.supported or not c.evidence.strip()]
    return ClaimCheck(unsupported_claims=unsupported, passed=not unsupported,
                      fix_instructions=review.fix_instructions if unsupported else "")


async def check(profile: dict, normalized: dict, document: str) -> ClaimCheck | None:
    prompt = llm.render("claim_checker", profile=llm.as_json(profile), normalized=llm.as_json(normalized),
                        document=document)
    review = await llm.structured("strong", prompt, ClaimReview)
    return None if review is None or not review.claims else verdict(review)
