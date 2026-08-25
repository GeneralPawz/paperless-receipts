"""Runtime configuration. Everything sensitive comes from the environment -
nothing secret is ever committed to this repository."""
import os

PAPERLESS_URL = os.environ.get("PAPERLESS_URL", "").rstrip("/")
PAPERLESS_TOKEN = os.environ.get("PAPERLESS_TOKEN", "")
RECEIPT_TAG = os.environ.get("RECEIPT_TAG", "Beleg")
SUMMARY_FIELD = os.environ.get("SUMMARY_FIELD", "Belegdaten")
WRITE_BACK = os.environ.get("WRITE_BACK", "true").lower() in ("1", "true", "yes")
DB_PATH = os.environ.get("DB_PATH", "/data/receipts.db")
SYNC_INTERVAL = int(os.environ.get("SYNC_INTERVAL_SECONDS", "900"))
PORT = int(os.environ.get("PORT", "8080"))
CURRENCY = os.environ.get("CURRENCY", "EUR")
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()


def missing() -> list[str]:
    out = []
    if not PAPERLESS_URL:
        out.append("PAPERLESS_URL")
    if not PAPERLESS_TOKEN:
        out.append("PAPERLESS_TOKEN")
    return out
