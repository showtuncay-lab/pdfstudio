"""Ceviri arayuzu: ayar diyalogu, arka plan cevirmeni (QThread), gozden gecirme tablosu."""
from __future__ import annotations

import os

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QProgressDialog, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from ..core.ranges import parse_ranges
from ..translate import providers as prov
from ..translate.glossary import Glossary
from ..translate.pipeline import Cache, Cancelled, translate_units
from .dialogs import _Base, _path_row

CACHE_PATH = os.path.join(os.path.expanduser("~"), ".pdfstudio", "translation_cache.json")

MODES = [("deepl", "DeepL"), ("google", "Google Cloud Translation"), ("claude", "Claude (Anthropic API)"),
         ("manual", "API kullanma — dosyaya aktar / dosyadan al (elle)")]


class TranslateDialog(_Base):
    def __init__(self, parent, settings, page_count, default_out):
        super().__init__(parent, "Türkçeye çevir")
        self.settings = settings
        self.n = page_count
        form = QFormLayout()
        self.mode = QComboBox()
        for k, label in MODES:
            self.mode.addItem(label, k)
        last = settings.value("tr/provider", "deepl", str)
        self.mode.setCurrentIndex(max(0, [k for k, _ in MODES].index(last) if last in dict(MODES) else 0))
        form.addRow("Çeviri hizmeti:", self.mode)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API anahtarı:", self.key)
        self.remember = QCheckBox("Anahtarı bu bilgisayarda hatırla (şifrelenmeden saklanır)")
        self.remember.setChecked(settings.value("tr/remember", False, bool))
        form.addRow("", self.remember)
        self.model = QLineEdit(settings.value("tr/model", prov.ClaudeAPI.DEFAULT_MODEL, str))
        form.addRow("Claude modeli:", self.model)
        self.gloss = QLineEdit(settings.value("tr/glossary", "", str))
        self.gloss.setPlaceholderText("isteğe bağlı: terim sözlüğü (CSV: kaynak,Türkçe)")
        form.addRow("Sözlük:", _path_row(self.gloss, self._browse_gloss))
        self.pages = QLineEdit()
        self.pages.setPlaceholderText(f"boş = tüm sayfalar (1–{page_count})")
        form.addRow("Sayfalar:", self.pages)
        self.out = QLineEdit(default_out)
        form.addRow("Çıktı dosyası:", _path_row(self.out, self._browse_out))
        self.root.addLayout(form)
        note = QLabel("Metinler çeviri hizmetine gönderilir. Model kodları, URL, sayılar ve marka adları çevrilmez. "
                      "Sonuç, yazılmadan önce gözden geçirme ekranında düzenlenebilir.")
        note.setWordWrap(True)
        note.setStyleSheet("color:gray")
        self.root.addWidget(note)
        self.finish_layout("Başlat")
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()

    def _mode_changed(self):
        k = self.mode.currentData()
        api = k != "manual"
        self.key.setEnabled(api)
        self.remember.setEnabled(api)
        self.model.setEnabled(k == "claude")
        self.key.setText(self.settings.value(f"tr/key/{k}", "", str) if api and self.remember.isChecked() else "")

    def _browse_gloss(self):
        f, _ = QFileDialog.getOpenFileName(self, "Sözlük", self.gloss.text(), "CSV (*.csv *.txt);;Tümü (*)")
        if f:
            self.gloss.setText(f)

    def _browse_out(self):
        f, _ = QFileDialog.getSaveFileName(self, "Çıktı", self.out.text(), "PDF (*.pdf)")
        if f:
            self.out.setText(f if f.lower().endswith(".pdf") else f + ".pdf")

    def validate(self):
        k = self.mode.currentData()
        if k != "manual" and not self.key.text().strip():
            raise ValueError("API anahtarını girin.")
        if self.pages.text().strip():
            parse_ranges(self.pages.text(), self.n)
        if self.gloss.text().strip():
            try:
                Glossary.load(self.gloss.text().strip())
            except Exception as e:
                raise ValueError(f"Sözlük okunamadı: {e}") from None
        if not self.out.text().strip():
            raise ValueError("Çıktı dosyasını belirtin.")

    def params(self):
        k = self.mode.currentData()
        s = self.settings
        s.setValue("tr/provider", k)
        s.setValue("tr/remember", self.remember.isChecked())
        s.setValue("tr/model", self.model.text().strip())
        s.setValue("tr/glossary", self.gloss.text().strip())
        if k != "manual":
            s.setValue(f"tr/key/{k}", self.key.text().strip() if self.remember.isChecked() else "")
        return {"mode": k, "key": self.key.text().strip(), "model": self.model.text().strip(),
                "glossary": self.gloss.text().strip(), "ranges": self.pages.text().strip(),
                "out": self.out.text().strip()}


