"""
Table model for DBF data.

Each model row is bound to a physical DBF record number, so the view can be
sorted/filtered through a QSortFilterProxyModel without ever writing to the
wrong record. Edits are written to the DBF in setData(); if the write fails
the model is left unchanged, so the view keeps showing the previous value.
"""
from datetime import date, datetime
from decimal import Decimal

from PySide6.QtCore import Qt, QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Signal
from PySide6.QtGui import QBrush, QColor, QFont

from core.validation import UnreadableValue, format_value

SORT_ROLE = Qt.UserRole + 1


class DBFTableModel(QAbstractTableModel):
    """Source model: one row per physical DBF record (deleted ones included)."""

    write_succeeded = Signal(int, str)   # recno, field name
    write_failed = Signal(str)           # message for the user

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dbf_engine = None
        self.fields = []
        self.field_names = []
        self.records = []        # list of dicts
        self.deleted = []        # list of bools, same index as records
        self._specs = []         # FieldSpec per column, built once per load (format_value input)
        self._sort_cache = {}    # column -> [sort key per row]; built lazily, kept in step with edits
        self._writing = False
        self.session = None      # DBFDocumentSession that owns this model (buffered edits)

    # ------------------------------------------------------------ population

    def set_database(self, dbf_engine):
        """Load records. Always completes the model reset, even if loading
        fails (the model is then left empty and the exception re-raised)."""
        self.beginResetModel()
        try:
            self.dbf_engine = dbf_engine
            self._load()
        except Exception:
            self.dbf_engine = None
            self.fields, self.field_names, self.records, self.deleted = [], [], [], []
            self._specs = []
            self._sort_cache.clear()
            raise
        finally:
            self.endResetModel()

    def reload(self):
        self.set_database(self.dbf_engine)

    def _load(self):
        if self.dbf_engine and self.dbf_engine.table is not None:
            self.fields = self.dbf_engine.get_field_definitions()
            self.field_names = [f.name for f in self.fields]
            self._specs = [f.to_spec() for f in self.fields]
            self.records, self.deleted = self.dbf_engine.get_records_with_deleted()
        else:
            self.fields, self.field_names, self.records, self.deleted = [], [], [], []
            self._specs = []
        self._sort_cache.clear()

    # ---- working-copy mutations (called by the owning DBFDocumentSession)

    def apply_values(self, recno: int, values: dict):
        self.records[recno].update(values)
        self._sync_sort_row(recno)
        self.dataChanged.emit(self.index(recno, 0),
                              self.index(recno, max(0, len(self.field_names) - 1)))

    def append_row(self, values: dict, deleted: bool = False) -> int:
        recno = len(self.records)
        self.beginInsertRows(QModelIndex(), recno, recno)
        self.records.append(dict(values))
        self.deleted.append(deleted)
        for col, keys in self._sort_cache.items():
            keys.append(self._sort_key(self.records[recno].get(self.field_names[col])))
        self.endInsertRows()
        return recno

    def remove_last_row(self) -> int:
        """Remove the most recently appended (unsaved) row - used by undo."""
        recno = len(self.records) - 1
        self.beginRemoveRows(QModelIndex(), recno, recno)
        self.records.pop()
        self.deleted.pop()
        for keys in self._sort_cache.values():
            keys.pop()
        self.endRemoveRows()
        return recno

    def set_deleted(self, recno: int, flag: bool):
        self.deleted[recno] = flag
        self.dataChanged.emit(self.index(recno, 0),
                              self.index(recno, max(0, len(self.field_names) - 1)))

    def refresh_record(self, recno: int):
        """Re-read one record from the engine and repaint its row."""
        if 0 <= recno < len(self.records):
            self.records[recno] = self.dbf_engine.get_record(recno)
            self.deleted[recno] = self.dbf_engine.is_deleted(recno)
            self._sync_sort_row(recno)
            self.dataChanged.emit(self.index(recno, 0),
                                  self.index(recno, max(0, len(self.field_names) - 1)))

    def recno_for_row(self, row: int) -> int:
        """Source rows are record numbers."""
        return row

    def get_cell_data(self, row, col):
        if 0 <= row < len(self.records) and 0 <= col < len(self.field_names):
            return self.records[row].get(self.field_names[col])
        return None

    def display_text(self, row, col) -> str:
        value = self.get_cell_data(row, col)
        if not self.dbf_engine:
            return ''
        # Cached FieldSpec: avoids a per-cell field-name scan + table.field_info() lookup
        return format_value(self._specs[col], value)

    def sort_key_at(self, row, col):
        """Sort key of one cell. A column's keys are built in one pass the first
        time that column is sorted, then kept in step with every edit (see
        _sync_sort_row / append_row / remove_last_row). Qt calls lessThan()
        O(n log n) times per sort, so each call must be a plain list lookup."""
        keys = self._sort_cache.get(col)
        if keys is None:
            name = self.field_names[col]
            sort_key = self._sort_key
            keys = self._sort_cache[col] = [sort_key(rec.get(name)) for rec in self.records]
        return keys[row]

    def _sync_sort_row(self, recno):
        """Refresh the cached sort keys of ONE row after it changed."""
        if self._sort_cache:
            rec = self.records[recno]
            for col, keys in self._sort_cache.items():
                keys[recno] = self._sort_key(rec.get(self.field_names[col]))

    # --------------------------------------------------------- Qt interface

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.records)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.field_names)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row, col = index.row(), index.column()
        field = self.fields[col]

        if role == Qt.DisplayRole:
            text = self.display_text(row, col)
            if field.field_type == 'M':
                first = text.splitlines()[0] if text else ''
                return first + (' …' if len(text) > len(first) else '')
            return text
        if role == Qt.EditRole:
            return self.display_text(row, col)
        if role == SORT_ROLE:
            return self.sort_key_at(row, col)
        if role == Qt.TextAlignmentRole and field.field_type in ('N', 'F', 'I', 'B', 'Y'):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role in (Qt.ForegroundRole, Qt.BackgroundRole, Qt.ToolTipRole) and \
                isinstance(self.get_cell_data(row, col), UnreadableValue):
            if role == Qt.ForegroundRole:
                return QBrush(QColor(176, 0, 32))
            if role == Qt.BackgroundRole:
                return QBrush(QColor(255, 236, 236))
            return ("This value could not be read as " + DBFFieldTypes.get(field.field_type, field.field_type)
                    + f" (raw text in file: '{self.get_cell_data(row, col)}'). It is left unchanged "
                      "unless you type a new value.")
        if role == Qt.ForegroundRole and self.deleted[row]:
            return QBrush(QColor(150, 150, 150))
        if role == Qt.FontRole and self.deleted[row]:
            font = QFont()
            font.setStrikeOut(True)
            return font
        if role == Qt.ToolTipRole and self.deleted[row]:
            return "Record marked deleted"
        return None

    @staticmethod
    def _sort_key(value):
        # Tuple keeps blanks first and never compares unlike types
        if value is None or value == '':
            return (0, '')
        if isinstance(value, bool):
            return (1, str(int(value)))
        if isinstance(value, (int, float, Decimal)):
            return (2, float(value))
        if isinstance(value, (date, datetime)):
            return (3, value.isoformat())
        return (4, str(value).lower())

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or not index.isValid() or self._writing:
            return False
        if self.dbf_engine is None or self.dbf_engine.table is None:
            self.write_failed.emit("The database is closed; the edit was not saved.")
            return False
        row, col = index.row(), index.column()
        if value == self.display_text(row, col):
            return False  # nothing changed - no write

        self._writing = True
        try:
            recno = self.recno_for_row(row)
            field_name = self.field_names[col]
            try:
                if self.session is not None:
                    ok, msg = self.session.set_value(recno, field_name, value)   # buffered
                else:
                    ok, msg = self.dbf_engine.update_field(recno, field_name, value)
            except Exception as e:     # never let an exception escape into Qt
                ok, msg = False, f"Unexpected error: {e}"
            if not ok:
                self.write_failed.emit(f"Record {recno + 1}, field {field_name}:\n{msg}")
                return False
            if self.session is None:
                self.records[recno] = self.dbf_engine.get_record(recno)
                self._sync_sort_row(recno)
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.field_names) - 1))
            self.write_succeeded.emit(recno, field_name)
            return True
        finally:
            self._writing = False

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and 0 <= section < len(self.fields):
            f = self.fields[section]
            if role == Qt.DisplayRole:
                return f.name
            if role == Qt.ToolTipRole:
                size = f"({f.width},{f.decimals})" if f.field_type in ('N', 'F') else f"({f.width})"
                return f"{f.name}: {DBFFieldTypes.get(f.field_type, f.field_type)} {size}"
        if orientation == Qt.Vertical and role == Qt.DisplayRole:
            return str(section + 1)
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if self.session is not None:
            if self.session.read_only:
                return flags
        elif self.dbf_engine is not None and self.dbf_engine.read_only:
            return flags
        if (not self.deleted[index.row()]
                and self.fields[index.column()].field_type != 'M'):  # memo: use the record editor
            flags |= Qt.ItemIsEditable
        return flags


