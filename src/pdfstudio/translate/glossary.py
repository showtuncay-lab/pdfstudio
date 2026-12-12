"""Terim sozlugu: kaynak terim -> Turkce karsilik. CSV: 'source,target' (basliksiz ya da basliklı)."""
from __future__ import annotations

import csv
import re


class Glossary:
    def __init__(self, pairs: dict[str, str] | None = None):
        self.pairs = {k.strip(): v.strip() for k, v in (pairs or {}).items() if k.strip() and v.strip()}
        # uzun terimler once eslessin
        self._order = sorted(self.pairs, key=len, reverse=True)
        self._re = {k: re.compile(r"(?<![\w-])" + re.escape(k) + r"(?![\w-])", re.I) for k in self._order}

    def __bool__(self):
        return bool(self.pairs)

    @classmethod
    def load(cls, path: str) -> "Glossary":
        pairs = {}
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f, delimiter=";" if path.endswith(".ssv") else ","):
                if len(row) >= 2 and not row[0].lstrip().startswith("#"):
                    if row[0].strip().lower() in ("source", "kaynak", "english") and not pairs:
                        continue
                    pairs[row[0]] = row[1]
        return cls(pairs)

    def signature(self) -> str:
        return "|".join(f"{k}={self.pairs[k]}" for k in sorted(self.pairs))

    # -- yer tutucu yontemi (DeepL/Google gibi sozluk bilmeyen servisler icin)
    def protect(self, text: str) -> tuple[str, dict[int, str]]:
        found: dict[int, str] = {}
        for k in self._order:
            def sub(m, k=k):
                n = len(found) + 1
                found[n] = self.pairs[k]
                return f"<x{n}/>"
            text = self._re[k].sub(sub, text)
        return text, found

    @staticmethod
    def restore(text: str, found: dict[int, str]) -> str:
        def sub(m):
            return found.get(int(m.group(1)), m.group(0))
        text = re.sub(r"<x(\d+)\s*/>(?:\s*</x\1>)?", sub, text)
        text = re.sub(r"<x(\d+)>\s*</x\1>", sub, text)
        return text
