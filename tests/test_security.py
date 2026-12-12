import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest

from pdfstudio.core import ops, security
from pdfstudio.core.ops import OpError

noop = lambda f, t="": None


def make(path=None):
    d = pymupdf.open()
    for i in range(3):
        pg = d.new_page(width=400, height=300)
        pg.insert_text((30, 60), f"Sayfa {i + 1}", fontsize=14)
        pg.insert_text((30, 100), "Iletisim: ahmet.yilmaz@ornek.com tel 0532 123 45 67", fontsize=11)
        pg.insert_text((30, 140), "TC: 12345678901 gizli", fontsize=11)
    d.set_metadata({"author": "Gizli Yazar", "title": "T"})
    return d


def test_protect_unprotect(tmp_path):
    d = make()
    out = str(tmp_path / "p.pdf")
    security.job_protect(d, {"user_pw": "abc123", "owner_pw": "own", "allow_copy": False, "out": out}, noop)
    e = pymupdf.open(out)
    assert e.needs_pass and not e.authenticate("yanlis")
    assert e.authenticate("abc123") and "AES" in (e.metadata.get("encryption") or "") and e[0].get_text()
    assert not (e.permissions & pymupdf.PDF_PERM_COPY)
    out2 = str(tmp_path / "u.pdf")
    security.job_unprotect(e, {"out": out2}, noop)
    f = pymupdf.open(out2)
    assert not f.needs_pass and not f.is_encrypted
    with pytest.raises(OpError):
        security.job_protect(d, {"out": out}, noop)


def test_scrub_metadata(tmp_path):
    d = make()
    out = str(tmp_path / "s.pdf")
    security.job_scrub(d, {"out": out}, noop)
    assert not (pymupdf.open(out).metadata.get("author"))
    assert d.metadata["author"] == "Gizli Yazar"


def test_redact_terms_patterns_undo():
    d = make()
    h = ops.History()
    c = h.do(ops.RedactTerms(terms=["Sayfa 2"], patterns=["email", "tckn"]), d)
    for i in range(3):
        t = d[i].get_text()
        assert "ahmet.yilmaz" not in t and "12345678901" not in t       # alttaki metin gercekten silindi
    assert "Sayfa 2" not in d[1].get_text() and "Sayfa 1" in d[0].get_text()
    assert "Karart" in c.label and c.count >= 7
    h.undo(d)
    assert "ahmet.yilmaz@ornek.com" in d[0].get_text() and d.page_count == 3
    h.redo(d)
    assert "ahmet.yilmaz" not in d[0].get_text()
    with pytest.raises(OpError):
        h.do(ops.RedactTerms(terms=["yokboyleşey"]), d)
    with pytest.raises(OpError):
        ops.RedactTerms(patterns=["x"])
    assert ops.from_dict(c.to_dict()).to_dict() == c.to_dict()


def test_hung_engine_restarts(tmp_path):
    from PySide6.QtWidgets import QApplication
    from pdfstudio.ui.client_qt import RenderClient
    app = QApplication.instance() or QApplication([])
    p = str(tmp_path / "a.pdf")
    make().save(p)
    c = RenderClient()
    c.HANG_SECS = 1.5
    got = {"opened": 0, "restarted": 0}
    c.opened.connect(lambda i: got.__setitem__("opened", got["opened"] + 1))
    c.restarted.connect(lambda: got.__setitem__("restarted", got["restarted"] + 1))
    c.open(p)
    t0 = time.time()
    while got["opened"] < 1 and time.time() - t0 < 15:
        app.processEvents(); time.sleep(0.01)
    assert got["opened"] == 1
    c._sp.send(("_test_hang", 60))                 # motoru kilitle
    c.request_tiles([(0, 1000, 0, 0)])             # yanit beklenen istek
    t0 = time.time()
    while got["opened"] < 2 and time.time() - t0 < 25:
        app.processEvents(); time.sleep(0.01)
    assert got["restarted"] == 1 and got["opened"] == 2       # oldurulup yeniden acildi
    c.shutdown()
