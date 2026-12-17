import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import repo
from app.agents import claim_checker
from app.agents.schemas import (ClaimReview, CoverLetter, CvBullet, CvSuggestion, GapAnalysis, MetRequirement,
                                SentenceVerdict)
from app.graphs import application_kit

PROFILE = {"skills": ["SQL", "Python"], "experiences": ["Magang analis data 6 bulan di PT Contoh"]}


def review(*unsupported_numbers, fix=""):
    """Kit palsu punya 3 kalimat: subjek, isi surat, 1 poin CV. Nomor yang disebut = tidak didukung."""
    return ClaimReview(fix_instructions=fix, verdicts=[
        SentenceVerdict(n=n, is_claim=True, supported=n not in unsupported_numbers,
                        evidence="" if n in unsupported_numbers else "magang analis data", why="tidak ada di profil")
        for n in (1, 2, 3)])


PASSED = review()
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
    answers = iter([review(2, fix="Hapus klaim memimpin tim data"), PASSED])
    fake_llm.on(ClaimReview, lambda p: next(answers))

    result = _run()

    assert result["revisions"] == 1
    assert result["needs_review"] is False
    for schema_name in ("CvSuggestion", "CoverLetter"):  # klaim bisa ada di keduanya → keduanya direvisi
        prompts = [prompt for _, schema, prompt in fake_llm.calls if schema == schema_name]
        assert len(prompts) == 2
        assert "memimpin tim data" not in prompts[0] and "memimpin tim data" in prompts[1]


def test_claim_tetap_gagal_setelah_dua_revisi_ditandai_needs_review(fake_llm, saved):
    fake_llm.on(ClaimReview, lambda p: review(2))

    result = _run()

    assert result["revisions"] == 2
    assert result["needs_review"] is True
    assert result["cover_letter"]["body"] == ""  # kalimat no. 2 ("Isi surat") tidak pernah didukung → dihapus
    assert "dihapus otomatis" in result["failed_step"]
    assert sum(1 for _, schema, _ in fake_llm.calls if schema == "CoverLetter") == 3  # draft awal + 2 revisi


def test_output_llm_tidak_valid_berhenti_dan_needs_review(fake_llm, saved):
    fake_llm.on(GapAnalysis, lambda p: None)

    result = _run()

    assert result["needs_review"] is True
    assert result["failed_step"] == "gap_analysis"
    assert "cover_letter" not in result


def test_aturan_audit_dijalankan_kode():
    numbered = ["Saya magang analis data 6 bulan di PT Contoh.", "Saya ikut kursus online.", "Saya ingin bergabung."]
    source = '{"experiences": ["Magang analis data 6 bulan di PT Contoh"]}'

    def run(*verdicts):
        return claim_checker.verdict(numbered, ClaimReview(verdicts=list(verdicts)), source)

    ok = SentenceVerdict(n=1, is_claim=True, supported=True, evidence="Magang analis data 6 bulan di PT Contoh")
    wish = SentenceVerdict(n=3, is_claim=False, supported=True)
    invented_quote = SentenceVerdict(n=2, is_claim=True, supported=True, evidence="kursus online statistik lanjutan")

    assert run(ok, wish, SentenceVerdict(n=2, is_claim=False, supported=True)).passed
    assert [c.why for c in run(ok, wish).unsupported_claims] == ["kalimat ini tidak diperiksa"]
    assert [c.why for c in run(ok, wish, invented_quote).unsupported_claims] == ["kutipan bukti tidak ditemukan di profil/lowongan"]


def test_surat_dipecah_per_kalimat_termasuk_poin_cv():
    letter = {"subject": "Lamaran Data Analyst", "body": "Saya magang 6 bulan. Mahir SQL.\n\nTerima kasih."}
    cv = {"bullets": [{"original_ref": "x", "rewritten": "Membuat dashboard penjualan mingguan"}]}

    assert claim_checker.sentences(letter, cv) == ["Lamaran Data Analyst", "Saya magang 6 bulan.", "Mahir SQL.", "Terima kasih.",
                                                   "Membuat dashboard penjualan mingguan"]


def test_hapus_kalimat_menjaga_kalimat_lain_dan_poin_cv():
    letter = {"subject": "Lamaran", "body": "Saya magang 6 bulan. Saya ikut kursus online. Terima kasih.\n\nHormat saya"}
    cv = {"bullets": [{"original_ref": "a", "rewritten": "Membuat dashboard"}, {"original_ref": "b", "rewritten": "Memimpin tim"}]}

    new_letter, new_cv = claim_checker.remove_sentences(letter, cv, {"Saya ikut kursus online.", "Memimpin tim"})

    assert new_letter["body"] == "Saya magang 6 bulan. Terima kasih.\n\nHormat saya"
    one_paragraph = {"subject": "x", "body": "Pembuka.\n\nSaya ikut kursus online.\n\nPenutup."}
    assert claim_checker.remove_sentences(one_paragraph, None, {"Saya ikut kursus online."})[0]["body"] == "Pembuka.\n\nPenutup."
    assert [b["rewritten"] for b in new_cv["bullets"]] == ["Membuat dashboard"]
