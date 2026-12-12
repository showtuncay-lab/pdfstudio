"""PDF sunucu islemi.

Tum PyMuPDF isi BU islemde yapilir (arayuz islemi PDF motoruna hic dokunmaz):
  * PyMuPDF cok parcacikli kullanim icin guvenli degildir -> tek islem, tek is dongusu
  * Bozuk bir PDF motoru cokertirse sadece bu islem olur; arayuz yeniden baslatir

Bu modul Qt IMPORT ETMEZ (spawn ile hizli acilsin).

Protokol (tuple mesajlar). Istemci -> sunucu:
  ("open", path, password)          ("close",)           ("quit",)
  ("tiles", [key, ...])             anahtar = (sayfa, olcek_milli, tx, ty); her istek listeyi YENIDEN YAZAR
  ("thumbs", [(sayfa, kutu_w, kutu_h), ...])             her istek listeyi yeniden yazar
  ("search", sid, metin)            ("search_cancel",)
  ("textblock", sayfa, x, y)        noktadaki metin blogu + bicimi
  ("words", sayfa)                  sayfadaki kelimeler (metin secme icin)
  ("op", komut_dict)                ("undo",)  ("redo",)         geri alinabilir sayfa islemleri (core/ops.py)
  ("save",)  ("save_as", yol)       kaydet (atomik; belge yeniden acilir, gecmis korunur)
  ("job", id, tur, params)          tur: extract | split | merge | compress  (is bitene kadar sunucu meshuldur)
Sunucu -> istemci:
  ("opened", info_dict) | ("open_error", kod, mesaj)  kod: "password" | "failed" | "empty"
  ("sizes", baslangic, [(w,h), ...])
  ("tile", key, w, h, ox, oy, bytes)  ("tile_error", key, mesaj)
  ("thumb", sayfa, w, h, bytes)
  ("doc_changed", dict)  ("op_error", mesaj)    dict: page_count,first_size,sizes|None,toc,dirty,can_undo,can_redo,undo_label,redo_label,select,label
  ("textblock", sayfa, dict | None)
  ("words", sayfa, [(x0,y0,x1,y1,metin,blok,satir,no), ...])
  ("saved", dict)  ("save_error", kod, mesaj)  kod: "locked" | "failed"
  ("job_progress", id, oran, metin)  ("job_done", id, sonuc_dict)  ("job_error", id, mesaj)
  ("search_hits", sid, sayfa, [(x0,y0,x1,y1), ...])   ("search_progress", sid, sayfa)  ("search_done", sid, toplam)
"""
from __future__ import annotations

import re
import os
from collections import OrderedDict

import pymupdf

from . import convert as convert_mod
from . import jobs as jobs_mod
from . import security as security_mod
from . import ops as ops_mod

TILE = 512
DL_CACHE_PAGES = 6
SIZE_CHUNK = 200
SEARCH_MAX_HITS = 5000

jobs_mod.JOBS.update(convert_mod.CONVERT_JOBS)
jobs_mod.JOBS.update(security_mod.SECURITY_JOBS)


