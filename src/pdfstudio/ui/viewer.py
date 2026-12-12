"""Tile tabanli, surekli kaydirmali PDF goruntuleyici."""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea

from ..core.cache import TileCache
from ..core.layout import (GAP, MARGIN, TILE, PageLayout, clamp_zoom, scale_to_milli,
                           tiles_for_region)

BG = QColor("#4a4d52")
PAGE_BORDER = QColor(0, 0, 0, 90)
HIT = QColor(255, 226, 0, 105)
HIT_CUR = QColor(255, 120, 0, 150)
MAX_REQUEST = 96


class PdfView(QAbstractScrollArea):
    pageChanged = Signal(int, int)      # simdiki (0 tabanli), toplam
    zoomChanged = Signal(float)
    documentReady = Signal(dict)
    selectionChanged = Signal(bool)
    pointClicked = Signal(int, float, float)     # "edit" aracinda: sayfa, x_pt, y_pt
    emptyRightClick = Signal()

    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.client = client
        self.layout_ = PageLayout()
        self.cache = TileCache()
        self.zoom = 1.0
        self.fit_mode: str | None = "width"       # "width" | "page" | None
        self.info: dict | None = None
        self._cur_page = 0
        self._page_hist: dict[int, int] = {}      # sayfa -> en son cizilen olcek (milli)
        self._hits: dict[int, list] = {}
        self._cur_hit: tuple[int, int] | None = None
        self._drag = None
        self.tool = "hand"                         # "hand" | "select"
        self._words: dict[int, list] = {}
        self._words_asked: set[int] = set()
        self._sel: tuple[int, int, int] | None = None     # (sayfa, ankraj_idx, simdiki_idx)
        self._selecting = False
        self._edit_box: tuple[int, tuple] | None = None
        self.stats = {"tiles_received": 0, "tiles_requested": 0, "last_tile_ms": 0.0}
        self._t_open = 0.0
        self.first_tile_ms: float | None = None

        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.viewport().setAutoFillBackground(False)
        self.verticalScrollBar().setSingleStep(48)
        self.horizontalScrollBar().setSingleStep(48)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)

        self._sched = QTimer(self)
        self._sched.setSingleShot(True)
        self._sched.setInterval(0)
        self._sched.timeout.connect(self._request_visible)

        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.horizontalScrollBar().valueChanged.connect(self._on_scrolled)
        client.tile.connect(self._on_tile)
        client.sizes.connect(self._on_sizes)
        client.restarted.connect(self._on_restarted)
        client.words.connect(self._on_words)

    # ===================================================================
    # belge
    # ===================================================================
    def set_document(self, info: dict):
        self.info = info
        self._reset_words()
        self.cache.clear()
        self._page_hist.clear()
        self.clear_hits()
        n = info["page_count"]
        self.layout_ = PageLayout([tuple(info["first_size"])] * n, self.zoom)
        self._cur_page = 0
        self._t_open = time.perf_counter()
        self.first_tile_ms = None
        if self.fit_mode is None:
            self.fit_mode = "width"
        self._apply_fit(keep_anchor=False)
        self.verticalScrollBar().setValue(0)
        self.horizontalScrollBar().setValue(0)
        self._emit_page(force=True)
        self.documentReady.emit(info)
        self.viewport().update()
        self._schedule()

    def apply_change(self, info: dict, select=None):
        """Sayfa islemi sonrasi: yerlesimi yeniden kur, zoom ve konumu koru, onbellegi bosalt."""
        anchor = self._anchor_at(0, 0)
        self._reset_words()
        self.info = {**(self.info or {}), **{k: info[k] for k in ("page_count", "first_size", "toc") if k in info}}
        self.cache.clear()
        self._page_hist.clear()
        self.clear_hits()
        n = info["page_count"]
        sizes = info.get("sizes") or [tuple(info["first_size"])] * n
        self.layout_.set_sizes(sizes)
        if self.fit_mode is not None:
            z = clamp_zoom(self._fit_zoom() or self.zoom)
            if abs(z - self.layout_.zoom) > 1e-6:
                self.zoom = z
                self.layout_.set_zoom(z)
                self.zoomChanged.emit(z)
        self._update_scrollbars()
        if select:
            self.goto_page(select[0])
        else:
            self._restore_anchor(anchor, 0, 0)
        self._emit_page(force=True)
        self.viewport().update()
        self._schedule()

    def clear_document(self):
        self.info = None
        self._reset_words()
        self.cache.clear()
        self.layout_ = PageLayout()
        self.clear_hits()
        self._update_scrollbars()
        self.viewport().update()
        self.pageChanged.emit(0, 0)

    @property
    def page_count(self) -> int:
        return self.layout_.count

    @property
    def dpr(self) -> float:
        return self.devicePixelRatioF()

    # ===================================================================
    # geometri
    # ===================================================================
    def _content_width(self) -> float:
        return max(float(self.viewport().width()), self.layout_.max_width + 2 * MARGIN)

    def _page_origin(self, i: int) -> tuple[float, float]:
        """Sayfanin sol-ust kosesi, ICERIK mantiksal px uzayinda."""
        x = (self._content_width() - self.layout_.page_width(i)) / 2.0
        return x, self.layout_.tops[i]

    def _update_scrollbars(self):
        vw, vh = self.viewport().width(), self.viewport().height()
        cw = self._content_width()
        ch = self.layout_.total_height
        hb, vb = self.horizontalScrollBar(), self.verticalScrollBar()
        hb.setRange(0, max(0, int(cw - vw)))
        hb.setPageStep(vw)
        vb.setRange(0, max(0, int(ch - vh)))
        vb.setPageStep(int(vh * 0.9))

    def _anchor_at(self, vx: float, vy: float):
        """Gorunum noktasi -> (sayfa, x_pt, y_pt)."""
        if not self.layout_.count:
            return None
        cy = vy + self.verticalScrollBar().value()
        cx = vx + self.horizontalScrollBar().value()
        i = self.layout_.page_at(cy)
        ox, oy = self._page_origin(i)
        z = self.layout_.zoom
        return i, (cx - ox) / z, (cy - oy) / z

    def _restore_anchor(self, anchor, vx: float, vy: float):
        if anchor is None:
            return
        i, ax, ay = anchor
        i = min(i, self.layout_.count - 1)
        ox, oy = self._page_origin(i)
        z = self.layout_.zoom
        self.horizontalScrollBar().setValue(int(round(ox + ax * z - vx)))
        self.verticalScrollBar().setValue(int(round(oy + ay * z - vy)))

    # ===================================================================
    # zoom
    # ===================================================================
    def set_zoom(self, z: float, anchor_view: QPointF | None = None, keep_fit: bool = False):
        z = clamp_zoom(z)
        if not keep_fit:
            self.fit_mode = None
        if not self.layout_.count:
            self.zoom = z
            self.zoomChanged.emit(z)
            return
        if abs(z - self.layout_.zoom) < 1e-6:
            self.zoomChanged.emit(z)
            return
        if anchor_view is None:
            anchor_view = QPointF(self.viewport().width() / 2, self.viewport().height() / 2)
        vx, vy = anchor_view.x(), anchor_view.y()
        anchor = self._anchor_at(vx, vy)
        self.zoom = z
        self.layout_.set_zoom(z)
        self._update_scrollbars()
        self._restore_anchor(anchor, vx, vy)
        self._after_geometry_change()
        self.zoomChanged.emit(z)

    def zoom_by(self, factor: float, anchor_view: QPointF | None = None):
        self.set_zoom(self.zoom * factor, anchor_view)

    def set_fit(self, mode: str | None):
        self.fit_mode = mode
        self._apply_fit(keep_anchor=True)

    def _fit_zoom(self) -> float | None:
        if not self.layout_.count or self.fit_mode is None:
            return None
        i = min(self._cur_page, self.layout_.count - 1)
        w, h = self.layout_.sizes[i]
        vw = max(50, self.viewport().width() - 2 * MARGIN)
        vh = max(50, self.viewport().height() - 2 * MARGIN)
        zw = vw / w
        if self.fit_mode == "width":
            return zw
        return min(zw, vh / h)

    def _apply_fit(self, keep_anchor: bool = True):
        z = self._fit_zoom()
        if z is None:
            self._update_scrollbars()
            return
        z = clamp_zoom(z)
        if abs(z - self.layout_.zoom) < 1e-6:
            self._update_scrollbars()
            return
        anchor = self._anchor_at(0, 0) if keep_anchor else None
        self.zoom = z
        self.layout_.set_zoom(z)
        self._update_scrollbars()
        if keep_anchor:
            self._restore_anchor(anchor, 0, 0)
        self._after_geometry_change()
        self.zoomChanged.emit(z)

    def _after_geometry_change(self):
        self._emit_page()
        self.viewport().update()
        self._schedule()

    # ===================================================================
    # gezinme
    # ===================================================================
    def goto_page(self, i: int, y_pt: float | None = None):
        if not self.layout_.count:
            return
        i = max(0, min(i, self.layout_.count - 1))
        top = self.layout_.tops[i]
        if y_pt is not None:
            top += max(0.0, y_pt) * self.layout_.zoom - 24
        else:
            top -= 6
        self.verticalScrollBar().setValue(int(max(0, top)))

    def goto_rect(self, page: int, rect):
        """Bulunan bir dikdortgeni gorunur kil (sayfa uzayi pt)."""
        if not self.layout_.count:
            return
        z = self.layout_.zoom
        ox, oy = self._page_origin(page)
        cy0 = oy + rect[1] * z
        cy1 = oy + rect[3] * z
        cx0 = ox + rect[0] * z
        cx1 = ox + rect[2] * z
        vb, hb = self.verticalScrollBar(), self.horizontalScrollBar()
        vh, vw = self.viewport().height(), self.viewport().width()
        if cy0 < vb.value() + 40 or cy1 > vb.value() + vh - 40:
            vb.setValue(int(cy0 - vh * 0.35))
        if cx0 < hb.value() + 20 or cx1 > hb.value() + vw - 20:
            hb.setValue(int((cx0 + cx1) / 2 - vw / 2))

    def _compute_current_page(self) -> int:
        if not self.layout_.count:
            return 0
        y = self.verticalScrollBar().value() + self.viewport().height() * 0.3
        return self.layout_.page_at(y)

    def _emit_page(self, force: bool = False):
        p = self._compute_current_page()
        if p != self._cur_page or force:
            self._cur_page = p
            self.pageChanged.emit(p, self.layout_.count)
            if self.fit_mode == "page":
                self._apply_fit(keep_anchor=True)

    @property
    def current_page(self) -> int:
        return self._cur_page

    def _on_scrolled(self, *_):
        self._ask_visible_words()
        self._emit_page()
        self.viewport().update()
        self._schedule()

    # ===================================================================
    # sunucudan gelenler
    # ===================================================================
    def _on_sizes(self, start: int, chunk: list):
        if not self.layout_.count:
            return
        anchor = self._anchor_at(0, 0)
        self.layout_.update_sizes(start, chunk)
        if self.fit_mode is not None:
            z = clamp_zoom(self._fit_zoom() or self.zoom)
            if abs(z - self.layout_.zoom) > 1e-6:
                self.zoom = z
                self.layout_.set_zoom(z)
                self.zoomChanged.emit(z)
        self._update_scrollbars()
        self._restore_anchor(anchor, 0, 0)
        self._emit_page()
        self.viewport().update()
        self._schedule()

    def _on_tile(self, key, img: QImage, ox: int, oy: int):
        self.cache.put(key, (img, ox, oy), img.sizeInBytes())
        self.stats["tiles_received"] += 1
        if self.first_tile_ms is None:
            self.first_tile_ms = (time.perf_counter() - self._t_open) * 1000
        self.viewport().update()

    def _on_restarted(self):
        self._reset_words()
        self.cache.clear()
        self._schedule()

    # ===================================================================
    # tile istekleri
    # ===================================================================
    def _schedule(self):
        if not self._sched.isActive():
            self._sched.start()

    def _request_visible(self):
        if not self.layout_.count:
            return
        z = self.layout_.zoom
        scale = z * self.dpr
        smilli = scale_to_milli(scale)
        s = smilli / 1000.0
        vh, vw = self.viewport().height(), self.viewport().width()
        sy, sx = self.verticalScrollBar().value(), self.horizontalScrollBar().value()
        pre = vh * 0.75
        y0, y1 = sy - pre, sy + vh + pre
        centre = sy + vh / 2
        want = []
        for i in self.layout_.visible_range(y0, y1):
            ox, oy = self._page_origin(i)
            w_pt, h_pt = self.layout_.sizes[i]
            # istek bolgesi: sayfa-goreli cihaz px
            rx0 = (sx - ox) / z * s
            rx1 = (sx + vw - ox) / z * s
            ry0 = (y0 - oy) / z * s
            ry1 = (y1 - oy) / z * s
            for tx, ty in tiles_for_region(s, w_pt, h_pt, rx0, ry0, rx1, ry1):
                key = (i, smilli, tx, ty)
                if key in self.cache:
                    continue
                tile_cy = oy + (ty + 0.5) * TILE / s * z
                want.append((abs(tile_cy - centre), key))
        want.sort(key=lambda t: t[0])
        keys = [k for _, k in want[:MAX_REQUEST]]
        self.stats["tiles_requested"] += len(keys)
        self.client.request_tiles(keys)

    # ===================================================================
    # cizim
    # ===================================================================
    def _draw_tile(self, p: QPainter, img: QImage, ox: int, oy: int, scale: float,
                   page_x: float, page_y: float, z: float):
        tw = img.width() / scale * z
        th = img.height() / scale * z
        p.drawImage(QRectF(page_x + ox / scale * z, page_y + oy / scale * z, tw, th), img)

    def paintEvent(self, ev):
        p = QPainter(self.viewport())
        p.fillRect(ev.rect(), BG)
        if not self.layout_.count:
            return
        z = self.layout_.zoom
        scale = z * self.dpr
        smilli = scale_to_milli(scale)
        s = smilli / 1000.0
        sx, sy = self.horizontalScrollBar().value(), self.verticalScrollBar().value()
        vw, vh = self.viewport().width(), self.viewport().height()
        for i in self.layout_.visible_range(sy, sy + vh):
            cox, coy = self._page_origin(i)
            px, py = cox - sx, coy - sy                      # gorunum uzayi
            pw, ph = self.layout_.page_width(i), self.layout_.page_height(i)
            if py > vh or py + ph < 0 or px > vw or px + pw < 0:
                continue
            # golge + beyaz zemin
            p.fillRect(QRectF(px + 2, py + 2, pw, ph), QColor(0, 0, 0, 70))
            p.fillRect(QRectF(px, py, pw, ph), Qt.GlobalColor.white)
            # gorunen sayfa-goreli bolge (cihaz px)
            rx0, rx1 = (0 - px) / z * s, (vw - px) / z * s
            ry0, ry1 = (0 - py) / z * s, (vh - py) / z * s
            w_pt, h_pt = self.layout_.sizes[i]
            tiles = tiles_for_region(s, w_pt, h_pt, rx0, ry0, rx1, ry1)
            missing = False
            drawn_any = False
            p.save()
            p.setClipRect(QRectF(px, py, pw, ph))
            for tx, ty in tiles:
                v = self.cache.get((i, smilli, tx, ty))
                if v is None:
                    missing = True
                    continue
                img, ox, oy = v
                self._draw_tile(p, img, ox, oy, s, px, py, z)
                drawn_any = True
            if missing:
                self._draw_fallback(p, i, px, py, z, rx0, ry0, rx1, ry1, w_pt, h_pt, smilli)
            p.restore()
            if drawn_any and not missing:
                self._page_hist[i] = smilli
            p.setPen(QPen(PAGE_BORDER, 1))
            p.drawRect(QRectF(px, py, pw, ph))
            self._draw_hits(p, i, px, py, z)
            self._draw_selection(p, i, px, py, z)
            if self._edit_box and self._edit_box[0] == i:
                b = self._edit_box[1]
                p.setPen(QPen(QColor("#2d8cff"), 1.5, Qt.PenStyle.DashLine))
                p.drawRect(QRectF(px + b[0] * z, py + b[1] * z, (b[2] - b[0]) * z, (b[3] - b[1]) * z))
        p.end()

    def _draw_fallback(self, p, i, px, py, z, rx0, ry0, rx1, ry1, w_pt, h_pt, cur_milli):
        """Yeni olcekte tile yoksa, daha once cizilmis farkli olcekli tile'lari esneterek goster."""
        old = self._page_hist.get(i)
        if old is None or old == cur_milli:
            return
        so = old / 1000.0
        # gorunen bolgeyi eski olcege cevir
        k = so / (cur_milli / 1000.0)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        for tx, ty in tiles_for_region(so, w_pt, h_pt, rx0 * k, ry0 * k, rx1 * k, ry1 * k):
            v = self.cache.peek((i, old, tx, ty))
            if v is None:
                continue
            img, ox, oy = v
            self._draw_tile(p, img, ox, oy, so, px, py, z)

    def _draw_hits(self, p: QPainter, i: int, px: float, py: float, z: float):
        hits = self._hits.get(i)
        if not hits:
            return
        for idx, r in enumerate(hits):
            rect = QRectF(px + r[0] * z, py + r[1] * z, (r[2] - r[0]) * z, (r[3] - r[1]) * z)
            cur = self._cur_hit == (i, idx)
            p.fillRect(rect, HIT_CUR if cur else HIT)

    # ===================================================================
    # arama vurgulari
    # ===================================================================
    def clear_hits(self):
        self._hits.clear()
        self._cur_hit = None
        self.viewport().update()

    def add_hits(self, page: int, rects: list):
        self._hits[page] = list(rects)
        self.viewport().update()

    def set_current_hit(self, page: int | None, idx: int = 0):
        self._cur_hit = None if page is None else (page, idx)
        if page is not None and page in self._hits and idx < len(self._hits[page]):
            self.goto_rect(page, self._hits[page][idx])
        self.viewport().update()

    # ===================================================================
    # girdi
    # ===================================================================
    def wheelEvent(self, ev):
        if ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
            d = ev.angleDelta().y()
            if d:
                self.zoom_by(1.12 ** (d / 120.0), ev.position())
            ev.accept()
            return
        super().wheelEvent(ev)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.fit_mode is not None:
            self._apply_fit(keep_anchor=True)
        else:
            self._update_scrollbars()
        self._emit_page()
        self._schedule()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton and self.tool in ("edit", "addtext"):
            a = self._anchor_at(ev.position().x(), ev.position().y())
            if a is not None:
                self.pointClicked.emit(a[0], a[1], a[2])
            ev.accept()
            return
        if ev.button() == Qt.MouseButton.LeftButton and self.tool == "select":
            self._sel_press(ev.position())
            ev.accept()
            return
        if ev.button() == Qt.MouseButton.LeftButton:
            self._drag = (ev.position(), self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        if self._selecting:
            self._sel_move(ev.position())
            ev.accept()
            return
        if self._drag is not None:
            p0, h0, v0 = self._drag
            d = ev.position() - p0
            self.horizontalScrollBar().setValue(int(h0 - d.x()))
            self.verticalScrollBar().setValue(int(v0 - d.y()))
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton and self._selecting:
            self._selecting = False
            ev.accept()
            return
        if ev.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(ev)

    # ===================================================================
    # arac + metin secme
    # ===================================================================
    def set_tool(self, tool: str):
        self.tool = tool
        cur = {"select": Qt.CursorShape.IBeamCursor, "edit": Qt.CursorShape.PointingHandCursor,
                                  "addtext": Qt.CursorShape.CrossCursor}.get(
            tool, Qt.CursorShape.OpenHandCursor)
        self.viewport().setCursor(cur)
        if tool not in ("edit", "addtext"):
            self.set_edit_box(None)
        if tool == "select":
            self._ask_visible_words()
        else:
            self.clear_selection()

    def _reset_words(self):
        self._words.clear()
        self._words_asked.clear()
        self._sel = None
        self._selecting = False
        self.selectionChanged.emit(False)

    def _ask_words(self, page: int):
        if page not in self._words and page not in self._words_asked and 0 <= page < self.layout_.count:
            self._words_asked.add(page)
            self.client.request_words(page)

    def _ask_visible_words(self):
        if self.tool != "select" or not self.layout_.count:
            return
        sy = self.verticalScrollBar().value()
        for i in self.layout_.visible_range(sy, sy + self.viewport().height()):
            self._ask_words(i)

    def _on_words(self, page: int, words: list):
        self._words[page] = words
        self.viewport().update()

    def _point_to_page(self, pos):
        """Gorunum noktasi -> (sayfa, x_pt, y_pt) (en yakin sayfa)."""
        a = self._anchor_at(pos.x(), pos.y())
        return a

    def _nearest_word(self, page: int, x: float, y: float) -> int | None:
        ws = self._words.get(page)
        if not ws:
            return None
        best, bd = None, 1e18
        for i, w in enumerate(ws):
            dx = max(w[0] - x, 0, x - w[2])
            dy = max(w[1] - y, 0, y - w[3])
            d = dx * dx + (dy * dy) * 4
            if d < bd:
                best, bd = i, d
        return best

    def _sel_press(self, pos):
        a = self._point_to_page(pos)
        if a is None:
            return
        page, x, y = a
        self._ask_words(page)
        idx = self._nearest_word(page, x, y)
        self._selecting = True
        if idx is None:
            self._sel = None
            self.selectionChanged.emit(False)
        else:
            self._sel = (page, idx, idx)
            self.selectionChanged.emit(True)
        self.viewport().update()

    def _sel_move(self, pos):
        if self._sel is None:
            return
        page, a0, _ = self._sel
        a = self._point_to_page(pos)
        if a is None or a[0] != page:
            # sayfa disina cikinca ucu en yakin uca tasi
            if a is not None and a[0] != page and self._words.get(page):
                n = len(self._words[page])
                self._sel = (page, a0, n - 1 if a[0] > page else 0)
                self.viewport().update()
            return
        idx = self._nearest_word(page, a[1], a[2])
        if idx is not None and idx != self._sel[2]:
            self._sel = (page, a0, idx)
            self.viewport().update()

    def has_selection(self) -> bool:
        return self._sel is not None

    def clear_selection(self):
        if self._sel is not None:
            self._sel = None
            self.selectionChanged.emit(False)
            self.viewport().update()

    def _sel_words(self):
        if self._sel is None:
            return None, []
        page, a, b = self._sel
        lo, hi = min(a, b), max(a, b)
        return page, self._words.get(page, [])[lo:hi + 1]

    def selection_text(self) -> str:
        _, ws = self._sel_words()
        out, last = [], None
        for w in ws:
            key = (w[5], w[6])
            if last is not None:
                out.append(" " if key == last else "\n")
            out.append(w[4])
            last = key
        return "".join(out)

    def selection_rects(self):
        """(sayfa, [[x0,y0,x1,y1], ...]) — her satir icin tek dikdortgen."""
        page, ws = self._sel_words()
        rects, cur, key = [], None, None
        for w in ws:
            k = (w[5], w[6])
            if k == key and cur is not None:
                cur[0] = min(cur[0], w[0]); cur[1] = min(cur[1], w[1])
                cur[2] = max(cur[2], w[2]); cur[3] = max(cur[3], w[3])
            else:
                cur = [w[0], w[1], w[2], w[3]]
                rects.append(cur)
                key = k
        return page, rects

    def _draw_selection(self, p, i, px, py, z):
        if self._sel is None or self._sel[0] != i:
            return
        _, rects = self.selection_rects()
        col = QColor(40, 120, 255, 90)
        for r in rects:
            p.fillRect(QRectF(px + r[0] * z, py + r[1] * z, (r[2] - r[0]) * z, (r[3] - r[1]) * z), col)

    def set_edit_box(self, page_bbox):
        """Duzenlenmekte olan blogu kesikli cerceveyle goster. page_bbox: (sayfa, (x0,y0,x1,y1)) | None"""
        self._edit_box = page_bbox
        self.viewport().update()
