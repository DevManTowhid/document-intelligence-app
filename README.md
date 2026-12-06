# AI-Powered Document Intelligence System

A full-stack invoice/document processing application for the seven-task take-home assignment. The repository contains a Next.js review console, FastAPI REST API, Redis/Celery background worker, OCR and spreadsheet ingestion pipeline, Gemini-based structured extraction, deterministic financial validation, document search, audit history, tests, and Docker Compose setup.

> **Scope and honest status:** This is a runnable submission-oriented implementation, not a certified production financial system. The offline regex extractor is intentionally limited. Configure Gemini and evaluate against a labelled dataset before claiming AI accuracy. SQLite is used for easy local reproducibility; use PostgreSQL (with a migration) for multi-instance production deployments. The queue is Redis/Celery and workers can be scaled horizontally.

## 1. Features mapped to the assignment

| Assignment task | Implementation in this repository |
|---|---|
| 1. Document processing | `backend/app/main.py`: digital PDF text, OCR fallback for scanned PDFs, JPG/JPEG/PNG/TIFF (including multi-frame TIFF), XLSX sheets, XLS sheets and CSV. Per-page/frame/sheet locators and file SHA-256 are retained. Corrupt files fail independently. |
| 2. AI extraction | Gemini structured JSON prompt with invoice header fields and line items. Values are accepted only with source quote evidence; unsupported/uncertain values remain null. Offline regex fallback is clearly labelled and is not general-purpose AI. |
| 3. Validation | Decimal-based numeric parsing, ambiguous date/number rejection, required-field checks, line extension/subtotal checks, subtotal+tax=total, duplicate supplier+invoice-number detection, and manual-review routing. |
| 4. Backend API | FastAPI upload, status, results, search, corrections, review, retry, history and cross-check endpoints. OCR/LLM work is queued to Celery/Redis. |
| 5. Database/search | SQLite persistence for documents, results, extracted text, events and embeddings. Keyword search uses indexed database filters/LIKE; semantic search uses Gemini embeddings when configured. SQLite is a local single-node choice, not a high-write multi-node database. |
| 6. Frontend | Next.js dashboard for multi-file upload, queue/status monitoring, evidence review, validation findings, corrections, cross-document comparison, review decisions, retry and search. |
| 7. Testing/evaluation | pytest validation tests and API tests. `evaluation/` includes a report template and metric definitions. Do not invent metric values: run the labelled test corpus and enter measured values. |

### Companion Colab pipeline

The corrected Tasks 1–3 notebook is included at `notebooks/AI_Document_Intelligence_Tasks_1_3_Fixed_Setup.ipynb`; the input fixture archive is in `sample-data/`. The notebook is useful for isolated pipeline experiments and labeled smoke tests. The web application independently processes uploaded source files through the same general pipeline design.

## 2. Architecture

```mermaid
flowchart TD
  U[Next.js Web UI] -->|REST / multipart| A[FastAPI API]
  A -->|store upload + create job| D[(SQLite database)]
  A -->|enqueue task| R[(Redis broker)]
  R --> W[Celery worker]
  W --> P[PDF / OCR / Spreadsheet parsers]
  P --> E[Gemini extraction + evidence checks]
  E --> V[Deterministic validation + duplicate checks]
  V --> D
  W -->|optional Gemini embeddings| D
  U -->|status / search / review| A
```

The API process never performs OCR/LLM extraction inline. It stores the original file and enqueues a Celery job. The worker and API share the persistent `/data` volume. A worker can be scaled by increasing `--concurrency` or adding worker replicas (for production, move file storage to S3-compatible object storage and database to PostgreSQL).

## 3. Quick start (recommended: Docker)

Requirements: Docker Desktop / Docker Engine with Compose.

```bash
cp .env.example .env
# Optional: add your Gemini key to .env
# GEMINI_API_KEY=...
docker compose up --build
```

Open:

- Frontend: http://localhost:3000
- API docs: http://localhost:8000/docs
- Health: http://localhost:8000/api/health

Services: `frontend`, `backend`, `worker`, `redis`. Uploaded source files and SQLite DB persist in the `document_data` volume. Redis persistence uses `redis_data`.

To stop:

```bash
docker compose down
```

To reset all demo data (destructive):

```bash
docker compose down -v
```

### Gemini configuration

Set `GEMINI_API_KEY` in `.env`, then restart:

```bash
docker compose up -d --force-recreate backend worker
```

Default extraction model: `gemini-2.5-flash`. Default embedding model: `gemini-embedding-001`. If the key is absent, the app uses the constrained regex baseline and semantic search is disabled. The UI/health endpoint discloses which extraction mode is configured.

### Optional demo API key

Set `API_KEY` in `.env` to require an `X-API-Key` header on `/api/*` routes except health. If using the browser UI, also set `NEXT_PUBLIC_API_KEY` as a frontend build-time environment variable and rebuild. This is a simple shared-token control for a demo, **not** a replacement for production identity, roles, CSRF protection, or secret rotation.

## 4. Local development without Docker

### Backend

Install Tesseract OCR and ensure the executable is on PATH. Windows users can install the Tesseract OCR distribution and set `TESSERACT_CMD` if needed; Linux users can install `tesseract-ocr` and `tesseract-ocr-eng`.

```bash
cd backend
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Start Redis separately, then run the API and worker in two terminals:

```bash
# terminal 1
# set REDIS_URL=redis://localhost:6379/0
uvicorn app.main:app --reload --port 8000

