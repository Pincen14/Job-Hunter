"""Gap Analyst: syarat lowongan vs profil → terpenuhi (dengan bukti), sebagian, belum."""
from app.agents import llm
from app.agents.schemas import GapAnalysis


async def analyze(profile: dict, normalized: dict) -> GapAnalysis | None:
    prompt = llm.render("gap_analyst", profile=llm.as_json(profile), normalized=llm.as_json(normalized))
    return await llm.structured("strong", prompt, GapAnalysis)
