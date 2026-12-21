"""Ambil pesan Telegram (long polling) dan teruskan ke webhook WF3 di n8n.

Dengan ini n8n tidak perlu dibuka ke internet: tidak ada tunnel, domain, atau setWebhook.
Jalan sebagai service `telegram` di docker-compose.yml.
"""
import logging
import os
import time

import httpx

log = logging.getLogger("telegram_poller")
POLL_SECONDS = 50
RETRY_SECONDS = 5
MAX_ATTEMPTS = 5  # penolakan HTTP: setelah itu update dilewati, supaya satu pesan rusak tidak menyumbat yang lain


def forward(client: httpx.Client, url: str, secret: str, update: dict) -> bool:
    rejected = 0
    while rejected < MAX_ATTEMPTS:
        try:
            client.post(url, json=update, headers={"X-Telegram-Bot-Api-Secret-Token": secret}).raise_for_status()
            return True
        except httpx.ConnectError:  # n8n mati / sedang restart: tunggu sampai hidup, jangan buang pesan
            log.warning("n8n belum bisa dihubungi, pesan %s ditahan", update["update_id"])
        except httpx.HTTPError as exc:  # 404 = WF3 belum diaktifkan di n8n
            rejected += 1
            log.warning("update %s ditolak n8n (percobaan %d): %s", update["update_id"], rejected, type(exc).__name__)
        time.sleep(RETRY_SECONDS)
    return False


def poll_once(client: httpx.Client, api: str, url: str, secret: str, offset: int) -> int:
    """Satu putaran; kembalikan offset berikutnya."""
    response = client.get(f"{api}/getUpdates", params={"offset": offset, "timeout": POLL_SECONDS,
                                                       "allowed_updates": '["message","callback_query"]'})
    response.raise_for_status()
    for update in response.json()["result"]:
        forward(client, url, secret, update)
        offset = update["update_id"] + 1
    return offset


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # log httpx memuat URL berisi token bot
    token, secret = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
    if not token or not secret:
        log.info("TELEGRAM_BOT_TOKEN / TELEGRAM_WEBHOOK_SECRET belum diisi; poller berhenti")
        return
    api = f"{os.environ.get('TELEGRAM_API_URL', 'https://api.telegram.org')}/bot{token}"
    url = os.environ.get("TELEGRAM_FORWARD_URL", "http://n8n:5678/webhook/telegram")
    offset = 0
    log.info("menunggu pesan Telegram")
    with httpx.Client(timeout=POLL_SECONDS + 15) as client:
        while True:
            try:
                offset = poll_once(client, api, url, secret, offset)
            except httpx.HTTPError as exc:  # jangan cetak pesan error utuh: memuat token
                status = getattr(getattr(exc, "response", None), "status_code", "")
                log.warning("Telegram tidak bisa dihubungi: %s %s", type(exc).__name__, status)
                time.sleep(RETRY_SECONDS)


if __name__ == "__main__":
    main()
