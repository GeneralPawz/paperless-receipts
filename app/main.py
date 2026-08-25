"""paperless-receipts - structured receipt data alongside Paperless-ngx."""
from __future__ import annotations

import csv
import io
import logging
import os

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from . import config, db, sync

logging.basicConfig(level=getattr(logging, config.LOG_LEVEL, logging.INFO),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("app")

os.makedirs(os.path.dirname(config.DB_PATH) or ".", exist_ok=True)
con = db.connect(config.DB_PATH)
db.init(con)

BASE = os.path.dirname(__file__)
tpl = Jinja2Templates(directory=os.path.join(BASE, "templates"))
app = FastAPI(title="paperless-receipts")


def sparkline(points: list[tuple[str, float]], w: int = 640, h: int = 180) -> str:
    """Inline SVG price history - no external chart library, works offline."""
    if len(points) < 2:
        return '<p class="muted">Not enough data points to chart yet.</p>'
    vals = [v for _, v in points]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or max(hi, 1) * 0.1
    pad = 34
    step = (w - 2 * pad) / (len(points) - 1)
    pts, dots = [], []
    for i, (lbl, v) in enumerate(points):
        x = pad + i * step
        y = h - pad - ((v - lo) / span) * (h - 2 * pad)
        pts.append(f"{x:.1f},{y:.1f}")
        dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5"><title>{lbl}: {v:.2f}</title></circle>')
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart" role="img">'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" class="axis"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" class="axis"/>'
        f'<text x="4" y="{pad+4}" class="tick">{hi:.2f}</text>'
        f'<text x="4" y="{h-pad+4}" class="tick">{lo:.2f}</text>'
        f'<polyline points="{" ".join(pts)}" class="line"/>{"".join(dots)}</svg>'
    )


@app.get("/health")
def health():
    return {"status": "ok", "configured": not config.missing()}


@app.get("/", response_class=HTMLResponse)
def index(request: Request, q: str = "", low: int = 0):
    sql = "SELECT * FROM receipts"
    args: list = []
    where = []
    if q:
        where.append("(merchant LIKE ? OR title LIKE ?)")
        args += [f"%{q}%", f"%{q}%"]
    if low:
        where.append("confidence < 0.6")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY COALESCE(purchase_date,'') DESC, doc_id DESC LIMIT 300"
    rows = con.execute(sql, args).fetchall()
    return tpl.TemplateResponse("index.html", {
        "request": request, "rows": rows, "stats": db.stats(con),
        "sync": sync.state(), "q": q, "low": low,
        "paperless": config.PAPERLESS_URL.replace("/api", ""),
        "missing": config.missing(),
    })


@app.get("/receipt/{doc_id}", response_class=HTMLResponse)
def receipt(request: Request, doc_id: int):
    r = con.execute("SELECT * FROM receipts WHERE doc_id=?", (doc_id,)).fetchone()
    items = con.execute(
        "SELECT * FROM items WHERE doc_id=? ORDER BY line_no", (doc_id,)).fetchall()
    return tpl.TemplateResponse("receipt.html", {
        "request": request, "r": r, "items": items,
        "paperless": config.PAPERLESS_URL.replace("/api", ""),
    })


@app.get("/items", response_class=HTMLResponse)
def items(request: Request, q: str = ""):
    chart = ""
    rows = []
    if q:
        rows = con.execute(
            """SELECT r.purchase_date d, i.description, i.total_price, i.qty,
                      i.unit_price, r.doc_id, r.merchant
               FROM items i JOIN receipts r ON r.doc_id=i.doc_id
               WHERE i.norm LIKE ? AND r.purchase_date IS NOT NULL
               ORDER BY r.purchase_date""",
            (f"%{db.normalise(q)}%",)).fetchall()
        pts = [(r["d"], r["unit_price"] or r["total_price"]) for r in rows]
        chart = sparkline(pts)
    top = con.execute(
        """SELECT norm, COUNT(*) n, MIN(total_price) lo, MAX(total_price) hi,
                  AVG(total_price) avg, MAX(description) example
           FROM items WHERE norm != '' GROUP BY norm
           HAVING n > 1 ORDER BY n DESC, avg DESC LIMIT 60""").fetchall()
    return tpl.TemplateResponse("items.html", {
        "request": request, "q": q, "rows": rows, "chart": chart, "top": top,
        "paperless": config.PAPERLESS_URL.replace("/api", ""),
    })


@app.post("/sync")
def do_sync(force: str = Form("")):
    sync.run_once(con, force=bool(force))
    return RedirectResponse("/", status_code=303)


@app.get("/api/stats")
def api_stats():
    return JSONResponse({"stats": db.stats(con), "sync": sync.state()})


@app.get("/export.csv")
def export_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["doc_id", "date", "merchant", "description", "qty",
                "unit_price", "total_price", "receipt_total", "confidence"])
    for r in con.execute(
        """SELECT r.doc_id, r.purchase_date, r.merchant, i.description, i.qty,
                  i.unit_price, i.total_price, r.total, r.confidence
           FROM receipts r LEFT JOIN items i ON i.doc_id=r.doc_id
           ORDER BY r.purchase_date, r.doc_id"""):
        w.writerow(list(r))
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="receipts.csv"'})


sync.loop(con)
