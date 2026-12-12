"""Ceviriyi PDF'e yerlestirir: orijinal metni siler, Turkce metni ayni kutuya sigdirarak yazar."""
from __future__ import annotations

import os
import re

import pymupdf

FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "fonts")
FONTSET = {"light": "Inter-Light.otf", "regular": "Inter-Regular.otf", "medium": "Inter-SemiBold.otf",
           "bold": "Inter-Bold.otf"}

BULLETS = ("•", "●", "·", "▪", "■", "○", "◦")

def rgb(c):
    return ((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255)

def tokenize(text, nstyles):
    """<k>..</k> etiketlerini ayristir -> [(kelime, stil_idx)] ve satir sonu isaretleri (None)."""
    toks = []
    cur = 0
    stack = [0]
    pos = 0
    for m in re.finditer(r"<(/?)(\d+)>|\n", text):
        chunk = text[pos:m.start()]
        for w in re.findall(r"\S+|\s+", chunk):
            toks.append((w, stack[-1]))
        if m.group(0) == "\n":
            toks.append(("\n", stack[-1]))
        elif m.group(1) == "":
            stack.append(min(int(m.group(2)), nstyles - 1))
        else:
            if len(stack) > 1: stack.pop()
        pos = m.end()
    for w in re.findall(r"\S+|\s+", text[pos:]):
        toks.append((w, stack[-1]))
    return toks

class Fonts:
    def __init__(self):
        self.paths = {k: os.path.join(FONT_DIR, v) for k, v in FONTSET.items()}
        self.cache = {}

    def get(self, weight):
        p = self.paths.get(weight, self.paths["regular"])
        if p not in self.cache:
            self.cache[p] = pymupdf.Font(fontfile=p)
        return self.cache[p]

def layout(toks, styles, fonts, size, width, align, hang, first_bullet):
    """Kelimeleri satirlara boler. Donus: satirlar = [[(kelime, stil, genislik)...]], satir_genislikleri"""
    def wlen(w, st):
        f = fonts.get(styles[st]["weight"])
        return f.text_length(w, fontsize=size)
    lines, cur, curw = [], [], 0.0
    indent = 0.0
    def push():
        nonlocal cur, curw
        # sondaki bosluklari at
        while cur and cur[-1][0].isspace():
            curw -= cur[-1][2]; cur = cur[:-1]
        lines.append((cur, curw)); cur, curw = [], 0.0
    for w, st in toks:
        if w == "\n":
            push(); continue
        if w.isspace():
            if cur:
                cw = wlen(" ", st); cur.append((" ", st, cw)); curw += cw
            continue
        ww = wlen(w, st)
        avail = width - (hang if lines else 0)
        if cur and curw + ww > avail + 0.01:
            push()
        cur.append((w, st, ww)); curw += ww
    if cur:
        push()
    return lines

def place_unit(page, writers, unit, tr_text, merged, fonts, report, others):
    styles = unit["styles"]
    toks = tokenize(tr_text, len(styles))
    if not any(not t[0].isspace() for t in toks):
        return
    boxes = [pymupdf.Rect(b) for u in merged for b in u["line_bboxes"]]
    bb = pymupdf.Rect(boxes[0])
    for b in boxes[1:]:
        bb |= b
    x0, y0, x1, y1 = bb
    width = x1 - x0
    orig_lines = sum(u["nlines"] for u in merged)
    base_size = styles[0]["size"]
    align = unit["align"]
    if len(boxes) > 1:
        lx0 = [b.x0 for b in boxes]; lx1 = [b.x1 for b in boxes]
        lc = [(b.x0 + b.x1) / 2 for b in boxes]
        if max(lx0) - min(lx0) < 3: align = "left"
        elif max(lc) - min(lc) < 3: align = "center"
        elif max(lx1) - min(lx1) < 3: align = "right"
    lead_ratio = 1.25
    if unit.get("lead") and base_size:
        lead_ratio = unit["lead"] / base_size
    elif len(boxes) > 1:
        ys = sorted(b.y0 for b in boxes)
        lead_ratio = (ys[-1] - ys[0]) / (len(ys) - 1) / base_size if len(ys) > 1 else 1.25
    lead_ratio = max(1.05, min(lead_ratio, 2.2))
    bullet = tr_text.lstrip().startswith(BULLETS)

    # komsu metinler (kendi birimlerimiz haric)
    mine = {u["id"] for u in merged}
    obst = [pymupdf.Rect(o["bbox"]) for o in others if o["id"] not in mine]
    if orig_lines == 1 and align == "center":
        # sutun arkadaslariyla ayni x0'a sahipse tesadufen ortalanmistir -> sola hizala
        if any(abs(o.x0 - x0) < 1.5 for o in obst):
            align = "left"

    def free_right():
        lim = page.rect.width - 14
        for o in obst:
            ov = min(o.y1, y1) - max(o.y0, y0)
            if ov > 0.3 * (y1 - y0) and o.x0 >= x1 - 1:
                lim = min(lim, o.x0 - 5)
        return max(0.0, lim - x1)
    def free_left():
        lim = 14.0
        for o in obst:
            ov = min(o.y1, y1) - max(o.y0, y0)
            if ov > 0.3 * (y1 - y0) and o.x1 <= x0 + 1:
                lim = max(lim, o.x1 + 5)
        return max(0.0, x0 - lim)

    ex_l = ex_r = 0.0
    if orig_lines == 1:
        if align == "left":
            ex_r = min(free_right(), 0.45 * width)
        elif align == "right":
            ex_l = min(free_left(), 0.45 * width)
        else:
            e = min(free_left(), free_right(), 0.25 * width)
            ex_l = ex_r = e
    X0 = x0 - ex_l
    W = width + ex_l + ex_r

    def build(size, nmax, w):
        hang = 0.0
        if bullet:
            hang = fonts.get(styles[0]["weight"]).text_length("• ", fontsize=size)
        lines = layout(toks, styles, fonts, size, w, align, hang, bullet)
        return lines, hang

    def collides(size, lines, hang, w):
        lead = size * lead_ratio
        by = merged[0]["first_origin"][1]
        top = by - size
        bot = by + (len(lines) - 1) * lead + 0.28 * size
        mw = max(lw for _, lw in lines)
        if align == "center":
            xa, xb = X0 + (w - mw) / 2, X0 + (w + mw) / 2
        elif align == "right":
            xa, xb = X0 + w - mw, X0 + w
        else:
            xa, xb = X0, X0 + max(mw, 1)
        me = pymupdf.Rect(xa, top + 0.15 * size, xb, bot)
        for o in obst:
            r = pymupdf.Rect(o.x0 + 0.5, o.y0 + 0.5, o.x1 - 0.5, o.y1 - 0.5)
            if r.intersects(me) and (r & me).get_area() > 0.12 * me.get_area() * 0.2:
                return True
        return False

    chosen = None
    # a) ayni satir sayisi, kutu genisletilmis, olcek >= 0.80
    for extra in (0, 1):
        s_ = 1.0
        while s_ >= 0.80 - 1e-9:
            size = base_size * s_
            lines, hang = build(size, orig_lines + extra, W)
            if len(lines) <= orig_lines + extra and not (extra and collides(size, lines, hang, W)):
                chosen = (size, lines, hang); break
            s_ -= 0.02
        if chosen: break
    # b) daha fazla kuculme
    if not chosen:
        s_ = 0.78
        while s_ >= 0.62 - 1e-9:
            size = base_size * s_
            lines, hang = build(size, orig_lines, W)
            if len(lines) <= orig_lines:
                chosen = (size, lines, hang); break
            s_ -= 0.02
    if not chosen:
        size = base_size * 0.62
        lines, hang = build(size, orig_lines, W)
        chosen = (size, lines, hang)
        report.append(f"{unit['id']}: SIGMADI ({len(lines)} satir / {orig_lines})")
    size, lines, hang = chosen
    if len(lines) > orig_lines:
        report.append(f"{unit['id']}: +{len(lines)-orig_lines} satir, olcek={size/base_size:.2f}")
    elif size / base_size < 0.8:
        report.append(f"{unit['id']}: kucultuldu olcek={size/base_size:.2f}")

    lead = size * lead_ratio
    by = merged[0]["first_origin"][1]
    for li, (words, lw) in enumerate(lines):
        indent = hang if li > 0 else 0.0
        if align == "center":
            x = X0 + (W - lw) / 2
        elif align == "right":
            x = X0 + W - lw
        else:
            x = X0 + indent
        y = by + li * lead
        for w, st, ww in words:
            if not w.isspace():
                stl = styles[st]
                tw = writers.setdefault(stl["color"], pymupdf.TextWriter(page.rect))
                tw.append((x, y), w, font=fonts.get(stl["weight"]), fontsize=size)
            x += ww


def apply_translations(doc, units, translations, progress=None):
    """doc'u yerinde degistirir. translations: {birim_id | 'id1+id2': metin}. Donus: uyari listesi."""
    byid = {u["id"]: u for u in units}
    fonts = Fonts()
    report = []
    by_page = {}
    for key, text in translations.items():
        ids = key.split("+")
        missing = [i for i in ids if i not in byid]
        if missing:
            report.append(f"{key}: bilinmeyen id")
            continue
        us = [byid[i] for i in ids]
        by_page.setdefault(us[0]["page"], []).append((us, text))
    pages = sorted(by_page)
    for n, pno in enumerate(pages):
        items = by_page[pno]
        page = doc[pno]
        for us, text in items:
            if any(u["rotated"] for u in us):
                report.append(f"{us[0]['id']}: dondurulmus metin atlandi")
                continue
            for u in us:
                for lb in u["line_bboxes"]:
                    r = pymupdf.Rect(lb)
                    r = pymupdf.Rect(r.x0 + 0.4, r.y0 + 0.8, r.x1 - 0.4, r.y1 - 0.8)
                    page.add_redact_annot(r, fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        writers = {}
        page_units = [u for u in units if u["page"] == pno]
        for us, text in items:
            if any(u["rotated"] for u in us):
                continue
            place_unit(page, writers, us[0], text, us, fonts, report, page_units)
        for col, tw in writers.items():
            tw.write_text(page, color=rgb(col))
        if progress:
            progress((n + 1) / len(pages), f"Sayfa {pno + 1}")
    return report
