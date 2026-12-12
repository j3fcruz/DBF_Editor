"""
Workspace search panel: search the active document or every open document.

Results identify a hit by (document_id, physical record number, field name),
never by a view row, so navigating works regardless of each document's
sorting and filtering. Values searched are the documents' working copies
(including unsaved edits).
"""
from dataclasses import dataclass
from typing import List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

MAX_RESULTS = 5000


@dataclass
class SearchHit:
    document_id: str
    file_name: str
    recno: int
    field: str
    value: str
    deleted: bool


def search_sessions(sessions, text: str, exact: bool = False, limit: int = MAX_RESULTS) -> List[SearchHit]:
    q = text.strip().lower()
    hits: List[SearchHit] = []
    if not q:
        return hits
    for s in sessions:
        if s.engine is None:
            continue
        model = s.table_model
        for recno, rec in enumerate(model.records):
            for name in model.field_names:
                shown = s.engine.format_value(name, rec.get(name))
                low = shown.lower()
                if (low == q) if exact else (q in low):
                    hits.append(SearchHit(s.document_id, s.display_name, recno, name, shown,
                                          model.deleted[recno]))
                    if len(hits) >= limit:
                        return hits
    return hits


class WorkspaceSearchPanel(QWidget):
    result_activated = Signal(object)          # SearchHit

    SCOPE_ACTIVE, SCOPE_ALL = 0, 1

    def __init__(self, sessions_provider, parent=None):
        """sessions_provider(scope) -> list of sessions to search."""
        super().__init__(parent)
        self._provider = sessions_provider
        self.input = QLineEdit()
        self.input.setPlaceholderText("Search text")
        self.input.setClearButtonEnabled(True)
        self.scope = QComboBox()
        self.scope.addItems(["Active document", "All open documents"])
        self.exact = QCheckBox("Exact")
        self.go = QPushButton("Search")
        self.summary = QLabel()
        self.results = QTreeWidget()
        self.results.setColumnCount(4)
        self.results.setHeaderLabels(["File", "Record #", "Field", "Value"])
        self.results.setRootIsDecorated(False)
        self.results.setUniformRowHeights(True)
        self.results.setAlternatingRowColors(True)
        self.results.header().setSectionResizeMode(3, QHeaderView.Stretch)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.input, 1)
        top.addWidget(self.scope)
        top.addWidget(self.exact)
        top.addWidget(self.go)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.addLayout(top)
        lay.addWidget(self.summary)
        lay.addWidget(self.results, 1)

        self.go.clicked.connect(self.run)
        self.input.returnPressed.connect(self.run)
        self.results.itemActivated.connect(self._activate)
        self.results.itemClicked.connect(self._activate)
        self.hits: List[SearchHit] = []

    def run(self, text=None, scope=None, exact=None) -> List[SearchHit]:
        if text is not None:
            self.input.setText(text)
        if scope is not None:
            self.scope.setCurrentIndex(scope)
        if exact is not None:
            self.exact.setChecked(exact)
        sessions = self._provider(self.scope.currentIndex())
        self.hits = search_sessions(sessions, self.input.text(), self.exact.isChecked())
        self.results.clear()
        items = []
        for i, h in enumerate(self.hits):
            it = QTreeWidgetItem([h.file_name, str(h.recno + 1), h.field,
                                  h.value + ("  (deleted)" if h.deleted else "")])
            it.setData(0, Qt.UserRole, i)
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            items.append(it)
        self.results.addTopLevelItems(items)
        for c in range(3):
            self.results.resizeColumnToContents(c)
        docs = len({h.document_id for h in self.hits})
        more = " (limit reached)" if len(self.hits) >= MAX_RESULTS else ""
        self.summary.setText(f"{len(self.hits)} match(es) in {docs} document(s) for "
                             f"'{self.input.text()}'{more}" if self.input.text().strip() else "")
        return self.hits

    def _activate(self, item, _column=0):
        i = item.data(0, Qt.UserRole)
        if i is not None and 0 <= i < len(self.hits):
            self.result_activated.emit(self.hits[i])
