"""Tests that a spin box's up arrow is above its down arrow, on every page.

One of the few test files that build widgets, because the fault is in where Qt
puts two buttons and nothing short of asking Qt can see it. Left to itself - with
no stylesheet at all, or with one that styles the box - the Windows 11 style
lays the arrows out side by side, up to the left of down, so a click in the
top right corner of the box steps the wrong way or does nothing. The control
column stacked them long ago (`panel.SPIN_ARROWS`); the trunked screen's
frequency box was styled on its own and was reported, on hardware, as an up
button that did not work.

So each page's own stylesheet is put round a box, under the application
stylesheet every window now runs with (`theme.APP_STYLE`, which styles every
spin box in the app), and the box is clicked where a person aims: the
corners, and a little in from the edge. The application sheet alone is one
of the cases, because most pages no longer style a spin box at all.
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDoubleSpinBox,
    QStyleFactory,
    QVBoxLayout,
    QWidget,
)

from bettersdr.ui import recordings, theme, trunk_view
from bettersdr.ui.widgets import panel

SHEETS = {
    "application only": "",
    "control column": panel.PANEL_STYLE,
    "trunked": trunk_view.VIEW_STYLE,
    "recordings": recordings.VIEW_STYLE,
}
UI_DIR = Path(trunk_view.__file__).parent
STEP = 0.00625
START = 854.4875


@pytest.fixture(scope="module")
def app():
    """The application, wearing the stylesheet every real window has."""
    app = QApplication.instance() or QApplication([])
    previous = app.styleSheet()
    app.setStyleSheet(theme.APP_STYLE)
    yield app
    app.setStyleSheet(previous)


@pytest.fixture(params=["windows11", "Fusion"])
def style(app: QApplication, request: pytest.FixtureRequest):
    """Windows 11 is where it went wrong; Fusion is what other machines get."""
    # A list of names, not a mapping, whatever the rule takes `.keys()` for.
    available = {key.lower() for key in QStyleFactory.keys()}  # noqa: SIM118
    if request.param.lower() not in available:
        pytest.skip(f"no {request.param} style on this machine")
    previous = app.style().name()
    app.setStyle(request.param)
    yield request.param
    app.setStyle(previous)


def _clicked(app: QApplication, sheet: str, where) -> int:
    """How many steps a click at `where(width, height)` moved a styled box."""
    host = QWidget()
    host.setStyleSheet(sheet)
    layout = QVBoxLayout(host)
    box = QDoubleSpinBox()
    box.setDecimals(5)
    box.setRange(25.0, 1766.0)
    box.setSingleStep(STEP)
    box.setMinimumWidth(150)
    box.setValue(START)
    layout.addWidget(box)
    host.resize(300, 80)
    host.show()
    app.processEvents()
    try:
        point = QPoint(*where(box.width(), box.height()))
        left, plain = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        QTest.mouseClick(box, left, plain, point)
        app.processEvents()
        return round((box.value() - START) / STEP)
    finally:
        host.close()
        host.deleteLater()


UP = {
    "the top right corner": lambda w, h: (w - 3, 3),
    "a little in from the edge, high": lambda w, h: (w - 9, h // 4),
}
DOWN = {
    "the bottom right corner": lambda w, h: (w - 3, h - 3),
    "a little in from the edge, low": lambda w, h: (w - 9, 3 * h // 4),
}


@pytest.mark.parametrize("page", SHEETS)
@pytest.mark.parametrize("aim", UP)
def test_the_top_of_the_arrows_steps_up(app, style, page, aim):
    assert _clicked(app, SHEETS[page], UP[aim]) == 1


@pytest.mark.parametrize("page", SHEETS)
@pytest.mark.parametrize("aim", DOWN)
def test_the_bottom_of_the_arrows_steps_down(app, style, page, aim):
    assert _clicked(app, SHEETS[page], DOWN[aim]) == -1


def test_every_page_that_styles_a_spin_box_stacks_its_arrows():
    """Read from the source, so a fourth page cannot forget it unseen."""
    for path in UI_DIR.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if "QDoubleSpinBox {" in source or "QSpinBox {" in source:
            assert "SPIN_ARROWS" in source, path.name
