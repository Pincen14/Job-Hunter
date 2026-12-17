import json

import httpx

from app import telegram_poller


def client_with(updates, n8n_status):
    """Telegram palsu + n8n palsu; mengembalikan klien dan daftar yang diterima n8n."""
    received, statuses = [], iter(n8n_status)

    def handler(request):
        if "getUpdates" in request.url.path:
            return httpx.Response(200, json={"ok": True, "result": updates})
        status = next(statuses)
        if status is None:
            raise httpx.ConnectError("n8n mati")
        if status == 200:
            received.append((request.headers["X-Telegram-Bot-Api-Secret-Token"], json.loads(request.content)))
        return httpx.Response(status)

    return httpx.Client(transport=httpx.MockTransport(handler)), received


def poll(client):
    return telegram_poller.poll_once(client, "http://tg/botX", "http://n8n/webhook/telegram", "rahasia", 0)


def test_update_diteruskan_dengan_secret_dan_offset_maju():
    updates = [{"update_id": 7, "message": {"text": "hai"}}, {"update_id": 8, "callback_query": {}}]
    client, received = client_with(updates, [200, 200])

    assert poll(client) == 9
    assert [(secret, u["update_id"]) for secret, u in received] == [("rahasia", 7), ("rahasia", 8)]


def test_n8n_mati_sebentar_dicoba_ulang_dan_pesan_rusak_tidak_menyumbat(monkeypatch):
    monkeypatch.setattr(telegram_poller.time, "sleep", lambda seconds: None)
    updates = [{"update_id": 1}, {"update_id": 2}]
    client, received = client_with(updates, [404] * telegram_poller.MAX_ATTEMPTS + [503, 200])

    assert poll(client) == 3
    assert [u["update_id"] for _, u in received] == [2]


def test_n8n_restart_lama_pesan_tidak_hilang(monkeypatch):
    monkeypatch.setattr(telegram_poller.time, "sleep", lambda seconds: None)
    client, received = client_with([{"update_id": 1}], [None] * 50 + [200])

    assert poll(client) == 2
    assert [u["update_id"] for _, u in received] == [1]
