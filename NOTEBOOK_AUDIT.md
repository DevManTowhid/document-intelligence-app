# Review of `AI task 01v.pdf` (30-page Colab printout)

## Scope of this review

This is a print-to-PDF rendering of the Colab notebook, not the original `.ipynb`. I reviewed the visible code and printed outputs on all 30 pages. The PDF does not preserve Colab's underlying cell `execution_count` metadata or any runtime state not printed into the document, so this review can verify displayed outputs, not prove that every hidden/unprinted cell was executed in the final runtime.

## Cell-by-cell findings

| Notebook cell / section | What the visible code does | Recorded output / result | Assessment |
|---|---|---|---|
| Cell 1 (p.1) | Installs Tesseract, OCR language data, PyMuPDF, spreadsheet and Gemini libraries | The package command shows an Ubuntu repository warning. Later output confirms Tesseract 5.3.4 and English OCR are available. | Warning appears non-fatal; dependency verification succeeded. |
| Cell 2 (pp.1–2) | Mounts Drive and sets `INPUT_DIR` and `OUTPUT_ROOT` | Drive was already mounted. `INPUT_DIR` resolves to `.../Document_Intelligence_Input_Samples/pdf`. | Path is too narrow for the full mixed-format assignment. It does not point to the corpus root. |
| Additional Drive/listing cells (p.2) | Calls `drive.mount()` again and lists the input directory | The listing contains PDF fixtures. | Redundant mount is unnecessary; listing confirms the selected folder is PDF-only. |
| Cell 3 (pp.2–13) | Defines file validation, PDF/OCR, image, XLSX/XLS/CSV readers, provenance, manifests and batch processing | Tesseract 5.3.4 and OCR language `eng` are printed. No visible traceback in the setup output. | Core implementation is broad, but the actual batch output below does not test all its format handlers. |
| Cell 4 (pp.13–14) | Generates four synthetic invoice PDFs and writes labelled ground truth | Output says four synthetic invoices were generated. | Generation is reported, but the later evaluation finds none of the four. Verify they are in the same effective input root processed by Cell 5. |
| Cell 5 (p.14) | Runs Task 1 batch ingestion | 8 files discovered; 7 processed; 1 failed; 9 units emitted; 0 unit errors. The failed file is `08_corrupted.pdf`, with zero units. | PDF subset processing succeeded. The intentionally corrupt PDF failure is expected if the error is logged and the batch continues. |
| Cell 6 (pp.14–15) | Reads summary and prints a sample of `document_units.jsonl` | Prints file/unit counts and selected records. | Useful spot-check, but it prints only a few records rather than checking every input and every output unit. |
| Cell 8 (pp.15–17) | Configures structured invoice schema and Gemini client | Output explicitly says `GEMINI_API_KEY not found`, selects `regex_baseline_demo`, and reports Gemini model not configured. | Gemini/AI extraction was not exercised in this run. |
| Cell 9 (pp.17–21) | Builds evidence-aware chunks, calls the selected extractor, rejects unsupported values and merges candidates | Code is present; the visible implementation's regex fallback is deliberately restricted to pipe-separated line-item rows. | The fallback will miss many normal whitespace-aligned invoice tables. Evidence checks are useful, but they do not prove OCR read the original page correctly. |
| Cell 10 (p.21) | Runs Task 2 extraction | 7 documents seen; 1 extraction error; 0 line items extracted. All listed documents show zero line items. | Critical functional gap. `ok` means the extraction function completed, not that the invoice was extracted correctly. |
| Cell 11 (pp.21–26) | Defines strict date/money parsing, required fields, arithmetic checks, line-item checks and duplicate rules | No separate success metric is printed for function definitions. | Strong deterministic validation design. It cannot compensate for missing or incorrect extracted fields. |
| Cell 12 (pp.27–28) | Runs Task 3 validation and writes the manual-review queue | 7 documents validated by the rules; 0 without issues; 7 in manual review. Issue counts include 7 missing line-item cases, 7 offline-baseline warnings, 2 missing required-field findings, 2 potential duplicate flags and 1 subtotal/tax/total mismatch. | Rules ran and flagged the expected categories. All records remain held, which is appropriate given incomplete extraction. |
| Cell 13 (pp.26–27) | Compares extracted JSONL records against the four synthetic ground-truth invoices | 4 expected; 0 evaluated; all accuracy metrics are `null`. | Evaluation did not measure accuracy. This is not 0% accuracy. The synthetic documents were not found by the evaluator, or their filenames/records did not match. The printout does not establish which mismatch caused it. |
| Cell 14 (pp.28–29) | Runs deterministic self-tests | 7 `PASS` messages: strict monetary/date parsing; balanced invoice; subtotal/tax mismatch; line-item extension/subtotal mismatch; ambiguous numeric rejection; unsupported evidence rejection; duplicate pair flagging. | Positive test evidence for the rule functions on controlled fixtures; not evidence of real-world extraction accuracy. |

