"""Sunucu islemini baslatan/izleyen Qt'siz istemci katmani."""
from __future__ import annotations

import multiprocessing as mp
import threading
from typing import Callable

from .entry import serve


class ServerProcess:
    """Alt islemi yonetir. Yanitlar on_message(msg) ile OKUYUCU PARCACIKTAN gelir.

    Alt islem beklenmedik sekilde olurse on_message(("crashed",)) gonderilir.
    """

    def __init__(self, on_message: Callable[[tuple], None]):
        self._on_message = on_message
        self._ctx = mp.get_context("spawn")
        self._proc = None
        self._req_w = None
        self._res_r = None
        self._reader = None
        self._lock = threading.Lock()
        self._stopping = False

    def start(self):
        self._stopping = False
        req_r, req_w = self._ctx.Pipe(duplex=False)
        res_r, res_w = self._ctx.Pipe(duplex=False)
        proc = self._ctx.Process(target=serve, args=(req_r, res_w), daemon=True, name="pdfstudio-server")
        proc.start()
        req_r.close()
        res_w.close()
        self._proc, self._req_w, self._res_r = proc, req_w, res_r
        self._reader = threading.Thread(target=self._read_loop, args=(res_r, proc), daemon=True,
                                        name="pdfstudio-reader")
        self._reader.start()

    def _read_loop(self, res_r, proc):
        while True:
            try:
                msg = res_r.recv()
            except (EOFError, OSError):
                if not self._stopping and proc is self._proc:
                    self._on_message(("crashed",))
                return
            self._on_message(msg)

    def send(self, msg) -> bool:
        with self._lock:
            if self._req_w is None:
                return False
            try:
                self._req_w.send(msg)
                return True
            except (OSError, ValueError):
                return False

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

    def kill(self):
        """Takilan alt islemi oldur; okuyucu EOF gorunce ("crashed",) gonderir."""
        proc = self._proc
        if proc is not None and proc.is_alive():
            proc.kill()

    def stop(self):
        self._stopping = True
        proc, self._proc = self._proc, None
        with self._lock:
            w, self._req_w = self._req_w, None
        if w is not None:
            try:
                w.send(("quit",))
            except Exception:
                pass
            try:
                w.close()
            except Exception:
                pass
        if proc is not None:
            proc.join(1.5)
            if proc.is_alive():
                proc.terminate()
                proc.join(1.0)
        if self._res_r is not None:
            try:
                self._res_r.close()
            except Exception:
                pass
            self._res_r = None
