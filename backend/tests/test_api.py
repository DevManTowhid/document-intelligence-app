import json
import sys
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.main import app, db_connect, utc_now

client = TestClient(app)


def test_health_reports_supported_formats():
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert ".pdf" in body["supported_extensions"]
    assert body["queue"] == "redis_celery"


def test_empty_search_is_rejected():
    response = client.get("/api/search", params={"q": " "})
    assert response.status_code == 422


def test_job_status_and_manual_correction_audit():
    document_id = str(uuid.uuid4())
    extraction = {"fields": {
        "invoice_number": {"value": "INV-OLD", "status": "evidence_verified"},
        "invoice_date": {"value": "2026-12-01", "status": "evidence_verified"},
        "supplier_name": {"value": "Example Supplier", "status": "evidence_verified"},
        "customer_name": {"value": "Example Buyer", "status": "evidence_verified"},
        "subtotal": {"value": "100.00", "status": "evidence_verified"},
        "tax": {"value": "15.00", "status": "evidence_verified"},
        "total": {"value": "115.00", "status": "evidence_verified"},
        "currency": {"value": "USD", "status": "evidence_verified"},
    }, "line_items": [], "conflicts": []}
    validation = {"validation_status": "validated", "review_required": False, "issue_count": 0, "issues": [], "parsed": {}}
    with db_connect() as conn:
        conn.execute("""INSERT INTO documents (
            id,filename,extension,sha256,created_at,extraction_backend,extraction_status,
            validation_status,extracted_json,validation_json,source_text,review_decision,
            review_note,reviewed_at,job_status,file_path,processing_error,updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (document_id,"api-test.pdf",".pdf","testhash",utc_now(),"test","processed","validated",
         json.dumps(extraction),json.dumps(validation),"Invoice Number: INV-OLD",None,None,None,
         "completed",None,None,utc_now()))
    try:
        status = client.get(f"/api/jobs/{document_id}")
        assert status.status_code == 200
        assert status.json()["job_status"] == "completed"
        corrected = client.patch(f"/api/documents/{document_id}/corrections", json={
            "fields": {"invoice_number": "INV-NEW"}, "note": "Checked against original"
        })
        assert corrected.status_code == 200
        assert corrected.json()["extraction"]["fields"]["invoice_number"]["value"] == "INV-NEW"
        history = client.get(f"/api/documents/{document_id}/history")
        assert history.status_code == 200
        assert any(event["event_type"] == "manual_correction" for event in history.json()["events"])
    finally:
        with db_connect() as conn:
            conn.execute("DELETE FROM document_events WHERE document_id=?", (document_id,))
            conn.execute("DELETE FROM document_embeddings WHERE document_id=?", (document_id,))
            conn.execute("DELETE FROM documents WHERE id=?", (document_id,))


def test_upload_queues_background_job(monkeypatch):
    import types
    fake_task = types.SimpleNamespace(apply_async=lambda *args, **kwargs: None)
    fake_module = types.SimpleNamespace(process_document_task=fake_task)
    monkeypatch.setitem(sys.modules, "app.tasks", fake_module)
    response = client.post("/api/documents", files={"files": ("queued-test.pdf", b"%PDF-1.4 test fixture", "application/pdf")})
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"][0]["job_status"] == "queued"
    document_id = body["accepted"][0]["id"]
    with db_connect() as conn:
        row = conn.execute("SELECT file_path,job_status FROM documents WHERE id=?", (document_id,)).fetchone()
        assert row["job_status"] == "queued"
        Path(row["file_path"]).unlink(missing_ok=True)
        conn.execute("DELETE FROM document_events WHERE document_id=?", (document_id,))
        conn.execute("DELETE FROM documents WHERE id=?", (document_id,))
