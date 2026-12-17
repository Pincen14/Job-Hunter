"""Graph application_kit (docs/ARCHITECTURE.md §5).

load_context → gap_analysis → cv_tailor → cover_letter → claim_check ─┬─ lolos → save
                                              ↑ revisi (maks 2×) ──────┘   gagal 2× → save (needs_review)
"""
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app import repo
from app.agents import claim_checker, cover_letter_writer, cv_tailor, gap_analyst

MAX_REVISIONS = 2


class KitInput(TypedDict, total=False):
    job_id: str
    profile: dict  # opsional; kosong → tabel profile
    normalized: dict  # opsional; kosong → tabel jobs


class KitState(KitInput, total=False):
    gap: dict
    cv: dict
    cover_letter: dict
    claim_check: dict
    revisions: int
    needs_review: bool
    failed_step: str | None


class KitOutput(TypedDict, total=False):
    job_id: str
    gap: dict
    cv: dict
    cover_letter: dict
    claim_check: dict
    revisions: int
    needs_review: bool
    failed_step: str | None


def _failed(step: str) -> dict:
    return {"needs_review": True, "failed_step": step}


async def load_context(state: KitState) -> dict:
    profile = state.get("profile") or await repo.load_profile()
    if not profile:
        raise ValueError("profil kosong: kit lamaran hanya boleh memakai fakta dari profil")
    normalized = state.get("normalized")
    if normalized is None:
        job = await repo.get_job(state["job_id"])
        if job is None or not job["normalized"]:
            raise ValueError(f"lowongan {state.get('job_id')} tidak ditemukan atau belum dinormalisasi")
        normalized = job["normalized"]
    return {"profile": profile, "normalized": normalized, "revisions": 0, "needs_review": False, "failed_step": None}


async def gap_analysis(state: KitState) -> dict:
    gap = await gap_analyst.analyze(state["profile"], state["normalized"])
    return _failed("gap_analysis") if gap is None else {"gap": gap.model_dump()}


def _revision_note(state: KitState) -> str:
    check = state.get("claim_check") or {}
    claims = "; ".join(c["claim"] for c in check.get("unsupported_claims", []))
    return f"{check.get('fix_instructions', '')} Klaim yang harus dihapus: {claims}".strip() if claims else ""


async def tailor_cv(state: KitState) -> dict:
    cv = await cv_tailor.tailor(state["profile"], state["gap"], state["normalized"], _revision_note(state))
    return _failed("cv_tailor") if cv is None else {"cv": cv.model_dump()}


async def write_cover_letter(state: KitState) -> dict:
    letter = await cover_letter_writer.write(state["profile"], state["gap"], state["normalized"], _revision_note(state))
    return _failed("cover_letter_writer") if letter is None else {"cover_letter": letter.model_dump()}


async def check_claims(state: KitState) -> dict:
    result = await claim_checker.check(state["profile"], state["normalized"], state["cover_letter"], state.get("cv"))
    if result is None:
        return _failed("claim_checker")
    return {"claim_check": result.model_dump(by_alias=True)}


def after_claims(state: KitState) -> str:
    if state.get("needs_review") or state["claim_check"]["pass"]:
        return "save"
    return "revise" if state["revisions"] < MAX_REVISIONS else "give_up"


def revise(state: KitState) -> dict:
    return {"revisions": state["revisions"] + 1}


def give_up(state: KitState) -> dict:
    """Setelah 2 revisi masih ada klaim tak didukung: hapus kalimatnya, jangan kirim karangan ke pengguna."""
    flagged = {c["claim"] for c in state["claim_check"]["unsupported_claims"]}
    letter, cv = claim_checker.remove_sentences(state["cover_letter"], state.get("cv"), flagged)
    note = f"{len(flagged)} kalimat yang tidak didukung profil dihapus otomatis; baca ulang sebelum dikirim."
    return {"cover_letter": letter, "cv": cv, "needs_review": True, "failed_step": note,
            "claim_check": {**state["claim_check"], "removed": sorted(flagged)}}


async def save(state: KitState) -> dict:
    kit = {k: state.get(k) for k in ("gap", "cv", "cover_letter", "claim_check", "revisions", "needs_review", "failed_step")}
    if state.get("job_id"):
        await repo.save_kit(state["job_id"], kit)
    return {}


def _stop_if_failed(next_node: str):
    return lambda state: "save" if state.get("needs_review") else next_node


def build(checkpointer):
    graph = StateGraph(KitState, input_schema=KitInput, output_schema=KitOutput)
    for name, node in [("load_context", load_context), ("gap_analysis", gap_analysis), ("cv_tailor", tailor_cv),
                       ("cover_letter", write_cover_letter), ("claim_check", check_claims), ("revise", revise),
                       ("give_up", give_up), ("save", save)]:
        graph.add_node(name, node)
    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "gap_analysis")
    graph.add_conditional_edges("gap_analysis", _stop_if_failed("cv_tailor"), ["cv_tailor", "save"])
    graph.add_conditional_edges("cv_tailor", _stop_if_failed("cover_letter"), ["cover_letter", "save"])
    graph.add_conditional_edges("cover_letter", _stop_if_failed("claim_check"), ["claim_check", "save"])
    graph.add_conditional_edges("claim_check", after_claims, ["save", "revise", "give_up"])
    graph.add_edge("revise", "cv_tailor")  # klaim bisa ada di CV maupun cover letter → keduanya direvisi
    graph.add_edge("give_up", "save")
    graph.add_edge("save", END)
    return graph.compile(checkpointer=checkpointer)
