"""A one-line label that shortens itself rather than widening what holds it.

A `QLabel` that does not wrap asks for the whole width of its text as its
minimum, so one long line on one card decides how narrow every column of
cards may be: "Trunked radio control channel · 854.4875 MHz · Strong" is
330 px on its own, and a laptop at 150% scaling has 1144 px for the whole
list. This one asks only for a few characters, takes whatever width the
layout gives it, and ends in an ellipsis when that is not enough, with the
whole line in its tooltip. Its size hint is still the whole text, so where
there is room, the room is used.

`ClampedLabel` is the same bargain for a few lines of prose rather than one:
wrapped, held to a fixed number of lines, the last ending in "…".

`PhraseLabel` is a line made of separate facts - "4,450 ft, descending ·
187 kt · heading south-west (205°)" - that wraps *between* them. Word
wrapping broke such a line after a separator, leaving a "·" hanging at the
end of the first line and half a heading on the second (Amendment 27,
step 4).
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics, QFontMetricsF, QTextLayout
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from ..theme import hover_text

# The narrowest it will go: enough for a letter or two and the ellipsis.
MIN_CHARS = "Wi…"


class ElidedLabel(QLabel):
    """Plain text on one line, cut with an ellipsis to the width it is given."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setText(text)

    # Overridden so a caller sets and reads the whole line, never the cut one.
    def setText(self, text: str) -> None:  # noqa: N802 - Qt's name
        text = text or ""
        if text == self._full and super().text():
            return
        self._full = text
        self.updateGeometry()
        self._fit()

    def text(self) -> str:
        return self._full

    @property
    def elided(self) -> bool:
        """Whether the line on screen is shorter than the one it was given."""
        return super().text() != self._full

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        metrics = self.fontMetrics()
        # The hint's overhead beyond its own text - padding, margins, a
        # stylesheet's border - carried over to the whole line.
        overhead = hint.width() - metrics.horizontalAdvance(super().text())
        # Measured to the fraction and rounded up. The whole-pixel advance
        # rounds to nearest, and `elidedText` measures the fraction, so a
        # title 129.4 px long was given 129 and cut: "United Airlines 3…"
        # with room to spare beside it.
        whole = math.ceil(QFontMetricsF(self.font()).horizontalAdvance(self._full))
        return QSize(whole + max(overhead, 0), hint.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(self.fontMetrics().horizontalAdvance(MIN_CHARS), hint.height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        # A stylesheet sets the font at polish, after the text was first cut.
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.updateGeometry()
            self._fit()

    def _fit(self) -> None:
        width = max(0, self.contentsRect().width())
        shown = self.fontMetrics().elidedText(
            self._full, Qt.TextElideMode.ElideRight, width
        )
        if shown != super().text():
            super().setText(shown)
        self.setToolTip(hover_text(self._full if shown != self._full else ""))


def clamp_lines(text: str, font: QFont, width: int, lines: int) -> list[str]:
    """`text` wrapped to `width` pixels, at most `lines` lines of it.

    The last line kept ends in "…" when there was more. Laid out here and
    handed to the label as separate lines, rather than left to the label's
    own word wrap, so the label cannot break a line somewhere else and grow
    a third one.
    """
    text = " ".join(str(text).split())
    if not text or width <= 0 or lines <= 0:
        return [text] if text else []
    layout = QTextLayout(text, font)
    layout.beginLayout()
    spans: list[tuple[int, int]] = []
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(float(width))
        spans.append((line.textStart(), line.textLength()))
    layout.endLayout()
    kept = [text[start : start + length].strip() for start, length in spans[:lines]]
    if len(spans) > lines:
        rest = text[spans[lines - 1][0] :]
        kept[-1] = QFontMetrics(font).elidedText(
            rest, Qt.TextElideMode.ElideRight, width
        )
    return kept


class ClampedLabel(QLabel):
    """Wrapped text held to a fixed number of lines, the last cut with "…".

    The height is that many lines whatever the text, so a short description
    and a long one leave whatever is under the label in the same place - the
    band's description used to wrap to three lines on a small window and push
    the spectrum down the screen with it. The whole text is in the tooltip
    whenever any of it was cut.
    """

    def __init__(self, lines: int = 2, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lines = max(1, int(lines))
        self._full = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(False)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._fit_height()

    def setText(self, text: str) -> None:  # noqa: N802 - Qt's name
        self._full = text or ""
        self._fit()

    def text(self) -> str:
        return self._full

    @property
    def clamped(self) -> bool:
        """Whether any of the text is out of sight."""
        return self.toolTip() != ""

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.fontMetrics().horizontalAdvance(MIN_CHARS), self.height())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.fontMetrics().horizontalAdvance(self._full), self.height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit_height()
            self._fit()

    def _fit_height(self) -> None:
        margins = self.contentsMargins()
        self.setFixedHeight(
            self.fontMetrics().lineSpacing() * self._lines
            + margins.top()
            + margins.bottom()
        )

    def _fit(self) -> None:
        shown = clamp_lines(
            self._full, self.font(), self.contentsRect().width(), self._lines
        )
        text = "\n".join(shown)
        if text != super().text():
            super().setText(text)
        whole = " ".join(self._full.split())
        self.setToolTip(hover_text(whole if " ".join(text.split()) != whole else ""))


def pack_phrases(
    phrases: tuple[str, ...] | list[str], font: QFont, width: int, separator: str
) -> list[str]:
    """The phrases joined into as few lines as fit `width`, broken between them.

    A phrase wider than the width has a line of its own, and is not broken.
    Measured to the fraction, as `ElidedLabel` learned to be.
    """
    metrics = QFontMetricsF(font)
    lines: list[str] = []
    current = ""
    for phrase in phrases:
        if not phrase:
            continue
        candidate = phrase if not current else current + separator + phrase
        if current and metrics.horizontalAdvance(candidate) > width:
            lines.append(current)
            current = phrase
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


class PhraseLabel(QLabel):
    """Facts on one line where they fit, and one line between facts where not."""

    def __init__(self, separator: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._separator = separator
        self._phrases: tuple[str, ...] = ()
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
        self.setSizePolicy(policy)

    def set_phrases(self, phrases: tuple[str, ...] | list[str]) -> None:
        phrases = tuple(phrase for phrase in phrases if phrase)
        if phrases == self._phrases:
            return
        self._phrases = phrases
        self._fit()
        self.updateGeometry()

    @property
    def phrases(self) -> tuple[str, ...]:
        return self._phrases

    def text(self) -> str:
        """The facts as one line, however they are drawn."""
        return self._separator.join(self._phrases)

    def _lines(self, width: int) -> list[str]:
        return pack_phrases(self._phrases, self.font(), width, self._separator)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        margins = self.contentsMargins()
        inner = width - margins.left() - margins.right()
        lines = max(1, len(self._lines(inner)))
        return lines * self.fontMetrics().lineSpacing() + margins.top() + margins.bottom()

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetricsF(self.font())
        width = math.ceil(metrics.horizontalAdvance(self.text()))
        return QSize(width, self.fontMetrics().lineSpacing())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        # The widest single fact: narrower than that, one would be cut.
        metrics = QFontMetricsF(self.font())
        widest = max((metrics.horizontalAdvance(p) for p in self._phrases), default=0)
        return QSize(math.ceil(widest), self.fontMetrics().lineSpacing())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit()
            self.updateGeometry()

    def _fit(self) -> None:
        width = self.contentsRect().width()
        shown = "\n".join(self._lines(width if width > 0 else 1 << 20))
        if shown != super().text():
            super().setText(shown)


__all__ = [
    "ClampedLabel",
    "ElidedLabel",
    "PhraseLabel",
    "clamp_lines",
    "pack_phrases",
]
