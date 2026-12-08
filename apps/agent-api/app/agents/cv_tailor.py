"""CV Tailor: pilih & tulis ulang poin pengalaman yang relevan. Hanya fakta dari profil."""
from app.agents import llm
from app.agents.schemas import CvSuggestion


async def tailor(profile: dict, gap: dict, normalized: dict, revision_note: str = "") -> CvSuggestion | None:
    prompt = llm.render("cv_tailor", profile=llm.as_json(profile), gap=llm.as_json(gap),
                        normalized=llm.as_json(normalized))
    if revision_note:  # prompt CV di PROMPTS.md tidak punya slot revisi; catatan dari Claim Checker ditambahkan di akhir
        prompt += f"\n\nCatatan revisi (wajib diikuti):\n{revision_note}"
    return await llm.structured("strong", prompt, CvSuggestion)
