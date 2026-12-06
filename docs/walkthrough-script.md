# 3–5 minute recorded walkthrough

1. Show the running Docker Compose services and the dashboard health indicator.
2. Upload a digital PDF invoice, a scanned image/PDF, and a spreadsheet/CSV. Explain supported extensions and the upload limit.
3. Show that uploads immediately enter `queued` and then `processing`; point out that OCR/LLM work is performed by the Celery worker, not inside the upload request.
4. Open a completed invoice. Show extracted header fields, evidence quotes/locators, line items, extraction backend and validation findings.
5. Open a deliberately inconsistent invoice and show why it is routed to manual review.
6. Correct one value, save it, and show that validation is rerun and an audit event is recorded.
7. Compare two documents using the cross-check control. State clearly that current cross-check aligns header fields, not line-item rows.
8. Search by keyword. If Gemini embeddings are configured, demonstrate semantic search; otherwise disclose that it is unavailable in the current run.
9. Show failed-job retry if a controlled corrupt file was uploaded.
10. Finish by showing the test command and evaluation report with measured results only.

Do not stage fake metrics, simulated success states, or fabricated screenshots. Record the actual environment and model configuration used.
