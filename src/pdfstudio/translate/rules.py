"""Hangi metinler cevrilmez: model kodlari, URL/e-posta, yalniz sayi/sembol, marka adlari."""
from __future__ import annotations

import re

TAG_RE = re.compile(r"</?\d+>")
URL_RE = re.compile(r"^(https?://|www\.)\S+$|^\S+@\S+\.\S+$", re.I)
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-_/\.\+ ×x]*$")      # VIS-A2T200, RS-232, IP65, 4K

DEFAULT_KEEP = ["SMART", "VISSONIC", "Vissonic", "Crestron", "Extron", "Wi-Fi", "HDMI", "Bluetooth", "Android"]


def plain(text: str) -> str:
    return TAG_RE.sub("", text).strip()


def should_translate(text: str, keep_exact=()) -> bool:
    t = plain(text)
    if not t:
        return False
    letters = sum(c.isalpha() for c in t)
    if letters < 2:
        return False                                  # sayi, sembol, tek harf
    if URL_RE.match(t):
        return False
    if t in keep_exact:
        return False
    if CODE_RE.match(t) and any(c.isdigit() for c in t):
        return False                                  # model kodu / olcu
    return True