def find_textblock(page, x, y, pad=2.0):
    d = page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_PRESERVE_WHITESPACE)
    best, barea = None, 1e18
    for b in d["blocks"]:
        if b.get("type") != 0 or not b.get("lines"):
            continue
        x0, y0, x1, y1 = b["bbox"]
        if x0 - pad <= x <= x1 + pad and y0 - pad <= y <= y1 + pad:
            area = (x1 - x0) * (y1 - y0)
            if area < barea:
                best, barea = b, area
    if best is None:
        return None
    lines = [ln for ln in best["lines"] if "".join(s["text"] for s in ln["spans"]).strip()]
    if not lines:
        return None
    bx0, by0, bx1, by1 = best["bbox"]
    # Sadece madde isareti ("•\t", "1.", "-") iceren satirlar ayri bir span/satir olarak
    # gelir; bunlari metne katma, sayfada oldugu gibi kalsin (balonun kendisi duzenlenmez).
    marker = re.compile(r"^\s*(?:[\u2022\u00b7\u25aa\u25cf\u25a0\u2023\u2043\u25e6\-\u2013\u2014*]|\(?\d{1,3}[.)]|\(?[a-zA-Z][.)])?\s*$")
    body = [ln for ln in lines if not marker.match("".join(s["text"] for s in ln["spans"]))]
    if body and len(body) < len(lines):
        lines = body
        bx0 = min(ln["bbox"][0] for ln in lines)
        by0 = min(ln["bbox"][1] for ln in lines)
        bx1 = max(ln["bbox"][2] for ln in lines)
        by1 = max(ln["bbox"][3] for ln in lines)
    # Ayni satirda yan yana duran ayri sutun metinleri tek blokta gelebilir: tiklanana en yakin olani sec.
    def _row_pick(ls):
        out = []
        for ln in ls:
            hh = ln["bbox"][3] - ln["bbox"][1]
            mates = [m for m in ls if m is not ln
                     and min(m["bbox"][3], ln["bbox"][3]) - max(m["bbox"][1], ln["bbox"][1]) > 0.5 * hh
                     and (m["bbox"][0] - ln["bbox"][2] > hh or ln["bbox"][0] - m["bbox"][2] > hh)]
            if not mates:
                out.append(ln)
                continue
            def dx(l):
                return 0 if l["bbox"][0] - pad <= x <= l["bbox"][2] + pad else min(abs(x - l["bbox"][0]), abs(x - l["bbox"][2]))
            if all(dx(ln) <= dx(m) for m in mates):
                out.append(ln)
        return out
    rows = _row_pick(lines)
    if rows and len(rows) < len(lines):
        lines = rows
        bx0 = min(ln["bbox"][0] for ln in lines)
        by0 = min(ln["bbox"][1] for ln in lines)
        bx1 = max(ln["bbox"][2] for ln in lines)
        by1 = max(ln["bbox"][3] for ln in lines)
    width = max(1e-3, bx1 - bx0)
    # Blok birden fazla paragraf/madde iceriyorsa tiklanan paragrafi ayir:
    # kisa biten satirdan veya buyuk bosluktan sonra yeni paragraf baslar.
    paras, cur = [], [lines[0]]
    for prev, ln in zip(lines, lines[1:]):
        sz = max((sp["size"] for sp in prev["spans"]), default=10)
        gap = ln["bbox"][1] - prev["bbox"][3]
        short = (prev["bbox"][2] - prev["bbox"][0]) < 0.86 * width
        ptxt = "".join(sp["text"] for sp in prev["spans"]).rstrip()
        ntxt = "".join(sp["text"] for sp in ln["spans"]).lstrip()
        # kisa satirdan sonra kucuk harfle devam ediyorsa ayni madde/paragraftir
        cont = bool(ntxt) and ntxt[0].islower() and ptxt[-1:] not in ".:;!?"
        if (short and not cont) or gap > 0.3 * sz:
            paras.append(cur)
            cur = []
        cur.append(ln)
    paras.append(cur)
    if len(paras) > 1:
        def dist(pl):
            y0, y1 = pl[0]["bbox"][1], pl[-1]["bbox"][3]
            return 0 if y0 - pad <= y <= y1 + pad else min(abs(y - y0), abs(y - y1))
        lines = min(paras, key=dist)
        bx0 = min(ln["bbox"][0] for ln in lines)
        bx1 = max(ln["bbox"][2] for ln in lines)
        by0 = lines[0]["bbox"][1]
        by1 = lines[-1]["bbox"][3]
        width = max(1e-3, bx1 - bx0)
        # tek satir paragrafta "kisa" olcutu anlamsiz: genislik kendisi
    # Devam satiri ayri PDF blogu olarak gelebilir (ayni sol hiza, ayni boyut, kucuk bosluk,
    # kucuk harfle devam): bunlari ayni paragrafa kat.
    def _isbold(sp):
        f = sp["font"].lower()
        return bool(sp["flags"] & 16) or any(k in f for k in ("bold", "black", "heavy", "semibold", "demi"))

    def _lbold(ln):
        return any(_isbold(sp) for sp in ln["spans"] if sp["text"].strip())

    def _lcol(ln):
        return next((sp["color"] for sp in ln["spans"] if sp["text"].strip()), 0)

    def _ltxt(ln):
        return "".join(sp["text"] for sp in ln["spans"])

    def _body(b):
        return [ln for ln in b.get("lines", []) if _ltxt(ln).strip() and not marker.match(_ltxt(ln))]

    others = [b for b in d["blocks"] if b.get("type") == 0 and b is not best and _body(b)]
    merged = False
    for _ in range(6):
        sz0 = max((sp["size"] for sp in lines[-1]["spans"]), default=10)
        t = _ltxt(lines[-1]).rstrip()
        hit = None
        if t and t[-1] not in ".:;!?":
            for b in others:
                f = _body(b)[0]
                n = _ltxt(f).lstrip()
                if (n and n[0].islower() and abs(f["bbox"][0] - lines[0]["bbox"][0]) <= 2
                        and abs(max(sp["size"] for sp in f["spans"]) - sz0) < 0.6
                        and _lbold(f) == _lbold(lines[-1]) and _lcol(f) == _lcol(lines[-1])
                        and -1 <= f["bbox"][1] - lines[-1]["bbox"][3] <= 1.2 * sz0):
                    hit = b
                    break
        if hit is None:
            break
        lines = lines + _body(hit)
        others.remove(hit)
        merged = True
    for _ in range(6):
        n = _ltxt(lines[0]).lstrip()
        sz0 = max((sp["size"] for sp in lines[0]["spans"]), default=10)
        hit = None
        if n and n[0].islower():
            for b in others:
                l = _body(b)[-1]
                t = _ltxt(l).rstrip()
                if (t and t[-1] not in ".:;!?" and abs(l["bbox"][0] - lines[0]["bbox"][0]) <= 2
                        and abs(max(sp["size"] for sp in l["spans"]) - sz0) < 0.6
                        and _lbold(l) == _lbold(lines[0]) and _lcol(l) == _lcol(lines[0])
                        and -1 <= lines[0]["bbox"][1] - l["bbox"][3] <= 1.2 * sz0):
                    hit = b
                    break
        if hit is None:
            break
        lines = _body(hit) + lines
        others.remove(hit)
        merged = True
    if merged:
        bx0 = min(ln["bbox"][0] for ln in lines)
        by0 = min(ln["bbox"][1] for ln in lines)
        bx1 = max(ln["bbox"][2] for ln in lines)
        by1 = max(ln["bbox"][3] for ln in lines)
        width = max(1e-3, bx1 - bx0)
    parts = []
    for i, ln in enumerate(lines):
        t = "".join(s["text"] for s in ln["spans"]).rstrip()
        parts.append(t)
    text, runs, styles = "", [], []
    for i, t in enumerate(parts):
        off, cnt = len(text), 0
        for sp in lines[i]["spans"]:
            seg = sp["text"]
            take = max(0, min(len(seg), len(t) - cnt))
            if take:
                col = sp["color"]
                st = [off + cnt, off + cnt + take, _isbold(sp),
                      [((col >> 16) & 255) / 255.0, ((col >> 8) & 255) / 255.0, (col & 255) / 255.0],
                      round(sp["size"], 1)]
                if styles and styles[-1][1] == st[0] and styles[-1][2:] == st[2:]:
                    styles[-1][1] = st[1]
                else:
                    styles.append(st)
            if take and _isbold(sp) and seg[:take].strip():
                if runs and runs[-1][1] == off + cnt:
                    runs[-1][1] = off + cnt + take
                else:
                    runs.append([off + cnt, off + cnt + take])
            cnt += len(seg)
        text += t
        if i < len(parts) - 1:
            lw = lines[i]["bbox"][2] - lines[i]["bbox"][0]
            if t.endswith("-") and len(t) > 1:
                continue                       # satir sonu tire: kelimeyi birlestir
            text += " " if lw >= 0.86 * width else "\n"
    # baskin span (en cok karakter)
    weight = {}
    for ln in lines:
        for s in ln["spans"]:
            key = (round(s["size"], 1), s["color"], bool(s["flags"] & 16) or "bold" in s["font"].lower())
            weight[key] = weight.get(key, 0) + len(s["text"].strip())
    (size, color, bold), _ = max(weight.items(), key=lambda kv: kv[1])
    rgb = ((color >> 16) & 255) / 255.0, ((color >> 8) & 255) / 255.0, (color & 255) / 255.0
    align = 0
    if len(lines) > 1:
        lefts = [ln["bbox"][0] for ln in lines]
        rights = [ln["bbox"][2] for ln in lines]
        centers = [(ln["bbox"][0] + ln["bbox"][2]) / 2 for ln in lines]
        if max(lefts) - min(lefts) <= 2:
            align = 0
        elif max(centers) - min(centers) <= 2:
            align = 1
        elif max(rights) - min(rights) <= 2:
            align = 2
    mixed = len(weight) > 1
    return {"bbox": (bx0, by0, bx1, by1), "text": text, "size": size, "color": rgb, "bold": bold,
            "align": align, "mixed": mixed, "font": lines[0]["spans"][0]["font"], "runs": runs,
            "styles": styles}


