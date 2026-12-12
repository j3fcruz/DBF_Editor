"""Toolbar / app icons are present, render, and resolve inside a PyInstaller bundle."""
import sys

from PIL import Image

from app import resources
from app.resources import asset_path, icon, app_icon


def test_every_toolbar_action_has_an_icon(qtbot):
    from app.main_window import MainWindow
    w = MainWindow()
    qtbot.addWidget(w)
    on_toolbar = [a for a in w.toolbar.actions() if not a.isSeparator() and a.text()]
    assert len(on_toolbar) >= 15
    for a in on_toolbar:
        assert not a.icon().isNull(), a.text()
        assert not a.icon().pixmap(32, 32).isNull(), a.text()
    assert not w.windowIcon().isNull()


def test_short_toolbar_labels_survive_toggle(qtbot):
    from app.main_window import MainWindow
    w = MainWindow()
    qtbot.addWidget(w)
    btn = w.toolbar.widgetForAction(w.actions['show_deleted'])
    assert btn.text() == "Deleted"
    w.actions['show_deleted'].setChecked(True)
    assert btn.text() == "Deleted"


def test_app_icon_renders_and_ico_has_windows_sizes(qtbot):
    assert not app_icon().pixmap(256, 256).isNull()
    ico = Image.open(asset_path("icons", "app.ico"))
    sizes = {s[0] for s in ico.info["sizes"]}
    assert {16, 24, 32, 48, 256} <= sizes


def test_assets_resolve_from_pyinstaller_bundle(tmp_path, monkeypatch):
    (tmp_path / "assets" / "icons").mkdir(parents=True)
    (tmp_path / "assets" / "icons" / "new.svg").write_text("<svg/>")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resources.asset_path("icons", "new.svg") == tmp_path / "assets" / "icons" / "new.svg"
