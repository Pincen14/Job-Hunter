import asyncio
import uuid
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from langchain_core.tracers.langchain import wait_for_all_tracers
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from app import db, runs, support_api
from app.config import settings
from app.graphs import GRAPHS


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = db.make_pool(settings.database_url)
    await pool.open()
    await db.migrate(pool)
    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()
    app.state.pool = db.pool = pool
    app.state.graphs = {name: build(checkpointer) for name, build in GRAPHS.items()}
    # Run yang terputus restart: tandai & kabari n8n di latar (retry callback bisa ±40 dtk, jangan tahan startup).
    app.state.recovery = asyncio.create_task(runs.notify_failed(await runs.recover_after_restart(pool)))
    yield
    app.state.recovery.cancel()  # callback pemulihan yang masih menunggu retry tidak menahan shutdown
    wait_for_all_tracers()  # kirim trace LangSmith yang masih antre
    await pool.close()
    db.pool = None


app = FastAPI(title="Job Hunter Agent API", lifespan=lifespan)
# Tolak Host asing: mencegah halaman web jahat memanggil API lokal lewat DNS rebinding.
# "testserver" = Host bawaan FastAPI TestClient.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "agent-api", "testserver"])
app.include_router(support_api.router)


THREADED_GRAPHS = ("chat",)


class RunCreate(BaseModel):
    graph: str
    input: dict[str, Any] = {}
    mode: Literal["async", "sync"] = "async"
    callback_url: str | None = None
    thread_id: str | None = Field(None, max_length=128)  # chat: ID chat Telegram; kosong = run_id


class RunResume(BaseModel):
    value: Any  # wajib & bukan null: Command(resume=None) membuat LangGraph gagal
    mode: Literal["async", "sync"] = "async"


def _check_storable(value: Any) -> None:
    try:
        runs.validate_storable(value)
    except ValueError as exc:
        raise HTTPException(422, f"nilai tidak bisa disimpan: {exc}") from exc


def _check_callback(url: str | None) -> None:
    if url is None:
        return
    if not runs.is_allowed_callback(url, settings.callback_allowed_prefix):
        raise HTTPException(400, f"callback_url harus berada di bawah {settings.callback_allowed_prefix}")
    if not settings.is_callback_secret_valid:
        raise HTTPException(400, "CALLBACK_SECRET belum diatur (minimal 32 karakter acak)")


async def _dispatch(mode: str, background: BackgroundTasks, response: Response, **job) -> dict:
    if mode == "sync":
        return await runs.execute(app.state.pool, **job)
    # ponytail: task in-process; run yang sedang jalan hilang jika API restart. Pindah ke antrean jika perlu.
    background.add_task(runs.execute, app.state.pool, **job)
    response.status_code = 202
    return {"run_id": job["run_id"], "graph": job["graph_name"], "status": "running",
            "output": None, "interrupt": None, "error": None}


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.post("/runs")
async def create_run(body: RunCreate, background: BackgroundTasks, response: Response) -> dict:
    graph = app.state.graphs.get(body.graph)
    if graph is None:
        raise HTTPException(404, f"graph '{body.graph}' tidak dikenal; tersedia: {sorted(GRAPHS)}")
    _check_callback(body.callback_url)
    _check_storable(body.input)
    if body.thread_id and body.graph not in THREADED_GRAPHS:
        # Graph lain memakai reducer list: thread yang dipakai ulang akan menumpuk data run sebelumnya.
        raise HTTPException(422, f"thread_id hanya untuk graph {THREADED_GRAPHS}")
    run_id = str(uuid.uuid4())
    await runs.create(app.state.pool, run_id, body.graph, body.input, body.callback_url, body.thread_id)
    return await _dispatch(body.mode, background, response, graph=graph, graph_name=body.graph,
                           run_id=run_id, graph_input=body.input, callback_url=body.callback_url,
                           thread_id=body.thread_id)


@app.get("/runs/{run_id}")
async def get_run(run_id: uuid.UUID) -> dict:
    row = await runs.get(app.state.pool, str(run_id))
    if row is None:
        raise HTTPException(404, "run tidak ditemukan")
    return runs.to_public(row)


@app.post("/runs/{run_id}/resume")
async def resume_run(run_id: uuid.UUID, body: RunResume, background: BackgroundTasks, response: Response) -> dict:
    if body.value is None:
        raise HTTPException(422, "value wajib diisi dan tidak boleh null")
    _check_storable(body.value)
    row = await runs.claim_for_resume(app.state.pool, str(run_id))
    if row is None:
        if await runs.get(app.state.pool, str(run_id)) is None:
            raise HTTPException(404, "run tidak ditemukan")
        raise HTTPException(409, "run tidak sedang menunggu resume (status bukan 'interrupted')")
    graph = app.state.graphs[row["graph"]]
    return await _dispatch(body.mode, background, response, graph=graph, graph_name=row["graph"],
                           run_id=str(run_id), graph_input=Command(resume=body.value),
                           callback_url=row["callback_url"], thread_id=row["thread_id"])
