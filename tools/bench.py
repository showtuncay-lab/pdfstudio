"""Offscreen olcum + ekran goruntusu.  Kullanim: python tools/bench.py dosya.pdf [cikti_oneki] [arama_metni]"""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import resource  # noqa: E402

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfstudio.ui.main_window import MainWindow  # noqa: E402


def pump(app, cond, timeout=20.0):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        app.processEvents()
        if cond():
            return (time.perf_counter() - t0) * 1000
        time.sleep(0.005)
    return None


def settle(app, win, quiet=0.25, timeout=20.0):
    """Tile akisi 'quiet' saniye boyunca durana kadar bekle."""
    t0 = time.perf_counter()
    last, t_last = -1, time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        app.processEvents()
        n = win.view.stats["tiles_received"]
        if n != last:
            last, t_last = n, time.perf_counter()
        elif time.perf_counter() - t_last > quiet:
            return (time.perf_counter() - t0) * 1000
        time.sleep(0.005)
    return None


def rss_mb(pid=None):
    try:
        p = pid or os.getpid()
        for line in open(f"/proc/{p}/status"):
            if line.startswith("VmRSS"):
                return int(line.split()[1]) / 1024
    except Exception:
        return float("nan")


def main():
    path = sys.argv[1]
    prefix = sys.argv[2] if len(sys.argv) > 2 else "/tmp/bench"
    query = sys.argv[3] if len(sys.argv) > 3 else None
    app = QApplication([])
    win = MainWindow()
    win.resize(1100, 800)
    win.show()
    app.processEvents()
    t0 = time.perf_counter()
    win.open_path(path)
    ok = pump(app, lambda: win._info is not None, 30)
    print(f"belge acildi          : {ok:.0f} ms  sayfa={win._info['page_count']}" if ok else "ACILAMADI")
    if not ok:
        return 1
    ft = pump(app, lambda: win.view.first_tile_ms is not None, 30)
    print(f"ilk tile (acilistan)  : {win.view.first_tile_ms:.0f} ms")
    q = settle(app, win)
    print(f"ilk ekran tamam       : {(time.perf_counter() - t0) * 1000:.0f} ms toplam, tile={win.view.stats['tiles_received']}"
          f", zoom={win.view.zoom:.2f}")
    win.grab().save(f"{prefix}_1_acilis.png")

    v = win.view
    # kaydirma: sayfanin ortasina atla
    n0 = v.stats["tiles_received"]
    v.verticalScrollBar().setValue(v.verticalScrollBar().maximum() // 2)
    t1 = time.perf_counter()
    settle(app, win)
    print(f"orta kaydirma+tamam   : {(time.perf_counter() - t1) * 1000:.0f} ms, yeni tile={v.stats['tiles_received'] - n0}, sayfa={v.current_page + 1}")
    win.grab().save(f"{prefix}_2_orta.png")

    # hizli kaydirma (surekli): 40 adim
    t1 = time.perf_counter()
    mx = v.verticalScrollBar().maximum()
    for i in range(40):
        v.verticalScrollBar().setValue(int(mx * i / 40))
        app.processEvents()
    settle(app, win)
    print(f"40 adim hizli kaydirma: {(time.perf_counter() - t1) * 1000:.0f} ms  onbellek={v.cache.bytes / 1048576:.0f} MB ({len(v.cache)} tile)")

    # zoom
    v.set_zoom(2.0, QPointF(v.viewport().width() / 2, v.viewport().height() / 2))
    t1 = time.perf_counter()
    settle(app, win)
    print(f"%200 zoom tamam       : {(time.perf_counter() - t1) * 1000:.0f} ms")
    win.grab().save(f"{prefix}_3_zoom200.png")
    v.set_fit("page")
    settle(app, win)
    win.grab().save(f"{prefix}_4_sayfa_sigdir.png")

    if query:
        win.search_bar.open_and_focus()
        win.search_bar.edit.setText(query)          # 280 ms'lik gecikmeden sonra arama kendiliginden baslar
        pump(app, lambda: win.search_bar.label.text().replace("+", "").count("/") and "+" not in win.search_bar.label.text()
             or win.search_bar.label.text() == "Bulunamadı", 20)
        settle(app, win)
        print(f"arama '{query}'      : {win.search_bar.label.text()}")
        win.grab().save(f"{prefix}_5_arama.png")

    print(f"bellek: arayuz={rss_mb():.0f} MB", end="")
    try:
        pid = win.client._sp._proc.pid
        print(f", motor={rss_mb(pid):.0f} MB")
    except Exception:
        print()
    # motor cokmesi simulasyonu
    win.client._sp._proc.kill()
    r = pump(app, lambda: win.client._restarts > 0, 10)
    pump(app, lambda: win.client._sp.alive, 10)
    v.cache.clear()
    v._schedule()
    n0 = v.stats["tiles_received"]
    ok2 = pump(app, lambda: v.stats["tiles_received"] > n0, 15)
    print(f"motor cokertme sonrasi toparlanma: {'EVET' if ok2 else 'HAYIR'}")
    win.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
