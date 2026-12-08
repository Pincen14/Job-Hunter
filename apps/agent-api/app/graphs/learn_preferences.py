"""Graph learn_preferences (mingguan, docs/ARCHITECTURE.md §6).

load_context → learn → ask_approval (interrupt: tunggu Ya/Tidak dari Telegram) → apply
Bobot baru hanya tersimpan (approved_at terisi) setelah pengguna setuju.
"""
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app import repo
from app.agents import preference_learner

FEEDBACK_DAYS = 7


class LearnInput(TypedDict, total=False):
    feedback: list[dict]  # opsional; kosong → 7 hari terakhir dari tabel feedback
    preference_weights: dict


class LearnState(LearnInput, total=False):
    proposal: dict | None
    status: str  # insufficient_data | no_change | failed | approved | rejected
    message: str
    version: int | None


class LearnOutput(TypedDict, total=False):
    status: str
    message: str
    proposal: dict | None
    version: int | None


async def load_context(state: LearnState) -> dict:
    feedback = state.get("feedback")
    if feedback is None:
        feedback = [{"decision": f["decision"], "reason": f["reason"], "job": f["normalized"]}
                    for f in await repo.recent_feedback(FEEDBACK_DAYS)]
    weights = state.get("preference_weights")
    return {"feedback": feedback, "preference_weights": weights if weights is not None else await repo.load_weights()}


async def learn(state: LearnState) -> dict:
    count = len(state["feedback"])
    if count < preference_learner.MIN_DECISIONS:
        return {"status": "insufficient_data", "proposal": None,
                "message": f"Baru {count} keputusan minggu ini (minimal {preference_learner.MIN_DECISIONS}); bobot tidak diubah."}
    proposal = await preference_learner.propose(state["preference_weights"], state["feedback"])
    if proposal is None:
        return {"status": "failed", "proposal": None, "message": "Gagal menyusun usulan; dicoba lagi minggu depan."}
    if not proposal.proposed_weights:
        return {"status": "no_change", "proposal": proposal.model_dump(), "message": proposal.message_to_user}
    return {"proposal": proposal.model_dump(), "message": proposal.message_to_user}


def needs_approval(state: LearnState) -> str:
    return "ask_approval" if state.get("proposal") and state.get("status") is None else END


def _is_approved(answer: Any) -> bool:
    return answer is True or (isinstance(answer, dict) and answer.get("approved") is True)


async def ask_approval(state: LearnState) -> dict:
    proposal = state["proposal"]
    answer = interrupt({"message": proposal["message_to_user"], "proposed_weights": proposal["proposed_weights"],
                        "patterns": proposal["patterns"], "expects": {"approved": "true | false"}})
    if not _is_approved(answer):
        return {"status": "rejected", "message": "Usulan ditolak; bobot lama tetap dipakai."}
    # Gabung dengan bobot TERBARU (bukan snapshot saat usulan dibuat), supaya persetujuan lain tidak tertimpa.
    weights = {**await repo.load_weights(), **proposal["proposed_weights"]}
    version = await repo.save_weights(weights)
    return {"status": "approved", "version": version, "message": f"Bobot baru (versi {version}) mulai dipakai."}


def build(checkpointer):
    graph = StateGraph(LearnState, input_schema=LearnInput, output_schema=LearnOutput)
    graph.add_node("load_context", load_context)
    graph.add_node("learn", learn)
    graph.add_node("ask_approval", ask_approval)
    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "learn")
    graph.add_conditional_edges("learn", needs_approval, ["ask_approval", END])
    graph.add_edge("ask_approval", END)
    return graph.compile(checkpointer=checkpointer)
