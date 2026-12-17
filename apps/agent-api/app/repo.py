"""Query database yang dipakai graph & tool chat. Semua lewat db.pool (diisi saat startup)."""
import hashlib
import re
from typing import Any

from psycopg.types.json import Jsonb

from app import db
from app.agents.ranker import parse_date


def _pool():
    if db.pool is None:
        raise RuntimeError("database belum siap (db.pool kosong)")
    return db.pool


def _vector(values: list[float]) -> str:
    return "[" + ",".join(map(str, values)) + "]"


async def _fetchone(sql: str, params: tuple = ()) -> dict | None:
    async with _pool().connection() as conn:
        return await (await conn.execute(sql, params)).fetchone()


async def _fetchall(sql: str, params: tuple = ()) -> list[dict]:
    async with _pool().connection() as conn:
        return await (await conn.execute(sql, params)).fetchall()


# --- konteks pengguna ---------------------------------------------------------

PROFILE_FIELDS = ("skills", "experiences", "interests", "location", "expectations", "dealbreakers")


async def load_profile() -> dict:
    row = await _fetchone(f"SELECT {', '.join(PROFILE_FIELDS)} FROM profile WHERE id = 1")
    return dict(row) if row else {}


async def save_profile(profile: dict) -> None:
    values = tuple(Jsonb(profile.get(f, [] if f not in ("location", "expectations") else {})) for f in PROFILE_FIELDS)
    columns = ", ".join(PROFILE_FIELDS)
    updates = ", ".join(f"{f} = EXCLUDED.{f}" for f in PROFILE_FIELDS)
    async with _pool().connection() as conn:
        await conn.execute(
            f"INSERT INTO profile (id, {columns}) VALUES (1, {', '.join(['%s'] * len(PROFILE_FIELDS))}) "
            f"ON CONFLICT (id) DO UPDATE SET {updates}, updated_at = now()",
            values,
        )


async def load_weights() -> dict:
    row = await _fetchone(
        "SELECT weights FROM preference_weights WHERE approved_at IS NOT NULL ORDER BY version DESC LIMIT 1")
    return row["weights"] if row else {}


async def save_weights(weights: dict) -> int:
    row = await _fetchone(
        "INSERT INTO preference_weights (weights, approved_at) VALUES (%s, now()) RETURNING version", (Jsonb(weights),))
    return row["version"]


MANUAL_SOURCE = "telegram"  # dikirim pengguna sendiri lewat bot (WF5)

# --- screen_jobs -------------------------------------------------------------

async def recent_jobs(window_days: int) -> list[dict]:
    """Lowongan unik N hari terakhir untuk dedup berdasarkan nama."""
    rows = await _fetchall(
        "SELECT id, normalized FROM jobs WHERE normalized IS NOT NULL AND duplicate_of IS NULL "
        "AND created_at > now() - make_interval(days => %s)", (window_days,))
    return [{"id": str(r["id"]), "normalized": r["normalized"]} for r in rows]


async def nearest_job(vector: list[float], window_days: int) -> tuple[str, float] | None:
    """Lowongan unik terdekat dalam N hari terakhir: (job_id, kemiripan cosine)."""
    row = await _fetchone(
        "SELECT id, 1 - (embedding <=> %s::vector) AS similarity FROM jobs "
        "WHERE embedding IS NOT NULL AND duplicate_of IS NULL AND created_at > now() - make_interval(days => %s) "
        "ORDER BY embedding <=> %s::vector LIMIT 1",
        (_vector(vector), window_days, _vector(vector)),
    )
    return (str(row["id"]), row["similarity"]) if row else None


def _url_hash(url: str | None) -> str | None:
    return hashlib.sha256(url.strip().encode()).hexdigest() if url else None


