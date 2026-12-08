"""Fit Scorer: nilai kecocokan lowongan vs profil dengan rubric tetap (total 100)."""
from app.agents import llm
from app.agents.schemas import FitScore


def consistent(result: FitScore) -> FitScore:
    # Skor tidak boleh melebihi jumlah breakdown. Dealbreaker (skor ≤ 20) tetap berlaku karena diambil yang lebih kecil.
    total = sum(result.breakdown.model_dump().values())
    return result.model_copy(update={"score": min(result.score, total)})


async def score(profile: dict, preference_weights: dict, normalized: dict) -> FitScore | None:
    prompt = llm.render(
        "fit_scorer",
        profile=llm.as_json(profile),
        preference_weights=llm.as_json(preference_weights),
        normalized=llm.as_json(normalized),
    )
    result = await llm.structured("strong", prompt, FitScore)
    return None if result is None else consistent(result)