class TranslateWorker(QThread):
    progress = Signal(float, str)
    finished_ok = Signal(dict, list, list)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, units, mode, key, model, glossary_path, parent=None):
        super().__init__(parent)
        self.units, self.mode, self.key, self.model, self.glossary_path = units, mode, key, model, glossary_path
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            cls = prov.PROVIDERS[self.mode]
            provider = cls(self.key, model=self.model)
            gl = Glossary.load(self.glossary_path) if self.glossary_path else Glossary()
            res, warns, skipped = translate_units(self.units, provider, gl, Cache(CACHE_PATH),
                                                  progress=lambda f, t: self.progress.emit(f, t),
                                                  cancel=lambda: self._cancel)
            self.finished_ok.emit(res, warns, skipped)
        except Cancelled:
            self.cancelled.emit()
        except prov.ProviderError as e:
            self.failed.emit(str(e))
        except Exception as e:
            self.failed.emit(f"Beklenmeyen hata: {e}")


def make_progress(parent, worker: TranslateWorker) -> QProgressDialog:
    dlg = QProgressDialog("Çeviri hizmetine gönderiliyor…", "İptal", 0, 1000, parent)
    dlg.setWindowTitle("PDF Studio")
    dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setMinimumWidth(380)
    dlg.canceled.connect(worker.cancel)
    worker.progress.connect(lambda f, t: (dlg.setValue(int(f * 1000)), dlg.setLabelText(t)))
    return dlg


class ReviewDialog(_Base):
    """Cevirileri yazmadan once gozden gecir: duzenle, istemediklerini isaretten cikar."""

    def __init__(self, parent, units, translations, warnings):
        super().__init__(parent, "Çeviriyi gözden geçir")
        self.resize(980, 640)
        self.units = {u["id"]: u for u in units}
        ids = [i for i in translations if i in self.units]
        self.ids = ids
        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Ara (orijinal veya çeviri)…")
        self.filter.textChanged.connect(self._filter)
        top.addWidget(self.filter, 1)
        self.count = QLabel("")
        top.addWidget(self.count)
        self.root.addLayout(top)
        self.table = QTableWidget(len(ids), 4)
        self.table.setHorizontalHeaderLabels(["Yaz", "Sayfa", "Orijinal", "Türkçe (düzenlenebilir)"])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setWordWrap(True)
        self.table.verticalHeader().setVisible(False)
        for r, i in enumerate(ids):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(r, 0, chk)
            pg = QTableWidgetItem(str(self.units[i]["page"] + 1))
            pg.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(r, 1, pg)
            src = QTableWidgetItem(_plain(self.units[i]["text"]))
            src.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(r, 2, src)
            self.table.setItem(r, 3, QTableWidgetItem(translations[i]))
        self.table.resizeRowsToContents()
        self.root.addWidget(self.table, 1)
        tip = "Not: <1>…</1> gibi etiketler kalın/renkli kısımları belirtir; çeviride yerlerini koruyun."
        if warnings:
            tip += f"\n{len(warnings)} uyarı: " + "; ".join(warnings[:3])
        lab = QLabel(tip)
        lab.setStyleSheet("color:gray")
        lab.setWordWrap(True)
        self.root.addWidget(lab)
        self.finish_layout("Çeviriyi PDF'e yaz")
        self._filter()

    def _filter(self):
        q = self.filter.text().strip().lower()
        shown = 0
        for r in range(self.table.rowCount()):
            hay = (self.table.item(r, 2).text() + " " + self.table.item(r, 3).text()).lower()
            vis = (not q) or q in hay
            self.table.setRowHidden(r, not vis)
            shown += vis
        self.count.setText(f"{shown} / {self.table.rowCount()} metin")

    def result_translations(self) -> dict[str, str]:
        out = {}
        for r, i in enumerate(self.ids):
            if self.table.item(r, 0).checkState() == Qt.CheckState.Checked:
                t = self.table.item(r, 3).text().strip()
                if t:
                    out[i] = t
        return out


def _plain(t: str) -> str:
    import re
    return re.sub(r"</?\d+>", "", t)
