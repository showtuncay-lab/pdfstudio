"""Bicim donusumleri: Office -> PDF, PDF -> Word/Excel/metin/resim, OCR. Qt'siz.

Is imzasi jobs.py ile ayni: fonksiyon(doc, params, progress) -> {"files": [...], "text": ...}.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

import pymupdf

from .jobs import _commit, _tmp_beside, unique_path
from .ops import FONTS, OpError
from .ranges import parse_ranges

OFFICE_EXT = {".doc": "word", ".docx": "word", ".rtf": "word", ".odt": "word", ".txt": "word",
              ".xls": "excel", ".xlsx": "excel", ".xlsm": "excel", ".ods": "excel", ".csv": "excel",
              ".ppt": "ppt", ".pptx": "ppt", ".odp": "ppt"}


# ------------------------------------------------------------------ Office -> PDF
def _find_soffice() -> str | None:
    for n in ("soffice", "libreoffice"):
        p = shutil.which(n)
        if p:
            return p
    for p in (r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
              "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if os.path.exists(p):
            return p
    return None


def _com_convert(src: str, out: str, kind: str):
    """Windows: Microsoft Office'i COM ile kullan (en sadik sonuc). pywin32 yoksa/hata olursa ImportError/Exception."""
    import pythoncom                      # type: ignore  # noqa
    import win32com.client                # type: ignore  # noqa
    pythoncom.CoInitialize()
    src, out = os.path.abspath(src), os.path.abspath(out)
    try:
        if kind == "word":
            app = win32com.client.DispatchEx("Word.Application")
            app.Visible = False
            app.DisplayAlerts = 0
            try:
                d = app.Documents.Open(src, ReadOnly=True, AddToRecentFiles=False)
                d.ExportAsFixedFormat(out, 17, OpenAfterExport=False, OptimizeFor=0)   # wdExportFormatPDF
                d.Close(False)
            finally:
                app.Quit()
        elif kind == "excel":
            app = win32com.client.DispatchEx("Excel.Application")
            app.Visible = False
            app.DisplayAlerts = False
            try:
                wb = app.Workbooks.Open(src, ReadOnly=True)
                wb.ExportAsFixedFormat(0, out)                                          # xlTypePDF
                wb.Close(False)
            finally:
                app.Quit()
        else:
            app = win32com.client.DispatchEx("PowerPoint.Application")
            try:
                pr = app.Presentations.Open(src, True, False, False)
                pr.SaveAs(out, 32)                                                      # ppSaveAsPDF
                pr.Close()
            finally:
                app.Quit()
    finally:
        pythoncom.CoUninitialize()


def _soffice_convert(src: str, out: str):
    exe = _find_soffice()
    if not exe:
        raise OpError("Word/Excel/PowerPoint dosyasını PDF'e çevirmek için Microsoft Office (Windows) veya "
                      "LibreOffice kurulu olmalı; ikisi de bulunamadı.")
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as profile:
        cmd = [exe, f"-env:UserInstallation=file://{profile.replace(os.sep, '/')}" if os.name != "nt"
               else "-env:UserInstallation=file:///" + profile.replace(os.sep, "/"),
               "--headless", "--norestore", "--convert-to", "pdf", "--outdir", td, src]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            raise OpError("LibreOffice 5 dakikada yanıt vermedi; dönüştürme iptal edildi.") from None
        produced = os.path.join(td, os.path.splitext(os.path.basename(src))[0] + ".pdf")
        if not os.path.exists(produced):
            raise OpError(f"Dönüştürülemedi: {(r.stderr or r.stdout).strip()[:300]}")
        shutil.move(produced, out)


def job_office2pdf(doc, p, progress):
    src = p["src"]
    ext = os.path.splitext(src)[1].lower()
    kind = OFFICE_EXT.get(ext)
    if kind is None:
        raise OpError(f"Desteklenmeyen dosya türü: {ext or '(uzantısız)'}")
    if not os.path.exists(src):
        raise OpError(f"Dosya bulunamadı: {src}")
    out = p["out"]
    tmp = _tmp_beside(out)
    os.remove(tmp)
    tmp += ".pdf"
    used = "LibreOffice"
    try:
        progress(0.1, "Belge dönüştürülüyor…")
        done = False
        if sys.platform == "win32" and p.get("prefer", "office") == "office" and ext != ".csv":
            try:
                _com_convert(src, tmp, kind)
                done = os.path.exists(tmp)
                used = "Microsoft Office"
            except Exception:
                done = False                          # Office yok / hata -> LibreOffice'e dus
        if not done:
            _soffice_convert(src, tmp)
        pdf = pymupdf.open(tmp)
        n = pdf.page_count
        pdf.close()
        if n == 0:
            raise OpError("Dönüştürme sonucu boş çıktı.")
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    _commit(tmp, out)
    return {"files": [out], "text": f"{used} ile PDF'e çevrildi ({n} sayfa):\n{out}"}


# ------------------------------------------------------------------ PDF -> Word / Excel / metin / resim
def _pages(doc, p):
    return parse_ranges(p["ranges"], doc.page_count) if p.get("ranges") else list(range(doc.page_count))