## Main findings

### 1. Task 1 ran on the PDF subset, not the full corpus

The configured input path is the `pdf` subfolder (page 1). Although code exists for images/TIFF and spreadsheets, the displayed batch lists eight PDF files. Therefore, the output does not demonstrate that the other formats were processed.

### 2. Task 2 is the main blocker

The API key was absent, so the run used the offline regex baseline (pages 16–17). The extraction output reports zero line items across seven documents (page 21). Several records may show `ok`, but the core invoice content is not complete enough for approval.

### 3. Task 3 is behaving conservatively

All seven documents were sent to manual review (page 27). The validator does not repair totals or guess missing values. Keep that policy. Re-run validation after extraction works and measure the review rate again.

### 4. Synthetic evaluation must be repaired before reporting metrics

Cell 13 expected four labelled documents but evaluated zero (page 27). Check exact source filenames in `document_units.jsonl` and `invoice_extractions.jsonl` against `synthetic_invoice_ground_truth.json`. Also ensure generation and ingestion use the same clean input root and the same run directory. Do not publish the resulting `null` metrics as an accuracy score.

## Corrected rerun procedure

1. Restart the Colab runtime.
2. Set `INPUT_DIR` to the corpus root containing the `pdf/`, `images/`, and `spreadsheets/` folders. Keep `OUTPUT_ROOT` outside that recursive input root, or explicitly exclude generated outputs.
3. Run every cell from the top in order. Do not rerun the Drive mount/path setup after generating samples or after starting the batch.
4. Confirm the manifest has representative PDF, image/TIFF, XLSX, XLS, and CSV records, plus the deliberately corrupted fixtures.
5. Confirm all four synthetic filenames are present in both the Task 1 manifest and Task 2 JSONL output. The evaluator should report `documents_evaluated == documents_expected` before any accuracy metric is interpreted.
6. Configure the Gemini key via Colab Secrets before the Task 2 configuration cell. Confirm the backend prints `gemini_structured_output`; never present regex fallback output as the AI extraction result.
7. Inspect a digital PDF, scanned PDF, mixed PDF, image, XLSX, XLS and CSV extraction individually. For invoices, require evidence for each header field and line item (description, quantity, unit price and amount).
8. Re-run Task 3 and inspect why records remain in manual review. Keep manual review for uncertain, conflicting or inconsistent records.
9. Evaluate on a separately labelled representative real-world test set after the synthetic smoke test passes.

## What is already good

- Page-level PDF units and source locators support traceability.
- Corrupt inputs are recorded as failures without terminating the whole batch.
- Missing or unsupported values are intended to remain null rather than being guessed.
- Financial calculations use `Decimal`, and validation reports discrepancies instead of rewriting amounts.
- Duplicate candidates are routed for review rather than automatically deleted.
- The seven deterministic self-tests cover a useful initial set of validation rules.

## Important scope assumption

The notebook states that one source file represents one invoice. A long PDF may be chunked for model context, but that is not the same as detecting and splitting multiple invoices embedded in one PDF. That boundary-detection capability remains unimplemented in the notebook shown here.
