"""One found signal, as a card in the discovery list.

This is the screen the whole project is arguing for, so the card has to do
three things at once: say what the signal is in words a beginner already
knows, let them hear it in one click, and - the part that separates this from
a scanner plugin - show its reasoning when asked. The "What is this?" expander
is not a debugging aid; it is how somebody learns what a band plan is without
being told they are being taught.

**The title is what the signal is called, not what kind it is.** Fifty cards
all titled "FM Radio" is a list nobody can find anything in, so the title is
a name where one is known - the user's, the station's own, or the channel's
in the band plan (`results.known_name`) - and otherwise the frequency. The
kind moves to the line under it, with the frequency and the strength.

**The whole card is the button.** Clicking anywhere on it listens (or, on a
trunked system's control channel, opens the system). Its Listen button is a
dim ▶ at rest and lights up only on the card under the pointer, the one with
the keyboard's focus, or the one last picked - so the list is not fifty
bright buttons shouting at once, and every card still shows it does
something. `PickCard` is all of that, shared with the monitor's card.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...scan.classifier import Signal, Strength
from ..theme import C, hover_text, qss, set_role, set_state
from .elided import ElidedLabel
from .icons import glyph

BARS = 4
BAR_ON = QColor(C.ACCENT)
BAR_OFF = QColor(C.BORDER)

# Between the parts of a card's second line.
SEP = "  ·  "

LISTEN = "Listen"
# What a card offers in place of Listen when the channel is a trunked system's
# control channel: the listening screen would play a buzz, and the Trunked
# screen is where that channel means something. Shared with the monitor's card.
OPEN_SYSTEM = "Open system"
OPEN_SYSTEM_TIP = (
    "Read this control channel on the Trunked screen: who is talking, on which "
    "talkgroup, and - with voice set up - the calls themselves."
)
LISTEN_TIP = "Tune the radio here and go to the listening screen."


def action_label(control: bool, active: bool) -> str:
    """What a card's button says: a glyph at rest, the words when it is lit."""
    icon = glyph("open" if control else "play")
    if not active:
        return icon
    return f"{icon}  {OPEN_SYSTEM if control else LISTEN}"


def card_text(
    signal: Signal, name: str = "", kind: str | None = None, *extra: str
) -> tuple[str, str]:
    """A card's two lines: what to call it, and what it is.

    With a name, the second line carries the frequency, because somebody
    picking "Channel 19" out of a list still wants to know where it is.
    Without one the frequency *is* the title and is not said twice.
    """
    kind = kind or signal.label
    strength = signal.strength.label
    if name:
        parts = (kind, signal.display_frequency, strength, *extra)
        return name, SEP.join(parts)
    return signal.display_frequency, SEP.join((kind, strength, *extra))


def fit_both_labels(button: QPushButton) -> None:
    """Wide enough for the lit label whichever it says, so the bars line up.

    A list of cards is read down the right-hand edge, and a button that is
    wider on some cards than others, or wider lit than at rest, walks the
    strength bars in and out. Measured from the font with the stylesheet's
    padding and a bold face's extra on top, because the sheet is not applied
    until the card is shown.
    """
    font = QFont(button.font())
    font.setWeight(QFont.Weight.DemiBold)
    metrics = QFontMetrics(font)
    text = max(
        metrics.horizontalAdvance(action_label(control, True))
        for control in (False, True)
    )
    button.setMinimumWidth(text + 2 * 14 + 8)


