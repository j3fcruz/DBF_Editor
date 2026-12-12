"""
Import preview dialog (CSV / Excel -> new DBF).
Shows the source data and the proposed DBF fields; the user can change field
names, types, widths and decimals before anything is written.
"""
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QTableWidget, QTableWidgetItem,
    QDialogButtonBox, QMessageBox, QSpinBox, QHeaderView,
)

from PySide6.QtCore import Qt

from core.dbf_engine import DBFField

FIELD_TYPES = ['C', 'N', 'D', 'L', 'M']
SOURCE_ENCODINGS = ['utf-8-sig', 'cp1252', 'cp1250', 'cp1251', 'cp437', 'cp850', 'latin-1', 'gb18030', 'big5']
DBF_CODEPAGES = ['cp1252', 'cp1250', 'cp1251', 'cp437', 'cp850']


class ImportDialog(QDialog):
    """loader(encoding_or_None, codepage) -> ImportPlan. encoding is ignored for Excel."""

    def __init__(self, title, loader, with_encoding=True, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(900, 620)
        self.loader = loader
        self.plan = None

        top = QHBoxLayout()
        self.encoding = QComboBox()
        self.encoding.addItems(SOURCE_ENCODINGS)
        if with_encoding:
            top.addWidget(QLabel("Source encoding:"))
            top.addWidget(self.encoding)
        self.codepage = QComboBox()
        self.codepage.addItems(DBF_CODEPAGES)
        top.addWidget(QLabel("DBF code page:"))
        top.addWidget(self.codepage)
        top.addStretch()
        self.info = QLabel()
        top.addWidget(self.info)

        self.schema = QTableWidget(0, 6)
        self.schema.setHorizontalHeaderLabels(['Source column', 'DBF field', 'Type', 'Width', 'Decimals', 'Note'])
        self.schema.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.preview = QTableWidget()

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Import")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(QLabel("Field mapping (editable):"))
        layout.addWidget(self.schema, 3)
        layout.addWidget(QLabel("Data preview (first 50 rows):"))
        layout.addWidget(self.preview, 2)
        layout.addWidget(buttons)

        self.encoding.currentTextChanged.connect(self._reload)
        self.codepage.currentTextChanged.connect(self._reload)
        self._reload()

    def _reload(self):
        try:
            self.plan = self.loader(self.encoding.currentText(), self.codepage.currentText())
        except UnicodeDecodeError as e:
            self.plan = None
            self.info.setText(f"<b style='color:#b00'>Not valid {self.encoding.currentText()} - choose another encoding</b>")
            self.schema.setRowCount(0)
            self.preview.clear()
            return
        except Exception as e:
            self.plan = None
            self.info.setText(f"<b style='color:#b00'>{e}</b>")
            self.schema.setRowCount(0)
            self.preview.clear()
            return
        self.info.setText(f"{len(self.plan.rows)} rows, {len(self.plan.fields)} columns")
        self._fill_schema()
        self._fill_preview()

    def _fill_schema(self):
        fields = self.plan.fields
        self.schema.setRowCount(len(fields))
        for r, (src, f) in enumerate(zip(self.plan.source_headers, fields)):
            item = QTableWidgetItem(src)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.schema.setItem(r, 0, item)
            self.schema.setItem(r, 1, QTableWidgetItem(f.name))
            combo = QComboBox()
            combo.addItems(FIELD_TYPES)
            combo.setCurrentText(f.field_type)
            self.schema.setCellWidget(r, 2, combo)
            w = QSpinBox(); w.setRange(1, 254); w.setValue(max(1, f.width))
            d = QSpinBox(); d.setRange(0, 15); d.setValue(f.decimals)
            self.schema.setCellWidget(r, 3, w)
            self.schema.setCellWidget(r, 4, d)
            self.schema.setItem(r, 5, QTableWidgetItem(
                'renamed' if f.name != src else ''))
        self.schema.resizeColumnsToContents()

    def _fill_preview(self):
        rows = self.plan.rows[:50]
        self.preview.clear()
        self.preview.setColumnCount(len(self.plan.source_headers))
        self.preview.setHorizontalHeaderLabels(self.plan.source_headers)
        self.preview.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row[:len(self.plan.source_headers)]):
                self.preview.setItem(r, c, QTableWidgetItem('' if v is None else str(v)))

    def _accept(self):
        if self.plan is None:
            QMessageBox.warning(self, "Import", "Nothing to import - fix the errors shown first.")
            return
        fields, seen = [], set()
        for r in range(self.schema.rowCount()):
            name = self.schema.item(r, 1).text().strip().upper()
            t = self.schema.cellWidget(r, 2).currentText()
            if not name or len(name) > 10 or not name[0].isalpha() or \
                    not all(ch.isalnum() or ch == '_' for ch in name) or not name.isascii():
                QMessageBox.warning(self, "Import", f"Row {r + 1}: '{name}' is not a valid DBF field name "
                                                    "(letters, digits, _; start with a letter; max 10).")
                return
            if name in seen:
                QMessageBox.warning(self, "Import", f"Duplicate field name {name}")
                return
            seen.add(name)
            width = self.schema.cellWidget(r, 3).value()
            dec = self.schema.cellWidget(r, 4).value() if t == 'N' else 0
            if t == 'N' and (width > 20 or dec >= width):
                QMessageBox.warning(self, "Import", f"{name}: numeric width must be <= 20 and greater than decimals")
                return
            fields.append(DBFField(name, t, {'D': 8, 'L': 1, 'M': 10}.get(t, width), dec))
        self.plan.fields = fields
        self.accept()

    def selected_codepage(self):
        return self.codepage.currentText()

    def selected_encoding(self):
        return self.encoding.currentText()
