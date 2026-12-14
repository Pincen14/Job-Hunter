"""Tes kontrak /runs terhadap Postgres sungguhan (database terpisah: TEST_DATABASE_URL).

Jalankan di dalam container (psycopg async tidak jalan di event loop default Windows):
    docker compose exec agent-api pytest
"""
import os
import uuid

import psycopg
import pytest

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="butuh Postgres tes; jalankan di container")

QUESTION = {"question": "Balas pesan ini: halo"}
VALID_SECRET = "s" * 40


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app

    original = (settings.database_url, settings.callback_secret)
    settings.database_url, settings.callback_secret = TEST_DATABASE_URL, VALID_SECRET
    with TestClient(app) as test_client:
        yield test_client
    settings.database_url, settings.callback_secret = original


def _start_echo(client) -> dict:
    return client.post("/runs", json={"graph": "echo", "input": {"message": "halo"}, "mode": "sync"}).json()


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_echo_sync_interrupt_lalu_resume_sampai_selesai(client):
    run = _start_echo(client)
    assert run["status"] == "interrupted"
    assert run["interrupt"] == QUESTION
    assert client.get(f"/runs/{run['run_id']}").json()["status"] == "interrupted"

    resumed = client.post(f"/runs/{run['run_id']}/resume", json={"value": "dunia", "mode": "sync"})
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "completed"
    assert resumed.json()["output"]["echo"] == "halo -> dunia"

    again = client.post(f"/runs/{run['run_id']}/resume", json={"value": "lagi", "mode": "sync"})
    assert again.status_code == 409


def test_echo_async_mengembalikan_202_lalu_status_tersimpan(client):
    created = client.post("/runs", json={"graph": "echo", "input": {"message": "halo"}})
    assert created.status_code == 202
    assert created.json()["status"] == "running"

    # TestClient menjalankan background task sebelum post() kembali.
    run = client.get(f"/runs/{created.json()['run_id']}").json()
    assert run["status"] == "interrupted"
    assert run["interrupt"] == QUESTION


def test_resume_saat_run_masih_berjalan_ditolak_409(client):
    run_id = str(uuid.uuid4())
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute("INSERT INTO runs (id, graph, status) VALUES (%s, 'echo', 'running')", (run_id,))

    assert client.post(f"/runs/{run_id}/resume", json={"value": "x"}).status_code == 409


@pytest.mark.parametrize("body", [{}, {"value": None}])
def test_resume_tanpa_value_ditolak_dan_run_tetap_bisa_dilanjutkan(client, body):
    run = _start_echo(client)

    assert client.post(f"/runs/{run['run_id']}/resume", json=body).status_code == 422
    resumed = client.post(f"/runs/{run['run_id']}/resume", json={"value": "ok", "mode": "sync"})
    assert resumed.json()["status"] == "completed"


@pytest.mark.parametrize("raw_value", ["NaN", '"ada\\u0000nul"'])
def test_nilai_yang_tidak_bisa_disimpan_ditolak_422(client, raw_value):
    # Body mentah: httpx menolak membuat JSON berisi NaN, padahal klien lain bisa mengirimnya.
    headers = {"Content-Type": "application/json"}
    run = _start_echo(client)

    created = client.post("/runs", content=f'{{"graph": "echo", "input": {{"message": {raw_value}}}}}', headers=headers)
    resumed = client.post(f"/runs/{run['run_id']}/resume", content=f'{{"value": {raw_value}}}', headers=headers)

    assert created.status_code == 422
    assert resumed.status_code == 422
    assert client.get(f"/runs/{run['run_id']}").json()["status"] == "interrupted"


def test_input_salah_membuat_run_failed_bukan_error_500(client):
    run = client.post("/runs", json={"graph": "echo", "input": {}, "mode": "sync"}).json()

    assert run["status"] == "failed"
    assert "KeyError" in run["error"]


def test_graph_tidak_dikenal_404(client):
    assert client.post("/runs", json={"graph": "tidak-ada"}).status_code == 404


@pytest.mark.parametrize("url", [
    "http://evil.example/hook",
    "http://n8n:5678/webhook/../rest/workflows",
    "http://n8n:5678@evil.example/webhook/x",
])
def test_callback_url_di_luar_prefix_ditolak(client, url):
    response = client.post("/runs", json={"graph": "echo", "callback_url": url})

    assert response.status_code == 400
    assert "callback_url" in response.json()["detail"]


def test_host_asing_ditolak(client):
    assert client.get("/health", headers={"Host": "evil.example"}).status_code == 400


def test_run_tidak_ada_404(client):
    missing = uuid.uuid4()

    assert client.get(f"/runs/{missing}").status_code == 404
    assert client.post(f"/runs/{missing}/resume", json={"value": 1}).status_code == 404


def test_run_chat_baru_membatalkan_konfirmasi_lama_di_thread_yang_sama(client, monkeypatch):
    old, other = str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        for run_id, thread in ((old, "tg-a"), (other, "tg-b")):
            conn.execute("INSERT INTO runs (id, graph, status, thread_id) VALUES (%s, 'chat', 'interrupted', %s)",
                         (run_id, f"{thread}-{old}"))

    async def broken(*args, **kwargs):
        raise RuntimeError("tanpa LLM di tes ini")

    monkeypatch.setattr("app.repo.load_profile", broken)
    client.post("/runs", json={"graph": "chat", "mode": "sync", "thread_id": f"tg-a-{old}", "input": {"message": "hai"}})

    assert client.post(f"/runs/{old}/resume", json={"value": {"approved": True}}).status_code == 409
    assert client.get(f"/runs/{other}").json()["status"] == "interrupted"


def test_thread_id_ditolak_untuk_graph_selain_chat(client):
    response = client.post("/runs", json={"graph": "echo", "thread_id": "x", "input": {"message": "a"}})

    assert response.status_code == 422


def test_endpoint_pendukung_n8n(client):
    html = "".join(f'<p><a href="https://id.jobstreet.com/job/{n}">Posisi {n}</a> PT {n}</p>' for n in (101, 102))

    items = client.post("/emails/split", json={"id": "m", "html": html}).json()["items"]

    assert [i["url"] for i in items] == ["https://id.jobstreet.com/job/101", "https://id.jobstreet.com/job/102"]
    missing = {"job_id": str(uuid.uuid4()), "reason": "gaji"}
    assert client.post("/feedback/reason", json=missing).status_code == 404
