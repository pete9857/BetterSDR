"""The Songs pane: the last word on what is a song, and where it starts.

`audio/extract.py` reads a recording's notes and says where the songs are.
It is right often enough to be worth running and wrong often enough that it
cannot be the end of it - so this pane is where somebody looks at what it
found, ticks what is really a song, moves the two boundaries, fixes a name
the station got wrong, and presses one button.

**Why somebody has to look.** A half hour of 96.5 MHz on 2026-09-16 named
eight songs in its notes and the rule kept three. Two full records were
thrown out for not sounding enough like music, on a verdict stream that
called a third of every record `data`; one was announced for a second and a
half before the station went back to its slogan, so it measured seven seconds
long. That is not a threshold that needs moving: the same stream reads an
advertisement break as *more* musical than one of the records it refused, and
no number separates those. What separates them is somebody listening for two
seconds. The rule keeps its say - it decides what is on the list and what
arrives ticked - and loses its veto.

**A pane and not a window.** It began as a second window opened by a button
in the Recordings window, and two windows over the app to cut a song out was
more screen than the job wanted. It is the Songs tab of the Recordings
screen now (`ui/recordings.py`, a page of the main window): select
recordings above and their songs are listed here, with nothing to press in
between. What was decided about a recording - a tick, a moved boundary, a
song added by hand - is kept while the selection moves elsewhere and comes
back with it, keyed on the notes files, so a Refresh of the list does not
cost an afternoon's corrections.

**And it has to be quick.** The whole value of the rule is that most rows are
already right, so the pane is built to be walked rather than filled in: the
list is the screen, space toggles a row, the editor underneath is the
selected row, and the boundaries are set by listening and pressing a button
rather than by typing a number. Somebody who agrees with everything presses
one button; somebody who disagrees with one row fixes one row.

**The strip is the part that makes a boundary settable.** `ui/widgets/`
draws what the radio measured; this draws what the recording measured, which
is the verdict stream that is already in the notes - one colour a second for
music, talking, static, silence - with the songs laid over it and the play
head on top. Seeing the run of music that a title arrived in the middle of is
what makes "it starts here" a judgement rather than a guess.

Playback is `QtMultimedia`, which is the one place in the application that
decodes audio. Nothing else may: `audio/cut.py` exists precisely because a
recording is sliced without a decoder, and the songs are still written that
way, byte for byte. This only listens, it is a Qt module already installed
beside the rest of PySide6, and where it is missing the pane still works
with the transport hidden - every boundary can still be typed. The radio is
muted for as long as the Recordings screen is the one showing, by the main
window through the listening screen's Mute box, so a recording and the air
are never heard at once; leaving the screen stops the player.

Everything that can be decided without Qt is in `audio/extract.py`:
`moved`, `renamed`, `hand_made` and `judge` re-measure and re-judge a
segment, and `save_songs` writes whatever it is handed. What happened -
songs saved, a time that would not parse - is reported through `reported`
and drawn on the screen's one status line rather than a second one here.
"""

from __future__ import annotations

from bisect import bisect_right
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..audio import extract
from ..audio.library import SongLibrary
from ..scan import voice
from .theme import C, qss
from .widgets.help import label_for

try:  # pragma: no cover - present in every supported install
    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except ImportError:  # pragma: no cover - a build without QtMultimedia
    QMediaPlayer = None  # type: ignore[assignment]

COLUMNS = (
    "Save",
    "Recording",
    "Artist",
    "Title",
    "Starts",
    "Ends",
    "Length",
    "Sounded like",
    "Why",
)
# Which recording a row came from only matters where several were selected,
# and an empty column is worse than no column - so it is hidden rather than
# blank when there is one.
RECORDING_COLUMN = 1

# What a second of the recording is painted as. These are the verdicts
# `scan/voice.py` writes into the notes, and the colours say what matters for
# finding a song boundary: music is the thing being looked for, talking is
# what ends one, and everything the classifier would not stand behind is the
# same flat grey rather than four shades nobody can tell apart.
VERDICT_COLOURS = {
    voice.MUSIC: "#2f7d63",
    voice.VOICE: "#b5762f",
    voice.TONE: "#7a5ca8",
    voice.DATA: "#3c4654",
    voice.NOISE: "#2a2f38",
    voice.SILENCE: "#1a1e25",
    voice.UNCLEAR: C.BORDER,
}
UNKNOWN_COLOUR = C.BORDER
# The songs laid over the verdicts: the ticked ones solid, the rest outlined,
# and whichever row is selected picked out. A row that is not going to be cut
# still has to be visible, because seeing where it sits is how somebody
# decides to tick it.
SONG_COLOUR = C.ACCENT
SONG_OFF_COLOUR = "#46606e"
SONG_PICKED_COLOUR = C.ACCENT_TEXT
HEAD_COLOUR = "#ffd166"

