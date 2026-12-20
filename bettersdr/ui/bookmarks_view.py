"""The Bookmarks page: every saved frequency, as cards, at every level.

It replaces the *My list* window (Amendment 28). The window was a table with
four buttons under it, reached from a menu on Discover or a row on the
listening screen; this is a page on the rail, with the star the listening
screen saves with as its icon. The decisions about what a bookmark is are
still all in `core/bookmarks.py`.

What is on it:

- **The cards**, one per saved frequency, in one to four columns. Clicking
  anywhere on one listens, with the mode and bandwidth it was saved with.
  From Standard they stand under a heading per group, which is where the
  old window's tree went; at Simple there are no groups to speak of and the
  list is in frequency order.
- **Pin**, on each card: pinned is on Discover, under the explanation the
  app opens on. It replaced the favourite star, and the two favourites a
  list already had are its first pins (`bookmarks.OLD_PIN_COLUMN`).
- **The editor**, opened by a card's pencil: the name, the group and the
  notes, how it is heard from Standard, the pin, Listen and Delete. Beside
  the cards on a wide page and in their place on a narrow one, because the
  fields are taller than a 600-line window has to spare under a list.
  Every field is saved as it is left, so there is nothing to forget to do.
- **Monitor**: the saved channels handed to Discover's monitor as the list
  it keeps watching, the memory bank every scanner has (`ui/watch.py`).
  From Standard it is a menu, everything or one group. Broadcast stations
  are left out, and the page says so before it is pressed.
- **Import and Export**, from Standard: the CSV the old window read and
  wrote, unchanged.

Like every page it owns no threads and never touches the device. It does
not know Discover exists either: it asks the window for a watch, and the
window hands it on.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.bookmarks import Bookmark, BookmarkStore
from ..dsp import demod
from ..scan import bandplan
from . import watch
from .learn import has
from .levels import Level
from .listen_view import proportional_step
from .theme import C, hover_text, qss, set_role
from .widgets import panel
from .widgets.bookmarkcard import BookmarkCard, mode_label
from .widgets.cardgrid import CardGrid
from .widgets.elided import ElidedLabel
from .widgets.help import HelpButton, HelpLabel, label_for
from .widgets.icons import glyph

SUBTITLE = (
    "Your saved stations and channels. Pin one to put it on Discover, where "
    "BetterSDR opens."
)

# From this width the editor stands beside the cards; under it, it takes
# their place until Done.
SIDE_BY_SIDE_PX = 1100
EDITOR_PX = 380
# How narrow a card may get: a title, a line and three buttons, with the
# line's frequency and band still whole beside them. At 380 two columns of
# them cut "152.0074 MHz · Public Safety" to "152.0074 MHz · Public ...".
CARD_MIN_PX = 460
# The editor's widest when it has the page to itself; past this its fields
# are lines too long to read across.
EDITOR_ALONE_PX = 640
# Below this height the page drops its subtitle, as the other pages do.
SHORT_PAGE_PX = 560
# The empty page's explanation is at most this wide, as the other pages' are.
INTRO_MAX_PX = 760
# How long after the last keystroke in Notes they are saved. Long enough
# not to write the file on every key, short enough to be done before
# anybody leaves the page.
NOTES_SAVE_MS = 600

VIEW_STYLE = qss("""
QWidget#bookmarks, QWidget#bookmarksBody, QWidget#bookmarkList { background: @bg; }
QLabel#groupHeading { font-size: 12px; font-weight: 700; color: @text-3; }
QLabel#editorFacts { font-size: 12px; color: @text-2; }
QPushButton#monitorBookmarks { padding: 6px 16px; font-weight: 600; }
QPushButton#monitorBookmarks:hover { border-color: @good; color: @good; }
""")


def ordered(entries: list[Bookmark], level: Level) -> list[tuple[str, list[Bookmark]]]:
    """The cards, in the sections the page draws them in.

    By group from Standard, in the store's order (group, then frequency),
    which is the old window's tree read as headings. At Simple there are no
    groups on screen, and a list in an order nobody can see is a list
    nobody can find anything in, so it is one section by frequency.
    """
    if level < Level.STANDARD:
        return [("", sorted(entries, key=lambda e: e.key))]
    sections: dict[str, list[Bookmark]] = {}
    for entry in entries:
        sections.setdefault(entry.group or "General", []).append(entry)
    return [(group, sections[group]) for group in sorted(sections, key=str.lower)]


def monitor_choices(
    entries: list[Bookmark], level: Level
) -> list[tuple[str, str, tuple[Bookmark, ...]]]:
    """What Monitor offers: (label, group, entries) - everything first.

    One choice at Simple, where there are no groups. A group whose channels
    are all broadcast stations is still offered, with nothing in it to
    watch, so the menu can say why rather than leaving it out unexplained.
    """
    everything = tuple(entries)
    count = len(watch.plan(everything).watched)
    choices = [(f"All saved channels ({count})", "", everything)]
    if level >= Level.STANDARD:
        groups = ordered(list(entries), level)
        if len(groups) > 1:
            for group, members in groups:
                watched = len(watch.plan(members).watched)
                choices.append((f"{group} ({watched})", group, tuple(members)))
    return choices


class BookmarkEditor(QFrame):
    """One saved frequency's name, group, notes, how it is heard, and pin.

    Saved field by field as each is left, through the page, which owns the
    store; this only says what changed. The frequency itself is not a field:
    it is what the bookmark is found by, and a different frequency is a
    different bookmark - save that one from the listening screen.
    """

    edited = QtSignal(object, dict)
    listenRequested = QtSignal(object)
    deleteRequested = QtSignal(object)
    closed = QtSignal()
    helpRequested = QtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_role(self, "panel")
        self.entry: Bookmark | None = None
        self.level = Level.SIMPLE
        self._groups: list[str] = []
        self._filling = False
        self._levelled: list[tuple[QWidget, Level]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        top = QHBoxLayout()
        self.heading = ElidedLabel("")
        set_role(self.heading, "heading")
        top.addWidget(self.heading, 1)
        self.done = QPushButton(glyph("close"))
        set_role(self.done, "subtle")
        self.done.setToolTip("Close the editor. Everything is already saved.")
        self.done.setCursor(Qt.CursorShape.PointingHandCursor)
        self.done.clicked.connect(self.closed.emit)
        top.addWidget(self.done)
        layout.addLayout(top)
        self.facts = ElidedLabel("")
        self.facts.setObjectName("editorFacts")
        layout.addWidget(self.facts)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        row = 0

        self.name = QLineEdit()
        self.name.setPlaceholderText("A name for it")
        self.name.editingFinished.connect(self._name_left)
        self._add(grid, row, "Name", self.name)
        row += 1

        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.group.setToolTip("Type a new name to start a group of its own.")
        self.group.activated.connect(lambda _i: self._group_left())
        self.group.lineEdit().editingFinished.connect(self._group_left)
        panel.guard_wheel(self.group)
        self._add(grid, row, "Group", self.group, Level.STANDARD)
        row += 1

        self.mode = QComboBox()
        for key, cls in demod.MODES.items():
            self.mode.addItem(cls.label, key)
        self.mode.currentIndexChanged.connect(self._mode_chosen)
        panel.guard_wheel(self.mode)
        self._add(grid, row, "Mode", self.mode, Level.STANDARD, topic="mode")
        row += 1

        self.bandwidth = _BandwidthBox()
        self.bandwidth.setKeyboardTracking(False)
        self.bandwidth.valueChanged.connect(self._bandwidth_chosen)
        panel.guard_wheel(self.bandwidth)
        self._add(
            grid, row, "Bandwidth", self.bandwidth, Level.STANDARD, topic="bandwidth"
        )
        row += 1

        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Anything worth remembering about it")
        self.notes.setFixedHeight(84)
        self.notes.setTabChangesFocus(True)
        self._notes_timer = QTimer(self)
        self._notes_timer.setSingleShot(True)
        self._notes_timer.setInterval(NOTES_SAVE_MS)
        self._notes_timer.timeout.connect(self._notes_left)
        self.notes.textChanged.connect(self._notes_typed)
        caption = QLabel("Notes")
        grid.addWidget(caption, row, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.notes, row, 1)
        layout.addLayout(grid)

        pin_row = QHBoxLayout()
        pin_row.setSpacing(6)
        self.pin = QCheckBox("Pin to Discover")
        self.pin.setToolTip(hover_text(
            "Show it on Discover, under the explanation BetterSDR opens on, so it "
            "is one click away without scanning."
        ))
        self.pin.toggled.connect(self._pin_toggled)
        pin_row.addWidget(self.pin)
        if has("pinned"):
            pin_help = HelpButton("pinned")
            pin_help.helpRequested.connect(self.helpRequested.emit)
            pin_row.addWidget(pin_help)
        pin_row.addStretch(1)
        layout.addLayout(pin_row)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.listen = QPushButton(f"{glyph('play')}  Listen")
        set_role(self.listen, "primary")
        self.listen.setCursor(Qt.CursorShape.PointingHandCursor)
        self.listen.clicked.connect(self._listen_clicked)
        buttons.addWidget(self.listen)
        buttons.addStretch(1)
        self.delete = QPushButton(f"{glyph('delete')}  Delete")
        set_role(self.delete, "danger")
        self.delete.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete.clicked.connect(self._delete_clicked)
        buttons.addWidget(self.delete)
        layout.addLayout(buttons)
        layout.addStretch(1)

    def _add(
        self,
        grid: QGridLayout,
        row: int,
        text: str,
        field: QWidget,
        level: Level = Level.SIMPLE,
        topic: str = "",
    ) -> None:
        caption = label_for(text, topic)
        if isinstance(caption, HelpLabel):
            caption.helpRequested.connect(self.helpRequested.emit)
        grid.addWidget(caption, row, 0)
        grid.addWidget(field, row, 1)
        if level > Level.SIMPLE:
            self._levelled.append((caption, level))
            self._levelled.append((field, level))

    # -- what it shows -----------------------------------------------------

    def set_level(self, level: Level) -> None:
        self.level = level
        for widget, minimum in self._levelled:
            widget.setVisible(level >= minimum)
        if self.entry is not None:
            self.show_entry(self.entry, self._groups)

    def show_entry(self, entry: Bookmark, groups: list[str]) -> None:
        """Fill the fields from an entry, saying nothing about it to the page."""
        self._commit_notes()
        self.entry = entry
        self._groups = list(groups)
        self._filling = True
        try:
            frequency = entry.frequency_text
            self.heading.setText(entry.name or frequency)
            band = bandplan.find(entry.frequency_hz)
            facts = [frequency]
            if band is not None:
                facts.append(band.name)
            if self.level >= Level.STANDARD:
                facts.append(
                    f"{mode_label(entry.mode)}, {entry.bandwidth_hz / 1000:g} kHz"
                )
            self.facts.setText("  ·  ".join(facts))
            # Compared as they are saved, stripped, so a refill after a save
            # does not take back a space somebody is still typing past.
            if self.name.text().strip() != entry.name:
                self.name.setText(entry.name)
            self.name.setPlaceholderText(frequency)
            self.group.clear()
            for group in self._groups:
                self.group.addItem(group)
            self.group.setCurrentText(entry.group or "General")
            index = self.mode.findData(entry.mode)
            if index < 0:
                self.mode.addItem(entry.mode.upper(), entry.mode)
                index = self.mode.count() - 1
            self.mode.setCurrentIndex(index)
            self.bandwidth.setValue(entry.bandwidth_hz / 1000.0)
            if self.notes.toPlainText().strip() != entry.notes:
                self.notes.setPlainText(entry.notes)
            self.pin.setChecked(entry.pinned)
        finally:
            self._filling = False

    # -- what changed ------------------------------------------------------

    def _change(self, **changes) -> None:
        if self._filling or self.entry is None:
            return
        if all(getattr(self.entry, key) == value for key, value in changes.items()):
            return
        self.edited.emit(self.entry, changes)

    def _name_left(self) -> None:
        self._change(name=self.name.text().strip())

    def _group_left(self) -> None:
        self._change(group=self.group.currentText().strip() or "General")

    def _mode_chosen(self, _index: int) -> None:
        self._change(mode=self.mode.currentData())

    def _bandwidth_chosen(self, khz: float) -> None:
        self._change(bandwidth_hz=float(khz) * 1000.0)

    def _pin_toggled(self, on: bool) -> None:
        self._change(pinned=bool(on))

    def _notes_typed(self) -> None:
        if not self._filling:
            self._notes_timer.start()

    def _notes_left(self) -> None:
        self._change(notes=self.notes.toPlainText().strip())

    def _commit_notes(self) -> None:
        """Notes still waiting on their timer are saved before anything else
        is shown - another entry, or the editor closing."""
        if self._notes_timer.isActive():
            self._notes_timer.stop()
            self._notes_left()

    def _listen_clicked(self) -> None:
        self._commit_notes()
        if self.entry is not None:
            self.listenRequested.emit(self.entry)

    def _delete_clicked(self) -> None:
        self._commit_notes()
        if self.entry is not None:
            self.deleteRequested.emit(self.entry)

    def finish(self) -> None:
        """Leaving: anything typed is saved, then nothing is being edited."""
        self._commit_notes()
        self.entry = None


class _BandwidthBox(QDoubleSpinBox):
    """The channel width in kHz, stepping by about a twentieth of itself.

    The same three and a half decades as the listening screen's box, and the
    same step rule, for the same reason: a fixed step is a button that does
    nothing at one end of the range.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setRange(0.1, 2_500.0)
        self.setDecimals(1)
        self.setSuffix(" kHz")

    def stepBy(self, steps: int) -> None:  # noqa: N802 - Qt's name
        self.setSingleStep(proportional_step(self.value(), 0.05, 0.1))
        super().stepBy(steps)


