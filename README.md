# paperless-receipts

Structured receipt data alongside [Paperless-ngx](https://docs.paperless-ngx.com/):
line items, totals, dates and merchants — extracted **without an LLM** — plus
price history across years.

## Why it exists

Paperless is excellent at storing and searching documents, but its data model is
one value per custom field. A receipt with twenty line items does not fit, so
questions like *"what has butter cost me since 2023?"* cannot be answered from
Paperless alone.

This app keeps the intelligence where it belongs: Paperless remains the document
store and OCR engine, while line items live in a database that can actually be
queried and charted.

## How the extraction works

No machine learning, no LLM, no API calls.

Paperless' OCR step (OCRmyPDF + Tesseract) embeds a text layer in the archive
PDF **with word coordinates**. `pdftotext -bbox-layout` gives that geometry back:

```xml
<word xMin="948.6" yMin="137.4" xMax="1024.7" yMax="161.5">Albstraße</word>
```

Receipts are strongly structured — description on the left, price right-aligned —
so the layout alone is enough:

1. cluster words into visual lines by y-centre, using median glyph height
2. treat right-aligned amounts as prices, the rest of the line as description
3. find the total by keyword, falling back to the largest amount
4. drop anything at or below the total line — subtotals are not line items
5. score confidence by whether the items add up to the stated total

Step 4 matters more than it sounds: OCR routinely mangles `Zwischensumme` into
something unrecognisable, so subtotal rows must be excluded **structurally**
rather than by keyword.

Every result is deterministic — the same PDF always parses identically, which is
what makes price history reproducible.

### What it does not do

Fix bad OCR. A crumpled thermal receipt yields mangled descriptions no parser can
repair; the confidence score is there to tell you when that happened. Improving
the *scan* helps far more than a cleverer parser.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PAPERLESS_URL` | — | Base URL, with or without `/api` |
| `PAPERLESS_TOKEN` | — | Paperless API token |
| `RECEIPT_TAG` | `Beleg` | Only documents with this tag are parsed |
| `SUMMARY_FIELD` | `Belegdaten` | LONG_TEXT custom field written back |
| `WRITE_BACK` | `true` | Write the summary into Paperless |
| `SYNC_INTERVAL_SECONDS` | `900` | Poll interval |
| `DB_PATH` | `/data/receipts.db` | SQLite location |
| `CURRENCY` | `EUR` | Display currency |

Paperless 3.x rejects API requests below version 9 with HTTP 406; this client
sends `Accept: application/json; version=9`.

## Running

```bash
docker build -t paperless-receipts:1 .
docker run -d -p 8080:8080 -v ./data:/data \
  -e PAPERLESS_URL=https://paperless.example.net \
  -e PAPERLESS_TOKEN=... \
  paperless-receipts:1
```

## Endpoints

- `/` receipts, with search and a low-confidence filter
- `/receipt/{id}` line items for one receipt
- `/items?q=` price history for a product, charted
- `/export.csv` everything, flat
- `/health`, `/api/stats`

## Licence

MIT
