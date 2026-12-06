# Evaluation report — fill with measured results

## Environment

- Commit/hash:
- Date:
- CPU/RAM/GPU:
- OS / Python / Node versions:
- OCR engine and language:
- Extraction model + version:
- Embedding model + version (if used):
- Dataset identifier/version:
- Dataset split policy:

## Dataset composition

| Format | Documents | Pages / sheets | Successful | Failed |
|---|---:|---:|---:|---:|
| PDF (digital) | | | | |
| PDF (scanned) | | | | |
| JPG / PNG | | | | |
| TIFF | | | | |
| XLSX | | | | |
| XLS | | | | |
| CSV | | | | |
| **Total** | | | | |

## Extraction quality

| Field | Labeled non-null values | Correct | Accuracy |
|---|---:|---:|---:|
| Invoice number | | | |
| Invoice date | | | |
| Supplier | | | |
| Customer | | | |
| Subtotal | | | |
| Tax | | | |
| Total | | | |
| Currency | | | |
| **Micro average** | | | |

Define normalization rules before scoring (e.g. currency symbol/code equivalence, date ISO normalization, decimal precision). Report null/missing detection separately from exact value accuracy.

## Line items and validation

- Labeled line-item rows:
- Exact matched rows:
- Precision:
- Recall:
- F1:
- Known validation errors:
- Correctly detected validation errors:
- Validation precision / recall:
- Duplicate pairs correctly flagged:

## Performance and reliability

| Metric | Measured result |
|---|---:|
| Documents submitted | |
| Documents processed successfully | |
| Failed documents | |
| Success rate | |
| Failure rate | |
| Average processing time | |
| p50 processing time | |
| p95 processing time | |
| Average OCR time/document | |
| Average LLM time/document | |
| Max resident memory | |

Formulas: success rate = successful / submitted × 100; failure rate = failed / submitted × 100. Processing time must state whether queue wait is included. Accuracy must be computed against a held-out labeled dataset; do not treat `null`/unevaluated metrics as 0%.

## Error analysis

List the most frequent failure classes, examples (redacted), and planned fixes. Distinguish OCR errors, layout/segmentation errors, extraction errors, evidence-rejection errors, validation false positives and infrastructure failures.

## Limitations

State the tested document count, file-type coverage, model/fallback mode, and unsupported cases. Do not generalize results beyond the measured dataset.
