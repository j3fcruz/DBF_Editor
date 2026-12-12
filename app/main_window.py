"""
Main Window - multi-document DBF workspace.

Every open DBF is a DBFDocumentSession (own engine, models, pending changes,
fingerprint, read-only and error state) shown in its own tab (DocumentView).
All actions resolve the *active* session at the moment they run; nothing is
cached across tabs.

Editing model: edits are validated immediately and kept as pending changes
of their document (tab shows *). File > Save writes the active document,
File > Save All every modified document; each save is verified and either
fully applied or not applied at all (see app/document_session.py).
"""
import logging
import os
import weakref
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QSize, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QFormLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMenu, QMessageBox, QPushButton, QSpinBox, QStackedWidget, QTabWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from core.backup_manager import BackupManager
from core.dbf_engine import DBFEngine, DBFField
from core.file_manager import FileManager
from core.integrity_validator import IntegrityValidator
from core.migration_engine import MigrationEngine
from core.safe_files import find_leftovers
from services.csv_service import CSVService
from services.excel_service import ExcelService
from services.import_schema import write_plan
from app.dialogs.import_dialog import ImportDialog
from app.dialogs.record_editor import RecordEditorDialog
from app.document_session import DBFDocumentSession, same_file
from app.document_view import DocumentView
from app.resources import app_icon, asset_path, icon
from app.workspace_search import WorkspaceSearchPanel

logger = logging.getLogger(__name__)

TOOLBAR_STYLE = """
QToolBar#MainToolbar {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #EEF2F8);
    border-bottom: 1px solid #C5D3E4;
    spacing: 2px;
    padding: 3px 4px;
}
QToolBar#MainToolbar::separator { background: #C5D3E4; width: 1px; margin: 6px 6px; }
QToolBar#MainToolbar QToolButton {
    color: #1F3A5F; padding: 3px 7px; border: 1px solid transparent; border-radius: 4px;
}
QToolBar#MainToolbar QToolButton:hover { background: #DCE8F5; border-color: #A9BED8; }
QToolBar#MainToolbar QToolButton:pressed,
QToolBar#MainToolbar QToolButton:checked { background: #C7DBF0; border-color: #5B9BD5; }
QToolBar#MainToolbar QToolButton::menu-indicator { subcontrol-position: bottom right; width: 8px; }
"""

WORKSPACE_STYLE = """
QTabWidget#Workspace::pane { border: 1px solid #C5D3E4; border-top: none; background: #FFFFFF; }
QTabWidget#Workspace QTabBar::tab {
    background: #E9EEF5; color: #3A4A5F; border: 1px solid #C5D3E4; border-bottom: none;
    padding: 5px 10px; margin-right: 2px; border-top-left-radius: 3px; border-top-right-radius: 3px;
}
QTabWidget#Workspace QTabBar::tab:selected {
    background: #FFFFFF; color: #1F3A5F; font-weight: 600; border-top: 3px solid #1F3A5F;
}
QTabWidget#Workspace QTabBar::tab:hover:!selected { background: #DCE8F5; }
QLabel#DocInfo { color: #3A4A5F; padding: 2px 0; }
QWidget#EmptyState { background: #F6F8FB; }
QLabel#EmptyTitle { color: #1F3A5F; font-size: 18pt; font-weight: 600; }
QLabel#EmptyHint { color: #5A6B80; }
"""

MAX_CLOSED_HISTORY = 20


class EmptyState(QWidget):
    """Shown when no document is open."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.setObjectName("EmptyState")
        self.setAttribute(Qt.WA_StyledBackground, True)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(72, 72))
        logo.setAlignment(Qt.AlignCenter)
        title = QLabel("No DBF file open")
        title.setObjectName("EmptyTitle")
        title.setAlignment(Qt.AlignCenter)
        hint = QLabel("Open one or more DBF files, or drag them into this window.\n"
                      "Each file opens in its own tab.")
        hint.setObjectName("EmptyHint")
        hint.setAlignment(Qt.AlignCenter)
        buttons = QHBoxLayout()
        for text, slot, name in (("Open DBF Files...", window.open_file, 'open'),
                                 ("New DBF...", window.new_file, 'new'),
                                 ("Import CSV...", window.import_csv, 'import')):
            b = QPushButton(icon(name), text)
            b.setMinimumHeight(32)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        self.recent = QListWidget()
        self.recent.setMaximumWidth(520)
        self.recent.setMaximumHeight(170)
        self.recent.itemActivated.connect(lambda it: window.open_paths([it.data(Qt.UserRole)]))
        self.recent.itemClicked.connect(lambda it: window.open_paths([it.data(Qt.UserRole)]))
        lay = QVBoxLayout(self)
        lay.addStretch(2)
        lay.addWidget(logo)
        lay.addWidget(title)
        lay.addWidget(hint)
        lay.addSpacing(12)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addLayout(buttons)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addSpacing(16)
        self.recent_label = QLabel("Recent files")
        self.recent_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.recent_label)
        r2 = QHBoxLayout()
        r2.addStretch(1)
        r2.addWidget(self.recent, 2)
        r2.addStretch(1)
        lay.addLayout(r2)
        lay.addStretch(3)

    def set_recent(self, recent):
        self.recent.clear()
        for info in recent:
            it = QListWidgetItem(icon('open'), f"{info['name']}    {Path(info['path']).parent}")
            it.setData(Qt.UserRole, info['path'])
            it.setToolTip(info['path'])
            self.recent.addItem(it)
        self.recent.setVisible(bool(recent))
        self.recent_label.setVisible(bool(recent))


class MainWindow(QMainWindow):
    """Main application window (multi-document workspace)"""

    WRITE_ACTIONS = ('add_row', 'edit_row', 'duplicate_row', 'delete_row', 'restore_row',
                     'add_column', 'rename_column', 'delete_column', 'restore')

    def __init__(self):
        super().__init__()
        self.setWindowTitle("PatronHubDevs DBF Editor")
        self.setWindowIcon(app_icon())
        self.resize(1280, 820)
        self.setAcceptDrops(True)

        self.backup_manager = BackupManager()
        self.file_manager = FileManager()
        self.closed_history: List[str] = []
        self.writes_this_session = 0
        self.last_error = ''
        self.last_open_report = []

        self._create_ui()
        self._create_actions()
        self._create_menus()
        self._create_toolbars()
        self._create_docks()
        self._create_status_bar()
        self._update_action_states()
        self._update_empty_state()
        QApplication.instance().applicationStateChanged.connect(self._on_app_state)
        logger.info("Main window initialized")

    # ============================================================ structure

    def _create_ui(self):
        self.tabs = QTabWidget()
        self.tabs.setObjectName("Workspace")
        self.tabs.setDocumentMode(False)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideMiddle)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabBar().setContextMenuPolicy(Qt.CustomContextMenu)
        self.tabs.tabBar().customContextMenuRequested.connect(self._tab_context_menu)
        self.empty_state = EmptyState(self)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.empty_state)
        self.stack.addWidget(self.tabs)
        self.setCentralWidget(self.stack)
        close_icon = asset_path("icons", "tab_close.svg").as_posix()
        self.setStyleSheet(WORKSPACE_STYLE + f"""
