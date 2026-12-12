import json

import pymupdf
import pytest

from pdfstudio.core import jobs
from pdfstudio.translate import providers as prov
from pdfstudio.translate.glossary import Glossary
from pdfstudio.translate.pipeline import (Cache, Cancelled, export_tsv, import_tsv, tags_ok, translate_units)
from pdfstudio.translate.rules import should_translate
from pdfstudio.translate.units import extract


def make_doc():
    d = pymupdf.open()
    pg = d.new_page(width=400, height=400)
    pg.insert_text((40, 60), "Hello world product", fontsize=16, fontname="hebo")
    pg.insert_textbox(pymupdf.Rect(40, 100, 300, 160), "This display supports easy management and flexible use.",
                      fontsize=11)
    pg.insert_text((40, 250), "VIS-A2T200", fontsize=11)
    pg.insert_text((40, 280), "12345", fontsize=11)
    return d


def test_rules():
    assert should_translate("Hello world")
    for t in ("VIS-A2T200", "12345", "•", "www.smarttech.com", "info@x.com", "4K", "IP65"):
        assert not should_translate(t), t
    assert not should_translate("SMART", keep_exact=["SMART"])
    assert should_translate("<1>Bold</1> text")


def test_extract_units():
    d = make_doc()
    us = extract(d)
    texts = [u["text"] for u in us]
    assert any(t.startswith("Hello world") for t in texts)
    assert any("easy management" in t for t in texts)
    assert all(u["id"].startswith("0.") for u in us)


def test_glossary_protect_restore():
    g = Glossary({"hand-in-hand": "el ele", "Control": "Kontrol"})
    t, found = g.protect("Works hand-in-hand with Control panel")
    assert "<x1/>" in t and "hand-in-hand" not in t
    assert Glossary.restore(t.replace("Works", "Çalışır"), found).startswith("Çalışır el ele")
    assert "<x1></x1>" not in Glossary.restore("a <x1></x1> b", {1: "T"})


def test_glossary_csv(tmp_path):
    p = tmp_path / "g.csv"
    p.write_text("source,target\nBeamforming,Hüzme şekillendirme\n# yorum,x\n", encoding="utf-8")
    g = Glossary.load(str(p))
    assert g.pairs == {"Beamforming": "Hüzme şekillendirme"}


def test_pipeline_cache_and_skip(tmp_path):
    d = make_doc()
    us = extract(d)
    mp = prov.MockProvider()
    cache = Cache(str(tmp_path / "c.json"))
    res, warns, skipped = translate_units(us, mp, Glossary(), cache)
    assert all(v.startswith("TR: ") for v in res.values())
    assert any(u["text"] == "VIS-A2T200" for u in us if u["id"] in skipped)
    calls = mp.calls
    res2, _, _ = translate_units(us, mp, Glossary(), Cache(str(tmp_path / "c.json")))
    assert mp.calls == calls and res2 == res               # tamami onbellekten


def test_pipeline_tag_validation_and_cancel():
    class Bad(prov.MockProvider):
        def translate_batch(self, texts, glossary=None):
            return ["bozuk <9>etiket" for _ in texts]
    u = [{"id": "0.0", "text": "A <1>bold</1> word here", "page": 0}]
    res, warns, _ = translate_units(u, Bad())
    assert res["0.0"] == "bozuk etiket" and warns
    assert tags_ok("<1>a</1>", "<1>b</1>") and not tags_ok("<1>a</1>", "b")
    with pytest.raises(Cancelled):
        translate_units(u, prov.MockProvider(), cancel=lambda: True)


