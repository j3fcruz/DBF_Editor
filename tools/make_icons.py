"""
Generate the toolbar / app icons (original artwork, PatronHubDevs palette).

    python tools/make_icons.py          -> assets/icons/*.svg, app.ico, app.png

All icons are drawn on a 32x32 grid so they stay crisp at 16-48 px.
"""
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "assets" / "icons"

NAVY, BLUE, SKY, PALE = "#1F3A5F", "#2F6FB3", "#5B9BD5", "#E6EFF9"
GRID, GREEN, RED, AMBER, AMBER_D = "#A9BED8", "#2E9E5B", "#D0433A", "#F2B230", "#C98A12"


def svg(body, size=32):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
            f'viewBox="0 0 32 32">{body}</svg>\n')


def table(hl_row=None, hl_col=None, hl_color=None):
    """Data grid: header band, 3 columns x 3 rows, optional highlighted row/col."""
    parts = [f'<rect x="2.5" y="5.5" width="23" height="20" rx="2.5" fill="#fff"/>']
    if hl_row is not None:
        y = 11 + hl_row * 4.8
        parts.append(f'<rect x="3" y="{y:.1f}" width="22" height="4.8" fill="{hl_color}" opacity="0.28"/>')
    if hl_col is not None:
        x = 3 + hl_col * 7.33
        parts.append(f'<rect x="{x:.2f}" y="11" width="7.33" height="14" fill="{hl_color}" opacity="0.28"/>')
    parts += [
        f'<path d="M5 5.5h18a2.5 2.5 0 0 1 2.5 2.5v3h-23v-3A2.5 2.5 0 0 1 5 5.5z" fill="{BLUE}"/>',
        f'<path d="M3 15.8h22M3 20.6h22M10.3 11v14.5M17.7 11v14.5" stroke="{GRID}" stroke-width="1"/>',
        f'<rect x="2.5" y="5.5" width="23" height="20" rx="2.5" fill="none" stroke="{NAVY}" stroke-width="1.4"/>',
    ]
    return "".join(parts)


def badge(kind, color):
    sym = ('<path d="M24.5 21v7M21 24.5h7" stroke="#fff" stroke-width="2" stroke-linecap="round"/>'
           if kind == "plus" else
           '<path d="M21 24.5h7" stroke="#fff" stroke-width="2" stroke-linecap="round"/>')
    return (f'<circle cx="24.5" cy="24.5" r="6.2" fill="{color}" stroke="#fff" stroke-width="1.3"/>' + sym)


def pencil(x=0, y=0):
    return (f'<g transform="translate({x} {y})">'
            f'<path d="M19 27.5l1-4.2 8.2-8.2a1.6 1.6 0 0 1 2.3 0l.9.9a1.6 1.6 0 0 1 0 2.3l-8.2 8.2z" '
            f'fill="{AMBER}" stroke="{AMBER_D}" stroke-width="1" stroke-linejoin="round"/>'
            f'<path d="M19 27.5l1-4.2 3.2 3.2z" fill="{NAVY}"/>'
            f'<path d="M26.6 16.7l3.2 3.2" stroke="{AMBER_D}" stroke-width="1"/></g>')


def cylinder(fill=BLUE, x=0):
    return (f'<g transform="translate({x} 0)">'
            f'<path d="M4 8v15c0 2.2 4 4 9 4s9-1.8 9-4V8" fill="{fill}" stroke="{NAVY}" stroke-width="1.4"/>'
            f'<path d="M4 13c0 2.2 4 4 9 4s9-1.8 9-4M4 18c0 2.2 4 4 9 4s9-1.8 9-4" fill="none" '
            f'stroke="{PALE}" stroke-width="1.2" opacity="0.8"/>'
            f'<ellipse cx="13" cy="8" rx="9" ry="4" fill="{SKY}" stroke="{NAVY}" stroke-width="1.4"/></g>')


