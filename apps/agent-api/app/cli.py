"""CLI lokal.

    python -m app.cli load-profile data/profile.example.json
    python -m app.cli screen data/samples/jobs.jsonl [--profile data/profile.example.json]

Jalan di container:  docker compose exec agent-api python -m app.cli screen /data/samples/jobs.jsonl
"""
import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path

from langchain_core.tracers.langchain import wait_for_all_tracers
from langgraph.checkpoint.memory import InMemorySaver

from app import db, repo, runs
from app.config import settings
from app.graphs import screen_jobs


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def format_digest(ranked: dict) -> str:
    """Pratinjau teks digest (format docs/PROMPTS.md → Digest Composer)."""
    lines = []
    for n, job in enumerate(ranked["top"], 1):
        lines += [f"{n}. {job['title']} — {job['company']} ({job['score']}/100)",
                  f"   📍 {job['location']} · {job['work_mode']} · ⏰ deadline {job['deadline'] or 'tidak disebut'}",
                  f"   💡 {job['reason']}"]
        if job["risk"] == "medium":
            lines.append(f"   🔍 {job['risk_explanation']}")
    if ranked["caution"]:
        lines.append("\n🔍 Cek dulu sebelum melamar")
        lines += [f"- {job['title'] or 'posisi tidak disebut'} — {job['company'] or 'perusahaan tidak disebut'}: {job['risk_explanation']}" for job in ranked["caution"]]
    counts = ranked["counts"]
    lines.append(f"\n{counts['total']} lowongan · {counts['duplicates']} duplikat · "
                 f"{len(ranked['needs_review'])} perlu dicek manual")
    return "\n".join(lines)


async def _with_db(work):
    pool = db.make_pool(settings.database_url)
    await pool.open()
    db.pool = pool
    try:
        await db.migrate(pool)
        return await work(pool)
    finally:
        wait_for_all_tracers()
        await pool.close()
        db.pool = None


async def load_profile(path: Path) -> None:
    await _with_db(lambda pool: repo.save_profile(json.loads(path.read_text(encoding="utf-8"))))
    print(f"profil dari {path} tersimpan")


async def screen(path: Path, profile_path: Path | None) -> None:
    graph_input = {"items": _read_jsonl(path)}
    if profile_path:
        graph_input["profile"] = json.loads(profile_path.read_text(encoding="utf-8"))

    async def work(pool):
        run_id = str(uuid.uuid4())
        await runs.create(pool, run_id, "screen_jobs", {"items_count": len(graph_input["items"])}, None)
        return await runs.execute(pool, screen_jobs.build(InMemorySaver()), "screen_jobs", run_id, graph_input, None)

    run = await _with_db(work)
    if run["status"] != "completed":
        sys.exit(f"run {run['run_id']} {run['status']}: {run['error']}")
    print(format_digest(run["output"]["ranked"]))


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("load-profile").add_argument("path", type=Path)
    screen_parser = sub.add_parser("screen")
    screen_parser.add_argument("path", type=Path)
    screen_parser.add_argument("--profile", type=Path)
    args = parser.parse_args()

    job = load_profile(args.path) if args.command == "load-profile" else screen(args.path, args.profile)
    # psycopg async tidak jalan di event loop default Windows (Proactor).
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    asyncio.run(job, loop_factory=loop_factory)


if __name__ == "__main__":
    main()
