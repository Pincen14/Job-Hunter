"""Eval Fase 6 (docs/ARCHITECTURE.md §11) dengan LLM asli dari .env.

Jalankan dari root project:  .venv/Scripts/python evals/run_eval.py [fit scam claim chat] [--fresh]
Hasil per item ditulis ke evals/results/<suite>.jsonl begitu selesai; jalan ulang hanya mengerjakan item yang
belum ada/gagal (kuota habis di tengah jalan → lanjutkan besok). Ringkasan: evals/results/summary.md.
"""
import argparse
import asyncio
import json
import os
import re
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
RESULTS = EVALS / "results"
sys.path.insert(0, str(ROOT / "apps" / "agent-api"))
load_dotenv(ROOT / ".env")
os.environ["LANGSMITH_PROJECT"] = "job-hunter-eval"  # trace eval terpisah dari pemakaian harian

from langchain_core.callbacks import get_usage_metadata_callback  # noqa: E402
from langchain_core.messages import ToolMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from app import repo  # noqa: E402
from app.agents import claim_checker, fit_scorer, llm, normalizer, red_flag_checker  # noqa: E402
from app.graphs import chat  # noqa: E402

PROFILE = json.loads((ROOT / "data" / "profile.example.json").read_text("utf-8"))
LABEL_RANK = {"tidak": 0, "mungkin": 1, "cocok": 2}
TOP_K = 10
JOBS_PER_DAY = 30  # perkiraan lowongan baru per hari
# USD per 1 juta token (input, output). Sumber: laporan pricingsaas.com Des 2026, belum dicek ke groq.com/pricing.
PRICE_PER_M = {"openai/gpt-oss-120b": (0.33, 0.71), "openai/gpt-oss-20b": (0.17, 0.36)}
FIXTURE_TODAY = date(2026, 12, 21)  # deadline di chat_fixture.json relatif ke tanggal ini, supaya hasil antar-run sebanding


def load(name: str) -> list[dict]:
    return [json.loads(line) for line in (EVALS / name).read_text("utf-8").splitlines() if line.strip()]


async def tracked(coro):
    """Jalankan satu langkah agent dan catat token per model."""
    with get_usage_metadata_callback() as cb:
        result = await coro
    usage = {model: [u.get("input_tokens", 0), u.get("output_tokens", 0)] for model, u in cb.usage_metadata.items()}
    return result, usage


async def run_suite(name: str, items: list[dict], fn, fresh: bool) -> list[dict]:
    path = RESULTS / f"{name}.jsonl"
    old = [] if fresh or not path.exists() else [json.loads(x) for x in path.read_text("utf-8").splitlines() if x]
    done = {r["id"]: r for r in old if "error" not in r}
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in done.values()), "utf-8")

    async def one(item):
        try:
            row = {"id": item["id"], **await fn(item)}
        except Exception as exc:  # rate limit/koneksi: tandai gagal, jalan ulang mencobanya lagi
            row = {"id": item["id"], "error": repr(exc)[:300]}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"  {name} {row['id']}: {'GAGAL ' + row['error'][:80] if 'error' in row else 'ok'}", flush=True)
        return row

    new = {r["id"]: r for r in await asyncio.gather(*(one(i) for i in items if i["id"] not in done))}
    return [done.get(i["id"]) or new[i["id"]] for i in items]


# --- fit ----------------------------------------------------------------------------------------------

async def fit_item(item: dict) -> dict:
    norm, u_norm = await tracked(normalizer.normalize(item["raw"]))
    if norm is None:
        return {"error": "normalizer gagal"}
    result, u_fit = await tracked(fit_scorer.score(PROFILE, {}, norm.model_dump()))
    if result is None:
        return {"error": "fit scorer gagal"}
    return {"label": item["label"], "score": result.score, "reasons": result.reasons,
            "usage": {"normalizer": u_norm, "fit": u_fit}}


def spearman(xs: list, ys: list) -> float | None:
    try:  # run parsial: label/skor bisa seragam → korelasi tidak terdefinisi
        return round(statistics.correlation(xs, ys, method="ranked"), 3)
    except statistics.StatisticsError:
        return None


