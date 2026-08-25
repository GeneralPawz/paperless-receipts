"""Geometry-first receipt parser.

Paperless' archive PDFs carry an OCR text layer *with coordinates*. That is
enough to recover a receipt's structure - description on the left, price
right-aligned - without any ML or LLM. Everything here is deterministic: the
same PDF always yields the same result.
"""
from __future__ import annotations

import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from typing import Iterable

# --- token patterns -------------------------------------------------------
# German receipts: 1.234,56 / 12,34 / trailing VAT class letter (3,29 A)
PRICE_RE = re.compile(r"^-?\d{1,3}(?:[.\s]\d{3})*[.,]\d{2}[ ]?[A-Za-z]?$|^-?\d{1,5}[.,]\d{2}[ ]?[A-Za-z]?$")
QTY_RE = re.compile(r"^\d{1,3}$")
DATE_RES = [
    re.compile(r"\b(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{2,4})\b"),      # 25.08.2026
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),                        # 2026-08-25
]
TOTAL_WORDS = (
    "zu bezahlen", "zu zahlen", "gesamtbetrag", "gesamt", "summe",
    "total", "endbetrag", "betrag", "bar", "zwischensumme",
)
# 'zwischensumme' (subtotal) must never win over a real total
TOTAL_NEGATIVE = ("zwischensumme", "rückgeld", "ruckgeld", "gegeben", "retour")
VAT_WORDS = ("mwst", "ust", "steuer", "vat")


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class LineItem:
    description: str
    qty: int | None
    unit_price: float | None
    total_price: float
    line_no: int


@dataclass
class Parsed:
    merchant: str | None = None
    purchase_date: date | None = None
    total: float | None = None
    vat: float | None = None
    currency: str = "EUR"
    items: list[LineItem] = field(default_factory=list)
    page_width: float = 0.0
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)


def _num(tok: str) -> float | None:
    """Parse a German-formatted amount. '1.234,56 A' -> 1234.56"""
    t = tok.strip().rstrip("ABab ").strip()
    t = t.replace(" ", "")
    if t.count(",") == 1 and t.rfind(",") > t.rfind("."):
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", "")
    try:
        return round(float(t), 2)
    except ValueError:
        return None


def extract_words(pdf_path: str, timeout: int = 120) -> list[Word]:
    """Pull word geometry out of the PDF's existing text layer (no re-OCR)."""
    r = subprocess.run(
        ["pdftotext", "-bbox-layout", pdf_path, "-"],
        capture_output=True, text=True, timeout=timeout,
    )
    if r.returncode != 0 or not r.stdout.strip():
        return []
    try:
        root = ET.fromstring(r.stdout)
    except ET.ParseError:
        return []
    out: list[Word] = []
    for el in root.iter():
        if el.tag.endswith("word") and (el.text or "").strip():
            try:
                out.append(Word(
                    float(el.get("xMin")), float(el.get("yMin")),
                    float(el.get("xMax")), float(el.get("yMax")),
                    el.text.strip(),
                ))
            except (TypeError, ValueError):
                continue
    return out


