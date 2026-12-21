"""LLM tiruan (OpenAI-compatible, meniru Groq) + Telegram Bot API tiruan, untuk uji beban tanpa kuota & tanpa spam.

Perilaku ditentukan penanda di teks lowongan supaya hasil yang benar bisa diprediksi:
  title=..|company=..|loc=..   → hasil Normalizer (title kosong → needs_review)
  SCAM=1                       → Red Flag risk high
  LOOP (di judul)              → Claim Checker selalu menolak pembuka → revisi 2× lalu give_up
  ONCE (di judul)              → Claim Checker menolak draft pertama, menerima revisi
5% request dibalas 429 (seperti rate limit Groq) untuk menguji retry.
"""
import json
import random
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RATE_LIMIT_CHANCE = 0.05
lock = threading.Lock()
stats = {"llm": {}, "llm_429": 0, "telegram": [], "message_id": 0}


def structured(name: str, prompt: str) -> dict:
    if name == "NormalizedJob":
        m = re.search(r"title=([^|]*)\|company=([^|]*)\|loc=([^|\n\"\\]*)", prompt)
        title, company, loc = (m.groups() if m else ("", "", ""))
        return {"title": title or None, "company": company or None, "location": loc or None, "work_mode": "hybrid",
                "level": "junior", "salary": {"min": None, "max": None, "currency": "IDR"}, "must_have": ["SQL", "Python"],
                "nice_to_have": [], "deadline": None, "apply_method": "email", "confidence": 0.9}
    if name == "RedFlag":
        scam = "SCAM=1" in prompt
        return {"risk": "high" if scam else "low", "signals": ["ada permintaan biaya ke pelamar"] if scam else [],
                "explanation": "Lowongan meminta biaya." if scam else ""}
    if name == "FitJudgment":
        return {"skills": [{"skill": "SQL", "status": "terpenuhi", "evidence": "skills: SQL"},
                           {"skill": "Python", "status": "sebagian", "evidence": "skills: Python"}],
                "interest": "inti", "location": "sesuai", "matched_preferences": [], "dealbreaker": None,
                "reasons": ["Skill SQL sesuai"], "missing_info": [], "confidence": 0.8}
    if name == "GapAnalysis":
        return {"met": [{"requirement": "SQL", "evidence": "skills"}], "partial": [], "missing": [], "talking_points": ["SQL"]}
    if name == "CvSuggestion":
        return {"bullets": [{"original_ref": "exp1", "rewritten": "Membuat dashboard penjualan"}], "keywords": ["SQL"],
                "section_order": ["Pengalaman"], "notes": ""}
    if name == "CoverLetterDraft":
        note = re.search(r"Catatan revisi \(bisa kosong\):\n(.*?)\n\nBalas", prompt, re.S)
        revised = bool(note and note.group(1).strip() not in ("", "-"))
        return {"subject": "Lamaran", "opening": "Saya melamar posisi ini" + (" setelah revisi." if revised else "."),
                "experience_intro": "Pengalaman saya:", "experience_numbers": [1, 2], "closing": "Terima kasih."}
    if name == "ClaimReview":
        numbered = re.findall(r"^\[(\d+)\] (.*)$", prompt, re.M)
        loop, once = "LOOP" in prompt, "ONCE" in prompt
        verdicts = []
        for n, sentence in numbered:
            bad = "Saya melamar" in sentence and (loop or (once and "revisi" not in sentence))
            verdicts.append({"n": int(n), "is_claim": bad, "supported": not bad, "evidence": "",
                             "why": "tidak ada di profil" if bad else ""})
        return {"verdicts": verdicts, "fix_instructions": "Hapus kalimat pembuka." if any(v["is_claim"] for v in verdicts) else ""}
    if name == "PreferenceProposal":
        return {"patterns": [{"pattern": "Sering melewati lowongan onsite", "examples": ["a", "b"]}],
                "proposed_weights": [{"dimension": "onsite", "weight": -0.3}], "message_to_user": "Usulan bobot baru."}
    raise ValueError(f"skema tidak dikenal: {name}")


def chat_reply(messages: list) -> dict:
    last = messages[-1]
    if last["role"] == "tool":
        return {"content": json.dumps({"reply": "Sudah aku cek ya.", "citations": []})}
    text = last.get("content") or ""
    text = text if isinstance(text, str) else json.dumps(text)
    call = None
    job = re.search(r"status ([0-9a-f-]{36})", text)
    if job:
        call = ("ubah_status_lamaran", {"job_id": job.group(1), "status": "sent"})
    elif "cari" in text:
        call = ("cari_lowongan", {"query": "data"})
    if not call:
        return {"content": json.dumps({"reply": "Halo, ada yang bisa dibantu soal karier?", "citations": []})}
    return {"content": "", "tool_calls": [{"id": f"call_{random.randrange(10**9)}", "type": "function",
                                            "function": {"name": call[0], "arguments": json.dumps(call[1])}}]}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code: int, payload: dict, headers: dict | None = None):
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/stats":
            with lock:
                return self._send(200, stats)
        self._send(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/reset":
            with lock:
                stats.update(llm={}, llm_429=0, telegram=[])
            return self._send(200, {"ok": True})
        if self.path.startswith("/bot"):
            method = self.path.rsplit("/", 1)[-1]
            with lock:
                stats["message_id"] += 1
                stats["telegram"].append({"method": method, "body": body, "at": time.time()})
                mid = stats["message_id"]
            return self._send(200, {"ok": True, "result": {"message_id": mid} if method != "answerCallbackQuery" else True})
        if self.path.endswith("/chat/completions"):
            time.sleep(random.uniform(0.02, 0.3))
            if random.random() < RATE_LIMIT_CHANCE:
                with lock:
                    stats["llm_429"] += 1
                return self._send(429, {"error": {"message": "Rate limit reached", "type": "tokens"}}, {"retry-after-ms": "50"})
            fmt = body.get("response_format") or {}
            name = (fmt.get("json_schema") or {}).get("name")
            with lock:
                stats["llm"][name or "chat"] = stats["llm"].get(name or "chat", 0) + 1
            try:
                if name:
                    prompt = "\n".join(m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
                                       for m in body["messages"])
                    message = {"content": json.dumps(structured(name, prompt))}
                else:
                    message = chat_reply(body["messages"])
            except Exception as e:  # noqa: BLE001 — bug di tiruan harus kelihatan, bukan diam
                return self._send(500, {"error": {"message": f"mock error: {e}"}})
            choice = {"index": 0, "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
                      "message": {"role": "assistant", **message}}
            return self._send(200, {"id": "mock", "object": "chat.completion", "created": int(time.time()),
                                    "model": body.get("model", "mock"), "choices": [choice],
                                    "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}})
        self._send(404, {})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 9000), Handler).serve_forever()
