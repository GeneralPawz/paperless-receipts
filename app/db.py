"""SQLite store. Line items do not fit Paperless' one-value-per-field custom
fields, so they live here - this is also what makes price history queryable."""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS receipts (
    doc_id        INTEGER PRIMARY KEY,
    title         TEXT,
    merchant      TEXT,
    purchase_date TEXT,
    total         REAL,
    vat           REAL,
    currency      TEXT,
    confidence    REAL,
    item_count    INTEGER,
    notes         TEXT,
    tax_relevant  INTEGER DEFAULT 0,
    parsed_at     TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id      INTEGER NOT NULL REFERENCES receipts(doc_id) ON DELETE CASCADE,
    description TEXT,
    norm        TEXT,
    qty         INTEGER,
    unit_price  REAL,
    total_price REAL,
    line_no     INTEGER
);
CREATE INDEX IF NOT EXISTS idx_items_doc  ON items(doc_id);
CREATE INDEX IF NOT EXISTS idx_items_norm ON items(norm);
CREATE INDEX IF NOT EXISTS idx_receipts_date ON receipts(purchase_date);
"""

_WS = re.compile(r"[^a-z0-9äöüß ]+")


def normalise(desc: str) -> str:
    """Fold an item description to a comparison key so the same product can be
    tracked across receipts despite OCR noise and case differences."""
    s = (desc or "").lower()
    s = _WS.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:60]


def connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    con.commit()


@contextmanager
def tx(con: sqlite3.Connection):
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise


def upsert_receipt(con: sqlite3.Connection, doc_id: int, title: str, p, currency: str) -> None:
    with tx(con):
        con.execute("DELETE FROM items WHERE doc_id=?", (doc_id,))
        con.execute(
            """INSERT INTO receipts
               (doc_id,title,merchant,purchase_date,total,vat,currency,confidence,item_count,notes,parsed_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,datetime('now'))
               ON CONFLICT(doc_id) DO UPDATE SET
                 title=excluded.title, merchant=excluded.merchant,
                 purchase_date=excluded.purchase_date, total=excluded.total,
                 vat=excluded.vat, currency=excluded.currency,
                 confidence=excluded.confidence, item_count=excluded.item_count,
                 notes=excluded.notes, parsed_at=excluded.parsed_at""",
            (doc_id, title, p.merchant,
             p.purchase_date.isoformat() if p.purchase_date else None,
             p.total, p.vat, currency, p.confidence, len(p.items),
             "; ".join(p.notes) if p.notes else None),
        )
        con.executemany(
            """INSERT INTO items (doc_id,description,norm,qty,unit_price,total_price,line_no)
               VALUES (?,?,?,?,?,?,?)""",
            [(doc_id, i.description, normalise(i.description), i.qty,
              i.unit_price, i.total_price, i.line_no) for i in p.items],
        )


def known_ids(con: sqlite3.Connection) -> set[int]:
    return {r[0] for r in con.execute("SELECT doc_id FROM receipts")}


def stats(con: sqlite3.Connection) -> dict:
    r = con.execute(
        """SELECT COUNT(*) n, COALESCE(SUM(total),0) sum_total,
                  COALESCE(AVG(confidence),0) avg_conf
           FROM receipts"""
    ).fetchone()
    items = con.execute("SELECT COUNT(*) n FROM items").fetchone()["n"]
    low = con.execute("SELECT COUNT(*) n FROM receipts WHERE confidence < 0.6").fetchone()["n"]
    return {"receipts": r["n"], "sum_total": r["sum_total"],
            "avg_conf": r["avg_conf"], "items": items, "low_conf": low}
