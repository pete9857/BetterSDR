"""One watched channel, as a card in the monitor list.

The difference from `signalcard.py` is the difference between the two screens.
A sweep's card answers "what is this?", and once answered it is done. A
monitor's card answers "how busy is this, and what does it sound like?", which
are questions whose answers keep changing - so this one is *updated* rather
than rebuilt.

That is not an optimisation. A card carries an expanded explanation and two
buttons somebody may be reaching for, and rebuilding it five times a second
would slam the first shut and move the others out from under the cursor. So
the list only rebuilds when the set of channels changes, and everything that
merely ticks - the count, the share, how long ago, what it last sounded like -
is written into the labels that are already there.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...scan import voice
from ...scan.monitor import Activity
from ..theme import C, qss
from .icons import glyph
from .signalcard import OPEN_SYSTEM, OPEN_SYSTEM_TIP, StrengthBars, fit_both_labels

# What each verdict is worth saying in colour. Voice is the one anybody came
# for, so it is the only one that gets the accent; data is worth noticing and
# not worth stopping for, so it is warm but not bright; the rest are grey,
# because "this channel is static" is information the eye should skate over.
SOUND_COLOURS: dict[str, str] = {
    voice.VOICE: C.GOOD,
    voice.MUSIC: C.ACCENT,
    voice.DATA: C.WARN,
    voice.TONE: C.TEXT_3,
    voice.NOISE: C.TEXT_3,
    voice.SILENCE: C.TEXT_3,
    voice.UNCLEAR: C.TEXT_3,
}

CARD_STYLE = qss("""
QFrame#activity { background: @surface; border: 1px solid @line; border-radius: 10px; }
QFrame#activity:hover { border-color: @border; }
QFrame#activity[playing="true"] { border-color: @good; background: @good-soft; }
QLabel#cardIcon {
    background: @field; color: @accent-text; border-radius: 10px;
    min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px;
    font-size: 20px; qproperty-alignment: AlignCenter;
}
QLabel#cardTitle { color: @text; font-size: 15px; font-weight: 600; }
QLabel#cardWhere { color: @text-2; font-size: 12px; }
QLabel#cardBusy { color: @text-3; font-size: 12px; }
QLabel#cardAbout { color: @text-2; font-size: 12px; }
QLabel#cardPlaying {
    color: @on-accent; background: @good; border: 1px solid @good;
    border-radius: 4px; padding: 0px 6px; font-size: 10px; font-weight: 700;
}
QLabel#cardSkipped {
    color: @text-3; background: transparent; border: 1px solid @border;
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


def heard_phrase(seconds: float) -> str:
    """How long ago, in the units somebody would actually say.

    Never a bare number of seconds past a minute: "last heard 214s ago" is a
    stopwatch reading, and what the reader wants to know is whether this
    channel is alive now, alive lately, or a note about earlier.
    """
    if seconds < 2.0:
        return "just now"
    if seconds < 60.0:
        return f"{seconds:.0f}s ago"
    if seconds < 3600.0:
        return f"{seconds / 60:.0f} min ago"
    return f"{seconds / 3600:.0f} h ago"


