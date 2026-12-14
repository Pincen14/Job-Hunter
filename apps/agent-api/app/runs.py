"""Eksekusi graph + penyimpanan status run + callback HMAC (docs/ARCHITECTURE.md §13)."""
import asyncio
import hashlib
import hmac
import json
import logging
from typing import Any

import httpx
import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.config import settings

log = logging.getLogger(__name__)

CALLBACK_TIMEOUT_SECONDS = 10


def _dumps(obj: Any) -> str:
    # allow_nan=False: Postgres jsonb menolak NaN/Infinity, lebih baik gagal di sini dengan pesan jelas.
    return json.dumps(obj, default=str, allow_nan=False)


def _has_nul(obj: Any) -> bool:
    if isinstance(obj, str):
        return "\x00" in obj
    if isinstance(obj, dict):
        return any(_has_nul(k) or _has_nul(v) for k, v in obj.items())
    if isinstance(obj, list):
        return any(_has_nul(item) for item in obj)
    return False


def validate_storable(obj: Any) -> None:
    """Tolak nilai yang tidak bisa disimpan Postgres (NaN/Infinity, karakter NUL). ValueError jika tidak valid."""
    _dumps(obj)
    if _has_nul(obj):
        raise ValueError("karakter NUL (\\u0000) tidak didukung")


def sign(body: bytes, secret: str) -> str:
    # ponytail: tanpa timestamp, callback yang tertangkap bisa diputar ulang; cukup untuk jaringan Docker lokal.
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def is_allowed_callback(url: str, prefix: str) -> bool:
    """Bandingkan URL yang sudah di-parse (scheme, host, port, path ternormalisasi), bukan string mentah."""
    try:
        target, allowed = httpx.URL(url), httpx.URL(prefix)
    except httpx.InvalidURL:
        return False
    return (
        not target.userinfo
        and (target.scheme, target.host, target.port) == (allowed.scheme, allowed.host, allowed.port)
        and ".." not in target.path.split("/")
        and target.path.startswith(allowed.path)
    )


def to_public(row: dict) -> dict:
    return {
        "run_id": str(row["id"]),
        "graph": row["graph"],
        "status": row["status"],
        "output": row["output"],
        "interrupt": row["interrupt"],
        "error": row["error"],
    }


def _jsonb(obj: Any) -> Jsonb | None:
    return None if obj is None else Jsonb(obj, dumps=_dumps)


# Graph yang interrupt-nya hanya boleh ada satu: run baru membatalkan run lama yang masih menunggu,
# supaya tombol Ya/Setujui yang lama tidak bisa menyetujui aksi/usulan yang berbeda.
SINGLE_PENDING_GRAPHS = ("learn_preferences",)


async def create(pool: AsyncConnectionPool, run_id: str, graph: str, graph_input: dict, callback_url: str | None,
                 thread_id: str | None = None) -> dict:
    async with pool.connection() as conn:
        if thread_id or graph in SINGLE_PENDING_GRAPHS:
            await conn.execute(
                "UPDATE runs SET status = 'failed', error = 'dibatalkan: digantikan run baru', interrupt = NULL, "
                "updated_at = now() WHERE status = 'interrupted' AND "
                "(thread_id = %s OR (%s::text IS NULL AND graph = %s))",
                (thread_id, thread_id, graph),
            )
        cur = await conn.execute(
            "INSERT INTO runs (id, graph, status, input, callback_url, thread_id) "
            "VALUES (%s, %s, 'running', %s, %s, %s) RETURNING *",
            (run_id, graph, _jsonb(graph_input), callback_url, thread_id),
        )
        return await cur.fetchone()


async def get(pool: AsyncConnectionPool, run_id: str) -> dict | None:
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT * FROM runs WHERE id = %s", (run_id,))
        return await cur.fetchone()


