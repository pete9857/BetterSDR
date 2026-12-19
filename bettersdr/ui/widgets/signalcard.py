"""One found signal, as a card in the discovery list.

This is the screen the whole project is arguing for, so the card has to do
three things at once: say what the signal is in words a beginner already
knows, let them hear it in one click, and - the part that separates this from
a scanner plugin - show its reasoning when asked. The "What is this?" expander
is not a debugging aid; it is how somebody learns what a band plan is without
being told they are being taught.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...scan.classifier import Signal, Strength
from ..theme import C, qss
from .icons import glyph

BARS = 4
BAR_ON = QColor(C.ACCENT)
BAR_OFF = QColor(C.BORDER)

# What a card offers in place of Listen when the channel is a trunked system's
# control channel: the listening screen would play a buzz, and the Trunked
# screen is where that channel means something. Shared with the monitor's card.
OPEN_SYSTEM = "Open system"
OPEN_SYSTEM_TIP = (
    "Read this control channel on the Trunked screen: who is talking, on which "
    "talkgroup, and - with voice set up - the calls themselves."
)


def fit_both_labels(button: QPushButton) -> None:
    """Wide enough for Open system whichever it says, so the bars line up.

    A list of cards is read down the right-hand edge, and a button that is
    wider on some cards than others walks the strength bars in and out. The
    monitor's card also changes its label in place, which would move them.
    Measured from the font, with the stylesheet's padding and a bold face's
    extra on top, because the sheet is not applied until the card is shown.
    """
    metrics = button.fontMetrics()
    text = max(metrics.horizontalAdvance(label) for label in (OPEN_SYSTEM, "Listen"))
    button.setMinimumWidth(text + 2 * 18 + 14)


CARD_STYLE = qss("""
QFrame#card { background: @surface; border: 1px solid @line; border-radius: 10px; }
QFrame#card:hover { border-color: @border; }
QLabel#cardIcon {
    background: @field; color: @accent-text; border-radius: 10px;
    min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px;
    font-size: 20px; qproperty-alignment: AlignCenter;
}
QLabel#cardTitle { color: @text; font-size: 15px; font-weight: 600; }
QLabel#cardWhere { color: @text-2; font-size: 12px; }
QLabel#cardWhy { color: @text-3; font-size: 12px; }
QLabel#cardAbout { color: @text-2; font-size: 12px; }
QLabel#cardHd {
    color: @accent-text; background: @accent-soft; border: 1px solid @accent-line;
    border-radius: 4px; padding: 0px 6px; font-size: 10px; font-weight: 700;
}
QLabel#cardGuess {
    color: @warn; background: @warn-soft; border: 1px solid @warn-line;
    border-radius: 4px; padding: 0px 6px; font-size: 10px; font-weight: 700;
}
QPushButton#listen {
    background: @accent; color: @on-accent; border: 1px solid @accent;
    padding: 6px 18px; font-weight: 600;
}
QPushButton#listen:hover { background: @accent-hover; border-color: @accent-hover; }
QPushButton#explain {
    background: transparent; color: @text-3; border: none;
    padding: 0px; text-align: left; font-size: 12px; min-height: 0px;
}
QPushButton#explain:hover { color: @accent-text; }
""")


class StrengthBars(QWidget):
    """Four bars, the way every phone shows signal strength."""

    def __init__(self, strength: Strength, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._strength = strength
        self.setFixedSize(30, 22)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setToolTip(f"{strength.label} signal")

    def set_strength(self, strength: Strength) -> None:
        self._strength = strength
        self.setToolTip(f"{strength.label} signal")
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        width = self.width() / (BARS * 1.6)
        gap = width * 0.6
        for index in range(BARS):
            # Rising heights, so strength reads at a glance without the label.
            height = self.height() * (0.3 + 0.7 * (index + 1) / BARS)
            lit = index < int(self._strength)
            painter.fillRect(
                QRectF(
                    index * (width + gap),
                    self.height() - height,
                    width,
                    height,
                ),
                BAR_ON if lit else BAR_OFF,
            )


class SignalCard(QFrame):
    """One signal: what it is, how strong, and a button to hear it.

    Or, for a trunked system's control channel, a button to open the system:
    `trunkRequested` carries the frequency, and where it goes is the main
    window's business, as it is for Listen.
    """

    listenRequested = QtSignal(object)
    trunkRequested = QtSignal(float)

    def __init__(self, signal: Signal, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.signal = signal
        self.setObjectName("card")
        self.setStyleSheet(CARD_STYLE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(6)
        outer.addLayout(self._row(signal))

        self.about = QLabel(
            f"{signal.description}\n\nWhy we think so: {signal.explanation}"
        )
        self.about.setObjectName("cardAbout")
        self.about.setWordWrap(True)
        self.about.setVisible(False)

        self.explain = QPushButton("What is this?")
        self.explain.setObjectName("explain")
        self.explain.setCursor(Qt.CursorShape.PointingHandCursor)
        self.explain.clicked.connect(self._toggle)
        outer.addWidget(self.explain)
        outer.addWidget(self.about)

    def _row(self, signal: Signal) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)

        icon = QLabel(glyph(signal.icon))
        icon.setObjectName("cardIcon")
        icon.setFixedWidth(34)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(icon)

        text = QVBoxLayout()
        text.setSpacing(1)
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        title = QLabel(signal.label)
        title.setObjectName("cardTitle")
        title_row.addWidget(title)
        if signal.hd is not None and signal.hd.present:
            badge = QLabel("HD")
            badge.setObjectName("cardHd")
            badge.setToolTip(signal.hd.summary)
            title_row.addWidget(badge)
        if not signal.certain:
            # Said out loud rather than hidden in the confidence number. An
            # honest "not sure" costs nothing; a confident wrong answer costs
            # the user's trust in every other line on the screen.
            guess = QLabel("BEST GUESS")
            guess.setObjectName("cardGuess")
            guess.setToolTip(signal.explanation)
            title_row.addWidget(guess)
        title_row.addStretch(1)
        text.addLayout(title_row)

        where = QLabel(f"{signal.display_frequency}  -  {signal.strength.label}")
        where.setObjectName("cardWhere")
        text.addWidget(where)
        row.addLayout(text, 1)

        row.addWidget(StrengthBars(signal.strength))

        self.listen = QPushButton("Listen")
        self.listen.setObjectName("listen")
        self.listen.setCursor(Qt.CursorShape.PointingHandCursor)
        fit_both_labels(self.listen)
        if signal.trunk_control:
            self.listen.setText(OPEN_SYSTEM)
            self.listen.setToolTip(OPEN_SYSTEM_TIP)
        self.listen.clicked.connect(self._listen_clicked)
        row.addWidget(self.listen)
        return row

    def _listen_clicked(self) -> None:
        if self.signal.trunk_control:
            self.trunkRequested.emit(float(self.signal.frequency_hz))
        else:
            self.listenRequested.emit(self.signal)

    def _toggle(self) -> None:
        showing = not self.about.isVisible()
        self.about.setVisible(showing)
        self.explain.setText("Hide" if showing else "What is this?")


__all__ = [
    "OPEN_SYSTEM",
    "OPEN_SYSTEM_TIP",
    "SignalCard",
    "StrengthBars",
    "fit_both_labels",
]
