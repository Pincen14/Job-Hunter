"""SQL di app/repo.py terhadap Postgres+pgvector sungguhan (database tes). Jalankan di container."""
import asyncio
import os
import uuid
from datetime import date, timedelta

import pytest

from app import db, repo

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="butuh Postgres tes; jalankan di container")


def run(coro_fn):
    async def wrapper():
        pool = db.make_pool(TEST_DATABASE_URL)
        await pool.open()
        db.pool = pool
        try:
            await db.migrate(pool)
            async with pool.connection() as conn:
                await conn.execute("TRUNCATE jobs, job_scores, feedback, applications, profile, preference_weights CASCADE")
            return await coro_fn()
        finally:
            await pool.close()
            db.pool = None
    return asyncio.run(wrapper())


def item(title, url, vector, deadline=None, **extra):
    return {"job_id": str(uuid.uuid4()), "source": "tes", "url": url, "raw": f"{title} butuh SQL dan Python",
            "normalized": {"title": title, "company": "PT Tes", "work_mode": "remote", "level": "junior",
                           "deadline": deadline}, "embedding": vector, "status": "screened", **extra}


def test_simpan_screening_dedup_url_dan_cari_tetangga_terdekat():
    async def scenario():
        first = item("Data Analyst", "https://x.example/1", [1.0, 0.0, 0.0],
                     fit={"score": 80, "breakdown": {}, "reasons": ["a"], "confidence": 0.9}, red_flag={"risk": "low"})
        dup = item("Data Analyst repost", "https://x.example/2", [0.99, 0.01, 0.0], duplicate_of=first["job_id"])
        ids = await repo.save_screening(None, [dup, first])  # urutan terbalik: repo harus menyimpan yang unik dulu

        again = item("Data Analyst", "https://x.example/1", [1.0, 0.0, 0.0])  # URL sama → baris lama
        ids_again = await repo.save_screening(None, [again])

        nearest = await repo.nearest_job([1.0, 0.0, 0.0], 30)
        assert [r["id"] for r in await repo.recent_jobs(30)] == [ids[first["job_id"]]]  # tanpa duplikat
        unknown = await repo.unknown_urls(["https://x.example/1", "https://x.example/baru"])
        return ids, ids_again, nearest, unknown, first, again

    ids, ids_again, nearest, unknown, first, again = run(scenario)
    assert ids_again[again["job_id"]] == ids[first["job_id"]]
    assert nearest[0] == ids[first["job_id"]] and nearest[1] > 0.99
    assert unknown == ["https://x.example/baru"]


def test_pencarian_hybrid_feedback_pengingat_dan_status_lamaran():
    in_three_days = (date.today() + timedelta(days=3)).isoformat()

    async def scenario():
        job = item("Data Analyst", "https://x.example/3", [1.0, 0.0, 0.0], deadline=in_three_days,
                   fit={"score": 75, "breakdown": {}, "reasons": ["SQL cocok"], "confidence": 0.8}, red_flag={"risk": "low"})
        scam = item("Admin Online", "https://x.example/4", [0.0, 1.0, 0.0], red_flag={"risk": "high"})
        ids = await repo.save_screening(None, [job, scam])
        job_id = ids[job["job_id"]]

        by_keyword = await repo.search_jobs("analyst", None, {}, 5)
        by_vector = await repo.search_jobs("", [1.0, 0.0, 0.0], {"min_score": 70, "work_mode": "remote"}, 5)
        hidden_scam = await repo.search_jobs("admin", None, {}, 5)
        hybrid = await repo.search_jobs("analyst", [1.0, 0.0, 0.0], {}, 5)
        only_filter = await repo.search_jobs("", None, {"level": "junior"}, 5)
        assert [str(r["id"]) for r in hybrid] == [str(r["id"]) for r in only_filter] == [job_id]
        assert await repo.search_jobs("astronaut", None, {}, 5) == []  # tidak cocok → kosong
        assert len(await repo.search_jobs("data analyst fintech", None, {}, 5)) == 1  # cukup sebagian kata cocok
        assert await repo.search_jobs("'); -- & | ! ()", None, {}, 5) is not None  # tanda baca tidak merusak query

        assert await repo.insert_feedback(job_id, "save", None)
        assert not await repo.insert_feedback(str(uuid.uuid4()), "save", None)
        reminders = await repo.reminders()

        assert await repo.update_application_status(job_id, "sent")
        applications = await repo.list_applications("sent")
        reminders_after_sent = await repo.reminders()
        return job_id, by_keyword, by_vector, hidden_scam, reminders, applications, reminders_after_sent

    job_id, by_keyword, by_vector, hidden_scam, reminders, applications, after = run(scenario)
    assert [str(r["id"]) for r in by_keyword] == [job_id]
    assert [str(r["id"]) for r in by_vector] == [job_id]
    assert hidden_scam == []  # lowongan berisiko tinggi tidak muncul di pencarian default
    assert [r["job_id"] for r in reminders["deadlines"]] == [job_id]
    assert applications[0]["status"] == "sent" and applications[0]["applied_on"] == date.today()
    assert after["deadlines"] == []  # sudah dilamar → tidak diingatkan lagi


