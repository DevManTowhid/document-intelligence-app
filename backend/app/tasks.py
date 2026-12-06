from __future__ import annotations
import json
from pathlib import Path
from datetime import datetime, timezone
from .celery_app import celery_app
from . import main


def now():
    return datetime.now(timezone.utc).isoformat()


def event(conn, document_id: str, event_type: str, message: str):
    conn.execute(
        "INSERT INTO document_events(document_id,event_type,message,created_at) VALUES(?,?,?,?)",
        (document_id, event_type, message, now()),
    )


@celery_app.task(bind=True, name="app.tasks.process_document_task", autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={"max_retries": 2})
def process_document_task(self, document_id: str):
    with main.db_connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            return {"document_id": document_id, "status": "missing"}
        path = Path(row["file_path"] or "")
        conn.execute("UPDATE documents SET job_status='processing', extraction_status='processing', updated_at=? WHERE id=?", (now(), document_id))
        event(conn, document_id, "processing_started", "Document processing started.")
    try:
        if not path.is_file():
            raise FileNotFoundError("Stored source document is missing.")
        result = main.process_document(path)
        extraction_status = "partial" if result["errors"] else "processed"
        with main.db_connect() as conn:
            conn.execute(
                """UPDATE documents SET extraction_backend=?, extraction_status=?, validation_status=?,
                   extracted_json=?, validation_json=?, source_text=?, job_status='completed',
                   processing_error=NULL, updated_at=? WHERE id=?""",
                (result["backend"], extraction_status, result["validation"]["validation_status"],
                 json.dumps(result["extraction"], ensure_ascii=False),
                 json.dumps(result["validation"], ensure_ascii=False), result["source_text"], now(), document_id),
            )
            event(conn, document_id, "processing_completed", f"Processed with {result['backend']}; {result['validation']['issue_count']} validation issue(s).")
        # Persist semantic embeddings when the hosted embedding API is configured.
        if main.GEMINI_API_KEY and result["source_text"].strip():
            try:
                from google import genai
                client = genai.Client(api_key=main.GEMINI_API_KEY)
                embedding = client.models.embed_content(
                    model=__import__("os").getenv("EMBEDDING_MODEL", "gemini-embedding-001"),
                    contents=result["source_text"][:12000],
                ).embeddings[0].values
                with main.db_connect() as conn:
                    conn.execute("INSERT OR REPLACE INTO document_embeddings(document_id,embedding_json,model,updated_at) VALUES(?,?,?,?)",
                                 (document_id, json.dumps(embedding), __import__("os").getenv("EMBEDDING_MODEL", "gemini-embedding-001"), now()))
            except Exception as embedding_error:
                with main.db_connect() as conn:
                    event(conn, document_id, "embedding_warning", f"Semantic embedding skipped: {type(embedding_error).__name__}")
        main.mark_possible_duplicates()
        return {"document_id": document_id, "status": "completed"}
    except Exception as exc:
        with main.db_connect() as conn:
            conn.execute("UPDATE documents SET job_status='failed', extraction_status='failed', processing_error=?, updated_at=? WHERE id=?", (f"{type(exc).__name__}: {exc}", now(), document_id))
            event(conn, document_id, "processing_failed", f"{type(exc).__name__}: {exc}")
        raise