ICONS = {
    "new": (f'<path d="M7 3.5h11l7 7v18H7z" fill="#fff" stroke="{NAVY}" stroke-width="1.4" stroke-linejoin="round"/>'
            f'<path d="M18 3.5v7h7" fill="{PALE}" stroke="{NAVY}" stroke-width="1.4" stroke-linejoin="round"/>'
            f'<path d="M10 15h9M10 18.5h6" stroke="{GRID}" stroke-width="1.4" stroke-linecap="round"/>'
            + badge("plus", GREEN)),
    "open": (f'<path d="M3 8.5a2 2 0 0 1 2-2h6l2.5 2.5H25a2 2 0 0 1 2 2V12H3z" fill="{AMBER_D}"/>'
             f'<path d="M3 11h24v13.5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" fill="{AMBER_D}"/>'
             f'<path d="M6.5 14h24l-3.4 11.2a2 2 0 0 1-1.9 1.3H3.8z" fill="{AMBER}" stroke="{AMBER_D}" '
             f'stroke-width="1" stroke-linejoin="round"/>'),
    "save": (f'<path d="M5 4.5h18.5l4 4V26a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 26V6A1.5 1.5 0 0 1 5 4.5z" '
             f'fill="{BLUE}" stroke="{NAVY}" stroke-width="1.4" stroke-linejoin="round"/>'
             f'<rect x="8.5" y="4.5" width="13" height="8" fill="{PALE}" stroke="{NAVY}" stroke-width="1.2"/>'
             f'<rect x="17" y="6" width="2.6" height="5" fill="{NAVY}"/>'
             f'<rect x="7.5" y="17" width="16" height="10.5" rx="1" fill="#fff" stroke="{NAVY}" stroke-width="1.2"/>'
             f'<path d="M10 20.5h11M10 24h8" stroke="{GRID}" stroke-width="1.3" stroke-linecap="round"/>'),
    "undo": (f'<path d="M9 14h11a6 6 0 0 1 0 12h-6" fill="none" stroke="{BLUE}" stroke-width="3" '
             f'stroke-linecap="round" stroke-linejoin="round"/>'
             f'<path d="M12.5 7.5L5.5 14l7 6.5z" fill="{BLUE}" stroke="{BLUE}" stroke-width="1.5" stroke-linejoin="round"/>'),
    "redo": (f'<path d="M23 14H12a6 6 0 0 0 0 12h6" fill="none" stroke="{BLUE}" stroke-width="3" '
             f'stroke-linecap="round" stroke-linejoin="round"/>'
             f'<path d="M19.5 7.5l7 6.5-7 6.5z" fill="{BLUE}" stroke="{BLUE}" stroke-width="1.5" stroke-linejoin="round"/>'),
    "more": (f'<path d="M8 9l7 7-7 7M17 9l7 7-7 7" fill="none" stroke="{NAVY}" stroke-width="2.8" '
             f'stroke-linecap="round" stroke-linejoin="round"/>'),
    "tab_close": ('<path d="M10 10l12 12M22 10L10 22" stroke="#5A6B80" stroke-width="2.6" '
                  'stroke-linecap="round"/>'),
    "save_all": (f'<g transform="translate(5 -2) scale(0.82)">'
                 f'<path d="M5 4.5h18.5l4 4V26a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 26V6A1.5 1.5 0 0 1 5 4.5z" '
                 f'fill="{SKY}" stroke="{NAVY}" stroke-width="1.4" stroke-linejoin="round"/>'
                 f'<rect x="8.5" y="4.5" width="13" height="7" fill="{PALE}" stroke="{NAVY}" stroke-width="1.2"/></g>'
                 f'<g transform="translate(-1 6) scale(0.82)">'
                 f'<path d="M5 4.5h18.5l4 4V26a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 26V6A1.5 1.5 0 0 1 5 4.5z" '
                 f'fill="{BLUE}" stroke="{NAVY}" stroke-width="1.4" stroke-linejoin="round"/>'
                 f'<rect x="8.5" y="4.5" width="13" height="8" fill="{PALE}" stroke="{NAVY}" stroke-width="1.2"/>'
                 f'<rect x="17" y="6" width="2.6" height="5" fill="{NAVY}"/>'
                 f'<rect x="7.5" y="17" width="16" height="10.5" rx="1" fill="#fff" stroke="{NAVY}" stroke-width="1.2"/>'
                 f'<path d="M10 20.5h11M10 24h8" stroke="{GRID}" stroke-width="1.3" stroke-linecap="round"/></g>'),
    "add_row": table(hl_row=2, hl_color=GREEN) + badge("plus", GREEN),
    "edit_row": table(hl_row=1, hl_color=AMBER) + pencil(),
    "duplicate_row": (f'<rect x="8.5" y="2.5" width="21" height="17" rx="2.5" fill="{PALE}" stroke="{NAVY}" '
                      f'stroke-width="1.3"/>'
                      f'<path d="M11 2.5h16a2.5 2.5 0 0 1 2.5 2.5v2.5h-21V5A2.5 2.5 0 0 1 11 2.5z" fill="{SKY}"/>'
                      f'<g transform="translate(-1 6)">{table(hl_row=0, hl_color=BLUE)}</g>'),
    "delete_row": table(hl_row=1, hl_color=RED) + badge("minus", RED),
    "add_column": table(hl_col=2, hl_color=GREEN) + badge("plus", GREEN),
    "rename_column": (table(hl_col=1, hl_color=BLUE)
                      + f'<rect x="12" y="17" width="18" height="11" rx="2" fill="#fff" stroke="{NAVY}" stroke-width="1.3"/>'
                      + f'<path d="M14.8 25.2l2.6-6.4 2.6 6.4M15.8 23h3.2" fill="none" '
                        f'stroke="{NAVY}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'
                      + f'<path d="M25.5 18.6v7.2M23.8 18.6h3.4M23.8 25.8h3.4" fill="none" '
                        f'stroke="{AMBER_D}" stroke-width="1.5" stroke-linecap="round"/>'),
    "delete_column": table(hl_col=1, hl_color=RED) + badge("minus", RED),
    "search": (f'<circle cx="13" cy="13" r="8.5" fill="{PALE}" stroke="{NAVY}" stroke-width="2.4"/>'
               f'<path d="M9 10.5a5 5 0 0 1 4-2.5" fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>'
               f'<path d="M19.3 19.3l7.5 7.5" stroke="{NAVY}" stroke-width="4.2" stroke-linecap="round"/>'
               f'<path d="M20.5 20.5l5.6 5.6" stroke="{BLUE}" stroke-width="2" stroke-linecap="round"/>'),
    "refresh": (f'<path d="M25.5 13.5A10 10 0 0 0 7.6 9" fill="none" stroke="{BLUE}" stroke-width="3" stroke-linecap="round"/>'
                f'<path d="M5.5 4.5v6.8h6.8z" fill="{BLUE}"/>'
                f'<path d="M6.5 18.5A10 10 0 0 0 24.4 23" fill="none" stroke="{GREEN}" stroke-width="3" stroke-linecap="round"/>'
                f'<path d="M26.5 27.5v-6.8h-6.8z" fill="{GREEN}"/>'),
    "info": (cylinder()
             + f'<circle cx="24" cy="23.5" r="6.8" fill="{BLUE}" stroke="#fff" stroke-width="1.3"/>'
             + f'<circle cx="24" cy="20.3" r="1.1" fill="#fff"/>'
             + f'<path d="M24 22.6v4.6" stroke="#fff" stroke-width="2" stroke-linecap="round"/>'),
    "import": (cylinder(x=6)
               + f'<path d="M2 20.5h9" stroke="{GREEN}" stroke-width="3.4" stroke-linecap="round"/>'
               + f'<path d="M9.5 15.5l6 5-6 5z" fill="{GREEN}" stroke="{GREEN}" stroke-width="1.4" stroke-linejoin="round"/>'),
    "export": (cylinder(x=-2)
               + f'<path d="M18 20.5h8" stroke="{AMBER_D}" stroke-width="3.4" stroke-linecap="round"/>'
               + f'<path d="M24.5 15.5l6 5-6 5z" fill="{AMBER}" stroke="{AMBER_D}" stroke-width="1.4" stroke-linejoin="round"/>'),
    "show_deleted": (table(hl_row=1, hl_color=RED)
                     + f'<path d="M5 18.2h18" stroke="{RED}" stroke-width="1.6"/>'
                     + f'<circle cx="24.5" cy="24.5" r="6.2" fill="#fff" stroke="{NAVY}" stroke-width="1.3"/>'
                     + f'<path d="M20.5 24.5s1.6-2.6 4-2.6 4 2.6 4 2.6-1.6 2.6-4 2.6-4-2.6-4-2.6z" fill="{PALE}" '
                       f'stroke="{NAVY}" stroke-width="1"/><circle cx="24.5" cy="24.5" r="1.2" fill="{NAVY}"/>'),
    "exit": (f'<circle cx="16" cy="16" r="13" fill="{RED}"/>'
             f'<path d="M11 10.5a7.5 7.5 0 1 0 10 0" fill="none" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/>'
             f'<path d="M16 7v9" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/>'),
}

