"""Eksekusi graph + penyimpanan status run + callback HMAC (docs/ARCHITECTURE.md §13)."""
import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
from typing import Any

import httpx
import psycopg
from psycopg.types.json import Jsonb
from langgraph.types import Command
from psycopg_pool import AsyncConnectionPool

from app.config import settings

log = logging.getLogger(__name__)

CALLBACK_TIMEOUT_SECONDS = 10
CALLBACK_RETRY_DELAYS = (2, 10, 30)  # detik; n8n restart ±15–30 dtk sebelum webhook terdaftar lagi
# n8n belum siap: webhook belum terdaftar (404), sibuk (429), atau error server.
RETRYABLE_STATUS = {404, 408, 429, 500, 502, 503, 504}
# Hanya kegagalan yang pasti belum terkirim. ReadTimeout/RemoteProtocolError TIDAK diulang: n8n mungkin sudah
# menerima & memproses → digest dobel. Lebih baik satu kabar hilang (status tetap bisa dibaca di GET /runs).
NOT_DELIVERED = (httpx.ConnectError, httpx.ConnectTimeout)
INTERRUPTED_BY_RESTART = "terhenti: agent-api restart saat run berjalan"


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
REPLACED = "dibatalkan: digantikan run baru"


async def _expire_other_interrupts(pool: AsyncConnectionPool, thread_id: str, run_id: str) -> None:
    """Dipanggil DI DALAM kunci thread: checkpoint thread akan berubah, jadi konfirmasi run lain sudah basi."""
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE runs SET status = 'failed', error = %s, interrupt = NULL, updated_at = now() "
            "WHERE thread_id = %s AND status = 'interrupted' AND id <> %s",
            (REPLACED, thread_id, run_id),
        )


async def _is_stale_resume(pool: AsyncConnectionPool, graph, config: dict, run_id: str) -> bool:
    """Tombol yang ditekan harus sama dengan konfirmasi yang SEDANG menunggu di checkpoint thread.

    Beda → run lain sudah memakai thread setelah tombol ini dibuat; melanjutkan berarti menjalankan aksi lain.
    """
    row = await get(pool, run_id)
    pending = await _pending_interrupt(graph, config)
    return pending is None or json.loads(_dumps(pending)) != row["interrupt"]


async def create(pool: AsyncConnectionPool, run_id: str, graph: str, graph_input: dict, callback_url: str | None,
                 thread_id: str | None = None) -> dict:
    async with pool.connection() as conn:
        if graph in SINGLE_PENDING_GRAPHS:
            await conn.execute(
                "UPDATE runs SET status = 'failed', error = %s, interrupt = NULL, updated_at = now() "
                "WHERE status = 'interrupted' AND graph = %s",
                (REPLACED, graph),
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
            "UPDATE runs SET status = 'running', updated_at = now() "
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
# Hanya run ber-thread (chat) yang dikunci: kuncinya per chat, jadi jumlahnya terbatas.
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
    # Satu thread (chat) tidak boleh dijalankan dua kali bersamaan: checkpoint bisa saling menimpa.
    # Status juga disimpan di dalam kunci, supaya run berikutnya selalu melihat interrupt run ini.
    # Run tanpa thread (thread = run_id) tidak pernah berebut: resume ganda sudah ditolak claim_for_resume.
    async with _thread_lock(thread_id) if thread_id else contextlib.nullcontext():
        row = await _guard_thread(pool, graph, config, run_id, graph_input, thread_id)
        if row is None:
            row = await _run_and_store(pool, graph, config, run_id, graph_input)

    run = to_public(row)
    if callback_url:
        await send_callback(callback_url, run)
    return run


async def _guard_thread(pool: AsyncConnectionPool, graph, config: dict, run_id: str, graph_input: Any,
                        thread_id: str | None) -> dict | None:
    """Di dalam kunci thread: tolak tombol basi, lalu basikan konfirmasi run lain. Mengembalikan row jika run berhenti."""
    if not thread_id:
        return None
    try:
        if isinstance(graph_input, Command) and await _is_stale_resume(pool, graph, config, run_id):
            return await _finish(pool, run_id, "failed", None, None, REPLACED)
        await _expire_other_interrupts(pool, thread_id, run_id)
    except Exception as exc:  # DB putus dll.: jangan biarkan run tersangkut 'running'
        log.exception("persiapan run %s gagal", run_id)
        return await _finish(pool, run_id, "failed", None, None, _error_text(exc))
    return None


async def _run_and_store(pool: AsyncConnectionPool, graph, config: dict, run_id: str, graph_input: Any) -> dict:
    status, output, interrupt, error = "completed", None, None, None
    try:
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
    return row


async def send_callback(url: str, run: dict) -> None:
    body = _dumps(run).encode()
    headers = {"Content-Type": "application/json", "X-Signature": sign(body, settings.callback_secret)}
    delays = (*CALLBACK_RETRY_DELAYS, None)
    for attempt, delay in enumerate(delays, 1):
        try:
            async with httpx.AsyncClient(timeout=CALLBACK_TIMEOUT_SECONDS) as client:
                response = await client.post(url, content=body, headers=headers)
            if response.status_code not in RETRYABLE_STATUS:
                if response.is_error:  # mis. 401 signature ditolak: mengulang tidak membantu
                    log.error("callback run %s ke %s ditolak: HTTP %s", run["run_id"], url, response.status_code)
                return
            reason = f"HTTP {response.status_code}"
        except NOT_DELIVERED as exc:
            reason = _error_text(exc)
        except (httpx.HTTPError, httpx.InvalidURL):
            log.exception("callback run %s ke %s gagal", run["run_id"], url)
            return
        if delay is None:
            log.error("callback run %s ke %s gagal setelah %d percobaan: %s", run["run_id"], url, attempt, reason)
            return
        log.warning("callback run %s gagal (%s), diulang dalam %s dtk", run["run_id"], reason, delay)
        await asyncio.sleep(delay)


async def recover_after_restart(pool: AsyncConnectionPool) -> list[dict]:
    """Dipanggil saat startup: run 'running' pasti terputus oleh restart (eksekusi ada di proses API ini).

    Semuanya 'failed', termasuk resume konfirmasi: aksinya mungkin sudah sempat jalan, jadi tombol yang sama tidak
    boleh hidup lagi (bisa dobel). Pengguna cukup mengulang permintaannya. Mengembalikan run untuk dikirimi callback.
    """
    # ponytail: anggap satu instance API; jika di-scale, run milik instance lain ikut dianggap terputus.
    async with pool.connection() as conn:
        cur = await conn.execute(
            "UPDATE runs SET status = 'failed', error = %s, interrupt = NULL, updated_at = now() "
            "WHERE status = 'running' RETURNING *",
            (INTERRUPTED_BY_RESTART,),
        )
        rows = await cur.fetchall()
    if rows:
        log.warning("%d run terputus restart dipulihkan", len(rows))
    return rows


async def notify_failed(runs_: list[dict]) -> None:
    await asyncio.gather(*(send_callback(r["callback_url"], to_public(r)) for r in runs_ if r["callback_url"]))
