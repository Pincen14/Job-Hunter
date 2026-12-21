import hashlib
import hmac

import pytest

from app.runs import is_allowed_callback, sign, validate_storable

PREFIX = "http://n8n:5678/webhook/"


def test_signature_cocok_dengan_hmac_sha256_standar():
    body = b'{"run_id": "abc", "status": "completed"}'

    expected = "sha256=" + hmac.new(b"rahasia", body, hashlib.sha256).hexdigest()

    assert sign(body, "rahasia") == expected


def test_signature_berubah_jika_body_atau_secret_berubah():
    body = b'{"status": "completed"}'

    assert sign(body, "a") != sign(body, "b")
    assert sign(body, "a") != sign(body + b" ", "a")


@pytest.mark.parametrize("url", [
    "http://n8n:5678/webhook/screen-done",
    "http://n8n:5678/webhook/abc/def",
])
def test_callback_di_bawah_prefix_diterima(url):
    assert is_allowed_callback(url, PREFIX)


@pytest.mark.parametrize("url", [
    "http://evil.example/webhook/x",
    "http://n8n:5678/webhook/../rest/workflows",
    "http://n8n:5678/webhook/../webhook-waiting/1",
    "http://n8n:5678@evil.example/webhook/x",
    "http://user:pass@n8n:5678/webhook/x",
    "https://n8n:5678/webhook/x",
    "http://n8n:5679/webhook/x",
    "http://n8n:5678/rest/workflows",
    "http://n8n:5678/webhook-test/x",
    "bukan url\n",
])
def test_callback_di_luar_prefix_ditolak(url):
    assert not is_allowed_callback(url, PREFIX)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "a\x00b", {"k": ["x\x00"]}, {"a\x00": 1}])
def test_nilai_yang_ditolak_postgres_tidak_lolos_validasi(value):
    with pytest.raises(ValueError):
        validate_storable(value)


def test_nilai_normal_lolos_validasi():
    validate_storable({"message": "halo", "n": 1.5, "list": [None, True, "\\u0000 literal"]})


def _callback_attempts(monkeypatch, responses: list) -> int:
    """Kirim callback ke n8n palsu yang menjawab `responses` berurutan; kembalikan jumlah percobaan."""
    import asyncio

    import httpx

    from app import runs

    calls = []

    def handler(request):
        outcome = responses[min(len(calls), len(responses) - 1)]
        calls.append(request)
        if isinstance(outcome, Exception):
            raise outcome
        return httpx.Response(outcome)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(runs.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(runs, "CALLBACK_RETRY_DELAYS", (0, 0, 0))
    asyncio.run(runs.send_callback(PREFIX + "screen-done", {"run_id": "r1", "status": "completed"}))
    return len(calls)


def test_callback_diulang_saat_n8n_belum_siap_lalu_berhenti_setelah_berhasil(monkeypatch):
    import httpx

    refused = httpx.ConnectError("n8n restart")
    assert _callback_attempts(monkeypatch, [refused, 404, 503, 200]) == 4


def test_callback_menyerah_setelah_percobaan_habis(monkeypatch):
    import httpx

    assert _callback_attempts(monkeypatch, [httpx.ConnectError("mati")]) == 4  # 1 + 3 ulangan


@pytest.mark.parametrize("outcome", [400, 401, "read-timeout"])
def test_callback_tidak_diulang_jika_mengulang_bisa_dobel_atau_percuma(monkeypatch, outcome):
    import httpx

    # 4xx: ditolak (signature dll.); read timeout: n8n mungkin sudah memproses → ulang = digest dobel
    response = httpx.ReadTimeout("lambat") if outcome == "read-timeout" else outcome
    assert _callback_attempts(monkeypatch, [response, 200]) == 1
