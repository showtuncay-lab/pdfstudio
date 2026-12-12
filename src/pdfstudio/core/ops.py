"""Geri alinabilir belge islemleri (komut deseni).

Komutlar dogrudan pymupdf.Document uzerinde calisir (sunucu isleminde). Qt'ye bagimli degildir.
Her komut: do(doc), undo(doc), to_dict()/from_dict(), label, hint_do/hint_undo (sonrasinda secilecek sayfalar).
"""
from __future__ import annotations

import itertools
import os
import uuid

import pymupdf

A4 = (595.276, 841.89)


class OpError(Exception):
    """Kullaniciya gosterilebilir islem hatasi."""


def _check_pages(doc, pages, name="Sayfa"):
    n = doc.page_count
    if not pages:
        raise OpError("Hiç sayfa seçilmedi.")
    for p in pages:
        if not isinstance(p, int) or p < 0 or p >= n:
            raise OpError(f"{name} {p + 1 if isinstance(p, int) else p} belgede yok (1–{n}).")


def _save_toc(doc):
    try:
        return doc.get_toc(simple=False)
    except Exception:
        return []


def _restore_toc(doc, toc):
    try:
        doc.set_toc(toc)
    except Exception:
        pass


class Command:
    type = "?"
    label = "İşlem"
    id = 0

    def do(self, doc): ...
    def undo(self, doc): ...
    def to_dict(self) -> dict: ...
    def hint_do(self) -> list[int]:
        return []

    def hint_undo(self) -> list[int]:
        return []


class Rotate(Command):
    type = "rotate"

    def __init__(self, pages, delta):
        self.pages = sorted(set(int(p) for p in pages))
        self.delta = int(delta) % 360
        if self.delta % 90:
            raise OpError("Döndürme 90'ın katı olmalı.")
        self.label = "Sayfaları döndür"

    def _rot(self, doc, d):
        _check_pages(doc, self.pages)
        for p in self.pages:
            pg = doc[p]
            pg.set_rotation((pg.rotation + d) % 360)

    def do(self, doc):
        self._rot(doc, self.delta)

    def undo(self, doc):
        self._rot(doc, -self.delta)

    def to_dict(self):
        return {"type": self.type, "pages": self.pages, "delta": self.delta}

    def hint_do(self):
        return self.pages

    hint_undo = hint_do


class Delete(Command):
    type = "delete"

    def __init__(self, pages):
        self.pages = sorted(set(int(p) for p in pages))
        self.label = "Sayfaları sil"
        self._stash = None
        self._toc = None
        self._after = []

    def do(self, doc):
        _check_pages(doc, self.pages)
        if len(self.pages) >= doc.page_count:
            raise OpError("Belgedeki tüm sayfalar silinemez.")
        self._toc = _save_toc(doc)
        stash = pymupdf.open()
        for p in self.pages:
            stash.insert_pdf(doc, from_page=p, to_page=p)
        doc.delete_pages(self.pages)
        self._stash = stash
        self._after = [min(self.pages[0], doc.page_count - 1)]

    def undo(self, doc):
        for k, p in enumerate(self.pages):
            doc.insert_pdf(self._stash, from_page=k, to_page=k, start_at=p)
        if self._toc:
            _restore_toc(doc, self._toc)

    def to_dict(self):
        return {"type": self.type, "pages": self.pages}

    def hint_do(self):
        return self._after

    def hint_undo(self):
        return self.pages


class Reorder(Command):
    """Tam bir permutasyon: order[yeni_konum] = eski_sayfa."""
    type = "reorder"

    def __init__(self, order, moved=None):
        self.order = [int(x) for x in order]
        self.moved = sorted(set(int(x) for x in (moved or [])))
        self.label = "Sayfaları taşı"
        self._toc = None

    def _validate(self, doc):
        n = doc.page_count
        if sorted(self.order) != list(range(n)):
            raise OpError("Sayfa sıralaması geçersiz (belge değişmiş olabilir).")

    def do(self, doc):
        self._validate(doc)
        self._toc = _save_toc(doc)
        doc.select(self.order)
        if self._toc:
            _restore_toc(doc, self._remap_toc(self._toc, self.order))

    @staticmethod
    def _remap_toc(toc, order):
        new_pos = {old: new for new, old in enumerate(order)}
        out = []
        for e in toc:
            e = list(e)
            if e[2] >= 1 and (e[2] - 1) in new_pos:
                e[2] = new_pos[e[2] - 1] + 1
            out.append(e)
        return out

    def undo(self, doc):
        inv = [0] * len(self.order)
        for new, old in enumerate(self.order):
            inv[old] = new
        doc.select(inv)
        if self._toc:
            _restore_toc(doc, self._toc)

    def to_dict(self):
        return {"type": self.type, "order": self.order, "moved": self.moved}

    def hint_do(self):
        new_pos = {old: new for new, old in enumerate(self.order)}
        return sorted(new_pos[m] for m in self.moved if m in new_pos)

    def hint_undo(self):
        return self.moved


