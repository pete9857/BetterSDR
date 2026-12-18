"""The Recordings screen: what is in the folder, and the two things that can
be made from it.

A page on the model of `aircraft_view.py` - a heading, a list, a few
buttons, and every interesting decision in a Qt-free module underneath.
`audio/extract.py` reads a folder's notes, groups clips into sessions, finds
the songs and the dead air and cuts them out; this screen only chooses which
sessions and which of the two, and says what happened.

**The fifth page.** It began as a dialog opened from the Recording section
of the control column, on the argument that `MainWindow.PAGES` is screens
somebody lives on and this is a thing done occasionally and then closed.
Then the songs pane moved in under the list, and a list, two tabs, a strip,
a player and an editor was too much for one pop-up: it wanted the room the
window has, and it wanted to be somewhere rather than over something. So it
sits between Aircraft and Learn now. The Recording section keeps a button
that goes here, beside *Open recording folder*, which stays: showing
somebody the folder and offering to work on what is in it are different
requests.

**One screen, in two halves.** The top half is the folder; the bottom half
is what can be done with the selection, as two tabs - *Songs*, which is
`ui/songreview.py`'s pane, and *Remove silence*. The songs of whatever is
selected are listed the moment it is selected, with nothing to press in
between.

The list is read off the notes alone, so a folder holding hours of audio
lists in an instant, and a recording the app cannot work on - one with no
notes, a raw IQ capture, one still being written - is listed and disabled
with the reason on the row. Nothing may look clickable and then do nothing,
and the honest answer here is that the app cannot read that file, not that
the file is uninteresting. The list sorts on any column, newest first to
begin with, and it sorts on the measurement rather than on the words -
`1:02:03` is longer than `4:05` and 162.55 MHz is above 94.9 MHz, which a
sort on the text gets wrong in both cases. It is re-read every time the
page is arrived at, because a recording may have finished in between.

**The radio is muted while this is the screen on show.** The pane plays a
recording to find where a song begins, and the air playing under it is two
things at once. The main window does it, by way of the listening screen's
own Mute box - ticked on the way here, unticked on the way out if it was
this that ticked it - through the box rather than behind it, because an
unticked box over silence is the app lying about its own state. Neither
view knows the other exists; the crossing is `MainWindow._show_page`, the
same as every other one. The screen says so on its bottom row. Leaving the
page stops the player, because the radio is coming back.

The page and both tabs are at every level, because they are file operations
rather than radio controls. The numbers behind Remove silence get rows here,
from Standard, rather than in the forty-row column.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..audio import extract
from ..core.bookmarks import format_hz
from .freq_manager import DIALOG_STYLE
from .levels import Level
from .songreview import SongPane
from .widgets import panel
from .widgets.help import label_for

COLUMNS = (
    "Frequency",
    "When",
    "Length",
    "Station",
    "Songs",
    "Transmissions",
    "Dead air",
    "File",
    "Notes",
)
WHEN_COLUMN = COLUMNS.index("When")
FILE_COLUMN = COLUMNS.index("File")

# The two tabs under the list, by index.
SONGS_TAB = 0
SILENCE_TAB = 1

# What Remove silence writes, in the words the button offers.
OUTPUTS = (
    ("One file, with the silence taken out", extract.COMPACTED),
    ("One file per transmission", extract.PER_TRANSMISSION),
)

# A row the app cannot work on is drawn in this colour, with the reason in
# the last column, rather than left out - a file that is in the folder and
# not in the list is a file the app looks as if it lost.
DISABLED_COLOUR = "#5a6470"

# Where an item keeps the value its column sorts on.
SORT_ROLE = Qt.ItemDataRole.UserRole + 1

TAB_STYLE = """
QTabWidget::pane { border: 1px solid #2b323b; top: -1px; }
QTabBar::tab {
    background: #161b22; color: #8b98a5;
    border: 1px solid #2b323b; border-bottom: none; padding: 5px 14px;
}
QTabBar::tab:selected { background: #10151c; color: #e6edf3; }
QTabBar::tab:hover { color: #cbd5e0; }
"""

# The list, the buttons and the tabs are drawn the way the bookmark window
# draws them, so a tree of recordings and a tree of saved frequencies read as
# one application; the heading is the aircraft page's.
VIEW_STYLE = (
    DIALOG_STYLE
    + TAB_STYLE
    + """
QWidget#recordings { background: #0b0e13; }
QLabel#heading { color: #e6edf3; font-size: 19px; font-weight: 600; }
QLabel#subheading { color: #8b98a5; font-size: 12px; }
QSplitter::handle { background: #161c25; height: 3px; }
/* The Remove silence numbers, drawn as the control column draws its own. */
QDoubleSpinBox {
    background: #161b22; color: #e6edf3;
    border: 1px solid #2b323b; border-radius: 3px; padding: 2px 6px;
    min-height: 18px;
}
QDoubleSpinBox:disabled { color: #5a6672; border-color: #1d232b; }
"""
    # Left to itself the Windows 11 style puts a spin box's arrows side by
    # side, up to the left of down; these stack them, as the column does.
    + panel.SPIN_ARROWS
)


def format_length(seconds: float) -> str:
    """`1:02:03` for an hour, `4:05` under one - the way a player writes it."""
    whole = int(round(max(0.0, seconds)))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_when(started: datetime | None) -> str:
    """The local date and time a recording began, or nothing."""
    if started is None:
        return ""
    return started.astimezone().strftime("%a %d %b %H:%M")


def format_file(row: extract.Row) -> str:
    """The file a row is, by the name it has in the folder.

    A session the time cap split into several clips is one row, and the
    name shown is the first clip's, with a count of the rest - the full
    list is the tool tip - because the name is there to be found in the
    folder, and the first one is where a search there begins.
    """
    if not row.paths:
        return ""
    more = len(row.paths) - 1
    return row.paths[0].name + (f"  (+{more} more)" if more else "")


def sort_keys(row: extract.Row) -> tuple[float | str, ...]:
    """What each column of a row sorts on, in column order.

    The measurement behind the words, so the order is the one a reader
    expects: hertz, a timestamp, seconds, a count, a share. A recording with
    no start time sorts as the oldest, and the words sort without regard to
    case.
    """
    when = row.started.timestamp() if row.started is not None else float("-inf")
    return (
        float(row.center_hz),
        when,
        float(row.seconds),
        row.station.lower(),
        float(row.songs),
        float(row.transmissions),
        float(row.dead_share),
        row.name.lower(),
        row.problem.lower(),
    )


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' if count != 1 else ''}"


def describe_selection(rows: list[extract.Row]) -> str:
    """One line about what is selected, for the status line while idle.

    Said in terms of what the recording holds, never of what it lacks. A
    marine channel names no songs, and a line that led with that would call
    an hour of transmissions empty; it is the transmissions that are
    counted there, and the songs only where a station named some.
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


class _Item(QTreeWidgetItem):
    """A row that sorts on its measurements rather than its words."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        column = self.treeWidget().sortColumn() if self.treeWidget() else 0
        mine = self.data(column, SORT_ROLE)
        theirs = other.data(column, SORT_ROLE)
        if mine is None or theirs is None:
            return self.text(column) < other.text(column)
        return mine < theirs


class RecordingsView(QWidget):
    """Pick recordings; extract their songs or remove their dead air."""

    helpRequested = QtSignal(str)

    def __init__(
        self,
        folder: Path,
        level: Level = Level.SIMPLE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.folder = Path(folder)
        self.level = level
        self.setObjectName("recordings")
        self.setStyleSheet(VIEW_STYLE)
        self._rows: list[extract.Row] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

        heading = QLabel("Recordings")
        heading.setObjectName("heading")
        layout.addWidget(heading)
        subheading = QLabel(
            "What the recorder has written, read from the notes beside each "
            "file. Select recordings to write them again without their silence "
            "and static, or to cut out the songs a station named. The originals "
            "are never changed."
        )
        subheading.setObjectName("subheading")
        subheading.setWordWrap(True)
        layout.addWidget(subheading)

        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        layout.addWidget(split, 1)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(list(COLUMNS))
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        header = self.tree.header()
        for column in range(len(COLUMNS) - 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
        header.setSortIndicatorShown(True)
        header.setSectionsClickable(True)
        header.setSortIndicator(WHEN_COLUMN, Qt.SortOrder.DescendingOrder)
        self.tree.setSortingEnabled(True)
        split.addWidget(self.tree)

        self.tabs = QTabWidget()
        self.songs = SongPane(self.folder)
        self.songs.helpRequested.connect(self.helpRequested.emit)
        self.songs.reported.connect(self.status_line)
        self.tabs.addTab(self._padded(self.songs), "Songs")
        self.tabs.addTab(self._build_silence(), "Remove silence")
        # The tab follows the selection - Songs for a station that named
        # some, Remove silence for everything else - until a tab is clicked,
        # and from then on the choice is the user's. `tabBarClicked` and not
        # `currentChanged`, because the latter fires for the following too.
        self._tab_chosen = False
        self.tabs.tabBarClicked.connect(self._tab_clicked)
        split.addWidget(self.tabs)
        # Stated rather than left to the size hints: a splitter opens at the
        # hints of its panes, and the list's is a few rows tall.
        split.setSizes([220, 520])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)

        buttons = QHBoxLayout()
        self._button(buttons, "Open folder", self._open_folder)
        self._button(buttons, "Refresh", self.refresh)
        buttons.addStretch(1)
        note = QLabel("The radio is muted while this screen is showing.")
        note.setStyleSheet("color: #6b7683;")
        buttons.addWidget(note)
        layout.addLayout(buttons)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color: #8b98a5;")
        layout.addWidget(self.status)

        self.set_level(level)
        self.refresh()

    # -- the page protocol -------------------------------------------------

    def start(self) -> None:
        """Arriving: re-read the folder, because a recording may have ended
        since it was last read. Cheap - it is the notes, never the audio -
        and the selection and every edit in the Songs pane survive it."""
        self.refresh()

    def stop(self) -> None:
        """Leaving: stop listening and let go of the file. The radio is
        coming back, and a recording playing under it is the thing the mute
        exists to prevent, from the other side."""
        self.songs.shutdown()

    # -- building ----------------------------------------------------------

    def _button(self, layout: QHBoxLayout, text: str, slot: Callable) -> QPushButton:
        button = QPushButton(text)
        # Return in a text box of the Songs pane must not reach a button on
        # this row: one of them writes files.
        button.setAutoDefault(False)
        button.setDefault(False)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    @staticmethod
    def _padded(widget: QWidget) -> QWidget:
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(10, 4, 10, 10)
        box.addWidget(widget)
        return holder

    def _build_silence(self) -> QWidget:
        """The Remove silence tab: what it writes, its numbers, its button."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 12, 10, 10)
        layout.setSpacing(10)

        lead = QLabel(
            "Write the selected recordings again without their silence and "
            "static, into the Re-Cut audio folder. The originals are left alone."
        )
        lead.setWordWrap(True)
        lead.setStyleSheet("color: #8b98a5;")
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
        self.output.setToolTip(
            "A broadcast or a quiet channel reads best as one file; marine, "
            "airband and walkie-talkie traffic reads best as one file per "
            "transmission, the way a scanner log does."
        )
        self._option_rows: list[tuple[Level, QWidget, QWidget]] = []
        self._add_option(options, "Write", self.output, Level.SIMPLE)

        self.min_gap = QDoubleSpinBox()
        self.min_gap.setRange(0.0, 60.0)
        self.min_gap.setSingleStep(0.5)
        self.min_gap.setDecimals(1)
        self.min_gap.setSuffix(" s")
        self.min_gap.setValue(extract.MIN_GAP_S)
        self.min_gap.setToolTip(
            "A silence shorter than this is a pause inside a conversation and "
            "stays in, so the file breathes where the speaker did."
        )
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
        self.gap.setToolTip(
            "How much quiet is left between one transmission and the next in "
            "the one file, taken from the recording itself. Butted straight "
            "together they talk over each other's tails; longer is easier to "
            "follow. Makes no difference to one file per transmission."
        )
        self._add_option(options, "Leave between transmissions", self.gap, Level.STANDARD)

        margins = QHBoxLayout()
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
        options.setColumnStretch(2, 1)
        layout.addLayout(options)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.silence_button = self._button(
            buttons, "Remove silence", self._remove_silence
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
        grid.addWidget(widget, row, 1)
        self._option_rows.append((level, label, widget))

    # -- levels ------------------------------------------------------------

    def set_level(self, level: Level) -> None:
        self.level = level
        for at, label, widget in self._option_rows:
            shown = level >= at
            label.setVisible(shown)
            widget.setVisible(shown)

    # -- contents ----------------------------------------------------------

    def refresh(self) -> None:
        """Re-read the folder. Cheap: it is the notes, never the audio."""
        chosen = {row.name for row in self.selected()}
        header = self.tree.header()
        column, order = header.sortIndicatorSection(), header.sortIndicatorOrder()
        # Filled unsorted and sorted once at the end: a list that sorts on
        # every insertion re-sorts itself a row at a time.
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._rows = extract.listing(self.folder)
        except OSError as exc:
            self._rows = []
            self.tree.setSortingEnabled(True)
            self.status.setText(f"Could not read {self.folder}: {exc}")
            return
        for row in self._rows:
            item = _Item(
                self.tree,
                [
                    format_hz(row.center_hz) if row.center_hz else "",
                    format_when(row.started),
                    format_length(row.seconds) if row.seconds else "",
                    row.station,
                    str(row.songs) if row.songs else "",
                    str(row.transmissions) if row.transmissions else "",
                    f"{row.dead_share * 100:.0f}%" if row.dead_share > 0 else "",
                    format_file(row),
                    row.problem,
                ],
            )
            item.setData(0, Qt.ItemDataRole.UserRole, row)
            for index, key in enumerate(sort_keys(row)):
                item.setData(index, SORT_ROLE, key)
            item.setToolTip(FILE_COLUMN, "\n".join(str(path) for path in row.paths))
            if not row.usable:
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                for index in range(len(COLUMNS)):
                    item.setForeground(index, QColor(DISABLED_COLOUR))
            elif row.name in chosen:
                item.setSelected(True)
        self.tree.setSortingEnabled(True)
        self.tree.sortItems(column, order)
        if not self._rows:
            self.status.setText(
                "There are no recordings yet. Switch on Record everything on this "
                "frequency in the Recording section, and what it records will be "
                "listed here."
            )
        self._selection_changed()

    def selected(self) -> list[extract.Row]:
        rows = [
            item.data(0, Qt.ItemDataRole.UserRole) for item in self.tree.selectedItems()
        ]
        return [row for row in rows if row is not None and row.usable]

    def listed(self) -> list[extract.Row]:
        """The rows in the order the list shows them."""
        found = []
        for index in range(self.tree.topLevelItemCount()):
            row = self.tree.topLevelItem(index).data(0, Qt.ItemDataRole.UserRole)
            if row is not None:
                found.append(row)
        return found

    def _selection_changed(self) -> None:
        rows = self.selected()
        self.silence_button.setEnabled(bool(rows))
        self.songs.set_sessions(self._sessions())
        if rows and not self._tab_chosen:
            self.tabs.setCurrentIndex(tab_for(rows))
        if self._rows:
            self.status.setText(describe_selection(rows))

    def _tab_clicked(self, index: int) -> None:
        if index >= 0:
            self._tab_chosen = True

    def status_line(self, text: str) -> None:
        self.status.setText(text)

    # -- actions -----------------------------------------------------------

    def _sessions(self) -> list[extract.Session]:
        return [row.session for row in self.selected() if row.session is not None]

    def _run(self, work: Callable[[], str], report: str) -> None:
        """Do a piece of work with the wait cursor up, and say what came of it.

        On the GUI thread, deliberately. Cutting is a byte copy and finding
        is a read of the notes, so a four-hour session takes a few seconds
        and a thread would be more machinery than the wait.
        """
        self.status.setText(report)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            message = work()
        except OSError as exc:
            message = f"That did not work: {exc}"
        finally:
            QApplication.restoreOverrideCursor()
        self.status.setText(message)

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

    def _open_folder(self) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.warning(
                self, "Open folder", f"Could not open {self.folder}.\n\n{error}"
            )
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))):
            QMessageBox.warning(
                self, "Open folder", f"Windows could not open {self.folder}."
            )


__all__ = [
    "COLUMNS",
    "OUTPUTS",
    "RecordingsView",
    "describe_selection",
    "format_file",
    "format_length",
    "format_when",
    "silence_report",
    "tab_for",
    "sort_keys",
]
