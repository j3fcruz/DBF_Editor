"""
Application - Main application class
"""
import sys
import logging
import traceback
from pathlib import Path
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtGui import QIcon
from services.logging_service import LoggingService
from app.main_window import MainWindow
from app.resources import app_icon
from app.version import PRODUCT_NAME, VERSION, PUBLISHER

logger = logging.getLogger(__name__)


def _set_windows_app_id():
    """Without an explicit AppUserModelID, Windows groups the window under
    python.exe and shows the Python icon in the taskbar."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "PatronHubDevs.DBFEditor.1")
    except Exception as e:  # cosmetic only - never block startup
        logger.warning(f"Could not set AppUserModelID: {e}")


def _excepthook(exc_type, exc, tb):
    """Last-resort handler for exceptions raised in Qt slots. Logs the stack
    (not the exception message, which may contain cell values) and tells the
    user instead of failing silently."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    logger.critical("Unhandled exception %s\n%s", exc_type.__name__, "".join(traceback.format_tb(tb)))
    app = QApplication.instance()
    if app is not None:
        QMessageBox.critical(
            None, "Unexpected error",
            f"An unexpected error occurred ({exc_type.__name__}: {exc}).\n\n"
            "Changes reported as written to disk are saved. If the program behaves oddly, "
            "close and reopen the file. Details are in the log folder "
            "(~/.patronhubdevs/logs).")


class DBFEditorApplication(QApplication):
    """Main application class"""

    APP_NAME = PRODUCT_NAME
    APP_VERSION = VERSION

    def __init__(self):
        _set_windows_app_id()
        super().__init__(sys.argv)

        # Setup logging
        LoggingService.setup_logging(self.APP_NAME)
        logger.info(f"Starting {self.APP_NAME} v{self.APP_VERSION}")

        # Set application metadata
        self.setApplicationName(self.APP_NAME)
        self.setApplicationVersion(self.APP_VERSION)
        self.setOrganizationName(PUBLISHER)
        sys.excepthook = _excepthook
        self.setWindowIcon(app_icon())

        # Create and show main window
        self.main_window = MainWindow()
        self.main_window.show()
        # Windows log-off / shutdown: ask about unsaved documents when Windows allows
        # interaction; otherwise nothing is saved or discarded silently.
        self.commitDataRequest.connect(self._on_commit_data)

    def _on_commit_data(self, manager):
        w = self.main_window
        dirty = [s for s in w.sessions() if s.is_modified]
        if not dirty:
            return
        if manager.allowsInteraction():
            ok = w.confirm_discard_or_save(dirty)
            manager.release()
            if not ok:
                manager.cancel()
        else:
            logger.warning(f"Session ending with {len(dirty)} unsaved document(s); no interaction allowed")

    def run(self):
        """Run the application"""
        return self.exec()


def main():
    """Entry point. `--self-test [report.txt]` runs the release self-test."""
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        # --self-test [report.txt] [--keep DIR]
        from app.selftest import run_selftest
        args = sys.argv[2:]
        keep = None
        if "--keep" in args:
            i = args.index("--keep")
            keep = args[i + 1] if i + 1 < len(args) else None
            args = args[:i] + args[i + 2:]
        sys.exit(run_selftest(args[0] if args else None, keep))
    if len(sys.argv) > 2 and sys.argv[1] == "--verify-persisted":
        # --verify-persisted DIR [report.txt]: second launch after --self-test --keep DIR
        from app.selftest import run_verify_persisted
        sys.exit(run_verify_persisted(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None))
    if len(sys.argv) > 1 and sys.argv[1] == "--version":
        print(f"{PRODUCT_NAME} {VERSION}")
        sys.exit(0)
    app = DBFEditorApplication()
    files = [a for a in sys.argv[1:] if Path(a).suffix.lower() == ".dbf"]
    if files:                                            # "Open with" / file association / several files
        app.main_window.open_paths(files)
    sys.exit(app.run())


if __name__ == "__main__":
    main()