class InsertFile(Command):
    type = "insert_file"

    def __init__(self, path, at, src_pages=None, password=None):
        self.path = path
        self.at = int(at)
        self.src_pages = None if src_pages is None else [int(p) for p in src_pages]
        self.password = password
        self.count = 0
        self.label = "Dosyadan sayfa ekle"

    def do(self, doc):
        if not 0 <= self.at <= doc.page_count:
            raise OpError("Ekleme konumu geçersiz.")
        try:
            src = pymupdf.open(self.path)
        except Exception as e:
            raise OpError(f"Dosya açılamadı: {self.path}\n{e}") from e
        try:
            if src.needs_pass and not (self.password and src.authenticate(self.password)):
                raise OpError(f"Dosya parola ile korunuyor: {self.path}")
            pages = self.src_pages if self.src_pages is not None else list(range(src.page_count))
            for p in pages:
                if p < 0 or p >= src.page_count:
                    raise OpError(f"Kaynak dosyada sayfa {p + 1} yok.")
            done = 0
            try:
                for k, p in enumerate(pages):
                    doc.insert_pdf(src, from_page=p, to_page=p, start_at=self.at + k)
                    done += 1
            except Exception as e:
                if done:
                    doc.delete_pages(list(range(self.at, self.at + done)))
                raise OpError(f"Sayfalar eklenemedi: {e}") from e
            self.count = done
        finally:
            src.close()

    def undo(self, doc):
        doc.delete_pages(list(range(self.at, self.at + self.count)))

    def to_dict(self):
        return {"type": self.type, "path": self.path, "at": self.at, "src_pages": self.src_pages,
                "password": self.password}

    def hint_do(self):
        return list(range(self.at, self.at + self.count))

    def hint_undo(self):
        return [max(0, self.at - 1)]


class InsertBlank(Command):
    type = "insert_blank"

    def __init__(self, at, width=A4[0], height=A4[1]):
        self.at = int(at)
        self.width = float(width)
        self.height = float(height)
        self.label = "Boş sayfa ekle"

    def do(self, doc):
        if not 0 <= self.at <= doc.page_count:
            raise OpError("Ekleme konumu geçersiz.")
        doc.new_page(pno=self.at, width=self.width, height=self.height)

    def undo(self, doc):
        doc.delete_pages([self.at])

    def to_dict(self):
        return {"type": self.type, "at": self.at, "width": self.width, "height": self.height}

    def hint_do(self):
        return [self.at]

    def hint_undo(self):
        return [max(0, self.at - 1)]


class AddMarkup(Command):
    """Metin isaretleme: vurgu / alti cizili / ustu cizili. Gelen rects sayfa uzayinda (pt)."""
    type = "markup"
    KINDS = {"highlight": (1.0, 0.92, 0.0), "underline": (0.1, 0.65, 0.25), "strikeout": (0.85, 0.15, 0.15)}
    LABELS = {"highlight": "Vurgula", "underline": "Altını çiz", "strikeout": "Üstünü çiz"}

    def __init__(self, kind, page, rects, color=None, uid=None):
        if kind not in self.KINDS:
            raise OpError("Bilinmeyen işaretleme türü.")
        self.kind = kind
        self.page = int(page)
        self.rects = [[float(v) for v in r] for r in rects]
        self.color = list(color) if color else list(self.KINDS[kind])
        self.uid = uid or f"pdfstudio-{uuid.uuid4().hex[:12]}"
        self.label = self.LABELS[kind]

    def do(self, doc):
        _check_pages(doc, [self.page])
        if not self.rects:
            raise OpError("İşaretlenecek metin seçilmedi.")
        pg = doc[self.page]
        quads = [pymupdf.Rect(*r) for r in self.rects]
        fn = {"highlight": pg.add_highlight_annot, "underline": pg.add_underline_annot,
              "strikeout": pg.add_strikeout_annot}[self.kind]
        a = fn(quads=quads)
        if a is None:
            raise OpError("İşaretleme eklenemedi.")
        a.set_colors(stroke=self.color)
        a.set_name(self.uid)
        a.update()

    def undo(self, doc):
        pg = doc[self.page]
        for a in pg.annots() or []:
            if a.info.get("name") == self.uid:
                pg.delete_annot(a)
                return

    def to_dict(self):
        return {"type": self.type, "kind": self.kind, "page": self.page, "rects": self.rects,
                "color": self.color, "uid": self.uid}

    def hint_do(self):
        return [self.page]

    hint_undo = hint_do


FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "fonts")
FONTS = {False: ("InterR", os.path.join(FONT_DIR, "Inter-Regular.otf")),
         True: ("InterB", os.path.join(FONT_DIR, "Inter-Bold.otf"))}


class _PageSnapshotCommand(Command):
    """Bir sayfanin icerigini degistiren komutlar icin ortak geri alma: sayfa kopyasi saklanir."""

    def _snapshot(self, doc, pno):
        self._snap = pymupdf.open()
        self._snap.insert_pdf(doc, from_page=pno, to_page=pno, annots=True, links=True)
        self._snap_page = pno

    def undo(self, doc):
        pno = self._snap_page
        toc = _save_toc(doc)
        doc.delete_page(pno)
        doc.insert_pdf(self._snap, from_page=0, to_page=0, start_at=pno, annots=True, links=True)
        if toc:
            _restore_toc(doc, toc)


class EditText(_PageSnapshotCommand):
    """Bir metin blogunu yeni metinle degistirir: eski metin silinir (gorsel/cizim korunur), yenisi yazilir."""
    type = "edit_text"
    label = "Metni düzenle"

    def __init__(self, page, bbox, text, size, color=(0, 0, 0), bold=False, align=0, rect=None, runs=None, styles=None):
        self.page = int(page)
        self.styles = [[int(a), int(b), bool(bo), [float(c) for c in col], float(sz)] for a, b, bo, col, sz in (styles or [])]
        self.runs = [[int(a), int(b)] for a, b in (runs or [])]   # kalin karakter araliklari [bas, son)
        self.bbox = [float(v) for v in bbox]
        self.text = str(text)
        self.size = float(size)
        self.color = [float(c) for c in color]
        self.bold = bool(bold)
        self.align = int(align)
        self.rect = [float(v) for v in (rect or bbox)]
        self.used_size = self.size
        self.label = "Metni düzenle"

    def do(self, doc):
        _check_pages(doc, [self.page])
        if self.size < 1 or self.size > 400:
            raise OpError("Yazı boyutu geçersiz.")
        pg = doc[self.page]
        self._snapshot(doc, self.page)
        try:
            self._apply(pg)
        except Exception:
            self.undo(doc)
            raise

    def _apply(self, pg):
        old = pymupdf.Rect(*self.bbox)
        # Komsu satirlari/nesneleri yemesin diye kutuyu hafifce daralt
        red = pymupdf.Rect(old.x0 + 0.4, old.y0 + 0.4, old.x1 - 0.4, old.y1 - 0.4)
        if red.is_empty:
            red = old
        pg.add_redact_annot(red)
        pg.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        text = self.text.strip("\n")
        if not text.strip():
            return                                    # bos metin = metni sil
        if self.styles or (self.runs and not self.bold):
            lead = len(self.text) - len(self.text.lstrip("\n"))
            base = (self.bold, tuple(self.color), self.size)
            sty = _char_styles(self.text, base, None if self.styles else self.runs, self.styles)
            sty = sty[lead:lead + len(text)]
            self.used_size = _write_mixed(pg, pymupdf.Rect(*self.rect), text, sty, self.align)
            return
        name, path = FONTS[self.bold]
        pg.insert_font(fontname=name, fontfile=path)
        rect = pymupdf.Rect(*self.rect)
        if "\n" not in text and rect.height < self.size * 1.9:
            # tek satirlik blok: yeni metin daha uzunsa kutuyu hizalamaya gore yana ac
            need = pymupdf.Font(fontfile=path).text_length(text, fontsize=self.size) + 2
            if need > rect.width:
                lim0, lim1 = pg.rect.x0 + 6, pg.rect.x1 - 6
                extra = need - rect.width
                if self.align == 1:
                    rect.x0, rect.x1 = max(lim0, rect.x0 - extra / 2), min(lim1, rect.x1 + extra / 2)
                elif self.align == 2:
                    rect.x0 = max(lim0, rect.x0 - extra)
                else:
                    rect.x1 = min(lim1, rect.x1 + extra)
        tall = pymupdf.Rect(rect.x0, rect.y0, rect.x1, max(rect.y1, pg.rect.y1 - 6))
        # insert_textbox sigmazsa HICBIR sey yazmaz (rc < 0) -> sirayla dene: kucult, sonra kutuyu uzat
        tries = []
        k = 0
        while self.size * 0.95 ** k >= self.size * 0.6:
            tries.append((rect, self.size * 0.95 ** k))
            k += 1
        tries += [(tall, self.size), (tall, self.size * 0.8), (tall, self.size * 0.6)]
        size = None
        for r, sz in tries:
            if pg.insert_textbox(r, text, fontname=name, fontsize=sz, color=tuple(self.color),
                                 align=self.align) >= 0:
                size = sz
                break
        if size is None:
            raise OpError("Metin sayfaya sığmadı; metni kısaltın veya yazı boyutunu küçültün.")
        self.used_size = size

    def to_dict(self):
        return {"type": self.type, "page": self.page, "bbox": self.bbox, "text": self.text, "size": self.size,
                "color": self.color, "bold": self.bold, "align": self.align, "rect": self.rect, "runs": self.runs, "styles": self.styles}

    def hint_do(self):
        return [self.page]

    hint_undo = hint_do