async def save_screening(run_id: str | None, items: list[dict]) -> dict[str, str]:
    """Simpan lowongan + skor. Kembalikan peta job_id batch → id di DB (URL yang sudah ada memakai baris lama)."""
    ids: dict[str, str] = {}
    # Lowongan unik dulu, supaya duplicate_of selalu menunjuk baris yang sudah ada.
    ordered = sorted(items, key=lambda i: i.get("duplicate_of") is not None)
    async with _pool().connection() as conn, conn.transaction():
        for item in ordered:
            normalized = item.get("normalized") or {}
            duplicate_of = item.get("duplicate_of")
            row = await (await conn.execute(
                "INSERT INTO jobs (id, source, url, url_hash, raw_text, normalized, embedding, status, duplicate_of, deadline) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s) "
                # URL sudah ada → pakai baris lama; isi ulang hanya jika dulu gagal dibaca atau dikirim manual pengguna
                # (dan hasil barunya berhasil dibaca).
                "ON CONFLICT (url_hash) DO UPDATE SET "
                + ", ".join(f"{col} = CASE WHEN jobs.status = 'needs_review' OR (EXCLUDED.source = '{MANUAL_SOURCE}' "
                            f"AND EXCLUDED.status <> 'needs_review') THEN EXCLUDED.{col} ELSE jobs.{col} END"
                            for col in ("raw_text", "normalized", "embedding", "status", "deadline"))
                + " RETURNING id",
                (item["job_id"], item.get("source") or "unknown", item.get("url"), _url_hash(item.get("url")),
                 item["raw"], Jsonb(normalized) if normalized else None,
                 _vector(item["embedding"]) if item.get("embedding") else None,
                 "needs_review" if item.get("status") == "needs_review" else "screened",
                 ids.get(duplicate_of, duplicate_of), parse_date(normalized.get("deadline"))),
            )).fetchone()
            ids[item["job_id"]] = str(row["id"])
            if item.get("fit") or item.get("red_flag"):
                fit, flag = item.get("fit") or {}, item.get("red_flag") or {}
                await conn.execute(
                    "INSERT INTO job_scores (job_id, run_id, fit_score, breakdown, reasons, missing_info, confidence, "
                    "red_flag_risk, red_flag_signals) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (row["id"], run_id, fit.get("score"), Jsonb(fit.get("breakdown")), Jsonb(fit.get("reasons")),
                     Jsonb(fit.get("missing_info")), fit.get("confidence"), flag.get("risk"), Jsonb(flag.get("signals"))),
                )
    return ids


# --- dipanggil n8n ------------------------------------------------------------

async def unknown_urls(urls: list[str]) -> list[str]:
    """URL yang belum pernah berhasil diproses (dedup kasar sebelum LLM). needs_review boleh dicoba lagi."""
    hashes = {_url_hash(u): u for u in urls if u}
    rows = await _fetchall("SELECT url_hash FROM jobs WHERE url_hash = ANY(%s) AND status <> 'needs_review'",
                           (list(hashes),))
    known = {r["url_hash"] for r in rows}
    return [u for h, u in hashes.items() if h not in known]


async def insert_feedback(job_id: str, decision: str, reason: str | None) -> bool:
    if await _fetchone("SELECT 1 FROM jobs WHERE id = %s", (job_id,)) is None:
        return False
    async with _pool().connection() as conn:
        await conn.execute("INSERT INTO feedback (job_id, decision, reason) VALUES (%s, %s, %s)",
                           (job_id, decision, reason))
    return True


async def set_skip_reason(job_id: str, reason: str) -> bool:
    """Isi alasan pada keputusan 'skip' terbaru (bukan baris baru, supaya tidak terhitung dua keputusan)."""
    row = await _fetchone(
        "UPDATE feedback SET reason = %s WHERE id = (SELECT id FROM feedback WHERE job_id = %s AND decision = 'skip' "
        "ORDER BY created_at DESC LIMIT 1) RETURNING id", (reason, job_id))
    return row is not None


REMINDER_DAYS = (3, 1)  # H-3 dan H-1
STALE_DAYS = 14


async def reminders() -> dict:
    deadlines = await _fetchall(
        "SELECT DISTINCT j.id AS job_id, j.normalized->>'title' AS title, j.normalized->>'company' AS company, "
        "j.url, j.deadline, j.deadline - current_date AS days_left FROM jobs j "
        "JOIN feedback f ON f.job_id = j.id AND f.decision IN ('apply', 'save') "
        "LEFT JOIN applications a ON a.job_id = j.id "
        "WHERE j.deadline - current_date = ANY(%s) AND coalesce(a.status, 'draft') = 'draft' ORDER BY j.deadline",
        (list(REMINDER_DAYS),))
    stale = await _fetchall(
        "SELECT a.job_id, j.normalized->>'title' AS title, j.normalized->>'company' AS company, a.applied_on "
        "FROM applications a JOIN jobs j ON j.id = a.job_id "
        "WHERE a.status = 'sent' AND a.updated_at::date = current_date - %s", (STALE_DAYS,))
    return {"deadlines": [{**r, "job_id": str(r["job_id"])} for r in deadlines],
            "stale": [{**r, "job_id": str(r["job_id"])} for r in stale]}


# --- application_kit, learn_preferences, chat --------------------------------

async def get_job(job_id: str) -> dict | None:
    return await _fetchone(
        "SELECT j.id, j.url, j.normalized, j.raw_text, j.deadline, s.fit_score, s.reasons, s.breakdown, "
        "s.missing_info, s.red_flag_risk, s.red_flag_signals FROM jobs j "
        "LEFT JOIN LATERAL (SELECT * FROM job_scores WHERE job_id = j.id ORDER BY created_at DESC LIMIT 1) s ON true "
        "WHERE j.id = %s", (job_id,))


async def save_kit(job_id: str, kit: dict[str, Any]) -> None:
    async with _pool().connection() as conn:
        await conn.execute(
            "INSERT INTO applications (job_id, kit) VALUES (%s, %s) "
            "ON CONFLICT (job_id) DO UPDATE SET kit = EXCLUDED.kit, updated_at = now()", (job_id, Jsonb(kit)))