class BookmarksView(QWidget):
    """Every saved frequency: listen, pin, edit, watch, import and export."""

    # A saved frequency to listen to, as it was saved.
    listenRequested = QtSignal(object)
    # A watch: the saved entries to hold Monitor to, and what to call them.
    monitorRequested = QtSignal(object, str)
    helpRequested = QtSignal(str)

    def __init__(
        self,
        bookmarks: BookmarkStore | None = None,
        level: Level = Level.SIMPLE,
        parent: QWidget | None = None,
        confirm=None,
    ) -> None:
        super().__init__(parent)
        self.store = bookmarks if bookmarks is not None else BookmarkStore()
        self.level = level
        # How a delete is asked about; a test answers it without a dialog.
        self._confirm = confirm or (lambda title, text: _confirm(self, title, text))
        # By `Bookmark.key`, not the frequency alone: HD1 and HD2 of one
        # station are two cards on one frequency.
        self._cards: dict[tuple[int, int], BookmarkCard] = {}
        self._sections: list[QWidget] = []
        self._editing: tuple[int, int] | None = None
        self._side_by_side: bool | None = None
        self.setObjectName("bookmarks")
        self.setStyleSheet(VIEW_STYLE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 12)
        outer.setSpacing(10)
        outer.addLayout(self._build_header())

        self.body = QStackedWidget()
        self.body.setObjectName("bookmarksBody")
        self.body.addWidget(self._build_intro_area())
        content = QWidget()
        row = QHBoxLayout(content)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        self.list_area = QScrollArea()
        self.list_area.setWidgetResizable(True)
        self.list_area.setFrameShape(QFrame.Shape.NoFrame)
        self.list_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        _paint_viewport(self.list_area)
        holder = QWidget()
        holder.setObjectName("bookmarkList")
        self.list_layout = QVBoxLayout(holder)
        self.list_layout.setContentsMargins(0, 0, 8, 0)
        self.list_layout.setSpacing(8)
        self.list_layout.addStretch(1)
        self.list_area.setWidget(holder)
        row.addWidget(self.list_area, 1)

        self.editor = BookmarkEditor()
        self.editor.edited.connect(self._edited)
        self.editor.listenRequested.connect(self.listenRequested.emit)
        self.editor.deleteRequested.connect(self._delete)
        self.editor.closed.connect(self.close_editor)
        self.editor.helpRequested.connect(self.helpRequested.emit)
        self.editor.setVisible(False)
        self.editor_area = QScrollArea()
        self.editor_area.setWidgetResizable(True)
        self.editor_area.setFrameShape(QFrame.Shape.NoFrame)
        self.editor_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        _paint_viewport(self.editor_area)
        self.editor_area.setWidget(self.editor)
        self.editor_area.setVisible(False)
        row.addWidget(self.editor_area)
        self.body.addWidget(content)
        outer.addWidget(self.body, 1)

        self.status = ElidedLabel("")
        self.status.setObjectName("status")
        outer.addWidget(self.status)
        self.intro_area.viewport().installEventFilter(self)

        self.set_level(level)

    # -- the page protocol -------------------------------------------------

    def start(self) -> None:
        """Arriving: the list may have changed on another page - a star on
        the listening screen, a scan saved on Discover - so it is drawn
        again from the store."""
        self.refresh()

    def stop(self) -> None:
        """Leaving: notes typed a moment ago are saved, not lost."""
        self.editor._commit_notes()

    def set_level(self, level: Level) -> None:
        self.level = level
        for widget in (self.import_button, self.export_button):
            widget.setVisible(level >= Level.STANDARD)
        self.editor.set_level(level)
        self.refresh()

    # -- building ----------------------------------------------------------

    def _build_header(self) -> QVBoxLayout:
        header = QVBoxLayout()
        header.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(6)
        heading = QLabel("Bookmarks")
        set_role(heading, "title")
        row.addWidget(heading)
        if has("bookmarks"):
            help_button = HelpButton("bookmarks")
            help_button.helpRequested.connect(self.helpRequested.emit)
            row.addWidget(help_button)
        row.addStretch(1)
        self.monitor_button = QPushButton(f"{glyph('walkie')}  Monitor")
        self.monitor_button.setObjectName("monitorBookmarks")
        self.monitor_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.monitor_button.clicked.connect(self._monitor_clicked)
        self.monitor_menu = QMenu(self.monitor_button)
        row.addWidget(self.monitor_button)
        if has("monitor-mode"):
            monitor_help = HelpButton("monitor-mode")
            monitor_help.helpRequested.connect(self.helpRequested.emit)
            row.addWidget(monitor_help)
        row.addSpacing(8)
        self.import_button = self._header_button(
            row, f"{glyph('import')}  Import...", self._import
        )
        self.import_button.setToolTip("Add the frequencies in a CSV list to these.")
        self.export_button = self._header_button(
            row, f"{glyph('export')}  Export...", self._export
        )
        self.export_button.setToolTip(hover_text(
            "Write these to a CSV list, to share or keep a copy."
        ))
        header.addLayout(row)
        self.subheading = QLabel(SUBTITLE)
        set_role(self.subheading, "subtitle")
        self.subheading.setWordWrap(True)
        header.addWidget(self.subheading)
        return header

    def _header_button(self, layout, text: str, slot) -> QPushButton:
        button = QPushButton(text)
        set_role(button, "subtle")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def _build_intro_area(self) -> QScrollArea:
        """Nothing saved yet: how to save something, where the cards will be."""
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
        title = QLabel("Nothing saved yet")
        set_role(title, "heading")
        box.addWidget(title)
        self.intro_body = QLabel("")
        set_role(self.intro_body, "body")
        self.intro_body.setWordWrap(True)
        box.addWidget(self.intro_body)
        row.addWidget(self.intro, 0, Qt.AlignmentFlag.AlignTop)
        row.addStretch(1)
        self.intro_area = QScrollArea()
        self.intro_area.setWidgetResizable(True)
        self.intro_area.setFrameShape(QFrame.Shape.NoFrame)
        _paint_viewport(self.intro_area)
        self.intro_area.setWidget(page)
        return self.intro_area

    def _intro_text(self) -> str:
        where = (
            "Press the star beside the frequency on the listening screen and it "
            "is saved here, with the mode and bandwidth it was heard through."
        )
        if self.level >= Level.STANDARD:
            where += (
                " After a scan, Save these to Bookmarks on Discover saves "
                "everything it found, and Import reads a CSV list somebody "
                "else made."
            )
        return (
            f"{where} Click a card here to listen to it again. Pin one and it "
            f"is on Discover, where BetterSDR opens, so your stations are one "
            f"click away without scanning."
        )

    # -- the list ----------------------------------------------------------

    def refresh(self) -> None:
        """Draw every card again from the store. A list of saved frequencies
        is short, and every card holds an entry that an edit replaces."""
        entries = list(self.store.entries)
        self.body.setCurrentIndex(1 if entries else 0)
        self.intro_body.setText(self._intro_text())
        for section in self._sections:
            self.list_layout.removeWidget(section)
            section.setParent(None)
            section.deleteLater()
        self._sections = []
        self._cards = {}
        for group, members in ordered(entries, self.level):
            section = QWidget()
            column = QVBoxLayout(section)
            column.setContentsMargins(0, 4, 0, 4)
            column.setSpacing(6)
            if group:
                heading = QLabel(f"{group.upper()}  ·  {len(members)}")
                heading.setObjectName("groupHeading")
                column.addWidget(heading)
            grid = CardGrid(card_min=CARD_MIN_PX, fill_rows=True)
            cards = []
            for entry in members:
                card = BookmarkCard(entry, self.level)
                card.listenRequested.connect(self.listenRequested.emit)
                card.pinRequested.connect(self._pin)
                card.editRequested.connect(self.edit)
                card.set_selected(entry.key == self._editing)
                self._cards[entry.key] = card
                cards.append(card)
            grid.set_cards(cards)
            column.addWidget(grid)
            self.list_layout.insertWidget(self.list_layout.count() - 1, section)
            self._sections.append(section)
        if self._editing is not None:
            entry = self._entry_at(self._editing)
            if entry is None:
                self.close_editor()
            else:
                self.editor.show_entry(entry, self.store.groups)
        self._update_monitor(entries)
        self._arrange()

    @property
    def cards(self) -> tuple[BookmarkCard, ...]:
        return tuple(self._cards.values())

    def card_for(self, frequency_hz: int, program: int = 0) -> BookmarkCard | None:
        return self._cards.get((int(frequency_hz), program))

    def _entry_at(self, key: tuple[int, int]) -> Bookmark | None:
        for entry in self.store.entries:
            if entry.key == key:
                return entry
        return None

    # -- pins and edits ----------------------------------------------------

    def _pin(self, entry: Bookmark, pinned: bool) -> None:
        current = self._entry_at(entry.key)
        if current is None:
            return
        self.store.set_pinned(current, pinned)
        self._saved(
            f"Pinned {current.name or current.frequency_text} to Discover."
            if pinned
            else f"{current.name or current.frequency_text} is no longer "
            f"on Discover."
        )

    def edit(self, entry: Bookmark) -> None:
        """Open the editor on a card."""
        current = self._entry_at(entry.key)
        if current is None:
            return
        self._editing = current.key
        for key, card in self._cards.items():
            card.set_selected(key == self._editing)
        self.editor.show_entry(current, self.store.groups)
        self._arrange()
        self.editor.name.setFocus()

    def close_editor(self) -> None:
        self.editor.finish()
        self._editing = None
        for card in self._cards.values():
            card.set_selected(False)
        self._arrange()

    @property
    def editing(self) -> Bookmark | None:
        return None if self._editing is None else self._entry_at(self._editing)

    def _edited(self, entry: Bookmark, changes: dict) -> None:
        current = self._entry_at(entry.key)
        if current is None:
            return
        self.store.update(current, **changes)
        self._saved("Saved.")

    def _delete(self, entry: Bookmark) -> None:
        current = self._entry_at(entry.key)
        if current is None:
            return
        if not self._confirm(
            "Delete", f"Remove {current.label} from your bookmarks?"
        ):
            return
        self.store.remove(current)
        self.close_editor()
        self._saved(f"Removed {current.label}.")

    def _saved(self, said: str) -> None:
        if self.store.save():
            self.status.setText(said)
        elif self.store.path is not None:
            self.status.setText(
                "That change could not be saved to disk; it will be lost when "
                "BetterSDR closes."
            )
        else:
            self.status.setText(said)
        self.refresh()

    # -- arranging ---------------------------------------------------------

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self.subheading.setVisible(self.height() >= SHORT_PAGE_PX)
        self._arrange()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self.intro_area.viewport() and event.type() == QEvent.Type.Resize:
            # A fixed width, never only a maximum: wrapping text in a centred
            # box with just a maximum never settles its height (Amendment 27).
            room = event.size().width() - 8
            self.intro.setFixedWidth(max(200, min(INTRO_MAX_PX, room)))
        return super().eventFilter(watched, event)

    def _arrange(self) -> None:
        """The editor beside the cards on a wide page, in their place on a
        narrow one - where Done, or the cross, brings the cards back."""
        wide = self.width() >= SIDE_BY_SIDE_PX
        self._side_by_side = wide
        editing = self._editing is not None
        self.editor.setVisible(editing)
        self.editor_area.setVisible(editing)
        self.list_area.setVisible(wide or not editing)
        if wide:
            self.editor_area.setFixedWidth(EDITOR_PX)
        else:
            self.editor_area.setMinimumWidth(0)
            self.editor_area.setMaximumWidth(EDITOR_ALONE_PX)

    @property
    def side_by_side(self) -> bool:
        return bool(self._side_by_side)

    # -- Monitor -----------------------------------------------------------

    def _update_monitor(self, entries: list[Bookmark]) -> None:
        """Monitor's menu and its word on what it leaves out, before it is
        pressed: a watch that silently skipped a station would look like a
        watch that never heard it."""
        plan = watch.plan(entries)
        choices = monitor_choices(entries, self.level)
        self.monitor_button.setEnabled(not plan.empty)
        self.monitor_menu.clear()
        if len(choices) > 1:
            for label, group, members in choices:
                action = self.monitor_menu.addAction(label)
                action.setEnabled(not watch.plan(members).empty)
                action.triggered.connect(
                    lambda _=False, m=members, g=group: self._watch(m, g)
                )
            self.monitor_button.setMenu(self.monitor_menu)
        else:
            self.monitor_button.setMenu(None)
        if plan.empty:
            tip = (
                "Nothing here to watch: "
                + (watch.LEFT_OUT_WHY if entries else "save some channels first")
                + "."
            )
        else:
            tip = (
                f"Keep checking {watch.phrase(len(plan.watched))} on Discover, and "
                f"stop to play any that somebody is talking on."
            )
            note = watch.left_out_note(plan.left_out)
            if note:
                tip += f" {note}"
        self.monitor_button.setToolTip(hover_text(tip))

    def _monitor_clicked(self) -> None:
        # With a menu the button opens it; without one it watches everything.
        if self.monitor_button.menu() is None:
            self._watch(tuple(self.store.entries), "")

    def _watch(self, entries: tuple[Bookmark, ...], group: str) -> None:
        plan = watch.plan(entries)
        if plan.empty:
            return
        self.monitorRequested.emit(
            tuple(entries), watch.phrase(len(plan.watched), group)
        )

    # -- exchange ----------------------------------------------------------

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import frequencies", "", "Frequency lists (*.csv);;All files (*)"
        )
        if path:
            self.import_from(Path(path))

    def import_from(self, path: Path) -> int:
        try:
            # utf-8-sig, because a list exported from a spreadsheet
            # arrives with a byte-order mark on the first column name and
            # would otherwise import with no "name" column at all.
            text = Path(path).read_text(encoding="utf-8-sig")
        except OSError as exc:
            self.status.setText(f"That file could not be read: {exc}")
            return 0
        taken = self.store.from_csv(text)
        self._saved(
            f"Added {taken} frequenc{'y' if taken == 1 else 'ies'} from "
            f"{Path(path).name}."
            if taken
            else f"No usable frequencies were found in {Path(path).name}."
        )
        return taken

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export frequencies", "frequencies.csv", "Frequency lists (*.csv)"
        )
        if path:
            self.export_to(Path(path))

    def export_to(self, path: Path) -> bool:
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(self.store.to_csv())
        except OSError as exc:
            self.status.setText(f"That file could not be written: {exc}")
            return False
        count = len(self.store)
        self.status.setText(
            f"Wrote {count} frequenc{'y' if count == 1 else 'ies'} to "
            f"{Path(path).name}."
        )
        return True


def _paint_viewport(area: QScrollArea) -> None:
    """The page's background behind a scroll area, by palette.

    Never a stylesheet on the viewport: that drags every descendant through
    the stylesheet style, and each QLabel starts painting a frame.
    """
    viewport = area.viewport()
    viewport.setAutoFillBackground(True)
    palette = viewport.palette()
    palette.setColor(viewport.backgroundRole(), QColor(C.BG))
    viewport.setPalette(palette)


def _confirm(parent: QWidget, title: str, text: str) -> bool:
    answer = QMessageBox.question(parent, title, text)
    return answer is QMessageBox.StandardButton.Yes


__all__ = [
    "BookmarkEditor",
    "BookmarksView",
    "monitor_choices",
    "ordered",
]
