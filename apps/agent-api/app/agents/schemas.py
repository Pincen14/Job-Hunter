"""Output terstruktur tiap agent LLM (docs/AGENTS.md, docs/PROMPTS.md). Pydantic menolak output yang tidak sesuai."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Salary(BaseModel):
    min: int | None = None
    max: int | None = None
    currency: str | None = "IDR"


class NormalizedJob(BaseModel):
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


class RedFlag(BaseModel):
    risk: Literal["low", "medium", "high"]
    signals: list[str] = []
    explanation: str = ""


class FitBreakdown(BaseModel):
    skills: int = Field(ge=0, le=35)
    level: int = Field(ge=0, le=20)
    interest: int = Field(ge=0, le=25)
    location: int = Field(ge=0, le=10)
    learned: int = Field(ge=0, le=10)


class FitScore(BaseModel):
    score: int = Field(ge=0, le=100)
    breakdown: FitBreakdown
    reasons: list[str] = Field(min_length=1, max_length=3)
    missing_info: list[str] = []
    confidence: float = Field(ge=0, le=1)


class MetRequirement(BaseModel):
    requirement: str
    evidence: str


class PartialRequirement(BaseModel):
    requirement: str
    note: str


class GapAnalysis(BaseModel):
    met: list[MetRequirement] = []
    partial: list[PartialRequirement] = []
    missing: list[str] = []
    talking_points: list[str] = []


class CvBullet(BaseModel):
    original_ref: str
    rewritten: str


class CvSuggestion(BaseModel):
    bullets: list[CvBullet] = []
    keywords: list[str] = []
    section_order: list[str] = []
    notes: str = ""


class CoverLetter(BaseModel):
    subject: str
    body: str


class UnsupportedClaim(BaseModel):
    claim: str
    why: str


class ClaimCheck(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    unsupported_claims: list[UnsupportedClaim] = []
    passed: bool = Field(alias="pass")
    fix_instructions: str = ""


class Pattern(BaseModel):
    pattern: str
    examples: list[str] = []


class PreferenceProposal(BaseModel):
    patterns: list[Pattern] = []
    proposed_weights: dict[str, float] = {}
    message_to_user: str
