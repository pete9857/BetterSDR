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
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from ...scan import voice
from ...scan.classifier import Signal
from ...scan.monitor import Activity
from ..theme import C, hover_text, set_state
from .elided import ElidedLabel
from .icons import glyph
from .signalcard import SEP, PickCard, card_text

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


def _fit_widest(button: QPushButton, *labels: str) -> None:
    """Wide enough for every label it can show, so the row does not shuffle."""
    metrics = button.fontMetrics()
    widest = max(metrics.horizontalAdvance(label) for label in labels)
    button.setMinimumWidth(widest + 2 * 10 + 6)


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


class ActivityCard(PickCard):
    """One channel the monitor is watching: how busy, how strong, what it is.

    Picked like a sweep's card - anywhere on it listens - with Hold and Skip
    beside the Listen button. Those two are always shown, as outlines rather
    than filled buttons, because on this list they are the controls and a
    session's state lives on them: a held channel reads Holding, lit, and a
    skipped one Un-skip. Bare words, which is what a quiet button is at rest,
    read as labels.
    """

    holdRequested = QtSignal(float)
    releaseRequested = QtSignal(float)
    skipRequested = QtSignal(float)
    resumeRequested = QtSignal(float)

    def __init__(
        self, activity: Activity, name: str = "", parent: QWidget | None = None
    ) -> None:
        super().__init__(activity.signal, parent)
        self.activity = activity
        self._name = name
        self._sound_colour = ""

        self.sound = QLabel("")
        self.sound.setObjectName("cardSound")
        self.title_row.addWidget(self.sound)
        self.playing = QLabel("PLAYING")
        self.playing.setObjectName("cardPlaying")
        self.playing.setVisible(False)
        self.title_row.addWidget(self.playing)
        self.skipped = QLabel("SKIPPED")
        self.skipped.setObjectName("cardSkipped")
        self.skipped.setVisible(False)
        self.title_row.addWidget(self.skipped)
        self.title_row.addStretch(1)

        self.busy = ElidedLabel()
        self.busy.setObjectName("cardBusy")
        self.extra.addWidget(self.busy)

        self.hold_button = QPushButton("Hold")
        self.hold_button.setObjectName("minor")
        self.hold_button.setCheckable(True)
        self.hold_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hold_button.setToolTip(hover_text(
            "Stay on this channel and keep playing it, instead of going back "
            "to sweeping when it goes quiet."
        ))
        _fit_widest(self.hold_button, "Hold", "Holding")
        self.hold_button.clicked.connect(self._hold_clicked)
        self.actions.insertWidget(0, self.hold_button)

        self.skip_button = QPushButton("Skip")
        self.skip_button.setObjectName("minor")
        self.skip_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip_button.setToolTip(hover_text(
            "Stop stopping on this channel. It stays on the list and keeps "
            "being counted."
        ))
        _fit_widest(self.skip_button, "Skip", "Un-skip")
        self.skip_button.clicked.connect(self._skip_clicked)
        self.actions.insertWidget(1, self.skip_button)

        self.update_activity(activity)

    def current_signal(self) -> Signal:
        return self.activity.signal

    # -- keeping up with the ledger ---------------------------------------

    def update_activity(self, activity: Activity, playing: bool = False) -> None:
        """Write the new numbers into the labels that are already there."""
        self.activity = activity
        signal = activity.signal
        self.icon.setText(glyph(signal.icon))
        title, kind = card_text(
            signal, self._name, activity.label, *(("up now",) if activity.active else ())
        )
        self.title.setText(title)
        self.kind.setText(kind)
        self.bars.set_strength(signal.strength)
        self.busy.setText(
            f"{activity.activity_phrase}{SEP}last heard "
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
            # Only on a change: a stylesheet set five times a second on every
            # card is a re-polish nobody asked for.
            if colour != self._sound_colour:
                self._sound_colour = colour
                self.sound.setStyleSheet(f"color: {colour}; font-size: 11px;")
            self.sound.setToolTip(hover_text(verdict.explanation))

        # Relabelled rather than rebuilt, like everything else here. A channel
        # is often seen several times before one look reads a control
        # channel's frame header, and the button changes then.
        if signal.trunk_control != self._control:
            self.set_control(signal.trunk_control)

        self.playing.setVisible(playing)
        self.skipped.setVisible(activity.skipped)
        self.hold_button.setText("Holding" if activity.held else "Hold")
        self.hold_button.setChecked(activity.held)
        self.skip_button.setText("Un-skip" if activity.skipped else "Skip")
        # A property rather than a second stylesheet, so the border on the
        # channel being played comes and goes without rebuilding anything.
        set_state(self, "playing", "true" if playing else "false")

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


__all__ = ["SOUND_COLOURS", "ActivityCard", "heard_phrase"]
