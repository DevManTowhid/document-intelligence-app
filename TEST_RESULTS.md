# Test results from the delivered workspace

Execution date: 2026-12-06 (UTC)

## Backend

Command:

```bash
cd backend && pytest -q
```

Result: **14 passed**.

Coverage in this run:
- monetary/date parsing and ambiguity rejection;
- financial validation does not silently repair a total;
- constrained fallback extraction on a controlled invoice layout;
- CSV parsing;
- XLSX multi-sheet parsing;
- digital PDF native text extraction;
- image OCR with Tesseract preprocessing;
- corrupted PDF failure handling;
- health endpoint contract;
- invalid empty search rejection;
- processing status lookup;
- asynchronous upload enqueue contract (Celery dispatch mocked in the unit test);
- manual correction persistence and audit-history event.

The tests do not call Gemini, do not measure OCR quality on a representative image set, and do not constitute a labeled-dataset accuracy evaluation.

## Frontend

The TSX/TypeScript source files were parsed/transpiled with the globally available TypeScript compiler; syntax checks passed for `page.tsx`, `layout.tsx` and `lib/api.ts`.

A full `npm install` did not finish within the available execution window, so `npm run typecheck`, `npm run build`, and browser end-to-end tests were **not verified** in this environment. Run them locally after installing dependencies.

## Docker

Docker Compose image build and multi-container runtime were not executed in this environment. Verify with `docker compose up --build` on the target machine.
