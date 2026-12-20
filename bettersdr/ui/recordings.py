"""The Recordings screen: what is in the folder, to listen to and to work on.

A page on the model of `aircraft_view.py` - a list beside what is picked
from it, and every interesting decision in a Qt-free module underneath.
`audio/catalog.py` reads the folder - the recordings off their notes, the
saved songs off their tags, the re-cuts off their names - and
`audio/extract.py` finds the songs and the dead air and cuts them out; this
screen chooses what, plays it, and says what happened.

**The fifth page, and a player first** (Amendment 27, step 6). Its list
used to be a nine-column table a row and a half tall over a song editor
drawn with nothing in it, and the only way to hear a recording was the
Songs tab's four buttons - so a marine or airband recording, which the page
sent to Remove silence, could not be heard at all, and eight recordings in
the user's own folder were greyed out unplayable. Now the list is cards
beside the recording picked from it, and that recording has a player with
a strip to seek on and zoom into, skips, a clock and a volume, whatever band
it came from. The two tabs over the player are what can be made from it;
the player is the foot of the page, under *Save ticked songs*, and outside
the part that scrolls, so a short window never takes it out of reach.

**Three kinds of file, one list at a time.** Recordings, the saved songs cut
from them, and the re-cuts Remove silence wrote, chosen by the chips over
the list, each with how many there are - so a song saved on the Songs tab
can be heard on this page too, and a chip never looks like a list that
found nothing. A file that cannot be worked on is listed anyway, with the
reason beside it: one with no notes or no readings in them plays and is not
cut, and a raw IQ capture, which is not sound, says so and still offers
Show in folder and Delete.

**Delete is the Recycle Bin, asked once.** A recording and its notes go
together; a recording still being written is the recorder's until it stops.
Nothing is ever deleted outright, because the Recycle Bin is the way back a
beginner already knows.

**The radio is muted while this is the screen on show.** A recording and the
air playing at once is two things at once. The main window does it, by way
of the listening screen's own Mute box - ticked on the way here, unticked on
the way out if it was this that ticked it - through the box rather than
behind it, because an unticked box over silence is the app lying about its
own state. Neither view knows the other exists; the crossing is
`MainWindow._show_page`, the same as every other one. The player says so,
and leaving the page stops it, because the radio is coming back.

The page and both tabs are at every level, because they are file operations
rather than radio controls. The numbers behind Remove silence get rows here
from Standard, and the file's own name from Standard too.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, QFile, QItemSelectionModel, QProcess, Qt, QUrl
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..audio import catalog, extract
from ..audio.catalog import RECORDING, RECUT, SONG, Catalog, Item
from ..audio.library import SongLibrary
from ..scan import bandplan
from .learn import has
from .levels import Level
from .songreview import SongPane
from .theme import C, hover_text, qss, set_role
from .widgets import panel
from .widgets.elided import ElidedLabel
from .widgets.flow import FlowLayout
from .widgets.help import HelpButton, HelpLabel, label_for
from .widgets.icons import glyph
from .widgets.player import PlayerPanel, track_of
from .widgets.recordingcard import (
    ITEM_ROLE,
    ORDERS,
    PLAYING_ROLE,
    CardDelegate,
    count_text,
    facts_text,
    format_length,
    format_when,
    ordered,
    selection_title,
)

SUBTITLE = "Listen back to what the radio recorded, and cut songs or silence out of it."

# The two tabs over the player, by index.
SONGS_TAB = 0
SILENCE_TAB = 1

# What Remove silence writes, in the words the button offers.
OUTPUTS = (
    ("One file, with the silence taken out", extract.COMPACTED),
    ("One file per transmission", extract.PER_TRANSMISSION),
)

# The chips over the list, in order.
KIND_CHIPS = (
    (RECORDING, "Recordings"),
    (SONG, "Saved songs"),
    (RECUT, "Re-cuts"),
)

# From this width the list is beside the recording picked from it, as the
# aircraft list is beside its map; under it, the list is over it.
SIDE_BY_SIDE_PX = 1100
# The list's width beside: a share of the page, held between what a card
# needs to say its title and its facts and what it can use.
LIST_COLUMN_SHARE = 0.32
LIST_COLUMN_PX = (360, 470)
# The list's share of the height when it is over the recording.
OPENING_SHARES = (0.42, 0.58)
# Below this height the page drops its subtitle, as the Trunked page does.
SHORT_PAGE_PX = 560
# The explanation for an empty folder is at most this wide, as the other
# pages' are.
INTRO_MAX_PX = 760

VIEW_STYLE = qss("""
QWidget#recordings, QWidget#recordingsBody { background: @bg; }
QListWidget#recordingList { background: @bg; border: none; padding: 0px; }
QLabel#detailTitle { font-size: 18px; font-weight: 600; color: @text; }
QLabel#detailFacts { font-size: 13px; color: @text-2; }
QLabel#detailFile { font-size: 12px; color: @text-3; }
QLabel#songsLead, QLabel#songsPlan { font-size: 12px; color: @text-2; }
QLabel#workNote { font-size: 13px; color: @text-2; }
""")


def list_column_px(page_width: int) -> int:
    """How wide the list is beside the recording, on a page this wide."""
    low, high = LIST_COLUMN_PX
    return int(min(high, max(low, page_width * LIST_COLUMN_SHARE)))


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' if count != 1 else ''}"


def _broadcast(row: extract.Row) -> bool:
    """A station on the air all the time, where a transmission is the whole
    recording and counting them says nothing."""
    band = bandplan.find(row.center_hz) if row.center_hz > 0 else None
    return band is not None and band.continuous


def describe_selection(rows: list[extract.Row]) -> str:
    """One line about what is picked, for the status line while idle.

    Said in terms of what the recording holds, never of what it lacks. A
    marine channel names no songs, and a line that led with that would call
    an hour of transmissions empty; it is the transmissions that are
    counted there, and the songs only where a station named some. A
    broadcast that named none is its length, and not "1 transmission".
    """
    usable = [row for row in rows if row.usable]
    if not usable:
        return "Select one or more recordings to work on."
    seconds = sum(row.seconds for row in usable)
    songs = sum(row.songs for row in usable)
    transmissions = sum(row.transmissions for row in usable)
    dead = sum(row.dead_share * row.seconds for row in usable)
    parts = [f"{_plural(len(usable), 'recording')} selected, {format_length(seconds)}"]
    if songs:
        parts.append(f"in all. The notes name {_plural(songs, 'song')}")
    elif all(_broadcast(row) for row in usable):
        parts[-1] += " in all"
    elif transmissions:
        heard = format_length(seconds - dead)
        parts.append(
            f"in all: {_plural(transmissions, 'transmission')}, {heard} of sound"
        )
    else:
        parts.append("in all, and the notes say nothing was heard in it")
    if seconds > 0 and dead > 0:
        parts[-1] += f", and about {dead / seconds * 100:.0f}% of it is dead air."
    else:
        parts[-1] += ", and none of it is dead air."
    return " ".join(parts)


def tab_for(rows: list[extract.Row]) -> int:
    """Which tab has something to say about this selection.

    Songs where a station named some; otherwise Remove silence, because a
    recording nobody named a song in is a two-way channel, and what is done
    with one of those is take the dead air out. A tab that stayed on Songs
    would greet every marine recording with a blank list.
    """
    return SONGS_TAB if any(row.songs for row in rows if row.usable) else SILENCE_TAB


def silence_report(result: extract.Recut, folder: Path) -> str:
    files = len(result.written)
    if not files:
        return " ".join(result.messages) or "Nothing was written."
    saved = format_length(result.removed_s)
    line = (
        f"Wrote {files} file{'s' if files != 1 else ''} to {folder.name}, "
        f"{saved} of silence and static shorter than the original."
    )
    if result.messages:
        line += " " + " ".join(result.messages)
    return line


def facts_line(items: list[Item], level: Level) -> str:
    """The line under the heading: one item's facts, or several's total."""
    if not items:
        return ""
    if len(items) == 1:
        return facts_text(items[0], level)
    seconds = sum(item.seconds for item in items)
    return f"{format_length(seconds)} in all"


def file_line(items: list[Item]) -> str:
    """Which file it is in the folder, for finding it there."""
    if len(items) != 1 or not items[0].files:
        return ""
    files = items[0].files
    more = len(files) - 1
    return files[0].name + (f"  (+{more} more)" if more else "")


def note_for(items: list[Item]) -> str:
    """What the space over the player says where the tabs cannot help."""
    if not items:
        return ""
    kinds = {item.kind for item in items}
    if kinds == {SONG}:
        return (
            "Saved songs are cut from a recording on the Songs tab, one file "
            "each, into the Songs folder. They play here as they were cut; "
            "any music player can open them too."
        )
    if kinds == {RECUT}:
        return (
            "Re-cuts are what Remove silence wrote, into the Re-Cut audio "
            "folder: a recording with its silence and static taken out."
        )
    problems = [item.problem or item.unplayable for item in items]
    found = next((problem for problem in problems if problem), "")
    return found or "These cannot be cut."


def intro_paragraphs(level: Level) -> list[str]:
    """What the page is for, said once, where the list will be."""
    where = (
        "Record everything on this frequency, in the Recording section of the "
        "Listen page"
    )
    paragraphs = [
        "Nothing has been recorded yet. What the radio records is listed "
        "here, newest first, to listen back to.",
        f"To record something, tune to it and press {where}. It records until "
        "you stop it, with notes beside each file saying what the station "
        "said and what the sound was like.",
        "From a recording of a music station, the Songs tab cuts out the "
        "songs it named, one file each. From a walkie-talkie, marine or "
        "aircraft channel, Remove silence writes it again with the silence "
        "and static taken out. The originals are never changed.",
    ]
    if level >= Level.STANDARD:
        paragraphs[1] += (
            " Record calls on the Trunked page records there too, one "
            "conversation to a file."
        )
    return paragraphs


def move_to_trash(path: Path) -> bool:
    """The Recycle Bin, on Windows; whatever the desktop calls it elsewhere."""
    return bool(QFile.moveToTrash(str(path)))


def _confirm(parent: QWidget, title: str, text: str, action: str) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(QMessageBox.Icon.Question)
    yes = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(yes)
    box.exec()
    return box.clickedButton() is yes


class RecordingsView(QWidget):
    """Pick a recording; listen to it; extract its songs or remove its dead air."""

    helpRequested = QtSignal(str)

    def __init__(
        self,
        folder: Path,
        level: Level = Level.SIMPLE,
        parent: QWidget | None = None,
        *,
        trash: Callable[[Path], bool] = move_to_trash,
        confirm: Callable[[str, str, str], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self.folder = Path(folder)
        self.level = level
        self._trash = trash
        self._confirm = confirm or (
            lambda title, text, action: _confirm(self, title, text, action)
        )
        self.setObjectName("recordings")
        self.setStyleSheet(VIEW_STYLE)
        self.catalog = Catalog()
        self.kind = RECORDING
        self.order = ORDERS[0][1]
        # What was picked in each list, by key, so a re-read of the folder
        # and a trip to another chip both come back to it.
        self._picked: dict[str, list[tuple[str, ...]]] = {}
        self._current: dict[str, tuple[str, ...]] = {}
        self._filling = False
        self._side_by_side: bool | None = None
        self._list_dragged = False
        # The tab follows the selection - Songs for a station that named
        # some, Remove silence for everything else - until a tab is clicked,
        # and from then on the choice is the user's.
        self._tab_chosen = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 12)
        outer.setSpacing(10)
        outer.addLayout(self._build_header())

        self.body = QStackedWidget()
        self.body.setObjectName("recordingsBody")
        self.body.addWidget(self._build_intro_area())
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self._build_list_column())
        # The player first, because the Songs tab sets boundaries from it.
        self.player = PlayerPanel()
        self.player.playingChanged.connect(self._playing_changed)
        # Scrolled rather than squeezed: the songs and their editor are
        # taller than a 900 x 600 window has under the list, and without
        # this the page's minimum was 779 px - taller than the window.
        self.detail_area = QScrollArea()
        self.detail_area.setWidgetResizable(True)
        self.detail_area.setFrameShape(QFrame.Shape.NoFrame)
        self.detail_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._paint_viewport(self.detail_area)
        self.detail_area.setWidget(self._build_detail())
        # The player at the foot, under Save ticked songs, and outside the
        # scrolled part, so a short window never scrolls it out of reach.
        detail_column = QWidget()
        column = QVBoxLayout(detail_column)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        column.addWidget(self.detail_area, 1)
        column.addWidget(self.player)
        self.split.addWidget(detail_column)
        self.split.splitterMoved.connect(self._split_moved)
        self.body.addWidget(self.split)
        outer.addWidget(self.body, 1)
        # The page's one status line, under everything rather than in the
        # scrolled half, where a short window scrolled it out of sight.
        self.status = ElidedLabel("")
        self.status.setObjectName("status")
        outer.addWidget(self.status)

        self.set_level(level)
        self.refresh()

    # -- the page protocol -------------------------------------------------

    def start(self) -> None:
        """Arriving: re-read the folder, because a recording may have ended
        since it was last read. Cheap - it is the notes, never the audio -
        and the selection, what is loaded and every edit in the Songs tab
        survive it."""
        self.refresh()

    def stop(self) -> None:
        """Leaving: stop listening and let go of the file. The radio is
        coming back, and a recording playing under it is the thing the mute
        exists to prevent, from the other side."""
        self.player.shutdown()
        self.songs.shutdown()

    # -- building ----------------------------------------------------------

    def _build_header(self) -> QVBoxLayout:
        header = QVBoxLayout()
        header.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(6)
        heading = QLabel("Recordings")
        set_role(heading, "title")
        row.addWidget(heading)
        if has("recordings"):
            help_button = HelpButton("recordings")
            help_button.helpRequested.connect(self.helpRequested.emit)
            row.addWidget(help_button)
        row.addStretch(1)
        self.folder_button = self._button(
            row, f"{glyph('folder')}  Open folder", self._open_folder, "subtle"
        )
        self.folder_button.setToolTip(
            hover_text(f"Show {self.folder} in a folder window.")
        )
        self.refresh_button = self._button(
            row, f"{glyph('refresh')}  Refresh", self.refresh, "subtle"
        )
        self.refresh_button.setToolTip("Read the folder again.")
        header.addLayout(row)
        self.subheading = QLabel(SUBTITLE)
        set_role(self.subheading, "subtitle")
        header.addWidget(self.subheading)
        return header

    def _button(
        self, layout, text: str, slot: Callable, role: str | None = None
    ) -> QPushButton:
        button = QPushButton(text)
        # Return in a text box of the Songs tab must not reach a button on
        # this page: some of them write files.
        button.setAutoDefault(False)
        button.setDefault(False)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if role:
            set_role(button, role)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def _build_intro_area(self) -> QScrollArea:
        """An empty folder: what the page is for, where the list will be."""
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 8, 0, 0)
        # Centred between two stretches rather than by an alignment flag:
        # a box that aligns an item measures its wrapped text at the whole
        # row's width (Amendment 27, step 2).
        row.addStretch(1)
        self.intro = QFrame()
        set_role(self.intro, "panel")
        box = QVBoxLayout(self.intro)
        box.setContentsMargins(24, 20, 24, 22)
        box.setSpacing(10)
        title = QLabel("Your recordings will be here")
        set_role(title, "heading")
        box.addWidget(title)
        self.intro_body: list[QLabel] = []
        for _ in intro_paragraphs(Level.STANDARD):
            label = QLabel("")
            set_role(label, "body")
            label.setWordWrap(True)
            box.addWidget(label)
            self.intro_body.append(label)
        link = label_for("More about recordings", topic="recordings")
        if isinstance(link, HelpLabel):
            link.helpRequested.connect(self.helpRequested.emit)
        box.addWidget(link, 0, Qt.AlignmentFlag.AlignLeft)
        row.addWidget(self.intro, 0, Qt.AlignmentFlag.AlignTop)
        row.addStretch(1)
        page.installEventFilter(self)
        self._intro_page = page
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._paint_viewport(area)
        area.setWidget(page)
        return area

    def _build_list_column(self) -> QWidget:
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Which kind of file is listed, each chip with how many - so a chip
        # with nothing behind it says so before it is pressed.
        holder = QWidget()
        # The sort order at the right of the same row, dropping under the
        # chips where they leave no room - which beside the recording they
        # do not, and over it on a small window they do.
        chips = FlowLayout(holder, spacing=6, push_last=True)
        self.kind_group = QButtonGroup(self)
        self.kind_group.setExclusive(True)
        self.kind_chips: dict[str, QPushButton] = {}
        for kind, _ in KIND_CHIPS:
            chip = QPushButton("")
            set_role(chip, "chip")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setAutoDefault(False)
            chip.clicked.connect(lambda _=False, k=kind: self.show_kind(k))
            self.kind_group.addButton(chip)
            chips.addWidget(chip)
            self.kind_chips[kind] = chip
        self.kind_chips[RECORDING].setChecked(True)
        self.sort = QComboBox()
        for caption, value in ORDERS:
            self.sort.addItem(caption, value)
        self.sort.setToolTip("The order the list is in.")
        self.sort.activated.connect(self._sort_chosen)
        panel.guard_wheel(self.sort)
        chips.addWidget(self.sort)
        layout.addWidget(holder)

        self.list = QListWidget()
        self.list.setObjectName("recordingList")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.delegate = CardDelegate(self.list, self.level)
        self.list.setItemDelegate(self.delegate)
        self.list.itemSelectionChanged.connect(self._selection_changed)
        self.list.currentItemChanged.connect(self._current_changed)
        self.list.itemDoubleClicked.connect(self._double_clicked)
        self.list.installEventFilter(self)
        self.list.setToolTip(hover_text(
            "Click to pick, Ctrl or Shift to pick several, Space to play or "
            "pause, + and - to zoom the player, Delete to move to the Recycle "
            "Bin."
        ))
        self.empty = QLabel("")
        set_role(self.empty, "empty")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.empty.setContentsMargins(4, 8, 4, 0)
        self.list_stack = QStackedWidget()
        self.list_stack.addWidget(self.list)
        self.list_stack.addWidget(self.empty)
        layout.addWidget(self.list_stack, 1)
        column.setMinimumWidth(LIST_COLUMN_PX[0] - 60)
        return column

    def _build_detail(self) -> QWidget:
        detail = QWidget()
        layout = QVBoxLayout(detail)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(6)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.detail_title = ElidedLabel("")
        self.detail_title.setObjectName("detailTitle")
        words.addWidget(self.detail_title)
        self.detail_facts = ElidedLabel("")
        self.detail_facts.setObjectName("detailFacts")
        words.addWidget(self.detail_facts)
        self.detail_file = ElidedLabel("")
        self.detail_file.setObjectName("detailFile")
        words.addWidget(self.detail_file)
        head.addLayout(words, 1)
        self.show_button = self._button(
            head, f"{glyph('folder')}  Show in folder", self._show_in_folder, "subtle"
        )
        self.show_button.setToolTip("Open its folder with the file picked.")
        self.delete_button = self._button(
            head, f"{glyph('delete')}  Delete", self._delete, "subtle"
        )
        self.delete_button.setToolTip(hover_text(
            "Move it to the Recycle Bin, with its notes. The Recycle Bin can "
            "put it back."
        ))
        for button in (self.show_button, self.delete_button):
            head.setAlignment(button, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)

        self.tabs = QTabWidget()
        self.songs = SongPane(self.folder, self.player)
        self.songs.helpRequested.connect(self.helpRequested.emit)
        self.songs.reported.connect(self.status_line)
        self.songs.saved.connect(self._songs_saved)
        self.tabs.addTab(self.songs, "Songs")
        self.tabs.addTab(self._build_silence(), "Remove silence")
        # `tabBarClicked` and not `currentChanged`, because the latter fires
        # for the page's own switching too.
        self.tabs.tabBarClicked.connect(self._tab_clicked)
        self.note = QLabel("")
        self.note.setObjectName("workNote")
        self.note.setWordWrap(True)
        self.note.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.note.setContentsMargins(2, 4, 2, 0)
        self.work = QStackedWidget()
        self.work.addWidget(self.tabs)
        self.work.addWidget(self.note)
        layout.addWidget(self.work, 1)
        return detail

    def _build_silence(self) -> QWidget:
        """The Remove silence tab: what it writes, its numbers, its button."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 4)
        layout.setSpacing(10)

        lead = QLabel(
            "Write the picked recordings again without their silence and "
            "static, into the Re-Cut audio folder. The originals are left alone."
        )
        lead.setWordWrap(True)
        set_role(lead, "body")
        layout.addWidget(lead)

        # The numbers behind Remove silence. Rows from Standard up, because
        # somebody at Simple asked for the silence taken out and not for a
        # decision about what a pause is.
        options = QGridLayout()
        options.setHorizontalSpacing(10)
        options.setVerticalSpacing(6)
        self.output = QComboBox()
        for caption, value in OUTPUTS:
            self.output.addItem(caption, value)
        self.output.setToolTip(hover_text(
            "A broadcast or a quiet channel reads best as one file; marine, "
            "airband and walkie-talkie traffic reads best as one file per "
            "transmission, the way a scanner log does."
        ))
        self._option_rows: list[tuple[Level, QWidget, QWidget]] = []
        self._add_option(options, "Write", self.output, Level.SIMPLE)

        self.min_gap = QDoubleSpinBox()
        self.min_gap.setRange(0.0, 60.0)
        self.min_gap.setSingleStep(0.5)
        self.min_gap.setDecimals(1)
        self.min_gap.setSuffix(" s")
        self.min_gap.setValue(extract.MIN_GAP_S)
        self.min_gap.setToolTip(hover_text(
            "A silence shorter than this is a pause inside a conversation and "
            "stays in, so the file breathes where the speaker did."
        ))
        self._add_option(
            options, "Keep pauses shorter than", self.min_gap, Level.STANDARD
        )

        # The pause left between transmissions in the one file. Its floor is
        # the margins, set below: a pause shorter than what keeps the
        # syllables is not on offer, and the box says so by refusing.
        self.gap = QDoubleSpinBox()
        self.gap.setRange(0.0, 30.0)
        self.gap.setSingleStep(0.5)
        self.gap.setDecimals(1)
        self.gap.setSuffix(" s")
        self.gap.setValue(extract.GAP_S)
        self.gap.setToolTip(hover_text(
            "How much quiet is left between one transmission and the next in "
            "the one file, taken from the recording itself. Butted straight "
            "together they talk over each other's tails; longer is easier to "
            "follow. Makes no difference to one file per transmission."
        ))
        self._add_option(options, "Leave between transmissions", self.gap, Level.STANDARD)

        margins = QHBoxLayout()
        margins.setContentsMargins(0, 0, 0, 0)
        margins.setSpacing(6)
        self.preroll = QDoubleSpinBox()
        self.hang = QDoubleSpinBox()
        for box, value in (
            (self.preroll, extract.PREROLL_S),
            (self.hang, extract.HANG_S),
        ):
            box.setRange(0.0, 10.0)
            box.setSingleStep(0.1)
            box.setDecimals(1)
            box.setSuffix(" s")
            box.setValue(value)
        self.preroll.setToolTip("How much is kept ahead of each transmission.")
        self.hang.setToolTip("How much is kept after each transmission.")
        self.preroll.valueChanged.connect(self._margins_changed)
        self.hang.valueChanged.connect(self._margins_changed)
        self._margins_changed()
        margins.addWidget(self.preroll)
        margins.addWidget(QLabel("before,"))
        margins.addWidget(self.hang)
        margins.addWidget(QLabel("after"))
        margins.addStretch(1)
        holder = QWidget()
        holder.setLayout(margins)
        self._add_option(options, "Keep a margin of", holder, Level.EXPERT)
        options.setColumnStretch(1, 1)
        layout.addLayout(options)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.silence_button = self._button(
            buttons, "Remove silence", self._remove_silence, "primary"
        )
        layout.addLayout(buttons)
        layout.addStretch(1)
        return page

    def _margins_changed(self) -> None:
        """The pause can be no shorter than the margins either side of it."""
        self.gap.setMinimum(float(self.preroll.value()) + float(self.hang.value()))

    def _add_option(
        self, grid: QGridLayout, caption: str, widget: QWidget, level: Level
    ) -> None:
        row = grid.rowCount()
        label = label_for(caption, topic="recordings")
        if hasattr(label, "helpRequested"):
            label.helpRequested.connect(self.helpRequested.emit)
        for child in widget.findChildren(QWidget) + [widget]:
            if isinstance(child, QDoubleSpinBox | QComboBox):
                panel.guard_wheel(child)
        grid.addWidget(label, row, 0)
        grid.addWidget(widget, row, 1, Qt.AlignmentFlag.AlignLeft)
        self._option_rows.append((level, label, widget))

    @staticmethod
    def _paint_viewport(area: QScrollArea) -> None:
        """The page's background behind a scroll area, by palette - never by
        stylesheet, which drags every label under it into painting a frame."""
        viewport = area.viewport()
        viewport.setAutoFillBackground(True)
        palette = viewport.palette()
        palette.setColor(viewport.backgroundRole(), QColor(C.BG))
        viewport.setPalette(palette)

    # -- shape -------------------------------------------------------------

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt's name
        if watched is self._intro_page and event.type() == QEvent.Type.Resize:
            # A wrapping label in a centred box needs the box at a fixed
            # width, or its height never settles (Amendment 27, step 1).
            room = event.size().width()
            self.intro.setFixedWidth(max(240, min(INTRO_MAX_PX, room)))
        elif (
            watched is getattr(self, "list", None)
            and event.type() == QEvent.Type.KeyPress
        ):
            key = event.key()
            if key == Qt.Key.Key_Space and not event.isAutoRepeat():
                self.player.toggle()
                return True
            if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                self.player.zoom_in()
                return True
            if key == Qt.Key.Key_Minus:
                self.player.zoom_out()
                return True
            if key == Qt.Key.Key_Delete:
                self._delete()
                return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self.subheading.setVisible(self.height() >= SHORT_PAGE_PX)
        self._arrange()

    def _split_moved(self, _pos: int, _index: int) -> None:
        if self._side_by_side:
            self._list_dragged = True

    def _arrange(self) -> None:
        """The list beside the recording on a wide page, over it on a narrow
        one. Beside, it follows the window's width until its handle is
        dragged; after that it is the user's width."""
        wide = self.width() >= SIDE_BY_SIDE_PX
        turned = wide != self._side_by_side
        if not turned and (not wide or self._list_dragged):
            return
        self._side_by_side = wide
        if wide:
            if turned:
                self.split.setOrientation(Qt.Orientation.Horizontal)
                self.split.setStretchFactor(0, 0)
                self.split.setStretchFactor(1, 1)
            margins = self.layout().contentsMargins()
            room = max(self.width() - margins.left() - margins.right(), 1)
            column = list_column_px(self.width())
            self.split.setSizes([column, room - column])
        else:
            self._list_dragged = False
            self.split.setOrientation(Qt.Orientation.Vertical)
            # Both stretch, so a shorter window takes from each in proportion
            # rather than all from the recording, which put the player out
            # of sight under a list of five cards at 900 x 600.
            self.split.setStretchFactor(0, 1)
            self.split.setStretchFactor(1, 2)
            self.split.setSizes([int(share * 1000) for share in OPENING_SHARES])

    @property
    def side_by_side(self) -> bool:
        return bool(self._side_by_side)

    # -- levels ------------------------------------------------------------

    def set_level(self, level: Level) -> None:
        self.level = level
        for at, label, widget in self._option_rows:
            shown = level >= at
            label.setVisible(shown)
            widget.setVisible(shown)
        self.delegate.level = level
        self.list.viewport().update()
        for label, text in zip(self.intro_body, intro_paragraphs(level), strict=True):
            label.setText(text)
        self._show_detail()

    # -- contents ----------------------------------------------------------

    def refresh(self) -> None:
        """Re-read the folder. Cheap: the notes, the tags and the names,
        never the audio - except to measure a file whose notes cannot say
        how long it is, and that is remembered."""
        self._remember_picks()
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.catalog = catalog.read(self.folder)
        except OSError as exc:
            self.catalog = Catalog()
            self.status_line(f"Could not read {self.folder}: {exc}")
        for kind, caption in KIND_CHIPS:
            count = len(self.catalog.of(kind))
            self.kind_chips[kind].setText(f"{caption}  {count}")
        self.body.setCurrentIndex(0 if self.catalog.empty else 1)
        self._fill()

    def show_kind(self, kind: str) -> None:
        """List recordings, saved songs or re-cuts."""
        if kind == self.kind:
            self.kind_chips[kind].setChecked(True)
            return
        self._remember_picks()
        self.kind = kind
        self.kind_chips[kind].setChecked(True)
        self._fill()

    def _sort_chosen(self, index: int) -> None:
        self._remember_picks()
        self.order = str(self.sort.itemData(index))
        self._fill()

    def _remember_picks(self) -> None:
        if self._filling or not self.list.count():
            return
        self._picked[self.kind] = [item.key for item in self.picked()]
        current = self.current()
        if current is not None:
            self._current[self.kind] = current.key

    def _fill(self) -> None:
        """The list for the chip that is on, in the order chosen, with what
        was picked in it picked again - or the first card, so arriving at
        the page has something loaded to play."""
        items = ordered(self.catalog.of(self.kind), self.order)
        wanted = set(self._picked.get(self.kind, ()))
        current_key = self._current.get(self.kind)
        self._filling = True
        try:
            self.list.clear()
            current_row = -1
            for row, item in enumerate(items):
                entry = QListWidgetItem()
                entry.setData(ITEM_ROLE, item)
                entry.setData(PLAYING_ROLE, False)
                entry.setToolTip(hover_text(item.problem or item.unplayable or item.name))
                self.list.addItem(entry)
                if item.key in wanted:
                    entry.setSelected(True)
                if item.key == current_key:
                    current_row = row
            if items and not self.list.selectedItems():
                current_row = 0 if current_row < 0 else current_row
                self.list.setCurrentRow(current_row)
            elif current_row >= 0:
                self.list.setCurrentRow(
                    current_row, QItemSelectionModel.SelectionFlag.NoUpdate
                )
        finally:
            self._filling = False
        if self.list.currentItem() is not None:
            self.list.scrollToItem(
                self.list.currentItem(), QAbstractItemView.ScrollHint.EnsureVisible
            )
        self.empty.setText(self._empty_text())
        self.list_stack.setCurrentWidget(self.list if items else self.empty)
        self._selection_changed()
        self._current_changed()

    def _empty_text(self) -> str:
        if self.kind == SONG:
            return (
                "No songs saved yet. Pick a recording of a music station, and "
                "its Songs tab cuts out the songs the station named."
            )
        if self.kind == RECUT:
            return (
                "Nothing re-cut yet. Pick a recording, and its Remove silence "
                "tab writes it again with the silence and static taken out."
            )
        return (
            "No recordings yet. Record everything on this frequency, in the "
            "Recording section of the Listen page, records here."
        )

    def picked(self) -> list[Item]:
        """What is selected, in the list's order."""
        rows = sorted(self.list.row(entry) for entry in self.list.selectedItems())
        return [self.list.item(row).data(ITEM_ROLE) for row in rows]

    def current(self) -> Item | None:
        entry = self.list.currentItem()
        if entry is None or not entry.isSelected():
            picked = self.picked()
            return picked[0] if picked else None
        return entry.data(ITEM_ROLE)

    def listed(self) -> list[Item]:
        """The items in the order the list shows them."""
        return [self.list.item(row).data(ITEM_ROLE) for row in range(self.list.count())]

    def selected(self) -> list[extract.Row]:
        """The recordings picked that can be worked on."""
        return [
            item.row
            for item in self.picked()
            if item.row is not None and item.row.usable
        ]

    def _sessions(self) -> list[extract.Session]:
        return [row.session for row in self.selected() if row.session is not None]

    def _selection_changed(self) -> None:
        if self._filling:
            return
        items = self.picked()
        rows = self.selected()
        current = self.current()
        self.silence_button.setEnabled(bool(rows))
        self.songs.set_sessions(
            self._sessions(), prefer=current.session if current else None
        )
        if rows and not self._tab_chosen:
            self.tabs.setCurrentIndex(tab_for(rows))
        self.work.setCurrentWidget(self.tabs if rows else self.note)
        self.note.setText(note_for(items))
        allowed, _ = catalog.deletable(items)
        self.delete_button.setEnabled(bool(allowed))
        self.show_button.setEnabled(len(items) == 1)
        if rows:
            self.status_line(describe_selection(rows))
        else:
            self.status_line("")
        self._show_detail()
        self._current_changed()

    def _current_changed(self, *_args) -> None:
        """The player plays the card picked last - the one with the focus."""
        if self._filling:
            return
        item = self.current()
        reason = "" if item is None else item.unplayable
        self.player.set_track(track_of(item), reason)
        self.songs.refresh_strip()
        self._playing_changed(self.player.playing)

    def _double_clicked(self, entry: QListWidgetItem) -> None:
        item = entry.data(ITEM_ROLE)
        if item is not None and item.playable:
            self.player.play(0.0)

    def _show_detail(self) -> None:
        items = self.picked()
        if not items:
            self.detail_title.setText("Nothing picked")
            self.detail_facts.setText("Pick something in the list to play it.")
            self.detail_file.setText("")
            self.detail_file.setVisible(False)
            return
        self.detail_title.setText(selection_title(items))
        self.detail_facts.setText(facts_line(items, self.level))
        name = file_line(items)
        self.detail_file.setText(name)
        if len(items) == 1:
            self.detail_file.setToolTip(
                hover_text("\n".join(str(p) for p in items[0].paths))
            )
        self.detail_file.setVisible(bool(name) and self.level >= Level.STANDARD)

    def _playing_changed(self, playing: bool) -> None:
        """Light the card being heard."""
        track = self.player.track
        key = track.key if track is not None and playing else None
        for row in range(self.list.count()):
            entry = self.list.item(row)
            item = entry.data(ITEM_ROLE)
            lit = key is not None and item is not None and item.key == key
            if bool(entry.data(PLAYING_ROLE)) != lit:
                entry.setData(PLAYING_ROLE, lit)

    def _tab_clicked(self, index: int) -> None:
        if index >= 0:
            self._tab_chosen = True

    def status_line(self, text: str) -> None:
        self.status.setText(text)
        self.status.setToolTip(hover_text(text))

    # -- actions -----------------------------------------------------------

    def _run(self, work: Callable[[], str], report: str) -> None:
        """Do a piece of work with the wait cursor up, and say what came of it.

        On the GUI thread, deliberately. Cutting is a byte copy and finding
        is a read of the notes, so a four-hour session takes a few seconds
        and a thread would be more machinery than the wait.
        """
        self.status_line(report)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            message = work()
        except OSError as exc:
            message = f"That did not work: {exc}"
        finally:
            QApplication.restoreOverrideCursor()
        self.status_line(message)

    def _remove_silence(self) -> None:
        sessions = self._sessions()
        if not sessions:
            return
        folder = self.folder / extract.RECUT_FOLDER
        rule = extract.DeadAirRule(
            min_gap_s=float(self.min_gap.value()),
            preroll_s=float(self.preroll.value()),
            hang_s=float(self.hang.value()),
            gap_s=float(self.gap.value()),
        )
        output = self.output.currentData()

        def work() -> str:
            result = extract.remove_dead_air(sessions, folder, output=output, rule=rule)
            return silence_report(result, folder)

        self._run(work, "Taking the silence out...")
        self._recount()

    def _songs_saved(self) -> None:
        self._recount()

    def _recount(self) -> None:
        """The folder after something was written into it: the chips' counts
        change, and the list stays where it is."""
        message = self.status.text()
        self.refresh()
        self.status_line(message)

    def _open_folder(self) -> None:
        self._open(self.folder)

    def _show_in_folder(self) -> None:
        items = self.picked()
        if len(items) != 1:
            return
        first = (items[0].files or items[0].notes or (None,))[0]
        if first is None:
            return
        # Explorer can open a folder with one file picked in it; anything
        # else gets the folder.
        # Two arguments, as Qt Creator passes them: a path with a space in it
        # is quoted as one, and `/select,` must stay outside the quotes.
        if QApplication.platformName() == "windows" and QProcess.startDetached(
            "explorer.exe", ["/select,", str(first)]
        ):
            return
        self._open(first.parent)

    def _open(self, folder: Path) -> None:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.warning(
                self, "Open folder", f"Could not open {folder}.\n\n{error}"
            )
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(self, "Open folder", f"Windows could not open {folder}.")

    def _delete(self) -> None:
        """The picked items to the Recycle Bin, asked once."""
        allowed, held = catalog.deletable(self.picked())
        if not allowed:
            if held:
                self.status_line(
                    "A recording that is still being written cannot be deleted "
                    "until it stops."
                )
            return
        if len(allowed) == 1:
            item = allowed[0]
            what = selection_title(allowed)
            when = format_when(item.started)
            length = format_length(item.seconds) if item.seconds > 0 else ""
            about = ", ".join(part for part in (when, length) if part)
            text = f"Move {what}{f' ({about})' if about else ''} to the Recycle Bin?"
            if item.notes:
                text += " Its notes go with it."
        else:
            text = f"Move {count_text(allowed[0].kind, len(allowed))} to the Recycle Bin?"
            if any(item.notes for item in allowed):
                text += " Their notes go with them."
        text += "\n\nThe Recycle Bin can put back anything moved there."
        if not self._confirm("Delete", text, "Move to Recycle Bin"):
            return
        # The player holds the file it is playing open, and Windows will not
        # move a file somebody has open.
        self.player.release()
        failed: list[str] = []
        moved = 0
        for item in allowed:
            gone = True
            for path in item.paths:
                if path.exists() and not self._trash(path):
                    gone = False
                    failed.append(path.name)
            moved += gone
        if any(item.kind == SONG for item in allowed):
            # The library counts copies from the folder anyway; this keeps
            # its index from naming files that are gone.
            SongLibrary(self.folder / extract.SONGS_FOLDER).forget_missing()
        self._picked.pop(self.kind, None)
        self._current.pop(self.kind, None)
        self.refresh()
        noun = count_text(allowed[0].kind, moved) if moved != 1 else "1 file"
        if len(allowed) == 1 and moved:
            noun = selection_title(allowed)
        message = f"Moved {noun} to the Recycle Bin." if moved else ""
        if failed:
            message += (
                f" Could not move {', '.join(failed[:3])}"
                f"{' and others' if len(failed) > 3 else ''}: Windows refused."
            )
        if held:
            message += " A recording still being written was left alone."
        self.status_line(message.strip())


__all__ = [
    "KIND_CHIPS",
    "OUTPUTS",
    "RecordingsView",
    "describe_selection",
    "facts_line",
    "file_line",
    "format_length",
    "format_when",
    "intro_paragraphs",
    "list_column_px",
    "note_for",
    "silence_report",
    "tab_for",
]
