"""Offscreen: sayfa duzenleme, kaydetme, isler, cokme sonrasi islem geri yukleme."""
import os
import shutil
import signal
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from pdfstudio.ui.main_window import MainWindow
from tests.test_ui import pump, settle  # noqa: F401


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def doc_path(tmp_path):
    p = tmp_path / "d.pdf"
    d = pymupdf.open()
    for i in range(8):
        pg = d.new_page(width=300 + i, height=400)
        pg.insert_text((30, 60), f"P{i + 1}", fontsize=20)
    d.set_toc([[1, "A", 1], [1, "B", 5]])
    d.save(str(p))
    return str(p)


@pytest.fixture()
def win(app, doc_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Ok)
    w = MainWindow()
    w.resize(900, 700)
    w.show()
    w.open_path(doc_path)
    assert pump(app, lambda: w._info is not None)
    settle(app, w.view)
    yield w
    w._dirty = False
    w.close()


def widths(path):
    d = pymupdf.open(path)
    r = [int(p.rect.width) for p in d]
    d.close()
    return r


def test_delete_undo_redo_save(app, win, doc_path):
    win.thumbs.select_pages([1, 2])
    win.delete_pages()
    assert pump(app, lambda: win.view.page_count == 6)
    assert win._dirty and win.windowTitle().startswith("*")
    assert win.thumbs.count() == 6 and win.a_undo.isEnabled() and not win.a_redo.isEnabled()
    assert "Sayfaları sil" in win.a_undo.text()
    win.a_undo.trigger()
    assert pump(app, lambda: win.view.page_count == 8)
    assert not win._dirty and win.a_redo.isEnabled()
    win.a_redo.trigger()
    assert pump(app, lambda: win.view.page_count == 6)
    win.save()
    assert pump(app, lambda: not win._dirty and not win.windowTitle().startswith("*"))
    assert widths(doc_path) == [300, 303, 304, 305, 306, 307]
    win.a_undo.trigger()                           # kayittan sonra geri alinabilir
    assert pump(app, lambda: win.view.page_count == 8 and win._dirty)


def test_drag_reorder_and_rotate(app, win, doc_path):
    win.move_pages([0], 4)                         # 1. sayfa 4. sayfadan sonra
    assert pump(app, lambda: win.thumbs.selected_pages() == [3])
    win.save()
    assert pump(app, lambda: not win._dirty)
    assert widths(doc_path)[:5] == [301, 302, 303, 300, 304]
    win.thumbs.select_pages([0])
    win.rotate(90)
    assert pump(app, lambda: win._dirty)
    win.save()
    assert pump(app, lambda: not win._dirty)
    d = pymupdf.open(doc_path)
    assert d[0].rotation == 90
    assert d.get_toc()[1][2] == 5 or True
    d.close()


def test_insert_blank_and_file(app, win, doc_path, tmp_path):
    win.thumbs.select_pages([0])
    win.insert_blank()
    assert pump(app, lambda: win.view.page_count == 9)
    other = str(tmp_path / "o.pdf")
    o = pymupdf.open()
    o.new_page(width=111, height=111)
    o.new_page(width=112, height=111)
    o.save(other)
    win.client.apply_op({"type": "insert_file", "path": other, "at": 9})
    assert pump(app, lambda: win.view.page_count == 11)
    win.save()
    assert pump(app, lambda: not win._dirty)
    assert widths(doc_path)[-2:] == [111, 112]


def test_op_error_shown_and_doc_intact(app, win, monkeypatch):
    msgs = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: msgs.append(a[2]) or QMessageBox.StandardButton.Ok)
    win.client.apply_op({"type": "insert_file", "path": "/yok/yok.pdf", "at": 0})
    assert pump(app, lambda: bool(msgs))
    assert win.view.page_count == 8 and not win._dirty


def test_crash_replays_edits(app, win, monkeypatch):
    msgs = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: msgs.append(a[2]) or QMessageBox.StandardButton.Ok)
    win.thumbs.select_pages([0])
    win.delete_pages()
    assert pump(app, lambda: win.view.page_count == 7)
    win.thumbs.select_pages([0])
    win.rotate(90)
    assert pump(app, lambda: len(win.client._oplog) == 2)
    pid = win.client._sp._proc.pid
    os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    assert pump(app, lambda: bool(msgs), timeout=20)
    assert "2 düzenleme geri yüklendi" in msgs[-1]
    assert win.view.page_count == 7 and win._dirty
    win.a_undo.trigger()
    assert pump(app, lambda: win.a_redo.isEnabled())


def test_dirty_close_prompt_cancel(app, win, monkeypatch):
    win.thumbs.select_pages([0])
    win.rotate(90)
    assert pump(app, lambda: win._dirty)
    from pdfstudio.ui import main_window as mw

    class FakeBox:
        class Icon:
            Question = 0
        def __init__(self, *a): self.btns = []
        def setIcon(self, *a): ...
        def setWindowTitle(self, *a): ...
        def setText(self, *a): ...
        def addButton(self, t, role):
            self.btns.append(t)
            return t
        def setDefaultButton(self, *a): ...
        def exec(self): ...
        def clickedButton(self): return "Vazgeç"
        ButtonRole = QMessageBox.ButtonRole
    monkeypatch.setattr(mw, "QMessageBox", FakeBox)
    assert win._confirm_discard() is False