CARD_STYLE = qss("""
QFrame#card { background: @surface; border: 1px solid @line; border-radius: 10px; }
QFrame#card:hover { border-color: @border-strong; }
QFrame#card[selected="true"] { border-color: @accent-line; }
QFrame#card:focus { border-color: @accent; }
QFrame#card[playing="true"] { border-color: @good; background: @good-soft; }
QLabel#cardIcon {
    background: @field; color: @accent-text; border-radius: 10px;
    min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px;
    font-size: 20px; qproperty-alignment: AlignCenter;
}
QLabel#cardTitle { color: @text; font-size: 15px; font-weight: 600; }
QLabel#cardKind { color: @text-2; font-size: 12px; }
QLabel#cardBusy { color: @text-3; font-size: 12px; }
QLabel#cardAbout { color: @text-2; font-size: 12px; }
QLabel#cardHd {
    color: @accent-text; background: @accent-soft; border: 1px solid @accent-line;
    border-radius: 4px; padding: 0px 6px; font-size: 10px; font-weight: 700;
}
QLabel#cardGuess {
    color: @warn; background: @warn-soft; border: 1px solid @warn-line;
    border-radius: 4px; padding: 0px 6px; font-size: 10px; font-weight: 700;
}
QLabel#cardPlaying {
    color: @on-accent; background: @good; border: 1px solid @good;
    border-radius: 4px; padding: 0px 6px; font-size: 10px; font-weight: 700;
}
QLabel#cardSkipped {
    color: @text-3; background: transparent; border: 1px solid @border;
    border-radius: 4px; padding: 0px 6px; font-size: 10px; font-weight: 700;
}
QPushButton#act { padding: 6px 14px; }
QPushButton#minor {
    background: transparent; color: @text-2; border: 1px solid @border;
    padding: 4px 10px; min-height: 18px;
}
QPushButton#minor:hover {
    background: @field; color: @text; border-color: @border-strong;
}
QPushButton#minor:checked {
    background: @accent-soft; color: @accent-text; border-color: @accent;
}
QPushButton#act[role="subtle"] { color: @text-3; text-align: right; }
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
        self.setToolTip(hover_text(f"{strength.label} signal"))

    def set_strength(self, strength: Strength) -> None:
        if strength == self._strength:
            return
        self._strength = strength
        self.setToolTip(hover_text(f"{strength.label} signal"))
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


class PickCard(QFrame):
    """A card that is picked by clicking it: the frame both lists share.

    The icon, a column of text (a title row, the kind line ending in "What
    is this?", room for more), the strength bars and a row of buttons ending in
    the one that listens; the explanation opens underneath, across the text
    and the buttons, so opening it moves nothing that was already there.
    `picked` says which frequency was chosen before `listenRequested` or
    `trunkRequested` says what to do with it, so the list can mark the card
    it came from.
    """

    listenRequested = QtSignal(object)
    trunkRequested = QtSignal(float)
    picked = QtSignal(float)

    def __init__(self, signal: Signal, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.setStyleSheet(CARD_STYLE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._hovered = False
        self._focused = False
        self._selected = False
        self._pressed = False
        self._active: bool | None = None
        self._control = signal.trunk_control

        grid = QGridLayout(self)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)

        self.icon = QLabel(glyph(signal.icon))
        self.icon.setObjectName("cardIcon")
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(self.icon, 0, 0, Qt.AlignmentFlag.AlignVCenter)

        self.text_column = QVBoxLayout()
        self.text_column.setSpacing(2)
        self.title_row = QHBoxLayout()
        self.title_row.setSpacing(6)
        self.title = ElidedLabel()
        self.title.setObjectName("cardTitle")
        self.title_row.addWidget(self.title)
        self.text_column.addLayout(self.title_row)
        # The kind, and "What is this?" at the end of the same line: a line
        # of its own made every card a third taller, which on a laptop is a
        # row of cards fewer on the screen. The kind gives way first.
        kind_row = QHBoxLayout()
        kind_row.setSpacing(14)
        self.kind = ElidedLabel()
        self.kind.setObjectName("cardKind")
        kind_row.addWidget(self.kind)
        self.explain = QPushButton("What is this?")
        self.explain.setObjectName("explain")
        self.explain.setCursor(Qt.CursorShape.PointingHandCursor)
        self.explain.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.explain.clicked.connect(self._toggle)
        kind_row.addWidget(self.explain)
        kind_row.addStretch(1)
        self.text_column.addLayout(kind_row)
        # Lines a subclass adds go here, under the kind.
        self.extra = QVBoxLayout()
        self.extra.setSpacing(2)
        self.text_column.addLayout(self.extra)
        grid.addLayout(self.text_column, 0, 1)

        self.bars = StrengthBars(signal.strength)
        grid.addWidget(self.bars, 0, 2, Qt.AlignmentFlag.AlignVCenter)

        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        self.act = QPushButton()
        self.act.setObjectName("act")
        self.act.setCursor(Qt.CursorShape.PointingHandCursor)
        # The card takes the keyboard, so Tab does not stop twice per card.
        self.act.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        fit_both_labels(self.act)
        self.act.clicked.connect(self.activate)
        self.actions.addWidget(self.act)
        grid.addLayout(self.actions, 0, 3, Qt.AlignmentFlag.AlignVCenter)

        self.about = QLabel("")
        self.about.setObjectName("cardAbout")
        self.about.setWordWrap(True)
        self.about.setVisible(False)
        grid.addWidget(self.about, 1, 1, 1, 3)
        grid.setColumnStretch(1, 1)

        self.set_control(self._control)
        self._refresh()

    # -- what a subclass says ----------------------------------------------

    def current_signal(self) -> Signal:
        raise NotImplementedError

    @property
    def frequency_hz(self) -> float:
        return float(self.current_signal().frequency_hz)

    def set_control(self, control: bool) -> None:
        """Listen, or Open system: decided by the channel's own frames."""
        self._control = bool(control)
        self.act.setToolTip(hover_text(OPEN_SYSTEM_TIP if self._control else LISTEN_TIP))
        self.act.setText(action_label(self._control, bool(self._active)))

    def set_selected(self, selected: bool) -> None:
        """Mark this as the card last picked from the list."""
        self._selected = bool(selected)
        set_state(self, "selected", "true" if self._selected else "false")
        self._refresh()

    @property
    def selected(self) -> bool:
        return self._selected

    @property
    def lit(self) -> bool:
        """Whether its button is showing as Listen rather than a dim glyph."""
        return bool(self._active)

    # -- picking -----------------------------------------------------------

    def activate(self) -> None:
        signal = self.current_signal()
        self.picked.emit(float(signal.frequency_hz))
        if signal.trunk_control:
            self.trunkRequested.emit(float(signal.frequency_hz))
        else:
            self.listenRequested.emit(signal)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        pressed, self._pressed = self._pressed, False
        where = event.position().toPoint()
        if (
            pressed
            and event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(where)
            and not self._in_explanation(where)
        ):
            event.accept()
            self.activate()
            return
        super().mouseReleaseEvent(event)

    def _in_explanation(self, where) -> bool:
        """A click on the open explanation is somebody reading it."""
        return self.about.isVisible() and self.about.geometry().contains(where)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self.activate()
            event.accept()
            return
        super().keyPressEvent(event)

    # -- lighting up -------------------------------------------------------

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self._refresh()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self._refresh()
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focused = True
        self._refresh()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._focused = False
        self._refresh()
        super().focusOutEvent(event)

    def _refresh(self) -> None:
        active = self._hovered or self._focused or self._selected
        if active == self._active:
            return
        self._active = active
        self.act.setText(action_label(self._control, active))
        set_role(self.act, "primary" if active else "subtle")

    def _toggle(self) -> None:
        showing = not self.about.isVisible()
        self.about.setVisible(showing)
        self.explain.setText("Hide" if showing else "What is this?")


class SignalCard(PickCard):
    """One signal from a sweep: what it is called, what it is, how strong.

    `name` is what `results.known_name` found for it, if anything; the card
    does not go looking, so it can be drawn and tested without a bookmark
    store or a history in sight.
    """

    def __init__(
        self, signal: Signal, name: str = "", parent: QWidget | None = None
    ) -> None:
        super().__init__(signal, parent)
        self.signal = signal
        title, kind = card_text(signal, name)
        self.title.setText(title)
        self.kind.setText(kind)
        if signal.hd is not None and signal.hd.present:
            badge = QLabel("HD")
            badge.setObjectName("cardHd")
            badge.setToolTip(hover_text(signal.hd.summary))
            self.title_row.addWidget(badge)
        if not signal.certain:
            # Said out loud rather than hidden in the confidence number. An
            # honest "not sure" costs nothing; a confident wrong answer costs
            # the user's trust in every other line on the screen.
            guess = QLabel("BEST GUESS")
            guess.setObjectName("cardGuess")
            guess.setToolTip(hover_text(signal.explanation))
            self.title_row.addWidget(guess)
        self.title_row.addStretch(1)
        self.about.setText(
            f"{signal.description}\n\nWhy we think so: {signal.explanation}"
        )

    def current_signal(self) -> Signal:
        return self.signal


__all__ = [
    "CARD_STYLE",
    "LISTEN",
    "OPEN_SYSTEM",
    "OPEN_SYSTEM_TIP",
    "SEP",
    "PickCard",
    "SignalCard",
    "StrengthBars",
    "action_label",
    "card_text",
    "fit_both_labels",
]
