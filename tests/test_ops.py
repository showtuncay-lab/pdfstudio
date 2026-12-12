import pymupdf
import pytest

from pdfstudio.core import ops
from pdfstudio.core.ranges import format_ranges, parse_range_groups, parse_ranges


def make_doc(n=6, toc=True):
    d = pymupdf.open()
    for i in range(n):
        pg = d.new_page(width=300 + i, height=400)         # genislik sayfayi tanimlar
        pg.insert_text((30, 60), f"S{i + 1}", fontsize=20)
    if toc:
        d.set_toc([[1, "A", 1], [1, "B", 3], [2, "B1", 4]])
    return d


def widths(d):
    return [int(p.rect.width) for p in d]


def test_parse_ranges():
    assert parse_ranges("1-3, 5", 10) == [0, 1, 2, 4]
    assert parse_ranges("8-", 10) == [7, 8, 9]
    assert parse_ranges("-2", 10) == [0, 1]
    assert parse_ranges("3,3,1", 10) == [2, 0]                 # tekrar atilir, sira korunur
    assert parse_ranges("son", 10) == [9]
    assert parse_ranges("5-son", 7) == [4, 5, 6]
    for bad in ("0", "11", "a", "5-3", ""):
        with pytest.raises(ValueError):
            parse_ranges(bad, 10)
    assert parse_range_groups("1-3, 4-10, 11-", 12) == [[0, 1, 2], list(range(3, 10)), [10, 11]]


def test_format_ranges():
    assert format_ranges([0, 1, 2, 4]) == "1-3, 5"
    assert format_ranges([5]) == "6"
    assert format_ranges([]) == ""


def test_rotate_undo_redo():
    d = make_doc()
    h = ops.History()
    h.do(ops.Rotate([1, 3], 90), d)
    assert [d[i].rotation for i in range(6)] == [0, 90, 0, 90, 0, 0]
    h.do(ops.Rotate([1], 90), d)
    assert d[1].rotation == 180
    h.undo(d)
    assert d[1].rotation == 90
    h.undo(d)
    assert d[1].rotation == 0 and d[3].rotation == 0
    h.redo(d)
    assert d[1].rotation == 90
    h.do(ops.Rotate([0], -90), d)
    assert d[0].rotation == 270


def test_delete_undo_restores_pages_order_and_toc():
    d = make_doc()
    toc0 = d.get_toc()
    h = ops.History()
    h.do(ops.Delete([1, 3]), d)
    assert widths(d) == [300, 302, 304, 305]
    h.undo(d)
    assert widths(d) == [300, 301, 302, 303, 304, 305]
    assert d.get_toc() == toc0
    h.redo(d)
    assert widths(d) == [300, 302, 304, 305]


def test_cannot_delete_all_or_invalid():
    d = make_doc(3)
    h = ops.History()
    with pytest.raises(ops.OpError):
        h.do(ops.Delete([0, 1, 2]), d)
    with pytest.raises(ops.OpError):
        h.do(ops.Delete([9]), d)
    assert d.page_count == 3 and not h.dirty and not h.undo_stack


def test_reorder_and_inverse():
    d = make_doc()
    h = ops.History()
    order = [2, 3, 0, 1, 4, 5]
    cmd = h.do(ops.Reorder(order, moved=[2, 3]), d)
    assert widths(d) == [302, 303, 300, 301, 304, 305]
    assert cmd.hint_do() == [0, 1]                 # tasinanlar yeni konumlarinda
    toc = d.get_toc()
    assert toc[1][2] == 1 and toc[2][2] == 2       # "B" (eski sayfa 3) artik 1. sayfada, "B1" (eski 4) 2.
    h.undo(d)
    assert widths(d) == [300, 301, 302, 303, 304, 305]
    assert d.get_toc()[1][2] == 3


def test_reorder_validates_stale_order():
    d = make_doc(4)
    with pytest.raises(ops.OpError):
        ops.History().do(ops.Reorder([0, 1, 2]), d)


def test_insert_file_blank_and_undo(tmp_path):
    src = make_doc(3, toc=False)
    for i, p in enumerate(src):
        p.set_rotation(90 * (i % 2))
    sp = str(tmp_path / "kaynak.pdf")
    src.save(sp)
    d = make_doc(4, toc=False)
    h = ops.History()
    c = h.do(ops.InsertFile(sp, at=2, src_pages=[2, 0]), d)
    assert d.page_count == 6
    assert widths(d)[2:4] == [302, 300] or [int(d[i].mediabox.width) for i in (2, 3)] == [302, 300]
    assert c.hint_do() == [2, 3]
    h.do(ops.InsertBlank(0, 200, 100), d)
    assert d.page_count == 7 and d[0].rect.width in (200.0,)
    h.undo(d)
    h.undo(d)
    assert d.page_count == 4 and widths(d) == [300, 301, 302, 303]
    h.redo(d)
    assert d.page_count == 6


