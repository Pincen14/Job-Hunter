"""Output terstruktur tiap agent LLM (docs/AGENTS.md, docs/PROMPTS.md). Pydantic menolak output yang tidak sesuai."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _drop_defaults(schema: dict) -> None:
    for prop in schema.get("properties", {}).values():
        prop.pop("default", None)


class LLMOutput(BaseModel):
    """Skema yang dikirim ke provider harus patuh strict mode (Groq/OpenAI): tanpa `default`, tanpa dict bebas.
    Nilai bawaan tetap berlaku saat memvalidasi jawaban."""
    model_config = ConfigDict(json_schema_extra=_drop_defaults)


class Salary(LLMOutput):
    min: int | None = None
    max: int | None = None
    currency: str | None = "IDR"


NOT_STATED = {"", "unknown", "null", "none", "n/a", "-", "tidak disebut", "tidak disebutkan"}


class NormalizedJob(LLMOutput):
    title: str | None
    company: str | None
    location: str | None
    work_mode: Literal["onsite", "hybrid", "remote", "unknown"]
    level: Literal["intern", "junior", "mid", "senior", "unknown"]
    salary: Salary = Salary()
    must_have: list[str] = []
    nice_to_have: list[str] = []
    deadline: str | None = Field(None, description="Tanggal ISO YYYY-MM-DD atau null")
    apply_method: str | None = None
    confidence: float = Field(ge=0, le=1)

    @field_validator("title", "company", "location", "deadline", "apply_method")
    @classmethod
    def _unknown_is_null(cls, value: str | None) -> str | None:
        return None if (value or "").strip().lower() in NOT_STATED else value


class RedFlag(LLMOutput):
    risk: Literal["low", "medium", "high"]
    signals: list[str] = []
    explanation: str = ""


class SkillCheck(LLMOutput):
    skill: str
    status: Literal["terpenuhi", "sebagian", "belum", "abaikan"]
    evidence: str = ""


class FitJudgment(LLMOutput):
    """Jawaban LLM; poinnya dihitung fit_scorer.compute."""
    skills: list[SkillCheck] = []
    interest: Literal["inti", "berkaitan", "jauh", "tidak"]
    location: Literal["sesuai", "tidak", "tidak_disebut"]
    matched_preferences: list[str] = []
    dealbreaker: str | None = None
    reasons: list[str] = Field(min_length=1, max_length=3)
    missing_info: list[str] = []
    confidence: float = Field(ge=0, le=1)


class FitBreakdown(LLMOutput):
    skills: int = Field(ge=0, le=35)
    level: int = Field(ge=0, le=20)
    interest: int = Field(ge=0, le=25)
    location: int = Field(ge=0, le=10)
    learned: int = Field(ge=0, le=10)


class FitScore(LLMOutput):
    score: int = Field(ge=0, le=100)
    breakdown: FitBreakdown
    reasons: list[str] = Field(min_length=1, max_length=3)
    missing_info: list[str] = []
    confidence: float = Field(ge=0, le=1)


class MetRequirement(LLMOutput):
    requirement: str
    evidence: str


class PartialRequirement(LLMOutput):
    requirement: str
    note: str


class GapAnalysis(LLMOutput):
    met: list[MetRequirement] = []
    partial: list[PartialRequirement] = []
    missing: list[str] = []
    talking_points: list[str] = []


class CvBullet(LLMOutput):
    original_ref: str
    rewritten: str


class CvSuggestion(LLMOutput):
    bullets: list[CvBullet] = []
    keywords: list[str] = []
    section_order: list[str] = []
    notes: str = ""


class CoverLetter(LLMOutput):
    subject: str
    body: str


class CoverLetterDraft(LLMOutput):
    """Bagian yang ditulis LLM; pengalaman dipilih per nomor dan ditempel kode apa adanya dari profil."""
    subject: str
    opening: str
    experience_intro: str
    experience_numbers: list[int]
    closing: str


class UnsupportedClaim(LLMOutput):
    claim: str
    why: str


class SentenceVerdict(LLMOutput):
    n: int
    is_claim: bool
    supported: bool
    evidence: str = ""
    why: str = ""


class ClaimReview(LLMOutput):
    """Jawaban LLM per nomor kalimat; lolos/tidaknya ditentukan claim_checker.verdict."""
    verdicts: list[SentenceVerdict] = []
    fix_instructions: str = ""


class ClaimCheck(LLMOutput):
    model_config = ConfigDict(populate_by_name=True)

    unsupported_claims: list[UnsupportedClaim] = []
    passed: bool = Field(alias="pass")
    fix_instructions: str = ""


class Pattern(LLMOutput):
    pattern: str
    examples: list[str] = []


class WeightChange(LLMOutput):
    dimension: str
    weight: float


class PreferenceProposal(LLMOutput):
    patterns: list[Pattern] = []
    proposed_weights: list[WeightChange] = []
    message_to_user: str
