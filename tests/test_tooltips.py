"""Hover text that reads as a tooltip, not as a line across the screen.

Qt draws a plain-text tooltip on one line however long it is, and wraps it
only once it is wider than the whole screen: on a 2560 px monitor the
Listen page's explanations ran 1400 px wide (2026-12-19). `theme.hover_text`
breaks them into lines of `TIP_WIDTH_PX`, and the last test here reads every
source file in `ui/` and fails one that sets a tooltip any other way - the
same bargain as `test_spin_arrows.py`, because the failure is invisible
until somebody hovers over the one control that was missed.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest
from PySide6.QtGui import QFontMetricsF
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

from bettersdr.core.bookmarks import BookmarkStore
from bettersdr.core.engine import Engine
from bettersdr.core.history import History
from bettersdr.ui import theme
from bettersdr.ui.levels import Level
from bettersdr.ui.listen_view import ListenView
from bettersdr.ui.theme import TIP_WIDTH_PX, hover_text, wrap_lines

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

UI = Path(theme.__file__).parent
# A literal this short cannot reach TIP_WIDTH_PX at the tooltip's 13 px,
# whose widest letters are about 7 px, so it may be set as it is.
SHORT_LITERAL = 50
LONG = (
    "Record until you stop it or it reaches the limits above. Songs are cut "
    "out afterwards, on the Recordings page, where they can be played back."
)


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


def _chars(text: str) -> float:
    return float(len(text))


def test_lines_are_broken_at_words_within_the_width():
    lines = wrap_lines("one two three four five six", 9, _chars)
    assert lines == ["one two", "three", "four five", "six"]
    assert all(len(line) <= 9 for line in lines)


def test_a_line_that_fits_is_left_exactly_as_written():
    text = "What does this mean?  -  Squelch"
    assert wrap_lines(text, 100, _chars) == [text]


def test_line_breaks_in_the_text_are_kept():
    assert wrap_lines("first\nsecond line here", 8, _chars) == [
        "first",
        "second",
        "line",
        "here",
    ]


def test_a_word_wider_than_the_line_stands_alone_rather_than_cut():
    path = "C:/Users/someone/Recordings/RR-2026-12-19-0830.mp3"
    assert wrap_lines(f"In {path} now", 20, _chars) == ["In", path, "now"]


def test_hover_text_wraps_to_the_tooltip_width(app):
    metrics = QFontMetricsF(QToolTip.font())
    assert metrics.horizontalAdvance(LONG) > TIP_WIDTH_PX
    wrapped = hover_text(LONG)
    assert wrapped.split() == LONG.split()
    assert len(wrapped.splitlines()) >= 2
    for line in wrapped.splitlines():
        assert metrics.horizontalAdvance(line) <= TIP_WIDTH_PX


def test_short_and_rich_hover_text_is_untouched(app):
    assert hover_text("Volume") == "Volume"
    assert hover_text("") == ""
    rich = f"<b>Bold</b> {LONG}"
    assert hover_text(rich) == rich


def test_no_tooltip_on_the_listen_page_runs_past_the_width(app):
    """Every tooltip the page sets as it is built, at the level with most."""
    view = ListenView(
        Engine(sample_rate=2_400_000),
        level=Level.EXPERT,
        bookmarks=BookmarkStore(),
        history=History(),
    )
    metrics = QFontMetricsF(QToolTip.font())
    widgets = [view, *view.findChildren(QWidget)]
    tips = {widget.toolTip() for widget in widgets} - {""}
    assert tips
    for tip in tips:
        for line in tip.splitlines():
            if " " in line.strip():
                assert metrics.horizontalAdvance(line) <= TIP_WIDTH_PX, line


# -- every tooltip in ui/ goes through hover_text ----------------------------


def _is_hover_text(node: ast.expr) -> bool:
    func = node.func if isinstance(node, ast.Call) else None
    return (isinstance(func, ast.Name) and func.id == "hover_text") or (
        isinstance(func, ast.Attribute) and func.attr == "hover_text"
    )


def _is_short_literal(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and len(node.value) <= SHORT_LITERAL
    )


def _tooltip_texts(tree: ast.AST):
    """(line, the expression a tooltip is set from) for every call that sets one."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        name = node.func.attr
        # QToolTip.showText(pos, text, ...) and setItemData(index, text, role)
        # both carry the text second.
        second = (name == "showText" and len(node.args) >= 2) or (
            name == "setItemData"
            and any(
                isinstance(arg, ast.Attribute) and arg.attr == "ToolTipRole"
                for arg in node.args
            )
        )
        if name in ("setToolTip", "setTabToolTip") and node.args:
            yield node.lineno, node.args[-1]
        elif second:
            yield node.lineno, node.args[1]


def test_every_tooltip_in_ui_goes_through_hover_text():
    offenders = []
    checked = 0
    for path in sorted(UI.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for line, text in _tooltip_texts(tree):
            checked += 1
            if not (_is_hover_text(text) or _is_short_literal(text)):
                offenders.append(f"{path.relative_to(UI)}:{line}")
    assert checked > 100
    assert not offenders, "set without theme.hover_text: " + ", ".join(offenders)
