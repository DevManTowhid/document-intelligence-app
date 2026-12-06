from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
import uuid
import zipfile
from datetime import date, datetime, timezone
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
import hmac
from pydantic import BaseModel, Field

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", APP_DIR.parent / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "documents.sqlite3"
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(32 * 1024 * 1024)))
MAX_PDF_PAGES = int(os.getenv("MAX_PDF_PAGES", "1000"))
CHUNK_CHARS = int(os.getenv("CHUNK_CHARS", "14000"))
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".xlsx", ".xls", ".csv"}

DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="AI Document Intelligence API", version="0.1.0")
origins = [item.strip() for item in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if item.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["*"],
)

API_KEY = os.getenv("API_KEY", "").strip()

class OptionalAPIKeyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        # Local development is open by default. Set API_KEY to require X-API-Key.
        if API_KEY and request.url.path.startswith("/api/") and request.url.path != "/api/health":
            supplied = request.headers.get("x-api-key", "")
            if not hmac.compare_digest(supplied, API_KEY):
                return JSONResponse({"detail": "Unauthorized: provide a valid X-API-Key header."}, status_code=401)
        return await call_next(request)

app.add_middleware(OptionalAPIKeyMiddleware)


class ReviewRequest(BaseModel):
    decision: str = Field(pattern="^(approved|rejected|needs_changes)$")
    note: str = Field(default="", max_length=2000)