async def recent_feedback(days: int) -> list[dict]:
    return await _fetchall(
        "SELECT f.decision, f.reason, j.normalized FROM feedback f JOIN jobs j ON j.id = f.job_id "
        "WHERE f.created_at > now() - make_interval(days => %s) ORDER BY f.created_at", (days,))


SEARCH_LIMIT_MAX = 20


async def search_jobs(query: str, vector: list[float] | None, filters: dict, limit: int) -> list[dict]:
    """Pencarian hybrid: kemiripan makna (pgvector) + kata kunci (full-text), digabung dengan Reciprocal Rank Fusion."""
    # Cukup salah satu kata cocok; ts_rank menaikkan yang paling banyak cocok. Semua kata wajib = "data analyst fintech" kosong.
    query = " OR ".join(w for w in re.findall(r"\w+", query) if w.lower() != "or")
    where = ["j.duplicate_of IS NULL"]
    params: list[Any] = []
    if filters.get("work_mode"):
        where.append("j.normalized->>'work_mode' = %s"); params.append(filters["work_mode"])
    if filters.get("level"):
        where.append("j.normalized->>'level' = %s"); params.append(filters["level"])
    if filters.get("min_score") is not None:
        where.append("s.fit_score >= %s"); params.append(filters["min_score"])
    if filters.get("deadline_within_days") is not None:
        where.append("j.deadline BETWEEN current_date AND current_date + %s"); params.append(filters["deadline_within_days"])
    if filters.get("exclude_high_risk", True):
        where.append("coalesce(s.red_flag_risk, 'low') <> 'high'")

    # Baris tanpa embedding tidak ikut peringkat makna.
    vector_rank = ("CASE WHEN j.embedding IS NOT NULL THEN row_number() OVER (ORDER BY j.embedding <=> %s::vector) END"
                   if vector else "NULL::bigint")
    # Ada kata kunci/vektor → hanya kembalikan yang cocok, supaya chat bisa menjawab "tidak ada".
    # ponytail: tanpa batas kemiripan minimum untuk vektor; kalibrasi setelah model embedding dipilih.
    matches = (["tm"] if query else []) + (["vr IS NOT NULL"] if vector else [])
    text_rank = ("row_number() OVER (ORDER BY ts_rank(to_tsvector('simple', j.raw_text), "
                 "websearch_to_tsquery('simple', %s)) DESC)") if query else "NULL::bigint"
    text_match = "to_tsvector('simple', j.raw_text) @@ websearch_to_tsquery('simple', %s)" if query else "false"
    rank_params = ([_vector(vector)] if vector else []) + ([query] if query else []) + ([query] if query else [])

    sql = (
        "WITH c AS (SELECT j.id, j.url, j.normalized, j.deadline, s.fit_score, s.reasons, s.red_flag_risk, "
        f"{vector_rank} AS vr, {text_rank} AS tr, {text_match} AS tm "
        "FROM jobs j LEFT JOIN LATERAL (SELECT * FROM job_scores WHERE job_id = j.id ORDER BY created_at DESC LIMIT 1) s "
        f"ON true WHERE {' AND '.join(where)}) "
        "SELECT id, url, normalized, deadline, fit_score, reasons, red_flag_risk, "
        "coalesce(1.0 / (60 + vr), 0) + CASE WHEN tm THEN 1.0 / (60 + tr) ELSE 0 END AS relevance FROM c "
        f"WHERE {' OR '.join(matches) or 'true'} "
        "ORDER BY relevance DESC, fit_score DESC NULLS LAST LIMIT %s"
    )
    return await _fetchall(sql, tuple(rank_params + params + [min(limit, SEARCH_LIMIT_MAX)]))


async def list_applications(status: str | None) -> list[dict]:
    return await _fetchall(
        "SELECT a.job_id, a.status, a.applied_on, a.notes, a.updated_at, j.normalized->>'title' AS title, "
        "j.normalized->>'company' AS company, j.deadline FROM applications a JOIN jobs j ON j.id = a.job_id "
        "WHERE %s::text IS NULL OR a.status = %s ORDER BY a.updated_at DESC LIMIT 50", (status, status))


async def update_application_status(job_id: str, status: str) -> bool:
    """Buat/ubah status lamaran. False jika lowongannya tidak ada."""
    if await _fetchone("SELECT 1 FROM jobs WHERE id = %s", (job_id,)) is None:
        return False
    async with _pool().connection() as conn:
        await conn.execute(
            "INSERT INTO applications (job_id, status, applied_on) "
            "VALUES (%s, %s, CASE WHEN %s = 'sent' THEN current_date END) "
            "ON CONFLICT (job_id) DO UPDATE SET status = EXCLUDED.status, updated_at = now(), "
            "applied_on = coalesce(applications.applied_on, EXCLUDED.applied_on)",
            (job_id, status, status))
    return True
