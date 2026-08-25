"""Pull tagged documents from Paperless, parse them, store the result and
write a readable summary back to the document."""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import time

from . import config, db, parser
from .paperless import Paperless

log = logging.getLogger("sync")

_state = {"running": False, "last": None, "last_error": None,
          "processed": 0, "skipped": 0}


def state() -> dict:
    return dict(_state)


def run_once(con, force: bool = False) -> dict:
    if _state["running"]:
        return {"status": "already running"}
    _state["running"] = True
    _state["last_error"] = None
    processed = skipped = 0
    try:
        miss = config.missing()
        if miss:
            raise RuntimeError(f"missing configuration: {', '.join(miss)}")
        pl = Paperless(config.PAPERLESS_URL, config.PAPERLESS_TOKEN)
        tag = pl.tag_id(config.RECEIPT_TAG)
        if tag is None:
            raise RuntimeError(f"tag {config.RECEIPT_TAG!r} not found in Paperless")

        field_id = None
        if config.WRITE_BACK:
            field_id = pl.ensure_custom_field(config.SUMMARY_FIELD, "longtext")

        seen = set() if force else db.known_ids(con)
        for doc in pl.documents_with_tag(tag):
            did = doc["id"]
            if did in seen:
                skipped += 1
                continue
            with tempfile.TemporaryDirectory() as tmp:
                pdf = os.path.join(tmp, f"{did}.pdf")
                if not pl.download_archive(did, pdf):
                    continue
                p = parser.parse(pdf)
            db.upsert_receipt(con, did, doc.get("title") or f"#{did}", p, config.CURRENCY)
            if field_id is not None:
                pl.set_custom_field(did, field_id, parser.render_summary(p))
            processed += 1
            log.info("parsed doc %s: total=%s items=%d conf=%.2f",
                     did, p.total, len(p.items), p.confidence)
        _state["last"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _state["processed"] += processed
        _state["skipped"] = skipped
        return {"status": "ok", "processed": processed, "skipped": skipped}
    except Exception as e:                                   # noqa: BLE001
        log.exception("sync failed")
        _state["last_error"] = str(e)
        return {"status": "error", "error": str(e)}
    finally:
        _state["running"] = False


def loop(con) -> None:
    def _run():
        while True:
            if config.PAPERLESS_URL and config.PAPERLESS_TOKEN:
                run_once(con)
            time.sleep(config.SYNC_INTERVAL)
    t = threading.Thread(target=_run, daemon=True, name="sync-loop")
    t.start()
    return t
