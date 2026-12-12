"""Ceviri hatti: birimleri cevir (onbellek + sozluk + etiket dogrulama), TSV disa/ice aktar."""
from __future__ import annotations

import hashlib
import json
import os
import re

from .glossary import Glossary
from .providers import Provider, ProviderError, from_xml_tags
from .rules import DEFAULT_KEEP, plain, should_translate

TAG_OPEN = re.compile(r"<(\d+)>")
TAG_CLOSE = re.compile(r"</(\d+)>")


def tags_ok(src: str, dst: str) -> bool:
    return (sorted(TAG_OPEN.findall(src)) == sorted(TAG_OPEN.findall(dst))
            and sorted(TAG_CLOSE.findall(src)) == sorted(TAG_CLOSE.findall(dst)))


def strip_tags(t: str) -> str:
    return re.sub(r"</?\d+>", "", t)


class Cache:
    """Basit JSON onbellek: ayni metin ayni saglayici+sozlukle tekrar ucretlendirilmez."""

    def __init__(self, path: str | None):
        self.path = path
        self.data: dict[str, str] = {}
        if path and os.path.exists(path):
            try:
                self.data = json.load(open(path, encoding="utf-8"))
            except Exception:
                self.data = {}

    @staticmethod
    def key(provider_name: str, glossary_sig: str, text: str) -> str:
        return hashlib.sha1(f"{provider_name}\x00{glossary_sig}\x00{text}".encode("utf-8")).hexdigest()

    def get(self, k):
        return self.data.get(k)

    def put(self, k, v):
        self.data[k] = v

    def save(self):
        if self.path:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            tmp = self.path + ".tmp"
            json.dump(self.data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
            os.replace(tmp, self.path)


class Cancelled(Exception):
    pass


def translate_units(units, provider: Provider, glossary: Glossary | None = None, cache: Cache | None = None,
                    progress=None, cancel=None, keep=DEFAULT_KEEP):
    """Donus: (ceviriler {id: metin}, uyarilar [metin], atlananlar [id])."""
    glossary = glossary or Glossary()
    sig = glossary.signature()
    todo, skipped = [], []
    for u in units:
        if should_translate(u["text"], keep_exact=keep):
            todo.append(u)
        else:
            skipped.append(u["id"])
    result: dict[str, str] = {}
    warnings: list[str] = []
    pending = []
    for u in todo:
        k = Cache.key(provider.name, sig, u["text"]) if cache else None
        hit = cache.get(k) if cache else None
        if hit is not None:
            result[u["id"]] = hit
        else:
            pending.append((u, k))
    n_total = max(1, len(pending))
    done = 0
    bs = provider.batch_size
    for i in range(0, len(pending), bs):
        if cancel and cancel():
            raise Cancelled()
        chunk = pending[i:i + bs]
        texts, maps = [], []
        for u, _ in chunk:
            t = u["text"]
            found = {}
            if glossary and not provider.handles_glossary:
                t, found = glossary.protect(t)
            texts.append(t)
            maps.append(found)
        try:
            out = provider.translate_batch(texts, glossary if provider.handles_glossary else None)
        except ProviderError as e:
            if "yeniden denenecek" in str(e):          # bicim hatasi: tek tek dene
                out = [provider.translate_batch([t], glossary if provider.handles_glossary else None)[0]
                       for t in texts]
            else:
                if cache:
                    cache.save()                       # o ana kadarki ilerleme kaybolmasin
                raise
        for (u, k), src_t, tr, found in zip(chunk, texts, out, maps):
            tr = Glossary.restore(tr, found) if found else tr
            if not tags_ok(u["text"], tr):
                warnings.append(f"{u['id']}: stil etiketleri bozuldu, düz metin kullanıldı")
                tr = strip_tags(tr)
            if "<x" in tr:
                tr = re.sub(r"</?x\d*\s*/?>", "", tr)
            result[u["id"]] = tr.strip()
            if cache and k:
                cache.put(k, result[u["id"]])
        done += len(chunk)
        if progress:
            progress(done / n_total, f"{done}/{len(pending)} metin çevrildi")
    if cache:
        cache.save()
    return result, warnings, skipped


# ------------------------------------------------------------------ TSV (elle / baska arac ile ceviri)
def export_tsv(units, path, only_translatable=True, keep=DEFAULT_KEEP):
    with open(path, "w", encoding="utf-8", newline="") as f:
        for u in units:
            if only_translatable and not should_translate(u["text"], keep_exact=keep):
                continue
            f.write(f"{u['id']}\t{u['text'].replace(chr(10), chr(92) + 'n')}\n")


def _read_text(path) -> str:
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16"):
        try:
            if enc == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1254", errors="replace")          # Windows Turkce (Notepad/Excel "ANSI")


_ID_LINE = re.compile(r"^\s*[\"']?(\d+\.\d+(?:\+\d+\.\d+)*)[\"']?[\s:;,|\-]+(.*)$")


def import_tsv(path, valid_ids=None):
    """Cevrilmis TSV'yi oku. Toleransli: BOM/UTF-16/ANSI, sekme yerine bosluk, tirnak, 'docno.' on eki.

    Donus: (ceviriler {id: metin}, bilgi {"lines": n, "bad": [ornek satirlar]}).
    """
    out, bad, n = {}, [], 0
    valid = set(valid_ids) if valid_ids is not None else None

    def norm(key):
        key = key.strip().strip("\"'").strip()
        if valid is None:
            return key
        parts = key.split("+")
        if all(p in valid for p in parts):
            return key
        short = ["\.".join(p.split(".")[-2:]) if p.count(".") >= 2 else p for p in parts]
        short = [".".join(p.split(".")[-2:]) for p in parts]
        return "+".join(short) if all(p in valid for p in short) else None

    for line in _read_text(path).splitlines():
        if not line.strip():
            continue
        n += 1
        key = text = None
        if "\t" in line:
            k, _, t = line.partition("\t")
            key, text = norm(k), t
        if key is None:
            m = _ID_LINE.match(line)
            if m:
                key, text = norm(m.group(1)), m.group(2)
        if key is None:
            if len(bad) < 3:
                bad.append(line[:80])
            continue
        text = text.strip()
        if len(text) >= 2 and text[0] == text[-1] == '"':
            text = text[1:-1].replace('""', '"')
        out[key] = text.replace("\\n", "\n")
    return out, {"lines": n, "bad": bad}