# App icon: navy tile, database cylinder with a data grid and an edit pencil
APP = (
    f'<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">'
    f'<stop offset="0" stop-color="#2A5288"/><stop offset="1" stop-color="{NAVY}"/></linearGradient></defs>'
    f'<rect x="1" y="1" width="30" height="30" rx="6.5" fill="url(#bg)"/>'
    f'<path d="M6.5 9v13.5c0 2 4 3.6 8.8 3.6s8.8-1.6 8.8-3.6V9" fill="#fff"/>'
    f'<path d="M6.5 13.8c0 2 4 3.6 8.8 3.6s8.8-1.6 8.8-3.6M6.5 18.4c0 2 4 3.6 8.8 3.6s8.8-1.6 8.8-3.6'
    f'M12 12.7v12.9M18.6 12.7v12.9" fill="none" stroke="{SKY}" stroke-width="1.1"/>'
    f'<ellipse cx="15.3" cy="9" rx="8.8" ry="3.6" fill="{SKY}" stroke="#fff" stroke-width="1.2"/>'
    f'<path d="M17.5 27.2l.9-3.6 7.6-7.6a1.4 1.4 0 0 1 2 0l.7.7a1.4 1.4 0 0 1 0 2l-7.6 7.6z" '
    f'fill="{AMBER}" stroke="{NAVY}" stroke-width="0.9" stroke-linejoin="round"/>'
    f'<path d="M17.5 27.2l.9-3.6 2.7 2.7z" fill="{NAVY}"/>'
)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, body in ICONS.items():
        (OUT / f"{name}.svg").write_text(svg(body), encoding="utf-8")
    (OUT / "app.svg").write_text(svg(APP, 256), encoding="utf-8")
    render_app_icon()
    print(f"Wrote {len(ICONS) + 1} SVGs, app.png and app.ico to {OUT}")


def render_app_icon():
    """Rasterise app.svg with Qt and pack a multi-size Windows .ico with Pillow."""
    import io
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    from PIL import Image

    _app = QGuiApplication.instance() or QGuiApplication([])
    renderer = QSvgRenderer(str(OUT / "app.svg"))
    images = []
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        img = QImage(size, size, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        renderer.render(p)
        p.end()
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        images.append(Image.open(io.BytesIO(bytes(ba))).convert("RGBA"))
    images[-1].save(OUT / "app.png")
    images[-1].save(OUT / "app.ico", sizes=[(i.width, i.height) for i in images])


if __name__ == "__main__":
    main()
