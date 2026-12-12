"""Yan paneller: kucuk resimler, yer imleri ve arama cubugu."""
from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel, QMimeData, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QToolButton, QTreeWidget, QTreeWidgetItem, QWidget)

THUMB_W, THUMB_H = 120, 160


PAGES_MIME = "application/x-pdfstudio-pages"


class ThumbnailPanel(QListWidget):
    pageRequested = Signal(int)
    pagesMoved = Signal(list, int)        # secili satirlar, hedef: bu konumun ONUNE (0..n)

    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.client = client
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setFlow(QListWidget.Flow.TopToBottom)
        self.setWrapping(False)
        self.setMovement(QListWidget.Movement.Static)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setIconSize(QSize(THUMB_W, THUMB_H))
        self.setGridSize(QSize(THUMB_W + 28, THUMB_H + 34))
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QListWidget.DragDropMode.DragDrop)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._drop_before: int | None = None
        self._bold_row = -1
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._loaded: set[int] = set()
        self._blank = self._make_blank()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._request_visible)
        self.verticalScrollBar().valueChanged.connect(lambda *_: self._timer.start())
        self.itemClicked.connect(lambda it: self.pageRequested.emit(self.row(it)))
        client.thumb.connect(self._on_thumb)
        client.restarted.connect(self._on_restarted)

    def _make_blank(self) -> QIcon:
        pm = QPixmap(THUMB_W, THUMB_H)
        pm.fill(QColor("#f4f4f4"))
        return QIcon(pm)

    def set_count(self, n: int):
        self.clear()
        self._loaded.clear()
        for i in range(n):
            it = QListWidgetItem(self._blank, str(i + 1))
            it.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            it.setSizeHint(QSize(THUMB_W + 16, THUMB_H + 30))
            self.addItem(it)
        self._timer.start()

    def _on_restarted(self):
        self._loaded.clear()
        self._timer.start()

    def highlight(self, page: int):
        """Gorunen sayfayi isaretle (kalin yazi) ve gorunur kil; secimi BOZMAZ."""
        if not (0 <= page < self.count()):
            return
        if 0 <= self._bold_row < self.count():
            f = self.item(self._bold_row).font()
            f.setBold(False)
            self.item(self._bold_row).setFont(f)
        f = self.item(page).font()
        f.setBold(True)
        self.item(page).setFont(f)
        self._bold_row = page
        self.blockSignals(True)
        self.selectionModel().setCurrentIndex(self.model().index(page, 0), QItemSelectionModel.SelectionFlag.NoUpdate)
        self.blockSignals(False)
        self.scrollToItem(self.item(page), QListWidget.ScrollHint.EnsureVisible)

    def selected_pages(self) -> list[int]:
        return sorted(self.row(i) for i in self.selectedItems())

    def select_pages(self, pages):
        self.blockSignals(True)
        self.clearSelection()
        for p in pages:
            if 0 <= p < self.count():
                self.item(p).setSelected(True)
        self.blockSignals(False)
        if pages and 0 <= pages[0] < self.count():
            self.scrollToItem(self.item(pages[0]), QListWidget.ScrollHint.EnsureVisible)

    # -- surukle-birak ile yeniden siralama ------------------------------------------------
    def startDrag(self, actions):
        rows = self.selected_pages()
        if not rows:
            return
        mime = QMimeData()
        mime.setData(PAGES_MIME, ",".join(map(str, rows)).encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        it = self.item(rows[0])
        drag.setPixmap(it.icon().pixmap(QSize(THUMB_W // 2, THUMB_H // 2)))
        drag.exec(Qt.DropAction.MoveAction)

    def _drop_target(self, pos: QPoint) -> int:
        idx = self.indexAt(pos)
        n = self.count()
        if not idx.isValid():
            return self._nearest(pos) if n else 0
        r = self.visualRect(idx)
        return idx.row() if pos.y() < r.center().y() else idx.row() + 1

    def _nearest(self, pos):
        n = self.count()
        best, bd = 0, 1 << 30
        for i in range(n):
            r = self.visualRect(self.model().index(i, 0))
            d = abs(r.center().y() - pos.y())
            if d < bd:
                best, bd = i, d
        r = self.visualRect(self.model().index(best, 0))
        return best if pos.y() < r.center().y() else best + 1

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasFormat(PAGES_MIME):
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragMoveEvent(self, ev):
        if ev.mimeData().hasFormat(PAGES_MIME):
            self._drop_before = self._drop_target(ev.position().toPoint())
            ev.acceptProposedAction()
            self.viewport().update()
            # kenara yakinken otomatik kaydir
            y = ev.position().toPoint().y()
            sb = self.verticalScrollBar()
            if y < 30:
                sb.setValue(sb.value() - 20)
            elif y > self.viewport().height() - 30:
                sb.setValue(sb.value() + 20)

    def dragLeaveEvent(self, ev):
        self._drop_before = None
        self.viewport().update()

    def dropEvent(self, ev):
        if not ev.mimeData().hasFormat(PAGES_MIME):
            ev.ignore()
            return
        rows = [int(x) for x in bytes(ev.mimeData().data(PAGES_MIME)).decode().split(",") if x]
        t = self._drop_target(ev.position().toPoint())
        self._drop_before = None
        self.viewport().update()
        ev.acceptProposedAction()
        self.pagesMoved.emit(rows, t)

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if self._drop_before is None or not self.count():
            return
        n = self.count()
        t = self._drop_before
        if t >= n:
            r = self.visualRect(self.model().index(n - 1, 0))
            y = r.bottom()
        else:
            y = self.visualRect(self.model().index(t, 0)).top()
        p = QPainter(self.viewport())
        p.setPen(QPen(QColor("#2d8cff"), 3))
        p.drawLine(4, y, self.viewport().width() - 4, y)
        p.end()

    def _request_visible(self):
        n = self.count()
        if not n:
            return
        top = self.indexAt(self.viewport().rect().topLeft()).row()
        bot = self.indexAt(self.viewport().rect().bottomLeft()).row()
        top = 0 if top < 0 else top
        bot = n - 1 if bot < 0 else bot
        rng = range(max(0, top - 3), min(n, bot + 4))
        reqs = [(i, THUMB_W, THUMB_H) for i in rng if i not in self._loaded]
        if reqs:
            self.client.request_thumbs(reqs)

    def _on_thumb(self, page: int, img: QImage):
        if page >= self.count():
            return
        self._loaded.add(page)
        box = QPixmap(THUMB_W, THUMB_H)               # sabit kutu: sayfalar ne olursa olsun hizali gorunsun
        box.fill(Qt.GlobalColor.transparent)
        pm = QPixmap.fromImage(img)
        p = QPainter(box)
        p.drawPixmap((THUMB_W - pm.width()) // 2, (THUMB_H - pm.height()) // 2, pm)
        p.end()
        self.item(page).setIcon(QIcon(box))

    def showEvent(self, ev):
        super().showEvent(ev)
        self._timer.start()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._timer.start()


class OutlinePanel(QTreeWidget):
    destinationRequested = Signal(int, object)    # sayfa, y_pt veya None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setUniformRowHeights(True)
        self.itemClicked.connect(self._clicked)

    def set_toc(self, toc: list):
        self.clear()
        stack: list[tuple[int, QTreeWidgetItem]] = []
        for lvl, title, page, y in toc:
            it = QTreeWidgetItem([title or "(adsiz)"])
            it.setData(0, Qt.ItemDataRole.UserRole, (page, y))
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            if stack:
                stack[-1][1].addChild(it)
            else:
                self.addTopLevelItem(it)
            stack.append((lvl, it))
        self.expandToDepth(0)

    def _clicked(self, it, _col):
        d = it.data(0, Qt.ItemDataRole.UserRole)
        if d and d[0] >= 0:
            self.destinationRequested.emit(d[0], d[1])


class SearchBar(QWidget):
    searchRequested = Signal(str)
    nextRequested = Signal()
    prevRequested = Signal()
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Belgede ara…")
        self.edit.setClearButtonEnabled(True)
        self.label = QLabel("")
        self.label.setMinimumWidth(110)
        self.btn_prev = QToolButton()
        self.btn_prev.setText("▲")
        self.btn_prev.setToolTip("Önceki (Shift+F3)")
        self.btn_next = QToolButton()
        self.btn_next.setText("▼")
        self.btn_next.setToolTip("Sonraki (F3)")
        self.btn_close = QToolButton()
        self.btn_close.setText("✕")
        self.btn_close.setToolTip("Kapat (Esc)")
        lay.addWidget(QLabel("Ara:"))
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.btn_prev)
        lay.addWidget(self.btn_next)
        lay.addWidget(self.label)
        lay.addWidget(self.btn_close)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(280)
        self._debounce.timeout.connect(lambda: self.searchRequested.emit(self.edit.text().strip()))
        self.edit.textChanged.connect(lambda _: self._debounce.start())
        self.edit.returnPressed.connect(self._enter)
        self.btn_next.clicked.connect(self.nextRequested)
        self.btn_prev.clicked.connect(self.prevRequested)
        self.btn_close.clicked.connect(self._close)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self.edit, activated=self._close)
        self.setVisible(False)

    def _enter(self):
        if self._debounce.isActive():
            self._debounce.stop()
            self.searchRequested.emit(self.edit.text().strip())
        else:
            self.nextRequested.emit()

    def _close(self):
        self.setVisible(False)
        self.closed.emit()

    def open_and_focus(self):
        self.setVisible(True)
        self.edit.setFocus()
        self.edit.selectAll()

    def set_status(self, text: str):
        self.label.setText(text)
