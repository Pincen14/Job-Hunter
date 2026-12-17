"""Red Flag Checker: catat hal yang perlu dipastikan sebelum melamar. Melaporkan fakta di teks, tidak menilai perusahaan.

LLM + aturan: aturan menjaga agar permintaan uang/data sensitif tidak pernah lolos walau LLM melewatkannya.
"""
import re

from app.agents import llm
from app.agents.schemas import RedFlag

STRONG_SIGNALS = {
    "ada permintaan biaya ke pelamar": re.compile(
        r"biaya (pendaftaran|administrasi|pelatihan|training|seragam|medical|medis)|(paket|biaya) membership|"
        r"(transfer|bayar|deposit)\s+(sebesar|rp)|registration fee", re.I),
    "ada permintaan data sensitif di awal": re.compile(
        r"(foto|scan)\s+ktp|nomor rekening|no\.? rek|kode otp|\botp\b|pin atm", re.I),
}
ADVICE = "Pastikan dulu lewat kontak resmi perusahaan sebelum mengirim uang atau data pribadi."


def rule_signals(raw_text: str) -> list[str]:
    return [label for label, pattern in STRONG_SIGNALS.items() if pattern.search(raw_text)]


def apply_rules(result: RedFlag, raw_text: str) -> RedFlag:
    hits = rule_signals(raw_text)
    if not hits or result.risk == "high":
        return result
    return result.model_copy(update={"risk": "high", "signals": [*result.signals, *hits],
                                     "explanation": f"Di teks lowongan {' dan '.join(hits)}. {ADVICE}"})


async def check(normalized: dict, raw_text: str) -> RedFlag | None:
    prompt = llm.render("red_flag_checker", normalized=llm.as_json(normalized), raw_text=raw_text)
    result = await llm.structured("light", prompt, RedFlag)
    return None if result is None else apply_rules(result, raw_text)
