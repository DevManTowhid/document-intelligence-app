"use client";

import { ChangeEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API_BASE, api, DocumentListResponse, DocumentRecord, Issue } from "@/lib/api";

const FIELD_LABELS: Record<string, string> = {
  invoice_number: "Invoice number", invoice_date: "Invoice date", supplier_name: "Supplier",
  customer_name: "Customer", subtotal: "Subtotal", tax: "Tax", total: "Total", currency: "Currency",
};

function statusClass(status?: string | null) {
  if (status === "validated" || status === "approved" || status === "processed") return "status good";
  if (status === "manual_review" || status === "partial" || status === "needs_changes") return "status warning";
  if (status === "rejected" || status === "failed") return "status bad";
  return "status neutral";
}

function readable(value?: string | null) {
  return value ? value.replaceAll("_", " ") : "Not available";
}

export default function Home() {
  const [records, setRecords] = useState<DocumentRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [summary, setSummary] = useState({ total: 0, validated: 0, manual_review: 0, approved: 0 });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [comparisonTarget, setComparisonTarget] = useState("");
  const [comparison, setComparison] = useState<{ overall_status: string; comparisons: { field: string; status: string; values: { filename: string; value: string }[] }[] } | null>(null);
  const [health, setHealth] = useState<{ status: string; gemini_configured: boolean; gemini_model?: string | null } | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchMode, setSearchMode] = useState<"keyword" | "semantic">("keyword");
  const [searchResults, setSearchResults] = useState<DocumentRecord[] | null>(null);
  const [correctionValues, setCorrectionValues] = useState<Record<string, string>>({});
  const [lineItemsDraft, setLineItemsDraft] = useState("[]");
  const uploadRef = useRef<HTMLInputElement>(null);
  const importRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async (preferredId?: string | null) => {
    const response = await api<DocumentListResponse>("/api/documents");
    setRecords(response.documents);
    setSummary(response.summary);
    setSelectedId((current) => preferredId || (current && response.documents.some((d) => d.id === current) ? current : response.documents[0]?.id ?? null));
  }, []);

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
    api<typeof health>("/api/health").then(setHealth).catch(() => setHealth(null));
    const timer = window.setInterval(() => {
      api<DocumentListResponse>("/api/documents").then((response) => {
        setRecords(response.documents); setSummary(response.summary);
      }).catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [load]);

  const selected = useMemo(() => records.find((item) => item.id === selectedId) || null, [records, selectedId]);
  useEffect(() => {
    if (selected) {
      setCorrectionValues(Object.fromEntries(Object.entries(selected.extraction.fields || {}).map(([key, field]) => [key, String(field?.value ?? "")])));
      setLineItemsDraft(JSON.stringify((selected.extraction.line_items || []).map((item) => Object.fromEntries(["description", "quantity", "unit_price", "amount"].map((key) => [key, (item as any)[key] ?? ""]))), null, 2));
    }
  }, [selectedId, selected?.updated_at]);
  const reviewRecords = records.filter((item) => item.validation_status === "manual_review");

  async function uploadFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = event.target.files;
    if (!files?.length) return;
    setBusy(true); setError(""); setMessage("Processing uploaded documents…");
    try {
      const form = new FormData();
      Array.from(files).forEach((file) => form.append("files", file));
      const response = await api<{ accepted: { id: string; filename: string; job_status: string }[]; failures: { filename: string; error: string }[]; message: string }>("/api/documents", { method: "POST", body: form });
      setMessage(response.message + (response.failures.length ? ` ${response.failures.map((f) => `${f.filename}: ${f.error}`).join(" | ")}` : ""));
      await load(response.accepted[0]?.id || null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setBusy(false); event.target.value = "";
    }
  }

  async function importNotebook(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setBusy(true); setError(""); setMessage("Importing notebook extraction JSONL…");
    try {
      const form = new FormData(); form.append("file", file);
      const response = await api<{ imported: number; failures: { line: number; error: string }[]; notice: string }>("/api/import-notebook-jsonl", { method: "POST", body: form });
      setMessage(`Imported ${response.imported} records. ${response.notice}`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed.");
    } finally {
      setBusy(false); event.target.value = "";
    }
  }

  async function runCrossCheck() {
    if (!selected || !comparisonTarget) return;
    setBusy(true); setError(""); setComparison(null);
    try {
      const result = await api<{ overall_status: string; comparisons: { field: string; status: string; values: { filename: string; value: string }[] }[] }>("/api/cross-check", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ document_ids: [selected.id, comparisonTarget] }),
      });
      setComparison(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cross-check failed.");
    } finally { setBusy(false); }
  }

  async function submitReview(decision: "approved" | "rejected" | "needs_changes") {
    if (!selected) return;
    setBusy(true); setError("");
    try {
      await api<DocumentRecord>(`/api/documents/${selected.id}/review`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision, note: reviewNote }),
      });
      setMessage(`${selected.filename} marked ${decision.replaceAll("_", " ")}.`);
      setReviewNote(""); await load(selected.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save review decision.");
    } finally { setBusy(false); }
  }

  async function runSearch() {
    if (!searchQuery.trim()) return;
    setBusy(true); setError("");
    try {
      const result = await api<{ results: DocumentRecord[] }>(`/api/search?q=${encodeURIComponent(searchQuery)}&mode=${searchMode}`);
      setSearchResults(result.results);
      setMessage(`${result.results.length} matching document(s).`);
    } catch (err) { setError(err instanceof Error ? err.message : "Search failed."); }
    finally { setBusy(false); }
  }

  async function saveCorrections() {
    if (!selected) return;
    const fields = Object.fromEntries(Object.entries(correctionValues).filter(([key, value]) =>
      key in (selected.extraction.fields || {}) && value !== String(selected.extraction.fields?.[key]?.value ?? "")
    ));
    setBusy(true); setError("");
    try {
      let line_items;
      try { line_items = JSON.parse(lineItemsDraft); if (!Array.isArray(line_items)) throw new Error("Line items must be a JSON array."); }
      catch (err) { throw new Error(err instanceof Error ? err.message : "Invalid line-item JSON."); }
      await api(`/api/documents/${selected.id}/corrections`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ fields, line_items, note: "Manual correction from review console" }) });
      setMessage("Corrections saved and validation rerun."); await load(selected.id);
    } catch (err) { setError(err instanceof Error ? err.message : "Could not save corrections."); }
    finally { setBusy(false); }
  }

  async function retryProcessing() {
    if (!selected) return;
    setBusy(true); setError("");
    try { await api(`/api/documents/${selected.id}/retry`, { method: "POST" }); setMessage("Retry queued."); await load(selected.id); }
    catch (err) { setError(err instanceof Error ? err.message : "Retry failed."); }
    finally { setBusy(false); }
  }

  async function refresh() {
    setBusy(true); setError("");
    try { await load(selectedId); setMessage("Dashboard refreshed."); }
    catch (err) { setError(err instanceof Error ? err.message : "Refresh failed."); }
    finally { setBusy(false); }
  }

  return (
    <main className="shell">
      <header className="topbar">
        <div className="brand-mark">DI</div>
        <div className="brand-copy"><div className="eyebrow">DOCUMENT OPERATIONS</div><h1>Intelligence Console</h1></div>
        <div className="top-actions">
          <span className={`connection ${health?.status === "ok" ? "online" : "offline"}`}><i /> API {health?.status === "ok" ? "connected" : "not connected"}</span>
          <button className="button secondary" onClick={refresh} disabled={busy}>Refresh</button>
        </div>
      </header>

      <section className="intro-row">
        <div><p className="eyebrow">INVOICE EXTRACTION + CONTROL</p><h2>Evidence before approval.</h2><p className="subheading">Ingest source files, inspect extracted values, and route uncertain financial records to human review.</p></div>
        <div className="model-panel"><span className="model-dot" /><div><strong>{health?.gemini_configured ? "Gemini configured" : "Offline baseline"}</strong><small>{health?.gemini_configured ? (health.gemini_model || "Configured model") : "Regex demo only — limited layouts"}</small></div></div>
      </section>

      <section className="metrics-grid">
        <Metric label="Documents" value={summary.total} note="Uploaded or imported" />
        <Metric label="Validated" value={summary.validated} note="No rule violations" />
        <Metric label="Needs review" value={summary.manual_review} note="Evidence or financial issues" accent="amber" />
        <Metric label="Approved" value={summary.approved} note="Human decision recorded" accent="green" />
      </section>

      <section className="panel search-panel">
        <div className="panel-heading"><div><p className="eyebrow">DOCUMENT DISCOVERY</p><h3>Search processed documents</h3></div></div>
        <div className="search-controls">
          <input value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") runSearch(); }} placeholder="Search invoice number, supplier, text…" />
          <select value={searchMode} onChange={(e) => setSearchMode(e.target.value as "keyword" | "semantic")}><option value="keyword">Keyword</option><option value="semantic">Semantic (Gemini)</option></select>
          <button className="button secondary" onClick={runSearch} disabled={busy || !searchQuery.trim()}>Search</button>
          {searchResults && <button className="button secondary" onClick={() => setSearchResults(null)}>Clear</button>}
        </div>
        {searchResults && <div className="search-results">{searchResults.length ? searchResults.map((item) => <button key={item.id} onClick={() => { setSelectedId(item.id); setSearchResults(null); }}><strong>{item.filename}</strong><span>{readable(item.validation_status)} · {new Date(item.created_at).toLocaleString()}</span></button>) : <p>No matching documents.</p>}</div>}
      </section>

      <section className="workspace-grid">
        <aside className="panel queue-panel">
          <div className="panel-heading"><div><p className="eyebrow">WORKSPACE</p><h3>Document queue</h3></div><span className="count-pill">{records.length}</span></div>
          <div className="upload-box">
            <div className="upload-icon">↑</div><strong>Upload source documents</strong><p>PDF, JPG, PNG, TIFF, XLSX, XLS, CSV</p>
            <button className="button primary full" onClick={() => uploadRef.current?.click()} disabled={busy}>{busy ? "Processing…" : "Choose files"}</button>
            <input ref={uploadRef} type="file" hidden multiple accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv" onChange={uploadFiles} />
            <div className="upload-divider"><span>OR</span></div>
            <button className="button secondary full" onClick={() => importRef.current?.click()} disabled={busy}>Import notebook JSONL</button>
            <input ref={importRef} type="file" hidden accept=".jsonl,.ndjson" onChange={importNotebook} />
            <small className="hint">Import invoice_extractions.jsonl from your Colab run. Source evidence is not recreated by JSONL import.</small>
          </div>
          <div className="queue-filter"><span>ALL DOCUMENTS</span><span>{records.length} RECORDS</span></div>
          <div className="document-list">
            {records.length === 0 ? <div className="empty-state"><strong>No documents yet</strong><p>Upload a small test invoice to start.</p></div> : records.map((item) => (
              <button className={`document-row ${selectedId === item.id ? "selected" : ""}`} key={item.id} onClick={() => setSelectedId(item.id)}>
                <div className="file-type">{item.extension.replace(".", "").slice(0, 4).toUpperCase() || "DOC"}</div>
                <div className="document-copy"><strong>{item.filename}</strong><small>{new Date(item.created_at).toLocaleString()}</small><span className={statusClass(["queued", "processing", "failed"].includes(item.job_status || "") ? item.job_status : item.validation_status)}>{readable(["queued", "processing", "failed"].includes(item.job_status || "") ? item.job_status : item.validation_status)}</span></div>
                <span className="chevron">›</span>
              </button>
            ))}
          </div>
        </aside>

        <section className="panel detail-panel">
          {!selected ? <div className="empty-detail"><div className="empty-symbol">▤</div><h3>Select a document</h3><p>Extraction evidence and validation results will appear here.</p></div> : <>
            <div className="detail-header">
              <div><p className="eyebrow">DOCUMENT REVIEW</p><h3>{selected.filename}</h3><div className="meta-row"><span className={statusClass(selected.validation_status)}>{readable(selected.validation_status)}</span><span>{selected.extraction_backend.replaceAll("_", " ")}</span><span>{selected.sha256.slice(0, 14)}…</span></div></div>
              <div className="detail-actions">{selected.job_status === "failed" && <button className="button secondary" onClick={retryProcessing} disabled={busy}>Retry processing</button>}<span className="issue-total"><strong>{selected.validation.issue_count}</strong><small>issues</small></span></div>
            </div>

            {selected.job_status === "queued" || selected.job_status === "processing" ? <div className="notice warning-notice"><strong>Processing {selected.job_status}.</strong> OCR and AI extraction are running in the background. This panel refreshes automatically.</div> : null}
            {selected.job_status === "failed" && <div className="notice warning-notice"><strong>Processing failed.</strong> {selected.processing_error || "No error detail was returned."}</div>}
            {selected.extraction_backend !== "gemini_structured_output" && selected.job_status === "completed" && <div className="notice warning-notice"><strong>Baseline extraction active.</strong> Review all values carefully. The notebook's regex fallback is layout-specific and should not be treated as production AI extraction.</div>}

            <div className="section-heading"><h4>Extracted invoice fields</h4><span>Values require matching source evidence</span></div>
            <div className="fields-grid">
              {Object.entries(selected.extraction.fields || {}).map(([key, field]) => <div className="field-card" key={key}>
                <label>{FIELD_LABELS[key] || key.replaceAll("_", " ")}</label>
                <strong className={field.value ? "field-value" : "field-missing"}>{field.value || "Not extracted"}</strong>
                <span className={field.status === "evidence_verified" ? "verified" : "unverified"}>{readable(field.status)}</span>
                {(field.evidence || []).map((evidence, index) => <div className="evidence" key={index}><span>{evidence.locator}</span><q>{evidence.quote}</q></div>)}
              </div>)}
            </div>

            <div className="correction-panel">
              <div className="section-heading"><h4>Correct extracted fields</h4><span>Human corrections are audited</span></div>
              <div className="correction-grid">{Object.entries(FIELD_LABELS).map(([key, label]) => <label key={key}>{label}<input value={correctionValues[key] ?? String(selected.extraction.fields?.[key]?.value ?? "")} onChange={(e) => setCorrectionValues((prev) => ({ ...prev, [key]: e.target.value }))} /></label>)}</div>
              <label className="line-items-editor">Line items JSON (description, quantity, unit_price, amount)<textarea value={lineItemsDraft} onChange={(e) => setLineItemsDraft(e.target.value)} rows={6} spellCheck={false} /></label>
              <button className="button secondary" onClick={saveCorrections} disabled={busy}>Save corrections and revalidate</button>
            </div>

            <div className="section-heading line-heading"><h4>Line items</h4><span>{selected.extraction.line_items?.length || 0} extracted</span></div>
            {selected.extraction.line_items?.length ? <div className="table-wrap"><table><thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr></thead><tbody>{selected.extraction.line_items.map((item, index) => <tr key={index}><td>{item.description || "—"}</td><td>{item.quantity || "—"}</td><td>{item.unit_price || "—"}</td><td>{item.amount || "—"}</td></tr>)}</tbody></table></div> : <div className="inline-empty">No evidence-verified line items were extracted. This is a blocking issue for invoice approval.</div>}

            <div className="section-heading line-heading"><h4>Cross-document consistency</h4><span>PDF–PDF / PDF–Excel header check</span></div>
            <div className="cross-check-box">
              <div className="cross-check-controls">
                <select value={comparisonTarget} onChange={(event) => { setComparisonTarget(event.target.value); setComparison(null); }}>
                  <option value="">Choose a second document…</option>
                  {records.filter((item) => item.id !== selected.id).map((item) => <option key={item.id} value={item.id}>{item.filename}</option>)}
                </select>
                <button className="button secondary" onClick={runCrossCheck} disabled={busy || !comparisonTarget}>Compare fields</button>
              </div>
              {comparison && <div className="comparison-results">
                <div className={`comparison-summary ${comparison.overall_status === "mismatch" ? "mismatch" : ""}`}>Comparison result: {readable(comparison.overall_status)}</div>
                {comparison.comparisons.filter((item) => item.status !== "insufficient_evidence").map((item) => <div className="comparison-row" key={item.field}><strong>{FIELD_LABELS[item.field] || item.field}</strong><span className={item.status === "match" ? "verified" : "unverified"}>{item.status}</span><small>{item.values.map((entry) => `${entry.filename}: ${entry.value}`).join(" · ")}</small></div>)}
              </div>}
            </div>

            <div className="section-heading line-heading"><h4>Validation findings</h4><span>{selected.validation.issues.length} findings</span></div>
            <div className="issue-list">{selected.validation.issues.length ? selected.validation.issues.map((issue, index) => <IssueRow issue={issue} key={`${issue.code}-${index}`} />) : <div className="success-row">No validation issues were recorded for this document.</div>}</div>

            <div className="review-panel">
              <div><p className="eyebrow">HUMAN-IN-THE-LOOP</p><h4>Review decision</h4><p>Approval is a human decision; validation does not silently modify source values.</p></div>
              {selected.review_decision && <span className={statusClass(selected.review_decision)}>{`Previously ${readable(selected.review_decision)}`}</span>}
              <textarea value={reviewNote} onChange={(event) => setReviewNote(event.target.value)} placeholder="Reviewer note (optional)" rows={2} />
              <div className="review-actions">
                <button className="button approve" onClick={() => submitReview("approved")} disabled={busy}>Approve</button>
                <button className="button secondary" onClick={() => submitReview("needs_changes")} disabled={busy}>Needs changes</button>
                <button className="button reject" onClick={() => submitReview("rejected")} disabled={busy}>Reject</button>
              </div>
            </div>
          </>}
        </section>
      </section>

      {(message || error) && <div className={`toast ${error ? "toast-error" : "toast-info"}`} role="status">{error || message}<button onClick={() => { setMessage(""); setError(""); }}>×</button></div>}
      <footer><span>Document Intelligence Prototype · Evidence-linked extraction</span><span>API: {API_BASE}</span></footer>
    </main>
  );
}

function Metric({ label, value, note, accent }: { label: string; value: number; note: string; accent?: string }) {
  return <div className={`metric-card ${accent || ""}`}><span>{label}</span><strong>{value}</strong><small>{note}</small></div>;
}

function IssueRow({ issue }: { issue: Issue }) {
  return <div className="issue-row"><span className={`severity ${issue.severity === "high" ? "severity-high" : "severity-warning"}`}>{issue.severity}</span><div><strong>{readable(issue.code)}</strong><p>{issue.message}</p></div></div>;
}
