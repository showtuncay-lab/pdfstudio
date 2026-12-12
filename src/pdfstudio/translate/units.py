"""PDF'ten ceviri birimlerini (paragraflar) cikarir: metin, stil, konum."""
from __future__ import annotations

import re
import statistics

import pymupdf

BULLETS = ("•", "●", "·", "▪", "■", "○", "◦", "➢", "✓")

def weight_of(font, flags):
    n = font.lower()
    if any(k in n for k in ("black", "heavy", "extrabold")): return "bold"
    if any(k in n for k in ("semibold", "demibold", "semi")): return "bold"
    if "bold" in n or (flags & 16): return "bold"
    if "medium" in n: return "medium"
    if "light" in n or "thin" in n: return "light"
    return "regular"

def extract(doc, pages=None):
    """doc: acik pymupdf.Document. pages: 0 tabanli sayfa listesi | None (hepsi). Birim id: "sayfa.sira"."""
    units = []
    for pno in (pages if pages is not None else range(doc.page_count)):
        page = doc[pno]
        d = page.get_text("dict")
        uidx = 0
        # --- sayfa duzeyinde satir toplama ve paragraf gruplama ---
        all_lines = []
        for b in d["blocks"]:
            if b["type"] != 0:
                continue
            for l in b["lines"]:
                if "".join(s["text"] for s in l["spans"]).strip():
                    all_lines.append(l)

        def dom_size(l):
            c = {}
            for s in l["spans"]:
                c[round(s["size"], 1)] = c.get(round(s["size"], 1), 0) + len(s["text"].strip())
            return max(c, key=c.get)

        def last_weight(l):
            sp = [s for s in l["spans"] if s["text"].strip()]
            return weight_of(sp[-1]["font"], sp[-1]["flags"])

        def first_weight(l):
            sp = [s for s in l["spans"] if s["text"].strip()]
            return weight_of(sp[0]["font"], sp[0]["flags"])

        def ltext(l):
            return "".join(s["text"] for s in l["spans"]).strip()

        paras, cur = [], []
        for l in all_lines:
            brk = False
            if cur:
                prev = cur[-1]
                h = l["bbox"][3] - l["bbox"][1]
                pw = prev["bbox"][2] - prev["bbox"][0]
                lw = l["bbox"][2] - l["bbox"][0]
                gmax = max(x["bbox"][2] - x["bbox"][0] for x in cur)
                if ltext(l).startswith(BULLETS): brk = True
                elif abs(l["dir"][1]) > 0.01 or abs(prev["dir"][1]) > 0.01: brk = True
                elif (lambda gap, gl: (gap > (sorted(gl)[len(gl)//2]) * 1.5 + 1.5) if gl else gap > 1.0 * h)(
                        l["bbox"][1] - prev["bbox"][3],
                        [cur[i+1]["bbox"][1] - cur[i]["bbox"][3] for i in range(len(cur)-1)]): brk = True
                elif l["bbox"][1] < prev["bbox"][1] - 1: brk = True
                elif abs(dom_size(l) - dom_size(prev)) > 0.8: brk = True
                else:
                    ov = min(l["bbox"][2], prev["bbox"][2]) - max(l["bbox"][0], prev["bbox"][0])
                    if ov < 0.2 * min(pw, lw): brk = True
                    else:
                        dx0 = abs(l["bbox"][0] - prev["bbox"][0])
                        dc = abs((l["bbox"][0] + l["bbox"][2]) / 2 - (prev["bbox"][0] + prev["bbox"][2]) / 2)
                        bullet_group = ltext(cur[0]).startswith(BULLETS)
                        left_ok = dx0 <= 2.5
                        if bullet_group:
                            if len(cur) == 1:
                                left_ok = 0 <= l["bbox"][0] - prev["bbox"][0] <= 18
                            else:
                                left_ok = abs(l["bbox"][0] - cur[1]["bbox"][0]) <= 2.5
                        center_ok = dc <= 2.5
                        if not (left_ok or center_ok): brk = True
                        else:
                            is_center = center_ok and not left_ok
                            big = dom_size(prev) >= 15
                            if is_center:
                                if ltext(prev).endswith((".", ":", "!", "?")): brk = True
                            elif not big and pw < 0.7 * max(gmax, lw): brk = True
                            if not brk and ltext(prev).endswith(":") and first_weight(l) != last_weight(prev): brk = True
                            if not brk and not big:
                                ft, pt = ltext(l), ltext(prev)
                                if ft[:1].isupper() or ft[:1].isdigit():
                                    low = pt.lower()
                                    if pt and pt[-1] not in ".,:;!?-–—(/&" and not low.endswith((" and", " or", " of", " the", " to", " with", " for", " a", " in", " on", " by", " at", " is", " are")):
                                        brk = True
            if brk:
                paras.append(cur); cur = []
            cur.append(l)
        if cur:
            paras.append(cur)
        if True:
            for pl in paras:
                spans = [s for l in pl for s in l["spans"] if s["text"].strip() or s["text"]]
                rotated = any(abs(l["dir"][1]) > 0.01 for l in pl)
                # baskin stil: karakter sayisina gore
                wchars = {}
                for s in spans:
                    key = (weight_of(s["font"], s["flags"]), s["color"], round(s["size"], 1), s["font"])
                    wchars[key] = wchars.get(key, 0) + len(s["text"].strip())
                RANK = {'light': 0, 'regular': 1, 'medium': 2, 'bold': 3}
                dom = min(wchars, key=lambda k: (RANK[k[0]], -wchars[k]))
                styles = [{"weight": dom[0], "color": dom[1], "size": dom[2], "font": dom[3]}]
                def sid(s):
                    st = {"weight": weight_of(s["font"], s["flags"]), "color": s["color"], "size": round(s["size"], 1), "font": s["font"]}
                    if st["weight"] == dom[0] and st["color"] == dom[1]:
                        return 0
                    for i, x in enumerate(styles):
                        if x["weight"] == st["weight"] and x["color"] == st["color"]:
                            return i
                    styles.append(st); return len(styles) - 1
                # metin kur
                text = ""
                for li, l in enumerate(pl):
                    segs = []
                    for s in l["spans"]:
                        segs.append((sid(s), s["text"]))
                    line_txt = ""
                    for k, t in segs:
                        line_txt += (f"<{k}>{t}</{k}>" if k else t)
                    line_txt = line_txt.rstrip()
                    if text:
                        text += " " if not text.endswith("-") else ""
                    text += line_txt
                text = re.sub(r"</(\d+)><\1>", "", text)  # bitisik ayni stil
                text = re.sub(r"\s+", " ", text).strip()
                x0 = min(l["bbox"][0] for l in pl); y0 = min(l["bbox"][1] for l in pl)
                x1 = max(l["bbox"][2] for l in pl); y1 = max(l["bbox"][3] for l in pl)
                # hizalama
                align = "left"
                if len(pl) > 1:
                    lx0 = [l["bbox"][0] for l in pl]; lx1 = [l["bbox"][2] for l in pl]
                    lc = [(a + c) / 2 for a, c in zip(lx0, lx1)]
                    if max(lx0) - min(lx0) < 2.5: align = "left"
                    elif max(lc) - min(lc) < 2.5: align = "center"
                    elif max(lx1) - min(lx1) < 2.5: align = "right"
                else:
                    c = (x0 + x1) / 2
                    if abs(c - page.rect.width / 2) < 4 and (x1 - x0) < page.rect.width * 0.9:
                        align = "center"
                origins = [l["spans"][0]["origin"] for l in pl]
                lead = None
                if len(origins) > 1:
                    lead = statistics.median([origins[i + 1][1] - origins[i][1] for i in range(len(origins) - 1)])
                indent = 0.0
                if len(pl) > 1:
                    indent = pl[1]["bbox"][0] - pl[0]["bbox"][0]
                units.append({
                    "id": f"{pno}.{uidx}", "page": pno, "bbox": [x0, y0, x1, y1],
                    "text": text, "styles": styles, "align": align, "nlines": len(pl),
                    "lead": lead, "indent": indent, "rotated": rotated,
                    "first_origin": list(origins[0]), "line_h": [l["bbox"][3] - l["bbox"][1] for l in pl][0],
                    "line_bboxes": [list(l["bbox"]) for l in pl],
                })
                uidx += 1
    return units
