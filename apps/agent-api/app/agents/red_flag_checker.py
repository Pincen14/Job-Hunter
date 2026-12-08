"""Red Flag Checker: LLM + aturan. Aturan menangkap sinyal kuat yang tidak boleh lolos walau LLM bilang aman."""
import re

from app.agents import llm
from app.agents.schemas import RedFlag

# Sinyal kuat (docs/PROMPTS.md: permintaan biaya / data sensitif → risiko tinggi).
STRONG_SIGNALS = {
    "meminta biaya dari pelamar": re.compile(
        r"biaya (pendaftaran|administrasi|pelatihan|training|seragam|medical|medis)|"
        r"(transfer|bayar|deposit)\s+(sebesar|rp)|registration fee", re.I),
    "meminta data sensitif di awal": re.compile(
        r"(foto|scan)\s+ktp|nomor rekening|no\.? rek|kode otp|\botp\b|pin atm", re.I),
}


def rule_signals(raw_text: str) -> list[str]:
    return [label for label, pattern in STRONG_SIGNALS.items() if pattern.search(raw_text)]


def apply_rules(result: RedFlag, raw_text: str) -> RedFlag:
    hits = [s for s in rule_signals(raw_text) if s not in result.signals]
    if not hits:
        return result
    return result.model_copy(update={
        "risk": "high",
        "signals": [*result.signals, *hits],
        "explanation": (result.explanation + " Terdeteksi aturan: " + "; ".join(hits) + ".").strip(),
    })


async def check(normalized: dict, raw_text: str) -> RedFlag | None:
    prompt = llm.render("red_flag_checker", normalized=llm.as_json(normalized), raw_text=raw_text)
    result = await llm.structured("fast", prompt, RedFlag)
    return None if result is None else apply_rules(result, raw_text)
