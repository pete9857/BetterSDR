"""The look of the whole application, decided in one place.

Before this module every page carried its own stylesheet with its own copy of
the colours - about four hundred hex literals across twenty-five files - so
"the secondary text colour" was whatever each file happened to type, and a
button on one page was a different shape from the same button on the next.
The app read as six applications sharing a window.

So there are three things here, and nothing else in `ui/` should decide what
anything looks like:

**Tokens.** `C` names every colour by what it is *for* - the window, a card,
a field, a hairline, secondary text, the accent - never by what it looks
like. A page asks for `C.TEXT_2`, not for a grey. Stylesheets spell the same
tokens `@text-2` and are passed through `qss()`, which is what lets the
stylesheets stay plain strings with real braces in them rather than f-strings
with every brace doubled. A token that does not exist raises, so a typo is a
crash in the test suite rather than a colour silently missing on screen.

**Roles.** A widget says what kind of thing it is with `set_role` - a primary
button, a chip, a card, a page title - and the one application stylesheet
draws every widget of that role the same way. A page's own stylesheet is
left with what is genuinely particular to it.

**The base.** Fusion, a dark palette and the application stylesheet, applied
once by `apply`. Fusion rather than the Windows 11 style, because the
Windows 11 style draws half of itself from the system's own light or dark
setting and ignores the palette in places, so a dark application on a
light-mode Windows grew white message boxes and drop-down lists. Fusion
draws everything from the palette and the stylesheet, which means the
offscreen screenshots and the real window are the same picture.

Type is Segoe UI, the Windows interface face, at 13 px. Icons are Segoe Fluent
Icons - the glyph font Windows 11 itself draws its interface with - put
second in the application font's family list, so a private-use code point in
any ordinary string renders as an icon with no per-widget font set and
nothing shipped. That is what `widgets/icons.py` relies on. Windows 10 has
the same code points in Segoe MDL2 Assets, which is listed after it.

The few pictures a stylesheet cannot draw - a check mark, a chevron - are
small SVGs in `assets/`, found beside the package like every other data file
and drawn in the token colours they are named after.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from PySide6 import QtGui
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QStyleFactory, QToolTip, QWidget

from .assets import ASSETS_DIR

TEXT_FAMILIES = ("Segoe UI", "Segoe UI Variable")
ICON_FAMILIES = ("Segoe Fluent Icons", "Segoe MDL2 Assets")
# Tabular figures for anything read as a number that changes: the frequency,
# a clock, a level. Cascadia ships with Windows 11; Consolas with every
# Windows since Vista.
MONO_FAMILIES = ("Cascadia Mono", "Consolas")
BASE_PX = 13
# How wide a line of hover text may run: about sixty characters, a line the
# eye can follow back to its start. Qt draws a plain tooltip on one line
# however long it is and wraps only one wider than the whole screen, so a
# two-sentence explanation ran 1400 px across a 2560 monitor (2026-12-19).
TIP_WIDTH_PX = 360


class C:
    """Every colour in the application, named for its job.

    Layers run from the window outwards: `BG` is the page, `SURFACE` a card
    or panel standing on it, `FIELD` a control standing on that, and `HOVER`
    and `PRESSED` that control answering the pointer. Lines are hairlines
    between areas (`LINE`) or the outline of something you can operate
    (`BORDER`). Text comes in four strengths, the last of them for what
    cannot currently be used.
    """

    RAIL = "#0a0c10"
    BG = "#0f1217"
    SURFACE = "#151920"
    SURFACE_ALT = "#171c23"
    FIELD = "#1b2028"
    HOVER = "#232933"
    PRESSED = "#2b3240"
    OVERLAY = "#1e232c"

    LINE = "#20252d"
    BORDER = "#2d343e"
    BORDER_STRONG = "#3e4652"

    TEXT = "#e8ecf1"
    TEXT_2 = "#a4aebb"
    TEXT_3 = "#737e8b"
    TEXT_OFF = "#4b535e"

    ACCENT = "#4cc2ff"
    ACCENT_HOVER = "#74d0ff"
    ACCENT_PRESSED = "#2fa9e6"
    ON_ACCENT = "#03111a"
    # The accent as a tint: what a selected row, a pressed toggle or a
    # chosen chip stands on, so the bright accent itself is kept for the one
    # thing on a screen that is meant to be pressed.
    ACCENT_SOFT = "#13304a"
    ACCENT_TEXT = "#8fd8ff"
    ACCENT_LINE = "#1f4a6b"

    GOOD = "#3fd68a"
    GOOD_SOFT = "#11301f"
    WARN = "#f2b541"
    WARN_SOFT = "#3a2d10"
    WARN_LINE = "#5a4618"
    BAD = "#ff6464"
    BAD_HOVER = "#ff8080"
    BAD_SOFT = "#3d1719"
    BAD_LINE = "#5a2226"
    # Text on a solid `BAD`, as `ON_ACCENT` is on the accent: a button that
    # is recording right now.
    ON_BAD = "#1f0506"
    MUSIC = "#b48cff"
    MUSIC_LINE = "#4f3f73"

    # The spectrum's two traces and the marker on the tuned frequency.
    TRACE = "#4cc2ff"
    PEAK = "#f2a04a"
    MARKER = "#ffffff"


def _token_table() -> dict[str, str]:
    """`C.TEXT_2` as the stylesheet spells it, `text-2`."""
    return {
        name.lower().replace("_", "-"): value
        for name, value in vars(C).items()
        if name.isupper()
    }


TOKENS = _token_table()
_TOKEN = re.compile(r"@([a-z][a-z0-9-]*)")
_ASSET = re.compile(r"asset\(([A-Za-z0-9_.-]+)\)")


def qss(sheet: str) -> str:
    """A stylesheet with its `@token`s and `asset(name)`s filled in.

    Unknown tokens raise rather than pass through: Qt drops a property whose
    value it cannot parse without a word, so `@txet` would otherwise be a
    rule that silently does nothing.
    """

    def colour(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in TOKENS:
            raise KeyError(f"no colour token @{name}")
        return TOKENS[name]

    def asset(match: re.Match[str]) -> str:
        path = ASSETS_DIR / match.group(1)
        if not path.is_file():
            raise FileNotFoundError(path)
        return f"url({path.as_posix()})"

    return _ASSET.sub(asset, _TOKEN.sub(colour, sheet))


def mono_font(pixel_size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies(list(MONO_FAMILIES))
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def icon(glyph: str, colour: str = C.TEXT_2, size: int = 16) -> QIcon:
    """A Fluent glyph as an icon, for the widgets that take one.

    Most icons in the app are simply characters in a string and need none of
    this. A tool button showing only an icon, or one whose glyph has to
    change colour with its state, is the exception.
    """
    ratio = 2.0
    pixmap = QPixmap(QSize(int(size * ratio), int(size * ratio)))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    font = QFont()
    font.setFamilies(list(ICON_FAMILIES))
    font.setPixelSize(size)
    painter.setFont(font)
    painter.setPen(QColor(colour))
    painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    return QIcon(pixmap)


def set_role(widget: QWidget, role: str) -> QWidget:
    """Say what kind of thing a widget is, and have it drawn as one.

    Re-polished on the spot, because Qt reads dynamic properties only when a
    widget is polished, and a role changed on a live widget would otherwise
    take effect at some later repaint or never.
    """
    widget.setProperty("role", role)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    return widget


def set_state(widget: QWidget, name: str, value: object) -> None:
    """Change a property a stylesheet selects on, and repaint for it."""
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def wrap_lines(text: str, width: float, measure: Callable[[str], float]) -> list[str]:
    """`text` as lines no wider than `width`, by `measure`'s count.

    A line already narrow enough is kept exactly as written, spacing and
    all, and so is every line break in the text. A word wider than the
    width on its own - a file's path - gets a line to itself rather than
    being cut. A plain function, so the arithmetic is tested without a
    font.
    """
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if measure(paragraph) <= width:
            lines.append(paragraph)
            continue
        line = ""
        for word in paragraph.split():
            joined = f"{line} {word}" if line else word
            if line and measure(joined) > width:
                lines.append(line)
                line = word
            else:
                line = joined
        lines.append(line)
    return lines


def hover_text(text: str) -> str:
    """Text for `setToolTip`, broken into lines of `TIP_WIDTH_PX`.

    Every tooltip in `ui/` goes through this, and `tests/test_tooltips.py`
    fails a source file that sets one any other way. Doing it here rather
    than when the tooltip is shown is deliberate: the only place Qt offers
    for that is an event filter on the whole application, which would be
    a Python call, and a grab of the interpreter lock the DSP thread is
    using, for every one of the window's thousands of events a second.

    Rich text is left alone, because Qt already wraps that itself.
    """
    if not text or QApplication.instance() is None or QtGui.Qt.mightBeRichText(text):
        return text
    metrics = QFontMetricsF(QToolTip.font())
    return "\n".join(wrap_lines(text, TIP_WIDTH_PX, metrics.horizontalAdvance))


def palette() -> QPalette:
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: C.BG,
        QPalette.ColorRole.WindowText: C.TEXT,
        QPalette.ColorRole.Base: C.FIELD,
        QPalette.ColorRole.AlternateBase: C.SURFACE,
        QPalette.ColorRole.ToolTipBase: C.OVERLAY,
        QPalette.ColorRole.ToolTipText: C.TEXT,
        QPalette.ColorRole.PlaceholderText: C.TEXT_3,
        QPalette.ColorRole.Text: C.TEXT,
        QPalette.ColorRole.Button: C.FIELD,
        QPalette.ColorRole.ButtonText: C.TEXT,
        QPalette.ColorRole.BrightText: "#ffffff",
        QPalette.ColorRole.Light: C.HOVER,
        QPalette.ColorRole.Midlight: C.BORDER_STRONG,
        QPalette.ColorRole.Mid: C.BORDER,
        QPalette.ColorRole.Dark: C.RAIL,
        QPalette.ColorRole.Shadow: "#000000",
        QPalette.ColorRole.Highlight: C.ACCENT,
        QPalette.ColorRole.HighlightedText: C.ON_ACCENT,
        QPalette.ColorRole.Link: C.ACCENT_TEXT,
        QPalette.ColorRole.LinkVisited: C.ACCENT_TEXT,
        QPalette.ColorRole.Accent: C.ACCENT,
    }
    for role, value in roles.items():
        p.setColor(role, QColor(value))
    disabled = QPalette.ColorGroup.Disabled
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        p.setColor(disabled, role, QColor(C.TEXT_OFF))
    return p


# The spin box arrows, stacked and filling the right-hand edge. The Windows 11
# style lays a styled spin box's buttons out side by side, up to the left of
# down, so aiming at the top right corner for "up" stepped the wrong way -
# see `widgets/panel.py` for the whole story and `test_spin_arrows.py` for
# the proof. Kept as its own string because any stylesheet that styles a spin
# box itself has to carry these too.
SPIN_ARROWS = qss("""
QDoubleSpinBox::up-button, QSpinBox::up-button,
QDoubleSpinBox::down-button, QSpinBox::down-button {
    subcontrol-origin: border;
    width: 20px;
    background: transparent;
    border-left: 1px solid @border;
}
QDoubleSpinBox::up-button, QSpinBox::up-button {
    subcontrol-position: top right;
    border-top-right-radius: 6px;
    border-bottom: 1px solid @border;
}
QDoubleSpinBox::down-button, QSpinBox::down-button {
    subcontrol-position: bottom right;
    border-bottom-right-radius: 6px;
}
QDoubleSpinBox::up-button:hover, QSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover, QSpinBox::down-button:hover {
    background: @hover;
}
QDoubleSpinBox::up-button:pressed, QSpinBox::up-button:pressed,
QDoubleSpinBox::down-button:pressed, QSpinBox::down-button:pressed {
    background: @accent-soft;
}
QDoubleSpinBox::up-button:off, QSpinBox::up-button:off,
QDoubleSpinBox::down-button:off, QSpinBox::down-button:off,
QDoubleSpinBox::up-button:disabled, QSpinBox::up-button:disabled,
QDoubleSpinBox::down-button:disabled, QSpinBox::down-button:disabled {
    background: transparent; border-left-color: @line;
}
QDoubleSpinBox::up-arrow, QSpinBox::up-arrow {
    image: asset(chevron-up.svg); width: 10px; height: 10px;
}
QDoubleSpinBox::down-arrow, QSpinBox::down-arrow {
    image: asset(chevron-down.svg); width: 10px; height: 10px;
}
QDoubleSpinBox::up-arrow:disabled, QSpinBox::up-arrow:disabled,
QDoubleSpinBox::up-arrow:off, QSpinBox::up-arrow:off {
    image: asset(chevron-up-off.svg);
}
QDoubleSpinBox::down-arrow:disabled, QSpinBox::down-arrow:disabled,
QDoubleSpinBox::down-arrow:off, QSpinBox::down-arrow:off {
    image: asset(chevron-down-off.svg);
}
""")


APP_STYLE = (
    qss("""
