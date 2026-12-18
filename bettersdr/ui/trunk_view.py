"""The trunked radio screen: who is talking on a trunked system, right now.

Police, fire and ambulance radio across most of the country is trunked. A
system pools a handful of frequencies, hands one to each transmission as it
starts and takes it back when it ends, so there is no "the fire department's
channel" to tune to. What there is, is the control channel: one frequency
that never goes quiet, announcing every call as the system sets it up. This
screen reads it and lists what it says - which talkgroup, from which radio,
on which frequency, in the clear or encrypted - and, once a voice decoder is
set up, plays the calls that are in the clear. Every call that is not playing
says why not.

Like the aircraft screen this owns no threads and never touches the device.
It asks the engine to start a session and polls a mailbox on a timer; the
engine takes the radio to the control channel for the duration and gives it
back afterwards, so leaving the screen ends the session. The voice decoder is
a separate program fetched on request (`core/plugins.py`), and its installer
runs its two network steps on a thread of its own, polled on the same timer.

The names on the talkgroups are the user's, not the system's: it only ever
sends numbers. They are kept per system in `core/talkgroups.py`, given here
one at a time - Name on a card, or a double-click in Heard - or read in from
a published list of the system, and handed to the engine so a recording's
notes can say whose call it was.
"""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRegularExpression, Qt, QTimer, QUrl
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QRegularExpressionValidator,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..audio import repro
from ..core import plugins
from ..core.device import MAX_TUNE_HZ
from ..core.engine import Engine, TrunkUpdate
from ..core.plugins import Installer, InstallState
from ..core.settings import Settings
from ..core.talkgroups import TalkgroupBook, key_of, read_csv_file
from ..decode.p25 import P25State, Site, Talkgroup
from ..decode.p25follow import CONVERSATION_S, FollowPrefs
from .freq_manager import DIALOG_STYLE
from .learn import has
from .levels import Level
from .widgets import panel
from .widgets.help import HelpButton
from .widgets.trunkcard import (
    HEARD_COLUMNS,
    HEARD_LEVELS,
    MAX_TALKGROUP,
    CallCard,
    CallLinger,
    decoder_text,
    heard_keys,
    heard_row,
    held_text,
    hold_state,
    import_text,
    install_prompt,
    log_line,
    mhz,
    name_prompt,
    names_text,
    patch_text,
    plan_text,
    record_blocked,
    recording_text,
    site_number,
    site_text,
    sites_intro,
    skipped_text,
    status_text,
    system_title,
    talkgroup_name,
    talking_placeholder,
    typed_talkgroup,
    voice_text,
    waiting_text,
)

REFRESH_HZ = 5
# How long a one-off answer - "already the newest" - stays under the voice
# controls before the running account of the voice takes the line back.
NOTE_S = 8.0
# How long Record calls keeps the state it was clicked to before the engine's
# word is taken over it. The click is a command the DSP thread acts on at its
# next block, and a refresh landing in between would flick the button back.
RECORD_ASKED_S = 1.0
# Where the frequency box opens when nothing has been remembered: the bottom
# of the 800 MHz public safety allocation, which is where the busiest systems
# in the country put their control channels. A starting point to type over,
# not a claim about anybody's area.
DEFAULT_CONTROL_HZ = 851_012_500
# What the frequency box accepts. The bottom is well below any trunked
# system and keeps a stray keystroke from asking for the HF bands.
MIN_CONTROL_HZ = 25_000_000
# How many raw control messages the Expert log keeps on screen. Forty a
# second arrive on the busier local system, so this is a couple of minutes.
LOG_LINES = 5_000
SORT_ROLE = Qt.ItemDataRole.UserRole + 1
LAST_HEARD_COLUMN = 1
# The page's opening paragraph is prose, and prose across a whole monitor is
# a line the eye cannot get back from: about a hundred and twenty characters.
INTRO_WIDTH = 760
INTRO = (
    "Police, fire and ambulance radio is mostly trunked: each call is handed "
    "whichever frequency is free, so there is no one channel to tune to. "
    "Instead, every call is announced on the system's control channel. This "
    "screen reads it to show who is talking, and can follow the calls to play "
    "them. While it runs, the station you were listening to goes quiet."
)

VIEW_STYLE = (
    DIALOG_STYLE
    + """
QWidget#trunked { background: #0b0e13; }
QLabel#heading { color: #e6edf3; font-size: 19px; font-weight: 600; }
QLabel#subheading { color: #8b98a5; font-size: 12px; }
QLabel#status { color: #8b98a5; font-size: 12px; }
QLabel#system { color: #e6edf3; font-size: 14px; font-weight: 600; }
/* The two boxes along the top, drawn like the call cards under them. */
QFrame#box {
    background: #10151c; border: 1px solid #1d232b; border-radius: 6px;
}
QLabel#section { color: #8b98a5; font-size: 11px; font-weight: 700; }
QLabel#detailText { color: #8b98a5; font-size: 12px; }
QLabel#empty { color: #6d7b89; font-size: 13px; }
QPushButton#listen {
    background: #5ad1ff; color: #0b0e13; border: none;
    border-radius: 4px; padding: 8px 24px; font-weight: 600; font-size: 13px;
}
QPushButton#listen:hover { background: #7cdcff; }
QPushButton#voice {
    background: #161b22; color: #e6edf3; border: 1px solid #5ad1ff;
    border-radius: 4px; padding: 6px 16px; font-weight: 600;
}
QPushButton#voice:hover { background: #1b2530; }
QPushButton#voice:checked { background: #5ad1ff; color: #0b0e13; }
QPushButton#minor {
    background: #161b22; color: #8b98a5;
    border: 1px solid #2b323b; border-radius: 4px; padding: 5px 12px;
}
QPushButton#minor:hover { border-color: #3d4650; color: #e6edf3; }
QPushButton#minor:disabled { color: #4a5561; }
QLabel#voiceStatus { color: #cbd5e0; font-size: 12px; }
QLabel#namesNote { color: #8b98a5; font-size: 11px; }
QComboBox {
    background: #161b22; color: #e6edf3;
    border: 1px solid #2b323b; border-radius: 3px; padding: 3px 8px;
}
QDoubleSpinBox, QLineEdit {
    background: #10151c; color: #e6edf3; border: 1px solid #2b323b;
    border-radius: 3px; padding: 4px 6px; font-size: 13px;
}
/* The talkgroup being held, lit the way a playing call's card is. */
QLineEdit[held="true"] {
    border-color: #5ad1ff; background: #0f1a22; color: #e6edf3; font-weight: 600;
}
QPlainTextEdit {
    background: #10151c; color: #8b98a5; border: 1px solid #2b323b;
}
/* Both the scroll area and its contents are named - see `discover_view.py`
   for what happens when only one of them is. */
QScrollArea { border: none; background: #0b0e13; }
QWidget#callList, QWidget#details { background: #0b0e13; }
QSplitter::handle { background: #161c25; }
"""
    # Styling the box above is what makes Qt lay its arrows out itself, side
    # by side under Windows 11; these put them back one over the other.
    + panel.SPIN_ARROWS
)


class _Item(QTreeWidgetItem):
    """A ledger row that sorts on its measurements rather than its words."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        column = self.treeWidget().sortColumn() if self.treeWidget() else 0
        mine = self.data(column, SORT_ROLE)
        theirs = other.data(column, SORT_ROLE)
        if mine is None or theirs is None:
            return self.text(column) < other.text(column)
        return mine < theirs


def _section(text: str) -> QLabel:
    label = QLabel(text.upper())
    label.setObjectName("section")
    return label


def _section_row(label: QLabel, button: QWidget | None) -> QWidget:
    """A section heading with its question mark, if there is one, beside it."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    layout.addWidget(label)
    if button is not None:
        layout.addWidget(button)
    layout.addStretch(1)
    return row


