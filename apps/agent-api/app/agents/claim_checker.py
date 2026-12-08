"""Claim Checker: pecah dokumen lamaran jadi klaim, cocokkan tiap klaim dengan profil."""
from app.agents import llm
from app.agents.schemas import ClaimCheck, CoverLetter, CvSuggestion


def document_text(cover_letter: CoverLetter | dict, cv: CvSuggestion | dict | None) -> str:
    letter = CoverLetter.model_validate(cover_letter)
    bullets = CvSuggestion.model_validate(cv).bullets if cv else []
    cv_text = "\n".join(f"- {b.rewritten}" for b in bullets)
    return f"COVER LETTER\n{letter.subject}\n\n{letter.body}\n\nSARAN POIN CV\n{cv_text}"


async def check(profile: dict, document: str) -> ClaimCheck | None:
    prompt = llm.render("claim_checker", profile=llm.as_json(profile), document=document)
    return await llm.structured("fast", prompt, ClaimCheck)