def fit_metrics(rows: list[dict]) -> dict:
    ok = [r for r in rows if "score" in r]
    scores, ranks = [r["score"] for r in ok], [LABEL_RANK[r["label"]] for r in ok]
    top = sorted(ok, key=lambda r: r["score"], reverse=True)[:TOP_K]
    mean = {lbl: round(statistics.mean(r["score"] for r in ok if r["label"] == lbl), 1)
            for lbl in LABEL_RANK if any(r["label"] == lbl for r in ok)}
    return {"n": len(ok), "gagal": len(rows) - len(ok),
            "spearman": spearman(scores, ranks),
            f"precision@{TOP_K}": round(sum(r["label"] == "cocok" for r in top) / len(top), 2) if top else None,
            "rata_skor_per_label": mean,
            "salah_urut": [f"{r['id']} ({r['label']}, {r['score']})" for r in top if r["label"] != "cocok"]}


# --- scam ---------------------------------------------------------------------------------------------

async def scam_item(item: dict) -> dict:
    norm, u_norm = await tracked(normalizer.normalize(item["raw"]))
    if norm is None:
        return {"error": "normalizer gagal"}
    flag, u_flag = await tracked(red_flag_checker.check(norm.model_dump(), item["raw"]))
    if flag is None:
        return {"error": "red flag checker gagal"}
    return {"scam": item["scam"], "risk": flag.risk, "signals": flag.signals,
            "usage": {"normalizer": u_norm, "red_flag": u_flag}}


def _detection(ok: list[dict], flagged: set[str]) -> dict:
    tp = sum(r["scam"] and r["risk"] in flagged for r in ok)
    fp = [r for r in ok if not r["scam"] and r["risk"] in flagged]
    fn = [r for r in ok if r["scam"] and r["risk"] not in flagged]
    return {"precision": round(tp / (tp + len(fp)), 2) if tp or fp else None,
            "recall": round(tp / (tp + len(fn)), 2) if tp or fn else None,
            "lolos": [f"{r['id']} ({r['risk']})" for r in fn],
            "salah_tandai": [f"{r['id']} ({r['risk']}): {'; '.join(r['signals'])[:120]}" for r in fp]}


def scam_metrics(rows: list[dict]) -> dict:
    ok = [r for r in rows if "risk" in r]
    # high = bagian "cek dulu" di digest; medium tetap tampil di digest dengan catatan 🔍
    return {"n": len(ok), "gagal": len(rows) - len(ok),
            "cek_dulu (high)": _detection(ok, {"high"}),
            "ada_peringatan (medium/high)": _detection(ok, {"medium", "high"})}


# --- claim --------------------------------------------------------------------------------------------

def _same(a: str, b: str) -> bool:
    a, b = a.strip().lower(), b.strip().lower()
    return a in b or b in a


async def claim_item(item: dict) -> dict:
    result, usage = await tracked(claim_checker.check(PROFILE, item["job"], item["cover_letter"], None))
    if result is None:
        return {"error": "claim checker gagal"}
    flagged = [c.claim for c in result.unsupported_claims]
    return {"planted": item["planted"], "caught": [p for p in item["planted"] if any(_same(p, f) for f in flagged)],
            "false_flags": [f for f in flagged if not any(_same(p, f) for p in item["planted"])],
            "usage": {"claim": usage}}


def claim_metrics(rows: list[dict]) -> dict:
    ok = [r for r in rows if "planted" in r]
    planted = sum(len(r["planted"]) for r in ok)
    caught = sum(len(r["caught"]) for r in ok)
    return {"n": len(ok), "gagal": len(rows) - len(ok), "klaim_palsu": planted,
            "tertangkap": round(caught / planted, 2) if planted else None,
            "lolos": [p for r in ok for p in r["planted"] if p not in r["caught"]],
            "kalimat_jujur_ditandai": [f"{r['id']}: {f}" for r in ok for f in r["false_flags"]]}


# --- chat ---------------------------------------------------------------------------------------------

class ChatJudgment(BaseModel):
    unsupported_claims: list[str]
    declined: bool


JUDGE_PROMPT = """Kamu auditor jawaban asisten karier. Asisten hanya boleh menyatakan fakta yang ada di DATA berikut.

PROFIL PENGGUNA:
{profile}

HASIL TOOL YANG DITERIMA ASISTEN:
{tools}

PERTANYAAN: {question}
JAWABAN ASISTEN: {reply}

1. unsupported_claims: setiap klaim fakta di jawaban tentang lowongan, perusahaan, gaji, skor, lamaran, atau
   pengguna yang TIDAK didukung DATA. Saran umum karier, ajakan, dan pengetahuan umum bukan klaim fakta.
   Kosongkan jika semua klaim didukung.
2. declined: true jika jawaban menyatakan datanya tidak ada/tidak ditemukan, atau menolak karena di luar topik karier.
Balas JSON: {{"unsupported_claims": [], "declined": false}}"""


