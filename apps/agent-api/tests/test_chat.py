import asyncio

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app import repo
from app.agents import chat_tools, llm
from app.graphs import chat

JOB_ID = "11111111-1111-1111-1111-111111111111"


class ToolCallingFake(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def ai_tool_call(name, args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"call-{name}"}])


@pytest.fixture
def chat_with(monkeypatch):
    calls = {}

    async def load_profile():
        return {"skills": ["SQL"]}

    async def search_jobs(query, vector, filters, limit):
        calls["search"] = (query, filters, limit)
        return [{"id": JOB_ID, "url": "https://contoh.id/1", "normalized": {"title": "Data Analyst", "company": "PT A"},
                 "deadline": None, "fit_score": 82, "reasons": ["SQL cocok"], "red_flag_risk": "low"}]

    async def embed(texts):
        return [[1.0, 0.0]]

    async def update_status(job_id, status):
        calls["update"] = (job_id, status)
        return True

    monkeypatch.setattr(repo, "load_profile", load_profile)
    monkeypatch.setattr(repo, "search_jobs", search_jobs)
    monkeypatch.setattr(repo, "update_application_status", update_status)
    monkeypatch.setattr(llm, "embed", embed)

    def make(*responses):
        model = ToolCallingFake(messages=iter(responses))
        monkeypatch.setattr(llm, "chat_model", lambda role: model)
        return chat.build(InMemorySaver()), calls

    return make


CONFIG = {"configurable": {"thread_id": "tg-123"}}


def test_jawaban_memakai_tool_pencarian_dan_menyertakan_rujukan(chat_with):
    graph, calls = chat_with(
        ai_tool_call("cari_lowongan", {"query": "data analyst", "work_mode": "remote", "min_score": 70}),
        AIMessage('{"reply": "Ada 1: #1111 Data Analyst (82)", "citations": [{"type": "job", "id": "' + JOB_ID + '"}]}'),
    )

    result = asyncio.run(graph.ainvoke({"message": "ada lowongan data analyst remote?"}, CONFIG))

    assert calls["search"][1]["work_mode"] == "remote"
    assert result["reply"].startswith("Ada 1")
    assert result["citations"] == [{"type": "job", "id": JOB_ID}]


def test_tool_tulis_menunggu_konfirmasi_dan_hanya_jalan_jika_disetujui(chat_with):
    graph, calls = chat_with(
        ai_tool_call("ubah_status_lamaran", {"job_id": JOB_ID, "status": "interview"}),
        AIMessage("Sudah aku ubah jadi interview."),
    )

    paused = asyncio.run(graph.ainvoke({"message": "lamaran itu udah interview"}, CONFIG))
    assert paused["__interrupt__"][0].value["action"] == "ubah_status_lamaran"
    assert "update" not in calls

    result = asyncio.run(graph.ainvoke(Command(resume={"approved": True}), CONFIG))

    assert calls["update"] == (JOB_ID, "interview")
    assert result["reply"] == "Sudah aku ubah jadi interview."


def test_konfirmasi_ditolak_data_tidak_berubah(chat_with):
    graph, calls = chat_with(
        ai_tool_call("ubah_status_lamaran", {"job_id": JOB_ID, "status": "offer"}),
        AIMessage("Oke, tidak jadi diubah."),
    )
    asyncio.run(graph.ainvoke({"message": "ubah ke offer"}, CONFIG))

    asyncio.run(graph.ainvoke(Command(resume={"approved": False}), CONFIG))

    assert "update" not in calls


def test_pesan_baru_saat_konfirmasi_menggantung_menutup_tool_call(chat_with):
    graph, calls = chat_with(
        ai_tool_call("ubah_status_lamaran", {"job_id": JOB_ID, "status": "offer"}),
        AIMessage("Siap, ada yang lain?"),
    )
    asyncio.run(graph.ainvoke({"message": "ubah ke offer"}, CONFIG))

    result = asyncio.run(graph.ainvoke({"message": "eh nggak jadi, cari yang lain"}, CONFIG))

    messages = graph.get_state(CONFIG).values["messages"]
    assert any(getattr(m, "tool_call_id", None) == "call-ubah_status_lamaran" for m in messages)
    assert result["reply"] == "Siap, ada yang lain?"
    assert "update" not in calls


def test_ubah_profil_tambah_dan_hapus_tanpa_duplikat():
    profile = {"skills": ["SQL", "Excel"], "location": {"city": "Jakarta"}}

    assert chat_tools.apply_profile_change(profile, "skills", ["Docker", "SQL"], ["Excel"], None)["skills"] == ["SQL", "Docker"]
    assert chat_tools.apply_profile_change(profile, "location", [], [], {"remote_ok": True})["location"] == \
        {"city": "Jakarta", "remote_ok": True}


def test_parse_reply_teks_biasa_tetap_diterima():
    assert chat.parse_reply("halo") == {"reply": "halo", "citations": []}


def test_dua_tool_tulis_sekaligus_hanya_yang_pertama_dijalankan():
    def call(name):
        return {"name": name, "args": {}, "id": name}

    both = AIMessage("", tool_calls=[call("lihat_profil"), call("ubah_profil"), call("buat_kit_lamaran")])
    reads = AIMessage("", tool_calls=[call("lihat_profil"), call("cari_lowongan")])

    assert [c["name"] for c in chat.one_write_at_most(both).tool_calls] == ["ubah_profil"]
    assert chat.one_write_at_most(reads) is reads


def test_error_di_tool_dikembalikan_ke_llm_bukan_menggagalkan_chat(chat_with, monkeypatch):
    graph, _ = chat_with(ai_tool_call("detail_lowongan", {"job_id": "#1111"}), AIMessage("ID-nya tidak valid."))

    async def broken(job_id):
        raise RuntimeError("invalid input syntax for type uuid")

    monkeypatch.setattr(repo, "get_job", broken)

    result = asyncio.run(graph.ainvoke({"message": "detail #1111"}, CONFIG))

    assert result["reply"] == "ID-nya tidak valid."
