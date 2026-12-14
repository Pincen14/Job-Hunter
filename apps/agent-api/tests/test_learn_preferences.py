import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app import repo
from app.agents import preference_learner
from app.agents.schemas import Pattern, PreferenceProposal, WeightChange

CONFIG = {"configurable": {"thread_id": "weekly"}}


def feedback(n):
    return [{"decision": "skip", "reason": "sales", "job": {"title": "Sales Executive"}}] * n


@pytest.fixture
def graph(fake_llm, monkeypatch):
    fake_llm.on(PreferenceProposal, lambda p: PreferenceProposal(
        patterns=[Pattern(pattern="selalu melewati sales", examples=["Sales Executive"])],
        proposed_weights=[WeightChange(dimension="sales", weight=-3.0)], message_to_user="Turunkan bobot lowongan sales?"))
    saved = []

    async def save_weights(weights):
        saved.append(weights)
        return len(saved)

    async def load_weights():
        return {"remote": 0.9}  # disetujui SETELAH usulan dibuat (snapshot usulan: 0.5)

    monkeypatch.setattr(repo, "save_weights", save_weights)
    monkeypatch.setattr(repo, "load_weights", load_weights)
    return preference_learner_graph(), saved


def preference_learner_graph():
    from app.graphs import learn_preferences

    return learn_preferences.build(InMemorySaver())


def _start(compiled, n):
    return asyncio.run(compiled.ainvoke({"feedback": feedback(n), "preference_weights": {"remote": 0.5}}, CONFIG))


def test_data_kurang_dari_15_tidak_memanggil_llm(graph, fake_llm):
    compiled, saved = graph

    result = _start(compiled, 14)

    assert result["status"] == "insufficient_data"
    assert fake_llm.calls == [] and saved == []


def test_bobot_baru_hanya_disimpan_setelah_disetujui(graph):
    compiled, saved = graph

    paused = _start(compiled, 20)
    assert paused["__interrupt__"][0].value["proposed_weights"] == {"sales": -1.0}  # dibatasi -1..1
    assert saved == []

    result = asyncio.run(compiled.ainvoke(Command(resume={"approved": True}), CONFIG))

    assert result["status"] == "approved"
    assert saved == [{"remote": 0.9, "sales": -1.0}]


def test_usulan_ditolak_bobot_tidak_berubah(graph):
    compiled, saved = graph
    _start(compiled, 20)

    result = asyncio.run(compiled.ainvoke(Command(resume={"approved": False}), CONFIG))

    assert result["status"] == "rejected"
    assert saved == []


def test_clamp_weights():
    assert preference_learner.clamp_weights({"a": 2, "b": -5, "c": 0.3}) == {"a": 1.0, "b": -1.0, "c": 0.3}
