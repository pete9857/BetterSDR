"""The listening screen's word that the channel is a trunked system's control channel.

Somebody who tunes to a control channel by hand hears a harsh, unchanging
buzz, and nothing on the listening screen would otherwise say that it is the
busiest channel of a radio system this app can read. The engine recognises
one for itself (`p25.ControlWatch`), and this is what the screen says when it
has: a compact version of the Trunked screen's header - who the system is,
whether anybody is talking, how well it reads - and the way there.

It sits where the pager log does, at the foot of the control column, for the
reason the pager log gives: it appears only when the finding is real, and
the moment it appears is itself the finding. A panel that came and went on
every narrow FM channel would teach a beginner to ignore that part of the
screen.

The words are plain functions at the top, tested without a window, like the
aircraft card's and the Trunked page's.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...decode.p25 import P25State
from ..learn import has
from ..levels import Level
from ..theme import qss
from .help import HelpButton
from .trunkcard import system_title

TITLE = "Trunked radio control channel"
TOPIC = "control-channel"
EXPLAIN = (
    "What you can hear is data, not anybody talking: a trunked radio system "
    "announcing each call here and sending it to another frequency. The "
    "Trunked screen reads it, shows who is talking, and can play the calls."
)
OPEN = "Open on the Trunked screen"

NOTICE_STYLE = qss("""
QWidget#trunkNotice { background: @surface; border-top: 1px solid @line; }
QLabel#noticeTitle { color: @text; font-size: 13px; font-weight: 600; }
QLabel#noticeSystem { color: @text; font-size: 12px; font-weight: 600; }
QLabel#noticeText { color: @text-2; font-size: 12px; }
QPushButton#noticeOpen {
    background: @accent; color: @on-accent; border: 1px solid @accent;
    padding: 5px 14px; font-weight: 600;
}
QPushButton#noticeOpen:hover { background: @accent-hover; border-color: @accent-hover; }
""")


def system_line(state: P25State, level: Level) -> str:
    """Who the system is, as the Trunked screen's header says it."""
    return system_title(state, level) or "Reading who the system is..."


def activity_line(state: P25State, level: Level) -> str:
    """Whether anybody is talking, and from Standard how well the channel reads.

    The calls are the reason to go to the Trunked screen, so they lead.
    The share of messages read whole is the number that moves when the
    aerial does, and the Trunked screen shows it from Standard too.
    """
    if state.frames == 0:
        return ""
    calls = len(state.calls)
    if calls == 0:
        talking = "Nobody talking at the moment"
    elif calls == 1:
        talking = "1 call in progress"
    else:
        talking = f"{calls} calls in progress"
    if level < Level.STANDARD:
        return talking
    return f"{talking}   ·   {state.quality * 100:.0f}% of messages read whole"


class TrunkNotice(QWidget):
    """A control channel being listened to: who it is, and Open on the Trunked screen."""

    openRequested = QtSignal(float)
    helpRequested = QtSignal(str)

    def __init__(
        self, level: Level = Level.SIMPLE, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.level = level
        self._center_hz = 0.0
        self._state: P25State | None = None
        self._build()
        self.setVisible(False)

    def _build(self) -> None:
        self.setObjectName("trunkNotice")
        self.setStyleSheet(NOTICE_STYLE)
        # A plain QWidget paints no stylesheet background unless asked.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 8, 10)
        outer.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(4)
        title = QLabel(TITLE)
        title.setObjectName("noticeTitle")
        head.addWidget(title)
        if has(TOPIC):
            help_button = HelpButton(TOPIC)
            help_button.helpRequested.connect(self.helpRequested.emit)
            head.addWidget(help_button)
        head.addStretch(1)
        outer.addLayout(head)

        self.system = QLabel("")
        self.system.setObjectName("noticeSystem")
        self.system.setWordWrap(True)
        outer.addWidget(self.system)
        self.activity = QLabel("")
        self.activity.setObjectName("noticeText")
        self.activity.setWordWrap(True)
        outer.addWidget(self.activity)
        self.explain = QLabel(EXPLAIN)
        self.explain.setObjectName("noticeText")
        self.explain.setWordWrap(True)
        outer.addWidget(self.explain)

        row = QHBoxLayout()
        row.setContentsMargins(0, 4, 0, 0)
        self.open_button = QPushButton(OPEN)
        self.open_button.setObjectName("noticeOpen")
        self.open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_button.setToolTip(
            "Read this control channel on the Trunked screen, which lists who is "
            "talking and can play the calls. What you were listening to here "
            "goes quiet while it does."
        )
        self.open_button.clicked.connect(self._open_clicked)
        row.addWidget(self.open_button)
        row.addStretch(1)
        outer.addLayout(row)

    def set_level(self, level: Level) -> None:
        self.level = level
        if self._state is not None:
            self._show(self._state)

    def update_state(self, state: P25State | None, center_hz: float) -> None:
        """What the engine's watch has found on the channel being listened to."""
        self._center_hz = float(center_hz)
        self._state = state
        if state is None:
            if not self.isHidden():
                self.setVisible(False)
            return
        self._show(state)
        if self.isHidden():
            self.setVisible(True)

    def _show(self, state: P25State) -> None:
        system = system_line(state, self.level)
        if self.system.text() != system:
            self.system.setText(system)
        activity = activity_line(state, self.level)
        if self.activity.text() != activity:
            self.activity.setText(activity)
        self.activity.setVisible(bool(activity))

    def _open_clicked(self) -> None:
        if self._center_hz > 0:
            self.openRequested.emit(self._center_hz)


__all__ = [
    "EXPLAIN",
    "OPEN",
    "TITLE",
    "TrunkNotice",
    "activity_line",
    "system_line",
]