def test_profil_dan_bobot_tersimpan():
    async def scenario():
        await repo.save_profile({"skills": ["SQL"], "location": {"city": "Jakarta"}})
        await repo.save_profile({"skills": ["SQL", "Python"], "location": {"city": "Bandung"}})
        await repo.save_weights({"remote": 0.5})
        return await repo.load_profile(), await repo.load_weights()

    profile, weights = run(scenario)
    assert profile["skills"] == ["SQL", "Python"] and profile["location"] == {"city": "Bandung"}
    assert weights == {"remote": 0.5}


def test_lowongan_needs_review_bisa_dinilai_ulang():
    url = "https://x.example/gagal"

    async def scenario():
        failed = {"job_id": str(uuid.uuid4()), "source": "tes", "url": url, "raw": "%%%", "normalized": None,
                  "status": "needs_review"}
        ids = await repo.save_screening(None, [failed])
        retryable = await repo.unknown_urls([url])
        await repo.save_screening(None, [item("Data Analyst", url, [1.0, 0.0, 0.0])])
        return retryable, await repo.get_job(ids[failed["job_id"]]), await repo.unknown_urls([url])

    retryable, job, after = run(scenario)
    assert retryable == [url]
    assert job["normalized"]["title"] == "Data Analyst"
    assert after == []


def test_alasan_lewati_mengisi_keputusan_skip_yang_sama():
    async def scenario():
        job = item("Sales", "https://x.example/5", [1.0, 0.0, 0.0])
        job_id = (await repo.save_screening(None, [job]))[job["job_id"]]
        before_skip = await repo.set_skip_reason(job_id, "gaji")
        await repo.insert_feedback(job_id, "skip", None)
        return before_skip, await repo.set_skip_reason(job_id, "gaji tidak sesuai"), await repo.recent_feedback(7)

    before_skip, saved, feedback = run(scenario)
    assert (before_skip, saved) == (False, True)
    assert [(f["decision"], f["reason"]) for f in feedback] == [("skip", "gaji tidak sesuai")]


def test_kiriman_manual_memperbarui_ringkasan_dari_email():
    url = "https://x.example/ringkas"

    async def scenario():
        summary = item("Ringkasan email", url, [1.0, 0.0, 0.0])
        job_id = (await repo.save_screening(None, [summary]))[summary["job_id"]]
        titles = []
        for title, source, extra in [("Dari email lagi", "email-alert", {}), ("Teks lengkap", "telegram", {}),
                                     ("Gagal dibaca", "telegram", {"status": "needs_review"})]:
            await repo.save_screening(None, [{**item(title, url, [1.0, 0.0, 0.0]), "source": source, **extra}])
            titles.append((await repo.get_job(job_id))["normalized"]["title"])
        return titles

    assert run(scenario) == ["Ringkasan email", "Teks lengkap", "Teks lengkap"]