def test_deepl_request_shape(monkeypatch):
    seen = {}

    def fake(url, payload, headers, timeout=60, retries=4):
        seen.update(url=url, payload=payload, headers=headers)
        return {"translations": [{"text": t.replace("Hi", "Selam")} for t in payload["text"]]}
    monkeypatch.setattr(prov, "_http_json", fake)
    out = prov.DeepL("abc:fx").translate_batch(["Hi <1>there</1>"])
    assert out == ["Selam <1>there</1>"]
    assert seen["url"].startswith("https://api-free.deepl.com") and seen["payload"]["text"] == ["Hi <s1>there</s1>"]
    assert seen["payload"]["target_lang"] == "TR" and seen["headers"]["Authorization"] == "DeepL-Auth-Key abc:fx"
    with pytest.raises(prov.ProviderError):
        prov.DeepL("").translate_batch(["x"])


def test_google_and_claude_parsing(monkeypatch):
    monkeypatch.setattr(prov, "_http_json", lambda *a, **k: {"data": {"translations": [
        {"translatedText": "Merhaba &amp; <s1>d&uuml;nya</s1>"}]}})
    assert prov.GoogleTranslate("k").translate_batch(["x"]) == ["Merhaba & <1>dünya</1>"]
    monkeypatch.setattr(prov, "_http_json", lambda *a, **k: {"content": [{"type": "text", "text": '```json\n["a", "b"]\n```'}]})
    assert prov.ClaudeAPI("k").translate_batch(["x", "y"], Glossary({"a": "b"})) == ["a", "b"]
    monkeypatch.setattr(prov, "_http_json", lambda *a, **k: {"content": [{"type": "text", "text": '["a"]'}]})
    with pytest.raises(prov.ProviderError):
        prov.ClaudeAPI("k").translate_batch(["x", "y"])


def test_tsv_roundtrip(tmp_path):
    us = extract(make_doc())
    p = str(tmp_path / "t.tsv")
    export_tsv(us, p)
    d, _ = import_tsv(p)
    assert d and all("VIS-A2T200" != v for v in d.values())


def test_jobs_extract_apply_roundtrip(tmp_path):
    d = make_doc()
    noop = lambda f, t="": None
    r = jobs.job_tr_extract(d, {}, noop)
    units = r["units"]
    trs = {u["id"]: "Türkçe şğıİ " + u["text"][:10] for u in units if should_translate(u["text"])}
    out = str(tmp_path / "o.pdf")
    res = jobs.job_tr_apply(d, {"units": units, "translations": trs, "out": out}, noop)
    t = pymupdf.open(out)[0].get_text()
    assert "Türkçe şğıİ" in t and "Hello world" not in t and "VIS-A2T200" in t
    assert d[0].get_text().count("Hello world") == 1       # kaynak belge degismedi


def test_import_tsv_tolerant(tmp_path):
    ids = ["0.0", "0.1", "1.0", "1.1+1.2"]
    p = tmp_path / "t.tsv"
    # BOM + CRLF + bosluk ayiracli satir + tirnakli + docno on ekli + cop satir
    p.write_bytes("\ufeff0.0\tMerhaba\r\n0.1 Dünya şğı\r\n\"1.0\"\t\"Tırnaklı \"\"x\"\"\"\r\n9.1.1\tYok\r\nçöp satır\r\n".encode("utf-8"))
    out, info = import_tsv(str(p), valid_ids=ids)
    assert out["0.0"] == "Merhaba" and out["0.1"] == "Dünya şğı" and out["1.0"] == 'Tırnaklı "x"'
    assert info["bad"] and "çöp" in info["bad"][0] or "9.1.1" in info["bad"][0]
    q = tmp_path / "u.tsv"                                   # ANSI (cp1254) + 3 parcali kimlik
    q.write_bytes("0.0.1\tİyi şey\n".encode("cp1254"))
    out, _ = import_tsv(str(q), valid_ids=ids)
    assert out == {"0.1": "İyi şey"}
    r = tmp_path / "v.tsv"                                   # UTF-16
    r.write_bytes("0.0\tÇok güzel\n".encode("utf-16"))
    assert import_tsv(str(r), valid_ids=ids)[0] == {"0.0": "Çok güzel"}
