"""Cover Letter Writer: draft 250–350 kata, personal & jujur; mengikuti catatan revisi dari Claim Checker."""
from app.agents import llm
from app.agents.schemas import CoverLetter


async def write(profile: dict, gap: dict, normalized: dict, revision_note: str = "") -> CoverLetter | None:
    prompt = llm.render("cover_letter_writer", profile=llm.as_json(profile), gap=llm.as_json(gap),
                        normalized=llm.as_json(normalized), revision_note=revision_note or "-")
    return await llm.structured("strong", prompt, CoverLetter)
