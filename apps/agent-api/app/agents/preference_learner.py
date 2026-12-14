"""Preference Learner: baca keputusan seminggu → usulan bobot baru (berlaku hanya setelah disetujui)."""
from app.agents import llm
from app.agents.schemas import PreferenceProposal

MIN_DECISIONS = 15  # docs/PROMPTS.md: kurang dari ini → jangan usulkan perubahan
WEIGHT_LIMIT = 1.0


def clamp_weights(weights: dict[str, float]) -> dict[str, float]:
    return {k: max(-WEIGHT_LIMIT, min(WEIGHT_LIMIT, float(v))) for k, v in weights.items()}


async def propose(current_weights: dict, feedback: list[dict]) -> dict | None:
    """{patterns, proposed_weights: {dimensi: bobot}, message_to_user}; None jika LLM gagal."""
    prompt = llm.render("preference_learner", preference_weights=llm.as_json(current_weights),
                        feedback=llm.as_json(feedback))
    result = await llm.structured("strong", prompt, PreferenceProposal)
    if result is None:
        return None
    weights = clamp_weights({w.dimension: w.weight for w in result.proposed_weights})
    return {**result.model_dump(), "proposed_weights": weights}