def _char_styles(text, base, runs=None, styles=None):
    """Her karakter icin (kalin, renk, boyut). base=(bold, color, size). styles: [[bas, son, kalin, renk, boyut]]."""
    out = [base] * len(text)
    for a, b in (runs or []):
        for i in range(max(0, a), min(len(text), b)):
            out[i] = (True, out[i][1], out[i][2])
    for st in (styles or []):
        a, b, bo, col, sz = st
        v = (bool(bo), tuple(float(c) for c in col), float(sz))
        for i in range(max(0, int(a)), min(len(text), int(b))):
            out[i] = v
    return out


_FONT_OBJ = {}


def _font(bold):
    if bold not in _FONT_OBJ:
        _FONT_OBJ[bold] = pymupdf.Font(fontfile=FONTS[bold][1])
    return _FONT_OBJ[bold]


def _mixed_tokens(text, sty):
    toks, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\n":
            toks.append(("n", [])); i += 1; continue
        if ch.isspace():
            j = i
            while j < n and text[j].isspace() and text[j] != "\n":
                j += 1
            toks.append(("s", [(text[i:j], sty[i])])); i = j; continue
        j, segs = i, []
        while j < n and not text[j].isspace():
            k = j
            while k < n and not text[k].isspace() and sty[k] == sty[j]:
                k += 1
            segs.append((text[j:k], sty[j])); j = k
        toks.append(("w", segs)); i = j
    return toks


def _mixed_layout(toks, k, width):
    """Satirlara boler. k = boyut carpani. Donus: [(ogeler, genislik, en_buyuk_boyut)]."""
    def wl(segs):
        return sum(_font(st[0]).text_length(t, fontsize=st[2] * k) for t, st in segs)

    def mx(items):
        return max((st[2] * k for _, segs, _w in items for _t, st in segs), default=0.0)
    lines, cur, curw = [], [], 0.0
    last = [10.0 * k]

    def push():
        nonlocal cur, curw
        while cur and cur[-1][0] == "s":
            curw -= cur[-1][2]; cur.pop()
        m = mx(cur) or last[0]
        last[0] = m
        lines.append((cur, curw, m)); cur, curw = [], 0.0
    for kind, segs in toks:
        if kind == "n":
            push(); continue
        w = wl(segs)
        if kind == "s":
            if cur:
                cur.append((kind, segs, w)); curw += w
            continue
        if cur and curw + w > width + 0.01:
            push()
        cur.append((kind, segs, w)); curw += w
    if cur or not lines:
        push()
    return lines


