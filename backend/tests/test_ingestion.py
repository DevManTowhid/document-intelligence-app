import sys
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.main import ingest_file


def test_csv_parser(tmp_path):
    path = tmp_path / "invoice.csv"
    path.write_text("Item,Qty,Amount\nPaper,2,100.00\n", encoding="utf-8")
    units = ingest_file(path)
    assert units[0]["method"] == "csv_reader"
    assert "Paper" in units[0]["text"]


def test_xlsx_parser_all_sheets(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "invoice.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Invoice"
    sheet.append(["Invoice No", "INV-001"])
    second = workbook.create_sheet("Items")
    second.append(["Description", "Qty"])
    second.append(["Paper", 2])
    workbook.save(path)
    units = ingest_file(path)
    assert len(units) == 2
    assert any("INV-001" in unit["text"] for unit in units)
    assert any("Paper" in unit["text"] for unit in units)


def test_digital_pdf_text(tmp_path):
    fitz = pytest.importorskip("fitz")
    path = tmp_path / "invoice.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Invoice Number: INV-TEST-2026\nTotal: 125.00")
    doc.save(path)
    doc.close()
    units = ingest_file(path)
    assert len(units) == 1
    assert "INV-TEST-2026" in units[0]["text"]
    assert units[0]["method"] == "native_text"


def test_corrupted_pdf_fails_without_crashing_other_jobs(tmp_path):
    path = tmp_path / "corrupted.pdf"
    path.write_bytes(b"not a pdf")
    with pytest.raises(Exception):
        ingest_file(path)


def test_image_ocr(tmp_path):
    import shutil
    if not shutil.which("tesseract"):
        pytest.skip("Tesseract executable is not installed")
    from PIL import Image, ImageDraw, ImageFont
    path = tmp_path / "invoice.png"
    image = Image.new("RGB", (1600, 420), "white")
    draw = ImageDraw.Draw(image)
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    font = ImageFont.truetype(font_path, 64) if Path(font_path).exists() else ImageFont.load_default()
    draw.text((60, 90), "INVOICE NUMBER: OCR-2026-001", fill="black", font=font)
    image.save(path)
    units = ingest_file(path)
    assert "OCR-2026-001" in units[0]["text"]
    assert units[0]["method"] == "tesseract_ocr"