class ActivityCard(QFrame):
    """One channel the monitor is watching: how busy, how strong, what it is."""

    listenRequested = QtSignal(object)
    # A control channel's card opens the system instead; see `SignalCard`.
    trunkRequested = QtSignal(float)
    holdRequested = QtSignal(float)
    releaseRequested = QtSignal(float)
    skipRequested = QtSignal(float)
    resumeRequested = QtSignal(float)

    def __init__(self, activity: Activity, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.activity = activity
        self.setObjectName("activity")
        self.setStyleSheet(CARD_STYLE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(6)
        outer.addLayout(self._row(activity))

        self.about = QLabel("")
        self.about.setObjectName("cardAbout")
        self.about.setWordWrap(True)
        self.about.setVisible(False)

        self.explain = QPushButton("What is this?")
        self.explain.setObjectName("explain")
        self.explain.setCursor(Qt.CursorShape.PointingHandCursor)
        self.explain.clicked.connect(self._toggle)
        outer.addWidget(self.explain)
        outer.addWidget(self.about)
        self.update_activity(activity)

    # -- construction ------------------------------------------------------

    def _row(self, activity: Activity) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)

        self.icon = QLabel(glyph(activity.signal.icon))
        self.icon.setObjectName("cardIcon")
        self.icon.setFixedWidth(34)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.icon)

        text = QVBoxLayout()
        text.setSpacing(1)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self.title = QLabel(activity.label)
        self.title.setObjectName("cardTitle")
        title_row.addWidget(self.title)
        self.sound = QLabel("")
        self.sound.setObjectName("cardSound")
        title_row.addWidget(self.sound)
        self.playing = QLabel("PLAYING")
        self.playing.setObjectName("cardPlaying")
        self.playing.setVisible(False)
        title_row.addWidget(self.playing)
        self.skipped = QLabel("SKIPPED")
        self.skipped.setObjectName("cardSkipped")
        self.skipped.setVisible(False)
        title_row.addWidget(self.skipped)
        title_row.addStretch(1)
        text.addLayout(title_row)

        self.where = QLabel("")
        self.where.setObjectName("cardWhere")
        text.addWidget(self.where)

        self.busy = QLabel("")
        self.busy.setObjectName("cardBusy")
        text.addWidget(self.busy)
        row.addLayout(text, 1)

        self.bars = StrengthBars(activity.signal.strength)
        row.addWidget(self.bars)

        self.hold_button = QPushButton("Hold")
        self.hold_button.setObjectName("minor")
        self.hold_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hold_button.setToolTip(
            "Stay on this channel and keep playing it, instead of going back "
            "to sweeping when it goes quiet."
        )
        self.hold_button.clicked.connect(self._hold_clicked)
        row.addWidget(self.hold_button)

        self.skip_button = QPushButton("Skip")
        self.skip_button.setObjectName("minor")
        self.skip_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip_button.setToolTip(
            "Stop stopping on this channel. It stays on the list and keeps "
            "being counted."
        )
        self.skip_button.clicked.connect(self._skip_clicked)
        row.addWidget(self.skip_button)

        self.listen_button = QPushButton("Listen")
        self.listen_button.setObjectName("listen")
        self.listen_button.setCursor(Qt.CursorShape.PointingHandCursor)
        fit_both_labels(self.listen_button)
        self.listen_button.clicked.connect(self._listen_clicked)
        row.addWidget(self.listen_button)
        return row

    # -- keeping up with the ledger ---------------------------------------

    def update_activity(self, activity: Activity, playing: bool = False) -> None:
        """Write the new numbers into the labels that are already there."""
        self.activity = activity
        signal = activity.signal
        self.icon.setText(glyph(signal.icon))
        self.title.setText(activity.label)
        self.bars.set_strength(signal.strength)

        where = f"{signal.display_frequency}  -  {signal.strength.label}"
        if activity.active:
            where += "  -  up now"
        self.where.setText(where)
        self.busy.setText(
            f"{activity.activity_phrase}  -  last heard "
            f"{heard_phrase(activity.silent_for)}"
        )

        verdict = self._sound(activity)
        if verdict is None:
            self.sound.setText("")
            self.sound.setVisible(False)
        else:
            colour = SOUND_COLOURS.get(verdict.kind, C.TEXT_3)
            mark = "" if verdict.certain else "?"
            self.sound.setVisible(True)
            self.sound.setText(f"{glyph(verdict.icon)} {verdict.label}{mark}")
            self.sound.setStyleSheet(f"color: {colour}; font-size: 11px;")
            self.sound.setToolTip(verdict.explanation)

        # Relabelled rather than rebuilt, like everything else here. A channel
        # is often seen several times before one look reads a control
        # channel's frame header, and the button changes then.
        control = signal.trunk_control
        self.listen_button.setText(OPEN_SYSTEM if control else "Listen")
        self.listen_button.setToolTip(OPEN_SYSTEM_TIP if control else "")

        self.playing.setVisible(playing)
        self.skipped.setVisible(activity.skipped)
        self.hold_button.setText("Holding" if activity.held else "Hold")
        self.skip_button.setText("Un-skip" if activity.skipped else "Skip")
        # A property rather than a second stylesheet, so the accent border on
        # the channel being played comes and goes without rebuilding anything.
        self.setProperty("playing", "true" if playing else "false")
        self.style().unpolish(self)
        self.style().polish(self)

        self.about.setText(self._explanation(activity))

    @staticmethod
    def _sound(activity: Activity) -> voice.Verdict | None:
        """What listening found, unless reading the channel has said better.

        A control channel heard through FM is a buzz, and the voice detector
        files it under static or data, often unsure. So is a DMR channel
        carrying voice. Their frames have been read, which is the direct
        measurement, so the guess from the sound goes rather than sitting
        beside it on the card.
        """
        signal = activity.signal
        if signal.data_only or signal.digital_voice:
            return None
        return activity.verdict

    @staticmethod
    def _explanation(activity: Activity) -> str:
        """Everything the app knows about this channel, in prose.

        Three separate claims and they are kept separate on purpose: what the
        band plan says it is, what listening to it found, and how often it has
        been up. Running them together would let a confident sentence about
        the allocation carry a hedged one about the sound.
        """
        signal = activity.signal
        parts = [signal.description, "", f"Why we think so: {signal.explanation}"]
        verdict = ActivityCard._sound(activity)
        if verdict is not None:
            hedge = "" if verdict.certain else " - though not certainly"
            parts += [
                "",
                f"Listening to it: {verdict.explanation}{hedge}.",
            ]
        parts += [
            "",
            f"Heard in {activity.sightings} of the last {activity.passes} sweeps "
            f"of this band, last "
            f"{heard_phrase(activity.silent_for)}.",
        ]
        return "\n".join(parts)

    # -- the buttons -------------------------------------------------------

    def _listen_clicked(self) -> None:
        signal = self.activity.signal
        if signal.trunk_control:
            self.trunkRequested.emit(float(signal.frequency_hz))
        else:
            self.listenRequested.emit(signal)

    def _hold_clicked(self) -> None:
        if self.activity.held:
            self.releaseRequested.emit(self.activity.frequency_hz)
        else:
            self.holdRequested.emit(self.activity.frequency_hz)

    def _skip_clicked(self) -> None:
        if self.activity.skipped:
            self.resumeRequested.emit(self.activity.frequency_hz)
        else:
            self.skipRequested.emit(self.activity.frequency_hz)

    def _toggle(self) -> None:
        showing = not self.about.isVisible()
        self.about.setVisible(showing)
        self.explain.setText("Hide" if showing else "What is this?")


__all__ = ["SOUND_COLOURS", "ActivityCard", "heard_phrase"]
