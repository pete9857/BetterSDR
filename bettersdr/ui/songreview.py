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

**The strip is the part that makes a boundary settable.** It is the
player's now (`ui/widgets/player.py`), under both tabs of the Recordings
screen, because listening is something every recording wants and not only
one a station named songs in: before 2026-12-19 the transport lived here,
and a marine recording could not be heard on the screen that offered to cut
it. This pane lays its songs along the foot of that strip and sets a
boundary from the player's head - the yellow line, where the ear was. Seeing
the run of music that a title arrived in the middle of is what makes "it
starts here" a judgement rather than a guess, and zooming the strip in on
the head is what makes it a precise one.

Playback is `QtMultimedia`, which is the one place in the application that
decodes audio. Nothing else may: `audio/cut.py` exists precisely because a
recording is sliced without a decoder, and the songs are still written that
way, byte for byte. Where it is missing every boundary can still be typed.

Everything that can be decided without Qt is in `audio/extract.py`:
`moved`, `renamed`, `hand_made` and `judge` re-measure and re-judge a
segment, and `save_songs` writes whatever it is handed. What happened -
songs saved, a time that would not parse - is reported through `reported`
and drawn on the screen's one status line rather than a second one here.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..audio import extract
from ..audio.library import SongLibrary
from .theme import C, hover_text, set_role
from .widgets.elided import ElidedLabel
from .widgets.help import label_for
from .widgets.icons import glyph
from .widgets.player import PlayerPanel, Track, track_of_session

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
WHY_COLUMN = COLUMNS.index("Why")

# How far one press of a nudge button moves a boundary. A second is about the
# resolution of the notes underneath - one verdict a second - so a finer step
# would be moving a number the evidence cannot see.
NUDGE_S = 1.0
# How long `Play the end` plays before the end of a song, so the question
# "does it stop in the right place" can be answered without waiting out the
# record.
TAIL_S = 6.0
# The widest a column of the list grows to fit its words, and the least
# height the list is given: about four rows.
MAX_COLUMN_PX = 240
NAMES_MAX_PX = 820
MIN_LIST_PX = 126
# What a song added by hand is given to start with, before anybody drags it:
# about the length of a record, clipped to what is left of the recording.
NEW_SONG_S = 210.0

LEAD = (
    "Tick what is a song - Space ticks the selected row - and set either end "
    "from where the player is."
)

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