def _work_copy(doc, out) -> str:
    tmp = _tmp_beside(out)
    doc.save(tmp, garbage=1, deflate=True)
    return tmp


def job_pdf2docx(doc, p, progress):
    try:
        import warnings
        warnings.filterwarnings("ignore")
        from pdf2docx import Converter
    except ImportError:
        raise OpError("PDF→Word için 'pdf2docx' paketi gerekli: pip install pdf2docx") from None
    pages = _pages(doc, p)
    out = p["out"]
    work = _work_copy(doc, out)
    out_tmp = _tmp_beside(out)
    try:
        progress(0.1, "Sayfalar Word'e çevriliyor…")
        cv = Converter(work)
        try:
            cv.convert(out_tmp, pages=pages)
        finally:
            cv.close()
    except Exception as e:
        if os.path.exists(out_tmp):
            os.remove(out_tmp)
        raise OpError(f"Word'e çevrilemedi: {e}") from e
    finally:
        os.remove(work)
    _commit(out_tmp, out)
    return {"files": [out], "text": f"{len(pages)} sayfa Word'e çevrildi:\n{out}\n\n"
            "Not: Taranmış (görsel) sayfalar düzenlenebilir metne dönmez; önce OCR uygulayın."}


def job_pdf2xlsx(doc, p, progress):
    try:
        import openpyxl
    except ImportError:
        raise OpError("PDF→Excel için 'openpyxl' paketi gerekli: pip install openpyxl") from None
    pages = _pages(doc, p)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    n_tables = 0
    for k, q in enumerate(pages):
        progress(k / len(pages), f"Sayfa {q + 1}/{doc.page_count} tablolar aranıyor")
        page = doc[q]
        try:
            tabs = page.find_tables()
        except Exception:
            tabs = None
        found = list(tabs.tables) if tabs else []
        for ti, t in enumerate(found):
            rows = t.extract()
            if not rows or all(not any(c for c in r) for r in rows):
                continue
            n_tables += 1
            ws = wb.create_sheet(f"S{q + 1}-T{ti + 1}"[:31])
            for r in rows:
                ws.append([_cell(c) for c in r])
            for col in ws.columns:
                width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
                ws.column_dimensions[col[0].column_letter].width = min(60, max(8, width + 2))
    if n_tables == 0:
        # tablo yok: satir satir metin
        ws = wb.create_sheet("Metin")
        for q in pages:
            for line in doc[q].get_text("text").splitlines():
                if line.strip():
                    ws.append([q + 1, line])
        if ws.max_row <= 1 and ws.cell(1, 1).value is None:
            raise OpError("Sayfalarda tablo veya metin bulunamadı (taranmış belge olabilir; önce OCR uygulayın).")
    out = p["out"]
    tmp = _tmp_beside(out)
    wb.save(tmp)
    _commit(tmp, out)
    msg = f"{n_tables} tablo Excel'e aktarıldı:\n{out}" if n_tables else f"Tablo bulunamadı; metin satırları aktarıldı:\n{out}"
    return {"files": [out], "text": msg}


def _cell(v):
    """Hucre degeri: duz sayilar sayi olur (bas sifirli kodlar ve karisik metinler metin kalir)."""
    if v is None:
        return None
    s = str(v).replace("\n", " ").strip()
    if s.isdigit() and not (len(s) > 1 and s.startswith("0")) and len(s) < 16:
        return int(s)
    try:
        if s.count(".") == 1 and s.replace(".", "").isdigit() and not s.startswith("0") or (
                s.count(".") == 1 and s.startswith("0.") and s.replace(".", "").isdigit()):
            return float(s)
    except ValueError:
        pass
    return s


def job_pdf2text(doc, p, progress):
    pages = _pages(doc, p)
    out = p["out"]
    tmp = _tmp_beside(out)
    chars = 0
    with open(tmp, "w", encoding="utf-8") as f:
        for k, q in enumerate(pages):
            t = doc[q].get_text("text", sort=True)
            chars += len(t.strip())
            f.write(f"\n--- Sayfa {q + 1} ---\n{t}")
            if k % 20 == 0:
                progress(k / len(pages), f"Sayfa {k + 1}/{len(pages)}")
    _commit(tmp, out)
    note = "" if chars else "\n(Metin bulunamadı: taranmış belge olabilir; önce OCR uygulayın.)"
    return {"files": [out], "text": f"{len(pages)} sayfanın metni yazıldı:\n{out}{note}"}