# How far one press of a nudge button moves a boundary. A second is about the
# resolution of the notes underneath - one verdict a second - so a finer step
# would be moving a number the evidence cannot see.
NUDGE_S = 1.0
# How long `Play the end` plays before the end of a song, so the question
# "does it stop in the right place" can be answered without waiting out the
# record.
TAIL_S = 6.0
# What a song added by hand is given to start with, before anybody drags it:
# about the length of a record, clipped to what is left of the recording.
NEW_SONG_S = 210.0
# How much of the recording each column of the strip is a summary of.
#
# The readings are one a second and they flicker: half an hour of 96.5 MHz
# in the middle of a record alternates music, data and unclear from one
# second to the next, which drawn raw is a barcode nobody can find a boundary
# in. A column takes whichever reading the surrounding nine seconds mostly
# gave, which is both legible and the honest summary - the question the strip
# is there to answer is "was there music through here", and that is a
# question about a stretch rather than about one second.
SMOOTH_S = 9.0

NOT_A_TIME = "That is not a time. Write it as minutes and seconds - 3:45."


def format_clock(seconds: float) -> str:
    """`24:59.6` - minutes into the recording, to the tenth.

    Tenths because a boundary is placed to about a second and somebody
    reading two rows needs to see that they differ, and no finer because the
    notes underneath are one reading a second.
    """
    seconds = max(0.0, float(seconds))
    minutes, rest = divmod(seconds, 60.0)
    return f"{int(minutes)}:{rest:04.1f}"


def parse_clock(text: str) -> float | None:
    """`24:59.6`, `1:02:03` or plain seconds, or None if it is not a time."""
    parts = [part.strip() for part in text.strip().split(":")]
    if not parts or len(parts) > 3 or not all(parts):
        # An empty box is not zero. A boundary that jumped to the start of
        # the recording because a field was cleared is a correction nobody
        # asked for, made at the moment they were about to type one.
        return None
    total = 0.0
    try:
        for part in parts:
            total = total * 60.0 + float(part)
    except ValueError:
        return None
    return max(0.0, total)


def sounded_like(segment: extract.Segment) -> str:
    """The two numbers the rule judges on, in the words the rule uses."""
    return f"{segment.music * 100:.0f}% music, {segment.speech * 100:.0f}% talk"


def bands(
    verdicts: extract.Verdicts,
    seconds: float,
    width: int,
    smooth_s: float = SMOOTH_S,
) -> list[tuple[int, int, str]]:
    """The verdict stream as runs of pixels, for painting.

    Pure, and the reason the strip is testable: each column takes whichever
    reading the `smooth_s` around its centre mostly gave, and touching
    columns of one colour are joined into a run. Two things fall out of
    that - a strip that is legible rather than a barcode, and a few hundred
    rectangles to draw instead of one per second of a four-hour recording.
    """
    if width <= 0 or seconds <= 0 or not verdicts.times:
        return []
    columns: list[str] = []
    half = max(smooth_s, seconds / width) / 2.0
    for column in range(width):
        middle = (column + 0.5) * seconds / width
        inside = verdicts.between(middle - half, middle + half)
        if not inside:
            # Nothing within reach: take the reading in force, so the strip
            # stays continuous across a stretch the recorder wrote none for.
            index = max(0, bisect_right(verdicts.times, middle) - 1)
            columns.append(verdicts.kinds[index] if verdicts.kinds else "")
            continue
        counts: dict[str, int] = {}
        for _, kind in inside:
            counts[kind] = counts.get(kind, 0) + 1
        columns.append(max(counts, key=lambda kind: counts[kind]))
    runs: list[tuple[int, int, str]] = []
    start = 0
    for column in range(1, width + 1):
        if column == width or columns[column] != columns[start]:
            runs.append((start, column - start, columns[start]))
            start = column
    return runs


def plan_line(choices: list[Choice]) -> str:
    """One line about what pressing the button will do."""
    ticked = [choice for choice in choices if choice.keep]
    if not choices:
        # Said without calling the recording empty: a two-way channel names
        # no songs and is full of transmissions, and those are the other
        # tab's business.
        return (
            "No station named a song in these recordings. Listen and add one "
            "by hand to cut a stretch out, or take the dead air out under "
            "Remove silence."
        )
    if not ticked:
        return f"Nothing is ticked, of {len(choices)} found. Nothing will be saved."
    edited = sum(choice.segment.by_hand for choice in ticked)
    seconds = sum(choice.segment.seconds for choice in ticked)
    line = (
        f"{len(ticked)} of {len(choices)} ticked, "
        f"{format_clock(seconds)} of audio."
    )
    if edited:
        line += f" {edited} decided by hand."
    return line


