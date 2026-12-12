import os
import shutil

import pymupdf
import pytest

from pdfstudio.core import convert, jobs
from pdfstudio.core.ops import OpError

noop = lambda f, t="": None
needs_office = pytest.mark.skipif(not convert._find_soffice(), reason="LibreOffice yok")
needs_tess = pytest.mark.skipif(not convert.find_tessdata() or "tur" not in convert.ocr_languages(), reason="Tesseract tur yok")


def table_pdf(path):
    d = pymupdf.open()
    pg = d.new_page(width=400, height=300)
    rows = [["Ürün", "Adet", "Fiyat"], ["Mikrofon", "12", "199.5"], ["Hoparlör", "3", "50"]]
    x0, y0, cw, rh = 40, 40, 100, 24
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            rect = pymupdf.Rect(x0 + c * cw, y0 + r * rh, x0 + (c + 1) * cw, y0 + (r + 1) * rh)
            pg.draw_rect(rect, color=(0, 0, 0), width=0.8)
            pg.insert_text((rect.x0 + 4, rect.y1 - 7), v, fontsize=11, fontname="helv") if v.isascii() else \
                pg.insert_text((rect.x0 + 4, rect.y1 - 7), v.replace("ü", "u").replace("ö", "o"), fontsize=11)
    d.save(path)
    return pymupdf.open(path)


@needs_office
def test_office_to_pdf(tmp_path):
    import docx
    import openpyxl
    d = docx.Document()
    d.add_paragraph("Merhaba dünya, bu bir deneme belgesidir.")
    d.save(str(tmp_path / "a.docx"))
    r = convert.job_office2pdf(None, {"src": str(tmp_path / "a.docx"), "out": str(tmp_path / "a.pdf")}, noop)
    assert "Merhaba" in pymupdf.open(r["files"][0])[0].get_text()
    wb = openpyxl.Workbook()
    wb.active.append(["x", 1, 2])
    wb.save(str(tmp_path / "b.xlsx"))
    r = convert.job_office2pdf(None, {"src": str(tmp_path / "b.xlsx"), "out": str(tmp_path / "b.pdf")}, noop)
    assert pymupdf.open(r["files"][0]).page_count >= 1
    with pytest.raises(OpError):
        convert.job_office2pdf(None, {"src": str(tmp_path / "x.zip"), "out": str(tmp_path / "x.pdf")}, noop)
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]


def test_pdf_to_docx_text_images(tmp_path):
    d = table_pdf(str(tmp_path / "t.pdf"))
    r = convert.job_pdf2docx(d, {"out": str(tmp_path / "o.docx")}, noop)
    import docx
    assert "Mikrofon" in "\n".join(c.text for t in docx.Document(r["files"][0]).tables for row in t.rows for c in row.cells) \
        or "Mikrofon" in "\n".join(p.text for p in docx.Document(r["files"][0]).paragraphs)
    r = convert.job_pdf2text(d, {"out": str(tmp_path / "o.txt")}, noop)
    assert "Mikrofon" in open(r["files"][0], encoding="utf-8").read()
    r = convert.job_pdf2images(d, {"outdir": str(tmp_path / "img"), "format": "jpg", "dpi": 72, "stem": "p"}, noop)
    assert len(r["files"]) == 1 and r["files"][0].endswith(".jpg")
    with pytest.raises(OpError):
        convert.job_pdf2images(d, {"outdir": str(tmp_path), "format": "bmp"}, noop)


def test_pdf_to_xlsx_tables(tmp_path):
    import openpyxl
    d = table_pdf(str(tmp_path / "t.pdf"))
    r = convert.job_pdf2xlsx(d, {"out": str(tmp_path / "o.xlsx")}, noop)
    ws = openpyxl.load_workbook(r["files"][0]).worksheets[0]
    vals = [[c.value for c in row] for row in ws.iter_rows()]
    assert vals[1][1] == 12 and vals[1][2] == 199.5 and vals[2][0].startswith("Hopar")


@needs_tess
def test_ocr_makes_scanned_pdf_searchable(tmp_path):
    src = pymupdf.open()
    pg = src.new_page(width=400, height=200)
    pg.insert_text((30, 80), "Konferans sistemi", fontsize=28, fontname="helv")
    pix = pg.get_pixmap(dpi=200)
    scan = pymupdf.open()
    sp = scan.new_page(width=400, height=200)
    sp.insert_image(sp.rect, pixmap=pix)
    assert not sp.get_text().strip()
    out = str(tmp_path / "ocr.pdf")
    r = convert.job_ocr(scan, {"out": out, "lang": "tur+eng"}, noop)
    t = pymupdf.open(out)
    assert "Konferans" in t[0].get_text() and t[0].search_for("sistemi")
    assert len(t[0].get_images()) == 1                      # gorunum ayni: goruntu korundu
    r2 = convert.job_ocr(t, {"out": str(tmp_path / "ocr2.pdf")}, noop)     # zaten metinli: atlanir
    assert "zaten metin" in r2["text"]
    with pytest.raises(OpError):
        convert.job_ocr(scan, {"out": out, "lang": "xyz"}, noop)