def _detail() -> QLabel:
    label = QLabel("")
    label.setObjectName("detailText")
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class TrunkView(QWidget):
    """Read a trunked system's control channel and list who is talking."""

    helpRequested = QtSignal(str)

    def __init__(
        self,
        engine: Engine,
        level: Level = Level.SIMPLE,
        settings: Settings | None = None,
        talkgroups: TalkgroupBook | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.settings = settings
        # In memory only when nobody hands one over, so a test never reads
        # or writes the user's own names.
        self.talkgroups = talkgroups if talkgroups is not None else TalkgroupBook()
        # Whose names are shown: the system being read, once it has said
        # who it is. None until then, and every talkgroup is its number.
        self._key: str | None = None
        # The names the engine was last handed, by system and revision, so
        # they cross to the DSP thread once per change rather than per update.
        self._sent_names: tuple[str | None, int] | None = None
        # Until when the line beside Import says how an import went.
        self._names_note_until = 0.0
        self.level = level
        self._cards: dict[tuple[str, int], CallCard] = {}
        self._order: tuple[tuple[str, int], ...] = ()
        # Which calls Talking now draws: those in progress, and for a couple
        # of seconds those just ended, so a short call can still be read.
        self._linger = CallLinger()
        self._items: dict[int, _Item] = {}
        self._sites: tuple = ()
        # The receiver clock of the newest message already in the log, so
        # each update appends only what is new. A new session starts its
        # clock at zero, which is how a move to another site is noticed.
        self._logged_until = -1.0
        # The voice. Which calls to play is the user's choice for this sitting
        # and is held here as well as on the engine, so a button pressed twice
        # between two updates toggles rather than repeating itself.
        self.installer = Installer()
        self._prefs = engine.trunk_follow
        # True while the confirmation is open: the timer keeps firing under a
        # modal dialog, and must not open a second one.
        self._asking = False
        # Whether the check now running was Check for update rather than Set
        # up voice, which changes what an answer of "the same version" means.
        self._updating = False
        # Whether the last look at the installer found it installing, so the
        # moment it finishes is seen once.
        self._was_installing = False
        self._note_until = 0.0
        # Where Go there came from - its frequency and what to call it - so
        # the Back button can return there. None when there is nowhere to go
        # back to.
        self._came_from: tuple[int, str] | None = None
        # A control channel asked for while another feature still has the
        # radio - Open system on a Discover card, pressed while its sweep was
        # still stopping. The engine refuses a session until the radio is
        # free, so the request waits here and the timer makes it.
        self._pending_hz: int | None = None
        # Until when Record calls shows what it was clicked to; see
        # `RECORD_ASKED_S`.
        self._record_asked_until = 0.0

        self._build()
        self.set_level(level)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(int(1000 / REFRESH_HZ))

    # -- construction ------------------------------------------------------

    def _build(self) -> None:
        self.setObjectName("trunked")
        self.setStyleSheet(VIEW_STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(10)

        heading = QLabel("Trunked radio")
        heading.setObjectName("heading")
        outer.addWidget(_section_row(heading, self._help(topic="trunked")))
        subheading = QLabel(INTRO)
        subheading.setObjectName("subheading")
        subheading.setWordWrap(True)
        subheading.setMaximumWidth(INTRO_WIDTH)
        outer.addWidget(subheading)

        # The two things a person does on this page, each in a box of its own
        # with everything it says inside it: which system to read, and whether
        # to play its calls. Side by side, so neither line of words runs the
        # width of the screen.
        boxes = QHBoxLayout()
        boxes.setSpacing(12)
        boxes.addWidget(self._build_control(), 1)
        boxes.addWidget(self._build_voice(), 1)

        # -- the calls and the ledger, on the left ------------------------
        talking = QWidget()
        talking_layout = QVBoxLayout(talking)
        talking_layout.setContentsMargins(0, 0, 0, 0)
        talking_layout.setSpacing(6)
        talking_layout.addWidget(
            _section_row(_section("Talking now"), self._help(topic="talkgroups"))
        )
        self.call_area = QScrollArea()
        self.call_area.setWidgetResizable(True)
        self.call_area.viewport().setAutoFillBackground(True)
        palette = self.call_area.viewport().palette()
        palette.setColor(self.call_area.viewport().backgroundRole(), QColor("#0b0e13"))
        self.call_area.viewport().setPalette(palette)
        holder = QWidget()
        holder.setObjectName("callList")
        self.call_layout = QVBoxLayout(holder)
        self.call_layout.setContentsMargins(0, 0, 8, 0)
        self.call_layout.setSpacing(6)
        self.empty = QLabel(talking_placeholder(None, False))
        self.empty.setObjectName("empty")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.call_layout.addWidget(self.empty)
        self.call_layout.addStretch(1)
        self.call_area.setWidget(holder)
        talking_layout.addWidget(self.call_area, 1)

        heard = QWidget()
        heard_layout = QVBoxLayout(heard)
        heard_layout.setContentsMargins(0, 0, 0, 0)
        heard_layout.setSpacing(6)
        heard_layout.addWidget(self._build_heard_heading())
        self.heard = QTreeWidget()
        self.heard.setColumnCount(len(HEARD_COLUMNS))
        self.heard.setHeaderLabels(list(HEARD_COLUMNS))
        self.heard.setAlternatingRowColors(True)
        self.heard.setRootIsDecorated(False)
        self.heard.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        header = self.heard.header()
        fit = QHeaderView.ResizeMode.ResizeToContents
        for column in range(len(HEARD_COLUMNS) - 1):
            header.setSectionResizeMode(column, fit)
        header.setSectionResizeMode(
            len(HEARD_COLUMNS) - 1, QHeaderView.ResizeMode.Stretch
        )
        header.setSortIndicatorShown(True)
        header.setSectionsClickable(True)
        # Most recently heard first, the way Monitor's list leads with what
        # is busy: the ledger is for "who was that a moment ago".
        header.setSortIndicator(LAST_HEARD_COLUMN, Qt.SortOrder.AscendingOrder)
        self.heard.setSortingEnabled(True)
        # Naming in place: a double-click on a row, or the row's own menu.
        self.heard.itemDoubleClicked.connect(self._heard_double_clicked)
        self.heard.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.heard.customContextMenuRequested.connect(self._heard_menu)
        heard_layout.addWidget(self.heard, 1)

        left = QSplitter(Qt.Orientation.Vertical)
        left.addWidget(talking)
        left.addWidget(heard)
        left.setChildrenCollapsible(False)
        # Stated, for the reason the aircraft screen gives: an empty list
        # hints at nothing and would open as a strip.
        left.setSizes([600, 400])

        # -- what the system says about itself, on the right --------------
        self.details = QWidget()
        self.details.setObjectName("details")
        details = QVBoxLayout(self.details)
        details.setContentsMargins(8, 0, 0, 0)
        details.setSpacing(6)
        # At the head of the column, level with the two boxes on the left,
        # and drawn like them: it is a thing a person does on this page, and
        # what follows it is the system's account of itself.
        details.addWidget(self._build_recording())
        details.addSpacing(6)
        details.addWidget(
            _section_row(
                _section("Neighbouring sites"), self._help(topic="trunked-sites")
            )
        )
        self.sites_intro = _detail()
        details.addWidget(self.sites_intro)
        self.sites_box = QWidget()
        # A grid, so every Go there sits just after the widest name in one
        # straight column, rather than at the far edge of a wide column with
        # half a screen between each button and the site it goes to.
        self.sites_layout = QGridLayout(self.sites_box)
        self.sites_layout.setContentsMargins(0, 0, 0, 0)
        self.sites_layout.setHorizontalSpacing(16)
        self.sites_layout.setVerticalSpacing(4)
        self.sites_layout.setColumnStretch(2, 1)
        details.addWidget(self.sites_box)
        self.no_sites = _detail()
        self.no_sites.setText("None named yet.")
        details.addWidget(self.no_sites)
        details.addWidget(
            _section_row(
                _section("Standby control channels"),
                self._help(topic="trunked-sites"),
            )
        )
        self.standby = _detail()
        self.standby.setToolTip(
            "Spare frequencies this site can move its control channel to. If the "
            "one being read goes quiet, this page tries these by itself."
        )
        details.addWidget(self.standby)
        details.addWidget(
            _section_row(_section("Patched talkgroups"), self._help(topic="talkgroups"))
        )
        self.patches = _detail()
        details.addWidget(self.patches)
        self.plan_heading = _section("Channel plans")
        details.addWidget(self.plan_heading)
        self.plans = _detail()
        details.addWidget(self.plans)
        self.log_heading = _section("Control messages")
        details.addWidget(self.log_heading)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(LOG_LINES)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(9)
        self.log.setFont(mono)
        details.addWidget(self.log, 1)
        self.details_spacer = QWidget()
        details.addWidget(self.details_spacer, 1)
        detail_area = QScrollArea()
        detail_area.setWidgetResizable(True)
        # Everything in the column wraps, and the log scrolls by itself, so a
        # sideways scroll bar here would only ever scroll a few pixels of
        # margin back and forth.
        detail_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        detail_area.setWidget(self.details)
        self.detail_area = detail_area

        self.split = QSplitter(Qt.Orientation.Horizontal)
        # The boxes head the left column rather than the page, so they line
        # up with the lists under them and the system's own account on the
        # right gets the full height its neighbours need.
        column = QWidget()
        column_layout = QVBoxLayout(column)
        column_layout.setContentsMargins(0, 0, 0, 0)
        column_layout.setSpacing(10)
        column_layout.addLayout(boxes)
        column_layout.addWidget(left, 1)
        self.split.addWidget(column)
        self.split.addWidget(detail_area)
        self.split.setChildrenCollapsible(False)
        self.split.setSizes([640, 400])
        outer.addWidget(self.split, 1)

    def _build_heard_heading(self) -> QWidget:
        """Heard, its question mark, and from Standard the list of names.

        Import and Export are about a whole published list of the system,
        which is a Standard thing to have gone looking for; naming one
        talkgroup is at every level, on its card and on its row here.
        """
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(_section("Heard"))
        button = self._help(topic="talkgroups")
        if button is not None:
            layout.addWidget(button)
        layout.addStretch(1)
        self.names_note = QLabel("")
        self.names_note.setObjectName("namesNote")
        layout.addWidget(self.names_note)
        layout.addSpacing(6)
        self.import_names = QPushButton("Import names...")
        self.import_names.setObjectName("minor")
        self.import_names.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_names.clicked.connect(self._import_clicked)
        layout.addWidget(self.import_names)
        self.export_names = QPushButton("Export names...")
        self.export_names.setObjectName("minor")
        self.export_names.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_names.clicked.connect(self._export_clicked)
        layout.addWidget(self.export_names)
        return row

    def _box(self, title: str, topic: str) -> tuple[QFrame, QVBoxLayout]:
        """One of the boxes along the top: a heading with its question mark."""
        box = QFrame()
        box.setObjectName("box")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(8)
        layout.addWidget(_section_row(_section(title), self._help(topic=topic)))
        return box, layout

    def _build_control(self) -> QFrame:
        """Which system to read, who it turned out to be, and how well it reads."""
        box, layout = self._box("Control channel", topic="control-channel")
        row = QHBoxLayout()
        row.setSpacing(10)
        self.frequency = QDoubleSpinBox()
        self.frequency.setDecimals(5)
        self.frequency.setRange(MIN_CONTROL_HZ / 1e6, MAX_TUNE_HZ / 1e6)
        self.frequency.setSuffix(" MHz")
        # One channel of the finest raster trunked systems use.
        self.frequency.setSingleStep(0.00625)
        self.frequency.setKeyboardTracking(False)
        self.frequency.setMinimumWidth(150)
        self.frequency.setValue(self._remembered_hz() / 1e6)
        self.frequency.setToolTip(
            "The control channel of the system to read: the one frequency of a "
            "trunked system that transmits all the time."
        )
        self.frequency.lineEdit().returnPressed.connect(self._entered)
        panel.guard_wheel(self.frequency)
        row.addWidget(self.frequency)
        self.listen_button = QPushButton("Listen")
        self.listen_button.setObjectName("listen")
        self.listen_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.listen_button.clicked.connect(self._listen_clicked)
        row.addWidget(self.listen_button)
        # Go there moves the session to a site that may be too far away to
        # hear, and then the frequency it came from is gone from the box. This
        # is the way back, for as long as there is somewhere to go back to.
        self.back_button = QPushButton("")
        self.back_button.setObjectName("minor")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self._go_back)
        self.back_button.setVisible(False)
        row.addWidget(self.back_button)
        row.addStretch(1)
        layout.addLayout(row)

        self.system = QLabel("")
        self.system.setObjectName("system")
        self.system.setWordWrap(True)
        self.system.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.system.setVisible(False)
        layout.addWidget(self.system)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.setVisible(False)
        layout.addWidget(self.status)
        layout.addStretch(1)
        return box

    def _build_voice(self) -> QFrame:
        """The voice: set up, play, what it is doing, and at Standard its upkeep."""
        box, layout = self._box("Voice", topic="trunked-voice")
        row = QHBoxLayout()
        row.setSpacing(10)
        self.setup_voice = QPushButton("Set up voice...")
        self.setup_voice.setObjectName("voice")
        self.setup_voice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setup_voice.setToolTip(
            "Fetch the voice decoder this page needs to play calls. It says what "
            "it will download, and asks, before fetching anything."
        )
        self.setup_voice.clicked.connect(self._setup_clicked)
        row.addWidget(self.setup_voice)
        self.play_calls = QPushButton("Play calls")
        self.play_calls.setObjectName("voice")
        self.play_calls.setCheckable(True)
        self.play_calls.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_calls.setToolTip(
            "Follow each call that is in the clear and play it. The radio leaves "
            "the control channel for the length of each one."
        )
        self.play_calls.clicked.connect(self._play_clicked)
        row.addWidget(self.play_calls)
        self.cancel_install = QPushButton("Cancel")
        self.cancel_install.setObjectName("minor")
        self.cancel_install.clicked.connect(self.installer.cancel)
        row.addWidget(self.cancel_install)
        row.addStretch(1)
        layout.addLayout(row)
        self.voice_status = QLabel("")
        self.voice_status.setObjectName("voiceStatus")
        self.voice_status.setWordWrap(True)
        self.voice_status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.voice_status)

        # The hold: typed in here by number, for one looked up in a published
        # list of the system, and shown here lit however it was set - a card's
        # Hold puts its number in the field - with Stop holding beside it. The
        # buttons on a call's card go with the call, so without this a hold
        # would outlive the only thing that could release it.
        self.hold_row = QWidget()
        hold = QHBoxLayout(self.hold_row)
        hold.setContentsMargins(0, 0, 0, 0)
        hold.setSpacing(8)
        self.hold_caption = QLabel("Hold a talkgroup:")
        self.hold_caption.setObjectName("voiceStatus")
        # As wide as the longer of its two wordings, so the field does not
        # shift sideways when a hold is set or let go.
        caption_font = QFont(self.hold_caption.font())
        caption_font.setPixelSize(12)
        caption_metrics = QFontMetrics(caption_font)
        self.hold_caption.setMinimumWidth(
            max(
                caption_metrics.horizontalAdvance(state.caption)
                for state in (hold_state("", None), hold_state("1", 1))
            )
            + 2
        )
        hold.addWidget(self.hold_caption)
        self.hold_entry = QLineEdit()
        self.hold_entry.setPlaceholderText("number")
        self.hold_entry.setMaxLength(len(str(MAX_TALKGROUP)))
        # Digits only as they are typed; whether they make a talkgroup is
        # `typed_talkgroup`'s question, and the button greys until they do.
        self.hold_entry.setValidator(
            QRegularExpressionValidator(QRegularExpression(r"\d*"), self.hold_entry)
        )
        # Five digits wide, measured in the size the stylesheet draws them.
        font = QFont(self.hold_entry.font())
        font.setPixelSize(13)
        metrics = QFontMetrics(font)
        self.hold_entry.setFixedWidth(
            max(metrics.horizontalAdvance("88888"), metrics.horizontalAdvance("number"))
            + 28
        )
        self.hold_entry.textChanged.connect(self._show_hold_entry)
        self.hold_entry.returnPressed.connect(self._hold_typed)
        hold.addWidget(self.hold_entry)
        self.hold_button = QPushButton("Hold")
        self.hold_button.setObjectName("minor")
        self.hold_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hold_button.setEnabled(False)
        self.hold_button.clicked.connect(self._hold_clicked)
        hold.addWidget(self.hold_button)
        hold.addStretch(1)
        self.hold_row.setVisible(False)
        layout.addWidget(self.hold_row)
        # The hold the field was last filled from, so it is filled once per
        # change of hold rather than over the user's typing five times a
        # second. A sentinel, because None is a hold too: no hold.
        self._shown_held: int | None | object = object()
        # A number typed over a hold and then left without pressing Hold
        # gives the field back to the hold, so whenever nobody is typing in
        # it the row says what is held.
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focus_changed)

        # What is skipped, for as long as it stands, beside the button that
        # undoes it. The button leads its own sentence, so the two stay
        # together however the words wrap.
        self.stop_skipping = QPushButton("Stop skipping")
        self.stop_skipping.setToolTip("Play the talkgroups you skipped again.")
        self.stop_skipping.clicked.connect(self._stop_skipping)
        self.skipped_row, self.skipped_label = self._choice_row(self.stop_skipping)
        layout.addWidget(self.skipped_row)
        layout.addStretch(1)

        # The upkeep, kept to the foot of the box: which decoder, and the two
        # buttons somebody needs once a month rather than once a call.
        self.voice_footer = QWidget()
        footer = QHBoxLayout(self.voice_footer)
        footer.setContentsMargins(0, 4, 0, 0)
        footer.setSpacing(8)
        self.decoder = QLabel("")
        self.decoder.setObjectName("status")
        self.decoder.setWordWrap(True)
        footer.addWidget(self.decoder, 1)
        self.update_voice = QPushButton("Check for update")
        self.update_voice.setObjectName("minor")
        self.update_voice.setToolTip(
            "Ask whether a newer voice decoder has been released."
        )
        self.update_voice.clicked.connect(self._update_clicked)
        footer.addWidget(self.update_voice, 0, Qt.AlignmentFlag.AlignBottom)
        self.remove_voice = QPushButton("Remove")
        self.remove_voice.setObjectName("minor")
        self.remove_voice.clicked.connect(self._remove_clicked)
        footer.addWidget(self.remove_voice, 0, Qt.AlignmentFlag.AlignBottom)
        self.voice_footer.setVisible(False)
        layout.addWidget(self.voice_footer)
        return box

    def _build_recording(self) -> QFrame:
        """Recording calls: the basic half of the listening screen's Recording section.

        Record, where the files go, which format, and when to stop - and
        two things left out on purpose. How long one file may run: a file
        here is one talkgroup's conversation, over long before any cap. And
        the hang time, which is the follower's own reply window, so a reply
        lands in the file of the call it answers. It is Standard's, like the
        section it comes from, which is where the column it heads begins.
        """
        box, layout = self._box("Recording", topic="recording")
        row = QHBoxLayout()
        row.setSpacing(10)
        self.record_button = QPushButton("Record calls")
        self.record_button.setObjectName("voice")
        self.record_button.setCheckable(True)
        self.record_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.record_button.clicked.connect(self._record_clicked)
        row.addWidget(self.record_button)
        self.record_folder = QPushButton("Open recording folder")
        self.record_folder.setObjectName("minor")
        self.record_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.record_folder.setToolTip(
            "Show the recordings and their notes in a folder window. They are "
            "listed on the Recordings screen too, which can take the silence "
            "between calls out."
        )
        self.record_folder.clicked.connect(self._open_recording_folder)
        row.addWidget(self.record_folder)
        row.addStretch(1)
        layout.addLayout(row)

        options = QGridLayout()
        options.setContentsMargins(0, 0, 0, 0)
        options.setHorizontalSpacing(10)
        options.setVerticalSpacing(6)
        self.record_format = QComboBox()
        for caption, value in repro.FORMAT_CHOICES:
            self.record_format.addItem(caption, value)
        self.record_format.setToolTip(
            "Compressed files are about a fifth the size. Raw files are exactly "
            "what was played, which is what you want if you are going to measure "
            "them."
        )
        self.record_limit = QComboBox()
        for caption, minutes in repro.SESSION_LIMIT_CHOICES:
            self.record_limit.addItem(caption, minutes)
        self.record_limit.setToolTip(
            "How long to go on recording before switching itself off."
        )
        for line, (caption, combo, key) in enumerate(
            (
                ("Save as", self.record_format, "trunk_record_format"),
                ("Stop after", self.record_limit, "trunk_record_session_minutes"),
            )
        ):
            self._remember_choice(combo, key)
            combo.activated.connect(self._record_settings_changed)
            # The column scrolls, and a drop-down the wheel was only passing
            # over must not change.
            panel.guard_wheel(combo)
            label = QLabel(caption)
            label.setObjectName("voiceStatus")
            options.addWidget(label, line, 0)
            options.addWidget(combo, line, 1)
        options.setColumnStretch(2, 1)
        layout.addLayout(options)

        self.record_status = QLabel("")
        self.record_status.setObjectName("voiceStatus")
        self.record_status.setWordWrap(True)
        self.record_status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.record_status)
        return box

    def _remember_choice(self, combo: QComboBox, key: str) -> None:
        """Open a drop-down on what was chosen last time, if it still offers that."""
        if self.settings is None:
            return
        value = self.settings.get(key)
        index = combo.findData(value)
        if index < 0 and isinstance(value, str) and value.isdigit():
            index = combo.findData(int(value))
        if index >= 0:
            combo.setCurrentIndex(index)

    @staticmethod
    def _choice_row(button: QPushButton) -> tuple[QWidget, QLabel]:
        """A button that undoes a choice, and the sentence saying what it is."""
        button.setObjectName("minor")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        label = QLabel("")
        label.setObjectName("voiceStatus")
        label.setWordWrap(True)
        layout.addWidget(label, 1)
        row.setVisible(False)
        return row, label

    def _help(self, topic: str) -> HelpButton | None:
        """A question mark into the Learn tab, or nothing if there is no article."""
        if not has(topic):
            return None
        button = HelpButton(topic)
        button.helpRequested.connect(self.helpRequested.emit)
        return button

    def _remembered_hz(self) -> int:
        value = None if self.settings is None else self.settings.get("trunk_control_hz")
        try:
            hz = int(value) if value else DEFAULT_CONTROL_HZ
        except (TypeError, ValueError):
            hz = DEFAULT_CONTROL_HZ
        return min(max(hz, MIN_CONTROL_HZ), MAX_TUNE_HZ)

    # -- level -------------------------------------------------------------

    def set_level(self, level: Level) -> None:
        """What the system says about itself is Standard's; its workings, Expert's.

        Simple is who is talking and who has been: the two lists on the
        left. The neighbouring sites, the standby channels and the patches
        are for somebody following a system around; the channel plans and
        the raw messages are for somebody checking this app's reading of it.
        """
        self.level = level
        for column, wanted in enumerate(HEARD_LEVELS):
            self.heard.setColumnHidden(column, level < wanted)
        self.detail_area.setVisible(level >= Level.STANDARD)
        for widget in (self.import_names, self.export_names):
            widget.setVisible(level >= Level.STANDARD)
        expert = level >= Level.EXPERT
        for widget in (self.plan_heading, self.plans, self.log_heading, self.log):
            widget.setVisible(expert)
        # The log takes the column's spare height at Expert; below it the
        # spacer does, so the rows above stay at the top.
        self.details_spacer.setVisible(not expert)
        for card in self._cards.values():
            card.set_level(level)
        # Re-rendered now rather than at the next update: the session may be
        # stopped, and a level change that shows nothing until something
        # else happens reads as a broken control.
        self._render(self.engine.trunk_update())

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        # Somebody may have deleted the decoder's folder since last time.
        self.installer.refresh()
        self._timer.start()

    def stop(self) -> None:
        """Leaving the screen gives the radio back, as the aircraft screen does.

        The tuner is parked beside a control channel, where there is nothing
        to listen to, and a listener who went back to the listening screen
        and found it silent would have no way of knowing why.
        """
        self._timer.stop()
        self._pending_hz = None
        if self.engine.receiving_trunk:
            self.engine.stop_trunk()
        # Now rather than at the next update, which is not until the page is
        # shown again: the cards would be there for a moment when it was.
        self._drop_cards()

    # -- receiving ---------------------------------------------------------

    def open_system(self, control_hz: float) -> None:
        """Start reading a control channel found somewhere else in the app.

        Discover's Open system, which arrives here with the sweep that found
        the channel still stopping; `_start` waits for it.
        """
        self.frequency.setValue(control_hz / 1e6)
        self._start(int(round(control_hz)))

    def _listen_clicked(self) -> None:
        if self.engine.receiving_trunk:
            self.engine.stop_trunk()
            return
        if self._pending_hz is not None:
            # Stop, while waiting: the user has changed their mind.
            self._pending_hz = None
            return
        self._start(self._entered_hz())

    def _radio_busy(self) -> bool:
        """Whether another feature still has the radio, so a session would be refused."""
        engine = self.engine
        return engine.scanning or engine.monitoring or engine.receiving_adsb

    def _entered(self) -> None:
        """Return in the frequency box: read that, whether or not a session is running."""
        self._start(self._entered_hz())

    def _entered_hz(self) -> int:
        # Snapped to 125 Hz, the finest step any channel plan can express,
        # so a value typed with a stray sixth decimal is still a channel.
        return int(round(self.frequency.value() * 1e6 / 125.0)) * 125

    def _start(self, control_hz: int) -> None:
        if self.settings is not None:
            self.settings["trunk_control_hz"] = int(control_hz)
            self.settings.save()
        self._clear()
        # A frequency chosen any other way than Go there is somewhere the user
        # meant to be, and Back would only take them away from it.
        self._came_from = None
        self.status.setText("Tuning to the control channel...")
        self.status.setVisible(True)
        if self._radio_busy():
            self._pending_hz = int(control_hz)
            self._render(self.engine.trunk_update())
            return
        self._pending_hz = None
        self.engine.start_trunk(control_hz)

    def _go_to_site(self, control_hz: int) -> None:
        """A neighbouring site's button: the same session, somewhere else.

        The site being left is remembered first, by its number where the
        system has said it, because a neighbour may be too far away to hear
        and the frequency box will no longer say where the working one was.
        """
        update = self.engine.trunk_update()
        came_from = None
        if update is not None and update.listening_hz != control_hz:
            state = update.state
            if state.rfss is not None and state.site is not None:
                name = f"site {site_number(state.rfss, state.site)}"
            else:
                name = mhz(update.listening_hz)
            came_from = (int(update.listening_hz), name)
        self.frequency.setValue(control_hz / 1e6)
        self._start(control_hz)
        self._came_from = came_from
        self._show_back()

    def _go_back(self) -> None:
        """Back: read the control channel Go there left, and forget it."""
        if self._came_from is None:
            return
        hz, _name = self._came_from
        self.frequency.setValue(hz / 1e6)
        self._start(hz)
        self._show_back()

    def _show_back(self) -> None:
        if self._came_from is None:
            self.back_button.setVisible(False)
            return
        hz, name = self._came_from
        self.back_button.setText(f"Back to {name}")
        self.back_button.setToolTip(
            f"Read {mhz(hz)} again: the control channel you were reading before "
            "Go there."
        )
        self.back_button.setVisible(True)

    def _tick(self) -> None:
        # Driven by what the engine is doing rather than by what the button
        # assumed: a session can refuse to start - a scan is running - and
        # the screen has to agree with the radio either way.
        if self._pending_hz is not None and not self._radio_busy():
            hz, self._pending_hz = self._pending_hz, None
            self.engine.start_trunk(hz)
        self._render(self.engine.trunk_update())

    def _render(self, update: TrunkUpdate | None) -> None:
        receiving = self.engine.receiving_trunk
        waiting = self._pending_hz
        self.listen_button.setText(
            "Stop" if receiving or waiting is not None else "Listen"
        )
        if waiting is not None:
            engine = self.engine
            status = waiting_text(waiting, engine.scanning, engine.monitoring)
        else:
            status = status_text(update, receiving, self.level)
        self.status.setText(status)
        self.status.setVisible(bool(status))
        self.empty.setText(talking_placeholder(update, receiving))
        if update is not None:
            self._key = key_of(update.state)
        self._render_names()
        self._render_voice(update, receiving)
        self._render_recording(receiving)
        if update is None:
            return
        state = update.state
        title = system_title(state, self.level)
        self.system.setText(title)
        self.system.setVisible(bool(title))
        self._show_calls(update, receiving)
        self._show_heard(state)
        if self.level >= Level.STANDARD:
            self._show_details(state, update.listening_hz)
        if self.level >= Level.EXPERT:
            self._show_log(update)

    # -- talking now -------------------------------------------------------

    def _show_calls(self, update: TrunkUpdate, receiving: bool) -> None:
        """Update the cards in place; reorder only when the set changes.

        What is drawn is `CallLinger`'s answer: the calls in progress, and
        for a couple of seconds those that have just ended, dimmed. A new
        call joins at the bottom and the rest stay where the eye left them,
        for the reason the aircraft list gives. With no session running
        nothing is in progress, so nothing is drawn: a card left over from
        a stopped session is a call claiming to be on the air.
        """
        if not receiving:
            self._drop_cards()
            return
        shown = self._linger.update(update.state.calls)
        installed = self.installer.state.installed is not None
        names = self._names()
        seen = {call.key for call, _ended in shown}
        for key in [key for key in self._cards if key not in seen]:
            card = self._cards.pop(key)
            self.call_layout.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        for call, ended in shown:
            card = self._cards.get(call.key)
            if card is None:
                card = CallCard(call, level=self.level, names=names)
                card.holdRequested.connect(self._hold)
                card.skipRequested.connect(self._skip)
                card.nameRequested.connect(self._name_talkgroup)
                card.helpRequested.connect(self.helpRequested.emit)
                self._cards[call.key] = card
                self.call_layout.insertWidget(self.call_layout.count() - 1, card)
            card.set_nameable(self._key is not None)
            card.update_from(call, names=names, ended=ended)
            # An ended call is off the follower's list, so it has no word.
            why = None if ended else update.why_not(call)
            card.set_voice(why, installed, update.outcome, self._prefs)
        order = tuple(call.key for call, _ended in shown)
        if order != self._order:
            self.call_layout.insertWidget(0, self.empty)
            for position, key in enumerate(order):
                self.call_layout.insertWidget(position + 1, self._cards[key])
        self._order = order
        self.empty.setVisible(not shown)

    def _drop_cards(self) -> None:
        """Take every call off Talking now, the lingering ones included."""
        for card in self._cards.values():
            self.call_layout.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        self._cards.clear()
        self._order = ()
        self._linger.clear()
        self.empty.setVisible(True)

    # -- the voice ---------------------------------------------------------

    def _render_voice(self, update: TrunkUpdate | None, receiving: bool) -> None:
        if (
            update is not None
            and update.voice_error
            and self._prefs.enabled
            and update.prefs is self._prefs
        ):
            # The engine gave up on these very choices: untick the button, so
            # one press tries again. Asked by identity - an update published
            # before the user's newest press echoes an older object.
            self._prefs = replace(self._prefs, enabled=False)
            self.engine.set_trunk_follow(self._prefs)
        state = self.installer.state
        self._installer_moved(state)
        state = self.installer.state
        installed = state.installed is not None
        busy = state.busy
        standard = self.level >= Level.STANDARD
        self.setup_voice.setVisible(not installed and not busy)
        self.cancel_install.setVisible(state.stage == "installing")
        self.play_calls.setVisible(installed and not busy)
        # Offered wherever Hold on a card is: a hold is about what plays.
        self.hold_row.setVisible(installed and not busy)
        if self.play_calls.isChecked() != self._prefs.enabled:
            self.play_calls.setChecked(self._prefs.enabled)
        # A running decoder holds its own files open, and Windows will not
        # delete a program that is running.
        self.remove_voice.setEnabled(not receiving)
        self.remove_voice.setToolTip(
            "Stop reading the control channel first: the voice decoder cannot be "
            "removed while it is running."
            if receiving
            else "Delete the voice decoder from this computer."
        )
        if self._prefs.held != self._shown_held:
            self._shown_held = self._prefs.held
            if self._prefs.held is not None:
                self.hold_entry.setText(str(self._prefs.held))
        self._show_hold_entry()
        skipped = skipped_text(self._prefs, self._names())
        self.skipped_label.setText(skipped)
        self.skipped_row.setVisible(installed and bool(skipped))
        decoder = decoder_text(state, update.voice if update else None, self.level)
        self.decoder.setText(decoder)
        self.voice_footer.setVisible(standard and installed and not busy)
        if time.monotonic() > self._note_until:
            self.voice_status.setText(
                voice_text(
                    update,
                    receiving,
                    state,
                    self.engine.muted,
                    names=self._names(),
                    prefs=self._prefs,
                )
            )

    def _note(self, text: str) -> None:
        """Say something the state does not carry, for long enough to be read."""
        self.voice_status.setText(text)
        self._note_until = time.monotonic() + NOTE_S

    def _installer_moved(self, state: InstallState) -> None:
        """Act on the installer reaching a stage: ask, or switch the calls on."""
        stage = state.stage
        finished = stage == "done" and self._was_installing
        self._was_installing = stage == "installing"
        if stage == "ready" and not self._asking:
            release, found = state.release, state.installed
            if (
                self._updating
                and found is not None
                and release is not None
                and release.version == found.version
            ):
                self._updating = False
                self.installer.cancel()
                self._note(f"dsd-neo {found.version} is already the newest release.")
                return
            self._asking = True
            try:
                yes = release is not None and self._confirm(
                    install_prompt(release, plugins.plugin_dir())
                )
            finally:
                self._asking = False
            self._updating = False
            if yes:
                self.installer.install()
            else:
                self.installer.cancel()
        elif finished and not state.message and not self._prefs.enabled:
            # Set up because the user wanted to hear the calls: once it is in
            # and Windows has agreed to run it, they play.
            self._set_prefs(replace(self._prefs, enabled=True))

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
        self._note_until = 0.0
        self._updating = False
        self.installer.check()
        self._render_voice(self.engine.trunk_update(), self.engine.receiving_trunk)

    def _update_clicked(self) -> None:
        self._note_until = 0.0
        self._updating = True
        self.installer.check()
        self._render_voice(self.engine.trunk_update(), self.engine.receiving_trunk)

    def _remove_clicked(self) -> None:
        if self.engine.receiving_trunk:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Remove the voice decoder")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(
            "Delete dsd-neo from this computer? Calls will not play until it is "
            "set up again."
        )
        remove = box.addButton("Remove", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Keep it", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not remove:
            return
        self._set_prefs(replace(self._prefs, enabled=False))
        self.installer.remove()
        self._render_voice(self.engine.trunk_update(), self.engine.receiving_trunk)

    def _play_clicked(self, checked: bool) -> None:
        self._set_prefs(replace(self._prefs, enabled=bool(checked)))

    def _hold(self, talkgroup: int) -> None:
        held = None if self._prefs.held == talkgroup else talkgroup
        skipped = self._prefs.skipped - {talkgroup}
        self._set_prefs(replace(self._prefs, held=held, skipped=skipped))

    def _skip(self, talkgroup: int) -> None:
        skipped = set(self._prefs.skipped)
        skipped.symmetric_difference_update({talkgroup})
        held = None if self._prefs.held == talkgroup else self._prefs.held
        self._set_prefs(replace(self._prefs, held=held, skipped=frozenset(skipped)))

    def _show_hold_entry(self, _text: str = "") -> None:
        """The field, its caption and its button, from what is typed and what is held."""
        state = hold_state(self.hold_entry.text(), self._prefs.held)
        self.hold_caption.setText(state.caption)
        self.hold_button.setText(state.button)
        # Greyed until what is typed is a talkgroup, rather than a button that
        # is pressed and does nothing.
        self.hold_button.setEnabled(state.enabled)
        self.hold_button.setToolTip(
            "Play every talkgroup again, not only the held one."
            if state.stops
            else "Play only this talkgroup, whenever it talks, and switch Play "
            "calls on if it is off."
        )
        self.hold_entry.setToolTip(
            held_text(self._prefs, self._names())
            if state.lit
            else "A talkgroup's number, to play its calls and nobody else's. "
            "Public listings of local radio systems give each talkgroup's number "
            "- on RadioReference it is the DEC column."
        )
        if self.hold_entry.property("held") != state.lit:
            self.hold_entry.setProperty("held", state.lit)
            # Qt re-reads a property selector only when told to.
            self.hold_entry.style().unpolish(self.hold_entry)
            self.hold_entry.style().polish(self.hold_entry)

    def _hold_clicked(self) -> None:
        """The button does what it says: hold what is typed, or let the hold go."""
        if hold_state(self.hold_entry.text(), self._prefs.held).stops:
            self._stop_holding()
        else:
            self._hold_typed()

    def _focus_changed(self, old: QWidget | None, new: QWidget | None) -> None:
        """Leaving the field with a different number in it puts the hold back.

        Moving to the row's own button is not leaving it: that is how what was
        typed gets held.
        """
        row = (self.hold_entry, self.hold_button)
        if not any(old is widget for widget in row):
            return
        if any(new is widget for widget in row):
            return
        held = self._prefs.held
        if held is not None and typed_talkgroup(self.hold_entry.text()) != held:
            self.hold_entry.setText(str(held))

    def _hold_typed(self) -> None:
        """Hold a talkgroup by the number typed in, and play calls if they were off.

        The number usually comes from a published list of the system, for a
        talkgroup that is not talking yet. So it switches Play calls on: a
        hold is a choice about what plays, and with nothing playing it would
        be a button that did nothing. Return in the field always holds - it
        never lets a hold go, so pressing it twice is still holding - and
        the button lets go only when it says Stop holding.
        """
        talkgroup = typed_talkgroup(self.hold_entry.text())
        if talkgroup is None:
            return
        self._note_until = 0.0
        self._set_prefs(
            replace(
                self._prefs,
                enabled=True,
                held=talkgroup,
                skipped=self._prefs.skipped - {talkgroup},
            )
        )

    def _stop_holding(self) -> None:
        self._set_prefs(replace(self._prefs, held=None))

    def _stop_skipping(self) -> None:
        self._set_prefs(replace(self._prefs, skipped=frozenset()))

    def _set_prefs(self, prefs: FollowPrefs) -> None:
        self._prefs = prefs
        self.engine.set_trunk_follow(prefs)
        # Repainted now from what the cards already show, so the button the
        # user pressed changes under the pointer rather than a fifth of a
        # second later.
        update = self.engine.trunk_update()
        self._render_voice(update, self.engine.receiving_trunk)
        installed = self.installer.state.installed is not None
        for card in self._cards.values():
            why = None
            if update is not None and not card.ended:
                why = update.why_not(card._latest)
            card.set_voice(why, installed, update.outcome if update else None, prefs)

    # -- recording calls ---------------------------------------------------

    def _render_recording(self, receiving: bool) -> None:
        """The button and the line, from what the recorder is doing.

        Driven from the engine rather than from the last click, as the
        listening screen's recorder is: it stops itself at its limit, on a
        full disk, and when the session ends, and a button left pressed
        after that would be claiming a recording that is not happening.
        """
        status = self.engine.trunk_recording
        installed = self.installer.state.installed is not None
        settled = time.monotonic() >= self._record_asked_until
        if settled and self.record_button.isChecked() != status.enabled:
            self.record_button.setChecked(status.enabled)
        blocked = record_blocked(installed, receiving)
        # A running recording can always be stopped.
        self.record_button.setEnabled(status.enabled or not blocked)
        self.record_button.setToolTip(
            blocked
            if blocked and not status.enabled
            else "Save each call as it plays, one file per talkgroup's "
            "conversation, with notes beside it saying which talkgroup and radio, "
            "and when. Turns Play calls on if it is off. It stops when pressed "
            "again, at Stop, or on leaving this screen."
        )
        self.record_status.setText(
            recording_text(status, receiving, installed, self._prefs)
        )

    def _record_settings(self) -> repro.ReproSettings:
        """What the box says, as the recorder's settings."""
        return repro.ReproSettings(
            file_format=str(self.record_format.currentData()),
            hang_s=CONVERSATION_S,
            max_session_s=float(self.record_limit.currentData()) * 60.0,
        )

    def _record_settings_changed(self, *_: object) -> None:
        if self.settings is not None:
            self.settings.update(
                trunk_record_format=self.record_format.currentData(),
                trunk_record_session_minutes=self.record_limit.currentData(),
            )
            self.settings.save()
        self.engine.set_trunk_recording_settings(self._record_settings())

    def _record_clicked(self, checked: bool) -> None:
        """Record calls: start or stop, and play the calls it is to record.

        A call is recorded as it plays, so recording with Play calls off
        would be a button that did nothing - the bargain Hold a talkgroup
        made. Turning recording off leaves Play calls as it is.
        """
        self._record_asked_until = time.monotonic() + RECORD_ASKED_S
        if not checked:
            self.engine.stop_trunk_recording()
            return
        self.engine.set_trunk_recording_settings(self._record_settings())
        self.engine.start_trunk_recording()
        if not self._prefs.enabled:
            self._set_prefs(replace(self._prefs, enabled=True))

    def _open_recording_folder(self) -> None:
        """The folder the recordings go in, made first if nothing has been yet.

        For the reason the listening screen's button gives: a button that
        does nothing on a machine that has never recorded is the one failure
        nobody reports.
        """
        folder = self.engine.recording_dir
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.warning(
                self, "Open recording folder", f"Could not open {folder}.\n\n{error}"
            )
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(
                self,
                "Open recording folder",
                f"Could not open a folder window. The files are in:\n\n{folder}",
            )

    # -- names -------------------------------------------------------------

    def _names(self) -> dict[int, str]:
        """The names for the system being read; empty until it is identified."""
        return self.talkgroups.names(self._key)

    def _render_names(self) -> None:
        """The import and export buttons, the count, and the engine's copy."""
        known = self._key is not None
        count = self.talkgroups.count(self._key)
        if time.monotonic() > self._names_note_until:
            self.names_note.setText(names_text(self._key, count))
        self.names_note.setVisible(self.level >= Level.STANDARD)
        for button in (self.import_names, self.export_names):
            button.setEnabled(known)
        self.import_names.setToolTip(
            "Read the names of this system's talkgroups from a list: a "
            "RadioReference talkgroup download, a trunk-recorder file, or a "
            "spreadsheet of numbers and names saved as CSV."
            if known
            else "Waiting for the system to say who it is: names are kept for "
            "each system, because the same number is a different talkgroup on "
            "the next one."
        )
        self.export_names.setEnabled(known and count > 0)
        self.export_names.setToolTip(
            "Save this system's names as a CSV file, to keep or to share."
        )
        sent = (self._key, self.talkgroups.revision)
        if sent != self._sent_names:
            self._sent_names = sent
            # For the recorder: a call's notes name the talkgroup, so the
            # Recordings screen can say whose call it was.
            self.engine.set_trunk_names(self._names())

    def _heard_tip(self, talkgroup: int) -> str:
        entry = self.talkgroups.get(self._key, talkgroup)
        lines = []
        if entry is not None:
            lines.append(f"Talkgroup {talkgroup}: {entry.name}")
            if entry.detail:
                lines.append(entry.detail)
        if self._key is not None:
            lines.append("Double-click to give it a name.")
        return "\n".join(lines)

    def _ask_name(self, talkgroup: int, current: str) -> str | None:
        """The name to give a talkgroup, or None if the question was dismissed.

        Its own method so a test can answer it.
        """
        text, ok = QInputDialog.getText(
            self,
            "Name a talkgroup",
            name_prompt(talkgroup, current),
            QLineEdit.EchoMode.Normal,
            current,
        )
        return text if ok else None

    def _name_talkgroup(self, talkgroup: int) -> None:
        """Name on a card, or a row of Heard: ask, keep, and show it at once."""
        if self._key is None:
            return
        key = self._key
        entry = self.talkgroups.get(key, talkgroup)
        text = self._ask_name(talkgroup, entry.name if entry else "")
        if text is None:
            return
        # Asked of the key the question was put for: the session may have
        # moved to another system while the dialog was open.
        self.talkgroups.set_name(key, talkgroup, text)
        self.talkgroups.save()
        self._names_changed()

    def _names_changed(self) -> None:
        """Repaint everything that says a talkgroup's name, now."""
        self._render(self.engine.trunk_update())

    def _heard_talkgroup(self, item: QTreeWidgetItem | None) -> int | None:
        if item is None:
            return None
        value = item.data(0, SORT_ROLE)
        return int(value) if isinstance(value, int) else None

    def _heard_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        talkgroup = self._heard_talkgroup(item)
        if talkgroup is not None:
            self._name_talkgroup(talkgroup)

    def _heard_menu(self, position) -> None:
        """A row's own menu: name it, or give it its number back."""
        talkgroup = self._heard_talkgroup(self.heard.itemAt(position))
        if talkgroup is None or self._key is None:
            return
        menu = QMenu(self)
        menu.addAction(
            f"Name {talkgroup_name(talkgroup, self._names())}...",
            lambda: self._name_talkgroup(talkgroup),
        )
        if self.talkgroups.get(self._key, talkgroup) is not None:
            menu.addAction(
                f"Forget the name, show Talkgroup {talkgroup}",
                lambda: self._forget_name(talkgroup),
            )
        menu.exec(self.heard.viewport().mapToGlobal(position))

    def _forget_name(self, talkgroup: int) -> None:
        if self.talkgroups.remove(self._key, talkgroup):
            self.talkgroups.save()
            self._names_changed()

    def _names_folder(self) -> str:
        value = None if self.settings is None else self.settings.get("talkgroup_dir")
        return str(value) if value else ""

    def _remember_names_folder(self, path: str) -> None:
        if self.settings is not None and path:
            self.settings["talkgroup_dir"] = str(Path(path).parent)
            self.settings.save()

    def _import_clicked(self) -> None:
        if self._key is None:
            return
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Import talkgroup names",
            self._names_folder(),
            "Talkgroup lists (*.csv *.tsv *.txt);;All files (*)",
        )
        if path:
            self.import_names_from(path)

    def import_names_from(self, path: str) -> int:
        """Read a list of names into the system being read; how many were taken."""
        key = self._key
        if key is None:
            return 0
        self._remember_names_folder(path)
        try:
            text = read_csv_file(path)
        except OSError as error:
            QMessageBox.warning(
                self, "Import talkgroup names", f"Could not read {path}.\n\n{error}"
            )
            return 0
        taken = self.talkgroups.from_csv(key, text)
        if taken:
            self.talkgroups.save()
        self._names_changed()
        # Said for long enough to be read, then the count takes the line back.
        self.names_note.setText(import_text(taken, Path(path).name))
        self._names_note_until = time.monotonic() + NOTE_S
        return taken

    def _export_clicked(self) -> None:
        if self._key is None:
            return
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "Export talkgroup names",
            self._names_folder(),
            "CSV files (*.csv)",
        )
        if not path:
            return
        self._remember_names_folder(path)
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(self.talkgroups.to_csv(self._key))
        except OSError as error:
            QMessageBox.warning(
                self, "Export talkgroup names", f"Could not write {path}.\n\n{error}"
            )

    # -- the ledger --------------------------------------------------------

    def _show_heard(self, state: P25State) -> None:
        live = {
            call.talkgroup: call.duration
            for call in state.calls
            if call.talkgroup is not None
        }
        # Filled unsorted and sorted once: a list that re-sorts on every
        # changed cell re-sorts itself a cell at a time.
        names = self._names()
        self.heard.setSortingEnabled(False)
        for group in state.talkgroups:
            self._heard_item(
                group, state.seconds, live.get(group.talkgroup, 0.0), names
            )
        self.heard.setSortingEnabled(True)

    def _heard_item(
        self, group: Talkgroup, now: float, live_s: float, names: dict[int, str]
    ) -> None:
        item = self._items.get(group.talkgroup)
        if item is None:
            item = _Item(self.heard)
            self._items[group.talkgroup] = item
        row = heard_row(
            group, now, live_s, names, number=self.level >= Level.STANDARD
        )
        cells = zip(row, heard_keys(group, now, live_s), strict=True)
        for column, (text, key) in enumerate(cells):
            if item.text(column) != text:
                item.setText(column, text)
            item.setData(column, SORT_ROLE, key)
        tip = self._heard_tip(group.talkgroup)
        if item.toolTip(0) != tip:
            item.setToolTip(0, tip)
        bold = item.font(0)
        if bold.bold() != group.in_call:
            bold.setBold(group.in_call)
            for column in range(len(HEARD_COLUMNS)):
                item.setFont(column, bold)

    # -- the system's own account of itself --------------------------------

    def _show_details(self, state: P25State, listening_hz: int) -> None:
        self.sites_intro.setText(sites_intro(state))
        self._show_sites(state)
        # The broadcast names every control channel of the site, the one
        # being read included; listing that one as a standby for itself
        # would be the screen contradicting the status line above it.
        standby = ", ".join(
            f"{hz / 1e6:.5f}" for hz in state.secondary_hz if hz != listening_hz
        )
        self.standby.setText(f"{standby} MHz" if standby else "None named yet.")
        names = self._names()
        self.patches.setText(
            "\n".join(patch_text(patch, names) for patch in state.patches)
            or "None at the moment."
        )
        self.plans.setText(
            "\n".join(plan_text(plan) for plan in state.plans) or "None heard yet."
        )

    def _show_sites(self, state: P25State) -> None:
        """One row per neighbouring site, rebuilt only when the list changes.

        Each has a button that takes the session there. A site whose control
        channel the system has not been able to name yet - its plan has not
        been heard - is listed without one, rather than with a button that
        would go nowhere.
        """
        key = tuple(
            (site.system_id, site.rfss, site.site, site.control_hz)
            for site in state.neighbours
        )
        if key == self._sites:
            return
        self._sites = key
        while self.sites_layout.count():
            child = self.sites_layout.takeAt(0).widget()
            if child is not None:
                child.setParent(None)
                child.deleteLater()
        for row, site in enumerate(state.neighbours):
            self._add_site(row, site, state)
        self.no_sites.setVisible(not state.neighbours)

    def _add_site(self, row: int, site: Site, state: P25State) -> None:
        label = _detail()
        # One line each: the names are short, and a name that wrapped would
        # leave its button beside the wrong line.
        label.setWordWrap(False)
        label.setText(site_text(site, state))
        self.sites_layout.addWidget(label, row, 0)
        if site.control_hz:
            button = QPushButton("Go there")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(
                "Read this site's control channel instead. It carries the calls "
                "of the radios in its own area, and one nearer to you may come "
                "in better. Back, beside Stop, returns here."
            )
            hz = int(site.control_hz)
            button.clicked.connect(lambda _checked=False, hz=hz: self._go_to_site(hz))
            self.sites_layout.addWidget(button, row, 1)

    def _show_log(self, update: TrunkUpdate) -> None:
        fresh = [tsbk for tsbk in update.log if tsbk.seconds > self._logged_until]
        if update.log and update.log[-1].seconds < self._logged_until:
            # The clock went backwards: a new receiver, at another site.
            fresh = list(update.log)
        if not fresh:
            return
        self._logged_until = fresh[-1].seconds
        self.log.appendPlainText("\n".join(log_line(tsbk) for tsbk in fresh))

    # -- clearing ----------------------------------------------------------

    def _clear(self) -> None:
        self._drop_cards()
        self.heard.clear()
        self._items.clear()
        self._sites = ()
        while self.sites_layout.count():
            child = self.sites_layout.takeAt(0).widget()
            if child is not None:
                child.setParent(None)
                child.deleteLater()
        self.no_sites.setVisible(True)
        self.log.clear()
        self._logged_until = -1.0
        self.system.setText("")
        self.system.setVisible(False)


__all__ = ["DEFAULT_CONTROL_HZ", "TrunkView"]