def test_insert_file_errors(tmp_path):
    d = make_doc(2, toc=False)
    with pytest.raises(ops.OpError):
        ops.History().do(ops.InsertFile(str(tmp_path / "yok.pdf"), 0), d)
    p = str(tmp_path / "k.pdf")
    make_doc(2, toc=False).save(p)
    with pytest.raises(ops.OpError):
        ops.History().do(ops.InsertFile(p, 0, src_pages=[5]), d)
    assert d.page_count == 2


def test_dirty_tracking():
    d = make_doc()
    h = ops.History()
    assert not h.dirty
    h.do(ops.Rotate([0], 90), d)
    assert h.dirty
    h.mark_clean()
    assert not h.dirty
    h.undo(d)
    assert h.dirty                                 # kaydedilmisin gerisine gidildi
    h.redo(d)
    assert not h.dirty                             # tekrar kaydedilmis durumda
    h.undo(d)
    h.do(ops.Rotate([1], 90), d)                   # dallanma -> kaydedilmis duruma donulemez
    assert h.dirty
    h.undo(d)
    assert h.dirty


def test_serialization_roundtrip():
    cmds = [ops.Rotate([1, 2], 270), ops.Delete([3]), ops.Reorder([1, 0], [1]),
            ops.InsertFile("x.pdf", 1, [0, 2], "pw"), ops.InsertBlank(2, 100, 200)]
    for c in cmds:
        c2 = ops.from_dict(c.to_dict())
        assert c2.to_dict() == c.to_dict()
    with pytest.raises(ops.OpError):
        ops.from_dict({"type": "zzz"})
    with pytest.raises(ops.OpError):
        ops.from_dict({"type": "rotate", "pages": [0], "yanlis": 1})


def test_move_order():
    assert ops.move_order(6, [1], 4) == [0, 2, 3, 1, 4, 5]
    assert ops.move_order(6, [4, 5], 0) == [4, 5, 0, 1, 2, 3]
    assert ops.move_order(6, [0, 1], 6) == [2, 3, 4, 5, 0, 1]
    assert ops.move_order(6, [2], 2) == list(range(6))          # yerinde
    assert ops.move_order(6, [2], 3) == list(range(6))          # hemen sonrasi = yerinde
    assert ops.move_order(6, [1, 3], 2) == [0, 1, 3, 2, 4, 5]
    d = make_doc()
    h = ops.History()
    o = ops.move_order(6, [1, 3], 5)
    h.do(ops.Reorder(o, [1, 3]), d)
    assert widths(d) == [300, 302, 304, 301, 303, 305]


def test_markup_add_undo_redo_save(tmp_path):
    d = make_doc(3, toc=False)
    h = ops.History()
    r = d[0].search_for("S1")[0]
    c = h.do(ops.AddMarkup("highlight", 0, [[r.x0, r.y0, r.x1, r.y1]]), d)
    assert len(list(d[0].annots())) == 1
    assert d[0].get_text("words")[0][4] == "S1"
    h.do(ops.AddMarkup("underline", 0, [[r.x0, r.y0, r.x1, r.y1]]), d)
    h.do(ops.AddMarkup("strikeout", 1, [[10, 10, 50, 30]]), d)
    assert len(list(d[0].annots())) == 2 and len(list(d[1].annots())) == 1
    p = str(tmp_path / "m.pdf")
    d.save(p)
    d2 = pymupdf.open(p)
    assert len(list(d2[0].annots())) == 2          # kalici
    h.undo(d); h.undo(d)
    assert len(list(d[0].annots())) == 1 and len(list(d[1].annots())) == 0
    h.redo(d)
    assert len(list(d[0].annots())) == 2
    h.redo(d)
    assert len(list(d[1].annots())) == 1
    with pytest.raises(ops.OpError):
        h.do(ops.AddMarkup("highlight", 0, []), d)
    with pytest.raises(ops.OpError):
        ops.AddMarkup("zzz", 0, [[0, 0, 1, 1]])
    assert ops.from_dict(c.to_dict()).to_dict() == c.to_dict()


