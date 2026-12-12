"""
Record editor dialog - edit (or add) one record with a widget per field type.
Works on a DBFDocumentSession: all fields are validated as one unit and
applied to the document's working copy (saved with File > Save). On a
validation failure the dialog stays open and nothing is changed.
"""
from PySide6.QtWidgets import (
    QDialog, QFormLayout, QLineEdit, QPlainTextEdit, QComboBox, QDialogButtonBox,
    QMessageBox, QScrollArea, QWidget, QVBoxLayout, QLabel,
)

from app.table_model import DBFFieldTypes


class RecordEditorDialog(QDialog):
    def __init__(self, session, recno=None, parent=None):
        super().__init__(parent)
        self.session = session
        engine = self.engine = session.engine
        self.recno = recno          # None = new record
        self.widgets = {}
        self.setWindowTitle("Add Record" if recno is None else f"Edit Record {recno + 1}")
        self.resize(560, 520)

        form = QFormLayout()
        current = session.table_model.records[recno] if recno is not None else {}
        for f in engine.get_field_definitions():
            text = engine.format_value(f.name, current.get(f.name)) if current else ''
            if f.field_type == 'M':
                w = QPlainTextEdit(text)
                w.setMinimumHeight(90)
            elif f.field_type == 'L':
                w = QComboBox()
                w.addItems(['', 'T', 'F'])
                w.setCurrentText(text)
            else:
                w = QLineEdit(text)   # no maxLength: never truncate silently
                if f.field_type == 'D':
                    w.setPlaceholderText('YYYY-MM-DD')
                elif f.field_type == 'T':
                    w.setPlaceholderText('YYYY-MM-DD HH:MM:SS')
            size = (f"({f.width},{f.decimals})" if f.field_type in ('N', 'F')
                    else f"({f.width})" if f.field_type == 'C' else '')
            label = QLabel(f"{f.name}  <span style='color:gray'>"
                           f"{DBFFieldTypes.get(f.field_type, f.field_type)}{size}</span>")
            form.addRow(label, w)
            self.widgets[f.name] = w

        inner = QWidget()
        inner.setLayout(form)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        if recno is not None and session.table_model.deleted[recno]:
            layout.addWidget(QLabel("This record is marked deleted. Restore it to edit."))
            buttons.button(QDialogButtonBox.Save).setEnabled(False)
        elif session.read_only:
            layout.addWidget(QLabel("This file is open read-only."))
            buttons.button(QDialogButtonBox.Save).setEnabled(False)
        buttons.button(QDialogButtonBox.Save).setText("Apply")
        layout.addWidget(scroll)
        layout.addWidget(buttons)

    def values(self):
        out = {}
        for name, w in self.widgets.items():
            if isinstance(w, QPlainTextEdit):
                out[name] = w.toPlainText()
            elif isinstance(w, QComboBox):
                out[name] = w.currentText()
            else:
                out[name] = w.text()
        return out

    def _save(self):
        data = self.values()
        if self.recno is None:
            ok, msg, self.new_recno = self.session.append_record(
                {k: v for k, v in data.items() if v != ''})
        else:
            current = self.session.table_model.records[self.recno]
            changed = {k: v for k, v in data.items()
                       if v != self.engine.format_value(k, current.get(k))}
            ok, msg = self.session.update_fields(self.recno, changed) if changed else (True, "No change")
        if ok:
            self.accept()
        else:
            QMessageBox.warning(self, "Record not saved", msg)