DBFFieldTypes = {
    'C': 'Character', 'N': 'Numeric', 'F': 'Float', 'D': 'Date', 'L': 'Logical',
    'M': 'Memo', 'I': 'Integer', 'B': 'Double', 'Y': 'Currency', 'T': 'DateTime',
}


class DBFFilterProxyModel(QSortFilterProxyModel):
    """Sorting + search/filter + hide deleted records."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.search_text = ''
        self.search_column = -1     # -1 = all columns
        self.exact = False
        self.show_deleted = False
        self.sort_by_recno = True        # natural file order until a column is sorted
        self._recno_request = False
        self.setSortRole(SORT_ROLE)

    def sort_by_record_number(self, order=Qt.AscendingOrder):
        self._recno_request = True
        try:
            self.sort(0, order)
        finally:
            self._recno_request = False

    def sort(self, column, order=Qt.AscendingOrder):
        self.sort_by_recno = self._recno_request or column < 0
        if self.sort_by_recno and order == Qt.AscendingOrder:
            # Record-number order IS the source order: sort(-1) restores it with no
            # lessThan() calls (a Python callback per comparison is what made opening,
            # filtering and toggling deleted rows slow on large files).
            super().sort(-1, order)
        else:
            super().sort(column, order)

    def set_search(self, text: str, column: int = -1, exact: bool = False):
        self.search_text = text.strip().lower()
        self.search_column = column
        self.exact = exact
        self.refilter()

    def set_show_deleted(self, show: bool):
        self.show_deleted = show
        self.refilter()

    def refilter(self):
        # Qt 6.10+ replaces invalidateFilter() with begin/endFilterChange()
        if hasattr(self, 'beginFilterChange'):
            self.beginFilterChange()
            self.endFilterChange()
        else:
            self.invalidateFilter()

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        """Row numbers are the VISIBLE position (1..N in the current filter/sort
        order), not the physical DBF record number. Deleted, filtered-out and
        sorted rows therefore never leave gaps. The physical record number is
        shown as a tooltip; record identity itself is unchanged."""
        if orientation == Qt.Vertical:
            if role == Qt.DisplayRole:
                return str(section + 1)
            if role == Qt.ToolTipRole and 0 <= section < self.rowCount():
                return f"Row {section + 1} — record #{self.recno_for_proxy_row(section) + 1} in the file"
        return super().headerData(section, orientation, role)

    def lessThan(self, left, right):
        if self.sort_by_recno:
            return left.row() < right.row()       # source rows are record numbers
        model = self.sourceModel()
        col = left.column()
        return model.sort_key_at(left.row(), col) < model.sort_key_at(right.row(), col)

    def recno_for_proxy_row(self, proxy_row: int) -> int:
        src = self.mapToSource(self.index(proxy_row, 0))
        return self.sourceModel().recno_for_row(src.row())

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        if not self.show_deleted and model.deleted[source_row]:
            return False
        if not self.search_text:
            return True
        cols = [self.search_column] if self.search_column >= 0 else range(model.columnCount())
        for col in cols:
            text = model.display_text(source_row, col).lower()
            if (text == self.search_text) if self.exact else (self.search_text in text):
                return True
        return False