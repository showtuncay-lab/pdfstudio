"""Bayt butceli LRU onbellek (tile'lar icin)."""
from __future__ import annotations

from collections import OrderedDict


class TileCache:
    def __init__(self, max_bytes: int = 384 * 1024 * 1024):
        self.max_bytes = max_bytes
        self._d: OrderedDict = OrderedDict()
        self.bytes = 0

    def __contains__(self, key) -> bool:
        return key in self._d

    def __len__(self) -> int:
        return len(self._d)

    def get(self, key):
        v = self._d.get(key)
        if v is None:
            return None
        self._d.move_to_end(key)
        return v[0]

    def peek(self, key):
        """LRU sirasini degistirmeden bak."""
        v = self._d.get(key)
        return None if v is None else v[0]

    def put(self, key, value, nbytes: int):
        old = self._d.pop(key, None)
        if old is not None:
            self.bytes -= old[1]
        self._d[key] = (value, nbytes)
        self.bytes += nbytes
        while self.bytes > self.max_bytes and len(self._d) > 1:
            _, (_, nb) = self._d.popitem(last=False)
            self.bytes -= nb

    def clear(self):
        self._d.clear()
        self.bytes = 0
