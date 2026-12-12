"""Sayfa siralama matematigi (saf Python; PyMuPDF yok)."""


def move_order(n: int, selected, insert_before: int) -> list[int]:
    """Secili sayfalari (orijinal sirayla) 'insert_before' konumunun onune tasiyan permutasyon.

    order[yeni_konum] = eski_sayfa. insert_before: 0..n (orijinal indeks uzayinda).
    """
    S = sorted(set(int(p) for p in selected))
    sel = set(S)
    remaining = [i for i in range(n) if i not in sel]
    pos = sum(1 for i in remaining if i < insert_before)
    return remaining[:pos] + S + remaining[pos:]