class CrossCheckRequest(BaseModel):
    document_ids: list[str] = Field(min_length=2, max_length=10)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def db_connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db_connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                extension TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                extraction_backend TEXT NOT NULL,
                extraction_status TEXT NOT NULL,
                validation_status TEXT NOT NULL,
                extracted_json TEXT NOT NULL,
                validation_json TEXT NOT NULL,
                source_text TEXT NOT NULL,
                review_decision TEXT,
                review_note TEXT,
                reviewed_at TEXT,
                job_status TEXT NOT NULL DEFAULT 'completed',
                file_path TEXT,
                processing_error TEXT,
                updated_at TEXT
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_created ON documents(created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(sha256)")
        # Backward-compatible migrations for databases created by the starter version.
        columns = {row[1] for row in conn.execute("PRAGMA table_info(documents)").fetchall()}
        for name, declaration in {
            "job_status": "TEXT NOT NULL DEFAULT 'completed'",
            "file_path": "TEXT",
            "processing_error": "TEXT",
            "updated_at": "TEXT",
        }.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE documents ADD COLUMN {name} {declaration}")
        conn.execute("""CREATE TABLE IF NOT EXISTS document_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL,
            event_type TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL,
            FOREIGN KEY(document_id) REFERENCES documents(id))""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_events_document ON document_events(document_id, created_at)")
        conn.execute("""CREATE TABLE IF NOT EXISTS document_embeddings (
            document_id TEXT PRIMARY KEY, embedding_json TEXT NOT NULL, model TEXT NOT NULL,
            updated_at TEXT NOT NULL, FOREIGN KEY(document_id) REFERENCES documents(id))""")


init_db()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def clean_text(value: Any) -> str:
    # Retain line boundaries and column spacing: aligned invoice tables rely on both.
    raw = str(value or "").replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in raw.split("\n") if line.strip())


def normalize(value: Any) -> str:
    raw = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return "".join(ch for ch in raw if ch.isalnum())



def ocr_image_text(image: Any) -> str:
    """Run OCR against original and contrast-enhanced/upscaled variants; keep best text."""
    import pytesseract
    from PIL import Image, ImageEnhance, ImageOps
    command = os.getenv("TESSERACT_CMD", "").strip()
    if command:
        pytesseract.pytesseract.tesseract_cmd = command
    base = ImageOps.exif_transpose(image.copy()).convert("RGB")
    gray = ImageOps.grayscale(base)
    enhanced = ImageOps.autocontrast(gray)
    enhanced = ImageEnhance.Sharpness(enhanced).enhance(1.5)
    if max(enhanced.size) < 1800:
        scale = min(3.0, 1800 / max(enhanced.size))
        enhanced = enhanced.resize((int(enhanced.width * scale), int(enhanced.height * scale)), Image.Resampling.LANCZOS)
    threshold = enhanced.point(lambda pixel: 255 if pixel > 175 else 0)
    candidates = []
    for candidate in (base, enhanced, threshold):
        for psm in (6, 11):
            try:
                text = clean_text(pytesseract.image_to_string(candidate, lang=os.getenv("OCR_LANGUAGE", "eng"), config=f"--oem 3 --psm {psm}"))
                if text:
                    candidates.append(text)
            except Exception:
                continue
    return max(candidates, key=len) if candidates else ""


def read_pdf(path: Path) -> list[dict[str, str]]:
    try:
        import fitz
    except ImportError as exc:
        raise RuntimeError("PyMuPDF is not installed. Install backend/requirements.txt.") from exc
    pages: list[dict[str, str]] = []
    with fitz.open(path) as pdf:
        if len(pdf) == 0:
            raise ValueError("The PDF contains no pages.")
        if len(pdf) > MAX_PDF_PAGES:
            raise ValueError(f"PDF page count {len(pdf)} exceeds configured limit {MAX_PDF_PAGES}.")
        for page_index, page in enumerate(pdf, start=1):
            text = clean_text(page.get_text("text", sort=True))
            method = "native_text"
            if len(text) < 35:
                try:
                    from PIL import Image
                    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                    image = Image.open(io.BytesIO(pix.tobytes("png")))
                    ocr_text = ocr_image_text(image)
                    if len(ocr_text) > len(text):
                        text, method = ocr_text, "tesseract_ocr"
                except Exception as exc:
                    if not text:
                        text = ""
                    method = f"native_text_ocr_unavailable:{type(exc).__name__}"
            pages.append({"locator": f"page={page_index}", "text": text, "method": method})
    return pages


def read_image(path: Path) -> list[dict[str, str]]:
    try:
        import pytesseract  # noqa: F401 - validate OCR dependency before opening image
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("Pillow and pytesseract are required for image OCR.") from exc
    units = []
    with Image.open(path) as image:
        frame_count = getattr(image, "n_frames", 1)
        for frame_index in range(frame_count):
            image.seek(frame_index)
            frame = image.copy()
            text = ocr_image_text(frame)
            units.append({"locator": f"frame={frame_index + 1}", "text": text, "method": "tesseract_ocr"})
    return units


def read_xlsx(path: Path) -> list[dict[str, str]]:
    from openpyxl import load_workbook
    workbook = load_workbook(path, read_only=True, data_only=True)
    units = []
    try:
        for sheet in workbook.worksheets:
            rows = []
            for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                values = ["" if value is None else str(value) for value in row]
                if any(value.strip() for value in values):
                    rows.append(f"row={row_index}: " + " | ".join(values))
            units.append({"locator": f"sheet={sheet.title}", "text": "\n".join(rows), "method": "openpyxl_cached_values"})
    finally:
        workbook.close()
    return units


def read_xls(path: Path) -> list[dict[str, str]]:
    try:
        import xlrd
    except ImportError as exc:
        raise RuntimeError("xlrd is required to read legacy .xls files.") from exc
    workbook = xlrd.open_workbook(path, on_demand=True)
    units = []
    try:
        for sheet in workbook.sheets():
            rows = []
            for row_index in range(sheet.nrows):
                values = [str(sheet.cell_value(row_index, col)) for col in range(sheet.ncols)]
                if any(value.strip() for value in values):
                    rows.append(f"row={row_index + 1}: " + " | ".join(values))
            units.append({"locator": f"sheet={sheet.name}", "text": "\n".join(rows), "method": "xlrd_values"})
    finally:
        workbook.release_resources()
    return units


def read_csv(path: Path) -> list[dict[str, str]]:
    raw = path.read_bytes()
    decoded = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            decoded = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        raise ValueError("CSV encoding could not be identified safely.")
    sample = decoded[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    reader = csv.reader(io.StringIO(decoded), dialect)
    for row_index, row in enumerate(reader, start=1):
        if any(str(value).strip() for value in row):
            rows.append(f"row={row_index}: " + " | ".join(str(value) for value in row))
    return [{"locator": "csv", "text": "\n".join(rows), "method": "csv_reader"}]


def ingest_file(path: Path) -> list[dict[str, str]]:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return read_pdf(path)
    if ext in {".jpg", ".jpeg", ".png", ".tif", ".tiff"}:
        return read_image(path)
    if ext == ".xlsx":
        return read_xlsx(path)
    if ext == ".xls":
        return read_xls(path)
    if ext == ".csv":
        return read_csv(path)
    raise ValueError(f"Unsupported file type: {ext or '(no extension)'}")


def build_chunks(units: list[dict[str, str]]) -> list[dict[str, str]]:
    chunks: list[dict[str, str]] = []
    current: list[str] = []
    current_chars = 0
    current_locator = ""
    for unit in units:
        body = clean_text(unit.get("text"))
        if not body:
            continue
        locator = unit.get("locator", "source")
        # Preserve source-unit boundaries and split oversized pages/worksheets safely.
        pieces = [body[i:i + CHUNK_CHARS] for i in range(0, len(body), CHUNK_CHARS)]
        for piece_index, piece in enumerate(pieces, start=1):
            prefix = locator if len(pieces) == 1 else f"{locator}, segment={piece_index}"
            item = f"[SOURCE: {prefix}]\n{piece}"
            if current and current_chars + len(item) > CHUNK_CHARS:
                chunks.append({"locator": current_locator, "text": "\n\n".join(current)})
                current, current_chars = [], 0
            if not current:
                current_locator = prefix
            current.append(item)
            current_chars += len(item)
    if current:
        chunks.append({"locator": current_locator, "text": "\n\n".join(current)})
    return chunks


from .prompts import EXTRACTION_PROMPT


def gemini_extract(chunk: str) -> dict[str, Any]:
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=GEMINI_API_KEY)
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=EXTRACTION_PROMPT + chunk,
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0),
    )
    text = getattr(response, "text", None)
    if not text:
        raise ValueError("Gemini returned an empty response.")
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Gemini response was not a JSON object.")
    return parsed


def regex_field(text: str, patterns: list[str]) -> dict[str, Any]:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        if match:
            value = match.group(1).strip().strip(" |\t")
            line = next((line.strip() for line in text.splitlines() if match.group(0) in line), match.group(0))
            return {"value": value, "evidence_quote": line}
    return {"value": None, "evidence_quote": None}


def regex_extract(chunk: str) -> dict[str, Any]:
    # Deliberately limited fallback. It is not a replacement for a document model.
    patterns = {
        "invoice_number": [r"\binvoice\s*(?:no\.?|number|#)\s*[:#-]?\s*([A-Z0-9][A-Z0-9-]{2,})"],
        "invoice_date": [r"(?:invoice\s*date|date)\s*[:#-]?\s*([0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}[/-][0-9]{1,2}[/-][0-9]{2,4})"],
        "supplier_name": [r"(?:supplier|vendor|from)\s*[:#-]?\s*([^\n|]{2,80})"],
        "customer_name": [r"(?:bill\s*to|customer|client)\s*[:#-]?\s*([^\n|]{2,80})"],
        "subtotal": [r"(?:sub\s*total|subtotal)\s*[:#-]?\s*([$€£]?[0-9][0-9,.]*)"],
        "tax": [r"(?:tax|vat)\s*[:#-]?\s*([$€£]?[0-9][0-9,.]*)"],
        "total": [r"\b(?:grand\s*total|total\s*due|amount\s*due|total)\b\s*[:#-]?\s*([$€£]?[0-9][0-9,.]*)"],
        "currency": [r"\b(USD|EUR|GBP|BDT|INR|JPY|CAD|AUD)\b"],
    }
    fields = {name: regex_field(chunk, pats) for name, pats in patterns.items()}
    # Handle only explicit pipe-delimited tabular rows in the demo fallback.
    items = []
    for line in chunk.splitlines():
        if "|" in line:
            cells = [cell.strip() for cell in line.split("|")]
        elif re.search(r"\s{2,}", line.strip()):
            # A conservative heuristic for whitespace-aligned invoice tables.
            cells = [cell.strip() for cell in re.split(r"\s{2,}", line.strip())]
        else:
            continue
        header_text = " ".join(cells).casefold()
        if len(cells) >= 4 and not any(word in header_text for word in ("description", "quantity", "unit price", "amount")):
            quantity, quantity_error = parse_decimal(cells[1])
            amount, amount_error = parse_decimal(cells[3])
            unit_price, price_error = parse_decimal(cells[2])
            if cells[0] and quantity is not None and amount is not None and unit_price is not None:
                items.append({
                    "description": {"value": cells[0], "evidence_quote": line.strip()},
                    "quantity": {"value": cells[1], "evidence_quote": line.strip()},
                    "unit_price": {"value": cells[2], "evidence_quote": line.strip()},
                    "amount": {"value": cells[3], "evidence_quote": line.strip()},
                })
    return {"fields": fields, "line_items": items}


def evidence_ok(value: Any, quote: Any, chunk: str) -> bool:
    if value is None or quote is None:
        return False
    value_n = normalize(value)
    quote_n = normalize(quote)
    chunk_n = normalize(chunk)
    return bool(value_n and quote_n and quote_n in chunk_n and value_n in quote_n)


def field_candidates(raw: dict[str, Any], source_chunk: str, locator: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field_name in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"):
        draft = (raw.get("fields") or {}).get(field_name) or {}
        value, quote = draft.get("value"), draft.get("evidence_quote")
        verified = evidence_ok(value, quote, source_chunk)
        result[field_name] = {
            "value": str(value).strip() if verified else None,
            "status": "evidence_verified" if verified else "missing_or_unverified",
            "evidence": [{"quote": quote, "locator": locator}] if verified else [],
        }
    return result


def merge_extractions(chunk_results: list[dict[str, Any]]) -> tuple[dict[str, Any], str, list[str]]:
    field_names = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
    candidates: dict[str, list[dict[str, Any]]] = {name: [] for name in field_names}
    line_items: list[dict[str, Any]] = []
    backends = set()
    errors: list[str] = []
    for item in chunk_results:
        backend = item["backend"]
        backends.add(backend)
        if item.get("error"):
            errors.append(item["error"])
            continue
        raw, chunk_text, locator = item["raw"], item["text"], item["locator"]
        fields = field_candidates(raw, chunk_text, locator)
        for name in field_names:
            if fields[name]["value"] is not None:
                candidates[name].append(fields[name])
        for draft in raw.get("line_items") or []:
            cleaned = {}
            for part in ("description", "quantity", "unit_price", "amount"):
                value_obj = draft.get(part) or {}
                value, quote = value_obj.get("value"), value_obj.get("evidence_quote")
                verified = evidence_ok(value, quote, chunk_text)
                cleaned[part] = str(value).strip() if verified else None
                cleaned.setdefault("evidence", {})[part] = {"quote": quote, "locator": locator} if verified else None
            if cleaned.get("description") or cleaned.get("amount"):
                line_items.append(cleaned)
    fields_out = {}
    conflicts = []
    for name, values in candidates.items():
        unique: dict[str, dict[str, Any]] = {}
        for candidate in values:
            unique.setdefault(normalize(candidate["value"]), candidate)
        if len(unique) == 1:
            fields_out[name] = next(iter(unique.values()))
        elif len(unique) > 1:
            fields_out[name] = {"value": None, "status": "conflicting_evidence", "evidence": [ev for c in values for ev in c["evidence"]]}
            conflicts.append(name)
        else:
            fields_out[name] = {"value": None, "status": "missing_or_unverified", "evidence": []}
    backend = "gemini_structured_output" if backends == {"gemini"} else ("regex_baseline_demo" if backends <= {"regex"} else "mixed")
    return {"fields": fields_out, "line_items": line_items, "conflicts": conflicts}, backend, errors


def parse_decimal(value: Any) -> tuple[Decimal | None, str | None]:
    if value is None:
        return None, "missing"
    text = str(value).strip().replace("−", "-")
    if not text:
        return None, "missing"
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = re.sub(r"(?i)\b(?:USD|EUR|GBP|BDT|INR|JPY|CAD|AUD)\b", "", text)
    text = re.sub(r"[$€£¥৳\s]", "", text)
    if not text or not re.fullmatch(r"[+-]?[0-9][0-9.,]*", text):
        return None, "not_numeric"
    if "," in text and "." in text:
        decimal_sep = "." if text.rfind(".") > text.rfind(",") else ","
        group_sep = "," if decimal_sep == "." else "."
        integer, fraction = text.rsplit(decimal_sep, 1)
        if len(fraction) not in (1, 2):
            return None, "ambiguous_or_invalid_fraction"
        if not re.fullmatch(r"[+-]?\d{1,3}(?:" + re.escape(group_sep) + r"\d{3})*", integer):
            return None, "invalid_grouping"
        normalized = integer.replace(group_sep, "") + "." + fraction
    elif "," in text or "." in text:
        sep = "," if "," in text else "."
        left, right = text.rsplit(sep, 1)
        if len(right) == 3:
            return None, "ambiguous_single_separator_three_digits"
        if len(right) in (1, 2):
            if sep in left:
                return None, "ambiguous_grouping"
            normalized = left + "." + right
        else:
            return None, "invalid_fraction"
    else:
        normalized = text
    try:
        amount = Decimal(normalized)
        if negative:
            amount = -amount
        return amount, None
    except InvalidOperation:
        return None, "invalid_decimal"


def parse_date(value: Any) -> tuple[str | None, str | None]:
    if value is None or not str(value).strip():
        return None, "missing"
    raw = str(value).strip()
    try:
        return date.fromisoformat(raw[:10]).isoformat(), None
    except ValueError:
        pass
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat(), None
        except ValueError:
            continue
    match = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", raw)
    if match:
        a, b, year = map(int, match.groups())
        if a <= 12 and b <= 12:
            return None, "ambiguous_date_order"
        day, month = (a, b) if a > 12 else (b, a)
        try:
            return date(year, month, day).isoformat(), None
        except ValueError:
            return None, "invalid_date"
    return None, "unrecognized_date_format"


def validate_invoice(extraction: dict[str, Any], extraction_backend: str, extraction_errors: list[str]) -> dict[str, Any]:
    fields = extraction.get("fields") or {}
    line_items = extraction.get("line_items") or []
    issues: list[dict[str, str]] = []

    def add(code: str, severity: str, message: str) -> None:
        issues.append({"code": code, "severity": severity, "message": message})

    required = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
    for name in required:
        entry = fields.get(name) or {}
        if not entry.get("value") or entry.get("status") != "evidence_verified":
            add("missing_required_field", "high", f"{name} is missing or lacks verified source evidence.")
    if extraction_backend != "gemini_structured_output":
        add("non_ai_baseline_used", "warning", "The offline regex baseline was used; review before production use.")
    if extraction_errors:
        add("extraction_error", "high", "One or more extraction chunks failed.")
    if extraction.get("conflicts"):
        add("conflicting_evidence", "high", "Multiple different values were found for: " + ", ".join(extraction["conflicts"]) + ".")

    parsed: dict[str, Decimal] = {}
    for name in ("subtotal", "tax", "total"):
        entry = fields.get(name) or {}
        number, error = parse_decimal(entry.get("value"))
        if number is not None:
            parsed[name] = number
        elif entry.get("value"):
            add("invalid_or_ambiguous_numeric_value", "high", f"{name} cannot be safely parsed ({error}).")
    date_value, date_error = parse_date((fields.get("invoice_date") or {}).get("value"))
    if (fields.get("invoice_date") or {}).get("value") and date_error:
        add("invalid_or_ambiguous_date", "high", f"Invoice date cannot be safely parsed ({date_error}).")

    if not line_items:
        add("missing_line_items", "high", "No evidence-verified line items were extracted.")
    amounts: list[Decimal] = []
    for index, item in enumerate(line_items, start=1):
        if not item.get("description"):
            add("line_item_missing_description", "high", f"Line item {index} has no evidence-verified description.")
        if not item.get("amount"):
            add("line_item_missing_amount", "high", f"Line item {index} has no evidence-verified amount.")
            continue
        amount, error = parse_decimal(item.get("amount"))
        if amount is None:
            add("line_item_invalid_amount", "high", f"Line item {index} amount is not parseable ({error}).")
        else:
            amounts.append(amount)
        quantity, quantity_error = parse_decimal(item.get("quantity"))
        unit_price, price_error = parse_decimal(item.get("unit_price"))
        if quantity is not None and unit_price is not None and amount is not None:
            if abs(quantity * unit_price - amount) > Decimal("0.01"):
                add("line_item_extension_mismatch", "high", f"Line item {index}: quantity × unit price does not equal amount.")

    if all(key in parsed for key in ("subtotal", "tax", "total")):
        if abs(parsed["subtotal"] + parsed["tax"] - parsed["total"]) > Decimal("0.01"):
            add("subtotal_tax_total_mismatch", "high", "Subtotal + tax does not equal invoice total within 0.01.")
    if line_items and len(amounts) == len(line_items) and "subtotal" in parsed:
        if abs(sum(amounts, Decimal("0")) - parsed["subtotal"]) > Decimal("0.01"):
            add("line_items_subtotal_mismatch", "high", "Sum of line-item amounts does not equal subtotal within 0.01.")

    validation_status = "validated" if not issues else "manual_review"
    return {
        "validation_status": validation_status,
        "review_required": bool(issues),
        "issue_count": len(issues),
        "issues": issues,
        "parsed": {key: str(value) for key, value in parsed.items()},
        "invoice_date_iso": date_value,
    }


def process_document(path: Path) -> dict[str, Any]:
    units = ingest_file(path)
    nonempty_units = [unit for unit in units if clean_text(unit.get("text"))]
    chunks = build_chunks(nonempty_units)
    if not chunks:
        raise ValueError("No readable text was extracted. Check OCR installation, language data, or file quality.")
    chunk_results = []
    for chunk in chunks:
        if GEMINI_API_KEY:
            try:
                raw = gemini_extract(chunk["text"])
                chunk_results.append({**chunk, "raw": raw, "backend": "gemini", "error": None})
                continue
            except Exception as exc:
                # Do not silently represent a model failure as successful AI extraction.
                error = f"Gemini extraction failed: {type(exc).__name__}: {exc}"
                chunk_results.append({**chunk, "raw": {}, "backend": "regex", "error": error})
                continue
        raw = regex_extract(chunk["text"])
        chunk_results.append({**chunk, "raw": raw, "backend": "regex", "error": None})
    extraction, backend, errors = merge_extractions(chunk_results)
    # Include source-specific errors from failed Gemini calls.
    for result in chunk_results:
        if result.get("error"):
            errors.append(result["error"])
    validation = validate_invoice(extraction, backend, errors)
    return {
        "extraction": extraction,
        "backend": backend,
        "errors": errors,
        "validation": validation,
        "source_text": "\n\n".join(f"[{u['locator']}] {u['text']}" for u in nonempty_units),
        "units": [{"locator": u["locator"], "method": u["method"], "characters": len(u["text"])} for u in units],
    }


def record_to_dict(row: sqlite3.Row, include_text: bool = False) -> dict[str, Any]:
    record = {
        "id": row["id"],
        "filename": row["filename"],
        "extension": row["extension"],
        "sha256": row["sha256"],
        "created_at": row["created_at"],
        "extraction_backend": row["extraction_backend"],
        "extraction_status": row["extraction_status"],
        "validation_status": row["validation_status"],
        "extraction": json.loads(row["extracted_json"]),
        "validation": json.loads(row["validation_json"]),
        "review_decision": row["review_decision"],
        "review_note": row["review_note"],
        "reviewed_at": row["reviewed_at"],
        "job_status": row["job_status"] if "job_status" in row.keys() else "completed",
        "processing_error": row["processing_error"] if "processing_error" in row.keys() else None,
        "updated_at": row["updated_at"] if "updated_at" in row.keys() else row["created_at"],
    }
    if include_text:
        record["source_text"] = row["source_text"]
    return record


def mark_possible_duplicates() -> None:
    with db_connect() as conn:
        rows = conn.execute("SELECT * FROM documents").fetchall()
        groups: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for row in rows:
            extraction = json.loads(row["extracted_json"])
            fields = extraction.get("fields", {})
            supplier = normalize((fields.get("supplier_name") or {}).get("value"))
            invoice_no = normalize((fields.get("invoice_number") or {}).get("value"))
            if supplier and invoice_no:
                groups.setdefault((supplier, invoice_no), []).append(row)
        for group in groups.values():
            if len(group) > 1:
                for row in group:
                    validation = json.loads(row["validation_json"])
                    if not any(issue["code"] == "potential_duplicate_invoice" for issue in validation["issues"]):
                        validation["issues"].append({
                            "code": "potential_duplicate_invoice",
                            "severity": "high",
                            "message": "Another document has the same normalized supplier and invoice number.",
                        })
                        validation["issue_count"] = len(validation["issues"])
                        validation["validation_status"] = "manual_review"
                        validation["review_required"] = True
                        conn.execute(
                            "UPDATE documents SET validation_json=?, validation_status=? WHERE id=?",
                            (json.dumps(validation), "manual_review", row["id"]),
                        )


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": app.version,
        "gemini_configured": bool(GEMINI_API_KEY),
        "gemini_model": GEMINI_MODEL if GEMINI_API_KEY else None,
        "semantic_search_available": bool(GEMINI_API_KEY),
        "queue": "redis_celery",
        "api_key_required": bool(API_KEY),
        "supported_extensions": sorted(ALLOWED_EXTENSIONS),
    }


@app.get("/api/documents")
def list_documents() -> dict[str, Any]:
    with db_connect() as conn:
        rows = conn.execute("SELECT * FROM documents ORDER BY created_at DESC").fetchall()
    docs = [record_to_dict(row) for row in rows]
    return {
        "documents": docs,
        "summary": {
            "total": len(docs),
            "validated": sum(item["validation_status"] == "validated" for item in docs),
            "manual_review": sum(item["validation_status"] == "manual_review" for item in docs),
            "approved": sum(item["review_decision"] == "approved" for item in docs),
            "queued": sum(item.get("job_status") == "queued" for item in docs),
            "processing": sum(item.get("job_status") == "processing" for item in docs),
            "failed": sum(item.get("job_status") == "failed" for item in docs),
        },
    }


@app.get("/api/documents/{document_id}")
def get_document(document_id: str) -> dict[str, Any]:
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return record_to_dict(row, include_text=True)


@app.post("/api/documents")
async def upload_documents(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    """Persist uploads and enqueue OCR/AI work; never run expensive processing in the request."""
    if not files:
        raise HTTPException(status_code=400, detail="Select at least one file.")
    accepted, failures = [], []
    from .tasks import process_document_task
    for upload in files:
        filename = Path(upload.filename or "unnamed").name
        extension = Path(filename).suffix.lower()
        if extension not in ALLOWED_EXTENSIONS:
            failures.append({"filename": filename, "error": f"Unsupported file type: {extension or '(none)'}"})
            await upload.close()
            continue
        document_id = str(uuid.uuid4())
        safe_path = UPLOAD_DIR / f"{document_id}{extension}"
        try:
            content = await upload.read(MAX_UPLOAD_BYTES + 1)
            if len(content) > MAX_UPLOAD_BYTES:
                raise ValueError(f"File exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit.")
            if not content:
                raise ValueError("Empty files are not accepted.")
            safe_path.write_bytes(content)
            digest = sha256_file(safe_path)
            with db_connect() as conn:
                conn.execute(
                    """INSERT INTO documents (
                        id, filename, extension, sha256, created_at, extraction_backend,
                        extraction_status, validation_status, extracted_json, validation_json,
                        source_text, review_decision, review_note, reviewed_at, job_status,
                        file_path, processing_error, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'pending', 'queued', 'pending', ?, ?, '', NULL, NULL, NULL, 'queued', ?, NULL, ?)""",
                    (document_id, filename, extension, digest, utc_now(),
                     json.dumps({"fields": {}, "line_items": [], "conflicts": []}),
                     json.dumps({"validation_status": "pending", "review_required": True, "issue_count": 0, "issues": []}),
                     str(safe_path), utc_now()),
                )
                conn.execute("INSERT INTO document_events(document_id,event_type,message,created_at) VALUES(?,?,?,?)",
                             (document_id, "uploaded", "Source file stored and queued for processing.", utc_now()))
            try:
                process_document_task.apply_async(args=[document_id], task_id=document_id)
            except Exception as queue_exc:
                with db_connect() as conn:
                    conn.execute("UPDATE documents SET job_status='failed', extraction_status='failed', processing_error=?, updated_at=? WHERE id=?",
                                 (f"Queue unavailable: {type(queue_exc).__name__}: {queue_exc}", utc_now(), document_id))
            accepted.append({"id": document_id, "filename": filename, "job_status": "queued"})
        except Exception as exc:
            safe_path.unlink(missing_ok=True)
            failures.append({"filename": filename, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            await upload.close()
    return {"accepted": accepted, "failures": failures, "message": f"{len(accepted)} document(s) accepted; processing is asynchronous."}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    with db_connect() as conn:
        row = conn.execute("SELECT id,filename,job_status,extraction_status,processing_error,created_at,updated_at FROM documents WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return dict(row)


@app.post("/api/documents/{document_id}/retry")
def retry_document(document_id: str) -> dict[str, Any]:
    from .tasks import process_document_task
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        if not row["file_path"] or not Path(row["file_path"]).is_file():
            raise HTTPException(status_code=409, detail="Original source file is unavailable; retry cannot run.")
        conn.execute("UPDATE documents SET job_status='queued', extraction_status='queued', processing_error=NULL, updated_at=? WHERE id=?", (utc_now(), document_id))
        conn.execute("INSERT INTO document_events(document_id,event_type,message,created_at) VALUES(?,?,?,?)", (document_id,"retry_queued","Manual retry requested.",utc_now()))
    process_document_task.apply_async(args=[document_id], task_id=f"{document_id}-{uuid.uuid4().hex[:8]}")
    return {"document_id": document_id, "job_status": "queued"}


class CorrectionRequest(BaseModel):
    fields: dict[str, str | None] = Field(default_factory=dict)
    line_items: list[dict[str, str | None]] | None = None
    note: str = Field(min_length=3, max_length=2000)


@app.patch("/api/documents/{document_id}/corrections")
def correct_document(document_id: str, request: CorrectionRequest) -> dict[str, Any]:
    allowed = {"invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"}
    if (not request.fields and request.line_items is None) or set(request.fields) - allowed:
        raise HTTPException(status_code=422, detail=f"Provide header fields and/or line_items. Allowed fields: {', '.join(sorted(allowed))}")
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        extraction = json.loads(row["extracted_json"])
        before = {}
        fields = extraction.setdefault("fields", {})
        for key, value in request.fields.items():
            before[key] = (fields.get(key) or {}).get("value")
            fields[key] = {"value": value.strip() if isinstance(value, str) and value.strip() else None,
                           "status": "human_corrected", "evidence": [], "correction_note": request.note}
        if request.line_items is not None:
            before["line_items"] = extraction.get("line_items", [])
            normalized_items = []
            for item in request.line_items:
                normalized_items.append({name: ((item.get(name) or "").strip() or None)
                                         for name in ("description", "quantity", "unit_price", "amount")})
            extraction["line_items_correction_note"] = request.note
            extraction["line_items"] = normalized_items
        validation = validate_invoice(extraction, row["extraction_backend"], [])
        conn.execute("UPDATE documents SET extracted_json=?, validation_json=?, validation_status=?, updated_at=? WHERE id=?",
                     (json.dumps(extraction, ensure_ascii=False), json.dumps(validation, ensure_ascii=False), validation["validation_status"], utc_now(), document_id))
        conn.execute("INSERT INTO document_events(document_id,event_type,message,created_at) VALUES(?,?,?,?)",
                     (document_id,"manual_correction",json.dumps({"before":before,"after":{"fields":request.fields,"line_items":request.line_items},"note":request.note},ensure_ascii=False),utc_now()))
        updated = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
    return record_to_dict(updated)


@app.get("/api/documents/{document_id}/history")
def document_history(document_id: str) -> dict[str, Any]:
    with db_connect() as conn:
        exists = conn.execute("SELECT id FROM documents WHERE id=?", (document_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Document not found.")
        rows = conn.execute("SELECT event_type,message,created_at FROM document_events WHERE document_id=? ORDER BY id DESC", (document_id,)).fetchall()
    return {"document_id": document_id, "events": [dict(row) for row in rows]}


@app.get("/api/search")
def search_documents(q: str, mode: str = "keyword", limit: int = 30) -> dict[str, Any]:
    query = q.strip()
    if not query:
        raise HTTPException(status_code=422, detail="Search query cannot be empty.")
    limit = max(1, min(limit, 100))
    with db_connect() as conn:
        if mode == "keyword":
            like = f"%{query}%"
            rows = conn.execute("SELECT * FROM documents WHERE filename LIKE ? OR source_text LIKE ? OR extracted_json LIKE ? ORDER BY created_at DESC LIMIT ?", (like,like,like,limit)).fetchall()
            return {"mode": "keyword", "query": query, "results": [record_to_dict(row) for row in rows]}
        if mode != "semantic":
            raise HTTPException(status_code=400, detail="mode must be keyword or semantic.")
        if not GEMINI_API_KEY:
            raise HTTPException(status_code=503, detail="Semantic search requires GEMINI_API_KEY for embeddings. Keyword search remains available.")
        rows = conn.execute("SELECT d.*, e.embedding_json FROM documents d JOIN document_embeddings e ON e.document_id=d.id").fetchall()
    try:
        from google import genai
        client = genai.Client(api_key=GEMINI_API_KEY)
        response = client.models.embed_content(model=os.getenv("EMBEDDING_MODEL", "gemini-embedding-001"), contents=query)
        qvec = response.embeddings[0].values
        import math
        scored = []
        for row in rows:
            vec = json.loads(row["embedding_json"])
            dot = sum(a*b for a,b in zip(qvec,vec))
            norm_a = math.sqrt(sum(a*a for a in qvec)); norm_b = math.sqrt(sum(b*b for b in vec))
            score = dot/(norm_a*norm_b) if norm_a and norm_b else 0.0
            scored.append((score, record_to_dict(row)))
        scored.sort(key=lambda item:item[0], reverse=True)
        return {"mode":"semantic","query":query,"results":[{**doc,"similarity":round(score,5)} for score,doc in scored[:limit]]}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Semantic search failed: {type(exc).__name__}: {exc}")


@app.post("/api/documents/{document_id}/review")
def review_document(document_id: str, request: ReviewRequest) -> dict[str, Any]:
    with db_connect() as conn:
        existing = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        if existing["job_status"] != "completed":
            raise HTTPException(status_code=409, detail="Only completed documents can receive a review decision.")
        if request.decision == "approved":
            validation = json.loads(existing["validation_json"])
            high_issues = [issue for issue in validation.get("issues", []) if issue.get("severity") == "high"]
            if high_issues and not request.note.strip():
                raise HTTPException(status_code=409, detail="This document has high-severity validation issues. Add an explicit reviewer override note to approve it.")
        cursor = conn.execute(
            "UPDATE documents SET review_decision=?, review_note=?, reviewed_at=? WHERE id=?",
            (request.decision, request.note.strip(), utc_now(), document_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Document not found.")
        row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
    return record_to_dict(row)


@app.post("/api/cross-check")
def cross_check(request: CrossCheckRequest) -> dict[str, Any]:
    with db_connect() as conn:
        placeholders = ",".join("?" for _ in request.document_ids)
        rows = conn.execute(f"SELECT * FROM documents WHERE id IN ({placeholders})", request.document_ids).fetchall()
    if len(rows) != len(set(request.document_ids)):
        raise HTTPException(status_code=404, detail="One or more document IDs were not found.")
    docs = [record_to_dict(row) for row in rows]
    fields = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
    comparisons = []
    for field_name in fields:
        present = []
        for doc in docs:
            value = ((doc["extraction"].get("fields") or {}).get(field_name) or {}).get("value")
            if value is not None:
                present.append({"document_id": doc["id"], "filename": doc["filename"], "value": value})
        distinct = {normalize(item["value"]) for item in present}
        if len(present) > 1:
            comparisons.append({"field": field_name, "status": "match" if len(distinct) == 1 else "mismatch", "values": present})
        else:
            comparisons.append({"field": field_name, "status": "insufficient_evidence", "values": present})
    return {"document_ids": request.document_ids, "comparisons": comparisons, "overall_status": "mismatch" if any(item["status"] == "mismatch" for item in comparisons) else "review"}


@app.post("/api/import-notebook-jsonl")
async def import_notebook_jsonl(file: UploadFile = File(...)) -> dict[str, Any]:
    """Import invoice_extractions.jsonl produced by the Colab notebook for UI review.

    This imports extraction records only. Original source files and page-level text are not
    reconstructed; use the direct upload endpoint when source evidence is required.
    """
    if not (file.filename or "").lower().endswith((".jsonl", ".ndjson")):
        raise HTTPException(status_code=400, detail="Upload invoice_extractions.jsonl or .ndjson.")
    raw = await file.read(MAX_UPLOAD_BYTES)
    imported, failures = 0, []
    for line_number, line in enumerate(raw.decode("utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            filename = Path(record.get("source_file") or f"notebook_import_{line_number}").name
            extraction = {"fields": record.get("fields") or {}, "line_items": record.get("line_items") or [], "conflicts": record.get("conflicts") or []}
            backend = record.get("extraction_backend", "notebook_import")
            validation = validate_invoice(extraction, backend, record.get("extraction_errors") or [])
            if record.get("validation_status") == "manual_review":
                validation["validation_status"] = "manual_review"
                validation["review_required"] = True
            document_id = str(uuid.uuid4())
            with db_connect() as conn:
                conn.execute(
                    """INSERT INTO documents (
                        id, filename, extension, sha256, created_at, extraction_backend,
                        extraction_status, validation_status, extracted_json, validation_json,
                        source_text, review_decision, review_note, reviewed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', NULL, NULL, NULL)""",
                    (document_id, filename, Path(filename).suffix.lower(), record.get("file_id", "notebook-import"), utc_now(), backend,
                     record.get("extraction_status", "imported"), validation["validation_status"],
                     json.dumps(extraction, ensure_ascii=False), json.dumps(validation, ensure_ascii=False)),
                )
            imported += 1
        except Exception as exc:
            failures.append({"line": line_number, "error": f"{type(exc).__name__}: {exc}"})
    mark_possible_duplicates()
    return {"imported": imported, "failures": failures, "notice": "Original source evidence is not reconstructed by this import."}