QTabWidget#Workspace QTabBar::close-button {{ image: url("{close_icon}"); subcontrol-position: right;
    width: 14px; height: 14px; margin: 2px; border-radius: 2px; }}
QTabWidget#Workspace QTabBar::close-button:hover {{ background: #C7DBF0; }}
""")

    def _action(self, key, text, slot, shortcut=None, icon_name=None, tip=None, checkable=False):
        act = QAction(text, self)
        if icon_name:
            act.setIcon(icon(icon_name))
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        act.setCheckable(checkable)
        status = tip or text.replace('&', '').replace('...', '')
        act.setStatusTip(status)
        act.setToolTip(f"{status} ({act.shortcut().toString()})" if shortcut else status)
        (act.toggled if checkable else act.triggered).connect(slot)
        self.actions[key] = act
        return act

    def _create_actions(self):
        self.actions = {}
        a = self._action
        a('new', "&New...", self.new_file, "Ctrl+N", 'new', "Create a new DBF file")
        a('open', "&Open...", self.open_file, "Ctrl+O", 'open', "Open one or more DBF files")
        a('save', "&Save", self.save_file, "Ctrl+S", 'save', "Save the active document")
        a('save_all', "Save A&ll", self.save_all, "Ctrl+Shift+S", 'save_all',
          "Save every document that has unsaved changes")
        a('save_as', "Save &As...", self.save_file_as, None, None, "Save the active document under a new name")
        a('reload', "Re&load from Disk", self.reload_active, None, 'refresh',
          "Re-read the active file from disk")
        a('close', "&Close", lambda: self.close_tab(self.tabs.currentIndex()), "Ctrl+W", None,
          "Close the active document")
        a('close_all', "Close A&ll", self.close_all, "Ctrl+Shift+W", None, "Close every document")
        a('reopen_closed', "Reopen Closed &Document", self.reopen_closed, "Ctrl+Shift+T", None,
          "Reopen the most recently closed document")
        a('backup', "&Back Up Now", self.backup_now, "Ctrl+B", 'save',
          "Save a verified copy of the saved file (DBF + memo) to the backup folder")
        a('restore', "&Restore from Backup...", self.restore_from_backup, None, 'refresh',
          "Replace the file with a verified backup (the current version is backed up first)")
        a('exit', "E&xit", self.close, "Ctrl+Q", 'exit', "Exit the application")
        a('undo', "&Undo", self.undo, "Ctrl+Z", 'undo', "Undo the last unsaved change in the active document")
        a('redo', "&Redo", self.redo, "Ctrl+Y", 'redo', "Redo the last undone change in the active document")
        self.actions['redo'].setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        a('add_row', "&Add Record", self.add_record, "Ctrl+Shift+N", 'add_row', "Append a new blank record")
        a('edit_row', "&Edit Record...", self.edit_record, "Ctrl+E", 'edit_row',
          "Edit the selected record in a form (memo fields too)")
        a('duplicate_row', "D&uplicate Record", self.duplicate_record, "Ctrl+D", 'duplicate_row',
          "Copy the selected record to a new record")
        a('delete_row', "&Delete Record(s)", self.delete_record, "Del", 'delete_row',
          "Mark the selected records as deleted")
        a('restore_row', "Restore Deleted Record(s)", self.undelete_record, None, None,
          "Remove the deleted mark from the selected records")
        a('discard', "Discard Unsaved Changes", self.discard_active, None, None,
          "Drop the active document's unsaved changes and reload it")
        a('add_column', "&Add Field...", self.add_field, None, 'add_column', "Add a field (with backup)")
        a('rename_column', "&Rename Field...", self.rename_field, None, 'rename_column', "Rename a field (with backup)")
        a('delete_column', "&Delete Field...", self.delete_field, None, 'delete_column',
          "Delete a field and its data (with backup)")
        a('info', "Database &Information", self.show_database_info, None, 'info',
          "File format, code page, fields and record counts")
        a('validate', "&Validate DBF", self.validate_dbf, None, 'info', "Check the file structure and every value")
        a('show_deleted', "Show &Deleted Records", self._toggle_show_deleted, None, 'show_deleted',
          "Show records marked deleted in the active document", checkable=True)
        a('refresh', "&Refresh", self.refresh, "F5", 'refresh',
          "Reload the active file from disk (asks first if there are unsaved changes)")
        a('search', "&Filter...", self.focus_search, "Ctrl+F", 'search', "Filter the active document")
        a('search_all', "Search &Workspace...", self.focus_workspace_search, "Ctrl+Shift+F", 'search',
          "Search the active document or all open documents")
        a('next_tab', "Next Document", lambda: self._cycle_tab(1), "Ctrl+Tab", None)
        a('prev_tab', "Previous Document", lambda: self._cycle_tab(-1), "Ctrl+Shift+Tab", None)
        a('import_csv', "Import &CSV...", self.import_csv, None, 'import', "Create a DBF from a CSV file")
        a('export_csv', "Export C&SV...", self.export_csv, None, 'export', "Export the active document to CSV")
        a('import_excel', "Import &Excel...", self.import_excel, None, 'import', "Create a DBF from an Excel file")
        a('export_excel', "Export E&xcel...", self.export_excel, None, 'export', "Export the active document to Excel")
        a('about', "&About", self.show_about, None, None)
        self.show_deleted_action = self.actions['show_deleted']
        for k in ('next_tab', 'prev_tab'):
            self.addAction(self.actions[k])

    def _create_menus(self):
        A = self.actions
        mb = self.menuBar()

        def fill(menu, keys):
            for k in keys:
                if k is None:
                    menu.addSeparator()
                elif isinstance(k, QMenu):
                    menu.addMenu(k)
                else:
                    menu.addAction(A[k])

        m = mb.addMenu("&File")
        fill(m, ['new', 'open'])
        self.recent_menu = m.addMenu("Recent &Files")
        fill(m, [None, 'save', 'save_all', 'save_as', None, 'reload', 'discard', None,
                 'close', 'close_all', 'reopen_closed', None, 'backup', 'restore', None, 'exit'])
        fill(mb.addMenu("&Edit"), ['undo', 'redo', None, 'search', 'search_all'])
        self.view_menu = mb.addMenu("&View")
        fill(self.view_menu, ['show_deleted', 'refresh', None, 'next_tab', 'prev_tab'])
        fill(mb.addMenu("&Records"), ['add_row', 'edit_row', 'duplicate_row', None, 'delete_row', 'restore_row'])
        fill(mb.addMenu("&Database"), ['add_column', 'rename_column', 'delete_column', None, 'info', 'validate'])
        fill(mb.addMenu("&Tools"), ['import_csv', 'export_csv', None, 'import_excel', 'export_excel'])
        fill(mb.addMenu("&Help"), ['about'])
        self._update_recent_menu()

    def _drop_button(self, text, icon_name, tip, keys):
        btn = QToolButton(self)
        btn.setText(text)
        btn.setIcon(icon(icon_name))
        btn.setToolTip(tip)
        btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(btn)
        for k in keys:
            menu.addAction(self.actions[k])
        btn.setMenu(menu)
        return btn

    def _create_toolbars(self):
        tb = self.addToolBar("Main Toolbar")
        tb.setObjectName("MainToolbar")
        tb.setMovable(False)
        tb.setIconSize(QSize(32, 32))
        tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        labels = {'new': "New", 'open': "Open", 'save': "Save", 'save_all': "Save All",
                  'undo': "Undo", 'redo': "Redo",
                  'search_all': "Search", 'info': "Table Info", 'add_row': "Add Row",
                  'edit_row': "Edit Row", 'duplicate_row': "Duplicate", 'delete_row': "Delete Row",
                  'add_column': "Add Field", 'rename_column': "Rename Field",
                  'delete_column': "Delete Field", 'refresh': "Refresh", 'show_deleted': "Deleted",
                  'exit': "Exit"}
        groups = [['new', 'open', 'save', 'save_all'], ['undo', 'redo'], ['search_all', 'info'],
                  ['add_row', 'edit_row', 'duplicate_row', 'delete_row'],
                  ['add_column', 'rename_column', 'delete_column'], ['refresh', 'show_deleted'],
                  ['IMPORT', 'EXPORT'], ['exit']]
        for i, group in enumerate(groups):
            if i:
                tb.addSeparator()
            for key in group:
                if key == 'IMPORT':
                    tb.addWidget(self._drop_button("Import", 'import', "Import CSV or Excel into a new DBF",
                                                   ['import_csv', 'import_excel']))
                elif key == 'EXPORT':
                    tb.addWidget(self._drop_button("Export", 'export', "Export the active document",
                                                   ['export_csv', 'export_excel']))
                else:
                    self.actions[key].setIconText(labels[key])
                    tb.addAction(self.actions[key])
        more = asset_path("icons", "more.svg").as_posix()
        tb.setStyleSheet(TOOLBAR_STYLE + f"""