def _write_mixed(pg, rect, text, sty, align):
    """Kelime/harf bazinda kalin, renk ve boyut karisik metni kutuya yazar. Donus: kullanilan olcek * temel boyut."""
    toks = _mixed_tokens(text, sty)
    base = max((st[2] for st in sty), default=10.0)
    tall = pymupdf.Rect(rect.x0, rect.y0, rect.x1, max(rect.y1, pg.rect.y1 - 6))
    single = "\n" not in text and rect.height < base * 1.9
    if single:
        need = _mixed_layout(toks, 1.0, 1e6)[0][1] + 2
        if need > rect.width:
            lim0, lim1 = pg.rect.x0 + 6, pg.rect.x1 - 6
            extra = need - rect.width
            rect = pymupdf.Rect(rect)
            if align == 1:
                rect.x0, rect.x1 = max(lim0, rect.x0 - extra / 2), min(lim1, rect.x1 + extra / 2)
            elif align == 2:
                rect.x0 = max(lim0, rect.x0 - extra)
            else:
                rect.x1 = min(lim1, rect.x1 + extra)
    tries, i = [], 0
    while 0.95 ** i >= 0.6:
        tries.append((rect, 0.95 ** i)); i += 1
    tries += [(tall, 1.0), (tall, 0.8), (tall, 0.6)]
    for r, k in tries:
        lines = _mixed_layout(toks, k, r.width)
        if sum(m * 1.22 for _, _, m in lines) <= r.height + base * k * 0.25:
            break
    else:
        raise OpError("Metin sayfaya sığmadı; metni kısaltın veya yazı boyutunu küçültün.")
    writers = {}
    asc = _font(False).ascender
    top = r.y0
    for items, lw, m in lines:
        x = r.x0 + ((r.width - lw) / 2 if align == 1 else (r.width - lw) if align == 2 else 0)
        y = top + asc * m
        for _, segs, _w in items:
            for t, st in segs:
                f, sz = _font(st[0]), st[2] * k
                if t.strip():
                    tw = writers.setdefault(st[1], pymupdf.TextWriter(pg.rect))
                    up = (m - sz) * 0.85 if t.strip() in ("®", "™", "℠") else 0.0   # ust simge
                    tw.append((x, y - up), t, font=f, fontsize=sz)
                x += f.text_length(t, fontsize=sz)
        top += m * 1.22
    for col, tw in writers.items():
        tw.write_text(pg, color=col)
    return base * k


class AddText(_PageSnapshotCommand):
    """Sayfaya yeni metin kutusu ekler (sol-ust kose x,y)."""
    type = "add_text"
    label = "Metin ekle"

    def __init__(self, page, x, y, text, size=12, color=(0, 0, 0), bold=False, align=0):
        self.page = int(page)
        self.x, self.y = float(x), float(y)
        self.text = str(text)
        self.size = float(size)
        self.color = [float(c) for c in color]
        self.bold = bool(bold)
        self.align = int(align)

    def do(self, doc):
        _check_pages(doc, [self.page])
        text = self.text.strip("\n")
        if not text.strip():
            raise OpError("Metin boş.")
        if not 1 <= self.size <= 400:
            raise OpError("Yazı boyutu geçersiz.")
        pg = doc[self.page]
        name, path = FONTS[self.bold]
        font = pymupdf.Font(fontfile=path)
        lines = text.split("\n")
        width = max(font.text_length(ln, fontsize=self.size) for ln in lines) + 3
        maxw = pg.rect.x1 - 6 - self.x
        if maxw < 20:
            raise OpError("Buraya metin eklenemez (sayfa kenarına çok yakın).")
        width = min(width, maxw)
        height = self.size * 1.5 * (len(lines) + max(0, int(font.text_length(text, fontsize=self.size) / width)))
        rect = pymupdf.Rect(self.x, self.y, self.x + width, min(self.y + height, pg.rect.y1 - 4))
        self._snapshot(doc, self.page)
        try:
            pg.insert_font(fontname=name, fontfile=path)
            if pg.insert_textbox(rect, text, fontname=name, fontsize=self.size, color=tuple(self.color),
                                 align=self.align) < 0:
                raise OpError("Metin sayfaya sığmadı.")
        except Exception:
            self.undo(doc)
            raise

    def to_dict(self):
        return {"type": self.type, "page": self.page, "x": self.x, "y": self.y, "text": self.text,
                "size": self.size, "color": self.color, "bold": self.bold, "align": self.align}

    def hint_do(self):
        return [self.page]

    hint_undo = hint_do


REDACT_PATTERNS = {
    "email": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
    "phone": r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)\d{3}[\s.-]?\d{2}[\s.-]?\d{2}\b",
    "tckn": r"\b[1-9]\d{10}\b",
    "iban": r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,4})?\b",
}


