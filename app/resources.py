"""
Resource lookup that works from source and from a PyInstaller bundle
(PyInstaller unpacks data files under sys._MEIPASS).
"""
import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtGui import QIcon


def base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def asset_path(*parts) -> Path:
    return base_dir().joinpath("assets", *parts)


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    """Toolbar/menu icon from assets/icons/<name>.svg (empty icon if missing)."""
    path = asset_path("icons", f"{name}.svg")
    return QIcon(str(path)) if path.exists() else QIcon()


@lru_cache(maxsize=None)
def app_icon() -> QIcon:
    ico = QIcon()
    svg = asset_path("icons", "app.svg")
    if svg.exists():
        ico.addFile(str(svg))
    for f in ("app.ico", "app.png"):
        p = asset_path("icons", f)
        if p.exists():
            ico.addFile(str(p))
    return ico
