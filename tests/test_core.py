import time

import pymupdf
import pytest

from pdfstudio.core.cache import TileCache
from pdfstudio.core.client import ServerProcess
from pdfstudio.core.layout import GAP, MARGIN, TILE, PageLayout, clamp_zoom, tiles_for_region


# ---------------------------------------------------------------- yerlesim
def test_layout_positions_and_page_at():
    lay = PageLayout([(100, 200), (100, 200), (100, 400)], zoom=2.0)
    assert lay.tops[0] == MARGIN
    assert lay.tops[1] == MARGIN + 400 + GAP
    assert lay.page_at(0) == 0
    assert lay.page_at(lay.tops[1] + 1) == 1
    assert lay.page_at(10 ** 9) == 2
    assert lay.total_height == pytest.approx(lay.tops[2] + 800 + MARGIN)
    assert list(lay.visible_range(lay.tops[1] + 5, lay.tops[2] + 5)) == [1, 2]


def test_layout_update_sizes_chunk():
    lay = PageLayout([(10, 10)] * 5)
    lay.update_sizes(2, [(20, 30), (20, 30)])
    assert lay.sizes[2] == (20, 30) and lay.sizes[1] == (10, 10)
    assert lay.max_width == 20


def test_clamp_zoom():
    assert clamp_zoom(0.001) == 0.05
    assert clamp_zoom(99) == 16.0


def test_tiles_for_region_edges():
    # 1000x700 px sayfa -> 2x2 tile
    assert tiles_for_region(1.0, 1000, 700, 0, 0, 1000, 700) == [(0, 0), (1, 0), (0, 1), (1, 1)]
    # yalnizca ilk tile
    assert tiles_for_region(1.0, 1000, 700, 0, 0, TILE, TILE) == [(0, 0)]
    # sinirda tam TILE -> ikinci tile gelmemeli
    assert tiles_for_region(1.0, 1000, 700, 0, 0, TILE, 10) == [(0, 0)]
    # sayfa disi
    assert tiles_for_region(1.0, 1000, 700, 2000, 0, 3000, 100) == []


def test_cache_lru_budget():
    c = TileCache(max_bytes=100)
    c.put("a", 1, 40)
    c.put("b", 2, 40)
    c.get("a")              # a en yeni
    c.put("c", 3, 40)       # b atilmali
    assert "b" not in c and "a" in c and "c" in c
    assert c.bytes == 80


# ---------------------------------------------------------------- sunucu (gercek alt islem)
@pytest.fixture(scope="module")
def sample_pdf(tmp_path_factory):
    p = tmp_path_factory.mktemp("pdf") / "ornek.pdf"
    doc = pymupdf.open()
    for i in range(5):
        pg = doc.new_page(width=300 + i * 10, height=400)
        pg.insert_text((40, 60), f"Sayfa {i + 1} Toplanti Konusmalari ışığı şğİ", fontsize=14)
        if i == 2:
            pg.insert_text((40, 120), "gizli kelime", fontsize=14)
    doc.set_toc([[1, "Bolum 1", 1], [2, "Alt", 2], [1, "Bolum 2", 4]])
    doc.save(p)
    return str(p)


class Collector:
    def __init__(self):
        self.msgs = []

    def __call__(self, m):
        self.msgs.append(m)

    def wait(self, kind, timeout=15, n=1):
        t0 = time.time()
        while time.time() - t0 < timeout:
            found = [m for m in list(self.msgs) if m[0] == kind]
            if len(found) >= n:
                return found
            time.sleep(0.02)
        raise AssertionError(f"{kind} gelmedi; gelenler: {[m[0] for m in self.msgs]}")


@pytest.fixture()
def server():
    col = Collector()
    sp = ServerProcess(col)
    sp.start()
    yield sp, col
    sp.stop()


def test_open_and_sizes_and_toc(server, sample_pdf):
    sp, col = server
    sp.send(("open", sample_pdf, None))
    info = col.wait("opened")[0][1]
    assert info["page_count"] == 5
    assert info["first_size"] == (300.0, 400.0)
    assert [t[:3] for t in info["toc"]] == [(1, "Bolum 1", 0), (2, "Alt", 1), (1, "Bolum 2", 3)]
    sizes = col.wait("sizes")[0]
    assert sizes[1] == 1 and sizes[2][0] == (310.0, 400.0)


