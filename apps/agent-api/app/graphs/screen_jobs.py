"""Graph screen_jobs (docs/ARCHITECTURE.md §4).

load_context → normalize (paralel) → dedup (sekali per batch) → assess: red flag + fit (paralel) → rank → persist
"""
import logging
import operator
import uuid
from datetime import date
from typing import Annotated, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app import repo
from app.agents import deduplicator, fit_scorer, llm, normalizer, ranker, red_flag_checker
from app.config import settings

log = logging.getLogger(__name__)

class JobItem(TypedDict, total=False):
    job_id: str
    source: str
    url: str | None
    raw: str
    normalized: dict | None
    embedding: list[float] | None
    duplicate_of: str | None
    red_flag: dict | None
    fit: dict | None
    status: str  # screened | needs_review


class ScreenInput(TypedDict, total=False):
    items: list[JobItem]  # [{source, url, raw}]
    profile: dict  # opsional; kosong → diambil dari tabel profile
    preference_weights: dict


class ScreenState(ScreenInput, total=False):
    normalized: Annotated[list[JobItem], operator.add]
    unique: list[JobItem]
    results: Annotated[list[JobItem], operator.add]
    ranked: dict


class ScreenOutput(TypedDict):
    ranked: dict


async def load_context(state: ScreenState) -> dict:
    profile = state.get("profile") or await repo.load_profile()
    if not profile:
        raise ValueError("profil kosong: isi tabel profile (python -m app.cli load-profile ...) atau kirim 'profile'")
    weights = state.get("preference_weights")
    return {"profile": profile, "preference_weights": weights if weights is not None else await repo.load_weights()}


def fan_out_normalize(state: ScreenState):
    items = state.get("items") or []
    if not items:
        return "rank"
    return [Send("normalize", {"item": {**item, "job_id": item.get("job_id") or str(uuid.uuid4())}}) for item in items]


async def normalize(payload: dict) -> dict:
    item = payload["item"]
    result = await normalizer.normalize(item["raw"])
    if result is None:
        return {"normalized": [{**item, "normalized": None, "status": "needs_review"}]}
    return {"normalized": [{**item, "normalized": result.model_dump()}]}


async def dedup(state: ScreenState) -> dict:
    ok = [i for i in state["normalized"] if i.get("normalized")]
    review = [i for i in state["normalized"] if not i.get("normalized")]
    try:
        vectors = await llm.embed([deduplicator.dedup_text(i["normalized"]) for i in ok])
    except llm.CONFIG_ERRORS:
        raise
    except Exception:
        # Embedding gagal → lewati dedup semantik hari ini (dedup URL di n8n tetap jalan); jangan buang batch.
        log.exception("embedding batch gagal; dedup semantik dilewati")
        return {"unique": ok, "results": review}
    in_batch = deduplicator.batch_duplicates(vectors, settings.dedup_threshold)

    unique, duplicates = [], []
    for item, vector, match in zip(ok, vectors, in_batch):
        item = {**item, "embedding": vector}
        if match is not None:
            duplicates.append({**item, "duplicate_of": ok[match]["job_id"], "status": "screened"})
            continue
        if item.get("source") == repo.MANUAL_SOURCE:
            # Pengguna sengaja minta dinilai (sering: teks lengkap dari lowongan yang emailnya cuma ringkasan).
            # ponytail: URL berbeda → jadi baris kedua di jobs; gabungkan jika mengganggu di pencarian chat.
            unique.append(item)
            continue
        nearest = await repo.nearest_job(vector, settings.dedup_window_days)
        if nearest and nearest[1] >= settings.dedup_threshold:
            duplicates.append({**item, "duplicate_of": nearest[0], "status": "screened"})
        else:
            unique.append(item)
    return {"unique": unique, "results": duplicates + review}


def fan_out_assess(state: ScreenState):
    unique = state.get("unique") or []
    if not unique:
        return "rank"
    return [Send("assess", {"item": item, "profile": state["profile"],
                            "preference_weights": state["preference_weights"]}) for item in unique]


async def assess(payload: dict) -> dict:
    item = payload["item"]
    flag = await red_flag_checker.check(item["normalized"], item["raw"])
    if flag is None:
        return {"results": [{**item, "status": "needs_review"}]}
    item = {**item, "red_flag": flag.model_dump(), "status": "screened"}
    if flag.risk == "high":  # bagian "hati-hati"; fit scorer dilewati (hemat token)
        return {"results": [item]}
    fit = await fit_scorer.score(payload["profile"], payload["preference_weights"], item["normalized"])
    if fit is None:
        return {"results": [{**item, "status": "needs_review"}]}
    return {"results": [{**item, "fit": fit.model_dump()}]}


def rank(state: ScreenState) -> dict:
    return {"ranked": ranker.rank(state.get("results") or [], date.today())}


async def persist(state: ScreenState, config: RunnableConfig) -> dict:
    results = state.get("results") or []
    if not results:
        return {}
    ids = await repo.save_screening(config["configurable"].get("api_run_id"), results)
    # ID di DB bisa berbeda (URL sudah pernah masuk) → samakan supaya tombol Telegram menunjuk baris yang benar.
    ranked = state["ranked"]
    remap = lambda entries: [{**e, "job_id": ids.get(e["job_id"], e["job_id"])} for e in entries]  # noqa: E731
    return {"ranked": {**ranked, "top": remap(ranked["top"]), "caution": remap(ranked["caution"]),
                       "needs_review": remap(ranked["needs_review"])}}


def build(checkpointer):
    graph = StateGraph(ScreenState, input_schema=ScreenInput, output_schema=ScreenOutput)
    graph.add_node("load_context", load_context)
    graph.add_node("normalize", normalize)
    graph.add_node("dedup", dedup)
    graph.add_node("assess", assess)
    graph.add_node("rank", rank)
    graph.add_node("persist", persist)
    graph.add_edge(START, "load_context")
    graph.add_conditional_edges("load_context", fan_out_normalize, ["normalize", "rank"])
    graph.add_edge("normalize", "dedup")
    graph.add_conditional_edges("dedup", fan_out_assess, ["assess", "rank"])
    graph.add_edge("assess", "rank")
    graph.add_edge("rank", "persist")
    graph.add_edge("persist", END)
    return graph.compile(checkpointer=checkpointer)
