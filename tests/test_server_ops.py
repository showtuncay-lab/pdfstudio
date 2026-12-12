import multiprocessing as mp
import os

import pymupdf
import pytest

from pdfstudio.core.server import serve


class Srv:
    def __init__(self):
        ctx = mp.get_context("spawn")
        self.req_r, self.req_w = ctx.Pipe(duplex=False)
        self.res_r, self.res_w = ctx.Pipe(duplex=False)
        self.proc = ctx.Process(target=serve, args=(self.req_r, self.res_w), daemon=True)
        self.proc.start()

    def send(self, *m):
        self.req_w.send(m)

    def wait(self, *kinds, timeout=20):
        while True:
            if not self.res_r.poll(timeout):
                raise TimeoutError(kinds)
            m = self.res_r.recv()
            if m[0] in kinds:
                return m

    def close(self):
        try:
            self.req_w.send(("quit",))
        except Exception:
            pass
        self.proc.join(5)
        if self.proc.is_alive():
            self.proc.kill()


@pytest.fixture
def srv():
    s = Srv()
    yield s
    s.close()


def mk(path, n=5):
    d = pymupdf.open()
    for i in range(n):
        pg = d.new_page(width=300 + i, height=400)
        pg.insert_text((30, 60), f"Sayfa {i + 1}", fontsize=20)
    d.set_toc([[1, "Bir", 1], [1, "Iki", 3]])
    d.save(str(path))
    d.close()
    return str(path)


def test_op_undo_redo_save(srv, tmp_path):
    p = mk(tmp_path / "a.pdf")
    srv.send("open", p, None)
    assert srv.wait("opened", "open_error")[0] == "opened"
    srv.send("op", {"type": "delete", "pages": [1]})
    m = srv.wait("doc_changed", "op_error")
    assert m[0] == "doc_changed" and m[1]["page_count"] == 4 and m[1]["dirty"] and m[1]["can_undo"]
    assert [round(s[0]) for s in m[1]["sizes"]] == [300, 302, 303, 304]
    srv.send("undo")
    m = srv.wait("doc_changed")
    assert m[1]["page_count"] == 5 and not m[1]["dirty"] and m[1]["can_redo"]
    srv.send("redo")
    assert srv.wait("doc_changed")[1]["page_count"] == 4
    srv.send("op", {"type": "rotate", "pages": [0], "delta": 90})
    srv.wait("doc_changed")
    srv.send("save")
    m = srv.wait("saved", "save_error")
    assert m[0] == "saved" and not m[1]["dirty"] and m[1]["can_undo"]
    d = pymupdf.open(p)
    assert d.page_count == 4 and d[0].rotation == 90
    d.close()
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]
    srv.send("undo")                                  # kayittan sonra da geri alinabilir
    m = srv.wait("doc_changed")
    assert m[1]["dirty"]
    srv.send("tiles", [(0, 1000, 0, 0)])
    assert srv.wait("tile", "tile_error")[0] == "tile"


def test_op_error_keeps_doc(srv, tmp_path):
    p = mk(tmp_path / "a.pdf", 3)
    srv.send("open", p, None)
    srv.wait("opened")
    srv.send("op", {"type": "delete", "pages": [0, 1, 2]})
    assert srv.wait("doc_changed", "op_error")[0] == "op_error"
    srv.send("op", {"type": "bogus"})
    assert srv.wait("doc_changed", "op_error")[0] == "op_error"
    srv.send("tiles", [(0, 1000, 0, 0)])
    assert srv.wait("tile", "tile_error")[0] == "tile"


def test_save_as_switches_path(srv, tmp_path):
    p = mk(tmp_path / "a.pdf")
    q = str(tmp_path / "b.pdf")
    srv.send("open", p, None)
    srv.wait("opened")
    srv.send("op", {"type": "insert_blank", "at": 0, "width": 100, "height": 100})
    srv.wait("doc_changed")
    srv.send("save_as", q)
    m = srv.wait("saved", "save_error")
    assert m[0] == "saved" and m[1]["changed_path"] and m[1]["path"] == q
    assert pymupdf.open(q).page_count == 6 and pymupdf.open(p).page_count == 5


def test_jobs(srv, tmp_path):
    p = mk(tmp_path / "a.pdf", 7)
    srv.send("open", p, None)
    srv.wait("opened")
    out = str(tmp_path / "x.pdf")
    srv.send("job", 1, "extract", {"ranges": "2-3, 7", "out": out})
    m = srv.wait("job_done", "job_error")
    assert m[0] == "job_done" and pymupdf.open(out).page_count == 3
    srv.send("job", 2, "split", {"mode": "every", "every": 3, "outdir": str(tmp_path / "s"), "stem": "a"})
    m = srv.wait("job_done", "job_error")
    assert m[0] == "job_done" and [pymupdf.open(f).page_count for f in m[2]["files"]] == [3, 3, 1]
    srv.send("job", 3, "split", {"mode": "bookmarks", "outdir": str(tmp_path / "s2"), "stem": "a"})
    m = srv.wait("job_done", "job_error")
    assert m[0] == "job_done" and [pymupdf.open(f).page_count for f in m[2]["files"]] == [2, 5]
    mo = str(tmp_path / "m.pdf")
    srv.send("job", 4, "merge", {"files": [p, out], "out": mo, "bookmarks": True})
    m = srv.wait("job_done", "job_error")
    assert m[0] == "job_done"
    md = pymupdf.open(mo)
    assert md.page_count == 10 and md.get_toc()[0][2] == 1
    srv.send("job", 5, "compress", {"preset": "medium", "out": str(tmp_path / "c.pdf")})
    m = srv.wait("job_done", "job_error")
    assert m[0] == "job_done" and pymupdf.open(str(tmp_path / "c.pdf")).page_count == 7
    srv.send("job", 6, "extract", {"ranges": "99", "out": out})
    assert srv.wait("job_done", "job_error")[0] == "job_error"
    srv.send("job", 7, "merge", {"files": [p, str(tmp_path / "yok.pdf")], "out": mo})
    assert srv.wait("job_done", "job_error")[0] == "job_error"
    assert pymupdf.open(mo).page_count == 10          # basarisiz birlestirme eski dosyayi bozmadi