def test_tile_render_is_correct_size_and_not_blank(server, sample_pdf):
    sp, col = server
    sp.send(("open", sample_pdf, None))
    col.wait("opened")
    sp.send(("tiles", [(0, 1000, 0, 0)]))
    _, key, w, h, ox, oy, data = col.wait("tile")[0]
    assert key == (0, 1000, 0, 0)
    assert (ox, oy) == (0, 0)
    assert w == 300 and h == 400 and len(data) == w * h * 3
    assert any(b != 255 for b in data)          # metin cizilmis olmali


def test_tile_beyond_page_gives_error_not_crash(server, sample_pdf):
    sp, col = server
    sp.send(("open", sample_pdf, None))
    col.wait("opened")
    sp.send(("tiles", [(0, 1000, 9, 9), (0, 1000, 0, 0)]))
    col.wait("tile_error")
    col.wait("tile")


def test_latest_request_wins(server, sample_pdf):
    sp, col = server
    sp.send(("open", sample_pdf, None))
    col.wait("opened")
    many = [(0, 1000, 0, 0)] * 1 + [(1, 3000, tx, ty) for tx in range(3) for ty in range(3)]
    sp.send(("tiles", many))
    sp.send(("tiles", [(4, 1000, 0, 0)]))      # eskisini ezer
    time.sleep(1.0)
    tiles = [m for m in col.msgs if m[0] == "tile"]
    assert (4, 1000, 0, 0) in [m[1] for m in tiles]
    assert len(tiles) < 10                      # 10 istegin hepsi islenmemis olmali


def test_search_streams_hits(server, sample_pdf):
    sp, col = server
    sp.send(("open", sample_pdf, None))
    col.wait("opened")
    sp.send(("search", 7, "gizli kelime"))
    hits = col.wait("search_hits")[0]
    assert hits[1] == 7 and hits[2] == 2 and len(hits[3]) == 1
    done = col.wait("search_done")[0]
    assert done[2] == 1


def test_thumbnail(server, sample_pdf):
    sp, col = server
    sp.send(("open", sample_pdf, None))
    col.wait("opened")
    sp.send(("thumbs", [(1, 110, 150)]))
    _, pno, w, h, data = col.wait("thumb")[0]
    assert pno == 1 and w <= 110 and h <= 150 and len(data) == w * h * 3


def test_open_errors(server, tmp_path):
    sp, col = server
    sp.send(("open", str(tmp_path / "yok.pdf"), None))
    assert col.wait("open_error")[0][1] == "failed"
    bad = tmp_path / "bozuk.pdf"
    bad.write_bytes(b"bu pdf degil")
    col.msgs.clear()
    sp.send(("open", str(bad), None))
    assert col.wait("open_error")[0][1] == "failed"


def test_password_flow(server, sample_pdf, tmp_path):
    enc = str(tmp_path / "sifreli.pdf")
    d = pymupdf.open(sample_pdf)
    d.save(enc, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="1234", owner_pw="own")
    sp, col = server
    sp.send(("open", enc, None))
    assert col.wait("open_error")[0][1] == "password"
    col.msgs.clear()
    sp.send(("open", enc, "yanlis"))
    assert col.wait("open_error")[0][1] == "password"
    col.msgs.clear()
    sp.send(("open", enc, "1234"))
    assert col.wait("opened")[0][1]["page_count"] == 5


def test_damaged_pdf_is_repaired(server, sample_pdf, tmp_path):
    data = open(sample_pdf, "rb").read()
    broken = tmp_path / "kesik.pdf"
    broken.write_bytes(data[: int(len(data) * 0.85)] + b"\n%%EOF")   # xref'i kopar
    sp, col = server
    sp.send(("open", str(broken), None))
    t0 = time.time()
    while time.time() - t0 < 15:
        for m in col.msgs:
            if m[0] in ("opened", "open_error"):
                return          # coker yerine ya acildi ya duzgun hata verdi
        time.sleep(0.05)
    raise AssertionError("yanit yok")


def test_server_crash_is_reported(server, sample_pdf):
    sp, col = server
    sp.send(("open", sample_pdf, None))
    col.wait("opened")
    sp._proc.kill()
    col.wait("crashed")
    assert not sp.alive


def test_textblock_same_row_columns_and_runs():
    import pymupdf
    from pdfstudio.core.server import find_textblock
    d = pymupdf.open()
    pg = d.new_page(width=600, height=300)
    pg.insert_text((50, 100), "left column", fontsize=10)
    pg.insert_text((300, 100), "right column", fontsize=10)
    r = find_textblock(pg, 320, 97)
    assert r and r["text"].strip() == "right column"
    r = find_textblock(pg, 60, 97)
    assert r and r["text"].strip() == "left column"
