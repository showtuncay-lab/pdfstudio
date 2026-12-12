"""Offscreen arayuz testleri (gercek alt islemle)."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from pdfstudio.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def pump(app, cond, timeout=15.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def settle(app, view, quiet=0.3, timeout=15.0):
    last, t_last, t0 = -1, time.time(), time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        n = view.stats["tiles_received"]
        if n != last:
            last, t_last = n, time.time()
        elif time.time() - t_last > quiet:
            return True
        time.sleep(0.005)
    return False


@pytest.fixture(scope="module")
def pdf30(tmp_path_factory):
    p = tmp_path_factory.mktemp("ui") / "otuz.pdf"
    d = pymupdf.open()
    for i in range(30):
        pg = d.new_page(width=400 if i != 7 else 800, height=500)
        pg.insert_text((40, 80), f"Sayfa numarasi {i + 1}", fontsize=18)
        if i == 20:
            pg.insert_text((40, 200), "tek-bulunan-kelime", fontsize=18)
    d.set_toc([[1, "Basla", 1], [1, "Orta", 15]])
    d.save(p)
    return str(p)


@pytest.fixture()
def win(app, pdf30):
    w = MainWindow()
    w.resize(900, 700)
    w.show()
    w.open_path(pdf30)
    assert pump(app, lambda: w._info is not None)
    settle(app, w.view)
    yield w
    w.close()


def test_open_shows_first_page_tiles(app, win):
    v = win.view
    assert v.page_count == 30
    assert v.stats["tiles_received"] > 0
    assert v.first_tile_ms is not None and v.first_tile_ms < 3000
    assert win.page_total.text().strip() == "/ 30"
    assert v.current_page == 0


def test_page_sizes_scanned_in_background(app, win):
    # 8. sayfa (indeks 7) farkli genislikte -> arka plan taramasi bunu yerlesime islemeli
    assert pump(app, lambda: win.view.layout_.sizes[7] == (800.0, 500.0))


def test_goto_page_and_spin(app, win):
    win.view.goto_page(14)
    pump(app, lambda: win.view.current_page == 14)
    assert win.page_spin.value() == 15
    win.page_spin.setValue(3)
    pump(app, lambda: win.view.current_page == 2)
    assert win.view.current_page == 2


def test_zoom_keeps_anchor_page(app, win):
    v = win.view
    v.goto_page(10)
    pump(app, lambda: v.current_page == 10)
    v.set_zoom(2.0)
    settle(app, v)
    assert v.current_page == 10
    assert v.fit_mode is None
    v.set_fit("width")
    settle(app, v)
    assert v.fit_mode == "width"
    assert v.current_page == 10


def test_ctrl_wheel_zoom_anchored(app, win):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QWheelEvent
    v = win.view
    z0 = v.zoom
    ev = QWheelEvent(QPointF(100, 100), QPointF(100, 100), QPoint(0, 0), QPoint(0, 120),
                     Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
                     Qt.ScrollPhase.NoScrollPhase, False)
    v.wheelEvent(ev)
    assert v.zoom > z0


def test_search_finds_and_navigates(app, win):
    win.search_bar.open_and_focus()
    win.search_bar.edit.setText("tek-bulunan-kelime")
    assert pump(app, lambda: win.search_bar.label.text().startswith("1 / 1"))
    assert pump(app, lambda: win.view.current_page == 20)
    # bulunamayan
    win.search_bar.edit.setText("asla-yok-xyz")
    assert pump(app, lambda: win.search_bar.label.text() == "Bulunamadı")


def test_outline_click(app, win):
    assert win.outline.topLevelItemCount() == 2
    win.outline.destinationRequested.emit(14, None)
    assert pump(app, lambda: win.view.current_page == 14)


def test_thumbnails_load_lazily(app, win):
    assert win.thumbs.count() == 30
    assert pump(app, lambda: len(win.thumbs._loaded) > 0)
    assert len(win.thumbs._loaded) < 30         # hepsi degil, sadece gorunenler


def test_server_crash_recovery_keeps_ui_alive(app, win):
    v = win.view
    win.client._sp._proc.kill()
    assert pump(app, lambda: win.client._restarts > 0)
    assert pump(app, lambda: win.client._sp.alive)
    n0 = v.stats["tiles_received"]
    v.cache.clear()
    v._schedule()
    assert pump(app, lambda: v.stats["tiles_received"] > n0)


def test_password_prompt_flow(app, pdf30, tmp_path, monkeypatch):
    enc = str(tmp_path / "sifreli.pdf")
    d = pymupdf.open(pdf30)
    d.save(enc, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="abc", owner_pw="own")
    asked = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (asked.append(1) or ("abc", True)))
    w = MainWindow()
    w.show()
    w.open_path(enc)
    assert pump(app, lambda: w._info is not None)
    assert asked
    w.close()


def test_bad_file_shows_message_not_crash(app, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    bad = tmp_path / "x.pdf"
    bad.write_bytes(b"hello")
    w = MainWindow()
    w.show()
    w.open_path(str(bad))
    assert pump(app, lambda: bool(shown))
    w.close()
