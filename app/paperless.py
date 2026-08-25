"""Minimal Paperless-ngx API client.

Only the endpoints this app needs. Paperless 3.x requires an explicit API
version in the Accept header - it rejects anything below 9 with HTTP 406.
"""
from __future__ import annotations

import logging
from typing import Any, Iterator

import requests

log = logging.getLogger("paperless")
API_VERSION = "9"


class Paperless:
    def __init__(self, base_url: str, token: str, timeout: int = 60):
        self.base = base_url.rstrip("/")
        if not self.base.endswith("/api"):
            self.base += "/api"
        self.timeout = timeout
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Token {token}",
            "Accept": f"application/json; version={API_VERSION}",
        })

    # --- generic helpers ---------------------------------------------------
    def _get(self, path: str, **params) -> dict:
        r = self.s.get(f"{self.base}/{path.lstrip('/')}", params=params, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def paged(self, path: str, **params) -> Iterator[dict]:
        params.setdefault("page_size", 100)
        page = 1
        while True:
            d = self._get(path, page=page, **params)
            for row in d.get("results", []):
                yield row
            if not d.get("next"):
                return
            page += 1

    # --- things we actually use -------------------------------------------
    def whoami(self) -> dict:
        return self._get("users/", page_size=1)

    def tag_id(self, name: str) -> int | None:
        for t in self.paged("tags/"):
            if t["name"].lower() == name.lower():
                return t["id"]
        return None

    def documents_with_tag(self, tag_id: int) -> Iterator[dict]:
        yield from self.paged("documents/", tags__id__all=tag_id, ordering="-added")

    def download_archive(self, doc_id: int, dest: str) -> bool:
        """Fetch the OCR'd archive PDF - that is the one carrying the text layer."""
        url = f"{self.base}/documents/{doc_id}/download/"
        r = self.s.get(url, params={"original": "false"}, timeout=self.timeout, stream=True)
        if r.status_code != 200:
            log.warning("download %s failed: HTTP %s", doc_id, r.status_code)
            return False
        with open(dest, "wb") as fh:
            for chunk in r.iter_content(65536):
                fh.write(chunk)
        return True

    # --- custom fields -----------------------------------------------------
    def ensure_custom_field(self, name: str, data_type: str = "longtext") -> int:
        for f in self.paged("custom_fields/"):
            if f["name"] == name:
                return f["id"]
        r = self.s.post(f"{self.base}/custom_fields/",
                        json={"name": name, "data_type": data_type},
                        timeout=self.timeout)
        r.raise_for_status()
        return r.json()["id"]

    def set_custom_field(self, doc_id: int, field_id: int, value: Any) -> bool:
        """Merge one custom field value, preserving any others already set."""
        doc = self._get(f"documents/{doc_id}/")
        fields = [f for f in (doc.get("custom_fields") or []) if f.get("field") != field_id]
        fields.append({"field": field_id, "value": value})
        r = self.s.patch(f"{self.base}/documents/{doc_id}/",
                         json={"custom_fields": fields}, timeout=self.timeout)
        if r.status_code >= 300:
            log.warning("custom field write on %s failed: HTTP %s %s",
                        doc_id, r.status_code, r.text[:200])
            return False
        return True
