"""The listening screen's way to hear a digital radio channel it has recognised.

The station panel says what a DMR channel is and who is talking on it. What
it cannot hold is a button, and the voice needs one the first time: the
decoder is dsd-neo, the program the Trunked page fetches on request, and the
listening screen offers the same fetch, with the same confirmation, where it
finds a digital channel and no decoder. This is that offer, and afterwards
the place that says why the decoder will not run if Windows refuses it.

It sits where the pager log and the control-channel notice do, at the foot of
the control column, and for their reason: it appears only when there is
something to do about it. Once the decoder runs it goes, and the panel is
all that is said.

The words are plain functions at the top, tested without a window, like the
Trunked page's.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core import plugins
from ...core.plugins import Installer, InstallState
from ...decode.dmrvoice import DmrStatus
from ..learn import has
from ..levels import Level
from ..theme import hover_text, qss
from .help import HelpButton
from .trunkcard import install_progress, install_prompt

TITLE = "Hear this digital channel"
TOPIC = "digital-voice"
SETUP = "Set up voice..."
OFFER = (
    "What you can hear is the coded signal, not the voices in it. BetterSDR "
    "can play them with dsd-neo, the free voice decoder the Trunked screen "
    "uses, which is not included: Set up voice says what it will download "
    "and asks before fetching it."
)

NOTICE_STYLE = qss("""
QWidget#digitalNotice { background: @surface; border-top: 1px solid @line; }
QLabel#noticeTitle { color: @text; font-size: 13px; font-weight: 600; }
QLabel#noticeText { color: @text-2; font-size: 12px; }
QPushButton#noticeOpen {
    background: @accent; color: @on-accent; border: 1px solid @accent;
    padding: 5px 14px; font-weight: 600;
}
QPushButton#noticeOpen:hover { background: @accent-hover; border-color: @accent-hover; }
QPushButton#noticeOpen:disabled {
    background: @field; border-color: @line; color: @text-off;
}
""")


def wanted(status: DmrStatus | None, install: InstallState) -> bool:
    """Whether there is anything for this box to offer or explain.

    A digital channel worth playing, with Play digital voice on, and either
    no decoder, an install under way or just failed, or a decoder that will
    not start. A control channel has nothing to play, and with the switch
    off the user has chosen the signal itself.
    """
    if status is None or not status.enabled or not status.reading.playable:
        return False
    if install.stage in ("checking", "ready", "installing", "failed"):
        return True
    if install.stage == "done" and install.message:
        return True
    return install.installed is None or bool(status.error)


def notice_text(status: DmrStatus | None, install: InstallState) -> str:
    """The sentence under the title: the offer, where the install is, or why not."""
    if install.stage == "checking":
        return "Asking GitHub for the newest version of the voice decoder..."
    if install.stage == "ready":
        return "Waiting for your answer..."
    if install.stage == "installing":
        return install_progress(install)
    if install.stage in ("failed", "done") and install.message:
        # Failed, or installed and Windows would not run it - in setup's own
        # words, which never suggest switching any protection off.
        return install.message
    if install.installed is None:
        return OFFER
    if status is not None and status.error:
        return status.error
    return ""


class DigitalNotice(QWidget):
    """A digital channel and no voice yet: the offer to set it up, and its progress."""

    helpRequested = QtSignal(str)
    # The decoder is on disk and Windows has agreed to run it: the engine is
    # to try again on the channel it gave up on.
    installed = QtSignal()

    def __init__(
        self,
        level: Level = Level.SIMPLE,
        installer: Installer | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.level = level
        self.installer = installer if installer is not None else Installer()
        # Set by the press, so the question is asked of the user who asked,
        # and only once, while the timer keeps calling.
        self._asked_for = False
        self._asking = False
        self._was_installing = False
        self._status: DmrStatus | None = None
        self._build()
        self.setVisible(False)

    def _build(self) -> None:
        self.setObjectName("digitalNotice")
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

        self.text = QLabel("")
        self.text.setObjectName("noticeText")
        self.text.setWordWrap(True)
        outer.addWidget(self.text)

        row = QHBoxLayout()
        row.setContentsMargins(0, 4, 0, 0)
        self.setup_button = QPushButton(SETUP)
        self.setup_button.setObjectName("noticeOpen")
        self.setup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setup_button.setToolTip(hover_text(
            "Find the newest release of the voice decoder and say what it "
            "would download. Nothing is fetched until you agree."
        ))
        self.setup_button.clicked.connect(self._setup_clicked)
        row.addWidget(self.setup_button)
        row.addStretch(1)
        outer.addLayout(row)

    def set_level(self, level: Level) -> None:
        self.level = level

    def refresh(self) -> None:
        """Look at the disk again: the Trunked screen may have set it up meanwhile."""
        self.installer.refresh()

    def update_state(self, status: DmrStatus | None) -> None:
        """One frame's DMR status. Asks, installs and reports as the installer moves."""
        self._status = status
        state = self.installer.state
        self._installer_moved(state)
        state = self.installer.state
        show = wanted(status, state)
        if show != self.isVisible():
            self.setVisible(show)
        if not show:
            return
        text = notice_text(status, state)
        if self.text.text() != text:
            self.text.setText(text)
        self.setup_button.setVisible(state.installed is None or state.stage == "failed")
        self.setup_button.setEnabled(not state.busy and state.stage != "ready")

    def _installer_moved(self, state: InstallState) -> None:
        """Ask once the release is known; say so once it is in and runs."""
        finished = state.stage == "done" and self._was_installing
        self._was_installing = state.stage == "installing"
        if state.stage == "ready" and self._asked_for and not self._asking:
            self._asked_for = False
            self._asking = True
            try:
                release = state.release
                yes = release is not None and self._confirm(
                    install_prompt(release, plugins.plugin_dir(), listening=True)
                )
            finally:
                self._asking = False
            if yes:
                self.installer.install()
            else:
                self.installer.cancel()
        elif finished and not state.message:
            self.installed.emit()

    def _confirm(self, text: str) -> bool:
        """The one question asked before anything is fetched. Tests answer it."""
        box = QMessageBox(self)
        box.setWindowTitle("Set up the voice decoder")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(text)
        yes = box.addButton("Download and set up", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def _setup_clicked(self) -> None:
        self._asked_for = True
        self.installer.check()
        self.update_state(self._status)


__all__ = ["OFFER", "SETUP", "TITLE", "DigitalNotice", "notice_text", "wanted"]
