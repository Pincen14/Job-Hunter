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