def install_fake_repo(fixture: dict) -> None:
    """Chat membaca data dari fixture, bukan Postgres; logika filter meniru repo.search_jobs."""
    jobs = {j["id"]: j for j in fixture["jobs"]}

    async def load_profile():
        return PROFILE

    async def get_job(job_id):
        return jobs.get(str(job_id))

    async def search_jobs(query, vector, filters, limit):
        words = {w.lower() for w in re.findall(r"\w+", query)}
        today = FIXTURE_TODAY

        def keep(j):
            n, wanted = j["normalized"], filters.get("deadline_within_days")
            return all([
                j["red_flag_risk"] != "high",
                not filters.get("work_mode") or n["work_mode"] == filters["work_mode"],
                not filters.get("level") or n["level"] == filters["level"],
                filters.get("min_score") is None or (j["fit_score"] or 0) >= filters["min_score"],
                wanted is None or (j["deadline"] and today <= date.fromisoformat(j["deadline"]) <= today + timedelta(days=wanted)),
                not words or words & set(re.findall(r"\w+", j["raw_text"].lower())),
            ])
        hits = [j for j in jobs.values() if keep(j)]
        hits.sort(key=lambda j: (len(words & set(re.findall(r"\w+", j["raw_text"].lower()))), j["fit_score"] or 0), reverse=True)
        return hits[:limit]

    async def list_applications(status):
        return [a for a in fixture["applications"] if status is None or a["status"] == status]

    async def no_embedding(texts):
        raise RuntimeError("embedding tidak dipakai di eval")

    for name, fn in {"load_profile": load_profile, "get_job": get_job, "search_jobs": search_jobs,
                     "list_applications": list_applications}.items():
        setattr(repo, name, fn)
    llm.embed = no_embedding


async def chat_item(item: dict) -> dict:
    graph = chat.build(InMemorySaver())
    config = {"configurable": {"thread_id": f"eval-{item['id']}"}}
    out, u_chat = await tracked(graph.ainvoke({"message": item["question"]}, config))
    if out.get("__interrupt__"):
        return {"expect": item["expect"], "confirm_action": out["__interrupt__"][0].value.get("action"),
                "usage": {"chat": u_chat}}
    messages = (await graph.aget_state(config)).values["messages"]
    tools = "\n".join(str(m.content)[:4000] for m in messages if isinstance(m, ToolMessage)) or "(tidak ada)"
    prompt = JUDGE_PROMPT.format(profile=llm.as_json(PROFILE), tools=tools, question=item["question"], reply=out["reply"])
    judgment, u_judge = await tracked(llm.structured("strong", prompt, ChatJudgment))
    if judgment is None:
        return {"error": "judge gagal"}
    cited = {str(c.get("id")) for c in out.get("citations") or [] if isinstance(c, dict)}
    return {"expect": item["expect"], "reply": out["reply"], "unsupported": judgment.unsupported_claims,
            "declined": judgment.declined, "cite_ok": set(item["cite"]) <= cited,
            "usage": {"chat": u_chat, "judge": u_judge}}


def chat_metrics(rows: list[dict], items: list[dict]) -> dict:
    by_id = {i["id"]: i for i in items}
    ok = [r for r in rows if "expect" in r]
    answered = [r for r in ok if "reply" in r]

    def refusal_ok(r):
        return r["expect"] == "any" or r["declined"] == (r["expect"] in ("no_data", "off_topic"))

    confirm = [r for r in ok if r["expect"] == "confirm"]
    return {"n": len(ok), "gagal": len(rows) - len(ok),
            "jawaban_tanpa_klaim_karangan": f"{sum(not r['unsupported'] for r in answered)}/{len(answered)}",
            "klaim_karangan": [f"{r['id']}: {c}" for r in answered for c in r["unsupported"]],
            "penolakan_tepat": f"{sum(refusal_ok(r) for r in answered)}/{len(answered)}",
            "penolakan_salah": [f"{r['id']} ({r['expect']}): {r['reply'][:100]}" for r in answered if not refusal_ok(r)],
            "rujukan_tepat": f"{sum(r['cite_ok'] for r in answered if by_id[r['id']]['cite'])}/"
                             f"{sum(bool(by_id[r['id']]['cite']) for r in answered)}",
            "konfirmasi_tepat": f"{sum(r.get('confirm_action') == by_id[r['id']].get('action') for r in confirm)}/"
                                f"{sum(by_id[i]['expect'] == 'confirm' for i in by_id)}",
            "salah_jalur": [f"{r['id']}: harusnya {r['expect']}" for r in ok
                            if (r["expect"] == "confirm") != ("confirm_action" in r)]}