def report(results: list[extract.Extracted], folder: Path) -> str:
    """What came of pressing it."""
    saved = [item for result in results for item in result.saved]
    refused = [segment for result in results for segment in result.refused]
    if not saved and not refused:
        return "Nothing was ticked, so nothing was saved."
    lines = []
    if saved:
        names = ", ".join(item.segment.display for item in saved[:6])
        more = f" and {len(saved) - 6} more" if len(saved) > 6 else ""
        lines.append(
            f"Saved {len(saved)} song{'s' if len(saved) != 1 else ''} to "
            f"{folder.name}: {names}{more}."
        )
    else:
        lines.append("No songs were saved.")
    if refused:
        why = refused[0].refused or "no reason given"
        lines.append(
            f"{len(refused)} could not be written - for example: {why}"
            if len(refused) > 1
            else f"1 could not be written: {why}"
        )
    return " ".join(lines)


@dataclass
class Choice:
    """One possible song, and what has been decided about it.

    The tick is kept here rather than on the segment because they answer
    different questions: `Segment.refused` is what the rule thinks, and it
    goes on saying so on the row after somebody has overruled it.
    """

    session: extract.Session
    verdicts: extract.Verdicts
    segment: extract.Segment
    keep: bool
    # What the rule decided, so `Reset` costs nothing and the row can always
    # say what it would have done.
    original: extract.Segment
    originally_kept: bool

    @property
    def named(self) -> bool:
        return bool(self.segment.tag.artist.strip() and self.segment.tag.title.strip())

    @property
    def why(self) -> str:
        if not self.named:
            return "Give it an artist and a title before it can be saved."
        if self.segment.refused and self.keep:
            return f"Kept by hand. The app would have said: {self.segment.refused}"
        if self.segment.refused:
            return self.segment.refused
        if self.segment.by_hand:
            return "Decided by hand."
        return "; ".join(self.segment.reasons[-2:])


def session_key(session: extract.Session) -> tuple[Path, ...]:
    """What a session is remembered by across a re-read of the folder.

    The notes files, in order. A refresh builds new `Session` objects from
    the same notes, and what somebody decided about the old one belongs to
    the new one too.
    """
    return tuple(clip.log.path for clip in session.clips)


def gather(sessions: list[extract.Session]) -> list[Choice]:
    """Every song the rule found in these recordings, ticked as it left them.

    Refusals are on the list too. Somebody who wants to know why only three
    of eight records came out has to be able to see the other five and the
    reason beside each - a list that quietly held them back would be the same
    failure as a filter that looks like an empty sweep.
    """
    found: list[Choice] = []
    for session in sessions:
        verdicts = extract.Verdicts(session.events)
        for segment in extract.find_songs(session):
            found.append(
                Choice(session, verdicts, segment, segment.kept, segment, segment.kept)
            )
    return found


class Strip(QWidget):
    """A recording drawn as a line: what it sounded like, and the songs on it.

    Click to move the play head; the boundaries are set from there. Nothing
    is dragged, because a drag on a strip this wide places a boundary to
    several seconds and the buttons place it to where the ear was.
    """

    seeked = QtSignal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(52)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.seconds = 0.0
        self.head_s = 0.0
        self._runs: list[tuple[int, int, str]] = []
        self._runs_for = (0, 0.0, 0)
        self._verdicts: extract.Verdicts | None = None
        self._songs: list[tuple[float, float, bool, bool]] = []

    def show_session(
        self, verdicts: extract.Verdicts | None, seconds: float
    ) -> None:
        self._verdicts = verdicts
        self.seconds = max(0.0, float(seconds))
        self._runs_for = (0, 0.0, 0)
        self.update()

    def show_songs(self, songs: list[tuple[float, float, bool, bool]]) -> None:
        """`(start, end, ticked, selected)` for each song on this recording."""
        self._songs = songs
        self.update()

    def set_head(self, seconds: float) -> None:
        self.head_s = max(0.0, min(self.seconds, float(seconds)))
        self.update()

    def _x(self, seconds: float) -> float:
        if self.seconds <= 0:
            return 0.0
        return self.width() * max(0.0, min(self.seconds, seconds)) / self.seconds

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if self.seconds > 0 and self.width() > 0:
            at = event.position().x() / self.width() * self.seconds
            self.set_head(at)
            self.seeked.emit(self.head_s)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        width, height = self.width(), self.height()
        painter.fillRect(0, 0, width, height, QColor(C.SURFACE))
        top, bottom = 0, height - 18
        if self._verdicts is not None and self.seconds > 0:
            want = (width, self.seconds, len(self._verdicts.times))
            if want != self._runs_for:
                self._runs = bands(self._verdicts, self.seconds, width)
                self._runs_for = want
            for start, span, kind in self._runs:
                colour = VERDICT_COLOURS.get(kind, UNKNOWN_COLOUR)
                painter.fillRect(start, top, span, bottom - top, QColor(colour))
        for start_s, end_s, ticked, picked in self._songs:
            left = self._x(start_s)
            right = max(left + 2.0, self._x(end_s))
            if picked:
                colour = QColor(SONG_PICKED_COLOUR)
            else:
                colour = QColor(SONG_COLOUR if ticked else SONG_OFF_COLOUR)
            painter.fillRect(
                int(left), bottom, int(right - left), height - bottom, colour
            )
            if picked:
                painter.setPen(colour)
                painter.drawRect(int(left), top, int(right - left) - 1, bottom - top - 1)
        painter.setPen(QColor(HEAD_COLOUR))
        head = int(self._x(self.head_s))
        painter.drawLine(head, 0, head, height)
        painter.end()


