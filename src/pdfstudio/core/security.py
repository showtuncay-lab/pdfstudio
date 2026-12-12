"""Guvenlik isleri: parola ile koruma, parola kaldirma, ustveri temizleme. Qt'siz."""
from __future__ import annotations

import os

import pymupdf

from .jobs import _commit, _tmp_beside
from .ops import OpError


def job_protect(doc, p, progress):
    user, owner = p.get("user_pw", ""), p.get("owner_pw", "") or p.get("user_pw", "")
    if not user and not p.get("owner_pw"):
        raise OpError("En az bir parola girin.")
    perm = (pymupdf.PDF_PERM_ACCESSIBILITY | pymupdf.PDF_PERM_ASSEMBLE | pymupdf.PDF_PERM_FORM
            | pymupdf.PDF_PERM_ANNOTATE | pymupdf.PDF_PERM_MODIFY)
    if p.get("allow_print", True):
        perm |= pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ
    if p.get("allow_copy", True):
        perm |= pymupdf.PDF_PERM_COPY
    out = p["out"]
    tmp = _tmp_beside(out)
    try:
        progress(0.3, "Şifreleniyor (AES-256)…")
        doc.save(tmp, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=user, owner_pw=owner,
                 permissions=perm, garbage=3, deflate=True)
    except Exception as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise OpError(f"Şifrelenemedi: {e}") from e
    _commit(tmp, out)
    what = "açmak için parola gerekir" if user else "yalnızca düzenleme/yazdırma izinleri kısıtlandı"
    return {"files": [out], "text": f"AES-256 ile korundu ({what}):\n{out}"}


def job_unprotect(doc, p, progress):
    out = p["out"]
    tmp = _tmp_beside(out)
    try:
        doc.save(tmp, encryption=pymupdf.PDF_ENCRYPT_NONE, garbage=3, deflate=True)
    except Exception as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise OpError(f"Parola kaldırılamadı: {e}") from e
    _commit(tmp, out)
    return {"files": [out], "text": f"Parolasız kopya yazıldı:\n{out}"}


def job_scrub(doc, p, progress):
    """Ustveri, yorumlar, gizli metin, gomulu dosyalar vb. temizlenir (ayri dosyaya)."""
    out = p["out"]
    work = _tmp_beside(out)
    out_tmp = None
    try:
        doc.save(work, garbage=1, deflate=True)
        d = pymupdf.open(work)
        try:
            d.set_metadata({})
            try:
                d.del_xml_metadata()
            except Exception:
                pass
            d.scrub(metadata=True, xml_metadata=True, attached_files=p.get("attachments", True),
                    embedded_files=True, hidden_text=True, javascript=True, thumbnails=True,
                    redactions=True, remove_links=False, reset_fields=False, reset_responses=True)
            out_tmp = _tmp_beside(out)
            d.save(out_tmp, garbage=4, deflate=True)
        finally:
            d.close()
    except BaseException:
        if out_tmp and os.path.exists(out_tmp):
            os.remove(out_tmp)
        raise
    finally:
        os.remove(work)
    _commit(out_tmp, out)
    return {"files": [out], "text": f"Üstveri ve gizli içerik temizlendi:\n{out}"}


SECURITY_JOBS = {"protect": job_protect, "unprotect": job_unprotect, "scrub": job_scrub}
