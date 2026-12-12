"""Uzun sureli isler: kaydet, birlestir, bol, cikar, kucult. Qt'siz.

Her is: fonksiyon(doc, params, progress) -> sonuc dict. progress(frac 0..1, metin).
Hata: ops.OpError (kullaniciya gosterilir). Cikti dosyalari once gecici dosyaya yazilir, sonra
os.replace ile yerine konur (yarim kalmis dosya birakilmaz).
"""
from __future__ import annotations

import os
import re
import tempfile

import pymupdf

from .ops import OpError
from .ranges import parse_range_groups, parse_ranges

COMPRESS_PRESETS = {
    # ad: (dpi_hedef | None, jpeg_kalite, font_alt_kumesi)
    "light": (None, 0, False),     # Hafif: kayipsiz (yapi temizligi + deflate)
    "medium": (150, 75, True),     # Orta: ~150 dpi, kalite 75
    "strong": (100, 60, True),     # Guclu: ~100 dpi, kalite 60
}


def human(nbytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if nbytes < 1024 or unit == "GB":
            return f"{nbytes:.0f} {unit}" if unit == "B" else f"{nbytes:.1f} {unit}"
        nbytes /= 1024
    return str(nbytes)


def safe_name(s: str, fallback="bolum") -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", s).strip(" .")
    s = re.sub(r"\s+", " ", s)
    return (s[:60] or fallback)


def unique_path(path: str) -> str:
    base, ext = os.path.splitext(path)
    p, k = path, 2
    while os.path.exists(p):
        p = f"{base} ({k}){ext}"
        k += 1
    return p


def _tmp_beside(target: str) -> str:
    d = os.path.dirname(os.path.abspath(target)) or "."
    fd, tmp = tempfile.mkstemp(prefix=".pdfstudio-", suffix=".tmp", dir=d)
    os.close(fd)
    return tmp


def _commit(tmp: str, target: str):
    try:
        os.replace(tmp, target)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise OpError(f"Dosya yazılamadı: {target}\n{e}") from e


def _save_opts(doc, light=False):
    o = dict(garbage=3, deflate=True)
    if doc.is_encrypted:
        o["encryption"] = pymupdf.PDF_ENCRYPT_KEEP
    return o


def save_doc_to(doc, target: str, progress=None, **extra):
    """Belgeyi 'target'a atomik yazar. Hedef acik belgenin dosyasi olabilir -> cagiran yonetir."""
    tmp = _tmp_beside(target)
    try:
        opts = _save_opts(doc)
        opts.update(extra)
        doc.save(tmp, **opts)
    except Exception as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise OpError(f"Kaydedilemedi: {e}") from e
    return tmp


# ----------------------------------------------------------------------------------------
def job_extract(doc, p, progress):
    pages = parse_ranges(p["ranges"], doc.page_count) if isinstance(p.get("ranges"), str) else list(p["pages"])
    for q in pages:
        if q < 0 or q >= doc.page_count:
            raise OpError(f"Sayfa {q + 1} yok.")
    out = unique_path(p["out"]) if not p.get("overwrite") else p["out"]
    new = pymupdf.open()
    try:
        for k, q in enumerate(pages):
            new.insert_pdf(doc, from_page=q, to_page=q)
            if k % 20 == 0:
                progress(k / len(pages), f"Sayfa {k + 1}/{len(pages)}")
        tmp = _tmp_beside(out)
        new.save(tmp, garbage=3, deflate=True)
    finally:
        new.close()
    _commit(tmp, out)
    return {"files": [out], "text": f"{len(pages)} sayfa çıkarıldı:\n{out}"}


def _top_level_sections(doc):
    n = doc.page_count
    starts = []
    for e in doc.get_toc():
        if e[0] == 1 and 1 <= e[2] <= n:
            if not starts or starts[-1][1] != e[2] - 1:
                starts.append((e[1], e[2] - 1))
    if not starts:
        raise OpError("Belgede üst düzey yer imi yok; bu yöntemle bölünemez.")
    if starts[0][1] > 0:
        starts.insert(0, ("Giriş", 0))
    groups = []
    for i, (title, s) in enumerate(starts):
        e = starts[i + 1][1] if i + 1 < len(starts) else n
        if e > s:
            groups.append((title, list(range(s, e))))
    return groups


def job_split(doc, p, progress):
    n = doc.page_count
    mode = p["mode"]
    if mode == "every":
        k = int(p["every"])
        if k < 1:
            raise OpError("Sayfa sayısı en az 1 olmalı.")
        groups = [(f"{i + 1}-{min(i + k, n)}", list(range(i, min(i + k, n)))) for i in range(0, n, k)]
    elif mode == "ranges":
        gs = parse_range_groups(p["ranges"], n)
        groups = [(f"{g[0] + 1}-{g[-1] + 1}" if len(g) > 1 else f"{g[0] + 1}", g) for g in gs]
    elif mode == "bookmarks":
        groups = _top_level_sections(doc)
    else:
        raise OpError("Bilinmeyen bölme yöntemi.")
    if len(groups) > 500:
        raise OpError(f"{len(groups)} dosya oluşacak; çok fazla. Aralığı değiştirin.")
    outdir, stem = p["outdir"], safe_name(p.get("stem") or "belge", "belge")
    os.makedirs(outdir, exist_ok=True)
    files = []
    width = len(str(len(groups)))
    for gi, (title, pages) in enumerate(groups):
        name = f"{stem} - {str(gi + 1).zfill(width)} - {safe_name(title)}.pdf"
        out = unique_path(os.path.join(outdir, name))
        new = pymupdf.open()
        try:
            # ardisik sayfalari tek cagriyla eklemek hizli ve kaynak paylasimini korur
            run_start = prev = None
            for q in pages + [None]:
                if q is not None and prev is not None and q == prev + 1:
                    prev = q
                    continue
                if run_start is not None:
                    new.insert_pdf(doc, from_page=run_start, to_page=prev)
                run_start = prev = q
            tmp = _tmp_beside(out)
            new.save(tmp, garbage=3, deflate=True)
        finally:
            new.close()
        _commit(tmp, out)
        files.append(out)
        progress((gi + 1) / len(groups), f"{gi + 1}/{len(groups)} dosya")
    return {"files": files, "text": f"{len(files)} dosyaya bölündü:\n{outdir}"}


def job_merge(doc, p, progress):
    """doc kullanilmaz (None olabilir). p: files=[{path,password?}], out, bookmarks(bool)."""
    files = p["files"]
    if len(files) < 2:
        raise OpError("Birleştirmek için en az 2 dosya seçin.")
    out = p["out"]
    new = pymupdf.open()
    toc = []
    skipped = []
    try:
        for i, f in enumerate(files):
            path = f["path"] if isinstance(f, dict) else f
            pw = f.get("password") if isinstance(f, dict) else None
            progress(i / len(files), os.path.basename(path))
            try:
                src = pymupdf.open(path)
            except Exception as e:
                raise OpError(f"Açılamadı: {path}\n{e}") from e
            try:
                if src.needs_pass and not (pw and src.authenticate(pw)):
                    raise OpError(f"Parola ile korunuyor: {path}")
                if src.page_count == 0:
                    skipped.append(path)
                    continue
                at = new.page_count
                new.insert_pdf(src, links=True, annots=True)
                if p.get("bookmarks", True):
                    toc.append([1, safe_name(os.path.splitext(os.path.basename(path))[0], "dosya"), at + 1])
                    for e in src.get_toc():
                        toc.append([e[0] + 1, e[1], max(1, e[2] + at) if e[2] > 0 else at + 1])
            finally:
                src.close()
        if new.page_count == 0:
            raise OpError("Birleştirilecek sayfa bulunamadı.")
        if toc:
            try:
                new.set_toc(toc)
            except Exception:
                pass
        tmp = _tmp_beside(out)
        new.save(tmp, garbage=3, deflate=True)
        total = new.page_count
    finally:
        new.close()
    _commit(tmp, out)
    msg = f"{len(files) - len(skipped)} dosya birleştirildi ({total} sayfa):\n{out}"
    if skipped:
        msg += f"\nAtlanan (sayfasız): {len(skipped)}"
    return {"files": [out], "text": msg}


def job_compress(doc, p, progress):
    preset = p["preset"]
    if preset not in COMPRESS_PRESETS:
        raise OpError("Bilinmeyen sıkıştırma düzeyi.")
    dpi, quality, subset = COMPRESS_PRESETS[preset]
    out = p["out"]
    before = p.get("before_size") or 0
    # Gecerli (duzenlenmis) durumdan calisma kopyasi
    work_tmp = _tmp_beside(out)
    out_tmp = None
    try:
        progress(0.05, "Çalışma kopyası hazırlanıyor")
        doc.save(work_tmp, garbage=1, deflate=True)
        work = pymupdf.open(work_tmp)
        try:
            if dpi:
                progress(0.2, "Görseller yeniden örnekleniyor")
                try:
                    work.rewrite_images(dpi_threshold=dpi + 30, dpi_target=dpi, quality=quality)
                except Exception as e:
                    raise OpError(f"Görseller sıkıştırılamadı: {e}") from e
            if subset:
                progress(0.7, "Yazı tipleri küçültülüyor")
                try:
                    work.subset_fonts()
                except Exception:
                    pass            # kritik degil
            progress(0.85, "Yazılıyor")
            out_tmp = _tmp_beside(out)
            opts = dict(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, use_objstms=1)
            if work.is_encrypted:
                opts["encryption"] = pymupdf.PDF_ENCRYPT_KEEP
            work.save(out_tmp, **opts)
        finally:
            work.close()
    except BaseException:
        if out_tmp and os.path.exists(out_tmp):
            os.remove(out_tmp)
        raise
    finally:
        if os.path.exists(work_tmp):
            os.remove(work_tmp)
    after = os.path.getsize(out_tmp)
    if before and after >= before:
        # Kucultme isi buyuttu: kullaniciya dogru bilgi ver, dosyayi yine de yaz
        note = "Dosya zaten iyi sıkıştırılmış; boyut azalmadı."
    else:
        note = None
    _commit(out_tmp, out)
    if before:
        pct = (1 - after / before) * 100
        text = f"{human(before)} → {human(after)} (%{pct:.0f} {'azalma' if pct >= 0 else 'artış'})\n{out}"
    else:
        text = f"Sonuç boyutu: {human(after)}\n{out}"
    if note:
        text += f"\n{note}"
    return {"files": [out], "text": text, "before": before, "after": after}


def job_tr_extract(doc, p, progress):
    from ..translate.units import extract
    n = doc.page_count
    pages = parse_ranges(p["ranges"], n) if p.get("ranges") else list(range(n))
    units = []
    for k, q in enumerate(pages):
        units += extract(doc, [q])
        if k % 5 == 0:
            progress(k / len(pages), f"Sayfa {k + 1}/{len(pages)} okunuyor")
    return {"units": units, "text": f"{len(units)} metin birimi bulundu."}


def job_tr_apply(doc, p, progress):
    """Duzenlenmis belgeyi DEGISTIRMEZ: gecici kopya uzerinde calisir, ayri dosyaya yazar."""
    from ..translate.placer import apply_translations
    out = p["out"]
    work_tmp = _tmp_beside(out)
    try:
        doc.save(work_tmp, garbage=1, deflate=True)
        work = pymupdf.open(work_tmp)
        try:
            report = apply_translations(work, p["units"], p["translations"],
                                        lambda f, t: progress(0.05 + 0.85 * f, t))
            out_tmp = _tmp_beside(out)
            work.subset_fonts()
            work.save(out_tmp, garbage=3, deflate=True, deflate_fonts=True)
        finally:
            work.close()
    finally:
        if os.path.exists(work_tmp):
            os.remove(work_tmp)
    _commit(out_tmp, out)
    text = f"Çeviri yazıldı:\n{out}"
    if report:
        text += f"\n\n{len(report)} uyarı (ör. sığmayan/küçültülen metinler):\n" + "\n".join(report[:12])
    return {"files": [out], "text": text, "report": report}


JOBS = {
    "tr_extract": job_tr_extract,
    "tr_apply": job_tr_apply,
    "extract": job_extract,
    "split": job_split,
    "merge": job_merge,
    "compress": job_compress,
}


NO_DOC_JOBS = {"merge", "office2pdf"}          # acik belge gerektirmeyen isler