class _State:
    def __init__(self, res):
        self.res = res
        self.pymupdf = None
        self.doc = None
        self.wanted_tiles: list = []
        self.wanted_thumbs: list = []
        self.search = None          # dict(sid, text, next_page, total)
        self.scan_next = None
        self.dl: OrderedDict = OrderedDict()
        self.path = None
        self.password = None
        self.history = ops_mod.History()

    # ---------------------------------------------------------------
    def busy(self) -> bool:
        return bool(self.doc is not None and (
            self.wanted_tiles or self.wanted_thumbs or self.search or self.scan_next is not None))

    def send(self, msg):
        self.res.send(msg)

    # ---------------------------------------------------------------
    def handle(self, msg) -> bool:
        kind = msg[0]
        if kind == "quit":
            return False
        if kind == "open":
            self.do_open(msg[1], msg[2])
        elif kind == "close":
            self.close_doc()
        elif kind == "tiles":
            self.wanted_tiles = list(msg[1])
        elif kind == "thumbs":
            self.wanted_thumbs = list(msg[1])
        elif kind == "search":
            self.search = {"sid": msg[1], "text": msg[2], "next_page": 0, "total": 0}
        elif kind == "search_cancel":
            self.search = None
        elif kind == "textblock":
            self.send_textblock(msg[1], msg[2], msg[3])
        elif kind == "_test_hang":
            import time
            time.sleep(msg[1])
        elif kind == "words":
            self.send_words(msg[1])
        elif kind == "op":
            self.do_op(msg[1])
        elif kind == "undo":
            self.do_undo_redo(redo=False)
        elif kind == "redo":
            self.do_undo_redo(redo=True)
        elif kind == "save":
            self.do_save(None)
        elif kind == "save_as":
            self.do_save(msg[1])
        elif kind == "job":
            self.do_job(msg[1], msg[2], msg[3])
        return True

    def close_doc(self):
        self.wanted_tiles = []
        self.wanted_thumbs = []
        self.search = None
        self.scan_next = None
        self.dl.clear()
        self.history = ops_mod.History()
        if self.doc is not None:
            try:
                self.doc.close()
            except Exception:
                pass
            self.doc = None

    # ---------------------------------------------------------------
    def do_open(self, path, password):
        pm = self.pymupdf
        self.close_doc()
        try:
            doc = pm.open(path)
        except Exception as e:  # dosya yok / PDF degil / cok bozuk
            self.send(("open_error", "failed", str(e)))
            return
        try:
            if doc.needs_pass:
                if not password or not doc.authenticate(password):
                    doc.close()
                    self.send(("open_error", "password", "Belge parola ile korunuyor."))
                    return
            n = doc.page_count
            if n <= 0:
                doc.close()
                self.send(("open_error", "empty", "Belgede sayfa yok."))
                return
            first = doc[0].rect
            toc = []
            try:
                for ent in doc.get_toc(simple=False):
                    lvl, title, page = ent[0], ent[1], ent[2]
                    y = None
                    if len(ent) > 3 and isinstance(ent[3], dict):
                        to = ent[3].get("to")
                        if to is not None:
                            y = float(to.y)
                    toc.append((int(lvl), str(title), int(page) - 1, y))
            except Exception:
                toc = []
            info = {
                "path": path,
                "page_count": n,
                "first_size": (first.width, first.height),
                "metadata": dict(doc.metadata or {}),
                "toc": toc,
                "repaired": bool(getattr(doc, "is_repaired", False)),
                "encrypted": bool(doc.is_encrypted),
            }
        except Exception as e:
            self.send(("open_error", "failed", str(e)))
            return
        self.doc = doc
        self.path = path
        self.password = password
        self.scan_next = 1 if n > 1 else None
        self.send(("opened", info))

    # ---------------------------------------------------------------
    # Duzenleme: komutlar, geri al / yinele
    def send_textblock(self, pno, x, y):
        """Noktadaki metin blogunu ve baskin bicimini bul. Yanit: ("textblock", sayfa, dict | None)."""
        info = None
        try:
            if self.doc is not None and 0 <= pno < self.doc.page_count:
                info = find_textblock(self.doc[pno], x, y)
        except Exception:
            info = None
        self.send(("textblock", pno, info))

    def send_words(self, pno):
        if self.doc is None or not (0 <= pno < self.doc.page_count):
            return
        try:
            ws = [(w[0], w[1], w[2], w[3], w[4], w[5], w[6], w[7]) for w in self.doc[pno].get_text("words")]
        except Exception:
            ws = []
        self.send(("words", pno, ws))

    def _invalidate(self):
        self.wanted_tiles = []
        self.wanted_thumbs = []
        self.search = None
        self.dl.clear()
        self.scan_next = None

    def _toc_list(self):
        toc = []
        try:
            for ent in self.doc.get_toc(simple=False):
                y = None
                if len(ent) > 3 and isinstance(ent[3], dict) and ent[3].get("to") is not None:
                    y = float(ent[3]["to"].y)
                toc.append((int(ent[0]), str(ent[1]), int(ent[2]) - 1, y))
        except Exception:
            pass
        return toc

    def _changed(self, label, select):
        doc = self.doc
        self._invalidate()
        n = doc.page_count
        sizes = None
        if n <= 1000:
            sizes = [(doc[i].rect.width, doc[i].rect.height) for i in range(n)]
        else:
            self.scan_next = 1
        h = self.history
        first = doc[0].rect
        self.send(("doc_changed", {
            "page_count": n, "first_size": (first.width, first.height), "sizes": sizes,
            "toc": self._toc_list(), "dirty": h.dirty,
            "can_undo": bool(h.undo_stack), "can_redo": bool(h.redo_stack),
            "undo_label": h.undo_label, "redo_label": h.redo_label,
            "select": [p for p in select if 0 <= p < n], "label": label,
        }))

    def do_op(self, d):
        if self.doc is None:
            self.send(("op_error", "Açık belge yok."))
            return
        try:
            cmd = ops_mod.from_dict(d)
            self.history.do(cmd, self.doc)
        except ops_mod.OpError as e:
            self._recover_if_broken()
            self.send(("op_error", str(e)))
            return
        except Exception as e:
            self._recover_if_broken()
            self.send(("op_error", f"Beklenmeyen hata: {e}"))
            return
        self._changed(cmd.label, cmd.hint_do())

    def do_undo_redo(self, redo):
        if self.doc is None:
            self.send(("op_error", ""))
            return
        try:
            cmd = self.history.redo(self.doc) if redo else self.history.undo(self.doc)
        except Exception as e:
            self.send(("op_error", f"{'Yineleme' if redo else 'Geri alma'} başarısız: {e}"))
            return
        if cmd is None:
            self.send(("op_error", ""))          # istemcinin bekleyen isleme yanit almasi icin
            return
        self._changed(cmd.label, cmd.hint_do() if redo else cmd.hint_undo())

    def _recover_if_broken(self):
        # Komut yarida hata verdiyse belge yine de kullanilabilir olmali; sayfa sayisi degismis olabilir.
        try:
            self.doc.page_count
        except Exception:
            pass

    # ---------------------------------------------------------------
    # Kaydet
    def _reopen(self, path):
        doc = self.pymupdf.open(path)
        if doc.needs_pass:
            if not (self.password and doc.authenticate(self.password)):
                doc.close()
                raise RuntimeError("Kaydedilen dosya yeniden açılamadı (parola).")
        self.doc = doc

    def do_save(self, new_path):
        if self.doc is None:
            self.send(("save_error", "failed", "Açık belge yok."))
            return
        target = new_path or self.path
        try:
            tmp = jobs_mod.save_doc_to(self.doc, target)
        except ops_mod.OpError as e:
            self.send(("save_error", "failed", str(e)))
            return
        self.dl.clear()
        self.wanted_tiles = []
        self.wanted_thumbs = []
        self.search = None
        self.scan_next = None
        old_path = self.path
        self.doc.close()
        self.doc = None
        try:
            os.replace(tmp, target)
        except OSError as e:
            # Hedef kilitli (ornegin baska programda acik). Duzenlemeleri kaybetme: gecici dosyayi
            # destek belge olarak ac ve kullaniciya "Farkli kaydet" sec.
            try:
                self._reopen(tmp)
                self.history.clean_id = -2     # temiz degil
                self.send(("save_error", "locked", f"Dosya yazılamadı (başka bir program kullanıyor olabilir):\n{target}\n{e}"))
                self._changed("Kaydedilemedi", [])
            except Exception as e2:
                self.send(("save_error", "failed", f"Kaydedilemedi ve belge yeniden açılamadı: {e2}"))
            return
        try:
            self._reopen(target)
        except Exception as e:
            self.send(("save_error", "failed", f"Kaydedildi ancak yeniden açılamadı: {e}"))
            return
        self.path = target
        self.history.mark_clean()
        self.scan_next = None
        n = self.doc.page_count
        self.send(("saved", {"path": target, "changed_path": target != old_path, "page_count": n,
                             "dirty": False, "can_undo": bool(self.history.undo_stack),
                             "can_redo": bool(self.history.redo_stack),
                             "undo_label": self.history.undo_label, "redo_label": self.history.redo_label}))

    # ---------------------------------------------------------------
    # Isler
    def do_job(self, jid, kind, params):
        fn = jobs_mod.JOBS.get(kind)
        if fn is None:
            self.send(("job_error", jid, "Bilinmeyen iş."))
            return
        if kind not in jobs_mod.NO_DOC_JOBS and self.doc is None:
            self.send(("job_error", jid, "Açık belge yok."))
            return
        params = dict(params)
        if kind == "compress":
            try:
                params["before_size"] = os.path.getsize(self.path)
            except OSError:
                params["before_size"] = 0

        def progress(frac, text=""):
            self.send(("job_progress", jid, float(frac), text))

        try:
            res = fn(self.doc, params, progress)
        except ops_mod.OpError as e:
            self.send(("job_error", jid, str(e)))
            return
        except Exception as e:
            self.send(("job_error", jid, f"Beklenmeyen hata: {e}"))
            return
        self.send(("job_done", jid, res))

    # ---------------------------------------------------------------
    def work_once(self):
        if self.doc is None:
            return
        if self.wanted_tiles:
            key = self.wanted_tiles.pop(0)
            self.render_tile(key)
        elif self.search:
            self.search_step()
        elif self.wanted_thumbs:
            req = self.wanted_thumbs.pop(0)
            self.render_thumb(*req)
        elif self.scan_next is not None:
            self.scan_sizes()

    def _displaylist(self, pno):
        dl = self.dl.get(pno)
        if dl is not None:
            self.dl.move_to_end(pno)
            return dl
        page = self.doc[pno]
        dl = page.get_displaylist(annots=True)
        self.dl[pno] = dl
        while len(self.dl) > DL_CACHE_PAGES:
            self.dl.popitem(last=False)
        return dl

    def render_tile(self, key):
        pm = self.pymupdf
        pno, smilli, tx, ty = key
        try:
            s = smilli / 1000.0
            dl = self._displaylist(pno)
            r = dl.rect
            clip = pm.Rect(tx * TILE / s, ty * TILE / s, (tx + 1) * TILE / s, (ty + 1) * TILE / s) & r
            if clip.is_empty:
                self.send(("tile_error", key, "bos"))
                return
            pix = dl.get_pixmap(matrix=pm.Matrix(s, s), colorspace=pm.csRGB, alpha=False, clip=clip)
            self.send(("tile", key, pix.width, pix.height, pix.x, pix.y, pix.samples))
        except Exception as e:
            self.dl.pop(pno, None)
            self.send(("tile_error", key, str(e)))

    def render_thumb(self, pno, bw, bh):
        pm = self.pymupdf
        try:
            page = self.doc[pno]
            r = page.rect
            s = min(bw / r.width, bh / r.height)
            pix = page.get_pixmap(matrix=pm.Matrix(s, s), colorspace=pm.csRGB, alpha=False)
            self.send(("thumb", pno, pix.width, pix.height, pix.samples))
        except Exception:
            pass

    def scan_sizes(self):
        n = self.doc.page_count
        start = self.scan_next
        end = min(n, start + SIZE_CHUNK)
        out = []
        for i in range(start, end):
            try:
                r = self.doc[i].rect
                out.append((r.width, r.height))
            except Exception:
                out.append(out[-1] if out else (595.0, 842.0))
        self.send(("sizes", start, out))
        self.scan_next = end if end < n else None

    def search_step(self):
        s = self.search
        n = self.doc.page_count
        p = s["next_page"]
        if p >= n or s["total"] >= SEARCH_MAX_HITS:
            self.send(("search_done", s["sid"], s["total"]))
            self.search = None
            return
        try:
            hits = self.doc[p].search_for(s["text"])
        except Exception:
            hits = []
        if hits:
            rects = [(r.x0, r.y0, r.x1, r.y1) for r in hits]
            s["total"] += len(rects)
            self.send(("search_hits", s["sid"], p, rects))
        if p % 25 == 0:
            self.send(("search_progress", s["sid"], p))
        s["next_page"] = p + 1


def serve(req, res):
    """Alt islem giris noktasi. req: istek borusu (okuma ucu), res: yanit borusu (yazma ucu)."""
    import pymupdf
    try:
        pymupdf.TOOLS.mupdf_display_errors(False)
        pymupdf.TOOLS.mupdf_warnings(reset=True)
    except Exception:
        pass
    st = _State(res)
    st.pymupdf = pymupdf
    while True:
        try:
            busy = st.busy()
            while req.poll(0 if busy else None):
                msg = req.recv()
                if not st.handle(msg):
                    return
                busy = st.busy()
            st.work_once()
        except (EOFError, OSError, BrokenPipeError):
            return
