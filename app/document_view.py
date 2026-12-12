"""
DocumentView - the widget shown in one workspace tab.

Owns only view state for its DBFDocumentSession: search/filter inputs, the
table view (selection, sorting) and record navigation. Data and editing live
in the session.
"""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemDelegate, QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from app.table_view import DBFTableView


class DocumentView(QWidget):
    status_changed = Signal()

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session

        # ---- information bar
        self.info_label = QLabel()
        self.info_label.setObjectName("DocInfo")
        self.info_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        # ---- search / filter bar (state belongs to this document only)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Filter this file - results update as you type")
        self.search_input.setClearButtonEnabled(True)
        self.search_field = QComboBox()
        self.exact_check = QCheckBox("Exact match")
        self.search_button = QPushButton("Filter")
        self.clear_button = QPushButton("Clear")
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(QLabel("Filter:"))
        bar.addWidget(self.search_input, 1)
        bar.addWidget(self.search_field)
        bar.addWidget(self.exact_check)
        bar.addWidget(self.search_button)
        bar.addWidget(self.clear_button)

        # ---- table
        self.table_view = DBFTableView()
        self.table_view.setModel(session.proxy_model)

        # ---- record navigation
        self.nav_buttons = {}
        nav = QHBoxLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        for key, text, tip in (('first', '⏮', 'First record'), ('prev', '◀', 'Previous record'),
                               ('next', '▶', 'Next record'), ('last', '⏭', 'Last record')):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.clicked.connect(lambda _=False, k=key: self.navigate(k))
            nav.addWidget(b)
            self.nav_buttons[key] = b
        self.nav_label = QLabel()
        nav.addWidget(self.nav_label)
        nav.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 4)
        layout.setSpacing(4)
        layout.addWidget(self.info_label)
        layout.addLayout(bar)
        layout.addWidget(self.table_view, 1)
        layout.addLayout(nav)

        # ---- wiring
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.search_records)
        self.search_input.textChanged.connect(lambda _: self._timer.start())
        self.search_input.returnPressed.connect(self.search_records)
        self.search_field.currentIndexChanged.connect(lambda _: self._timer.start())
        self.exact_check.toggled.connect(lambda _: self._timer.start())
        self.search_button.clicked.connect(self.search_records)
        self.clear_button.clicked.connect(self.clear_search)
        self.table_view.selectionModel().currentRowChanged.connect(lambda *_: self._emit_status())
        self.table_view.record_sort_changed.connect(lambda _: self._emit_status())
        session.proxy_model.rowsInserted.connect(lambda *_: self._emit_status())
        session.proxy_model.rowsRemoved.connect(lambda *_: self._emit_status())
        session.proxy_model.modelReset.connect(self._on_reset)
        session.state_changed.connect(self.refresh_info)
        session.table_model.dataChanged.connect(self._grow_columns)
        self._on_reset()

    def _grow_columns(self, top_left, bottom_right, _roles=None):
        """Widen (never shrink) columns so edited values are not cut off."""
        model = self.session.table_model
        fm = self.table_view.fontMetrics()
        for col in range(top_left.column(), bottom_right.column() + 1):
            need = 0
            for row in range(top_left.row(), bottom_right.row() + 1):
                text = model.data(model.index(row, col))
                if text:
                    need = max(need, fm.horizontalAdvance(str(text)) + 16)
            if need > self.table_view.columnWidth(col):
                self.table_view.setColumnWidth(col, min(need, 420))

    # ------------------------------------------------------------ helpers

    def _emit_status(self):
        self.update_nav()
        self.status_changed.emit()

    def _on_reset(self):
        names = self.session.table_model.field_names
        current = self.search_field.currentText()
        self.search_field.blockSignals(True)
        self.search_field.clear()
        self.search_field.addItem("All fields")
        self.search_field.addItems(names)
        if current in names:
            self.search_field.setCurrentText(current)
        self.search_field.blockSignals(False)
        self.table_view.fit_columns()
        self.refresh_info()
        self._emit_status()

    def refresh_info(self):
        s = self.session
        if s.engine is None:
            self.info_label.setText("")
            return
        insp = s.engine.inspection
        parts = [f"<b>{s.display_name}</b>",
                 f"{insp.version if insp else ''}",
                 f"{s.record_count} records", f"{len(s.table_model.field_names)} fields",
                 f"code page {s.encoding}"]
        if s.read_only:
            parts.append("<span style='color:#B00020'><b>READ-ONLY</b></span>")
        if s.is_modified:
            parts.append(f"<span style='color:#9A6700'><b>{len(s.ops)} unsaved change(s)</b></span>")
        self.info_label.setText(" &nbsp;·&nbsp; ".join(p for p in parts if p))
        self.info_label.setToolTip(str(s.file_path))
        self.update_nav()

    # ------------------------------------------------------------ search

    def search_records(self):
        self._timer.stop()
        column = self.search_field.currentIndex() - 1
        self.session.proxy_model.set_search(self.search_input.text(), column, self.exact_check.isChecked())
        self._emit_status()

    def clear_search(self):
        self._timer.stop()
        self.search_input.blockSignals(True)
        self.search_input.clear()
        self.search_input.blockSignals(False)
        self.session.proxy_model.set_search('', -1, False)
        self._emit_status()

    @property
    def filter_active(self) -> bool:
        return bool(self.session.proxy_model.search_text)

    # ------------------------------------------------------------ selection

    def selected_recnos(self):
        proxy = self.session.proxy_model
        return [proxy.recno_for_proxy_row(r) for r in self.table_view.selected_proxy_rows()]

    def current_recno(self):
        idx = self.table_view.currentIndex()
        if idx.isValid():
            return self.session.proxy_model.recno_for_proxy_row(idx.row())
        rows = self.table_view.selected_proxy_rows()
        return self.session.proxy_model.recno_for_proxy_row(rows[0]) if rows else None

    def select_recno(self, recno, field_name=None, reveal=True) -> str:
        """Select the row of physical record `recno` (and the cell of field_name).
        If the record is hidden by this document's filter or by 'show deleted',
        and reveal is True, the filter is cleared / deleted rows shown.
        Returns a note describing anything that had to change ('' if nothing)."""
        s = self.session
        model, proxy = s.table_model, s.proxy_model
        if not 0 <= recno < model.rowCount():
            return "record no longer exists"
        note = ''
        col = model.field_names.index(field_name) if field_name in model.field_names else 0
        pidx = proxy.mapFromSource(model.index(recno, col))
        if not pidx.isValid() and reveal:
            if model.deleted[recno] and not proxy.show_deleted:
                proxy.set_show_deleted(True)
                note = "deleted records are now shown"
                pidx = proxy.mapFromSource(model.index(recno, col))
            if not pidx.isValid() and self.filter_active:
                self.clear_search()
                note = (note + "; " if note else '') + "the filter was cleared to show the record"
                pidx = proxy.mapFromSource(model.index(recno, col))
        if not pidx.isValid():
            return "record is hidden"
        self.table_view.clearSelection()
        self.table_view.setCurrentIndex(pidx)
        self.table_view.selectRow(pidx.row())
        self.table_view.scrollTo(pidx, QAbstractItemView.PositionAtCenter)
        self._emit_status()
        return note

    def navigate(self, where):
        proxy = self.session.proxy_model
        n = proxy.rowCount()
        if not n:
            return
        cur = self.table_view.currentIndex()
        row = cur.row() if cur.isValid() else -1
        col = cur.column() if cur.isValid() else 0
        target = {'first': 0, 'last': n - 1,
                  'prev': max(0, row - 1), 'next': min(n - 1, row + 1)}[where]
        idx = proxy.index(target, col)
        self.table_view.setCurrentIndex(idx)
        self.table_view.selectRow(target)
        self.table_view.scrollTo(idx)

    def update_nav(self):
        proxy = self.session.proxy_model
        n = proxy.rowCount()
        cur = self.table_view.currentIndex()
        pos = cur.row() + 1 if cur.isValid() else 0
        total = self.session.record_count
        shown = f" (showing {n} of {total})" if n != total else ''
        self.nav_label.setText(f"Row {pos} of {n}{shown}" if pos else f"{n} rows{shown}")
        for k, b in self.nav_buttons.items():
            b.setEnabled(n > 0)

    def commit_pending_edit(self):
        """Commit a cell editor that is still open (e.g. before save / close / switch)."""
        tv = self.table_view
        if tv.state() == QAbstractItemView.EditingState:
            editor = tv.indexWidget(tv.currentIndex())
            if editor is None:
                from PySide6.QtWidgets import QApplication, QLineEdit
                editors = tv.viewport().findChildren(QLineEdit)
                editor = editors[0] if editors else QApplication.focusWidget()
            if editor is not None:
                tv.commitData(editor)
                tv.closeEditor(editor, QAbstractItemDelegate.NoHint)
