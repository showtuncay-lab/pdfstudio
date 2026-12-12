"""Islem diyaloglari: birlestir, bol, sayfa cikar, kucult + ilerleme."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QTextEdit, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QProgressDialog,
                               QPlainTextEdit, QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget)

from ..core.ranges import parse_range_groups, parse_ranges


def _path_row(edit: QLineEdit, on_browse) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    b = QPushButton("Gözat…")
    b.clicked.connect(on_browse)
    lay.addWidget(edit, 1)
    lay.addWidget(b)
    return w


class _Base(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(520)
        self.root = QVBoxLayout(self)
        self.err = QLabel("")
        self.err.setStyleSheet("color:#c0392b")
        self.err.setWordWrap(True)
        self.btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.btns.accepted.connect(self._try_accept)
        self.btns.rejected.connect(self.reject)

    def finish_layout(self, ok_text):
        self.root.addWidget(self.err)
        self.root.addWidget(self.btns)
        self.btns.button(QDialogButtonBox.StandardButton.Ok).setText(ok_text)
        self.btns.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")

    def _try_accept(self):
        try:
            self.validate()
        except ValueError as e:
            self.err.setText(str(e))
            return
        self.accept()

    def validate(self): ...


class MergeDialog(_Base):
    def __init__(self, parent, start_dir="", files=None):
        super().__init__(parent, "PDF dosyalarını birleştir")
        self._dir = start_dir
        self.root.addWidget(QLabel("Birleştirilecek dosyalar (sıra önemlidir):"))
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setMinimumHeight(180)
        row = QHBoxLayout()
        for text, fn in (("Ekle…", self.add), ("Çıkar", self.remove), ("Yukarı", lambda: self.move(-1)),
                         ("Aşağı", lambda: self.move(1))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        self.root.addWidget(self.list)
        self.root.addLayout(row)
        form = QFormLayout()
        self.out = QLineEdit()
        form.addRow("Çıktı dosyası:", _path_row(self.out, self.browse))
        self.bm = QCheckBox("Her dosya için yer imi ekle")
        self.bm.setChecked(True)
        form.addRow("", self.bm)
        self.root.addLayout(form)
        self.finish_layout("Birleştir")
        for f in files or []:
            self._add_file(f)

    def _add_file(self, f):
        it = QListWidgetItem(f)
        it.setToolTip(f)
        self.list.addItem(it)
        if not self.out.text():
            self.out.setText(os.path.join(os.path.dirname(f), "Birlesmis.pdf"))

    def add(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "PDF seç", self._dir, "PDF dosyaları (*.pdf)")
        for f in fs:
            self._dir = os.path.dirname(f)
            self._add_file(f)

    def remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))

    def move(self, d):
        rows = sorted(self.list.row(i) for i in self.list.selectedItems())
        if not rows:
            return
        if d < 0 and rows[0] == 0 or d > 0 and rows[-1] == self.list.count() - 1:
            return
        for r in (rows if d < 0 else reversed(rows)):
            it = self.list.takeItem(r)
            self.list.insertItem(r + d, it)
            it.setSelected(True)

    def browse(self):
        f, _ = QFileDialog.getSaveFileName(self, "Çıktı", self.out.text() or self._dir, "PDF (*.pdf)")
        if f:
            self.out.setText(f if f.lower().endswith(".pdf") else f + ".pdf")

    def validate(self):
        if self.list.count() < 2:
            raise ValueError("En az 2 dosya ekleyin.")
        out = self.out.text().strip()
        if not out:
            raise ValueError("Çıktı dosyasını belirtin.")
        files = [self.list.item(i).text() for i in range(self.list.count())]
        if os.path.abspath(out) in [os.path.abspath(f) for f in files]:
            raise ValueError("Çıktı dosyası, birleştirilen dosyalardan biri olamaz.")

    def params(self):
        return {"files": [{"path": self.list.item(i).text()} for i in range(self.list.count())],
                "out": self.out.text().strip(), "bookmarks": self.bm.isChecked()}


class SplitDialog(_Base):
    def __init__(self, parent, page_count, has_bookmarks, stem, start_dir):
        super().__init__(parent, "PDF'i böl")
        self.n = page_count
        self.stem = stem
        self.r_every = QRadioButton("Her şu kadar sayfada bir:")
        self.every = QSpinBox()
        self.every.setRange(1, max(1, page_count))
        self.every.setValue(min(10, max(1, page_count)))
        self.r_ranges = QRadioButton("Aralıklara göre (virgülle ayır):")
        self.ranges = QLineEdit()
        self.ranges.setPlaceholderText("ör. 1-3, 4-10, 11-")
        self.r_bm = QRadioButton("Üst düzey yer imlerine göre")
        self.r_bm.setEnabled(has_bookmarks)
        if not has_bookmarks:
            self.r_bm.setToolTip("Belgede yer imi yok")
        self.r_every.setChecked(True)
        r1 = QHBoxLayout()
        r1.addWidget(self.r_every)
        r1.addWidget(self.every)
        r1.addWidget(QLabel("sayfa"))
        r1.addStretch(1)
        r2 = QHBoxLayout()
        r2.addWidget(self.r_ranges)
        r2.addWidget(self.ranges, 1)
        self.root.addWidget(QLabel(f"Belge {page_count} sayfa."))
        self.root.addLayout(r1)
        self.root.addLayout(r2)
        self.root.addWidget(self.r_bm)
        self.outdir = QLineEdit(os.path.join(start_dir, stem + " - bölümler"))
        form = QFormLayout()
        form.addRow("Çıktı klasörü:", _path_row(self.outdir, self.browse))
        self.root.addLayout(form)
        self.finish_layout("Böl")

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Klasör seç", self.outdir.text())
        if d:
            self.outdir.setText(d)

    def validate(self):
        if self.r_ranges.isChecked():
            try:
                parse_range_groups(self.ranges.text(), self.n)
            except ValueError as e:
                raise ValueError(str(e)) from None
        if not self.outdir.text().strip():
            raise ValueError("Çıktı klasörünü belirtin.")

    def params(self):
        mode = "every" if self.r_every.isChecked() else "ranges" if self.r_ranges.isChecked() else "bookmarks"
        return {"mode": mode, "every": self.every.value(), "ranges": self.ranges.text(),
                "outdir": self.outdir.text().strip(), "stem": self.stem}


class ExtractDialog(_Base):
    def __init__(self, parent, page_count, initial, default_out):
        super().__init__(parent, "Sayfaları çıkar")
        self.n = page_count
        form = QFormLayout()
        self.ranges = QLineEdit(initial)
        self.ranges.setPlaceholderText("ör. 1-3, 5, 8-")
        form.addRow(f"Sayfalar (1–{page_count}):", self.ranges)
        self.out = QLineEdit(default_out)
        form.addRow("Çıktı dosyası:", _path_row(self.out, self.browse))
        self.root.addLayout(form)
        self.finish_layout("Çıkar")

    def browse(self):
        f, _ = QFileDialog.getSaveFileName(self, "Çıktı", self.out.text(), "PDF (*.pdf)")
        if f:
            self.out.setText(f if f.lower().endswith(".pdf") else f + ".pdf")

    def validate(self):
        try:
            parse_ranges(self.ranges.text(), self.n)
        except ValueError as e:
            raise ValueError(str(e)) from None
        if not self.out.text().strip():
            raise ValueError("Çıktı dosyasını belirtin.")

    def params(self):
        return {"ranges": self.ranges.text(), "out": self.out.text().strip()}


class CompressDialog(_Base):
    PRESETS = [
        ("light", "Hafif — kayıpsız", "Görüntü kalitesi aynı kalır; yalnızca yapı temizlenir/sıkıştırılır."),
        ("medium", "Orta — ~150 dpi", "Ekran ve çoğu yazıcı için yeterli; genelde en iyi denge."),
        ("strong", "Güçlü — ~100 dpi", "En küçük dosya (e-posta için); görseller belirgin yumuşar."),
    ]

    def __init__(self, parent, default_out, size_text):
        super().__init__(parent, "Dosya boyutunu küçült")
        self.root.addWidget(QLabel(f"Şimdiki boyut: {size_text}\nOrijinal dosyaya dokunulmaz; sonuç ayrı bir dosyaya yazılır."))
        self.radios = {}
        for key, title, tip in self.PRESETS:
            r = QRadioButton(f"{title}")
            r.setToolTip(tip)
            self.radios[key] = r
            self.root.addWidget(r)
            lab = QLabel("     " + tip)
            lab.setStyleSheet("color:gray")
            self.root.addWidget(lab)
        self.radios["medium"].setChecked(True)
        form = QFormLayout()
        self.out = QLineEdit(default_out)
        form.addRow("Çıktı dosyası:", _path_row(self.out, self.browse))
        self.root.addLayout(form)
        self.finish_layout("Küçült")

    def browse(self):
        f, _ = QFileDialog.getSaveFileName(self, "Çıktı", self.out.text(), "PDF (*.pdf)")
        if f:
            self.out.setText(f if f.lower().endswith(".pdf") else f + ".pdf")

    def validate(self):
        if not self.out.text().strip():
            raise ValueError("Çıktı dosyasını belirtin.")

    def params(self):
        key = next(k for k, r in self.radios.items() if r.isChecked())
        return {"preset": key, "out": self.out.text().strip()}


class JobProgress(QProgressDialog):
    """Ilerleme penceresi (iptal yok: sunucu isi bitirir). Pencere kapatilamaz."""

    def __init__(self, parent, title):
        super().__init__(title, None, 0, 1000, parent)
        self.setWindowTitle("PDF Studio")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setMinimumDuration(0)
        self.setAutoClose(False)
        self.setAutoReset(False)
        self.setMinimumWidth(380)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.setValue(0)

    def update_progress(self, frac, text):
        self.setValue(int(max(0.0, min(1.0, frac)) * 1000))
        if text:
            self.setLabelText(text)


class TextEditDialog(_Base):
    def __init__(self, parent, info: dict):
        super().__init__(parent, "Metni düzenle")
        self.setMinimumWidth(560)
        self.info = info
        self.edit = QTextEdit()
        self.edit.setAcceptRichText(False)
        self.edit.setStyleSheet("QTextEdit{background:#ffffff;}")   # PDF renkleri her temada okunsun
        self.edit.setMinimumHeight(150)
        self.root.addWidget(QLabel("Metin (satır sonu = Enter):"))
        self.root.addWidget(self.edit)
        form = QFormLayout()
        self.size = QDoubleSpinBox()
        self.size.setRange(1, 400)
        self.size.setDecimals(1)
        self.size.setValue(round(info["size"], 1))
        self.size.setSuffix(" pt")
        form.addRow("Yazı boyutu:", self.size)
        self.bold = QCheckBox("Kalın")
        form.addRow("", self.bold)
        self.align = QComboBox()
        self.align.addItems(["Sola", "Ortaya", "Sağa"])
        self.align.setCurrentIndex(int(info["align"]))
        form.addRow("Hizalama:", self.align)
        r, g, b = (int(round(c * 255)) for c in info["color"])
        self._color = QColor(r, g, b)
        self.color_btn = QPushButton()
        self.color_btn.clicked.connect(self._pick)
        self._paint_color()
        form.addRow("Renk:", self.color_btn)
        self.root.addLayout(form)
        hint = QLabel("Biçimi (kalın, boyut, renk) yalnızca bir kısım için değiştirmek istiyorsanız önce o kelimeleri "
                      "fareyle seçin. Seçim yoksa değişiklik tüm metne uygulanır.")
        hint.setStyleSheet("color:gray")
        hint.setWordWrap(True)
        self.root.addWidget(hint)
        note = "Yazı tipi: gömülü Inter kullanılır (Türkçe karakterler dahil). Orijinal yazı tipi birebir korunmaz."
        lab = QLabel(note)
        lab.setStyleSheet("color:gray")
        lab.setWordWrap(True)
        self.root.addWidget(lab)
        self._busy = False
        self._fill(info)
        self.edit.selectionChanged.connect(self._sync)
        self.edit.cursorPositionChanged.connect(self._sync)
        self.bold.clicked.connect(self._apply_fmt)
        self.size.valueChanged.connect(self._apply_fmt)
        self.finish_layout("Uygula")

    # ---- bicim: her karakterin kendi bicimi QTextEdit icinde tutulur ----
    def _fmt(self, bold, color, size):
        f = QTextCharFormat()
        f.setFontWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
        f.setForeground(QColor.fromRgbF(*color))
        f.setFontPointSize(max(1.0, float(size)))
        return f

    def _fill(self, info):
        text = info["text"]
        base = (bool(info["bold"]), tuple(info["color"]), float(info["size"]))
        self.edit.setPlainText(text)
        cur = QTextCursor(self.edit.document())
        cur.select(QTextCursor.SelectionType.Document)
        cur.setCharFormat(self._fmt(*base))
        sts = info.get("styles")
        if not sts:
            sts = [[a, b, True, base[1], base[2]] for a, b in (info.get("runs") or [])]
        if info["bold"]:
            sts = [[a, b, True, c, z] for a, b, _bo, c, z in sts]
        for a, b, bo, col, sz in sts:
            cur.setPosition(max(0, min(a, len(text))))
            cur.setPosition(max(0, min(b, len(text))), QTextCursor.MoveMode.KeepAnchor)
            cur.setCharFormat(self._fmt(bo or base[0], col, sz))
        c0 = self.edit.textCursor()
        c0.setPosition(0)
        self.edit.setTextCursor(c0)
        self._sync()

    def _char_fmt(self, pos):
        c = QTextCursor(self.edit.document())
        c.setPosition(pos + 1)
        f = c.charFormat()
        col = f.foreground().color() if f.foreground().style() != Qt.BrushStyle.NoBrush else self._color
        return (f.fontWeight() >= 600, col, f.fontPointSize() or self.size.value())

    def _sync(self):
        if self._busy:
            return
        c = self.edit.textCursor()
        doc = self.edit.document()
        n = doc.characterCount() - 1
        if c.hasSelection():
            idx = [i for i in range(c.selectionStart(), c.selectionEnd()) if not doc.characterAt(i).isspace()]
        else:
            pos = max(0, c.position() - 1) if c.position() > 0 else 0
            idx = [min(pos, n - 1)] if n > 0 else []
        if not idx:
            return
        fm = [self._char_fmt(i) for i in idx]
        self._busy = True
        self.bold.setChecked(all(f[0] for f in fm))
        self.size.setValue(round(fm[0][2], 1))
        self._color = QColor(fm[0][1])
        self._paint_color()
        self._busy = False

    def _apply_fmt(self, *_):
        """Kalin/boyut/renk degisikligini secime (yoksa tum metne) uygular."""
        if self._busy:
            return
        c = self.edit.textCursor()
        if not c.hasSelection():
            c.select(QTextCursor.SelectionType.Document)
        f = QTextCharFormat()
        f.setFontWeight(QFont.Weight.Bold if self.bold.isChecked() else QFont.Weight.Normal)
        f.setFontPointSize(self.size.value())
        f.setForeground(self._color)
        c.mergeCharFormat(f)

    def _paint_color(self):
        c = self._color
        self.color_btn.setText(c.name().upper())
        self.color_btn.setStyleSheet(f"background:{c.name()};color:{'#000' if c.lightness() > 128 else '#fff'}")

    def _pick(self):
        c = QColorDialog.getColor(self._color, self, "Renk")
        if c.isValid():
            self._color = c
            self._paint_color()
            self._apply_fmt()

    def params(self):
        text = self.edit.toPlainText()
        fm = [self._char_fmt(i) for i in range(len(text))]
        key = lambda f: (bool(f[0]), (round(f[1].redF(), 4), round(f[1].greenF(), 4), round(f[1].blueF(), 4)), round(f[2], 1))
        vis = [key(f) for ch, f in zip(text, fm) if not ch.isspace()]
        uniq = set(vis)
        base = max(uniq, key=vis.count) if uniq else (False, (0, 0, 0), self.size.value())
        out = {"text": text, "size": base[2], "bold": base[0], "align": self.align.currentIndex(),
               "color": list(base[1]), "styles": []}
        if len(uniq) > 1:
            styles, i = [], 0
            while i < len(text):
                k = key(fm[i])
                j = i
                while j < len(text) and key(fm[j]) == k:
                    j += 1
                styles.append([i, j, k[0], list(k[1]), k[2]])
                i = j
            out["styles"] = styles
        return out


class ConvertDialog(_Base):
    """PDF -> Word / Excel / metin / resim."""
    FORMATS = [("docx", "Word (.docx)", ".docx"), ("xlsx", "Excel (.xlsx) — tabloları aktarır", ".xlsx"),
               ("text", "Düz metin (.txt)", ".txt"), ("images", "Resimler (sayfa başına PNG/JPG)", "")]

    def __init__(self, parent, page_count, stem, start_dir):
        super().__init__(parent, "PDF'i dönüştür")
        self.n, self.stem, self.dir = page_count, stem, start_dir
        form = QFormLayout()
        self.fmt = QComboBox()
        for k, label, _ in self.FORMATS:
            self.fmt.addItem(label, k)
        form.addRow("Hedef biçim:", self.fmt)
        self.pages = QLineEdit()
        self.pages.setPlaceholderText(f"boş = tüm sayfalar (1–{page_count})")
        form.addRow("Sayfalar:", self.pages)
        self.imgfmt = QComboBox()
        self.imgfmt.addItems(["png", "jpg"])
        form.addRow("Resim türü:", self.imgfmt)
        self.dpi = QSpinBox()
        self.dpi.setRange(36, 600)
        self.dpi.setValue(150)
        form.addRow("Çözünürlük (dpi):", self.dpi)
        self.out = QLineEdit()
        form.addRow("Çıktı:", _path_row(self.out, self.browse))
        self.root.addLayout(form)
        note = QLabel("Taranmış (görsel) sayfalar Word/Excel/metne dönmez; önce Araçlar → OCR uygulayın.")
        note.setStyleSheet("color:gray")
        note.setWordWrap(True)
        self.root.addWidget(note)
        self.finish_layout("Dönüştür")
        self.fmt.currentIndexChanged.connect(self._changed)
        self._changed()

    def _changed(self):
        k = self.fmt.currentData()
        img = k == "images"
        self.imgfmt.setEnabled(img)
        self.dpi.setEnabled(img)
        if img:
            self.out.setText(os.path.join(self.dir, self.stem + " - resimler"))
        else:
            ext = next(e for kk, _, e in self.FORMATS if kk == k)
            self.out.setText(os.path.join(self.dir, self.stem + ext))

    def browse(self):
        if self.fmt.currentData() == "images":
            d = QFileDialog.getExistingDirectory(self, "Klasör", self.out.text())
            if d:
                self.out.setText(d)
        else:
            f, _ = QFileDialog.getSaveFileName(self, "Çıktı", self.out.text())
            if f:
                self.out.setText(f)

    def validate(self):
        if self.pages.text().strip():
            parse_ranges(self.pages.text(), self.n)
        if not self.out.text().strip():
            raise ValueError("Çıktıyı belirtin.")

    def params(self):
        k = self.fmt.currentData()
        base = {"ranges": self.pages.text().strip()}
        if k == "images":
            return "pdf2images", {**base, "outdir": self.out.text().strip(), "format": self.imgfmt.currentText(),
                                  "dpi": self.dpi.value(), "stem": self.stem}
        return {"docx": "pdf2docx", "xlsx": "pdf2xlsx", "text": "pdf2text"}[k], {**base, "out": self.out.text().strip()}


class OcrDialog(_Base):
    def __init__(self, parent, page_count, default_out, langs):
        super().__init__(parent, "OCR — aranabilir metin katmanı ekle")
        self.n = page_count
        form = QFormLayout()
        self.lang = QLineEdit("tur+eng" if "tur" in langs else "+".join(langs[:1]) or "eng")
        self.lang.setToolTip("Kurulu diller: " + ", ".join(langs))
        form.addRow("Diller:", self.lang)
        self.pages = QLineEdit()
        self.pages.setPlaceholderText(f"boş = tüm sayfalar (1–{page_count})")
        form.addRow("Sayfalar:", self.pages)
        self.only_empty = QCheckBox("Yalnızca metni olmayan (taranmış) sayfalar")
        self.only_empty.setChecked(True)
        form.addRow("", self.only_empty)
        self.dpi = QSpinBox()
        self.dpi.setRange(150, 600)
        self.dpi.setValue(300)
        form.addRow("Tarama çözünürlüğü (dpi):", self.dpi)
        self.out = QLineEdit(default_out)
        form.addRow("Çıktı dosyası:", _path_row(self.out, self.browse))
        self.root.addLayout(form)
        note = QLabel("Görünüm değişmez; sayfanın üstüne görünmez bir metin katmanı eklenir (arama/kopyalama/çeviri için).")
        note.setStyleSheet("color:gray")
        note.setWordWrap(True)
        self.root.addWidget(note)
        self.finish_layout("OCR başlat")

    def browse(self):
        f, _ = QFileDialog.getSaveFileName(self, "Çıktı", self.out.text(), "PDF (*.pdf)")
        if f:
            self.out.setText(f if f.lower().endswith(".pdf") else f + ".pdf")

    def validate(self):
        if self.pages.text().strip():
            parse_ranges(self.pages.text(), self.n)
        if not self.lang.text().strip() or not self.out.text().strip():
            raise ValueError("Dil ve çıktı dosyasını belirtin.")

    def params(self):
        return {"lang": self.lang.text().strip(), "ranges": self.pages.text().strip(),
                "only_empty": self.only_empty.isChecked(), "dpi": self.dpi.value(), "out": self.out.text().strip()}


class ProtectDialog(_Base):
    def __init__(self, parent, default_out):
        super().__init__(parent, "Parola ile koru (AES-256)")
        form = QFormLayout()
        self.user = QLineEdit()
        self.user.setEchoMode(QLineEdit.EchoMode.Password)
        self.user.setPlaceholderText("açmak için gerekli parola (boş bırakılabilir)")
        form.addRow("Açma parolası:", self.user)
        self.user2 = QLineEdit()
        self.user2.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Tekrar:", self.user2)
        self.owner = QLineEdit()
        self.owner.setEchoMode(QLineEdit.EchoMode.Password)
        self.owner.setPlaceholderText("izinleri değiştirmek için (boşsa açma parolası)")
        form.addRow("Sahip parolası:", self.owner)
        self.print_ = QCheckBox("Yazdırmaya izin ver")
        self.print_.setChecked(True)
        self.copy_ = QCheckBox("Metin kopyalamaya izin ver")
        self.copy_.setChecked(True)
        form.addRow("", self.print_)
        form.addRow("", self.copy_)
        self.out = QLineEdit(default_out)
        form.addRow("Çıktı dosyası:", _path_row(self.out, self.browse))
        self.root.addLayout(form)
        warn = QLabel("Parolayı unutursanız dosya açılamaz; kurtarma yolu yoktur.")
        warn.setStyleSheet("color:#b9770e")
        self.root.addWidget(warn)
        self.finish_layout("Koru")

    def browse(self):
        f, _ = QFileDialog.getSaveFileName(self, "Çıktı", self.out.text(), "PDF (*.pdf)")
        if f:
            self.out.setText(f if f.lower().endswith(".pdf") else f + ".pdf")

    def validate(self):
        if self.user.text() != self.user2.text():
            raise ValueError("Parolalar uyuşmuyor.")
        if not self.user.text() and not self.owner.text():
            raise ValueError("En az bir parola girin.")
        if not self.out.text().strip():
            raise ValueError("Çıktı dosyasını belirtin.")

    def params(self):
        return {"user_pw": self.user.text(), "owner_pw": self.owner.text(), "allow_print": self.print_.isChecked(),
                "allow_copy": self.copy_.isChecked(), "out": self.out.text().strip()}


class RedactDialog(_Base):
    def __init__(self, parent, page_count):
        super().__init__(parent, "Karart (kalıcı silme)")
        self.n = page_count
        self.root.addWidget(QLabel("Karartılacak metinler (her satıra bir tane):"))
        self.terms = QPlainTextEdit()
        self.terms.setMinimumHeight(110)
        self.root.addWidget(self.terms)
        self.pats = {}
        for key, label in (("email", "E-posta adresleri"), ("phone", "Telefon numaraları"),
                           ("tckn", "T.C. kimlik no (11 hane)"), ("iban", "IBAN")):
            c = QCheckBox(label)
            self.pats[key] = c
            self.root.addWidget(c)
        form = QFormLayout()
        self.pages = QLineEdit()
        self.pages.setPlaceholderText(f"boş = tüm sayfalar (1–{page_count})")
        form.addRow("Sayfalar:", self.pages)
        self.root.addLayout(form)
        lab = QLabel("Eşleşen yerler siyaha boyanır ve altındaki metin/görsel verisi silinir. İşlem geri alınabilir; "
                     "ancak KAYDEDİLDİKTEN sonra kalıcıdır.")
        lab.setWordWrap(True)
        lab.setStyleSheet("color:gray")
        self.root.addWidget(lab)
        self.finish_layout("Karart")

    def validate(self):
        if not self.terms.toPlainText().strip() and not any(c.isChecked() for c in self.pats.values()):
            raise ValueError("Bir metin yazın veya en az bir kalıp seçin.")
        if self.pages.text().strip():
            parse_ranges(self.pages.text(), self.n)

    def params(self):
        pages = parse_ranges(self.pages.text(), self.n) if self.pages.text().strip() else None
        return {"type": "redact", "terms": [t for t in self.terms.toPlainText().splitlines() if t.strip()],
                "patterns": [k for k, c in self.pats.items() if c.isChecked()], "pages": pages}