async def claim_for_resume(pool: AsyncConnectionPool, run_id: str) -> dict | None:
    """interrupted → running secara atomik; None jika run tidak sedang menunggu resume."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "UPDATE runs SET status = 'running', interrupt = NULL, updated_at = now() "
            "WHERE id = %s AND status = 'interrupted' RETURNING *",
            (run_id,),
        )
        return await cur.fetchone()


async def _finish(pool: AsyncConnectionPool, run_id: str, status: str, output: Any, interrupt: Any, error: str | None) -> dict:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "UPDATE runs SET status = %s, output = %s, interrupt = %s, error = %s, updated_at = now() "
            "WHERE id = %s RETURNING *",
            (status, _jsonb(output), _jsonb(interrupt), error, run_id),
        )
        return await cur.fetchone()


# ponytail: kunci di memori proses; cukup untuk satu instance API. Pindah ke advisory lock Postgres jika di-scale.
_locks: dict[str, asyncio.Lock] = {}


def _thread_lock(thread_id: str) -> asyncio.Lock:
    return _locks.setdefault(thread_id, asyncio.Lock())


def _error_text(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}".replace("\x00", "")


async def _pending_interrupt(graph, config: dict) -> Any | None:
    """Jika checkpoint masih menunggu jawaban (gagal saat resume), kembalikan nilai interrupt-nya."""
    try:
        state = await graph.aget_state(config)
    except Exception:
        log.exception("gagal membaca state checkpoint")
        return None
    return state.interrupts[0].value if state.interrupts else None


async def execute(pool: AsyncConnectionPool, graph, graph_name: str, run_id: str, graph_input: Any,
                  callback_url: str | None, thread_id: str | None = None) -> dict:
    """Jalankan (atau lanjutkan) graph sampai selesai/interrupt, simpan hasil, kirim callback.

    thread_id default = run_id; chat memakai ID chat Telegram supaya riwayat percakapan tersambung antar run.
    """
    config = {
        "configurable": {"thread_id": thread_id or run_id, "api_run_id": run_id},
        # Trace LangSmith (aktif lewat env LANGSMITH_TRACING): run awal & resume tergabung per thread_id.
        "run_name": graph_name,
        "metadata": {"thread_id": thread_id or run_id, "api_run_id": run_id},
    }
    status, output, interrupt, error = "completed", None, None, None
    try:
        # Satu thread (chat) tidak boleh dijalankan dua kali bersamaan: checkpoint bisa saling menimpa.
        async with _thread_lock(config["configurable"]["thread_id"]):
            result = await graph.ainvoke(graph_input, config)
        interrupts = result.pop("__interrupt__", None)
        if interrupts:
            # ponytail: hanya interrupt pertama yang diekspos; cukup selama tiap graph menunggu satu jawaban.
            status, interrupt = "interrupted", interrupts[0].value
        else:
            output = result
    except Exception as exc:  # run gagal tidak boleh menjatuhkan API
        log.exception("run %s gagal", run_id)
        error = _error_text(exc)
        interrupt = await _pending_interrupt(graph, config)
        # Masih menunggu jawaban → tetap bisa di-resume ulang (mis. LLM timeout sesaat).
        status = "failed" if interrupt is None else "interrupted"

    try:
        row = await _finish(pool, run_id, status, output, interrupt, error)
    except (ValueError, psycopg.DataError) as exc:  # hasil graph tidak bisa disimpan (NaN, NUL, ...)
        log.exception("hasil run %s tidak bisa disimpan", run_id)
        row = await _finish(pool, run_id, "failed", None, None, f"hasil tidak bisa disimpan: {_error_text(exc)}")

    run = to_public(row)
    if callback_url:
        await send_callback(callback_url, run)
    return run


async def send_callback(url: str, run: dict) -> None:
    body = _dumps(run).encode()
    headers = {"Content-Type": "application/json", "X-Signature": sign(body, settings.callback_secret)}
    try:
        async with httpx.AsyncClient(timeout=CALLBACK_TIMEOUT_SECONDS) as client:
            response = await client.post(url, content=body, headers=headers)
            response.raise_for_status()
    except (httpx.HTTPError, httpx.InvalidURL):
        # ponytail: tanpa retry; n8n tetap bisa membaca status lewat GET /runs/{id}.
        log.exception("callback run %s ke %s gagal", run["run_id"], url)
