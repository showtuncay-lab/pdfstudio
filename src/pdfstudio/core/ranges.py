"""Sayfa aralığı metni ("1-3, 5, 8-") <-> 0 tabanlı sayfa listeleri. Qt'siz, PyMuPDF'siz."""
from __future__ import annotations


def _parse_item(tok: str, n: int) -> list[int]:
    tok = tok.strip().lower()
    if not tok:
        return []
    tok = tok.replace("–", "-").replace("—", "-")
    if "-" in tok:
        a, _, b = tok.partition("-")
        a, b = a.strip(), b.strip()
        lo = 1 if a == "" else _num(a, n)
        hi = n if b in ("", "son", "end") else _num(b, n)
        if lo > hi:
            raise ValueError(f"Geçersiz aralık: “{tok}” (başlangıç bitişten büyük)")
        return list(range(lo - 1, hi))
    return [_num(tok, n) - 1]


def _num(s: str, n: int) -> int:
    if s in ("son", "end"):
        return n
    try:
        v = int(s)
    except ValueError:
        raise ValueError(f"Sayfa numarası anlaşılamadı: “{s}”") from None
    if v < 1 or v > n:
        raise ValueError(f"Sayfa {v} geçersiz (belgede 1–{n} arası sayfa var)")
    return v


def parse_ranges(text: str, n: int) -> list[int]:
    """'1-3, 5, 8-' -> [0,1,2,4,7,8,...]. Sirayi korur, tekrarlari atar."""
    out: list[int] = []
    seen: set[int] = set()
    for tok in text.replace(";", ",").split(","):
        for p in _parse_item(tok, n):
            if p not in seen:
                seen.add(p)
                out.append(p)
    if not out:
        raise ValueError("Sayfa aralığı boş.")
    return out


def parse_range_groups(text: str, n: int) -> list[list[int]]:
    """Virgulle ayrilmis her parca ayri bir grup (bolme icin): '1-3, 4-10, 11-' -> 3 grup."""
    groups = []
    for tok in text.replace(";", ",").split(","):
        g = _parse_item(tok, n)
        if g:
            groups.append(g)
    if not groups:
        raise ValueError("Sayfa aralığı boş.")
    return groups


def format_ranges(pages: list[int]) -> str:
    """[0,1,2,4] -> '1-3, 5' (1 tabanli, siralanmis)."""
    ps = sorted(set(pages))
    if not ps:
        return ""
    parts = []
    start = prev = ps[0]
    for p in ps[1:] + [None]:
        if p is not None and p == prev + 1:
            prev = p
            continue
        parts.append(f"{start + 1}" if start == prev else f"{start + 1}-{prev + 1}")
        if p is not None:
            start = prev = p
    return ", ".join(parts)