/* ---- the base -------------------------------------------------------- */

QMainWindow, QDialog { background: @bg; }
QToolTip {
    background: @overlay; color: @text; border: 1px solid @border;
    border-radius: 6px; padding: 6px 8px;
}

/* ---- text ------------------------------------------------------------ */

QLabel { color: @text; background: transparent; }
QLabel[role="title"] { font-size: 22px; font-weight: 600; color: @text; }
QLabel[role="subtitle"] { font-size: 13px; color: @text-2; }
QLabel[role="heading"] { font-size: 15px; font-weight: 600; color: @text; }
QLabel[role="eyebrow"] { font-size: 11px; font-weight: 700; color: @text-3; }
QLabel[role="body"] { font-size: 13px; color: @text-2; }
QLabel[role="caption"] { font-size: 12px; color: @text-3; }
QLabel[role="empty"] { font-size: 13px; color: @text-3; }
QLabel[role="good"] { color: @good; }
QLabel[role="warn"] { color: @warn; }
QLabel[role="bad"] { color: @bad; }

/* The furniture every page shares, by the names the pages give it. */
QLabel#heading { font-size: 22px; font-weight: 600; color: @text; }
QLabel#subheading { font-size: 13px; color: @text-2; }
QLabel#status { font-size: 12px; color: @text-2; }
QLabel#empty { font-size: 13px; color: @text-3; }

