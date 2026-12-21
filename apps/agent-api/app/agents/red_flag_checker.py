"""Red Flag Checker: catat hal yang perlu dipastikan sebelum melamar. Melaporkan fakta di teks, tidak menilai perusahaan.

LLM + aturan: aturan menjaga agar permintaan uang/data sensitif tidak pernah lolos walau LLM melewatkannya.
"""
import re

from app.agents import llm
from app.agents.schemas import RedFlag

SENSITIVE = "ada permintaan data sensitif di awal"
STRONG_SIGNALS = {
    "ada permintaan biaya ke pelamar": re.compile(
        r"biaya (pendaftaran|administrasi|pelatihan|training|seragam|medical|medis)|(paket|biaya) membership|"
        r"(transfer|bayar|deposit)\s+(sebesar|rp)|registration fee", re.I),
    SENSITIVE: re.compile(
        r"(foto|scan)\s+ktp|nomor rekening|no\.? rek|kode otp|\botp\b|pin atm", re.I),
}
ADVICE = "Pastikan dulu lewat kontak resmi perusahaan sebelum mengirim uang atau data pribadi."
# Penyangkalan hanya frasa pungutan yang menempel langsung di depan frasa ("tidak memungut biaya pendaftaran",
# "tanpa biaya administrasi"). Sengaja sempit: aturan ini pengaman fail-closed, lebih baik salah tandai daripada lolos.
NEGATED = re.compile(r"\b(tidak (memungut|dipungut|dikenakan|ada|meminta|pernah meminta)|tanpa( dipungut)?|bebas)[ \t]+$", re.I)
# KTP/rekening yang baru diminta saat kontrak bukan permintaan "di awal". OTP/PIN tidak pernah dikecualikan.
LATER_STAGE = re.compile(r"diminta (pada|saat|di) tahap (penandatanganan )?kontrak", re.I)
NEVER_EXEMPT = re.compile(r"otp|pin", re.I)
_CLAUSE_END = ".!?\n,;"


def _clause(text: str, pos: int) -> str:
    start = max(text.rfind(c, 0, pos) for c in _CLAUSE_END) + 1
    ends = [i for i in (text.find(c, pos) for c in _CLAUSE_END) if i != -1]
    return text[start:min(ends, default=len(text))]


def _counts(label: str, text: str, match: re.Match) -> bool:
    if NEGATED.search(text[:match.start()]):
        return False
    exempt = label == SENSITIVE and not NEVER_EXEMPT.search(match.group()) and LATER_STAGE.search(_clause(text, match.start()))
    return not exempt


def rule_signals(raw_text: str) -> list[str]:
    return [label for label, pattern in STRONG_SIGNALS.items()
            if any(_counts(label, raw_text, m) for m in pattern.finditer(raw_text))]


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