class _Player:
    """Listening to a recording, which is the only decoding the app does.

    A session may be several files, so a moment in it is played by finding
    the clip it falls in and seeking into that one - the join is a rollover
    at an hour and nothing worth stitching across to hear. `stop_at` is what
    makes `Play the end` end rather than run into the next record.
    """

    def __init__(self) -> None:
        self.available = QMediaPlayer is not None
        self.stop_at: float | None = None
        self._session: extract.Session | None = None
        self._index = -1
        self._offset = 0.0
        # Where to seek once the file is open. A seek issued in the same
        # breath as `setSource` is dropped - the media is not loaded yet - so
        # pressing *Play the end* on a fresh recording played it from the
        # beginning and ran past the stop.
        self._pending: float | None = None
        if not self.available:  # pragma: no cover - a build without QtMultimedia
            self.player = None
            return
        self.output = QAudioOutput()
        self.output.setVolume(0.8)
        self.player = QMediaPlayer()
        self.player.setAudioOutput(self.output)
        self.player.mediaStatusChanged.connect(self._loaded)

    def play(self, session: extract.Session, at_s: float, stop_at: float | None) -> None:
        if not self.available:  # pragma: no cover - a build without QtMultimedia
            return
        placed = self._clip_at(session, at_s)
        if placed is None:
            return
        index, offset, path = placed
        self.stop_at = stop_at
        if (session, index) != (self._session, self._index):
            self._session, self._index, self._offset = session, index, offset
            self._pending = max(0.0, at_s - offset)
            self.player.setSource(QUrl.fromLocalFile(str(path)))
        else:
            self._pending = None
            self.player.setPosition(int(max(0.0, at_s - offset) * 1000))
        self.player.play()

    def _loaded(self, status) -> None:
        if self._pending is None or not self.available:
            return
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferingMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            self.player.setPosition(int(self._pending * 1000))
            self._pending = None

    def pause(self) -> None:
        if self.available and self.player.isPlaying():
            self.player.pause()

    def stop(self) -> None:
        if self.available:
            self.player.stop()
        self.stop_at = self._pending = None

    def forget(self) -> None:
        """Let go of the file, so the folder is not held open."""
        self._pending = None
        if self.available:
            self.player.stop()
            self.player.setSource(QUrl())
        self._session, self._index = None, -1

    @property
    def playing(self) -> bool:
        return bool(self.available and self.player.isPlaying())

    @property
    def position_s(self) -> float:
        if not self.available:  # pragma: no cover - a build without QtMultimedia
            return 0.0
        if self._pending is not None:
            # Still opening the file. Reporting zero here would walk the play
            # head back to the start of the recording for a moment.
            return self._offset + self._pending
        return self._offset + self.player.position() / 1000.0

    def _clip_at(self, session, at_s):
        for index, (clip, offset) in enumerate(
            zip(session.clips, session.offsets, strict=True)
        ):
            if clip.audio is None:
                continue
            if at_s < offset + clip.seconds or index == len(session.clips) - 1:
                return index, offset, clip.audio
        return None


