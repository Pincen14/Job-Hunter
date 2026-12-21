import asyncio
from datetime import date

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import repo
from app.agents import deduplicator, fit_scorer, ranker, red_flag_checker
from app.agents.schemas import FitBreakdown, FitJudgment, FitScore, NormalizedJob, RedFlag, SkillCheck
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

def test_red_flag_aturan_menangkap_permintaan_uang_dan_data_yang_dilewatkan_llm():
    llm_result = RedFlag(risk="low", signals=[], explanation="")

    result = red_flag_checker.apply_rules(llm_result, "Wajib transfer biaya pendaftaran Rp150.000 dan kirim foto KTP.")

    assert result.risk == "high"
    assert result.signals == ["ada permintaan biaya ke pelamar", "ada permintaan data sensitif di awal"]
    assert "Pastikan dulu" in result.explanation


def test_red_flag_teks_normal_tidak_diubah_aturan():
    llm_result = RedFlag(risk="low", signals=[], explanation="")

    assert red_flag_checker.apply_rules(llm_result, "Gaji Rp15.000.000. Kirim CV ke hr@contoh.co.id") == llm_result


@pytest.mark.parametrize("text", [
    "Proses rekrutmen tidak memungut biaya pendaftaran dalam bentuk apa pun.",
    "Pendaftaran gratis, tanpa biaya administrasi.",
    "Dokumen seperti scan KTP dan NPWP baru diminta pada tahap penandatanganan kontrak.",
])
def test_red_flag_aturan_tidak_menuduh_kalimat_penyangkalan_atau_tahap_kontrak(text):
    llm_result = RedFlag(risk="low", signals=[], explanation="")

    assert red_flag_checker.apply_rules(llm_result, text) == llm_result


@pytest.mark.parametrize("text", [
    "Tidak ada biaya pendaftaran, hanya biaya pelatihan Rp750.000 yang dibayar setelah lolos.",
    "Lowongan tanpa pengalaman wajib bayar biaya pelatihan Rp500.000.",
    "Kualifikasi:\n- Tanpa pengalaman\n- Transfer Rp 150.000 untuk seragam",
    "Pelatihan gratis biaya seragam Rp 200.000 dibayar di awal",
    "Lowongan tanpa syarat bayar Rp 100.000 untuk ID card",
    "Proses tidak ribet cukup transfer Rp 50.000",
])
def test_red_flag_penyangkalan_tidak_menutupi_permintaan_biaya(text):
    assert red_flag_checker.rule_signals(text) == ["ada permintaan biaya ke pelamar"]


@pytest.mark.parametrize("text", [
    "Ini bukan penipuan, kirim foto KTP Anda.",
    "Kirim foto KTP sekarang agar setelah diterima gaji langsung cair.",
    "Daftar sekarang, kirim kode OTP untuk proses onboarding.",
    "Kode OTP baru diminta pada tahap penandatanganan kontrak.",
])
def test_red_flag_permintaan_data_sensitif_tetap_tertangkap(text):
    assert red_flag_checker.rule_signals(text) == ["ada permintaan data sensitif di awal"]


def judge(skills=(("terpenuhi", "SQL"),), **changes):
    checks = [SkillCheck(skill=f"s{i}", status=status, evidence=evidence) for i, (status, evidence) in enumerate(skills)]
    return FitJudgment(**{"skills": checks, "interest": "inti", "location": "sesuai", "reasons": ["cocok"],
                          "confidence": 0.8, **changes})


PROFILE = {"skills": ["SQL"], "expectations": {"level": ["intern", "junior"]}, "location": {"work_modes": ["remote", "hybrid"]}}


def test_rubrik_lowongan_ideal_dan_dealbreaker():
    job = {"level": "junior", "work_mode": "hybrid"}

    assert fit_scorer.compute(judge(), PROFILE, {}, job).score == 35 + 20 + 25 + 10 + 5
    assert fit_scorer.compute(judge(dealbreaker="sales"), PROFILE, {}, job).score == 20
    assert fit_scorer.compute(judge(interest="jauh"), PROFILE, {}, job).score == 50
    assert fit_scorer.compute(judge(interest="tidak"), PROFILE, {}, job).score == 30


@pytest.mark.parametrize("skills, points", [
    ([("terpenuhi", "SQL"), ("belum", "")], 18),
    ([("terpenuhi", "SQL"), ("sebagian", "Excel")], 26),
    ([("terpenuhi", "")], 0),  # mengaku terpenuhi tanpa bukti dari profil
    ([("terpenuhi", "SQL"), ("abaikan", "")], 35),
    ([("abaikan", "")], 15),
    ([], 15),
])
def test_rubrik_skill(skills, points):
    assert fit_scorer.skill_points(judge(skills)) == points


@pytest.mark.parametrize("level, points", [("intern", 20), ("junior", 20), ("mid", 10), ("senior", 0), ("unknown", 10)])
def test_rubrik_level(level, points):
    assert fit_scorer.level_points(level, PROFILE) == points