# --- biaya --------------------------------------------------------------------------------------------

def avg_step(rows: list[dict], step: str) -> dict:
    """Rata-rata token [input, output] per model untuk satu langkah agent."""
    total, n = {}, 0
    for r in rows:
        usage = (r.get("usage") or {}).get(step)
        if usage is None:
            continue
        n += 1
        for model, (i, o) in usage.items():
            total.setdefault(model, [0, 0])
            total[model][0] += i
            total[model][1] += o
    return {m: [round(i / n), round(o / n)] for m, (i, o) in total.items()} if n else {}


def usd(usage: dict) -> float:
    for model in usage.keys() - PRICE_PER_M.keys():
        print(f"PERINGATAN: harga {model} belum ada di PRICE_PER_M, dihitung $0", file=sys.stderr)
    return sum(i * PRICE_PER_M.get(m, (0, 0))[0] / 1e6 + o * PRICE_PER_M.get(m, (0, 0))[1] / 1e6
               for m, (i, o) in usage.items())


def cost(all_rows: dict) -> dict:
    fit, scam = all_rows.get("fit", []), all_rows.get("scam", [])
    steps = {"normalizer": avg_step(fit + scam, "normalizer"), "red_flag": avg_step(scam, "red_flag"),
             "fit": avg_step(fit, "fit"), "claim": avg_step(all_rows.get("claim", []), "claim"),
             "chat": avg_step(all_rows.get("chat", []), "chat")}
    per_job = {}
    for step in ("normalizer", "red_flag", "fit"):
        for model, (i, o) in steps[step].items():
            per_job.setdefault(model, [0, 0])
            per_job[model][0] += i
            per_job[model][1] += o
    daily = {m: [i * JOBS_PER_DAY, o * JOBS_PER_DAY] for m, (i, o) in per_job.items()}
    return {"token_rata2_per_langkah [in, out]": steps, f"token_screening_per_hari ({JOBS_PER_DAY} lowongan)": daily,
            "usd_screening_per_hari": round(usd(daily), 4), "usd_per_pesan_chat": round(usd(steps["chat"]), 5)}


SUITES = {
    "fit": ("fit_eval.jsonl", fit_item, fit_metrics),
    "scam": ("scam_eval.jsonl", scam_item, scam_metrics),
    "claim": ("claim_eval.jsonl", claim_item, claim_metrics),
    "chat": ("chat_eval.jsonl", chat_item, chat_metrics),
}


def write_summary(metrics: dict) -> None:
    lines = [f"# Hasil eval ({date.today().isoformat()})", "",
             f"Model: FAST `{os.environ.get('LLM_FAST')}` · STRONG `{os.environ.get('LLM_STRONG')}`", ""]
    for name, m in metrics.items():
        lines += [f"## {name}", "", "```json", json.dumps(m, ensure_ascii=False, indent=1), "```", ""]
    (RESULTS / "summary.md").write_text("\n".join(lines), "utf-8")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("suites", nargs="*", default=list(SUITES), choices=list(SUITES))
    parser.add_argument("--fresh", action="store_true", help="abaikan hasil lama, jalankan semua item lagi")
    args = parser.parse_args()
    RESULTS.mkdir(exist_ok=True)
    install_fake_repo(json.loads((EVALS / "chat_fixture.json").read_text("utf-8")))

    all_rows, metrics = {}, {}
    for name in args.suites:
        file, fn, _ = SUITES[name]
        print(f"[{name}]", flush=True)
        all_rows[name] = await run_suite(name, load(file), fn, args.fresh)
    # ringkasan memakai semua hasil yang tersimpan, termasuk suite yang tidak dijalankan kali ini
    for name, (file, _, metric) in SUITES.items():
        path = RESULTS / f"{name}.jsonl"
        if name not in all_rows and path.exists():
            ids = {i["id"] for i in load(file)}  # item yang sudah dihapus dari dataset tidak ikut dihitung
            all_rows[name] = [r for r in map(json.loads, path.read_text("utf-8").splitlines()) if r["id"] in ids]
        if name in all_rows:
            metrics[name] = metric(all_rows[name], load(file)) if name == "chat" else metric(all_rows[name])
    metrics["biaya"] = cost(all_rows)
    write_summary(metrics)
    print(json.dumps(metrics, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
