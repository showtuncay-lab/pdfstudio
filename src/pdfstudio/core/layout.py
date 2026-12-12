"""Sayfa yerlesimi ve tile (parca) hesaplari. Qt'ye bagimli degildir, tek basina test edilebilir.

Koordinat dilleri:
  pt      : PDF birimi (1/72 inc), sayfa uzayi
  mantiksal px : zoom ile carpilmis, Qt'nin mantiksal pikseli
  cihaz px: mantiksal px * dpr  (tile'lar bu uzayda kesilir)
"""
from __future__ import annotations

from bisect import bisect_right

TILE = 512          # cihaz pikseli cinsinden tile kenari
GAP = 14            # sayfalar arasi bosluk (mantiksal px)
MARGIN = 18         # icerik kenar boslugu (mantiksal px)
MIN_ZOOM = 0.05
MAX_ZOOM = 16.0


def clamp_zoom(z: float) -> float:
    z = max(MIN_ZOOM, min(MAX_ZOOM, z))
    return round(z, 3)


def scale_to_milli(scale: float) -> int:
    return int(round(scale * 1000))


class PageLayout:
    """Dikey, surekli sayfa akisi. Sayfa boyutlari sonradan (parca parca) guncellenebilir."""

    def __init__(self, sizes=None, zoom: float = 1.0):
        self.sizes: list[tuple[float, float]] = [tuple(s) for s in (sizes or [])]
        self.zoom = zoom
        self.tops: list[float] = []
        self.total_height = 0.0
        self.max_width = 0.0
        self._rebuild()

    # -- degistirme ---------------------------------------------------
    def set_sizes(self, sizes):
        self.sizes = [tuple(s) for s in sizes]
        self._rebuild()

    def update_sizes(self, start: int, chunk):
        for i, s in enumerate(chunk):
            if start + i < len(self.sizes):
                self.sizes[start + i] = tuple(s)
        self._rebuild()

    def set_zoom(self, zoom: float):
        self.zoom = zoom
        self._rebuild()

    def _rebuild(self):
        z = self.zoom
        y = float(MARGIN)
        tops = []
        for _, h in self.sizes:
            tops.append(y)
            y += h * z + GAP
        self.tops = tops
        self.total_height = (y - GAP + MARGIN) if tops else 0.0
        self.max_width = max((w for w, _ in self.sizes), default=0.0) * z

    # -- sorgular -----------------------------------------------------
    @property
    def count(self) -> int:
        return len(self.sizes)

    def page_width(self, i: int) -> float:
        return self.sizes[i][0] * self.zoom

    def page_height(self, i: int) -> float:
        return self.sizes[i][1] * self.zoom

    def page_at(self, y: float) -> int:
        """y (icerik mantiksal px) konumuna en yakin sayfa."""
        if not self.tops:
            return 0
        i = bisect_right(self.tops, y) - 1
        return max(0, min(i, len(self.tops) - 1))

    def visible_range(self, y0: float, y1: float) -> range:
        if not self.tops:
            return range(0)
        a = self.page_at(y0)
        b = self.page_at(y1)
        return range(a, b + 1)


def tiles_for_region(scale: float, w_pt: float, h_pt: float,
                     dx0: float, dy0: float, dx1: float, dy1: float):
    """Sayfa-goreli cihaz-px dikdortgenini (dx0..dx1, dy0..dy1) kapsayan (tx, ty) listesi."""
    pw = w_pt * scale
    ph = h_pt * scale
    x0 = max(0.0, dx0)
    y0 = max(0.0, dy0)
    x1 = min(pw, dx1)
    y1 = min(ph, dy1)
    if x1 <= x0 or y1 <= y0:
        return []
    tx0, tx1 = int(x0 // TILE), int((x1 - 1e-6) // TILE)
    ty0, ty1 = int(y0 // TILE), int((y1 - 1e-6) // TILE)
    return [(tx, ty) for ty in range(ty0, ty1 + 1) for tx in range(tx0, tx1 + 1)]