/* ---- surfaces -------------------------------------------------------- */

QFrame[role="card"] {
    background: @surface; border: 1px solid @line; border-radius: 10px;
}
QFrame[role="card"]:hover { border-color: @border; }
QFrame[role="panel"] {
    background: @surface; border: 1px solid @line; border-radius: 12px;
}
QFrame[role="banner"] {
    background: @accent-soft; border: 1px solid @accent-line; border-radius: 10px;
}
QFrame[role="rule"] { background: @line; border: none; max-height: 1px; }

/* ---- buttons --------------------------------------------------------- */

QPushButton, QToolButton {
    background: @field; color: @text;
    border: 1px solid @border; border-radius: 6px;
    padding: 5px 12px; min-height: 20px;
}
QToolButton { padding: 5px 8px; }
QPushButton:hover, QToolButton:hover {
    background: @hover; border-color: @border-strong;
}
QPushButton:pressed, QToolButton:pressed { background: @pressed; }
QPushButton:checked, QToolButton:checked {
    background: @accent-soft; border-color: @accent; color: @accent-text;
}
QPushButton:disabled, QToolButton:disabled {
    background: @surface; border-color: @line; color: @text-off;
}
QPushButton::menu-indicator { width: 0px; image: none; }

/* The one thing on a screen that is meant to be pressed. */
QPushButton[role="primary"] {
    background: @accent; color: @on-accent; border: 1px solid @accent;
    font-weight: 600; padding: 6px 18px;
}
QPushButton[role="primary"]:hover {
    background: @accent-hover; border-color: @accent-hover;
}
QPushButton[role="primary"]:pressed {
    background: @accent-pressed; border-color: @accent-pressed;
}
QPushButton[role="primary"]:checked {
    background: @good; border-color: @good; color: @on-accent;
}
QPushButton[role="primary"]:disabled {
    background: @field; border-color: @line; color: @text-off;
}

