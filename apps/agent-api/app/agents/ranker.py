"""Ranker (tanpa LLM): urut skor + bonus deadline dekat, maks 2 lowongan per perusahaan di top 10."""
from collections import Counter
from datetime import date

from app.agents.deduplicator import company_key

TOP_N = 10
MAX_PER_COMPANY = 2
DEADLINE_BONUS = ((3, 5), (7, 3))  # (≤ hari lagi, bonus poin)


def parse_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def deadline_bonus(deadline: date | None, today: date) -> int:
    if deadline is None or deadline < today:
        return 0
    days_left = (deadline - today).days
    return next((bonus for limit, bonus in DEADLINE_BONUS if days_left <= limit), 0)


def summary(item: dict) -> dict:
    """Ringkasan siap pakai untuk digest Telegram (n8n WF2)."""
    n, fit, flag = item.get("normalized") or {}, item.get("fit") or {}, item.get("red_flag") or {}
    return {
        "job_id": item["job_id"], "url": item.get("url"), "title": n.get("title"), "company": n.get("company"),
        "location": n.get("location"), "work_mode": n.get("work_mode"), "deadline": n.get("deadline"),
        "score": fit.get("score"), "reason": (fit.get("reasons") or [None])[0],
        "risk": flag.get("risk"), "risk_explanation": flag.get("explanation"),
    }


def rank(items: list[dict], today: date) -> dict:
    def expired(item: dict) -> bool:
        deadline = parse_date(item["normalized"].get("deadline"))
        return deadline is not None and deadline < today

    scored = [i for i in items if i.get("fit") and not i.get("duplicate_of") and not expired(i)]
    scored.sort(key=lambda i: i["fit"]["score"] + deadline_bonus(parse_date(i["normalized"].get("deadline")), today),
                reverse=True)

    top, per_company = [], Counter()
    for item in scored:
        company = company_key(item["normalized"].get("company"))
        if company and per_company[company] >= MAX_PER_COMPANY:
            continue
        per_company[company] += 1
        top.append(summary(item))
        if len(top) == TOP_N:
            break

    return {
        "top": top,
        "caution": [summary(i) for i in items if (i.get("red_flag") or {}).get("risk") == "high" and not i.get("duplicate_of")],
        "needs_review": [{"job_id": i["job_id"], "url": i.get("url")} for i in items if i.get("status") == "needs_review"],
        "counts": {
            "total": len(items),
            "duplicates": sum(1 for i in items if i.get("duplicate_of")),
            "scored": len(scored),
        },
    }
