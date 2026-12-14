"""Pecah satu email job alert menjadi satu item per lowongan, berdasarkan link lowongan di HTML-nya.

ponytail: heuristik pola URL (LinkedIn, JobStreet, Glints, Indeed, Kalibrr, Dealls, ...). Portal yang membungkus link
dengan pelacak buram tidak dikenali → email diproses utuh; tambah pola di sini setelah ada contoh email aslinya.
"""
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

MAX_JOBS = 50
MAX_RAW = 20_000

# ID/slug lowongan harus memuat angka, supaya menu seperti /jobs/search tidak ikut; /loker/ & /lowongan/ cukup slug.
JOB_PATH = re.compile(r"/(?:jobs?|vacanc(?:y|ies)|opportunities/jobs)/(?:[^?#]*\d)|/(?:loker|lowongan)/[^/?#]{4,}", re.I)
NAV_LINK = re.compile(r"unsubscribe|berhenti|/(?:jobs/)?(?:search|alerts?|settings|preferences|collections)\b", re.I)
BLOCK_TAGS = {"p", "div", "tr", "td", "li", "br", "table", "h1", "h2", "h3", "h4"}
SKIP_TAGS = {"style", "script", "title"}


def job_url(href: str) -> str | None:
    """URL lowongan tanpa parameter pelacak, atau None jika bukan link lowongan."""
    try:
        parts = urlsplit(href.strip())
        query = parse_qs(parts.query)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    for values in query.values():  # link pembungkus: ...?url=https://portal/job/123
        if values[0].startswith("http") and (inner := job_url(values[0])):
            return inner
    base = f"https://{parts.netloc.lower()}"
    if "jk" in query:  # Indeed: ID ada di query
        return f"{base}/viewjob?jk={query['jk'][0]}"
    if NAV_LINK.search(parts.path) or not JOB_PATH.search(parts.path):
        return None
    return base + parts.path.replace("/comm/jobs/", "/jobs/").rstrip("/")


class _AlertParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text: list[str] = []
        self.cards: dict[str, list[str]] = {}
        self.current: str | None = None
        self.skipping = 0

    def _add(self, value: str) -> None:
        self.text.append(value)
        if self.current:
            self.cards[self.current].append(value)

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skipping += 1
        href = dict(attrs).get("href") if tag == "a" else None
        if href and (url := job_url(href)):
            self.current = url
            self.cards.setdefault(url, [])
        elif href and NAV_LINK.search(href):
            self.current = None  # footer/menu: jangan ikut ke lowongan terakhir
        if tag in BLOCK_TAGS:
            self._add("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skipping:
            self.skipping -= 1

    def handle_data(self, data):
        if not self.skipping:
            self._add(data)


def _clean(chunks: list[str]) -> str:
    lines = (" ".join(line.split()) for line in "".join(chunks).split("\n"))
    return "\n".join(line for line in lines if line)[:MAX_RAW]


def split_email(message_id: str, subject: str, html: str, text: str) -> list[dict]:
    parser = _AlertParser()
    parser.feed(html)
    parser.close()
    cards = {url: raw for url, chunks in parser.cards.items() if (raw := _clean(chunks))}

    if len(cards) > 1:
        return [{"source": "email-alert", "url": url, "raw": raw} for url, raw in list(cards.items())[:MAX_JOBS]]
    # Satu lowongan atau link tidak dikenali: pakai seluruh isi email (deskripsi bisa ada sebelum link-nya).
    whole = f"{subject}\n{text or _clean(parser.text)}".strip()[:MAX_RAW]
    return [{"source": "email-alert", "url": next(iter(cards), f"gmail:{message_id}"), "raw": whole}] if whole else []