class RedactTerms(Command):
    """Belirtilen metinleri/kaliplari KALICI olarak karartir (altindaki metin ve gorsel pikseller silinir)."""
    type = "redact"
    label = "Karart"

    def __init__(self, terms=(), patterns=(), pages=None):
        self.terms = [str(t) for t in terms if str(t).strip()]
        self.patterns = [str(x) for x in patterns]
        for x in self.patterns:
            if x not in REDACT_PATTERNS:
                raise OpError(f"Bilinmeyen kalıp: {x}")
        self.pages = None if pages is None else [int(p) for p in pages]
        self._snaps: dict[int, object] = {}
        self.count = 0
        self.touched: list[int] = []

    def do(self, doc):
        import re
        if not self.terms and not self.patterns:
            raise OpError("Karartılacak metin veya kalıp seçilmedi.")
        pages = self.pages if self.pages is not None else list(range(doc.page_count))
        _check_pages(doc, pages)
        found: dict[int, list] = {}
        for pno in pages:
            pg = doc[pno]
            rects = []
            strings = list(self.terms)
            if self.patterns:
                text = pg.get_text("text")
                for name in self.patterns:
                    strings += [m.group(0).strip() for m in re.finditer(REDACT_PATTERNS[name], text)]
            for st in dict.fromkeys(strings):
                if st:
                    rects += pg.search_for(st)
            if rects:
                found[pno] = rects
        if not found:
            raise OpError("Eşleşme bulunamadı.")
        self._snaps = {}
        try:
            for pno, rects in found.items():
                snap = pymupdf.open()
                snap.insert_pdf(doc, from_page=pno, to_page=pno, annots=True, links=True)
                self._snaps[pno] = snap
                pg = doc[pno]
                for r in rects:
                    pg.add_redact_annot(r, fill=(0, 0, 0))
                pg.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                    graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED)
        except Exception:
            self.undo(doc)
            raise
        self.count = sum(len(r) for r in found.values())
        self.touched = sorted(found)
        self.label = f"Karart ({self.count} yer)"

    def undo(self, doc):
        toc = _save_toc(doc)
        for pno in sorted(self._snaps):
            doc.delete_page(pno)
            doc.insert_pdf(self._snaps[pno], from_page=0, to_page=0, start_at=pno, annots=True, links=True)
        if toc:
            _restore_toc(doc, toc)

    def to_dict(self):
        return {"type": self.type, "terms": self.terms, "patterns": self.patterns, "pages": self.pages}

    def hint_do(self):
        return self.touched[:1]

    def hint_undo(self):
        return self.touched[:1]


_TYPES = {c.type: c for c in (Rotate, Delete, Reorder, InsertFile, InsertBlank, AddMarkup, EditText, AddText,
                              RedactTerms)}


def from_dict(d: dict) -> Command:
    d = dict(d)
    t = d.pop("type", None)
    cls = _TYPES.get(t)
    if cls is None:
        raise OpError(f"Bilinmeyen işlem: {t}")
    try:
        return cls(**d)
    except TypeError as e:
        raise OpError(f"İşlem parametreleri geçersiz: {e}") from e


class History:
    """Geri al / yinele yiginlari + 'kaydedilmemis degisiklik' takibi."""

    def __init__(self):
        self.undo_stack: list[Command] = []
        self.redo_stack: list[Command] = []
        self._ids = itertools.count(1)
        self.clean_id = 0

    @property
    def top_id(self) -> int:
        return self.undo_stack[-1].id if self.undo_stack else 0

    @property
    def dirty(self) -> bool:
        return self.top_id != self.clean_id

    def mark_clean(self):
        self.clean_id = self.top_id

    def do(self, cmd: Command, doc) -> Command:
        cmd.do(doc)                          # hata verirse hicbir sey degismez
        cmd.id = next(self._ids)
        if any(c.id == self.clean_id for c in self.redo_stack):
            self.clean_id = -1               # kaydedilmis duruma artik donulemez
        self.undo_stack.append(cmd)
        self.redo_stack.clear()
        return cmd

    def undo(self, doc) -> Command | None:
        if not self.undo_stack:
            return None
        cmd = self.undo_stack[-1]
        cmd.undo(doc)
        self.undo_stack.pop()
        self.redo_stack.append(cmd)
        return cmd

    def redo(self, doc) -> Command | None:
        if not self.redo_stack:
            return None
        cmd = self.redo_stack[-1]
        cmd.do(doc)
        self.redo_stack.pop()
        self.undo_stack.append(cmd)
        return cmd

    @property
    def undo_label(self) -> str | None:
        return self.undo_stack[-1].label if self.undo_stack else None

    @property
    def redo_label(self) -> str | None:
        return self.redo_stack[-1].label if self.redo_stack else None


from .pageorder import move_order  # noqa: E402,F401  (geriye uyumluluk)