# terminal 2
celery -A app.celery_app.celery_app worker --loglevel=INFO --concurrency=2
```

### Frontend

```bash
cd frontend
npm install
# optional: set NEXT_PUBLIC_API_URL=http://localhost:8000 in .env.local
npm run dev
```

Open http://localhost:3000.

## 5. API reference

All uploads use multipart form data with one or more `files` fields. API documentation is also available at `/docs`.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | Health, supported formats, Gemini/semantic-search configuration |
| POST | `/api/documents` | Store multiple files and enqueue background processing |
| GET | `/api/documents` | List documents and summary counts |
| GET | `/api/documents/{id}` | Extracted fields, evidence, line items, validation and source text |
| GET | `/api/jobs/{job_id}` | Processing status and error |
| POST | `/api/documents/{id}/retry` | Requeue a failed document if original file is retained |
| PATCH | `/api/documents/{id}/corrections` | Save human-corrected header fields; records before/after audit event and reruns validation |
| POST | `/api/documents/{id}/review` | Save approved/rejected/needs_changes decision |
| GET | `/api/documents/{id}/history` | Upload, processing, retry and correction event history |
| GET | `/api/search?q=...&mode=keyword` | Keyword search across filename, extracted text and JSON fields |
| GET | `/api/search?q=...&mode=semantic` | Semantic search using stored Gemini embeddings (requires API key and completed embedding) |
| POST | `/api/cross-check` | Compare header fields across two to ten documents (PDF–PDF or PDF–spreadsheet) |
| POST | `/api/import-notebook-jsonl` | Import notebook extraction JSONL for review; source evidence is not recreated |

### Example upload

```bash
curl -X POST http://localhost:8000/api/documents \
  -F 'files=@invoice.pdf' \
  -F 'files=@supplier.xlsx'
```

The response returns `accepted` IDs with `job_status: queued`. Poll `GET /api/jobs/{id}` or the frontend queue. Processing states: `queued`, `processing`, `completed`, `failed`.

### Example manual correction

```bash
curl -X PATCH http://localhost:8000/api/documents/DOCUMENT_ID/corrections \
  -H 'Content-Type: application/json' \
  -d '{"fields":{"invoice_number":"INV-2026-001","total":"575.00"},"note":"Checked against original invoice"}'
```

### Example cross-check

```json
{"document_ids":["pdf-document-id","spreadsheet-document-id"]}
```

The current cross-check compares invoice header fields. It does not yet perform fuzzy line-item row alignment across documents.

## 6. Database schema

See [`docs/database-schema.md`](docs/database-schema.md). Core tables:

- `documents`: metadata, SHA-256, file path, job state, extracted JSON, validation JSON, source text and review decision.
- `document_events`: append-only processing/retry/correction audit events.
- `document_embeddings`: optional vector values and embedding model for semantic retrieval.

The original source is retained under the persistent upload volume so failed jobs can be retried. Define a retention policy before production deployment.

## 7. Tests

```bash
cd backend
pytest -q
```

Tests cover deterministic parsing/validation and API-level health/list/search contracts. Add OCR integration fixtures, spreadsheet fixtures, Gemini mock/contract tests and full browser tests before production use. The test suite does not call the live Gemini API.

## 8. Evaluation

See [`evaluation/REPORT_TEMPLATE.md`](evaluation/REPORT_TEMPLATE.md). Use a labelled held-out dataset and report:

- field-level exact/normalized accuracy by field;
- invoice-level all-fields-correct rate;
- line-item precision/recall or exact row match rate;
- document success and failure rates;
- average and p95 processing time;
- validation precision/recall on known invalid invoices.

Record hardware, OCR language, model, model version, prompt version, dataset size and file-type distribution. Do not call an empty evaluation, synthetic-only smoke test, or regex fallback a measured AI accuracy result.

## 9. Security, reliability and known limitations

Implemented safeguards: extension allow-list, randomized server-side storage names, upload byte limit, PDF page limit, no client-controlled filesystem path, environment-based secrets, optional shared API key, separate worker process, job failure state, source hash, reviewer audit events, evidence checks, strict numeric parsing and human-review routing.

Before production, add proper OIDC/JWT authentication and role-based authorization, malware scanning, file signature/MIME validation, encrypted object storage, database encryption/backups, rate limiting, tenant isolation, CSRF policy where applicable, retention/deletion workflows, observability/alerts, dead-letter queue, job idempotency, PostgreSQL migrations, and load testing. The optional shared API key is not sufficient for a multi-user production service.

Current functional boundaries: one file is treated as one invoice; multi-invoice PDF boundary detection is not included. The cross-check endpoint compares header fields, not line-item alignment. XLS/XLSX parsing reads tabular values but does not interpret every possible workbook formula/format. OCR quality depends on source resolution/language. The fallback extractor is a demo only. Gemini responses still require evidence and human review; source OCR itself can be wrong.

## 10. AI-assisted development disclosure

This project was developed with AI assistance for code scaffolding, debugging, documentation and test design. The final repository owner should review all code, prompts, dependency licenses, API data-processing terms and evaluation results before submission. The extraction prompt is maintained in `backend/app/prompts.py` so it can be versioned and disclosed.

## 11. Recorded walkthrough

Use [`docs/walkthrough-script.md`](docs/walkthrough-script.md) as the 3–5 minute recording checklist. Record a real run with the app running; do not use mock screenshots or claim an unexecuted feature works.
