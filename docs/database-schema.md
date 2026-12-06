# Database schema

The demo uses SQLite with foreign-key relationships and a shared Docker volume. The schema is initialized/migrated by `backend/app/main.py` at startup.

```mermaid
erDiagram
  DOCUMENTS ||--o{ DOCUMENT_EVENTS : has
  DOCUMENTS ||--o| DOCUMENT_EMBEDDINGS : indexed_by
  DOCUMENTS {
    text id PK
    text filename
    text extension
    text sha256
    text created_at
    text updated_at
    text extraction_backend
    text extraction_status
    text validation_status
    text job_status
    text file_path
    text processing_error
    text extracted_json
    text validation_json
    text source_text
    text review_decision
    text review_note
    text reviewed_at
  }
  DOCUMENT_EVENTS {
    integer id PK
    text document_id FK
    text event_type
    text message
    text created_at
  }
  DOCUMENT_EMBEDDINGS {
    text document_id PK,FK
    text embedding_json
    text model
    text updated_at
  }
```

## Table responsibilities

- `documents`: one record per uploaded file/invoice. `extracted_json` contains field values, evidence and line items. `validation_json` contains parsed values, issue codes and review requirement. `source_text` contains page/frame/sheet-labeled extracted text. `file_path` points to the retained original in the persistent upload volume.
- `document_events`: append-only event stream for upload, processing, failures, retries, corrections and embedding warnings. Correction events contain before/after values and the review note.
- `document_embeddings`: optional JSON-serialized embedding vector with model/version identifier. Semantic search compares cosine similarity against the query embedding.

## Production migration notes

For concurrent multi-instance deployment, migrate the document and event tables to PostgreSQL using Alembic, add `JSONB` columns and a `pgvector` vector column/index, and move `file_path` to an object-storage key. Keep Celery task messages small (document ID only), use database transactions for state changes, and add tenant/user foreign keys and retention metadata.
