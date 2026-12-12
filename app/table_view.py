"""
Table View - QTableView for DBF data.

* Clicking a cell never writes; writes happen only when an edit is committed.
* The top-left corner is a "No." header: click it to sort by record number
  (lowest to highest), click again for highest to lowest. Column headers
  sort by that column as usual.
"""
from PySide6.QtWidgets import (
    QTableView, QAbstractItemView, QAbstractButton, QStyle, QStyleOptionHeader, QStylePainter,
)
from PySide6.QtCore import Qt, Signal, QEvent

MAX_COLUMN_WIDTH = 420
SAMPLE_ROWS = 2000


class DBFTableView(QTableView):
    """Table view for DBF data"""

    memo_edit_requested = Signal(int)          # proxy row
    record_sort_changed = Signal(object)       # Qt.SortOrder, or None when sorted by a column

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(
            QAbstractItemView.DoubleClicked |
            QAbstractItemView.EditKeyPressed |
            QAbstractItemView.AnyKeyPressed
        )
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setSortIndicatorShown(False)
        self.verticalHeader().setMinimumWidth(
            self.horizontalHeader().fontMetrics().horizontalAdvance("No. ▼") + 18)
        self.verticalHeader().setDefaultAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.doubleClicked.connect(self._on_double_clicked)

        self.record_sort_order = Qt.AscendingOrder
        self._corner = self.findChild(QAbstractButton)
        if self._corner is not None:
            self._corner.clicked.disconnect()          # default action is "select all"
            self._corner.clicked.connect(self.toggle_record_number_sort)
            self._corner.installEventFilter(self)
            self._corner.setToolTip("No. - click to sort by record number (click again to reverse)")
        self.horizontalHeader().sectionClicked.connect(self._on_header_clicked)

    # ------------------------------------------------------------- sorting

    @property
    def sorted_by_record(self) -> bool:
        """Single source of truth: the proxy model knows how it is sorted,
        whether sorting came from a header click, the No. header or code."""
        model = self.model()
        return bool(getattr(model, 'sort_by_recno', True))

    def setModel(self, model):
        super().setModel(model)
        # Sorting must be enabled after the model is set; Qt's default would
        # otherwise sort column 0 descending. Start in record-number order.
        self.setSortingEnabled(True)
        self.sort_by_record_number(Qt.AscendingOrder)

    def sort_by_record_number(self, order=Qt.AscendingOrder):
        model = self.model()
        if model is None or not hasattr(model, 'sort_by_record_number'):
            return
        self.record_sort_order = order
        self.horizontalHeader().setSortIndicatorShown(False)
        model.sort_by_record_number(order)
        if self._corner is not None:
            self._corner.update()
        self.record_sort_changed.emit(order)

    def toggle_record_number_sort(self):
        if self.sorted_by_record and self.record_sort_order == Qt.AscendingOrder:
            self.sort_by_record_number(Qt.DescendingOrder)
        else:
            self.sort_by_record_number(Qt.AscendingOrder)

    def _on_header_clicked(self, _section):
        self.horizontalHeader().setSortIndicatorShown(True)
        if self._corner is not None:
            self._corner.update()
        self.record_sort_changed.emit(None)

    def eventFilter(self, obj, event):
        if obj is self._corner and event.type() == QEvent.Paint:
            opt = QStyleOptionHeader()
            opt.initFrom(self._corner)
            opt.rect = self._corner.rect()
            # Arrow drawn as text: style-drawn indicators overlap the label
            # in the narrow corner on some styles (Fusion, Windows 11).
            arrow = ''
            if self.sorted_by_record:
                arrow = ' ▲' if self.record_sort_order == Qt.AscendingOrder else ' ▼'
            opt.text = "No." + arrow
            opt.textAlignment = Qt.AlignCenter
            opt.position = QStyleOptionHeader.OnlyOneSection
            opt.orientation = Qt.Horizontal
            if self._corner.isDown():
                opt.state |= QStyle.State_Sunken
            painter = QStylePainter(self._corner)
            painter.drawControl(QStyle.CE_Header, opt)
            return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------- columns

    def fit_columns(self):
        """Size every column to its widest value (sampled), header included.
        Computed directly from font metrics so it does not depend on Qt
        having laid out the rows yet."""
        model = self.model()
        if model is None:
            return
        fm = self.fontMetrics()
        header_fm = self.horizontalHeader().fontMetrics()
        rows = min(model.rowCount(), SAMPLE_ROWS)
        for col in range(model.columnCount()):
            title = str(model.headerData(col, Qt.Horizontal, Qt.DisplayRole) or '')
            width = header_fm.horizontalAdvance(title) + 28       # room for sort arrow
            for row in range(rows):
                text = model.data(model.index(row, col), Qt.DisplayRole)
                if text:
                    width = max(width, fm.horizontalAdvance(str(text)) + 16)
            self.setColumnWidth(col, min(width, MAX_COLUMN_WIDTH))

    # ------------------------------------------------------------- misc

    def _on_double_clicked(self, index):
        # Memo cells are not inline-editable; open the record editor instead
        if index.isValid() and not (self.model().flags(index) & Qt.ItemIsEditable):
            self.memo_edit_requested.emit(index.row())

    def selected_proxy_rows(self):
        return sorted({idx.row() for idx in self.selectionModel().selectedRows()})