/* Present but quiet: actions that are always there and rarely the point. */
QPushButton[role="subtle"], QToolButton[role="subtle"] {
    background: transparent; border-color: transparent; color: @text-2;
}
QPushButton[role="subtle"]:hover, QToolButton[role="subtle"]:hover {
    background: @field; color: @text;
}
QPushButton[role="subtle"]:checked, QToolButton[role="subtle"]:checked {
    background: @accent-soft; color: @accent-text; border-color: transparent;
}
QPushButton[role="subtle"]:disabled, QToolButton[role="subtle"]:disabled {
    background: transparent; color: @text-off;
}

/* Words that go somewhere. */
QPushButton[role="link"] {
    background: transparent; border: none; color: @accent-text;
    padding: 2px 4px; min-height: 0px;
}
QPushButton[role="link"]:hover { color: @accent-hover; background: transparent; }
QPushButton[role="link"]:disabled { color: @text-off; }

QPushButton[role="danger"] {
    background: @bad-soft; color: @bad; border-color: @bad-line;
}
QPushButton[role="danger"]:hover { border-color: @bad; }

/* Record: red, as a record button is on everything that has one, and
   solid red while it is recording, so the state shows across the room. */
QPushButton[role="record"] {
    background: @bad-soft; color: @bad; border: 1px solid @bad;
    font-weight: 600; padding: 7px 14px;
}
QPushButton[role="record"]:hover { background: @bad-line; color: @bad-hover; }
QPushButton[role="record"]:checked {
    background: @bad; color: @on-bad; border-color: @bad;
}
QPushButton[role="record"]:checked:hover {
    background: @bad-hover; border-color: @bad-hover;
}
QPushButton[role="record"]:disabled {
    background: @surface; border-color: @line; color: @text-off;
}

