"""Normalizer: teks lowongan acak → data terstruktur. Field yang tidak tertulis = null/unknown."""
from app.agents import llm
from app.agents.schemas import NormalizedJob


async def normalize(raw_text: str) -> NormalizedJob | None:
    return await llm.structured("fast", llm.render("normalizer", raw_text=raw_text), NormalizedJob)