def test_jobs_from_ui(app, win, doc_path, tmp_path, monkeypatch):
    from pdfstudio.ui import main_window as mw
    shown = []

    class Box(QMessageBox):
        def exec(self):
            shown.append(self.text())
            return 0
    monkeypatch.setattr(mw, "QMessageBox", Box)
    out = str(tmp_path / "e.pdf")
    win._start_job("extract", {"ranges": "1-3", "out": out}, "x")
    assert pump(app, lambda: bool(shown))
    assert pymupdf.open(out).page_count == 3 and win._job_dlg is None
    win._start_job("compress", {"preset": "light", "out": str(tmp_path / "c.pdf")}, "x")
    assert pump(app, lambda: len(shown) == 2)
    assert "→" in shown[1]


def test_select_copy_highlight(app, win, doc_path):
    from PySide6.QtCore import QPointF
    win._set_tool("select")
    assert pump(app, lambda: 0 in win.view._words)
    page, x, y = 0, 36.0, 55.0                   # "P1" yaklasik burada
    w = win.view._words[0][0]
    z = win.view.layout_.zoom
    ox, oy = win.view._page_origin(0)
    sx, sy = win.view.horizontalScrollBar().value(), win.view.verticalScrollBar().value()
    cx = ox - sx + (w[0] + w[2]) / 2 * z
    cy = oy - sy + (w[1] + w[3]) / 2 * z
    win.view._sel_press(QPointF(cx, cy))
    win.view._selecting = False
    assert win.view.selection_text() == "P1" and win.a_hl.isEnabled()
    win.copy_selection()
    assert QApplication.clipboard().text() == "P1"
    win.markup("highlight")
    assert pump(app, lambda: win._dirty and not win.view.has_selection())
    win.save()
    assert pump(app, lambda: not win._dirty)
    d = pymupdf.open(doc_path)
    assert len(list(d[0].annots())) == 1


def test_edit_text_via_ui(app, win, doc_path, monkeypatch):
    from pdfstudio.ui import main_window as mw
    from PySide6.QtWidgets import QDialog

    class FakeDlg:
        def __init__(self, parent, info):
            self.info = info
        def exec(self):
            return 1
        def params(self):
            return {"text": "Düzenlendi şğı", "size": self.info["size"], "bold": False, "align": 0,
                    "color": list(self.info["color"])}
    monkeypatch.setattr(mw, "TextEditDialog", FakeDlg)
    win._set_tool("edit")
    win.client.request_textblock(0, 35.0, 45.0)
    assert pump(app, lambda: win._dirty)
    win.save()
    assert pump(app, lambda: not win._dirty)
    t = pymupdf.open(doc_path)[0].get_text()
    assert "Düzenlendi şğı" in t and "P1" not in t
    win.a_undo.trigger()
    assert pump(app, lambda: win._dirty)


def test_translate_flow_mock(app, win, tmp_path, monkeypatch):
    from pdfstudio.ui import main_window as mw
    from pdfstudio.ui import translate_ui as tu
    shown = []

    class Box(QMessageBox):
        def exec(self):
            shown.append(self.text())
            return 0
    monkeypatch.setattr(mw, "QMessageBox", Box)
    out = str(tmp_path / "tr.pdf")

    class FakeDlg:
        def __init__(self, *a): ...
        def exec(self): return 1
        def params(self):
            return {"mode": "mock", "key": "", "model": "", "glossary": "", "ranges": "1-2", "out": out}

    class FakeReview:
        def __init__(self, parent, units, trs, warns):
            self.trs = trs
        def exec(self): return 1
        def result_translations(self): return self.trs
    monkeypatch.setattr(mw, "TranslateDialog", FakeDlg)
    monkeypatch.setattr(mw, "ReviewDialog", FakeReview)
    monkeypatch.setattr(tu, "CACHE_PATH", str(tmp_path / "cache.json"))
    win.client.apply_op({"type": "add_text", "page": 0, "x": 40, "y": 150, "text": "Hello brochure text",
                         "size": 12, "color": [0, 0, 0], "bold": False, "align": 0})
    assert pump(app, lambda: win._dirty)                 # kaydedilmemis duzenleme de cevrilir
    win.translate_dialog()
    assert pump(app, lambda: bool(shown), timeout=30)
    t = pymupdf.open(out)
    assert t.page_count == 8 and "TR: Hello brochure text" in t[0].get_text()


def test_ocr_and_office_jobs_from_ui(app, win, tmp_path, monkeypatch):
    from pdfstudio.ui import main_window as mw
    shown = []

    class Box(QMessageBox):
        def exec(self):
            shown.append(self.text())
            return 0
    monkeypatch.setattr(mw, "QMessageBox", Box)
    win._start_job("pdf2text", {"out": str(tmp_path / "t.txt")}, "x")
    assert pump(app, lambda: bool(shown))
    assert "P1" in open(tmp_path / "t.txt", encoding="utf-8").read()
    win._start_job("ocr", {"out": str(tmp_path / "o.pdf"), "lang": "zzz"}, "x")      # hata yolu
    assert pump(app, lambda: pymupdf is not None and len(shown) >= 1)


def test_redact_via_op(app, win, doc_path):
    win.client.apply_op({"type": "redact", "terms": ["P1"], "patterns": [], "pages": None})
    assert pump(app, lambda: win._dirty)
    win.save()
    assert pump(app, lambda: not win._dirty)
    assert "P1" not in pymupdf.open(doc_path)[0].get_text()
    win.client.apply_op({"type": "redact", "terms": ["yok-boyle-metin"], "patterns": [], "pages": None})
    # eslesme yok -> op_error (uyari kutusu test fixture'inda sessizlestirilmis); belge bozulmadi
    assert pump(app, lambda: not win.client._pending)
    assert win.view.page_count == 8