/* A choice among several, or a filter that is on or off. */
QPushButton[role="chip"] {
    background: @surface; color: @text-2; border: 1px solid @border;
    border-radius: 15px; padding: 5px 13px; min-height: 18px;
}
QPushButton[role="chip"]:hover { color: @text; border-color: @border-strong; }
QPushButton[role="chip"]:checked {
    background: @accent-soft; color: @accent-text; border-color: @accent;
}
QPushButton[role="chip"]:disabled { color: @text-off; border-color: @line; }

/* ---- fields ---------------------------------------------------------- */

QLineEdit, QComboBox, QAbstractSpinBox, QPlainTextEdit, QTextEdit {
    background: @field; color: @text;
    border: 1px solid @border; border-radius: 6px;
    padding: 4px 8px; min-height: 20px;
    selection-background-color: @accent; selection-color: @on-accent;
}
QPlainTextEdit, QTextEdit { padding: 6px; }
QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover {
    border-color: @border-strong;
}
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {
    border-color: @accent;
}
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {
    background: @surface; color: @text-off; border-color: @line;
}
QLineEdit[role="search"] {
    border-radius: 18px; padding: 7px 16px; font-size: 14px;
}
QAbstractSpinBox { padding-right: 24px; }

QComboBox { padding-right: 26px; }
QComboBox::drop-down {
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 24px; border: none;
}
QComboBox::down-arrow { image: asset(chevron-down.svg); width: 10px; height: 10px; }
QComboBox::down-arrow:disabled { image: asset(chevron-down-off.svg); }
QComboBox QAbstractItemView {
    background: @overlay; color: @text; border: 1px solid @border;
    padding: 4px; outline: none;
    selection-background-color: @accent-soft; selection-color: @text;
}

QCheckBox, QRadioButton { color: @text; spacing: 8px; background: transparent; }
QCheckBox:disabled, QRadioButton:disabled { color: @text-off; }
QCheckBox::indicator, QRadioButton::indicator {
    width: 16px; height: 16px;
    background: @field; border: 1px solid @border-strong;
}
QCheckBox::indicator { border-radius: 4px; }
QRadioButton::indicator { border-radius: 8px; }
QCheckBox::indicator:hover, QRadioButton::indicator:hover { border-color: @accent; }
QCheckBox::indicator:checked {
    background: @accent; border-color: @accent; image: asset(check.svg);
}
QRadioButton::indicator:checked {
    border-color: @accent;
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
        stop:0 @on-accent, stop:0.32 @on-accent, stop:0.4 @accent, stop:1 @accent);
}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {
    background: @surface; border-color: @line;
}
QCheckBox::indicator:checked:disabled { background: @border; border-color: @border; }

