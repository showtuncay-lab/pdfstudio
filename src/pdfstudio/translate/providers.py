"""Ceviri saglayicilari. Hepsi ayni arayuz: translate_batch(metinler) -> cevirilen metinler.

Metinlerdeki <1>..</1> gibi stil etiketleri saglayiciya <s1>..</s1> olarak gider (XML adi rakamla baslayamaz).
"""
from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.request


class ProviderError(Exception):
    pass


def _http_json(url: str, payload: dict, headers: dict, timeout=60, retries=4):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
    delay = 1.5
    last = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            if e.code in (429, 500, 502, 503, 504, 529) and attempt < retries:
                last = f"HTTP {e.code}"
                time.sleep(delay)
                delay *= 2
                continue
            if e.code in (401, 403):
                raise ProviderError(f"API anahtarı reddedildi (HTTP {e.code}). Anahtarı kontrol edin.") from e
            if e.code == 456:
                raise ProviderError("DeepL kotası doldu (HTTP 456).") from e
            raise ProviderError(f"Sunucu hatası HTTP {e.code}: {body}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = str(e)
            if attempt < retries:
                time.sleep(delay)
                delay *= 2
                continue
            raise ProviderError(f"Bağlantı kurulamadı: {last}") from e
    raise ProviderError(f"İstek başarısız: {last}")


def to_xml_tags(t: str) -> str:
    return re.sub(r"<(/?)(\d+)>", r"<\1s\2>", t)


def from_xml_tags(t: str) -> str:
    return re.sub(r"<(/?)s(\d+)>", r"<\1\2>", t)


class Provider:
    name = "?"
    needs_key = True
    handles_glossary = False        # True: sozluk istemde verilir; False: yer tutucu ile korunur
    batch_size = 40

    def __init__(self, api_key: str = "", **opts):
        self.api_key = (api_key or "").strip()
        self.opts = opts

    def translate_batch(self, texts: list[str], glossary=None) -> list[str]:
        raise NotImplementedError

    def check(self):
        if self.needs_key and not self.api_key:
            raise ProviderError(f"{self.name} için API anahtarı girilmemiş.")


class DeepL(Provider):
    name = "DeepL"
    batch_size = 40

    def _url(self):
        host = "api-free.deepl.com" if self.api_key.endswith(":fx") else "api.deepl.com"
        return f"https://{host}/v2/translate"

    def translate_batch(self, texts, glossary=None):
        self.check()
        payload = {"text": [to_xml_tags(t) for t in texts], "source_lang": "EN", "target_lang": "TR",
                   "tag_handling": "xml", "ignore_tags": ["x"], "preserve_formatting": True,
                   "split_sentences": "nonewlines"}
        d = _http_json(self._url(), payload, {"Authorization": f"DeepL-Auth-Key {self.api_key}"})
        out = [from_xml_tags(x["text"]) for x in d["translations"]]
        if len(out) != len(texts):
            raise ProviderError("DeepL yanıt sayısı beklenenden farklı.")
        return out


class GoogleTranslate(Provider):
    name = "Google Cloud Translation"
    batch_size = 40

    def translate_batch(self, texts, glossary=None):
        self.check()
        url = "https://translation.googleapis.com/language/translate/v2?key=" + self.api_key
        d = _http_json(url, {"q": [to_xml_tags(t) for t in texts], "source": "en", "target": "tr", "format": "html"}, {})
        out = [from_xml_tags(html.unescape(x["translatedText"])) for x in d["data"]["translations"]]
        if len(out) != len(texts):
            raise ProviderError("Google yanıt sayısı beklenenden farklı.")
        return out


class ClaudeAPI(Provider):
    name = "Claude (Anthropic API)"
    handles_glossary = True
    batch_size = 25
    DEFAULT_MODEL = "claude-sonnet-5-5"

    PROMPT = (
        "You translate product-brochure text from English to Turkish for a printed PDF. Rules:\n"
        "- Natural, concise marketing/technical Turkish (Türkçe karakterler: ç ğ ı İ ö ş ü).\n"
        "- Keep model codes, brand names, URLs, numbers and units unchanged.\n"
        "- Keep tags like <1>…</1> exactly where they belong around the corresponding translated words; "
        "never add or drop tags.\n"
        "- Keep text length similar to the original when possible (it must fit the same box).\n"
        "- Keep a leading bullet character if present.\n"
        "{glossary}"
        "Input is a JSON array of strings. Output ONLY a JSON array of the same length with the translations."
    )

    def translate_batch(self, texts, glossary=None):
        self.check()
        g = ""
        if glossary:
            g = "- Mandatory terminology (source = target):\n" + "\n".join(
                f"  {k} = {v}" for k, v in glossary.pairs.items()) + "\n"
        payload = {"model": self.opts.get("model") or self.DEFAULT_MODEL, "max_tokens": 8000,
                   "system": self.PROMPT.format(glossary=g),
                   "messages": [{"role": "user", "content": json.dumps(texts, ensure_ascii=False)}]}
        d = _http_json("https://api.anthropic.com/v1/messages", payload,
                       {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}, timeout=120)
        text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text").strip()
        m = re.search(r"\[.*\]", text, re.S)
        try:
            out = json.loads(m.group(0)) if m else None
        except json.JSONDecodeError:
            out = None
        if not isinstance(out, list) or len(out) != len(texts) or not all(isinstance(x, str) for x in out):
            raise ProviderError("Claude yanıtı çözümlenemedi (liste uzunluğu uyuşmuyor); yeniden denenecek.")
        return out


class MockProvider(Provider):
    """Test icin: ağ yok. Metne 'TR:' ekler, etiketleri korur."""
    name = "Sahte (test)"
    needs_key = False

    def __init__(self, api_key="", **opts):
        super().__init__(api_key, **opts)
        self.calls = 0

    def translate_batch(self, texts, glossary=None):
        self.calls += 1
        return ["TR: " + t for t in texts]


PROVIDERS = {"deepl": DeepL, "google": GoogleTranslate, "claude": ClaudeAPI, "mock": MockProvider}