def job_pdf2images(doc, p, progress):
    pages = _pages(doc, p)
    fmt = p.get("format", "png").lower()
    if fmt not in ("png", "jpg"):
        raise OpError("Biçim png veya jpg olmalı.")
    dpi = int(p.get("dpi", 150))
    if not 36 <= dpi <= 600:
        raise OpError("DPI 36–600 arasında olmalı.")
    outdir = p["outdir"]
    os.makedirs(outdir, exist_ok=True)
    stem = p.get("stem", "sayfa")
    files = []
    width = len(str(doc.page_count))
    for k, q in enumerate(pages):
        pix = doc[q].get_pixmap(dpi=dpi, alpha=False)
        f = unique_path(os.path.join(outdir, f"{stem}-{str(q + 1).zfill(width)}.{fmt}"))
        pix.save(f, jpg_quality=90) if fmt == "jpg" else pix.save(f)
        files.append(f)
        progress((k + 1) / len(pages), f"Sayfa {q + 1}")
    return {"files": files, "text": f"{len(files)} resim yazıldı:\n{outdir}"}


# ------------------------------------------------------------------ OCR
def find_tessdata() -> str | None:
    env = os.environ.get("TESSDATA_PREFIX")
    cands = [env] if env else []
    cands += [r"C:\Program Files\Tesseract-OCR\tessdata", r"C:\Program Files (x86)\Tesseract-OCR\tessdata",
              "/usr/share/tesseract-ocr/5/tessdata", "/usr/share/tesseract-ocr/4.00/tessdata",
              "/usr/share/tessdata", "/opt/homebrew/share/tessdata", "/usr/local/share/tessdata"]
    for c in cands:
        if c and os.path.isdir(c) and any(f.endswith(".traineddata") for f in os.listdir(c)):
            return c
    return None


def ocr_languages(tessdata: str | None = None) -> list[str]:
    td = tessdata or find_tessdata()
    if not td:
        return []
    return sorted(f[:-12] for f in os.listdir(td) if f.endswith(".traineddata") and f != "osd.traineddata")


def _page_has_text(page, min_chars=12) -> bool:
    return len(page.get_text("text").strip()) >= min_chars


def job_ocr(doc, p, progress):
    td = find_tessdata()
    if not td:
        raise OpError("OCR için Tesseract dil verisi (tessdata) bulunamadı. Windows: Tesseract'ı (UB-Mannheim "
                      "kurulumu) “Turkish” dil verisiyle kurun veya TESSDATA_PREFIX ortam değişkenini ayarlayın.")
    langs = p.get("lang", "tur+eng")
    have = set(ocr_languages(td))
    missing = [l for l in langs.split("+") if l not in have]
    if missing:
        raise OpError(f"Tesseract dil verisi eksik: {', '.join(missing)}. Kurulumda bu dilleri ekleyin.")
    pages = _pages(doc, p)
    only_empty = p.get("only_empty", True)
    dpi = int(p.get("dpi", 300))
    out = p["out"]
    work_tmp = _work_copy(doc, out)
    out_tmp = None
    done_pages = words_total = 0
    try:
        work = pymupdf.open(work_tmp)
        try:
            name, fpath = FONTS[False]
            font = pymupdf.Font(fontfile=fpath)
            for k, q in enumerate(pages):
                progress(k / len(pages), f"Sayfa {q + 1}/{work.page_count} okunuyor")
                page = work[q]
                if only_empty and _page_has_text(page):
                    continue
                try:
                    tp = page.get_textpage_ocr(language=langs, dpi=dpi, full=True, tessdata=td)
                    words = page.get_text("words", textpage=tp)
                except Exception as e:
                    raise OpError(f"OCR başarısız (sayfa {q + 1}): {e}") from e
                tw = pymupdf.TextWriter(page.rect)
                for w in words:
                    x0, y0, x1, y1, txt = w[:5]
                    h = y1 - y0
                    if not txt.strip() or h <= 0 or x1 <= x0:
                        continue
                    fs = max(2.0, h * 0.85)
                    natural = font.text_length(txt, fontsize=fs)
                    if natural <= 0:
                        continue
                    fs = min(max(2.0, fs * (x1 - x0) / natural), h * 1.6)       # kelime kutusuna genislikçe otur
                    tw.append((x0, y1 - h * 0.2), txt, font=font, fontsize=fs)
                    words_total += 1
                # gorunmez metin katmani (render_mode=3): orijinal gorunum bozulmaz, arama/kopyalama calisir
                tw.write_text(page, render_mode=3)
                done_pages += 1
            progress(0.9, "Yazılıyor")
            out_tmp = _tmp_beside(out)
            work.subset_fonts()
            work.save(out_tmp, garbage=3, deflate=True)
        finally:
            work.close()
    except BaseException:
        if out_tmp and os.path.exists(out_tmp):
            os.remove(out_tmp)
        raise
    finally:
        os.remove(work_tmp)
    _commit(out_tmp, out)
    if done_pages == 0:
        text = f"Taranacak sayfa bulunmadı (tüm sayfalarda zaten metin var). Kopya yazıldı:\n{out}"
    else:
        text = f"{done_pages} sayfaya aranabilir metin katmanı eklendi ({words_total} kelime):\n{out}"
    return {"files": [out], "text": text}


CONVERT_JOBS = {
    "office2pdf": job_office2pdf,
    "pdf2docx": job_pdf2docx,
    "pdf2xlsx": job_pdf2xlsx,
    "pdf2text": job_pdf2text,
    "pdf2images": job_pdf2images,
    "ocr": job_ocr,
}
