import asyncio
from datetime import date

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import repo
from app.agents import deduplicator, fit_scorer, ranker, red_flag_checker
from app.agents.schemas import FitBreakdown, FitScore, NormalizedJob, RedFlag
from app.graphs import screen_jobs

TODAY = date(2026, 12, 8)


def normalized(title, company, deadline=None):
    return NormalizedJob(title=title, company=company, location="Jakarta", work_mode="hybrid", level="junior",
                         must_have=["SQL"], deadline=deadline, confidence=0.9)


def fit(score, breakdown=(20, 15, 20, 8, 5)):
    s, l, i, loc, le = breakdown
    return FitScore(score=score, breakdown=FitBreakdown(skills=s, level=l, interest=i, location=loc, learned=le),
                    reasons=["cocok"], confidence=0.8)


# --- agent per agent ---------------------------------------------------------

def test_red_flag_aturan_menaikkan_risiko_walau_llm_bilang_aman():
    llm_result = RedFlag(risk="low", signals=[], explanation="Tampak wajar.")

    result = red_flag_checker.apply_rules(llm_result, "Wajib transfer biaya pendaftaran Rp150.000 dan kirim foto KTP.")

    assert result.risk == "high"
    assert "meminta biaya dari pelamar" in result.signals
    assert "meminta data sensitif di awal" in result.signals


def test_red_flag_teks_normal_tidak_diubah_aturan():
    llm_result = RedFlag(risk="low", signals=[], explanation="")

    assert red_flag_checker.apply_rules(llm_result, "Kirim CV ke hr@contoh.co.id") == llm_result


def test_fit_score_tidak_boleh_melebihi_jumlah_breakdown():
    assert fit_scorer.consistent(fit(95, (20, 10, 10, 5, 5))).score == 50
    assert fit_scorer.consistent(fit(18, (30, 15, 20, 8, 5))).score == 18  # dealbreaker dipertahankan


def test_dedup_dalam_batch_menunjuk_item_unik_pertama():
    vectors = [[1, 0], [0.99, 0.05], [0, 1], [1, 0.01]]

    assert deduplicator.batch_duplicates(vectors, 0.95) == [None, 0, None, 0]


def test_ranker_urut_skor_bonus_deadline_dan_maks_dua_per_perusahaan():
    def item(job_id, company, score, deadline=None):
        return {"job_id": job_id, "normalized": normalized(job_id, company, deadline).model_dump(),
                "fit": fit(score).model_dump(), "red_flag": {"risk": "low"}}

    items = [
        item("a1", "PT A", 80), item("a2", "PT A", 79), item("a3", "PT A", 78),
        item("b1", "PT B", 76, deadline="2026-12-10"),  # +5 → 81, naik ke atas
        {"job_id": "scam", "normalized": normalized("x", "PT X").model_dump(), "red_flag": {"risk": "high"}},
        {"job_id": "rev", "normalized": None, "status": "needs_review"},
    ]

    ranked = ranker.rank(items, TODAY)

    assert [t["job_id"] for t in ranked["top"]] == ["b1", "a1", "a2"]
    assert [c["job_id"] for c in ranked["caution"]] == ["scam"]
    assert ranked["needs_review"] == [{"job_id": "rev", "url": None}]


# --- graph utuh dengan LLM palsu ---------------------------------------------

RAW = {
    "data": "Data Analyst Junior di PT Sinar Data. Syarat SQL. Kirim CV ke hr@sinardata.co.id",
    "data_copy": "[Repost] Junior Data Analyst - PT Sinar Data, butuh SQL",
    "scam": "Admin online, gaji 15 juta, wajib transfer biaya pendaftaran Rp200.000",
    "broken": "%%%",
}