def test_rubrik_lokasi_dan_preferensi():
    assert fit_scorer.location_points(judge(location="tidak"), "remote", PROFILE) == 10
    assert fit_scorer.location_points(judge(location="tidak"), "onsite", PROFILE) == 0
    weights = {"sales": -1.0, "fintech": 0.6}
    assert fit_scorer.learned_points(judge(matched_preferences=["sales"]), weights) == 0
    assert fit_scorer.learned_points(judge(matched_preferences=["fintech"]), weights) == 8
    assert fit_scorer.learned_points(judge(matched_preferences=["karangan"]), weights) == 5


def job(title, company, location="Jakarta", mode="hybrid"):
    return {"title": title, "company": company, "location": location, "work_mode": mode}


@pytest.mark.parametrize("a, b, same", [
    (job("Junior Data Analyst", "PT Sinar Data"), job("Data Analyst (Junior)", "Sinar Data", "Jakarta Selatan"), True),
    (job("Analis Data Junior", "Kas Kecil (startup fintech)"), job("Junior Data Analyst", "Kas Kecil"), True),
    (job("Data Scientist Junior", "PT. Tirta Fintech", None, "remote"), job("Junior Data Scientist", "Tirta Fintech", "Indonesia", "remote"), True),
    (job("Data Analyst", "PT A", "Jakarta"), job("Data Analyst", "PT A", "Surabaya"), False),
    (job("Data Analyst", "PT A"), job("Senior Data Analyst", "PT A"), False),
    (job("Data Analyst", "PT A"), job("Data Analyst", "PT B"), False),
    (job("Data Analyst", None), job("Data Analyst", None), False),  # perusahaan tidak disebut: jangan disamakan
])
def test_dedup_berdasarkan_nama(a, b, same):
    assert deduplicator.same_job(a, b) is same


def test_dedup_berdasarkan_makna():
    a = {"normalized": job("Data Analyst", "PT A"), "embedding": [1.0, 0.0]}
    b = {"normalized": job("Reporting Specialist", "PT A"), "embedding": [0.99, 0.05]}

    assert deduplicator.is_duplicate(a, b, 0.95)
    assert not deduplicator.is_duplicate(a, {**b, "embedding": None}, 0.95)


def test_batas_per_perusahaan_mengabaikan_pt():
    names = ["PT Tirta", "Tirta", "PT. Tirta"]
    items = [{"job_id": n, "normalized": normalized(f"Posisi {i}", n).model_dump(), "fit": fit(80).model_dump()}
             for i, n in enumerate(names)]

    assert len(ranker.rank(items, TODAY)["top"]) == 2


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
    fake_llm.on(FitJudgment, lambda prompt: judge())
    fake_llm.vectors = {"Data Analyst": [1.0, 0.0, 0.0], "Admin Online": [0.0, 1.0, 0.0]}

    saved = {}

    async def save_screening(run_id, items):
        saved["items"] = items
        return {}

    async def nearest_job(vector, days):
        return None

    async def recent_jobs(days):
        return []

    monkeypatch.setattr(repo, "recent_jobs", recent_jobs)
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
    assert ranked["top"][0]["score"] == 35 + 10 + 25 + 10 + 5  # profil tes tanpa preferensi level → 10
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


def test_tanpa_embedding_duplikat_tetap_tertangkap_di_batch_dan_database(graph, monkeypatch):
    compiled, _ = graph

    async def broken(texts):
        raise RuntimeError("EMBEDDING_MODEL belum dikonfigurasi")

    async def recent_jobs(days):
        return [{"id": "lama", "normalized": normalized("Data Analyst", "Sinar Data").model_dump()}]

    monkeypatch.setattr("app.agents.llm.embed", broken)
    items = [{"source": "email", "url": k, "raw": RAW[k]} for k in ("data", "data_copy")]
    state = {"items": items, "profile": {"skills": ["SQL"]}, "preference_weights": {}}

    counts = asyncio.run(compiled.ainvoke(state, {"configurable": {"thread_id": "b1"}}))["ranked"]["counts"]
    assert counts["duplicates"] == 1

    monkeypatch.setattr(repo, "recent_jobs", recent_jobs)
    counts = asyncio.run(compiled.ainvoke(state, {"configurable": {"thread_id": "b2"}}))["ranked"]["counts"]
    assert counts["duplicates"] == 2


def test_lowongan_tanpa_judul_masuk_needs_review(graph, fake_llm):
    compiled, _ = graph
    fake_llm.on(NormalizedJob, lambda prompt: normalized(None, None))
    state = {"items": [{"source": "email", "url": "u", "raw": "Dibuka lowongan."}], "profile": {"skills": ["SQL"]},
             "preference_weights": {}}

    ranked = asyncio.run(compiled.ainvoke(state, {"configurable": {"thread_id": "n"}}))["ranked"]

    assert len(ranked["needs_review"]) == 1 and ranked["top"] == []

    state["items"] = [{"source": "email", "url": "v", "raw": "Kerja santai, kirim nomor rekening dan kode OTP."}]
    ranked = asyncio.run(compiled.ainvoke(state, {"configurable": {"thread_id": "n2"}}))["ranked"]
    assert len(ranked["caution"]) == 1  # permintaan data sensitif tetap dilaporkan walau posisinya tidak jelas


def test_teks_unknown_dari_llm_dianggap_tidak_disebut():
    job = normalized("unknown", "Tidak disebutkan")

    assert (job.title, job.company) == (None, None)