def _text_doc():
    d = pymupdf.open()
    pg = d.new_page(width=400, height=300)
    pg.insert_textbox(pymupdf.Rect(40, 40, 240, 120),
                      "Merhaba dunya bu uzun bir paragraf ornegidir ve birden fazla satira yayilir.",
                      fontsize=12)
    pg.insert_text((40, 200), "Baska blok", fontsize=12)
    pg.draw_rect(pymupdf.Rect(30, 150, 100, 170), fill=(1, 0, 0))
    return d


def test_find_textblock_and_edit_undo():
    from pdfstudio.core.server import find_textblock
    d = _text_doc()
    info = find_textblock(d[0], 60, 50)
    assert info and "Merhaba" in info["text"] and info["size"] == pytest.approx(12, abs=0.1)
    assert "\n" not in info["text"].replace("\n", "") and info["align"] == 0
    assert find_textblock(d[0], 380, 280) is None
    h = ops.History()
    before = d[0].get_text()
    cmd = h.do(ops.EditText(0, info["bbox"], "Şimdi çok güzel ığİş metin", info["size"], info["color"]), d)
    t = d[0].get_text()
    assert "Şimdi çok güzel ığİş metin" in t and "Merhaba" not in t and "Baska blok" in t
    assert len(d[0].get_drawings()) >= 1                  # cizim korundu
    h.undo(d)
    assert d[0].get_text() == before and d.page_count == 1
    h.redo(d)
    assert "Şimdi" in d[0].get_text()
    assert ops.from_dict(cmd.to_dict()).to_dict() == cmd.to_dict()


def test_edit_text_delete_and_overflow():
    d = _text_doc()
    from pdfstudio.core.server import find_textblock
    info = find_textblock(d[0], 60, 50)
    h = ops.History()
    h.do(ops.EditText(0, info["bbox"], "", info["size"]), d)
    assert "Merhaba" not in d[0].get_text()
    h.undo(d)
    big = "kelime " * 300
    with pytest.raises(ops.OpError):
        h.do(ops.EditText(0, info["bbox"], big, 40), d)
    assert "Merhaba" in d[0].get_text() and d.page_count == 1      # basarisiz islem belgeyi bozmadi


def test_add_text_undo():
    d = _text_doc()
    h = ops.History()
    before = d[0].get_text()
    h.do(ops.AddText(0, 200, 100, "Yeni not\nİkinci satır ğ", 14, (1, 0, 0), True), d)
    assert "Yeni not" in d[0].get_text() and "ğ" in d[0].get_text()
    h.undo(d)
    assert d[0].get_text() == before
    with pytest.raises(ops.OpError):
        h.do(ops.AddText(0, 200, 100, "  "), d)
    with pytest.raises(ops.OpError):
        h.do(ops.AddText(0, 399, 100, "x"), d)


def test_edit_text_mixed_bold_runs(tmp_path):
    import pymupdf
    from pdfstudio.core import ops
    d = pymupdf.open()
    pg = d.new_page()
    pg.insert_text((72, 100), "Merhaba dunya nasilsin", fontsize=12)
    cmd = ops.EditText(0, [70, 88, 250, 104], "Merhaba dunya nasilsin", 12, runs=[[0, 7]])
    cmd.do(d)
    fonts = {s["font"]: s["text"] for b in d[0].get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]}
    assert any("Bold" in f and "Merhaba" in t for f, t in fonts.items())
    assert any("Regular" in f and "dunya" in t for f, t in fonts.items())
    cmd.undo(d)
    assert "Merhaba" in d[0].get_text()
    assert ops.from_dict(cmd.to_dict()).runs == [[0, 7]]


def test_edit_text_styles_color_size():
    import pymupdf
    from pdfstudio.core import ops
    d = pymupdf.open()
    pg = d.new_page()
    pg.insert_text((72, 100), "Merhaba dunya nasilsin", fontsize=12)
    st = [[0, 7, True, [0, 0, 0], 12], [7, 8, False, [0, 0, 0], 12], [8, 13, False, [1, 0, 0], 20],
          [13, 22, False, [0, 0, 0], 12]]
    cmd = ops.EditText(0, [70, 88, 250, 104], "Merhaba dunya nasilsin", 12, styles=st)
    cmd.do(d)
    sp = [s for b in d[0].get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]]
    assert any(abs(s["size"] - 20) < 0.5 and s["color"] == 0xFF0000 for s in sp)
    assert any("Bold" in s["font"] for s in sp)
    assert ops.from_dict(cmd.to_dict()).styles == cmd.styles
    cmd.undo(d)
    assert "Merhaba" in d[0].get_text()