QToolBar#MainToolbar QToolButton#qt_toolbar_ext_button {{
    qproperty-icon: url("{more}"); min-width: 20px; padding: 2px; }}
""")
        self.toolbar = tb

    def _create_docks(self):
        # ---- open documents
        self.doc_list = QListWidget()
        self.doc_list.itemClicked.connect(self._activate_from_list)
        self.doc_list.itemActivated.connect(self._activate_from_list)
        self.doc_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.doc_list.customContextMenuRequested.connect(self._doc_list_menu)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        row = QHBoxLayout()
        b_open = QPushButton(icon('open'), "Open...")
        b_open.clicked.connect(self.open_file)
        b_close = QPushButton("Close")
        b_close.clicked.connect(lambda: self.close_tab(self.tabs.currentIndex()))
        row.addWidget(b_open)
        row.addWidget(b_close)
        lay.addLayout(row)
        lay.addWidget(self.doc_list, 1)
        self.docs_dock = QDockWidget("Open Documents", self)
        self.docs_dock.setObjectName("DocumentsDock")
        self.docs_dock.setWidget(w)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.docs_dock)

        # ---- workspace search
        self.search_panel = WorkspaceSearchPanel(self._sessions_for_scope)
        self.search_panel.result_activated.connect(self.go_to_hit)
        self.search_dock = QDockWidget("Workspace Search", self)
        self.search_dock.setObjectName("SearchDock")
        self.search_dock.setWidget(self.search_panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.search_dock)
        self.search_dock.hide()

        self.view_menu.addSeparator()
        self.view_menu.addAction(self.docs_dock.toggleViewAction())
        self.view_menu.addAction(self.search_dock.toggleViewAction())

    def _create_status_bar(self):
        sb = self.statusBar()
        self.status_label = QLabel("Ready")
        sb.addWidget(self.status_label, 1)
        self.status_parts = {}
        for key in ('file', 'records', 'selected', 'encoding', 'modified'):
            lab = QLabel()
            lab.setContentsMargins(8, 0, 8, 0)
            sb.addPermanentWidget(lab)
            self.status_parts[key] = lab
        self.info_label = self.status_parts['selected']   # kept for compatibility

    # ============================================================ sessions

    def sessions(self) -> List[DBFDocumentSession]:
        return [self.tabs.widget(i).session for i in range(self.tabs.count())]

    def view_for(self, session) -> Optional[DocumentView]:
        for i in range(self.tabs.count()):
            if self.tabs.widget(i).session is session:
                return self.tabs.widget(i)
        return None

    def index_of(self, session) -> int:
        for i in range(self.tabs.count()):
            if self.tabs.widget(i).session is session:
                return i
        return -1

    def find_session(self, path=None, document_id=None) -> Optional[DBFDocumentSession]:
        for s in self.sessions():
            if document_id is not None and s.document_id == document_id:
                return s
            if path is not None and s.is_same_file(path):
                return s
        return None

    @property
    def active_view(self) -> Optional[DocumentView]:
        return self.tabs.currentWidget()

    @property
    def active_session(self) -> Optional[DBFDocumentSession]:
        v = self.active_view
        return v.session if v is not None else None

    # ---- compatibility accessors (always the ACTIVE document)
    @property
    def dbf_engine(self):
        s = self.active_session
        return s.engine if s else None

    @property
    def table_model(self):
        s = self.active_session
        return s.table_model if s else None

    @property
    def proxy_model(self):
        s = self.active_session
        return s.proxy_model if s else None

    @property
    def table_view(self):
        v = self.active_view
        return v.table_view if v else None

    @property
    def current_file(self):
        s = self.active_session
        return s.file_path if s else None

    @property
    def search_input(self):
        return self.active_view.search_input

    @property
    def search_field(self):
        return self.active_view.search_field

    @property
    def exact_check(self):
        return self.active_view.exact_check

    @property
    def migration_engine(self):
        s = self.active_session
        return MigrationEngine(s.engine, self.backup_manager) if s else None

    # ============================================================ helpers

    def _require_db(self) -> bool:
        if self.active_session is None:
            QMessageBox.warning(self, "No document", "Open or create a DBF file first.")
            return False
        return True

    def _error(self, title, msg):
        self.last_error = msg
        logger.warning(f"User-facing error: {title}")   # message may contain data: not logged
        QMessageBox.warning(self, title, msg)

    def selected_recnos(self):
        return self.active_view.selected_recnos() if self.active_view else []

    def current_recno(self):
        return self.active_view.current_recno() if self.active_view else None

    def _select_recno(self, recno, field=None):
        if self.active_view:
            self.active_view.select_recno(recno, field)

    def _tab_title(self, session) -> str:
        name = session.display_name
        same = [s for s in self.sessions() if s is not session and s.display_name.lower() == name.lower()]
        if same and session.file_path is not None:
            name = f"{name} — {session.file_path.parent.name}"
        if session.read_only:
            name += " [read-only]"
        return name + (" *" if session.is_modified else "")

    def _refresh_tabs(self):
        for i in range(self.tabs.count()):
            s = self.tabs.widget(i).session
            self.tabs.setTabText(i, self._tab_title(s))
            tip = str(s.file_path)
            if s.read_only:
                tip += "\nRead-only: " + s.read_only_reason
            if s.is_modified:
                tip += f"\n{len(s.ops)} unsaved change(s)"
            self.tabs.setTabToolTip(i, tip)
        self._refresh_doc_list()

    def _refresh_doc_list(self):
        self.doc_list.blockSignals(True)
        self.doc_list.clear()
        current = self.active_session
        for s in self.sessions():
            text = s.display_name + (" *" if s.is_modified else "") + ("  [read-only]" if s.read_only else "")
            it = QListWidgetItem(icon('info'), text)
            it.setData(Qt.UserRole, s.document_id)
            it.setToolTip(f"{s.file_path}\nDBF ({s.engine.inspection.version if s.engine and s.engine.inspection else ''}),"
                          f" {s.record_count} records, code page {s.encoding}")
            self.doc_list.addItem(it)
            if s is current:
                it.setSelected(True)
                self.doc_list.setCurrentItem(it)
        self.doc_list.blockSignals(False)

    def _update_empty_state(self):
        has = self.tabs.count() > 0
        self.stack.setCurrentWidget(self.tabs if has else self.empty_state)
        if not has:
            self.empty_state.set_recent(self.file_manager.get_recent_files()[:8])

    def _update_action_states(self):
        s = self.active_session
        opened = s is not None
        writable = opened and not s.read_only
        for k in self.WRITE_ACTIONS:
            self.actions[k].setEnabled(writable or (k == 'edit_row' and opened))
        for k in ('save_as', 'backup', 'validate', 'export_csv', 'export_excel', 'info', 'refresh',
                  'reload', 'close', 'close_all', 'search', 'show_deleted'):
            self.actions[k].setEnabled(opened)
        self.actions['save'].setEnabled(opened and s.is_modified)
        can_undo, can_redo = opened and s.can_undo, opened and s.can_redo
        self.actions['undo'].setEnabled(can_undo)
        self.actions['redo'].setEnabled(can_redo)
        self.actions['undo'].setText(f"&Undo {s.undo_label}" if can_undo else "&Undo")
        self.actions['redo'].setText(f"&Redo {s.redo_label}" if can_redo else "&Redo")
        self.actions['undo'].setToolTip((f"Undo {s.undo_label}" if can_undo else "Nothing to undo") + " (Ctrl+Z)")
        self.actions['redo'].setToolTip((f"Redo {s.redo_label}" if can_redo else "Nothing to redo") + " (Ctrl+Y)")
        self.actions['discard'].setEnabled(opened and s.is_modified)
        self.actions['save_all'].setEnabled(any(x.is_modified for x in self.sessions()))
        self.actions['reopen_closed'].setEnabled(bool(self.closed_history))
        self.actions['search_all'].setEnabled(opened)
        if opened:
            self.show_deleted_action.blockSignals(True)
            self.show_deleted_action.setChecked(s.proxy_model.show_deleted)
            self.show_deleted_action.blockSignals(False)
        title = "PatronHubDevs DBF Editor"
        if opened:
            title = f"{self._tab_title(s)} - {title}"
        self.setWindowTitle(title)

    def _update_status(self):
        s, v = self.active_session, self.active_view
        p = self.status_parts
        if s is None:
            for lab in p.values():
                lab.setText("")
            return
        recno = v.current_recno()
        p['file'].setText(s.display_name)
        p['file'].setToolTip(str(s.file_path))
        shown = s.proxy_model.rowCount()
        p['records'].setText(f"Records: {s.record_count}" + (f" (showing {shown})" if shown != s.record_count else ""))
        if v.table_view.sorted_by_record:
            order = "No. 1 → N" if v.table_view.record_sort_order == Qt.AscendingOrder else "No. N → 1"
        else:
            col = s.proxy_model.sortColumn()
            order = f"by {s.table_model.field_names[col]}" if 0 <= col < len(s.table_model.field_names) else ""
        cur = v.table_view.currentIndex()
        where = (f"Row {cur.row() + 1} (record #{recno + 1})" if recno is not None and cur.isValid()
                 else f"Record #{recno + 1}" if recno is not None else "No selection")
        p['selected'].setText(where + f" | Sorted {order}")
        p['encoding'].setText(s.encoding)
        p['modified'].setText("Read-only" if s.read_only else
                              (f"Modified ({len(s.ops)})" if s.is_modified else "Saved"))

    def _on_session_changed(self):
        self._refresh_tabs()
        self._update_action_states()
        self._update_status()

    # ============================================================ opening

    def open_file(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Open DBF Files", "",
                                                "DBF Files (*.dbf *.DBF);;All Files (*)")
        if paths:
            self.open_paths(paths)

    def open_paths(self, paths) -> List[tuple]:
        """Open several files; one failure never stops the others. Returns
        [(path, status, message)] with status opened|already_open|failed."""
        report = []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for p in paths:
                ok, status, msg = self.open_document(p)
                report.append((str(p), status, msg))
        finally:
            QApplication.restoreOverrideCursor()
        self.last_open_report = report
        failed = [r for r in report if r[1] == 'failed']
        notes = [r for r in report if r[1] == 'opened' and r[2]]
        if failed or notes:
            lines = []
            opened = [Path(r[0]).name for r in report if r[1] in ('opened', 'already_open')]
            if len(report) > 1 and opened:
                lines.append("Opened: " + ", ".join(opened))
            for path, status, msg in failed:
                lines.append(f"\n✗ {Path(path).name} was not opened:\n{msg}")
            for path, status, msg in notes:
                lines.append(f"\nNotes about {Path(path).name}:\n{msg}")
            box = QMessageBox.warning if failed else QMessageBox.information
            box(self, "Open files", "\n".join(lines).strip())
        if len(report) > 1:
            self.status_label.setText(f"Opened {len([r for r in report if r[1] != 'failed'])} of {len(report)} file(s)")
        return report

    def open_document(self, path, activate=True):
        """Open one file in a new tab (or activate its existing tab).
        Returns (ok, status, message)."""
        existing = self.find_session(path=path)
        if existing is not None:
            if activate:
                self.tabs.setCurrentIndex(self.index_of(existing))
            return True, 'already_open', ''
        session = DBFDocumentSession(self.backup_manager, self)
        if not session.open(path):
            return False, 'failed', session.last_error
        view = DocumentView(session)
        session.modified_changed.connect(lambda _m: self._on_session_changed())
        session.state_changed.connect(self._on_session_changed)
        session.table_model.write_failed.connect(self.on_write_failed)
        session.table_model.write_succeeded.connect(self.on_write_succeeded)
        view.status_changed.connect(self._update_status)
        view.table_view.memo_edit_requested.connect(
            lambda row, v=view: self._open_editor(v.session, v.session.proxy_model.recno_for_proxy_row(row)))
        index = self.tabs.addTab(view, icon('info'), session.display_name)
        self._refresh_tabs()
        if activate:
            self.tabs.setCurrentIndex(index)
        self._update_empty_state()
        self.file_manager.save_recent_file(str(session.file_path))
        self._update_recent_menu()
        if str(path) in self.closed_history:
            self.closed_history.remove(str(path))
        notes = []
        if session.read_only:
            notes.append(session.read_only_reason + " It was opened read-only.")
        notes += session.open_warnings
        leftovers = find_leftovers(session.file_path.parent)
        if leftovers:
            notes.append("This folder contains work folder(s) left by an interrupted operation "
                         f"({', '.join(p.name for p in leftovers)}). The table itself is complete; "
                         "a previous version, if needed, is in the 'previous' subfolder.")
        if session.engine.unreadable_count:
            notes.append(f"{session.engine.unreadable_count} value(s) are not valid for their field type "
                         f"(e.g. letters in a numeric field). They are shown in red and left unchanged "
                         f"unless you type a new value.")
        self._on_session_changed()
        return True, 'opened', "\n".join(notes)

    def _open_database(self, file_path) -> bool:
        """Single-file open used by Open Recent, imports and command line."""
        report = self.open_paths([file_path])
        return bool(report) and report[0][1] != 'failed'

    def new_file(self):
        file_path, _ = QFileDialog.getSaveFileName(self, "New DBF File", "", "DBF Files (*.dbf)")
        if not file_path:
            return
        if not file_path.lower().endswith('.dbf'):
            file_path += '.dbf'
        if self.find_session(path=file_path) is not None:
            self._error("New DBF", "That file is open in this window. Close it first.")
            return
        engine = DBFEngine()
        if not engine.create(file_path, [DBFField("ID", "N", 10, 0), DBFField("NAME", "C", 50)]):
            self._error("Error", f"Failed to create database:\n{engine.last_error}")
            return
        engine.close()
        self._open_database(file_path)

    # ---- drag and drop
    def dragEnterEvent(self, event):
        if any(u.isLocalFile() and u.toLocalFile().lower().endswith('.dbf') for u in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls()
                 if u.isLocalFile() and u.toLocalFile().lower().endswith('.dbf')]
        if paths:
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.open_paths(paths))

    # ============================================================ tabs

    def _on_tab_changed(self, _index):
        self._refresh_doc_list()
        self._update_action_states()
        self._update_status()
        s = self.active_session
        if s is not None:
            ref = weakref.ref(s)          # a pending check must not keep a closed document alive
            QTimer.singleShot(0, lambda: self.check_external_change(ref()))

    def _cycle_tab(self, step):
        n = self.tabs.count()
        if n:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % n)

    def _activate_from_list(self, item):
        s = self.find_session(document_id=item.data(Qt.UserRole))
        if s is not None:
            self.tabs.setCurrentIndex(self.index_of(s))

    def _doc_list_menu(self, pos):
        item = self.doc_list.itemAt(pos)
        if item is None:
            return
        s = self.find_session(document_id=item.data(Qt.UserRole))
        menu = QMenu(self)
        menu.addAction("Activate", lambda: self.tabs.setCurrentIndex(self.index_of(s)))
        menu.addAction("Reload from Disk", lambda: (self.tabs.setCurrentIndex(self.index_of(s)), self.reload_active()))
        menu.addAction("Close", lambda: self.close_tab(self.index_of(s)))
        menu.exec(self.doc_list.mapToGlobal(pos))

    def _tab_context_menu(self, pos):
        index = self.tabs.tabBar().tabAt(pos)
        if index < 0:
            return
        s = self.tabs.widget(index).session
        menu = QMenu(self)
        menu.addAction("Save", lambda: self._save_sessions([s])).setEnabled(s.is_modified)
        menu.addSeparator()
        menu.addAction("Close", lambda: self.close_tab(index))
        menu.addAction("Close Others", lambda: self.close_others(index)).setEnabled(self.tabs.count() > 1)
        menu.addAction("Close Tabs to the Right",
                       lambda: self.close_to_right(index)).setEnabled(index < self.tabs.count() - 1)
        menu.addAction("Close All", self.close_all)
        menu.addSeparator()
        menu.addAction("Copy Full Path", lambda: QApplication.clipboard().setText(str(s.file_path)))
        menu.addAction(self.actions['reopen_closed'])
        menu.exec(self.tabs.tabBar().mapToGlobal(pos))

    # ============================================================ closing

    def _commit_all_edits(self, sessions=None):
        for s in sessions or self.sessions():
            v = self.view_for(s)
            if v is not None:
                v.commit_pending_edit()

    def confirm_discard_or_save(self, sessions) -> bool:
        """Ask what to do with unsaved changes of `sessions`. Returns True if it
        is OK to proceed (all saved, or the user chose to discard), False to cancel.
        Documents whose save fails are never treated as OK."""
        self._commit_all_edits(sessions)
        dirty = [s for s in sessions if s.is_modified]
        if not dirty:
            return True
        if len(dirty) == 1:
            s = dirty[0]
            text = (f"{s.display_name} has {len(s.ops)} unsaved change(s).\n\n"
                    f"{s.file_path}\n\nSave the changes before closing?")
        else:
            lines = "\n".join(f"  • {s.display_name} ({len(s.ops)} change(s)) — {s.file_path.parent}" for s in dirty)
            text = f"{len(dirty)} documents have unsaved changes:\n\n{lines}\n\nSave all of them before closing?"
        box = QMessageBox(QMessageBox.Warning, "Unsaved changes", text,
                          QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, self)
        if len(dirty) > 1:
            box.button(QMessageBox.Save).setText("Save All")
            box.button(QMessageBox.Discard).setText("Discard All")
        box.setDefaultButton(QMessageBox.Save)
        choice = box.exec()
        if choice == QMessageBox.Cancel:
            return False
        if choice == QMessageBox.Discard:
            return True
        return self._save_sessions(dirty)

    def _close_session(self, s):
        index = self.index_of(s)
        view = self.tabs.widget(index)
        self.tabs.removeTab(index)
        path = str(s.file_path) if s.file_path else None
        s.close()
        view.deleteLater()
        s.deleteLater()
        if path:
            if path in self.closed_history:
                self.closed_history.remove(path)
            self.closed_history.append(path)
            del self.closed_history[:-MAX_CLOSED_HISTORY]
        self._update_empty_state()
        self._on_session_changed()

    def close_tab(self, index) -> bool:
        if not 0 <= index < self.tabs.count():
            return False
        s = self.tabs.widget(index).session
        if not self.confirm_discard_or_save([s]):
            return False
        self._close_session(s)
        return True

    def _close_many(self, sessions) -> bool:
        if not sessions:
            return True
        if not self.confirm_discard_or_save(sessions):
            return False
        for s in sessions:
            self._close_session(s)
        return True

    def close_others(self, index) -> bool:
        keep = self.tabs.widget(index).session
        return self._close_many([s for s in self.sessions() if s is not keep])

    def close_to_right(self, index) -> bool:
        return self._close_many(self.sessions()[index + 1:])

    def close_all(self) -> bool:
        return self._close_many(self.sessions())

    def close_file(self):
        return self.close_tab(self.tabs.currentIndex())

    def reopen_closed(self):
        while self.closed_history:
            path = self.closed_history.pop()
            if os.path.exists(path):
                self._open_database(path)
                return
        self._update_action_states()

    def closeEvent(self, event):
        if not self.confirm_discard_or_save(self.sessions()):
            event.ignore()
            return
        for s in list(self.sessions()):
            self._close_session(s)
        super().closeEvent(event)

    # ============================================================ saving

    def _save_sessions(self, sessions) -> bool:
        """Save each session independently; report per document. True only if
        every one was saved."""
        self._commit_all_edits(sessions)
        results = []
        for s in sessions:
            if not s.is_modified:
                continue
            r = s.save()
            if r.status == 'external_change':
                r = self._resolve_external_on_save(s, r)
            results.append((s, r))
        self._on_session_changed()
        failed = [(s, r) for s, r in results if not r.ok]
        if failed:
            ok_names = [s.display_name for s, r in results if r.ok]
            text = ""
            if ok_names:
                text += "Saved: " + ", ".join(ok_names) + "\n\n"
            text += "NOT saved (changes are kept, document stays open):\n" + \
                "\n".join(f"  • {s.display_name}: {r.message}" for s, r in failed)
            self._error("Save" if len(results) == 1 else "Save All", text)
            return False
        if results:
            self.status_label.setText("Saved: " + ", ".join(s.display_name for s, _ in results))
        return True

    def _resolve_external_on_save(self, s, result):
        box = QMessageBox(QMessageBox.Warning, "File changed on disk",
                          f"{result.message}\n\nYour {len(s.ops)} unsaved change(s) are kept.\n\n"
                          f"• Save As... saves your version as a new file (both versions kept).\n"
                          f"• Overwrite with My Version replaces the file with what you loaded plus "
                          f"your changes; the other program's version is backed up first.\n"
                          f"• Cancel saves nothing.",
                          QMessageBox.Cancel, self)
        save_as = box.addButton("Save As...", QMessageBox.AcceptRole)
        overwrite = box.addButton("Overwrite with My Version", QMessageBox.DestructiveRole)
        box.setDefaultButton(save_as)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_as:
            target, _ = QFileDialog.getSaveFileName(self, f"Save {s.display_name} As", "", "DBF Files (*.dbf)")
            if target:
                return s.save_as(target)
        elif clicked is overwrite:
            return s.save(overwrite_external_changes=True)
        return result

    def save_file(self) -> bool:
        if not self._require_db():
            return False
        s = self.active_session
        if not s.is_modified:
            self.status_label.setText(f"{s.display_name}: no unsaved changes")
            return True
        return self._save_sessions([s])

    def save_all(self) -> bool:
        return self._save_sessions([s for s in self.sessions() if s.is_modified])

    def save_file_as(self):
        if not self._require_db():
            return
        file_path, _ = QFileDialog.getSaveFileName(self, "Save DBF File As", "", "DBF Files (*.dbf)")
        if not file_path:
            return
        ok, msg = self.save_copy_as(Path(file_path))
        if not ok:
            self._error("Save As failed", msg)

    def save_copy_as(self, target: Path):
        """Write the active document (with its unsaved changes) to `target`; the
        tab then refers to `target`. The original file is left as it is on disk."""
        s = self.active_session
        self._commit_all_edits([s])
        target = Path(target)
        other = self.find_session(path=target) if target.exists() else None
        if other is not None and other is not s:
            return False, f"{target.name} is open in another tab. Close it first."
        r = s.save_as(target)
        self._on_session_changed()
        return r.ok, r.message

    # ============================================================ external changes

    def _on_app_state(self, state):
        if state == Qt.ApplicationActive and self.active_session is not None:
            QTimer.singleShot(0, lambda: self.check_external_change(self.active_session))

    def check_external_change(self, s) -> Optional[str]:
        """If `s` changed on disk, tell the user once per change. Returns the
        action taken: None, 'reloaded', 'kept'."""
        if s is None or s.closed or s.is_saving or not s.changed_on_disk():
            return None
        from app.document_session import fingerprint
        try:
            fp = fingerprint(s.file_path)
        except OSError:
            fp = 'missing'
        if getattr(s, '_notified_fp', None) == fp:
            return None
        s._notified_fp = fp
        if s.file_missing():
            QMessageBox.warning(self, "File missing",
                                f"{s.file_path} no longer exists on disk.\n\nYour data is still in this tab; "
                                f"use Save As to keep it.")
            return 'kept'
        if not s.is_modified:
            if QMessageBox.question(self, "File changed on disk",
                                    f"{s.display_name} was changed by another program.\n\nReload it now?",
                                    QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
                s.reload()
                return 'reloaded'
            return 'kept'
        QMessageBox.warning(self, "File changed on disk",
                            f"{s.display_name} was changed by another program, and this tab has "
                            f"{len(s.ops)} unsaved change(s).\n\nYour changes are kept. Saving will ask "
                            f"before anything is overwritten; Save As keeps both versions.")
        return 'kept'

    def reload_active(self):
        s = self.active_session
        if s is None:
            return
        if s.is_modified:
            if QMessageBox.question(self, "Reload from disk",
                                    f"Discard {len(s.ops)} unsaved change(s) in {s.display_name} and "
                                    f"reload the file from disk?", QMessageBox.Yes | QMessageBox.No
                                    ) != QMessageBox.Yes:
                return
            s.discard_changes()
        elif not s.reload():
            self._error("Reload failed", s.last_error)
        self.status_label.setText(f"Reloaded {s.display_name} from disk")

    def refresh(self):
        self.reload_active()

    def discard_active(self):
        s = self.active_session
        if s is None or not s.is_modified:
            return
        if QMessageBox.question(self, "Discard changes",
                                f"Discard {len(s.ops)} unsaved change(s) in {s.display_name}?",
                                QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            s.discard_changes()

    # ============================================================ editing

    def undo(self):
        self._undo_redo('undo')

    def redo(self):
        self._undo_redo('redo')

    def _undo_redo(self, which):
        s, v = self.active_session, self.active_view
        if s is None:
            return
        v.commit_pending_edit()                 # an open cell edit becomes the latest step first
        ok, msg, recno = getattr(s, which)()
        if ok:
            if recno is not None:
                v.select_recno(recno, reveal=False)
            self.status_label.setText(msg + " (not saved yet)" if s.is_modified else msg)
        else:
            self.status_label.setText(msg)
            if which == 'redo' and s.redo_stack:  # refused (e.g. file changed on disk)
                self._error("Redo", msg)
        self._on_session_changed()

    def on_write_succeeded(self, recno, field_name):
        self.writes_this_session += 1
        self.status_label.setText(f"Record {recno + 1}, {field_name}: changed (not saved yet)")

    def on_write_failed(self, message):
        self._error("Value not accepted", message)
        self.status_label.setText("Last edit rejected - nothing changed")

    def add_record(self):
        if not self._require_db():
            return
        s = self.active_session
        ok, msg, recno = s.append_record({})
        if not ok:
            self._error("Add Record", msg)
            return
        self.active_view.select_recno(recno)
        self.status_label.setText(msg)

    def edit_record(self):
        if not self._require_db():
            return
        recno = self.current_recno()
        if recno is None:
            QMessageBox.information(self, "Edit Record", "Select a record first.")
            return
        self._open_editor(self.active_session, recno)

    def _open_editor(self, session, recno):
        dlg = RecordEditorDialog(session, recno, self)
        if dlg.exec() == QDialog.Accepted:
            self.status_label.setText(f"Record {recno + 1} changed (not saved yet)")

    def delete_record(self):
        if not self._require_db():
            return
        s = self.active_session
        recnos = [r for r in self.selected_recnos() if not s.table_model.deleted[r]]
        if not recnos:
            QMessageBox.information(self, "Delete", "Select one or more (non-deleted) records.")
            return
        if QMessageBox.question(self, "Confirm Delete",
                                f"Mark {len(recnos)} record(s) in {s.display_name} as deleted?\n\n"
                                "Takes effect when you save. Deleted records can be restored "
                                "(View › Show Deleted Records, then Records › Restore).",
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        ok, msg = s.delete_records(recnos)
        (self.status_label.setText if ok else lambda m: self._error("Delete", m))(msg)

    def undelete_record(self):
        if not self._require_db():
            return
        s = self.active_session
        recnos = [r for r in self.selected_recnos() if s.table_model.deleted[r]]
        if not recnos:
            QMessageBox.information(self, "Restore", "Select deleted records (View › Show Deleted Records).")
            return
        ok, msg = s.undelete_records(recnos)
        (self.status_label.setText if ok else lambda m: self._error("Restore", m))(msg)

    def duplicate_record(self):
        if not self._require_db():
            return
        recno = self.current_recno()
        if recno is None:
            QMessageBox.information(self, "Duplicate", "Select a record first.")
            return
        ok, msg, new = self.active_session.duplicate_record(recno)
        if not ok:
            self._error("Duplicate failed", msg)
            return
        self.active_view.select_recno(new)
        self.status_label.setText(msg)

    def _toggle_show_deleted(self, checked):
        s = self.active_session
        if s is not None:
            s.proxy_model.set_show_deleted(checked)
            self._update_status()

    # ============================================================ search

    def focus_search(self):
        v = self.active_view
        if v is not None:
            v.search_input.setFocus()
            v.search_input.selectAll()

    def search_records(self):
        if self.active_view is not None:
            self.active_view.search_records()
            self._update_status()

    def clear_search(self):
        if self.active_view is not None:
            self.active_view.clear_search()
            self._update_status()

    def focus_workspace_search(self):
        self.search_dock.show()
        self.search_dock.raise_()
        self.search_panel.input.setFocus()
        self.search_panel.input.selectAll()

    def _sessions_for_scope(self, scope):
        if scope == WorkspaceSearchPanel.SCOPE_ALL:
            return self.sessions()
        return [self.active_session] if self.active_session else []

    def go_to_hit(self, hit) -> str:
        s = self.find_session(document_id=hit.document_id)
        if s is None:
            self.status_label.setText(f"{hit.file_name} is no longer open")
            return "closed"
        self.tabs.setCurrentIndex(self.index_of(s))
        note = self.view_for(s).select_recno(hit.recno, hit.field)
        self._update_action_states()          # e.g. 'Show Deleted' may have been switched on
        self.status_label.setText(f"{hit.file_name}: record {hit.recno + 1}, {hit.field}"
                                  + (f" — {note}" if note else ""))
        return note

    # ============================================================ structure

    def _run_migration(self, func, *args):
        """func: a MigrationEngine method name (or a bound method, whose name is
        used). The MigrationEngine is created only after any pending changes are
        saved, because saving reopens the document with a new engine."""
        name = func if isinstance(func, str) else func.__name__
        s = self.active_session
        if s.is_modified:
            if QMessageBox.question(self, "Save first",
                                    f"{s.display_name} has unsaved changes. They must be saved before the "
                                    f"structure can change. Save now?",
                                    QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
                return False
            if not self._save_sessions([s]):
                return False
        if s.read_only:
            self._error("Structure not changed", "The file is open read-only.")
            return False
        eng = s.engine
        eng.close()
        if not eng.open(str(s.file_path)):            # read-write for the migration
            s.reload()
            self._error("Structure not changed", eng.last_error)
            return False
        try:
            ok, msg = getattr(MigrationEngine(eng, self.backup_manager), name)(*args)
        finally:
            eng.close()
            s.reload()
        if ok:
            self.status_label.setText(msg)
            QMessageBox.information(self, "Structure changed", msg)
        else:
            self._error("Structure not changed", msg)
        return ok

    def add_field(self):
        if not self._require_db():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Add Field")
        layout = QFormLayout(dialog)
        name_edit = QLineEdit()
        name_edit.setMaxLength(10)
        layout.addRow("Field name:", name_edit)
        type_combo = QComboBox()
        type_combo.addItems(['C', 'N', 'D', 'L', 'M'])
        layout.addRow("Field type:", type_combo)
        width_spin = QSpinBox(); width_spin.setRange(1, 254); width_spin.setValue(10)
        layout.addRow("Width:", width_spin)
        decimals_spin = QSpinBox(); decimals_spin.setRange(0, 15)
        layout.addRow("Decimals:", decimals_spin)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        name = name_edit.text().strip().upper()
        if not name or not name[0].isalpha() or not all(c.isalnum() or c == '_' for c in name) or not name.isascii():
            self._error("Add Field", "Field name must start with a letter and contain only letters, digits and _ (max 10).")
            return
        t = type_combo.currentText()
        width = {'D': 8, 'L': 1, 'M': 10}.get(t, width_spin.value())
        decimals = decimals_spin.value() if t == 'N' else 0
        if t == 'N' and (width > 20 or decimals >= width):
            self._error("Add Field", "Numeric width must be at most 20 and greater than decimals.")
            return
        self._run_migration('add_field', DBFField(name, t, width, decimals))

    def rename_field(self):
        if not self._require_db():
            return
        names = self.table_model.field_names
        old, ok = QInputDialog.getItem(self, "Rename Field", "Field:", names, 0, False)
        if not ok:
            return
        new, ok = QInputDialog.getText(self, "Rename Field", f"New name for {old}:")
        new = new.strip().upper()
        if not ok or not new:
            return
        if len(new) > 10 or not new[0].isalpha() or not all(c.isalnum() or c == '_' for c in new):
            self._error("Rename Field", "Invalid field name.")
            return
        self._run_migration('rename_field', old, new)

    def delete_field(self):
        if not self._require_db():
            return
        names = self.table_model.field_names
        name, ok = QInputDialog.getItem(self, "Delete Field", "Field:", names, 0, False)
        if not ok:
            return
        if QMessageBox.question(self, "Confirm Delete Field",
                                f"Delete field '{name}' and all its data from {self.active_session.display_name}?\n"
                                f"A backup is made first.", QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            self._run_migration('delete_field', name)

    # ============================================================ backup / restore / validate

    def backup_now(self):
        if not self._require_db():
            return
        s = self.active_session
        set_dir = self.backup_manager.create_backup(s.file_path, "manual")
        if set_dir is None:
            self._error("Backup failed", self.backup_manager.last_error)
            return
        ok, msg = self.backup_manager.verify_backup(set_dir)
        if not ok:
            self._error("Backup failed", msg)
            return
        extra = (f"\n\nNote: the backup contains the file as saved on disk; "
                 f"{len(s.ops)} unsaved change(s) are not included.") if s.is_modified else ""
        self.status_label.setText(f"Backup saved and verified: {set_dir.name}")
        QMessageBox.information(self, "Backup", f"Verified backup saved:\n{set_dir.parent.name}/{set_dir.name}{extra}")

    def restore_from_backup(self):
        if not self._require_db():
            return
        s = self.active_session
        backups = self.backup_manager.list_backups(s.file_path)
        if not backups:
            QMessageBox.information(self, "Restore", "There are no backups of this file yet.")
            return
        labels = [b.label for b in backups]
        label, ok = QInputDialog.getItem(self, "Restore from Backup",
                                         f"Backups of {s.display_name} (newest first):", labels, 0, False)
        if not ok:
            return
        chosen = backups[labels.index(label)]
        extra = f"\n\nThis tab's {len(s.ops)} unsaved change(s) will be discarded." if s.is_modified else ""
        if QMessageBox.question(self, "Confirm Restore",
                                f"Replace {s.display_name} with the backup from {chosen.label}?\n\n"
                                f"The current version is backed up first, so this can be undone.{extra}",
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.restore_backup_set(chosen.path)

    def restore_backup_set(self, set_dir):
        s = self.active_session
        self._commit_all_edits([s])
        s.ops.clear()
        if s.engine is not None:
            s.engine.close()
        ok, msg = self.backup_manager.restore_backup(set_dir, s.file_path)
        s.reload()
        s.modified_changed.emit(False)
        if ok:
            QMessageBox.information(self, "Restore", msg)
        else:
            self._error("Restore failed", msg)
        return ok

    def validate_dbf(self):
        if not self._require_db():
            return
        s = self.active_session
        ok, problems = IntegrityValidator(s.engine).validate_database()
        info = s.engine.inspection
        summary = (f"{s.display_name}: {info.version}, {info.record_count} records, "
                   f"{len(info.fields)} fields, code page {s.encoding}\n(checks the file as saved on disk)")
        if ok:
            QMessageBox.information(self, "Validate DBF", summary + "\n\nNo problems found.")
        else:
            QMessageBox.warning(self, "Validate DBF", summary + "\n\n" + "\n".join(problems))

    # ============================================================ import / export

    def _ask_import_target(self, source_path):
        suggested = str(Path(source_path).with_suffix('.dbf'))
        out, _ = QFileDialog.getSaveFileName(self, "Save imported data as DBF", suggested, "DBF Files (*.dbf)")
        if out and not out.lower().endswith('.dbf'):
            out += '.dbf'
        return out

    def _finish_import(self, plan, codepage, out):
        if self.find_session(path=out) is not None and Path(out).exists():
            self._error("Import", "That file is open in this window. Choose a different file or close it first.")
            return
        result = write_plan(plan, out, codepage)
        if not result.ok:
            detail = "\n".join(result.errors[:25])
            self._error("Import failed", result.message + ("\n\n" + detail if detail else ""))
            return
        if self._open_database(out):
            notes = ("\n\nField names changed:\n" + "\n".join(plan.warnings[:20])) if plan.warnings else ""
            QMessageBox.information(self, "Import complete", result.message + notes)

    def import_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import CSV", "", "CSV Files (*.csv *.txt);;All Files (*)")
        if not path:
            return
        dlg = ImportDialog("Import CSV", lambda enc, cp: CSVService.plan_import(path, enc, codepage=cp), True, self)
        if dlg.exec() != QDialog.Accepted:
            return
        out = self._ask_import_target(path)
        if out:
            self._finish_import(dlg.plan, dlg.selected_codepage(), out)

    def import_excel(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Excel", "", "Excel Files (*.xlsx);;All Files (*)")
        if not path:
            return
        dlg = ImportDialog("Import Excel", lambda enc, cp: ExcelService.plan_import(path, 0, cp), False, self)
        if dlg.exec() != QDialog.Accepted:
            return
        out = self._ask_import_target(path)
        if out:
            self._finish_import(dlg.plan, dlg.selected_codepage(), out)

    def export_csv(self):
        if not self._require_db():
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", "", "CSV Files (*.csv)")
        if path:
            ok, msg = CSVService.export_to_csv(self.active_session.export_view(), path)
            (QMessageBox.information if ok else QMessageBox.critical)(self, "Export CSV", msg)

    def export_excel(self):
        if not self._require_db():
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export Excel", "", "Excel Files (*.xlsx)")
        if path:
            ok, msg = ExcelService.export_to_excel(self.active_session.export_view(), path)
            (QMessageBox.information if ok else QMessageBox.critical)(self, "Export Excel", msg)

    # ============================================================ info

    def show_database_info(self):
        if not self._require_db():
            return
        s = self.active_session
        info = s.engine.get_file_info()
        lines = [f"File: {info['filename']}", f"Path: {info['path']}", f"Format: {info['version']}",
                 f"Size on disk: {info['size']:,} bytes",
                 f"Records: {s.record_count} ({sum(s.table_model.deleted)} marked deleted)",
                 f"Fields: {info['fields']}", f"Code page: {info['encoding']}",
                 f"Memo file: {info['memo_file'] or 'none'}",
                 f"State: {'read-only' if s.read_only else 'editable'}, "
                 f"{len(s.ops)} unsaved change(s)", "", "Fields:"]
        for f in s.engine.get_field_definitions():
            lines.append(f"  {f.name:<10} {f.field_type}  width={f.width}  decimals={f.decimals}")
        QMessageBox.information(self, "Database Information", "\n".join(lines))

    def show_about(self):
        from app.version import PRODUCT_NAME, VERSION, PUBLISHER
        import dbf as _dbf
        from PySide6 import __version__ as pyside_version
        QMessageBox.about(self, f"About {PRODUCT_NAME}",
                          f"{PRODUCT_NAME} {VERSION}\n\nSimple. Reliable. Direct DBF Editing.\n\n"
                          f"{PUBLISHER}\n\nPySide6 {pyside_version} · dbf {'.'.join(map(str, _dbf.version))}")

    def _update_recent_menu(self):
        self.recent_menu.clear()
        recent = self.file_manager.get_recent_files()
        if not recent:
            self.recent_menu.addAction("No recent files").setEnabled(False)
        for info in recent:
            act = self.recent_menu.addAction(info['name'])
            act.setToolTip(info['path'])
            act.triggered.connect(lambda checked=False, p=info['path']: self._open_database(p))
