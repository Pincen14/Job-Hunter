import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import repo
from app.agents import claim_checker
from app.agents.schemas import (ClaimReview, CoverLetter, CvBullet, CvSuggestion, GapAnalysis, MetRequirement,
                                ReviewedClaim)
from app.graphs import application_kit

PROFILE = {"skills": ["SQL", "Python"], "experiences": ["Magang analis data 6 bulan di PT Contoh"]}
TRUE_CLAIM = ReviewedClaim(claim="menguasai SQL", evidence="SQL", supported=True)
FALSE_CLAIM = ReviewedClaim(claim="memimpin tim data", supported=False, why="profil hanya menyebut magang")
PASSED = ClaimReview(claims=[TRUE_CLAIM])
JOB = {"title": "Data Analyst", "company": "PT Sinar Data", "must_have": ["SQL"]}


@pytest.fixture
def saved(fake_llm, monkeypatch):
    fake_llm.on(GapAnalysis, lambda p: GapAnalysis(met=[MetRequirement(requirement="SQL", evidence="skills")]))
    fake_llm.on(CvSuggestion, lambda p: CvSuggestion(bullets=[CvBullet(original_ref="exp0", rewritten="Menganalisis data")]))
    fake_llm.on(CoverLetter, lambda p: CoverLetter(subject="Lamaran Data Analyst", body="Isi surat"))
    store = {}

    async def save_kit(job_id, kit):
        store[job_id] = kit

    monkeypatch.setattr(repo, "save_kit", save_kit)
    return store


def _run(job_id="job-1"):
    graph = application_kit.build(InMemorySaver())
    state = {"job_id": job_id, "profile": PROFILE, "normalized": JOB}
    return asyncio.run(graph.ainvoke(state, {"configurable": {"thread_id": job_id}}))


def test_kit_lolos_claim_check_tanpa_revisi(fake_llm, saved):
    fake_llm.on(ClaimReview, lambda p: PASSED)

    result = _run()

    assert result["needs_review"] is False
    assert result["revisions"] == 0
    assert result["cover_letter"]["subject"] == "Lamaran Data Analyst"
    assert saved["job-1"]["claim_check"]["pass"] is True


def test_claim_gagal_direvisi_dengan_catatan_lalu_lolos(fake_llm, saved):
    answers = iter([ClaimReview(claims=[TRUE_CLAIM, FALSE_CLAIM], fix_instructions="Hapus klaim memimpin tim"), PASSED])
    fake_llm.on(ClaimReview, lambda p: next(answers))

    result = _run()

    assert result["revisions"] == 1
    assert result["needs_review"] is False
    for schema_name in ("CvSuggestion", "CoverLetter"):  # klaim bisa ada di keduanya → keduanya direvisi
        prompts = [prompt for _, schema, prompt in fake_llm.calls if schema == schema_name]
        assert len(prompts) == 2
        assert "memimpin tim data" not in prompts[0] and "memimpin tim data" in prompts[1]


def test_claim_tetap_gagal_setelah_dua_revisi_ditandai_needs_review(fake_llm, saved):
    fake_llm.on(ClaimReview, lambda p: ClaimReview(claims=[FALSE_CLAIM]))

    result = _run()

    assert result["revisions"] == 2
    assert result["needs_review"] is True
    assert sum(1 for _, schema, _ in fake_llm.calls if schema == "CoverLetter") == 3  # draft awal + 2 revisi


def test_output_llm_tidak_valid_berhenti_dan_needs_review(fake_llm, saved):
    fake_llm.on(GapAnalysis, lambda p: None)

    result = _run()

    assert result["needs_review"] is True
    assert result["failed_step"] == "gap_analysis"
    assert "cover_letter" not in result


def test_klaim_tanpa_kutipan_tidak_lolos_walau_llm_bilang_didukung():
    review = ClaimReview(claims=[TRUE_CLAIM, ReviewedClaim(claim="ikut kursus online", evidence=" ", supported=True)])

    result = claim_checker.verdict(review)

    assert result.passed is False
    assert [c.claim for c in result.unsupported_claims] == ["ikut kursus online"]


def test_audit_tanpa_satu_pun_klaim_dianggap_gagal(fake_llm, saved):
    fake_llm.on(ClaimReview, lambda p: ClaimReview(claims=[]))  # dokumen lamaran pasti memuat klaim

    assert _run()["failed_step"] == "claim_checker"
