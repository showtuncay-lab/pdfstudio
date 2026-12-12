"""ServerProcess'i Qt sinyallerine saran ince katman."""
from __future__ import annotations

from collections import deque

import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

from ..core.client import ServerProcess


def _to_qimage(w: int, h: int, data: bytes) -> QImage:
    return QImage(data, w, h, w * 3, QImage.Format.Format_RGB888).copy()


class RenderClient(QObject):
    opened = Signal(dict)
    open_failed = Signal(str, str)            # kod, mesaj
    sizes = Signal(int, list)
    tile = Signal(tuple, QImage, int, int)    # key, resim, ox, oy
    tile_failed = Signal(tuple, str)
    thumb = Signal(int, QImage)
    search_hits = Signal(int, int, list)      # sid, sayfa, rect listesi
    search_progress = Signal(int, int)
    search_done = Signal(int, int)
    restarted = Signal()                      # sunucu coktu ve yeniden baslatildi
    server_dead = Signal(str)                 # yeniden baslatma da basarisiz
    doc_changed = Signal(dict)
    words = Signal(int, list)
    textblock = Signal(int, object)
    op_error = Signal(str)
    saved = Signal(dict)
    save_error = Signal(str, str)             # kod, mesaj
    job_progress = Signal(int, float, str)
    job_done = Signal(int, dict)
    job_error = Signal(int, str)
    recovered = Signal(int, int)              # coksonrasi: geri yuklenen, yuklenemeyen islem sayisi

    MAX_RESTARTS = 5
    HANG_SECS = 30.0              # istek bekliyor ve bu kadar suredir hic yanit yok -> motor takildi say
    JOB_HANG_SECS = 1800.0        # uzun isler (kucultme/OCR) icin

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sp = ServerProcess(self._dispatch)
        self._last_open = None                # (path, password)
        self._restarts = 0
        self._oplog: list[dict] = []          # uygulanmis (geri alinmamis) islemler: cokme sonrasi tekrar oynatilir
        self._pending: deque = deque()        # yanit bekleyen ("op", d) | ("undo",) | ("redo",)
        self._redolog: list[dict] = []
        self._replay_left = 0
        self._replay_failed = 0
        self._replay_total = 0
        self._recovering = False
        self._jobs: set[int] = set()
        self._await_since: float | None = None   # yanit beklenen ilk istegin zamani
        self._last_rx = time.monotonic()
        self._wd = QTimer(self)
        self._wd.setInterval(2000)
        self._wd.timeout.connect(self._watchdog)
        self._wd.start()
        self._internal = _Bridge(self)
        self._internal.crashed.connect(self._on_crashed)
        self._internal.changed.connect(self._on_changed)
        self._internal.op_err.connect(self._on_op_error)
        self._internal.saved_.connect(self._on_saved)
        self._internal.replay.connect(self._replay)
        self._sp.start()

    # -- reader thread'den gelir ----------------------------------------
    def _dispatch(self, m):
        k = m[0]
        self._last_rx = time.monotonic()
        if k != "crashed":
            self._await_since = None
        if k == "tile":
            _, key, w, h, ox, oy, data = m
            self.tile.emit(key, _to_qimage(w, h, data), ox, oy)
        elif k == "tile_error":
            self.tile_failed.emit(m[1], m[2])
        elif k == "thumb":
            _, p, w, h, data = m
            self.thumb.emit(p, _to_qimage(w, h, data))
        elif k == "opened":
            self._restarts = 0
            self.opened.emit(m[1])
            if self._recovering:
                self._internal.replay.emit()
        elif k == "textblock":
            self.textblock.emit(m[1], m[2])
        elif k == "words":
            self.words.emit(m[1], m[2])
        elif k == "doc_changed":
            self._internal.changed.emit(m[1])
        elif k == "op_error":
            self._internal.op_err.emit(m[1])
        elif k == "saved":
            self._internal.saved_.emit(m[1])
        elif k == "save_error":
            self.save_error.emit(m[1], m[2])
        elif k == "job_progress":
            self.job_progress.emit(m[1], m[2], m[3])
        elif k == "job_done":
            self._jobs.discard(m[1])
            self.job_done.emit(m[1], m[2])
        elif k == "job_error":
            self._jobs.discard(m[1])
            self.job_error.emit(m[1], m[2])
        elif k == "open_error":
            self.open_failed.emit(m[1], m[2])
        elif k == "sizes":
            self.sizes.emit(m[1], m[2])
        elif k == "search_hits":
            self.search_hits.emit(m[1], m[2], m[3])
        elif k == "search_progress":
            self.search_progress.emit(m[1], m[2])
        elif k == "search_done":
            self.search_done.emit(m[1], m[2])
        elif k == "crashed":
            self._internal.crashed.emit()

    def _mark_request(self):
        if self._await_since is None:
            self._await_since = time.monotonic()

    def _watchdog(self):
        a = self._await_since
        if a is None:
            return
        limit = self.JOB_HANG_SECS if self._jobs else self.HANG_SECS
        if time.monotonic() - max(a, self._last_rx) > limit:
            self._await_since = None
            self._sp.kill()                      # okuyucu EOF gorur -> normal cokme kurtarma yolu

    # -- ana parcacik ----------------------------------------------------
    def _on_crashed(self):
        if self._restarts >= self.MAX_RESTARTS:
            self.server_dead.emit("PDF motoru art arda coktu; belge acilamiyor.")
            return
        self._restarts += 1
        self._sp.stop()
        self._sp.start()
        for jid in sorted(self._jobs):
            self.job_error.emit(jid, "PDF motoru beklenmedik şekilde durdu; iş tamamlanamadı.")
        self._jobs.clear()
        self._pending.clear()
        self._recovering = bool(self._last_open and self._oplog)
        self._replay_ops = list(self._oplog)
        self._replay_total = len(self._replay_ops)
        self._oplog = []
        self._redolog = []
        if self._last_open:
            self._sp.send(("open", *self._last_open))
        self.restarted.emit()

    def _replay(self):
        self._recovering = False
        ops = self._replay_ops
        self._replay_left = len(ops)
        self._replay_failed = 0
        for d in ops:
            self._pending.append(("op", d))
            self._sp.send(("op", d))

    def _finish_replay_step(self, failed: bool):
        if self._replay_left <= 0:
            return
        self._replay_left -= 1
        if failed:
            self._replay_failed += 1
        if self._replay_left == 0:
            self.recovered.emit(self._replay_total - self._replay_failed, self._replay_failed)

    def _pop_pending(self):
        return self._pending.popleft() if self._pending else None

    def _on_changed(self, info: dict):
        pend = self._pop_pending()
        if pend is not None:
            if pend[0] == "op":
                self._oplog.append(pend[1])
                self._redolog.clear()
            elif pend[0] == "undo" and self._oplog:
                self._redolog.append(self._oplog.pop())
            elif pend[0] == "redo" and self._redolog:
                self._oplog.append(self._redolog.pop())
        self.doc_changed.emit(info)
        self._finish_replay_step(False)

    def _on_op_error(self, msg: str):
        self._pop_pending()
        if msg:
            self.op_error.emit(msg)
        self._finish_replay_step(True)

    def _on_saved(self, info: dict):
        self._oplog = []
        self._redolog = []
        self._pending.clear()
        if self._last_open:
            self._last_open = (info["path"], self._last_open[1])
        self.saved.emit(info)

    # -- duzenleme / kaydet / isler
    def request_textblock(self, page: int, x: float, y: float):
        self._mark_request()
        self._sp.send(("textblock", page, x, y))

    def request_words(self, page: int):
        self._sp.send(("words", page))

    def apply_op(self, d: dict):
        self._mark_request()
        self._pending.append(("op", d))
        self._sp.send(("op", d))

    def undo(self):
        self._pending.append(("undo",))
        self._sp.send(("undo",))

    def redo(self):
        self._pending.append(("redo",))
        self._sp.send(("redo",))

    def save(self):
        self._sp.send(("save",))

    def save_as(self, path: str):
        self._sp.send(("save_as", path))

    def run_job(self, jid: int, kind: str, params: dict):
        self._mark_request()
        self._jobs.add(jid)
        self._sp.send(("job", jid, kind, params))

    def open(self, path: str, password: str | None = None):
        self._mark_request()
        self._oplog = []
        self._redolog = []
        self._pending.clear()
        self._recovering = False
        self._last_open = (path, password)
        self._sp.send(("open", path, password))

    def close_document(self):
        self._last_open = None
        self._oplog = []
        self._redolog = []
        self._pending.clear()
        self._sp.send(("close",))

    def request_tiles(self, keys):
        if keys:
            self._mark_request()
        self._sp.send(("tiles", list(keys)))

    def request_thumbs(self, reqs):
        self._sp.send(("thumbs", list(reqs)))

    def search(self, sid: int, text: str):
        self._sp.send(("search", sid, text))

    def cancel_search(self):
        self._sp.send(("search_cancel",))

    def shutdown(self):
        self._sp.stop()


class _Bridge(QObject):
    """Okuyucu parcaciktan ana parcaga guvenli gecis (kuyruklu sinyaller)."""
    crashed = Signal()
    changed = Signal(dict)
    op_err = Signal(str)
    saved_ = Signal(dict)
    replay = Signal()