class SongPane(QWidget):
    """Look at what the rule found, say what is really a song, cut it out.

    Listening is the page's player, handed in: this pane points it at the
    recording a picked song belongs to, lays the songs along the foot of its
    strip, and sets a boundary from its head.
    """

    helpRequested = QtSignal(str)
    # What came of something: songs written, a time that was not one. The
    # window draws it on its status line.
    reported = QtSignal(str)
    # Songs were written, so the list of saved songs has changed.
    saved = QtSignal()

    def __init__(
        self, folder: Path, player: PlayerPanel, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.folder = Path(folder)
        self.player = player
        self.sessions: list[extract.Session] = []
        self.choices: list[Choice] = []
        # What was decided about each recording, kept while the selection
        # is somewhere else. Keyed on the notes files rather than the
        # `Session` object, because a Refresh of the list builds new ones.
        self._edits: dict[tuple[Path, ...], tuple[extract.Session, list[Choice]]] = {}
        # The session the player is pointed at when no song is picked, which
        # is the whole pane for a recording the station named nothing in:
        # Add a song starts from there.
        self._first: tuple[extract.Session, extract.Verdicts] | None = None
        # How many redraws are in flight. A counter rather than a flag,
        # because they nest: filling the list selects a row, which redraws
        # the editor, which redraws the row - and a flag that the innermost
        # one clears on its way out lets the rest of the fill be read as the
        # user ticking boxes. That unticked every song in the list.
        self._quiet = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(8)

        self.lead = ElidedLabel(LEAD)
        self.lead.setObjectName("songsLead")
        layout.addWidget(self.lead)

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
        # A long title is cut rather than pushing Why off the side: the
        # whole of it is in the box under the list once the row is picked.
        header.setMaximumSectionSize(MAX_COLUMN_PX)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        # Enough rows to walk, however little room the page has: the page
        # scrolls before this list shrinks to one row.
        self.tree.setMinimumHeight(MIN_LIST_PX)
        self.tree.setColumnHidden(RECORDING_COLUMN, True)
        # What the list is when the notes name no song: said, rather than a
        # row of headings over nothing.
        self.none = QLabel("")
        set_role(self.none, "empty")
        self.none.setWordWrap(True)
        self.none.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.list_stack = QStackedWidget()
        self.list_stack.addWidget(self.tree)
        self.list_stack.addWidget(self.none)
        layout.addWidget(self.list_stack, 1)

        # The picked song, and nothing when none is.
        self.editor = QWidget()
        self.editor.setLayout(self._build_editor())
        layout.addWidget(self.editor)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.add_button = self._button(buttons, f"{glyph('add')}  Add a song", self._add)
        self.add_button.setToolTip(hover_text(
            "Cut a stretch the station never named. It begins where the player "
            "is; give it an artist and a title."
        ))
        self.remove_button = self._button(buttons, "Remove", self._remove)
        self.remove_button.setToolTip("Take a song added by hand off the list.")
        self.reset_button = self._button(buttons, "Reset", self._reset)
        self.reset_button.setToolTip("Put every row back to what the app decided.")
        buttons.addSpacing(10)
        # What the button will do, beside the button, so the page's status
        # line is free to say what it did.
        self.plan = ElidedLabel("")
        self.plan.setObjectName("songsPlan")
        buttons.addWidget(self.plan, 1)
        self.save_button = self._button(buttons, "Save ticked songs", self._save)
        set_role(self.save_button, "primary")
        self.save_button.setToolTip(hover_text(
            "Cut every ticked song into the Songs folder, one file each, "
            "named for the artist and title. The recording is left alone."
        ))
        layout.addLayout(buttons)

        if not self.player.available:  # pragma: no cover
            for widget in self._transport:
                widget.setVisible(False)
        self._fill()

    # -- the selection -----------------------------------------------------

    def set_sessions(
        self,
        sessions: list[extract.Session],
        prefer: extract.Session | None = None,
    ) -> None:
        """Point the pane at these recordings.

        A recording seen before comes back with everything decided about it;
        one not seen before is run through the rule, which is a read of its
        notes and quick. The first song of `prefer` is the one picked, so the
        player stays on the recording picked in the list.
        """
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
            focus = self.sessions[0]
            if prefer is not None:
                wanted = session_key(prefer)
                focus = next(
                    (s for s in self.sessions if session_key(s) == wanted), focus
                )
            self._first = (focus, extract.Verdicts(focus.events))
        self.tree.setColumnHidden(RECORDING_COLUMN, len(self.sessions) < 2)
        self._fill(pick=self._first_row_of(self._first[0]) if self._first else 0)

    def _first_row_of(self, session: extract.Session) -> int:
        for row, choice in enumerate(self.choices):
            if choice.session is session:
                return row
        return 0

    def _split(self) -> list[list[Choice]]:
        """The current choices, one list per current session."""
        return [
            [choice for choice in self.choices if choice.session is session]
            for session in self.sessions
        ]

    def shutdown(self) -> None:
        """Nothing of its own to let go of: the player is the page's."""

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
        grid.setContentsMargins(0, 2, 0, 2)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.artist = QLineEdit()
        self.title = QLineEdit()
        for box, caption in ((self.artist, "Artist"), (self.title, "Title")):
            box.setPlaceholderText(caption)
            box.editingFinished.connect(self._name_edited)
        names = QHBoxLayout()
        names.setContentsMargins(0, 0, 0, 0)
        names.setSpacing(8)
        names.addWidget(self.artist, 1)
        names.addWidget(QLabel("-"))
        names.addWidget(self.title, 2)
        grid.addWidget(self._caption("Tagged as"), 0, 0)
        holder = QWidget()
        holder.setLayout(names)
        # An artist and a title, not a paragraph: on a wide screen the two
        # boxes ran 2,000 px for twenty letters.
        holder.setMaximumWidth(NAMES_MAX_PX)
        grid.addWidget(holder, 0, 1)

        self._transport: list[QWidget] = []
        self.start_box, start_row = self._boundary_row(True)
        self.end_box, end_row = self._boundary_row(False)
        grid.addWidget(self._caption("Starts at"), 1, 0)
        grid.addWidget(start_row, 1, 1)
        grid.addWidget(self._caption("Ends at"), 2, 0)
        grid.addWidget(end_row, 2, 1)
        grid.setColumnStretch(1, 1)
        return grid

    def _caption(self, text: str) -> QWidget:
        label = label_for(text, topic="song-review")
        if hasattr(label, "helpRequested"):
            label.helpRequested.connect(self.helpRequested.emit)
        return label

    def _boundary_row(self, is_start: bool) -> tuple[QLineEdit, QWidget]:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        box = QLineEdit()
        box.setFixedWidth(96)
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
            button.setFixedWidth(32)
            button.setToolTip(hover_text(tip))
            button.clicked.connect(
                lambda _=False, d=delta, s=is_start: self._nudge(s, d)
            )
            row.addWidget(button)
        here = QPushButton("Set from where I am listening")
        here.setAutoDefault(False)
        here.setToolTip(hover_text(
            "Put this end at the player's yellow line - where you are listening."
        ))
        here.clicked.connect(lambda _=False, s=is_start: self._set_from_head(s))
        row.addWidget(here)
        self._transport.append(here)
        if is_start:
            listen = QPushButton(f"{glyph('play')}  Play from its start")
            listen.setToolTip("Listen from where the song begins.")
            listen.clicked.connect(self._play_start)
            self.play_start_button = listen
        else:
            listen = QPushButton(f"{glyph('play')}  Play its end")
            listen.setToolTip(
                hover_text(f"Listen to its last {TAIL_S:.0f} seconds, then stop.")
            )
            listen.clicked.connect(self._play_end)
            self.play_end_button = listen
        listen.setAutoDefault(False)
        set_role(listen, "subtle")
        row.addWidget(listen)
        self._transport.append(listen)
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

    def _fill(self, pick: int | None = None) -> None:
        """Redraw every row. Cheap: the list is tens of rows, never thousands."""
        picked = self.tree.currentIndex().row() if pick is None else pick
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
                item.setToolTip(WHY_COLUMN, hover_text(choice.why))
                if not choice.keep:
                    for column in range(len(COLUMNS)):
                        item.setForeground(column, QColor(C.TEXT_3))
        if self.choices:
            row = min(max(picked, 0), len(self.choices) - 1)
            self.tree.setCurrentItem(self.tree.topLevelItem(row))
        self.none.setText(plan_line([]) if self.sessions else "")
        self.list_stack.setCurrentWidget(self.tree if self.choices else self.none)
        # Always, rather than only where the selection moved. An empty list
        # emits no selection at all, and that is the case where the player is
        # the only thing on the screen that can do anything.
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
        if 0 <= row < len(self.choices) and self.list_stack.currentWidget() is self.tree:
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
            item.setToolTip(WHY_COLUMN, hover_text(choice.why))
            item.setCheckState(
                0, Qt.CheckState.Checked if choice.keep else Qt.CheckState.Unchecked
            )
        self.refresh_strip()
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

    def _focus(self) -> extract.Session | None:
        """The recording the picked song belongs to, or the one the list
        has picked."""
        choice = self.current()
        if choice is not None:
            return choice.session
        return self._first[0] if self._first is not None else None

    def _track_session(self) -> extract.Session | None:
        """Which of this pane's recordings the player is playing, if any."""
        track = self.player.track
        if track is None:
            return None
        for session in self.sessions:
            mine = track_of_session(session)
            if mine is not None and mine.key == track.key:
                return session
        return None

    def _row_picked(self) -> None:
        choice = self.current()
        with self._hush():
            if choice is None:
                for box in (self.artist, self.title, self.start_box, self.end_box):
                    box.clear()
            else:
                self.artist.setText(choice.segment.tag.artist)
                self.title.setText(choice.segment.tag.title)
                self.start_box.setText(format_clock(choice.segment.start_s))
                self.end_box.setText(format_clock(choice.segment.end_s))
        self.editor.setVisible(choice is not None)
        if choice is not None and self._track_session() is not choice.session:
            # A song on another of the picked recordings: the player goes
            # there, because "play from its start" means this one.
            track: Track | None = track_of_session(choice.session)
            if track is not None:
                self.player.set_track(track)
        if choice is not None:
            self.player.place_head(choice.segment.start_s)
        self.remove_button.setEnabled(
            choice is not None and "added by hand" in choice.segment.reasons
        )
        self.add_button.setEnabled(self._first is not None)
        for widget in self._transport:
            widget.setEnabled(choice is not None and self.player.available)
        self.reset_button.setEnabled(bool(self.choices))
        self.refresh_strip()

    def refresh_strip(self) -> None:
        """Lay this pane's songs along the foot of the player's strip, for
        whichever of its recordings the player is on."""
        session = self._track_session()
        if session is None:
            self.player.strip.show_songs([])
            return
        choice = self.current()
        self.player.strip.show_songs(
            [
                (other.segment.start_s, other.segment.end_s, other.keep, other is choice)
                for other in self.choices
                if other.session is session
            ]
        )

    def _say(self) -> None:
        self.plan.setText(plan_line(self.choices) if self.choices else "")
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
        at = self.player.position_s
        segment = choice.segment
        if is_start:
            self._move(choice, at, max(at, segment.end_s))
        else:
            self._move(choice, min(at, segment.start_s), at)

    def _add(self) -> None:
        session = self._track_session() or self._focus()
        if session is None:
            return
        verdicts = extract.Verdicts(session.events)
        at = self.player.position_s if self._track_session() is session else 0.0
        segment = extract.hand_made(
            session, verdicts, at, min(session.seconds, at + NEW_SONG_S)
        )
        self.choices.append(Choice(session, verdicts, segment, True, segment, False))
        self._fill(pick=len(self.choices) - 1)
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

    def _play_start(self) -> None:
        choice = self.current()
        if choice is not None:
            self.player.play(choice.segment.start_s)

    def _play_end(self) -> None:
        choice = self.current()
        if choice is not None:
            self.player.play(
                max(0.0, choice.segment.end_s - TAIL_S), choice.segment.end_s
            )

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
        self.player.release()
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
            self.saved.emit()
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
    "format_clock",
    "gather",
    "parse_clock",
    "plan_line",
    "report",
    "session_key",
    "sounded_like",
]