QSlider { background: transparent; min-height: 18px; }
QSlider::groove:horizontal {
    background: @field; border: 1px solid @border; border-radius: 2px; height: 4px;
}
QSlider::sub-page:horizontal { background: @accent; border-radius: 2px; }
QSlider::handle:horizontal {
    background: @text; border: 2px solid @bg; border-radius: 8px;
    width: 12px; height: 12px; margin: -6px 0;
}
QSlider::handle:horizontal:hover { background: #ffffff; }
QSlider::sub-page:horizontal:disabled { background: @border; }
QSlider::handle:horizontal:disabled { background: @text-off; }

QProgressBar {
    background: @field; border: none; border-radius: 3px;
    max-height: 6px; text-align: center; color: transparent;
}
QProgressBar::chunk { background: @accent; border-radius: 3px; }

/* ---- lists and tables ------------------------------------------------ */

QAbstractItemView {
    background: @surface; alternate-background-color: @surface-alt;
    color: @text; border: 1px solid @line; border-radius: 8px;
    selection-background-color: @accent-soft; selection-color: @text;
    gridline-color: @line; outline: none;
}
QAbstractItemView::item { padding: 3px 6px; }
QAbstractItemView::item:hover { background: @field; }
QAbstractItemView::item:selected { background: @accent-soft; color: @text; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section {
    background: @surface; color: @text-3; border: none;
    border-bottom: 1px solid @line; padding: 6px 8px;
    font-size: 12px; font-weight: 600;
}
QHeaderView::section:hover { color: @text; }
QHeaderView::down-arrow { image: asset(chevron-down.svg); width: 9px; height: 9px; }
QHeaderView::up-arrow { image: asset(chevron-up.svg); width: 9px; height: 9px; }
QTableCornerButton::section { background: @surface; border: none; }

/* ---- tabs ------------------------------------------------------------ */

QTabWidget::pane { border: none; border-top: 1px solid @line; top: -1px; }
QTabBar { background: transparent; }
QTabBar::tab {
    background: transparent; color: @text-2;
    border: none; border-bottom: 2px solid transparent;
    padding: 8px 14px; margin-right: 4px;
}
QTabBar::tab:hover { color: @text; }
QTabBar::tab:selected { color: @text; border-bottom-color: @accent; }
QTabBar::tab:disabled { color: @text-off; }

/* ---- menus ----------------------------------------------------------- */

QMenu {
    background: @overlay; color: @text; border: 1px solid @border;
    border-radius: 8px; padding: 4px;
}
QMenu::item { padding: 6px 24px 6px 12px; border-radius: 5px; }
QMenu::item:selected { background: @hover; }
QMenu::item:disabled { color: @text-off; }
QMenu::separator { height: 1px; background: @line; margin: 4px 6px; }

/* ---- scrolling and splitting ----------------------------------------- */

QScrollArea { background: transparent; border: none; }
QScrollBar:vertical {
    background: transparent; width: 12px; margin: 2px 2px 2px 0px;
}
QScrollBar:horizontal {
    background: transparent; height: 12px; margin: 0px 2px 2px 2px;
}
QScrollBar::handle:vertical {
    background: @border; border-radius: 4px; min-height: 32px; margin: 0px 2px;
}
QScrollBar::handle:horizontal {
    background: @border; border-radius: 4px; min-width: 32px; margin: 2px 0px;
}
QScrollBar::handle:hover { background: @border-strong; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; border: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: @accent-soft; }
QSplitter::handle:horizontal { width: 6px; }
QSplitter::handle:vertical { height: 6px; }
""")
    + SPIN_ARROWS
)


def apply(app: QApplication | None = None) -> None:
    """Give the application its look. Safe to call more than once."""
    app = app or QApplication.instance()
    if app is None or app.property("betterTheme"):
        return
    if "fusion" in {key.lower() for key in QStyleFactory.keys()}:  # noqa: SIM118
        app.setStyle("Fusion")
    app.setPalette(palette())
    font = QFont()
    font.setFamilies([*TEXT_FAMILIES, *ICON_FAMILIES])
    font.setPixelSize(BASE_PX)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)
    app.setStyleSheet(APP_STYLE)
    app.setProperty("betterTheme", True)


__all__ = [
    "APP_STYLE",
    "BASE_PX",
    "C",
    "ICON_FAMILIES",
    "MONO_FAMILIES",
    "SPIN_ARROWS",
    "TEXT_FAMILIES",
    "TIP_WIDTH_PX",
    "TOKENS",
    "apply",
    "hover_text",
    "icon",
    "mono_font",
    "palette",
    "qss",
    "set_role",
    "set_state",
    "wrap_lines",
]
