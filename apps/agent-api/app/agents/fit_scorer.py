"""Fit Scorer: LLM menjawab penilaian per kriteria (beserta bukti), kode yang menghitung poinnya.

Rubrik lengkap: docs/AGENTS.md → Fit Scorer. Jawaban yang sama selalu menghasilkan skor yang sama.
"""
from app.agents import llm
from app.agents.schemas import FitBreakdown, FitJudgment, FitScore

SKILLS_MAX = 35
SKILL_VALUE = {"terpenuhi": 1.0, "sebagian": 0.5, "belum": 0.0}
SKILLS_UNKNOWN = 15  # lowongan tidak menyebut syarat yang bisa dinilai
LEVELS = ("intern", "junior", "mid", "senior")
LEVEL_POINTS = (20, 10)  # jarak 0 tingkat, 1 tingkat; lebih jauh = 0
LEVEL_UNKNOWN = 10
INTEREST_POINTS = {"inti": 25, "berkaitan": 15, "jauh": 5, "tidak": 0}
LOCATION_POINTS = {"sesuai": 10, "tidak_disebut": 5, "tidak": 0}
LEARNED_NEUTRAL = 5  # tengah-tengah 0–10; bobot -1..1 menggesernya
DEALBREAKER_CAP = 20
INTEREST_CAP = {"jauh": 50, "tidak": 30}  # syarat ringan (mis. cuma Excel) tidak boleh mengangkat bidang yang tidak diminati


def skill_points(judgment: FitJudgment) -> int:
    # "terpenuhi" tanpa bukti dari profil tidak dihitung (guardrail: jangan berasumsi skill yang tidak tertulis).
    values = [SKILL_VALUE[s.status] if s.evidence.strip() else 0.0 for s in judgment.skills if s.status != "abaikan"]
    return round(SKILLS_MAX * sum(values) / len(values)) if values else SKILLS_UNKNOWN


def level_points(level: str | None, profile: dict) -> int:
    wanted = [LEVELS.index(x) for x in (profile.get("expectations") or {}).get("level") or [] if x in LEVELS]
    if level not in LEVELS or not wanted:
        return LEVEL_UNKNOWN
    distance = min(abs(LEVELS.index(level) - w) for w in wanted)
    return LEVEL_POINTS[distance] if distance < len(LEVEL_POINTS) else 0


def location_points(judgment: FitJudgment, work_mode: str | None, profile: dict) -> int:
    modes = (profile.get("location") or {}).get("work_modes") or ["remote"]
    if work_mode == "remote" and "remote" in modes:
        return LOCATION_POINTS["sesuai"]
    return LOCATION_POINTS[judgment.location]


def learned_points(judgment: FitJudgment, weights: dict) -> int:
    shift = sum(float(weights[name]) for name in set(judgment.matched_preferences) if name in weights)
    return round(LEARNED_NEUTRAL * (1 + max(-1.0, min(1.0, shift))))


def compute(judgment: FitJudgment, profile: dict, weights: dict, normalized: dict) -> FitScore:
    breakdown = FitBreakdown(
        skills=skill_points(judgment),
        level=level_points(normalized.get("level"), profile),
        interest=INTEREST_POINTS[judgment.interest],
        location=location_points(judgment, normalized.get("work_mode"), profile),
        learned=learned_points(judgment, weights),
    )
    total = sum(breakdown.model_dump().values())
    cap = DEALBREAKER_CAP if judgment.dealbreaker else INTEREST_CAP.get(judgment.interest, total)
    return FitScore(score=min(total, cap), breakdown=breakdown,
                    reasons=judgment.reasons, missing_info=judgment.missing_info, confidence=judgment.confidence)


async def score(profile: dict, preference_weights: dict, normalized: dict) -> FitScore | None:
    prompt = llm.render(
        "fit_scorer",
        profile=llm.as_json(profile),
        preference_weights=llm.as_json(preference_weights),
        normalized=llm.as_json(normalized),
    )
    judgment = await llm.structured("strong", prompt, FitJudgment)
    return None if judgment is None else compute(judgment, profile, preference_weights, normalized)
