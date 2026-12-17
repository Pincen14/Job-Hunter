"""Cover Letter Writer (hybrid): LLM menulis pembuka & penutup, bagian pengalaman disusun kode dari kalimat profil
apa adanya — bagian yang paling rawan dikarang tidak pernah ditulis ulang oleh LLM."""
from app.agents import llm
from app.agents.schemas import CoverLetter, CoverLetterDraft

MAX_EXPERIENCES = 3


def _as_text(experience) -> str:
    if isinstance(experience, dict):  # profil terstruktur: {"role": ..., "desc": ...} → "role: desc"
        return ": ".join(str(v).strip() for v in experience.values() if v)
    return str(experience).strip()


def experiences(profile: dict) -> list[str]:
    return [t for t in map(_as_text, profile.get("experiences") or []) if t]


def assemble(draft: CoverLetterDraft, profile: dict) -> CoverLetter:
    pool = experiences(profile)
    valid = [n for n in dict.fromkeys(draft.experience_numbers) if 1 <= n <= len(pool)]
    picked = valid[:MAX_EXPERIENCES] or list(range(1, min(len(pool), MAX_EXPERIENCES) + 1))
    lines = [draft.experience_intro.strip(), *(f"- {pool[n - 1]}" for n in picked)] if picked else []
    experience_block = "\n".join(line for line in lines if line)
    parts = [draft.opening.strip(), experience_block, draft.closing.strip()]
    return CoverLetter(subject=draft.subject.strip(), body="\n\n".join(p for p in parts if p))


async def write(profile: dict, gap: dict, normalized: dict, revision_note: str = "") -> CoverLetter | None:
    numbered = "\n".join(f"{n}. {e}" for n, e in enumerate(experiences(profile), 1)) or "-"
    prompt = llm.render("cover_letter_writer", profile=llm.as_json(profile), experiences=numbered,
                        gap=llm.as_json(gap), normalized=llm.as_json(normalized), revision_note=revision_note or "-")
    draft = await llm.structured("strong", prompt, CoverLetterDraft)
    return None if draft is None else assemble(draft, profile)