class SongPane(QWidget):
    """Look at what the rule found, say what is really a song, cut it out."""

    helpRequested = QtSignal(str)
    # What came of something: songs written, a time that was not one. The
    # window draws it on its status line.
    reported = QtSignal(str)

    def __init__(self, folder: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.folder = Path(folder)
        self.sessions: list[extract.Session] = []
        self.choices: list[Choice] = []
        # What was decided about each recording, kept while the selection
        # is somewhere else. Keyed on the notes files rather than the
        # `Session` object, because a Refresh of the list builds new ones.
        self._edits: dict[tuple[Path, ...], tuple[extract.Session, list[Choice]]] = {}
        # What the strip shows and what Play plays when no row is selected -
        # which is the whole pane for a recording the station named nothing
        # in. Without it, a session with no songs in its notes opens with a
        # blank strip and a dead Play button, and the one thing left to do
        # here - listen to it and mark a song by hand - cannot be started.
        self._first: tuple[extract.Session, extract.Verdicts] | None = None
        # How many redraws are in flight. A counter rather than a flag,
        # because they nest: filling the list selects a row, which redraws
        # the editor, which redraws the row - and a flag that the innermost
        # one clears on its way out lets the rest of the fill be read as the
        # user ticking boxes. That untucked every song in the list.
        self._quiet = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        lead = QLabel(
            "Tick what is a song. Press space to tick the selected row, and set "
            "either end from where you are listening."
        )
        lead.setWordWrap(True)
        lead.setStyleSheet(qss("color: @text-2;"))
        layout.addWidget(lead)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(list(COLUMNS))
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.itemSelectionChanged.connect(self._row_picked)
        self.tree.itemChanged.connect(self._item_changed)
        # Space ticks the selected row whichever column was clicked. The
        # view would otherwise take the key itself and toggle only where the
        # current cell is the tick box.
        self.tree.installEventFilter(self)
        header = self.tree.header()
        for column in range(len(COLUMNS) - 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
        self.tree.setColumnHidden(RECORDING_COLUMN, True)
        layout.addWidget(self.tree, 1)

        self.strip = Strip()
        self.strip.seeked.connect(self._seek)
        layout.addWidget(self.strip)

        layout.addLayout(self._build_editor())

        buttons = QHBoxLayout()
        self.add_button = self._button(buttons, "Add a song", self._add)
        self.add_button.setToolTip(
            "Cut a stretch the station never named. It begins where you are "
            "listening; give it an artist and a title."
        )
        self.remove_button = self._button(buttons, "Remove", self._remove)
        self.remove_button.setToolTip("Take a song added by hand off the list.")
        self.reset_button = self._button(buttons, "Reset", self._reset)
        self.reset_button.setToolTip("Put every row back to what the app decided.")
        buttons.addSpacing(12)
        # What the button will do, beside the button, so the window's status
        # line is free to say what it did.
        self.plan = QLabel("")
        self.plan.setStyleSheet(qss("color: @text-2;"))
        # A label's minimum width is its whole text, and this one can be a
        # sentence - which would widen the window rather than the label.
        self.plan.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        buttons.addWidget(self.plan, 1)
        self.save_button = self._button(buttons, "Save ticked songs", self._save)
        self.save_button.setToolTip(
            "Cut every ticked song into the Songs folder, one file each, "
            "named for the artist and title. The recording is left alone."
        )
        layout.addLayout(buttons)

        self.player = _Player()
        self._tick = QTimer(self)
        self._tick.setInterval(100)
        self._tick.timeout.connect(self._follow)
        if not self.player.available:  # pragma: no cover
            for widget in self._transport:
                widget.setVisible(False)

        self._fill()

    # -- the selection -----------------------------------------------------

    def set_sessions(self, sessions: list[extract.Session]) -> None:
        """Point the pane at these recordings.

        A recording seen before comes back with everything decided about it;
        one not seen before is run through the rule, which is a read of its
        notes and quick. Playback stops, because what was playing may no
        longer be on the list.
        """
        self._stop()
        self._park()
        for session, choices in zip(self.sessions, self._split(), strict=True):
            self._edits[session_key(session)] = (session, choices)
        self.sessions = []
        self.choices = []
        for session in sessions:
            known = self._edits.get(session_key(session))
            if known is None:
                choices = gather([session])
            else:
                # The remembered object, so every row on the list and every
                # song added by hand from here on point at one session.
                session, choices = known
            self.sessions.append(session)
            self.choices.extend(choices)
        self._first = None
        if self.sessions:
            self._first = (
                self.sessions[0],
                self.choices[0].verdicts
                if self.choices
                else extract.Verdicts(self.sessions[0].events),
            )
        self.tree.setColumnHidden(RECORDING_COLUMN, len(self.sessions) < 2)
        self._fill()
        if self.choices:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _split(self) -> list[list[Choice]]:
        """The current choices, one list per current session."""
        return [
            [choice for choice in self.choices if choice.session is session]
            for session in self.sessions
        ]

    def shutdown(self) -> None:
        """The window is closing: stop listening and let go of the file."""
        self._stop()
        self._park()

    def _park(self) -> None:
        self.player.forget()
        self.strip.set_head(0.0)
        self.here_label.setText(format_clock(0.0))

    # -- building ----------------------------------------------------------

    def _button(self, layout: QHBoxLayout, text: str, slot) -> QPushButton:
        button = QPushButton(text)
        # Nothing here is the default button and nothing auto-defaults:
        # Return in the title box would otherwise reach whichever button Qt
        # picked, and the one that writes files is on this row.
        button.setAutoDefault(False)
        button.setDefault(False)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def _build_editor(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.artist = QLineEdit()
        self.title = QLineEdit()
        for box, caption in ((self.artist, "Artist"), (self.title, "Title")):
            box.setPlaceholderText(f"{caption} of the selected song")
            box.editingFinished.connect(self._name_edited)
        names = QHBoxLayout()
        names.setSpacing(8)
        names.addWidget(self.artist, 1)
        names.addWidget(QLabel("-"))
        names.addWidget(self.title, 2)
        grid.addWidget(self._caption("Tagged as"), 0, 0)
        holder = QWidget()
        holder.setLayout(names)
        grid.addWidget(holder, 0, 1)

        self._transport: list[QWidget] = []
        self.start_box, start_row = self._boundary_row(True)
        self.end_box, end_row = self._boundary_row(False)
        grid.addWidget(self._caption("Starts at"), 1, 0)
        grid.addWidget(start_row, 1, 1)
        grid.addWidget(self._caption("Ends at"), 2, 0)
        grid.addWidget(end_row, 2, 1)

        play = QHBoxLayout()
        play.setSpacing(6)
        self.play_button = QPushButton("Play")
        self.play_button.setAutoDefault(False)
        self.play_button.clicked.connect(self._play_pause)
        self.here_label = QLabel("0:00.0")
        self.here_label.setStyleSheet(qss("color: @text;"))
        play.addWidget(self.play_button)
        for text, slot, tip in (
            ("Play from the start", self._play_start, "Listen from where it begins."),
            (
                "Play the end",
                self._play_end,
                f"Listen to the last {TAIL_S:.0f} seconds of it.",
            ),
            ("Stop", self._stop, "Stop listening."),
        ):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            play.addWidget(button)
            self._transport.append(button)
        play.addSpacing(8)
        play.addWidget(QLabel("Listening at"))
        play.addWidget(self.here_label)
        play.addStretch(1)
        self._transport.extend([self.play_button, self.here_label])
        holder = QWidget()
        holder.setLayout(play)
        grid.addWidget(self._caption("Listen"), 3, 0)
        grid.addWidget(holder, 3, 1)
        grid.setColumnStretch(1, 1)
        return grid

    def _caption(self, text: str) -> QWidget:
        label = label_for(text, topic="song-review")
        if hasattr(label, "helpRequested"):
            label.helpRequested.connect(self.helpRequested.emit)
        return label

    def _boundary_row(self, is_start: bool) -> tuple[QLineEdit, QWidget]:
        row = QHBoxLayout()
        row.setSpacing(6)
        box = QLineEdit()
        box.setMaximumWidth(110)
        box.setPlaceholderText("0:00.0")
        box.editingFinished.connect(
            self._start_typed if is_start else self._end_typed
        )
        row.addWidget(box)
        for text, delta, tip in (
            ("-", -NUDGE_S, f"{NUDGE_S:.0f} second earlier."),
            ("+", NUDGE_S, f"{NUDGE_S:.0f} second later."),
        ):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.setMaximumWidth(30)
            button.setToolTip(tip)
            button.clicked.connect(
                lambda _=False, d=delta, s=is_start: self._nudge(s, d)
            )
            row.addWidget(button)
        here = QPushButton("Set from where I am listening")
        here.setAutoDefault(False)
        here.setToolTip(
            "Put this boundary at the play head, which is the yellow line on "
            "the strip above."
        )
        here.clicked.connect(lambda _=False, s=is_start: self._set_from_head(s))
        row.addWidget(here)
        self._transport.append(here)
        row.addStretch(1)
        holder = QWidget()
        holder.setLayout(row)
        return box, holder


    @contextmanager
    def _hush(self):
        """Redraw without any of it reading as somebody changing something."""
        self._quiet += 1
        try:
            yield
        finally:
            self._quiet -= 1

    # -- the list ----------------------------------------------------------

    def _fill(self) -> None:
        """Redraw every row. Cheap: the list is tens of rows, never thousands."""
        picked = self.tree.currentIndex().row()
        with self._hush():
            self.tree.clear()
            multi = len(self.sessions) > 1
            for choice in self.choices:
                item = QTreeWidgetItem(self.tree, self._cells(choice, multi))
                item.setFlags(
                    item.flags()
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsSelectable
                )
                item.setCheckState(
                    0,
                    Qt.CheckState.Checked if choice.keep else Qt.CheckState.Unchecked,
                )
                if not choice.keep:
                    for column in range(len(COLUMNS)):
                        item.setForeground(column, QColor(C.TEXT_3))
        if self.choices:
            row = min(max(picked, 0), len(self.choices) - 1)
            self.tree.setCurrentItem(self.tree.topLevelItem(row))
        # Always, rather than only where the selection moved. An empty list
        # emits no selection at all, and that is the case where the strip and
        # the player are the only things on the screen that can do anything.
        self._row_picked()
        self._say()

    def _cells(self, choice: Choice, multi: bool) -> list[str]:
        segment = choice.segment
        when = ""
        if multi:
            started = choice.session.started
            when = started.astimezone().strftime("%d %b %H:%M") if started else ""
            when = f"{choice.session.center_hz / 1e6:.1f} MHz {when}".strip()
        return [
            "",
            when,
            segment.tag.artist,
            segment.tag.title,
            format_clock(segment.start_s),
            format_clock(segment.end_s),
            format_clock(segment.seconds),
            sounded_like(segment),
            choice.why,
        ]

    def current(self) -> Choice | None:
        row = self.tree.currentIndex().row()
        if 0 <= row < len(self.choices):
            return self.choices[row]
        return None

    def _redraw_row(self, choice: Choice) -> None:
        row = self.choices.index(choice)
        item = self.tree.topLevelItem(row)
        if item is None:
            return
        with self._hush():
            for column, text in enumerate(self._cells(choice, len(self.sessions) > 1)):
                item.setText(column, text)
                item.setForeground(
                    column, QColor(C.TEXT if choice.keep else C.TEXT_3)
                )
            item.setCheckState(
                0, Qt.CheckState.Checked if choice.keep else Qt.CheckState.Unchecked
            )
        self._refresh_strip()
        self._say()

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._quiet or column != 0:
            return
        row = self.tree.indexOfTopLevelItem(item)
        if not 0 <= row < len(self.choices):
            return
        choice = self.choices[row]
        keep = item.checkState(0) == Qt.CheckState.Checked
        if keep == choice.keep:
            return
        choice.keep = keep
        if keep != choice.originally_kept:
            choice.segment = replace(choice.segment, by_hand=True)
        self._redraw_row(choice)

    def _focus(self) -> tuple[extract.Session, extract.Verdicts] | None:
        """The recording the strip and the player are pointed at."""
        choice = self.current()
        if choice is not None:
            return choice.session, choice.verdicts
        return self._first

    def _row_picked(self) -> None:
        choice = self.current()
        with self._hush():
            if choice is None:
                self.artist.clear()
                self.title.clear()
                self.start_box.clear()
                self.end_box.clear()
                if self._first is not None:
                    session, verdicts = self._first
                    self.strip.show_session(verdicts, session.seconds)
                else:
                    self.strip.show_session(None, 0.0)
            else:
                self.artist.setText(choice.segment.tag.artist)
                self.title.setText(choice.segment.tag.title)
                self.start_box.setText(format_clock(choice.segment.start_s))
                self.end_box.setText(format_clock(choice.segment.end_s))
                self.strip.show_session(choice.verdicts, choice.session.seconds)
                self.strip.set_head(choice.segment.start_s)
        self.remove_button.setEnabled(
            choice is not None and "added by hand" in choice.segment.reasons
        )
        for widget in (self.artist, self.title, self.start_box, self.end_box):
            widget.setEnabled(choice is not None)
        self.add_button.setEnabled(self._first is not None)
        for widget in self._transport:
            widget.setEnabled(self._first is not None)
        self._refresh_strip()

    def _refresh_strip(self) -> None:
        choice = self.current()
        if choice is None:
            self.strip.show_songs([])
            return
        self.strip.show_songs(
            [
                (other.segment.start_s, other.segment.end_s, other.keep, other is choice)
                for other in self.choices
                if other.session is choice.session
            ]
        )

    def _say(self) -> None:
        self.plan.setText(plan_line(self.choices) if self.sessions else "")
        self.save_button.setEnabled(any(choice.keep for choice in self.choices))

    # -- editing -----------------------------------------------------------

    def _apply(self, choice: Choice, segment: extract.Segment) -> None:
        choice.segment = segment
        self._redraw_row(choice)
        self._row_picked()

    def _name_edited(self) -> None:
        choice = self.current()
        if choice is None or self._quiet:
            return
        artist, title = self.artist.text().strip(), self.title.text().strip()
        if (artist, title) == (choice.segment.tag.artist, choice.segment.tag.title):
            return
        self._apply(choice, extract.renamed(choice.segment, artist, title))

    def _move(self, choice: Choice, start_s: float, end_s: float) -> None:
        limit = choice.session.seconds
        start_s = max(0.0, min(limit, start_s))
        end_s = max(start_s, min(limit, end_s))
        self._apply(
            choice, extract.moved(choice.segment, start_s, end_s, choice.verdicts)
        )

    def _start_typed(self) -> None:
        choice = self.current()
        if choice is None or self._quiet:
            return
        at = parse_clock(self.start_box.text())
        if at is None:
            self.start_box.setText(format_clock(choice.segment.start_s))
            self.reported.emit(NOT_A_TIME)
            return
        self._move(choice, at, max(at, choice.segment.end_s))

    def _end_typed(self) -> None:
        choice = self.current()
        if choice is None or self._quiet:
            return
        at = parse_clock(self.end_box.text())
        if at is None:
            self.end_box.setText(format_clock(choice.segment.end_s))
            self.reported.emit(NOT_A_TIME)
            return
        self._move(choice, min(at, choice.segment.start_s), at)

    def _nudge(self, is_start: bool, delta: float) -> None:
        choice = self.current()
        if choice is None:
            return
        segment = choice.segment
        if is_start:
            self._move(choice, segment.start_s + delta, segment.end_s)
        else:
            self._move(choice, segment.start_s, segment.end_s + delta)

    def _set_from_head(self, is_start: bool) -> None:
        choice = self.current()
        if choice is None:
            return
        at = self.strip.head_s
        segment = choice.segment
        if is_start:
            self._move(choice, at, max(at, segment.end_s))
        else:
            self._move(choice, min(at, segment.start_s), at)

    def _add(self) -> None:
        focus = self._focus()
        if focus is None:
            return
        session, verdicts = focus
        at = self.strip.head_s
        segment = extract.hand_made(
            session, verdicts, at, min(session.seconds, at + NEW_SONG_S)
        )
        self.choices.append(Choice(session, verdicts, segment, True, segment, False))
        self._fill()
        self.tree.setCurrentItem(self.tree.topLevelItem(len(self.choices) - 1))
        self.artist.setFocus()
        self.reported.emit(
            "Give it an artist and a title, then set where it begins and ends."
        )

    def _remove(self) -> None:
        choice = self.current()
        if choice is None or "added by hand" not in choice.segment.reasons:
            return
        self.choices.remove(choice)
        self._fill()

    def _reset(self) -> None:
        kept = []
        for choice in self.choices:
            if "added by hand" in choice.segment.reasons:
                continue
            choice.segment = choice.original
            choice.keep = choice.originally_kept
            kept.append(choice)
        self.choices = kept
        self._fill()
        self.reported.emit("Back to what the app decided.")

    # -- listening ---------------------------------------------------------

    def _seek(self, at_s: float) -> None:
        focus = self._focus()
        if focus is not None and self.player.playing:
            self.player.play(focus[0], at_s, None)

    def _play(self, at_s: float, stop_at: float | None) -> None:
        focus = self._focus()
        if focus is None:
            return
        self.strip.set_head(at_s)
        self.player.play(focus[0], at_s, stop_at)
        self.play_button.setText("Pause")
        self._tick.start()

    def _play_pause(self) -> None:
        if self.player.playing:
            self.player.pause()
            self.play_button.setText("Play")
            self._tick.stop()
            return
        self._play(self.strip.head_s, None)

    def _play_start(self) -> None:
        choice = self.current()
        if choice is not None:
            self._play(choice.segment.start_s, None)

    def _play_end(self) -> None:
        choice = self.current()
        if choice is not None:
            self._play(max(0.0, choice.segment.end_s - TAIL_S), choice.segment.end_s)

    def _stop(self) -> None:
        self.player.stop()
        self.play_button.setText("Play")
        self._tick.stop()

    def _follow(self) -> None:
        if not self.player.playing:
            self.play_button.setText("Play")
            self._tick.stop()
            return
        at = self.player.position_s
        self.strip.set_head(at)
        self.here_label.setText(format_clock(at))
        if self.player.stop_at is not None and at >= self.player.stop_at:
            self._stop()

    # -- saving ------------------------------------------------------------

    def _save(self) -> None:
        wanted: dict[int, tuple[extract.Session, list[extract.Segment]]] = {}
        for choice in self.choices:
            if choice.keep:
                session, segments = wanted.setdefault(
                    id(choice.session), (choice.session, [])
                )
                segments.append(choice.segment)
        if not wanted:
            return
        self._stop()
        self.player.forget()
        folder = self.folder / extract.SONGS_FOLDER
        self.reported.emit("Cutting the songs out...")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            library = SongLibrary(folder)
            results = [
                extract.save_songs(
                    session, library, sorted(segments, key=lambda s: s.start_s)
                )
                for session, segments in wanted.values()
            ]
            message = report(results, folder)
            written = {
                id(item.segment) for result in results for item in result.saved
            }
        except OSError as exc:
            message, written = f"That did not work: {exc}", set()
        finally:
            QApplication.restoreOverrideCursor()
        # A song that has been written is done with. Leaving it ticked makes
        # the button that saved it save it again as copy 2, which is the one
        # mistake a second press of an obvious button must not make.
        for choice in self.choices:
            if id(choice.segment) in written:
                choice.keep = False
        if written:
            self._fill()
        self.reported.emit(message)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt's name
        """Space ticks the selected row, whichever cell of it was clicked."""
        if (
            watched is self.tree
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Space
        ):
            choice = self.current()
            if choice is not None:
                item = self.tree.topLevelItem(self.choices.index(choice))
                item.setCheckState(
                    0,
                    Qt.CheckState.Unchecked
                    if choice.keep
                    else Qt.CheckState.Checked,
                )
                return True
        return super().eventFilter(watched, event)


__all__ = [
    "COLUMNS",
    "Choice",
    "SongPane",
    "Strip",
    "bands",
    "format_clock",
    "gather",
    "parse_clock",
    "plan_line",
    "report",
    "session_key",
    "sounded_like",
]