def group_lines(words: Iterable[Word], tol: float = 0.6) -> list[list[Word]]:
    """Cluster words into visual lines.

    Words are compared against the running mean y-centre of the current line,
    with a tolerance derived from the median glyph height. Comparing against a
    *growing span* lets lines swallow each other; comparing against y-origin
    splits one printed line in two because glyph heights differ. The mean-centre
    form avoids both.
    """
    ws = [w for w in words]
    if not ws:
        return []
    heights = sorted(max(w.y1 - w.y0, 1.0) for w in ws)
    mh = heights[len(heights) // 2]
    limit = mh * tol

    ws.sort(key=lambda w: ((w.y0 + w.y1) / 2, w.x0))
    lines: list[list[Word]] = []
    cur: list[Word] = [ws[0]]
    csum = (ws[0].y0 + ws[0].y1) / 2
    for w in ws[1:]:
        cy = (w.y0 + w.y1) / 2
        if abs(cy - csum / 1) <= limit if len(cur) == 1 else abs(cy - (sum((x.y0 + x.y1) / 2 for x in cur) / len(cur))) <= limit:
            cur.append(w)
        else:
            lines.append(cur)
            cur = [w]
        csum = sum((x.y0 + x.y1) / 2 for x in cur) / len(cur)
    lines.append(cur)
    for ln in lines:
        ln.sort(key=lambda w: w.x0)
    return lines


def _find_date(lines: list[list[Word]]) -> date | None:
    for ln in lines:
        text = " ".join(w.text for w in ln)
        for rx in DATE_RES:
            m = rx.search(text)
            if not m:
                continue
            try:
                g = m.groups()
                if len(g[0]) == 4:
                    y, mo, d = int(g[0]), int(g[1]), int(g[2])
                else:
                    d, mo, y = int(g[0]), int(g[1]), int(g[2])
                    if y < 100:
                        y += 2000
                if 1 <= mo <= 12 and 1 <= d <= 31 and 2000 <= y <= 2100:
                    return date(y, mo, d)
            except (ValueError, IndexError):
                continue
    return None


def _find_merchant(lines: list[list[Word]]) -> str | None:
    """The shop name is normally the first substantial text on the receipt."""
    for ln in lines[:6]:
        text = " ".join(w.text for w in ln).strip()
        letters = sum(c.isalpha() for c in text)
        if letters >= 3 and not PRICE_RE.match(text):
            return re.sub(r"\s+", " ", text)[:80]
    return None


def parse(pdf_path: str) -> Parsed:
    words = extract_words(pdf_path)
    res = Parsed()
    if not words:
        res.notes.append("no text layer found - has the document been OCRd?")
        return res

    res.page_width = max(w.x1 for w in words)
    lines = group_lines(words)
    price_x = res.page_width * 0.55          # prices sit in the right-hand column

    res.merchant = _find_merchant(lines)
    res.purchase_date = _find_date(lines)

    total_candidates: list[tuple[int, float]] = []
    total_line = None
    for idx, ln in enumerate(lines):
        text = " ".join(w.text for w in ln)
        low = text.lower()
        prices = [(w, _num(w.text)) for w in ln
                  if PRICE_RE.match(w.text) and w.x0 > price_x]
        prices = [(w, v) for w, v in prices if v is not None]
        if not prices:
            continue
        value = prices[-1][1]

        if any(k in low for k in VAT_WORDS) and res.vat is None:
            res.vat = value
            vat_line = idx
            continue
        if any(k in low for k in TOTAL_WORDS):
            if not any(k in low for k in TOTAL_NEGATIVE):
                total_candidates.append((idx, value))
            continue

        desc = " ".join(w.text for w in ln
                        if not (PRICE_RE.match(w.text) and w.x0 > price_x)).strip()
        qty = None
        toks = desc.split()
        if toks and QTY_RE.match(toks[0]):
            qty = int(toks[0])
            desc = " ".join(toks[1:]).strip()
        desc = re.sub(r"\s+", " ", desc)
        if len(desc) < 2:
            continue
        unit = round(value / qty, 2) if qty and qty > 1 else None
        res.items.append(LineItem(desc[:120], qty, unit, value, idx))

    if total_candidates:
        total_line, res.total = total_candidates[-1]   # the last one is the real total
    elif res.items:
        res.total = max(i.total_price for i in res.items)
        res.notes.append("no total keyword found - used largest amount")

    # Structural cleanup. OCR routinely mangles "Zwischensumme" into noise, so
    # keyword matching cannot be relied on to exclude subtotal/total rows.
    # Anything at or below the total line is by definition not a line item.
    if total_line is not None:
        res.items = [i for i in res.items if i.line_no < total_line]
    if res.total is not None:
        res.items = [i for i in res.items
                     if abs(i.total_price - res.total) > 0.005]
        # a row worth most of the whole receipt, sitting last, is a subtotal
        if res.items:
            last = res.items[-1]
            others = sum(i.total_price for i in res.items[:-1])
            if (last.total_price > res.total * 0.5
                    and abs(last.total_price - others) < max(0.05, res.total * 0.05)):
                res.notes.append(f"dropped probable subtotal row: {last.description[:40]}")
                res.items = res.items[:-1]

    # confidence: do the line items roughly add up to the stated total?
    if res.total and res.items:
        s = sum(i.total_price for i in res.items)
        if s > 0:
            ratio = min(s, res.total) / max(s, res.total)
            res.confidence = round(ratio, 3)
    elif res.total:
        res.confidence = 0.4
    return res


def render_summary(p: Parsed) -> str:
    """Human-readable block for the Paperless LONG_TEXT custom field."""
    out = []
    if p.merchant:
        out.append(f"Händler: {p.merchant}")
    if p.purchase_date:
        out.append(f"Datum:   {p.purchase_date.isoformat()}")
    if p.total is not None:
        out.append(f"Summe:   {p.total:.2f} {p.currency}")
    if p.vat is not None:
        out.append(f"MwSt:    {p.vat:.2f} {p.currency}")
    if p.items:
        out.append("")
        out.append(f"{'Artikel':<44}{'Menge':>6}{'Preis':>12}")
        out.append("-" * 62)
        for i in p.items:
            out.append(f"{i.description[:44]:<44}{(i.qty or ''):>6}{i.total_price:>12.2f}")
    if p.notes:
        out.append("")
        out.extend(f"Hinweis: {n}" for n in p.notes)
    out.append("")
    out.append(f"(paperless-receipts, Konfidenz {p.confidence:.0%})")
    return "\n".join(out)