@pytest.fixture
def graph(fake_llm, monkeypatch):
    by_raw = {
        RAW["data"]: normalized("Data Analyst", "PT Sinar Data"),
        RAW["data_copy"]: normalized("Data Analyst", "PT Sinar Data"),
        RAW["scam"]: normalized("Admin Online", "Tidak disebut"),
    }
    fake_llm.on(NormalizedJob, lambda prompt: next((v for k, v in by_raw.items() if k in prompt), None))
    fake_llm.on(RedFlag, lambda prompt: RedFlag(risk="low", signals=[], explanation=""))
    fake_llm.on(FitScore, lambda prompt: fit(68))  # = jumlah breakdown default
    fake_llm.vectors = {"Data Analyst": [1.0, 0.0, 0.0], "Admin Online": [0.0, 1.0, 0.0]}

    saved = {}

    async def save_screening(run_id, items):
        saved["items"] = items
        return {}

    async def nearest_job(vector, days):
        return None

    monkeypatch.setattr(repo, "save_screening", save_screening)
    monkeypatch.setattr(repo, "nearest_job", nearest_job)
    return screen_jobs.build(InMemorySaver()), saved


def test_screen_jobs_ranking_duplikat_hati_hati_dan_needs_review(graph):
    compiled, saved = graph
    items = [{"source": "email", "url": f"https://contoh.id/{k}", "raw": v} for k, v in RAW.items()]
    state = {"items": items, "profile": {"skills": ["SQL"]}, "preference_weights": {}}

    result = asyncio.run(compiled.ainvoke(state, {"configurable": {"thread_id": "t", "api_run_id": "r"}}))

    ranked = result["ranked"]
    assert [t["title"] for t in ranked["top"]] == ["Data Analyst"]
    assert ranked["top"][0]["score"] == 68
    assert [c["title"] for c in ranked["caution"]] == ["Admin Online"]  # aturan red flag → high
    assert len(ranked["needs_review"]) == 1
    assert ranked["counts"] == {"total": 4, "duplicates": 1, "scored": 1}
    assert len(saved["items"]) == 4
    assert set(result) == {"ranked"}  # embedding & teks mentah tidak ikut ke output run


def test_screen_jobs_tanpa_profil_gagal_dengan_pesan_jelas(fake_llm, monkeypatch):
    async def empty():
        return {}

    monkeypatch.setattr(repo, "load_profile", empty)
    compiled = screen_jobs.build(InMemorySaver())

    with pytest.raises(ValueError, match="profil kosong"):
        asyncio.run(compiled.ainvoke({"items": []}, {"configurable": {"thread_id": "t"}}))


def test_embedding_gagal_batch_tetap_dinilai(graph, monkeypatch):
    compiled, _ = graph

    async def broken(texts):
        raise RuntimeError("provider embedding mati")

    monkeypatch.setattr("app.agents.llm.embed", broken)
    state = {"items": [{"source": "email", "url": "u", "raw": RAW["data"]}], "profile": {"skills": ["SQL"]},
             "preference_weights": {}}

    result = asyncio.run(compiled.ainvoke(state, {"configurable": {"thread_id": "e"}}))

    assert len(result["ranked"]["top"]) == 1


def test_ranker_membuang_lowongan_yang_deadline_nya_lewat():
    item = {"job_id": "old", "normalized": normalized("x", "PT X", "2026-12-07").model_dump(), "fit": fit(68).model_dump()}

    assert ranker.rank([item], TODAY)["top"] == []


def test_kiriman_manual_tetap_dinilai_walau_mirip_lowongan_lama(graph, monkeypatch):
    compiled, _ = graph

    async def nearest_job(vector, days):
        return "lama", 0.99

    monkeypatch.setattr(repo, "nearest_job", nearest_job)

    def top(source):
        state = {"items": [{"source": source, "url": "u", "raw": RAW["data"]}], "profile": {"skills": ["SQL"]},
                 "preference_weights": {}}
        return asyncio.run(compiled.ainvoke(state, {"configurable": {"thread_id": source}}))["ranked"]["top"]

    assert len(top("telegram")) == 1
    assert top("email-alert") == []
