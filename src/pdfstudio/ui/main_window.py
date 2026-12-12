"""Ana pencere."""
from __future__ import annotations

import json
import os

from PySide6.QtCore import QEventLoop, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QDockWidget, QFileDialog, QInputDialog, QLabel, QLineEdit,
                               QMainWindow, QMenu, QMessageBox, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from .. import __version__
from ..core import pageorder as ops_mod
from ..core.ranges import format_ranges
from .client_qt import RenderClient
from .translate_ui import ReviewDialog, TranslateDialog, TranslateWorker, make_progress
from .dialogs import CompressDialog, ConvertDialog, OcrDialog, ProtectDialog, RedactDialog, ExtractDialog, JobProgress, MergeDialog, SplitDialog, TextEditDialog
from .panels import OutlinePanel, SearchBar, ThumbnailPanel
from .viewer import PdfView

APP_NAME = "PDF Studio"
MAX_RECENT = 10


class MainWindow(QMainWindow):
    def __init__(self, client: RenderClient | None = None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1200, 820)
        self.setAcceptDrops(True)
        self.settings = QSettings("PDFStudio", "PDFStudio")
        self.client = client or RenderClient(self)
        self._path: str | None = None
        self._info: dict | None = None
        self._sid = 0
        self._hit_list: list[tuple[int, int]] = []   # (sayfa, idx)
        self._hit_pos = -1
        self._dirty = False
        self._job_id = 0
        self._job_active = 0
        self._job_dlg: JobProgress | None = None
        self._job_kind = ""
        self._job_cont = None
        self._tr_worker = None

        self.view = PdfView(self.client)
        self.search_bar = SearchBar()
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.search_bar)
        lay.addWidget(self.view, 1)
        self.setCentralWidget(central)

        self.thumbs = ThumbnailPanel(self.client)
        self.outline = OutlinePanel()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.thumbs, "Sayfalar")
        self.tabs.addTab(self.outline, "Yer imleri")
        self.dock = QDockWidget("Gezinti", self)
        self.dock.setWidget(self.tabs)
        self.dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.dock)
        self.dock.setMinimumWidth(190)

        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_status()
        self._wire()
        self._update_enabled(False)
        g = self.settings.value("geometry")
        if g:
            self.restoreGeometry(g)
        self.dock.setVisible(self.settings.value("dock_visible", True, bool))

    # ================================================================== arayuz kurulumu
    def _act(self, text, slot, shortcut=None, tip=None, checkable=False) -> QAction:
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(shortcut if not isinstance(shortcut, str) else QKeySequence(shortcut))
        if tip:
            a.setStatusTip(tip)
            a.setToolTip(f"{text} ({a.shortcut().toString()})" if shortcut else text)
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        return a

    def _build_actions(self):
        self.a_open = self._act("Aç…", self.open_dialog, QKeySequence.StandardKey.Open)
        self.a_save = self._act("Kaydet", self.save, QKeySequence.StandardKey.Save)
        self.a_saveas = self._act("Farklı kaydet…", self.save_as, QKeySequence("Ctrl+Shift+S"))
        self.a_close = self._act("Kapat", self.close_document, QKeySequence.StandardKey.Close)
        self.a_merge = self._act("Dosyaları birleştir…", self.merge_dialog)
        self.a_split = self._act("Böl…", self.split_dialog)
        self.a_extract = self._act("Sayfaları dosyaya çıkar…", self.extract_dialog)
        self.a_compress = self._act("Boyutu küçült…", self.compress_dialog)
        self.a_protect = self._act("Parola ile koru…", self.protect_dialog)
        self.a_unprotect = self._act("Parolasız kopya kaydet…", self.unprotect_dialog)
        self.a_scrub = self._act("Üstveriyi/gizli içeriği temizle…", self.scrub_dialog)
        self.a_redact = self._act("Karart (kalıcı silme)…", self.redact_dialog, QKeySequence("Ctrl+Shift+K"))
        self.a_office = self._act("Word/Excel/PowerPoint dosyasını PDF'e çevir…", self.office_dialog)
        self.a_convert = self._act("PDF'i Word/Excel/metin/resme çevir…", self.convert_dialog)
        self.a_ocr = self._act("OCR (taranmış sayfaları aranabilir yap)…", self.ocr_dialog)
        self.a_translate = self._act("Türkçeye çevir…", self.translate_dialog, QKeySequence("Ctrl+T"))
        self.a_tr_import = self._act("Çeviri dosyasını içe aktar…", self.translate_import)
        self.a_undo = self._act("Geri al", self.client.undo, QKeySequence.StandardKey.Undo)
        self.a_redo = self._act("İleri al", self.client.redo, QKeySequence("Ctrl+Y"))
        self.a_redo2 = QAction(self)
        self.a_redo2.setShortcut(QKeySequence("Ctrl+Shift+Z"))
        self.a_redo2.triggered.connect(self.client.redo)
        self.addAction(self.a_redo2)
        self.a_rot_r = self._act("Sağa döndür (90°)", lambda: self.rotate(90), QKeySequence("Ctrl+Shift+R"))
        self.a_rot_l = self._act("Sola döndür (90°)", lambda: self.rotate(-90), QKeySequence("Ctrl+Shift+L"))
        self.a_delete = self._act("Sayfaları sil", self.delete_pages, QKeySequence(Qt.Key.Key_Delete))
        self.a_delete.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.thumbs.addAction(self.a_delete)
        self.a_up = self._act("Yukarı taşı", lambda: self.move_step(-1), QKeySequence("Ctrl+Shift+Up"))
        self.a_down = self._act("Aşağı taşı", lambda: self.move_step(1), QKeySequence("Ctrl+Shift+Down"))
        self.a_tool_hand = self._act("El aracı", lambda: self._set_tool("hand"), QKeySequence("H"), checkable=True)
        self.a_tool_sel = self._act("Metin seç", lambda: self._set_tool("select"), QKeySequence("T"), checkable=True)
        self.a_tool_edit = self._act("Metin düzenle", lambda: self._set_tool("edit"), QKeySequence("E"), checkable=True)
        self.a_tool_add = self._act("Metin ekle", lambda: self._set_tool("addtext"), QKeySequence("A"), checkable=True)
        grp = QActionGroup(self)
        grp.setExclusive(True)
        grp.addAction(self.a_tool_hand)
        grp.addAction(self.a_tool_sel)
        grp.addAction(self.a_tool_edit)
        grp.addAction(self.a_tool_add)
        self.a_tool_hand.setChecked(True)
        self.a_copy = self._act("Kopyala", self.copy_selection, QKeySequence.StandardKey.Copy)
        self.a_hl = self._act("Vurgula", lambda: self.markup("highlight"), QKeySequence("Ctrl+Alt+H"))
        self.a_ul = self._act("Altını çiz", lambda: self.markup("underline"), QKeySequence("Ctrl+Alt+U"))
        self.a_so = self._act("Üstünü çiz", lambda: self.markup("strikeout"), QKeySequence("Ctrl+Alt+S"))
        for a in (self.a_copy, self.a_hl, self.a_ul, self.a_so):
            a.setEnabled(False)
        self.a_blank = self._act("Boş sayfa ekle", self.insert_blank)
        self.a_insfile = self._act("Dosyadan sayfa ekle…", self.insert_from_file)
        self.a_quit = self._act("Çıkış", self.close, QKeySequence("Ctrl+Q"))
        self.a_zin = self._act("Yakınlaştır", lambda: self.view.zoom_by(1.2), QKeySequence("Ctrl+="))
        self.a_zin2 = QAction(self)
        self.a_zin2.setShortcut(QKeySequence("Ctrl++"))
        self.a_zin2.triggered.connect(lambda: self.view.zoom_by(1.2))
        self.addAction(self.a_zin2)
        self.a_zout = self._act("Uzaklaştır", lambda: self.view.zoom_by(1 / 1.2), QKeySequence("Ctrl+-"))
        self.a_fitw = self._act("Genişliğe sığdır", lambda: self.view.set_fit("width"), QKeySequence("Ctrl+1"))
        self.a_fitp = self._act("Sayfaya sığdır", lambda: self.view.set_fit("page"), QKeySequence("Ctrl+2"))
        self.a_100 = self._act("Gerçek boyut (%100)", lambda: self.view.set_zoom(1.0), QKeySequence("Ctrl+0"))
        self.a_next = self._act("Sonraki sayfa", lambda: self.view.goto_page(self.view.current_page + 1),
                                QKeySequence("Ctrl+Down"))
        self.a_prev = self._act("Önceki sayfa", lambda: self.view.goto_page(self.view.current_page - 1),
                                QKeySequence("Ctrl+Up"))
        self.a_first = self._act("İlk sayfa", lambda: self.view.goto_page(0), QKeySequence("Ctrl+Home"))
        self.a_last = self._act("Son sayfa", lambda: self.view.goto_page(10 ** 9), QKeySequence("Ctrl+End"))
        self.a_goto = self._act("Sayfaya git…", self.goto_dialog, QKeySequence("Ctrl+G"))
        self.a_find = self._act("Bul…", self.search_bar.open_and_focus, QKeySequence.StandardKey.Find)
        self.a_find_next = self._act("Sonrakini bul", self.search_next, QKeySequence("F3"))
        self.a_find_prev = self._act("Öncekini bul", self.search_prev, QKeySequence("Shift+F3"))
        self.a_sidebar = self._act("Kenar çubuğu", self._toggle_dock, QKeySequence("F9"), checkable=True)
        self.a_sidebar.setChecked(True)
        self.a_about = self._act("Hakkında", self.about)

    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&Dosya")
        m.addAction(self.a_open)
        self.recent_menu = m.addMenu("Son açılanlar")
        m.addAction(self.a_save)
        m.addAction(self.a_saveas)
        m.addAction(self.a_close)
        m.addSeparator()
        for a in (self.a_merge, self.a_split, self.a_extract, self.a_compress):
            m.addAction(a)
        m.addSeparator()
        for a in (self.a_office, self.a_convert, self.a_ocr):
            m.addAction(a)
        m.addSeparator()
        for a in (self.a_protect, self.a_unprotect, self.a_scrub):
            m.addAction(a)
        m.addSeparator()
        m.addAction(self.a_quit)
        m = mb.addMenu("&Düzen")
        m.addAction(self.a_undo)
        m.addAction(self.a_redo)
        m.addSeparator()
        m.addAction(self.a_copy)
        m.addSeparator()
        m.addAction(self.a_find)
        m.addAction(self.a_find_next)
        m.addAction(self.a_find_prev)
        m = mb.addMenu("&Çeviri")
        m.addAction(self.a_translate)
        m.addAction(self.a_tr_import)
        m = mb.addMenu("&Sayfa")
        for a in (self.a_rot_r, self.a_rot_l, None, self.a_delete, self.a_up, self.a_down, None,
                  self.a_blank, self.a_insfile, self.a_extract):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Araçlar")
        for a in (self.a_redact, None, self.a_tool_hand, self.a_tool_sel, self.a_tool_edit, self.a_tool_add, None, self.a_hl, self.a_ul, self.a_so):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Görünüm")
        for a in (self.a_zin, self.a_zout, self.a_fitw, self.a_fitp, self.a_100):
            m.addAction(a)
        m.addSeparator()
        m.addAction(self.a_sidebar)
        m = mb.addMenu("G&it")
        for a in (self.a_first, self.a_prev, self.a_next, self.a_last, self.a_goto):
            m.addAction(a)
        m = mb.addMenu("&Yardım")
        m.addAction(self.a_about)
        self._refresh_recent()

    def _build_toolbar(self):
        tb = self.addToolBar("Ana")
        tb.setMovable(False)
        tb.addAction(self.a_open)
        tb.addAction(self.a_save)
        tb.addAction(self.a_undo)
        tb.addAction(self.a_redo)
        tb.addSeparator()
        tb.addAction(self.a_prev)
        self.page_spin = QSpinBox()
        self.page_spin.setMinimum(1)
        self.page_spin.setKeyboardTracking(False)
        self.page_spin.setMinimumWidth(64)
        self.page_total = QLabel(" / –  ")
        tb.addWidget(self.page_spin)
        tb.addWidget(self.page_total)
        tb.addAction(self.a_next)
        tb.addSeparator()
        tb.addAction(self.a_zout)
        self.zoom_box = QComboBox()
        self.zoom_box.setEditable(True)
        self.zoom_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.zoom_box.addItems(["Genişliğe sığdır", "Sayfaya sığdır", "50%", "75%", "100%", "125%", "150%",
                                "200%", "300%", "400%"])
        self.zoom_box.setMinimumWidth(130)
        self.zoom_box.lineEdit().setAlignment(Qt.AlignmentFlag.AlignCenter)
        tb.addWidget(self.zoom_box)
        tb.addAction(self.a_zin)
        tb.addSeparator()
        tb.addAction(self.a_find)
        tb.addSeparator()
        for a in (self.a_tool_hand, self.a_tool_sel, self.a_tool_edit, self.a_tool_add, self.a_hl, self.a_ul, self.a_so):
            tb.addAction(a)
        self.a_fitw.setToolTip("Genişliğe sığdır (Ctrl+1)")

    def _build_status(self):
        self.st_left = QLabel("")
        self.st_right = QLabel("")
        self.statusBar().addWidget(self.st_left, 1)
        self.statusBar().addPermanentWidget(self.st_right)

    def _wire(self):
        c = self.client
        c.opened.connect(self._on_opened)
        c.doc_changed.connect(self._on_doc_changed)
        c.op_error.connect(lambda m: QMessageBox.warning(self, APP_NAME, m))
        c.saved.connect(self._on_saved)
        c.save_error.connect(self._on_save_error)
        c.recovered.connect(self._on_recovered)
        c.job_progress.connect(self._on_job_progress)
        c.job_done.connect(self._on_job_done)
        c.job_error.connect(self._on_job_error)
        self.view.selectionChanged.connect(self._on_selection)
        self.view.pointClicked.connect(self._on_point_clicked)
        c.textblock.connect(self._on_textblock)
        self.thumbs.pagesMoved.connect(self.move_pages)
        self.thumbs.customContextMenuRequested.connect(self._thumb_menu)
        c.open_failed.connect(self._on_open_failed)
        c.restarted.connect(lambda: self.statusBar().showMessage("PDF motoru yeniden başlatıldı.", 4000))
        c.server_dead.connect(lambda m: QMessageBox.critical(self, APP_NAME, m))
        self.view.pageChanged.connect(self._on_page_changed)
        self.view.zoomChanged.connect(self._on_zoom_changed)
        self.page_spin.valueChanged.connect(lambda v: self.view.goto_page(v - 1))
        self.zoom_box.activated.connect(self._zoom_chosen)
        self.zoom_box.lineEdit().returnPressed.connect(lambda: self._zoom_chosen(-1))
        self.thumbs.pageRequested.connect(lambda p: self.view.goto_page(p))
        self.outline.destinationRequested.connect(lambda p, y: self.view.goto_page(p, y))
        self.dock.visibilityChanged.connect(lambda v: self.a_sidebar.setChecked(v))
        sb = self.search_bar
        sb.searchRequested.connect(self.start_search)
        sb.nextRequested.connect(self.search_next)
        sb.prevRequested.connect(self.search_prev)
        sb.closed.connect(self._search_closed)
        c.search_hits.connect(self._on_search_hits)
        c.search_done.connect(self._on_search_done)
        c.search_progress.connect(self._on_search_progress)

    # ================================================================== belge islemleri
    def _update_enabled(self, on: bool):
        for a in (self.a_protect, self.a_unprotect, self.a_scrub, self.a_redact, self.a_convert, self.a_ocr, self.a_translate, self.a_tr_import, self.a_save, self.a_saveas, self.a_split, self.a_extract, self.a_compress, self.a_rot_r,
                  self.a_rot_l, self.a_delete, self.a_up, self.a_down, self.a_blank, self.a_insfile):
            a.setEnabled(on)
        self.a_undo.setEnabled(False)
        self.a_redo.setEnabled(False)
        for a in (self.a_close, self.a_zin, self.a_zout, self.a_fitw, self.a_fitp, self.a_100, self.a_next,
                  self.a_prev, self.a_first, self.a_last, self.a_goto, self.a_find, self.a_find_next,
                  self.a_find_prev):
            a.setEnabled(on)
        self.page_spin.setEnabled(on)
        self.zoom_box.setEnabled(on)

    def open_dialog(self):
        start = os.path.dirname(self._path) if self._path else self.settings.value("last_dir", "", str)
        path, _ = QFileDialog.getOpenFileName(self, "PDF aç", start, "PDF dosyaları (*.pdf);;Tüm dosyalar (*)")
        if path:
            self.open_path(path)

    def open_path(self, path: str, password: str | None = None):
        path = os.path.abspath(path)
        if password is None and not self._confirm_discard():
            return
        self._pending_path = path
        self.statusBar().showMessage(f"Açılıyor: {os.path.basename(path)} …")
        self.client.open(path, password)

    def close_document(self):
        if not self._confirm_discard():
            return
        self._dirty = False
        self.client.close_document()
        self.client.cancel_search()
        self._path = None
        self._info = None
        self.view.clear_document()
        self.thumbs.set_count(0)
        self.outline.clear()
        self.setWindowTitle(APP_NAME)
        self.st_left.setText("")
        self.st_right.setText("")
        self.page_total.setText(" / –  ")
        self._update_enabled(False)

    def _on_opened(self, info: dict):
        self._path = info["path"]
        self._info = info
        self._dirty = False
        self.a_undo.setEnabled(False)
        self.a_redo.setEnabled(False)
        self.a_undo.setText("Geri al")
        self.a_redo.setText("İleri al")
        self.settings.setValue("last_dir", os.path.dirname(self._path))
        self._add_recent(self._path)
        self.view.set_document(info)
        self.thumbs.set_count(info["page_count"])
        self.outline.set_toc(info["toc"])
        self.tabs.setTabEnabled(1, bool(info["toc"]))
        title = (info["metadata"].get("title") or "").strip()
        name = os.path.basename(self._path)
        self._refresh_title()
        self.page_spin.blockSignals(True)
        self.page_spin.setMaximum(info["page_count"])
        self.page_spin.setValue(1)
        self.page_spin.blockSignals(False)
        self.page_total.setText(f" / {info['page_count']}  ")
        self._refresh_status_left()
        self.statusBar().clearMessage()
        self._update_enabled(True)
        self.search_bar.set_status("")
        self._reset_search()
        self.view.setFocus()

    def _on_open_failed(self, code: str, msg: str):
        if code == "password":
            pw, ok = QInputDialog.getText(self, APP_NAME, "Bu belge parola ile korunuyor.\nParola:",
                                          QLineEdit.EchoMode.Password)
            if ok and pw:
                self.open_path(getattr(self, "_pending_path", ""), pw)
            return
        self.statusBar().clearMessage()
        text = {"empty": "Belgede hiç sayfa yok."}.get(code, f"Dosya açılamadı.\n\n{msg}")
        QMessageBox.warning(self, APP_NAME, text)

    # ================================================================== baslik / durum
    def _refresh_title(self):
        if not self._path:
            self.setWindowTitle(APP_NAME)
            return
        self.setWindowTitle(f"{'*' if self._dirty else ''}{os.path.basename(self._path)} — {APP_NAME}")

    def _refresh_status_left(self):
        if not self._info or not self._path:
            return
        info = self._info
        try:
            size_mb = os.path.getsize(self._path) / 1048576
        except OSError:
            size_mb = 0.0
        title = (info["metadata"].get("title") or "").strip()
        extra = "  •  dosya onarıldı" if info.get("repaired") else ""
        dirty = "  •  kaydedilmedi" if self._dirty else ""
        self.st_left.setText(f"{os.path.basename(self._path)}  •  {info['page_count']} sayfa  •  {size_mb:.1f} MB"
                             + (f"  •  “{title}”" if title else "") + extra + dirty)

    def _apply_edit_state(self, info: dict):
        self._dirty = bool(info.get("dirty"))
        self.a_undo.setEnabled(bool(info.get("can_undo")))
        self.a_redo.setEnabled(bool(info.get("can_redo")))
        ul, rl = info.get("undo_label"), info.get("redo_label")
        self.a_undo.setText(f"Geri al: {ul}" if ul else "Geri al")
        self.a_redo.setText(f"İleri al: {rl}" if rl else "İleri al")
        self._refresh_title()
        self._refresh_status_left()

    # ================================================================== duzenleme
    def _target_pages(self) -> list[int]:
        sel = self.thumbs.selected_pages()
        if sel:
            return sel
        return [self.view.current_page] if self.view.page_count else []

    def _on_doc_changed(self, info: dict):
        if not self._info:
            return
        n = info["page_count"]
        self._info = {**self._info, "page_count": n, "toc": info["toc"]}
        sel = info.get("select") or []
        self.view.apply_change(info, sel)
        self.thumbs.set_count(n)
        self.thumbs.select_pages(sel)
        self.outline.set_toc(info["toc"])
        self.tabs.setTabEnabled(1, bool(info["toc"]))
        self.page_spin.blockSignals(True)
        self.page_spin.setMaximum(n)
        self.page_spin.setValue(min(self.page_spin.value(), n))
        self.page_spin.blockSignals(False)
        self.page_total.setText(f" / {n}  ")
        self.search_bar.set_status("")
        self._reset_search()
        self._apply_edit_state(info)
        if info.get("label"):
            self.statusBar().showMessage(info["label"], 3000)

    def _set_tool(self, tool: str):
        self.view.set_tool(tool)
        {"select": self.a_tool_sel, "edit": self.a_tool_edit, "addtext": self.a_tool_add}.get(tool, self.a_tool_hand).setChecked(True)

    def _on_selection(self, has: bool):
        for a in (self.a_copy, self.a_hl, self.a_ul, self.a_so):
            a.setEnabled(has)

    def _on_point_clicked(self, page: int, x: float, y: float):
        if self.view.tool == "edit":
            self.client.request_textblock(page, x, y)
        elif self.view.tool == "addtext":
            info = {"text": "", "size": 12.0, "bold": False, "align": 0, "color": (0, 0, 0)}
            d = TextEditDialog(self, info)
            d.setWindowTitle("Metin ekle")
            if d.exec():
                self.client.apply_op({"type": "add_text", "page": page, "x": x, "y": y, **d.params()})

    def _on_textblock(self, page: int, info):
        if self.view.tool != "edit":
            return
        if not info:
            self.statusBar().showMessage("Burada düzenlenebilir metin yok (görsel içindeki yazı olabilir).", 3500)
            return
        self.view.set_edit_box((page, tuple(info["bbox"])))
        d = TextEditDialog(self, info)
        ok = d.exec()
        self.view.set_edit_box(None)
        if ok:
            p = d.params()
            self.client.apply_op({"type": "edit_text", "page": page, "bbox": list(info["bbox"]), **p})

    def copy_selection(self):
        t = self.view.selection_text()
        if t:
            QApplication.clipboard().setText(t)
            self.statusBar().showMessage("Kopyalandı.", 2000)

    def markup(self, kind: str):
        page, rects = self.view.selection_rects()
        if not rects:
            return
        self.client.apply_op({"type": "markup", "kind": kind, "page": page, "rects": rects})
        self.view.clear_selection()

    def rotate(self, delta: int):
        pages = self._target_pages()
        if pages:
            self.client.apply_op({"type": "rotate", "pages": pages, "delta": delta % 360})

    def delete_pages(self):
        pages = self._target_pages()
        if not pages:
            return
        if len(pages) >= self.view.page_count:
            QMessageBox.information(self, APP_NAME, "Belgedeki tüm sayfalar silinemez.")
            return
        self.client.apply_op({"type": "delete", "pages": pages})

    def move_pages(self, rows: list, insert_before: int):
        n = self.view.page_count
        rows = sorted(set(r for r in rows if 0 <= r < n))
        if not rows:
            return
        order = ops_mod.move_order(n, rows, insert_before)
        if order == list(range(n)):
            return
        self.client.apply_op({"type": "reorder", "order": order, "moved": rows})

    def move_step(self, d: int):
        rows = self.thumbs.selected_pages() or self._target_pages()
        n = self.view.page_count
        if not rows:
            return
        if d < 0 and rows[0] > 0:
            self.move_pages(rows, rows[0] - 1)
        elif d > 0 and rows[-1] < n - 1:
            self.move_pages(rows, rows[-1] + 2)

    def insert_blank(self):
        pages = self._target_pages()
        if not pages:
            return
        at = pages[-1] + 1
        w, h = self.view.layout_.sizes[pages[-1]]
        self.client.apply_op({"type": "insert_blank", "at": at, "width": w, "height": h})

    def insert_from_file(self):
        pages = self._target_pages()
        if not pages:
            return
        start = os.path.dirname(self._path) if self._path else ""
        f, _ = QFileDialog.getOpenFileName(self, "Eklenecek PDF", start, "PDF dosyaları (*.pdf)")
        if f:
            self.client.apply_op({"type": "insert_file", "path": os.path.abspath(f), "at": pages[-1] + 1})

    def _thumb_menu(self, pos):
        if not self.view.page_count:
            return
        it = self.thumbs.itemAt(pos)
        if it is not None and not it.isSelected():
            self.thumbs.clearSelection()
            it.setSelected(True)
        m = QMenu(self)
        for a in (self.a_rot_r, self.a_rot_l, None, self.a_delete, self.a_up, self.a_down, None, self.a_blank,
                  self.a_insfile, self.a_extract):
            m.addSeparator() if a is None else m.addAction(a)
        m.exec(self.thumbs.viewport().mapToGlobal(pos))

    # ================================================================== kaydet
    def save(self):
        if self._info:
            self.statusBar().showMessage("Kaydediliyor…")
            self.client.save()

    def save_as(self):
        if not self._info or not self._path:
            return
        f, _ = QFileDialog.getSaveFileName(self, "Farklı kaydet", self._path, "PDF (*.pdf)")
        if not f:
            return
        if not f.lower().endswith(".pdf"):
            f += ".pdf"
        self.statusBar().showMessage("Kaydediliyor…")
        self.client.save_as(os.path.abspath(f))

    def _on_saved(self, info: dict):
        if info.get("changed_path"):
            self._path = info["path"]
            self._info = {**self._info, "path": info["path"]} if self._info else self._info
            self._add_recent(self._path)
        self._apply_edit_state({**info, "dirty": False})
        self.statusBar().showMessage("Kaydedildi.", 3000)

    def _on_save_error(self, code: str, msg: str):
        self.statusBar().clearMessage()
        if code == "locked":
            r = QMessageBox.warning(self, APP_NAME, msg + "\n\nDeğişiklikleriniz kaybolmadı. Başka bir adla kaydetmek ister misiniz?",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r == QMessageBox.StandardButton.Yes:
                self.save_as()
        else:
            QMessageBox.warning(self, APP_NAME, msg)

    def _save_blocking(self) -> bool:
        """Kaydet ve bitmesini bekle (kapatma / baska dosya acma oncesi)."""
        loop = QEventLoop()
        ok = {"v": False}

        def done(*_):
            ok["v"] = True
            loop.quit()

        def fail(*_):
            loop.quit()

        c = self.client
        c.saved.connect(done)
        c.save_error.connect(fail)
        c.server_dead.connect(fail)
        QTimer.singleShot(180_000, loop.quit)
        c.save()
        loop.exec()
        for sig, fn in ((c.saved, done), (c.save_error, fail), (c.server_dead, fail)):
            sig.disconnect(fn)
        return ok["v"]

    def _confirm_discard(self) -> bool:
        """Kaydedilmemis degisiklik varsa sor. True = devam edilebilir."""
        if not self._dirty or not self._info:
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(APP_NAME)
        box.setText(f"“{os.path.basename(self._path)}” dosyasındaki değişiklikler kaydedilsin mi?")
        b_save = box.addButton("Kaydet", QMessageBox.ButtonRole.AcceptRole)
        b_no = box.addButton("Kaydetme", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Vazgeç", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_save)
        box.exec()
        c = box.clickedButton()
        if c is b_save:
            return self._save_blocking()
        return c is b_no

    def _on_recovered(self, ok: int, failed: int):
        msg = "PDF motoru beklenmedik şekilde durdu ve yeniden başlatıldı."
        if ok or failed:
            msg += f"\n{ok} düzenleme geri yüklendi."
        if failed:
            msg += f"\n{failed} düzenleme geri yüklenemedi; belgeyi kontrol edin."
        QMessageBox.warning(self, APP_NAME, msg)

    # ================================================================== isler (birlestir/bol/cikar/kucult)
    def _start_job(self, kind: str, params: dict, title: str):
        self._job_id += 1
        self._job_active = self._job_id
        self._job_kind = kind
        self._job_dlg = JobProgress(self, title)
        self._job_dlg.show()
        self.client.run_job(self._job_id, kind, params)

    def _end_job(self):
        if self._job_dlg:
            self._job_dlg.close()
            self._job_dlg.deleteLater()
            self._job_dlg = None
        self._job_active = 0

    def _on_job_progress(self, jid, frac, text):
        if jid == self._job_active and self._job_dlg:
            self._job_dlg.update_progress(frac, text)

    def _on_job_done(self, jid, res):
        if jid != self._job_active:
            return
        self._end_job()
        cont, self._job_cont = self._job_cont, None
        if cont:
            cont(res)
            return
        files = res.get("files") or []
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(APP_NAME)
        box.setText(res.get("text", "Tamamlandı."))
        box.addButton("Tamam", QMessageBox.ButtonRole.AcceptRole)
        b_dir = box.addButton("Klasörü göster", QMessageBox.ButtonRole.ActionRole) if files else None
        b_open = (box.addButton("Dosyayı aç", QMessageBox.ButtonRole.ActionRole)
                  if len(files) == 1 and files[0].lower().endswith(".pdf") else None)
        box.exec()
        c = box.clickedButton()
        if b_dir is not None and c is b_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(files[0])))
        elif b_open is not None and c is b_open:
            self.open_path(files[0])

    def _on_job_error(self, jid, msg):
        if jid != self._job_active:
            return
        self._end_job()
        self._job_cont = None
        QMessageBox.warning(self, APP_NAME, msg)

    def _dir(self) -> str:
        return os.path.dirname(self._path) if self._path else self.settings.value("last_dir", "", str)

    def _stem(self) -> str:
        return os.path.splitext(os.path.basename(self._path or "belge"))[0]

    # ================================================================== guvenlik
    def _out_path(self, suffix):
        return os.path.join(self._dir(), self._stem() + suffix)

    def protect_dialog(self):
        if self._info:
            d = ProtectDialog(self, self._out_path(" - korumalı.pdf"))
            if d.exec():
                self._start_job("protect", d.params(), "Şifreleniyor…")

    def unprotect_dialog(self):
        if self._info:
            f, _ = QFileDialog.getSaveFileName(self, "Parolasız kopya", self._out_path(" - parolasız.pdf"), "PDF (*.pdf)")
            if f:
                self._start_job("unprotect", {"out": f if f.lower().endswith(".pdf") else f + ".pdf"}, "Yazılıyor…")

    def scrub_dialog(self):
        if self._info:
            f, _ = QFileDialog.getSaveFileName(self, "Temizlenmiş kopya", self._out_path(" - temiz.pdf"), "PDF (*.pdf)")
            if f:
                self._start_job("scrub", {"out": f if f.lower().endswith(".pdf") else f + ".pdf"}, "Temizleniyor…")

    def redact_dialog(self):
        if self._info:
            d = RedactDialog(self, self.view.page_count)
            if d.exec():
                self.client.apply_op(d.params())

    # ================================================================== donusturme / OCR
    def office_dialog(self):
        f, _ = QFileDialog.getOpenFileName(
            self, "Dönüştürülecek dosya", self._dir(),
            "Office dosyaları (*.doc *.docx *.rtf *.odt *.txt *.xls *.xlsx *.xlsm *.ods *.csv *.ppt *.pptx *.odp)")
        if not f:
            return
        out, _ = QFileDialog.getSaveFileName(self, "PDF olarak kaydet", os.path.splitext(f)[0] + ".pdf", "PDF (*.pdf)")
        if not out:
            return
        if not out.lower().endswith(".pdf"):
            out += ".pdf"
        self._start_job("office2pdf", {"src": os.path.abspath(f), "out": os.path.abspath(out)}, "PDF'e çevriliyor…")

    def convert_dialog(self):
        if not self._info:
            return
        d = ConvertDialog(self, self.view.page_count, self._stem(), self._dir())
        if d.exec():
            kind, prm = d.params()
            self._start_job(kind, prm, "Dönüştürülüyor…")

    def ocr_dialog(self):
        if not self._info:
            return
        from ..core.convert import ocr_languages
        langs = ocr_languages()
        if not langs:
            QMessageBox.warning(self, APP_NAME, "Tesseract dil verisi bulunamadı.\nWindows'ta Tesseract'ı (UB-Mannheim "
                                "kurulumu) “Turkish” dil verisiyle kurun; ardından yeniden deneyin.")
            return
        d = OcrDialog(self, self.view.page_count, os.path.join(self._dir(), self._stem() + " - OCR.pdf"), langs)
        if d.exec():
            self._start_job("ocr", d.params(), "OCR çalışıyor…")

    # ================================================================== ceviri
    def translate_dialog(self):
        if not self._info:
            return
        out = os.path.join(self._dir(), self._stem() + " - Türkçe.pdf")
        d = TranslateDialog(self, self.settings, self.view.page_count, out)
        if not d.exec():
            return
        prm = d.params()
        self._tr_prm = prm
        self._job_cont = self._tr_after_extract
        self._start_job("tr_extract", {"ranges": prm["ranges"]}, "Metinler okunuyor…")

    def _tr_after_extract(self, res):
        units = res["units"]
        prm = self._tr_prm
        if not units:
            QMessageBox.information(self, APP_NAME, "Çevrilecek metin bulunamadı (sayfalar taranmış görsel olabilir).")
            return
        if prm["mode"] == "manual":
            self._tr_export_manual(units, prm)
            return
        w = TranslateWorker(units, prm["mode"], prm["key"], prm["model"], prm["glossary"], self)
        dlg = make_progress(self, w)
        self._tr_worker = w

        def ok(trs, warns, skipped):
            dlg.close()
            self._tr_review(units, trs, warns, prm["out"])

        def fail(msg):
            dlg.close()
            QMessageBox.warning(self, APP_NAME, msg + "\n\nÇevrilen kısımlar önbelleğe alındı; yeniden başlatınca kaldığı yerden devam eder.")

        w.finished_ok.connect(ok)
        w.failed.connect(fail)
        w.cancelled.connect(dlg.close)
        w.start()
        dlg.show()

    def _tr_export_manual(self, units, prm):
        from ..translate.pipeline import export_tsv
        base = os.path.splitext(prm["out"])[0]
        export_tsv(units, base + ".tsv")
        with open(base + ".units.json", "w", encoding="utf-8") as f:
            json.dump({"units": units, "out": prm["out"]}, f, ensure_ascii=False)
        QMessageBox.information(
            self, APP_NAME,
            f"Çevrilecek metinler yazıldı:\n{base}.tsv\n\nHer satır: kimlik ⇥ metin. Metni Türkçeye çevirip "
            "(kimlikleri ve <1>…</1> etiketlerini koruyarak) dosyayı kaydedin, sonra Çeviri → "
            "“Çeviri dosyasını içe aktar…” ile geri yükleyin.")

    def translate_import(self):
        from ..translate.pipeline import import_tsv
        f, _ = QFileDialog.getOpenFileName(self, "Çevrilmiş TSV", self._dir(), "TSV (*.tsv *.txt)")
        if not f:
            return
        side = os.path.splitext(f)[0] + ".units.json"
        if not os.path.exists(side):
            # Ad degismis olabilir: ayni klasordeki tek .units.json'u kullan, yoksa kullaniciya sor
            folder = os.path.dirname(f)
            cands = [os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".units.json")]
            if len(cands) == 1:
                side = cands[0]
            else:
                side, _ = QFileDialog.getOpenFileName(
                    self, "Dışa aktarırken oluşan .units.json dosyasını seçin", self._dir(),
                    "Birim dosyası (*.units.json);;Tümü (*)")
                if not side:
                    return
        meta = json.load(open(side, encoding="utf-8"))
        trs, info = import_tsv(f, valid_ids=[u["id"] for u in meta["units"]])
        if not trs:
            QMessageBox.warning(
                self, APP_NAME,
                f"Dosyadan {info['lines']} satır okundu ama hiçbirinin kimliği (ör. 0.12) .units.json ile eşleşmedi.\n\n"
                "Satırların başındaki kimliği ve sekmeyi koruduğunuzdan, ve .units.json'un bu TSV'yi üreten "
                "dışa aktarmaya ait olduğundan emin olun.\n\nİlk anlaşılmayan satırlar:\n" + "\n".join(info["bad"]))
            return
        if info["bad"]:
            QMessageBox.information(self, APP_NAME, f"{len(info['bad'])}+ satır anlaşılamadı ve atlandı; örnek:\n" + "\n".join(info["bad"]))
        self._tr_review(meta["units"], trs, [], meta["out"])

    def _tr_review(self, units, trs, warns, out):
        if not trs:
            QMessageBox.information(self, APP_NAME, "Yazılacak çeviri yok (çevrilecek metin bulunamadı veya hepsi atlandı).")
            return
        d = ReviewDialog(self, units, trs, warns)
        if d.exec():
            final = d.result_translations()
            if final:
                self._start_job("tr_apply", {"units": units, "translations": final, "out": out},
                                "Çeviri PDF'e yazılıyor…")

    def merge_dialog(self):
        d = MergeDialog(self, self._dir(), [self._path] if self._path and not self._dirty else None)
        if d.exec():
            self._start_job("merge", d.params(), "Dosyalar birleştiriliyor…")

    def split_dialog(self):
        if not self._info:
            return
        has_bm = any(lv == 1 for lv, *_ in self._info["toc"])
        d = SplitDialog(self, self.view.page_count, has_bm, self._stem(), self._dir())
        if d.exec():
            self._start_job("split", d.params(), "Belge bölünüyor…")

    def extract_dialog(self):
        if not self._info:
            return
        sel = self.thumbs.selected_pages()
        d = ExtractDialog(self, self.view.page_count, format_ranges(sel) if sel else "",
                          os.path.join(self._dir(), self._stem() + " - seçili sayfalar.pdf"))
        if d.exec():
            self._start_job("extract", d.params(), "Sayfalar çıkarılıyor…")

    def compress_dialog(self):
        if not self._info:
            return
        try:
            size = f"{os.path.getsize(self._path) / 1048576:.1f} MB"
        except OSError:
            size = "?"
        d = CompressDialog(self, os.path.join(self._dir(), self._stem() + " - küçültülmüş.pdf"), size)
        if d.exec():
            self._start_job("compress", d.params(), "Dosya küçültülüyor…")

    # ================================================================== gezinme / zoom
    def goto_dialog(self):
        n = self.view.page_count
        v, ok = QInputDialog.getInt(self, "Sayfaya git", f"Sayfa (1–{n}):", self.view.current_page + 1, 1, n)
        if ok:
            self.view.goto_page(v - 1)

    def _on_page_changed(self, cur: int, total: int):
        self.page_spin.blockSignals(True)
        self.page_spin.setValue(cur + 1)
        self.page_spin.blockSignals(False)
        if total:
            self.page_total.setText(f" / {total}  ")
        self.thumbs.highlight(cur)
        if self._info and cur < self.view.layout_.count:
            w, h = self.view.layout_.sizes[cur]
            self.st_right.setText(f"{w / 72 * 25.4:.0f} × {h / 72 * 25.4:.0f} mm")

    def _on_zoom_changed(self, z: float):
        if self.view.fit_mode == "width":
            txt = "Genişliğe sığdır"
        elif self.view.fit_mode == "page":
            txt = "Sayfaya sığdır"
        else:
            txt = f"{z * 100:.0f}%"
        if not self.zoom_box.lineEdit().hasFocus():
            self.zoom_box.setEditText(txt)
        self.statusBar().showMessage(f"Yakınlaştırma: {z * 100:.0f}%", 1500)

    def _zoom_chosen(self, _idx):
        t = self.zoom_box.currentText().strip()
        if t.startswith("Genişliğe"):
            self.view.set_fit("width")
        elif t.startswith("Sayfaya"):
            self.view.set_fit("page")
        else:
            try:
                self.view.set_zoom(float(t.replace("%", "").replace(",", ".")) / 100.0)
            except ValueError:
                pass
        self.view.setFocus()

    def _toggle_dock(self):
        self.dock.setVisible(not self.dock.isVisible())

    # ================================================================== arama
    def _reset_search(self):
        self._hit_list = []
        self._hit_pos = -1
        self.view.clear_hits()

    def start_search(self, text: str):
        self._sid += 1
        self._reset_search()
        self.client.cancel_search()
        if not text or not self._info:
            self.search_bar.set_status("")
            return
        self.search_bar.set_status("Aranıyor…")
        self.client.search(self._sid, text)

    def _on_search_hits(self, sid: int, page: int, rects: list):
        if sid != self._sid:
            return
        self.view.add_hits(page, rects)
        first_new = len(self._hit_list)
        self._hit_list += [(page, i) for i in range(len(rects))]
        if self._hit_pos < 0 and page >= self.view.current_page:
            self._select_hit(first_new)
        self._update_search_label()

    def _on_search_progress(self, sid: int, page: int):
        if sid != self._sid or not self.view.page_count:
            return
        if self._hit_list:
            self._update_search_label()          # sayac "3 / 17+" olarak kalsin
        else:
            self.search_bar.set_status(f"Aranıyor… %{100 * page // max(1, self.view.page_count)}")

    def _on_search_done(self, sid: int, total: int):
        if sid != self._sid:
            return
        if self._hit_pos < 0 and self._hit_list:
            self._select_hit(0)
        self._update_search_label(done=True)

    def _update_search_label(self, done: bool = False):
        n = len(self._hit_list)
        if n == 0:
            self.search_bar.set_status("Bulunamadı" if done else "Aranıyor…")
        else:
            cur = self._hit_pos + 1 if self._hit_pos >= 0 else 0
            self.search_bar.set_status(f"{cur} / {n}" + ("" if done else "+"))

    def _select_hit(self, pos: int):
        if not self._hit_list:
            return
        pos %= len(self._hit_list)
        self._hit_pos = pos
        page, idx = self._hit_list[pos]
        self.view.set_current_hit(page, idx)
        self._update_search_label()

    def search_next(self):
        if self._hit_list:
            self._select_hit(self._hit_pos + 1)
        elif not self.search_bar.isVisible():
            self.search_bar.open_and_focus()

    def search_prev(self):
        if self._hit_list:
            self._select_hit(self._hit_pos - 1)

    def _search_closed(self):
        self._sid += 1
        self.client.cancel_search()
        self._reset_search()
        self.view.setFocus()

    # ================================================================== son acilanlar, surukle-birak
    def _recent(self) -> list[str]:
        v = self.settings.value("recent", [], list)
        return [p for p in (v or []) if isinstance(p, str)]

    def _add_recent(self, path: str):
        r = [p for p in self._recent() if p != path]
        r.insert(0, path)
        self.settings.setValue("recent", r[:MAX_RECENT])
        self._refresh_recent()

    def _refresh_recent(self):
        self.recent_menu.clear()
        r = [p for p in self._recent() if os.path.exists(p)]
        for p in r:
            a = QAction(p, self)
            a.triggered.connect(lambda _=False, pp=p: self.open_path(pp))
            self.recent_menu.addAction(a)
        self.recent_menu.setEnabled(bool(r))

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls() and any(u.toLocalFile().lower().endswith(".pdf") for u in ev.mimeData().urls()):
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        for u in ev.mimeData().urls():
            f = u.toLocalFile()
            if f.lower().endswith(".pdf"):
                self.open_path(f)
                break

    def about(self):
        QMessageBox.about(self, APP_NAME,
                          f"<b>{APP_NAME}</b> {__version__}<br>Hızlı, yerel PDF görüntüleyici/düzenleyici.<br>"
                          "Sayfa düzenleme, metin düzenleme, çeviri, dönüştürme, OCR ve güvenlik araçları.<br>"
                          f"Sürüm: {__version__}")

    def closeEvent(self, ev):
        if not self._confirm_discard():
            ev.ignore()
            return
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("dock_visible", self.dock.isVisible())
        try:
            self.client.shutdown()
        finally:
            super().closeEvent(ev)
