export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export type Evidence = { quote: string; locator: string };
export type FieldValue = { value: string | null; status: string; evidence?: Evidence[] };
export type LineItem = {
  description: string | null;
  quantity: string | null;
  unit_price: string | null;
  amount: string | null;
  evidence?: Record<string, Evidence | null>;
};
export type Issue = { code: string; severity: string; message: string };
export type DocumentRecord = {
  id: string;
  filename: string;
  extension: string;
  sha256: string;
  created_at: string;
  extraction_backend: string;
  extraction_status: string;
  validation_status: string;
  extraction: { fields: Record<string, FieldValue>; line_items: LineItem[]; conflicts?: string[] };
  validation: { validation_status: string; review_required: boolean; issue_count: number; issues: Issue[]; parsed?: Record<string, string> };
  review_decision?: string | null;
  review_note?: string | null;
  reviewed_at?: string | null;
  job_status?: string;
  processing_error?: string | null;
  updated_at?: string;
  source_text?: string;
};

export type DocumentListResponse = {
  documents: DocumentRecord[];
  summary: { total: number; validated: number; manual_review: number; approved: number; queued?: number; processing?: number; failed?: number };
};

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers || {});
  const apiKey = process.env.NEXT_PUBLIC_API_KEY;
  if (apiKey) headers.set("X-API-Key", apiKey);
  const response = await fetch(`${API_BASE}${path}`, { ...init, headers, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || body.message || `API request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}
