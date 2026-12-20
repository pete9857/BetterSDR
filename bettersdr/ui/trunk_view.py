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
one at a time - the pencil on a card, or a double-click in Heard - or read in
from a published list of the system, and handed to the engine so a
recording's notes can say whose call it was.

The page as redesigned (Amendment 27, step 5) is two bars and two panes. The
system bar is which control channel and who it turned out to be; the calls
bar is what plays - Play calls, Record calls, the hold and the skips - with
one line saying what the voice is doing. Under them the calls being made are
cards, in as many columns as the room allows, beside a side panel of tabs:
Heard at every level, the system's own account of itself from Standard, and
its raw messages at Expert. Before the first session the panes are the page
explaining itself.
"""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRegularExpression, Qt, QTimer, QUrl
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import (
    QActionGroup,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QRegularExpressionValidator,
)
from PySide6.QtWidgets import (
    QApplication,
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
    QStackedWidget,
    QTabWidget,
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
from .learn import has
from .levels import Level
from .theme import C, hover_text, qss, set_role
from .widgets import panel
from .widgets.cardgrid import CardGrid
from .widgets.elided import ElidedLabel
from .widgets.flow import FlowLayout
from .widgets.help import HelpButton, HelpLabel, label_for
from .widgets.icons import glyph
from .widgets.trunkcard import (
    CALL_CARD_MIN_PX,
    HEARD_COLUMNS,
    HEARD_LEVELS,
    HEARD_TIPS,
    INTRO_TITLE,
    MAX_TALKGROUP,
    CallCard,
    CallLinger,
    RecentSystem,
    decoder_text,
    heard_keys,
    heard_row,
    held_text,
    hold_state,
    import_text,
    install_prompt,
    intro_paragraphs,
    log_line,
    mhz,
    name_prompt,
    names_text,
    patch_text,
    plan_text,
    recent_entry,
    recent_from_setting,
    recent_text,
    recent_to_setting,
    record_blocked,
    recording_text,
    remember,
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
# Whether a Heard row is drawn as held, skipped or neither, so its colour is
# set once per change rather than five times a second.
MARK_ROLE = Qt.ItemDataRole.UserRole + 2
LAST_HEARD_COLUMN = 1
SUBTITLE = "Who is talking on the police, fire and public-service radio near you."
# The explanation before the first session is at most this wide, as the
# other pages' are: prose across a whole monitor is a line the eye cannot
# get back from.
INTRO_MAX_PX = 760
# How many remembered systems the explanation offers as buttons. The Recent
# menu beside the frequency box has all of them.
INTRO_RECENT = 4
# From this width the side panel is beside the calls rather than under them,
# as the aircraft list is beside its map. Under them on a wide window, Heard
# was a strip across 2,400 px with three columns at its left.
SIDE_BY_SIDE_PX = 1100
# The side panel's width beside the calls: a share of the page, held between
# what Heard's columns need at Standard and what they can use.
SIDE_SHARE = 0.36
SIDE_PX = (520, 720)
# What the call cards' column width is rounded up to; see `_fit_cards`.
CARD_FIT_STEP_PX = 40
# What the page opens at, calls over the side panel, on a narrow window.
OPENING_SHARES = (0.55, 0.45)
# Below this height the page drops its one-line subtitle: at 900 x 600, a page
# of 540 px, it was a row of Heard, and by the second visit nobody is reading
# it. A 1280 x 720 screen leaves about 580 and keeps it.
SHORT_PAGE_PX = 560
TAB_HEARD, TAB_SYSTEM, TAB_MESSAGES = 0, 1, 2

VIEW_STYLE = qss("""
QWidget#trunked { background: @bg; }
QLabel#system { color: @text; font-size: 15px; font-weight: 600; }
QLabel#detailText { color: @text-2; font-size: 12px; }
QLabel#callsLine { color: @text; font-size: 12px; }
QLabel#namesNote { color: @text-3; font-size: 12px; }
/* The talkgroup being held, lit the way a playing call's card is. */
QLineEdit[held="true"] {
    border-color: @accent; background: @accent-soft; color: @text; font-weight: 600;
}
QPlainTextEdit { color: @text-2; }
/* Heard is a side panel: the application's header padding, less a little,
   so six columns fit beside a name still long enough to read. */
QTreeWidget#heard QHeaderView::section { padding: 6px 5px; }
QWidget#callList, QWidget#details { background: @bg; }
""")


def side_panel_px(width: int) -> int:
    """How wide the side panel is beside the calls, on a page `width` across."""
    low, high = SIDE_PX
    return int(max(low, min(high, round(width * SIDE_SHARE))))


class _Item(QTreeWidgetItem):
    """A ledger row that sorts on its measurements rather than its words."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        column = self.treeWidget().sortColumn() if self.treeWidget() else 0
        mine = self.data(column, SORT_ROLE)
        theirs = other.data(column, SORT_ROLE)
        if mine is None or theirs is None:
            return self.text(column) < other.text(column)
        return mine < theirs


def _eyebrow(text: str) -> QLabel:
    """A small capitals heading: Qt's stylesheets cannot capitalise."""
    label = QLabel(text.upper())
    set_role(label, "eyebrow")
    return label


def _heading_row(label: QLabel, button: QWidget | None) -> QWidget:
    """A heading with its question mark, if there is one, beside it."""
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
        installer: Installer | None = None,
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
        # Until when the line beside Heard says how an import went.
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
        # The voice decoder's installer. Handed in by a test, so the page's
        # tests never depend on what this machine has downloaded.
        self.installer = installer if installer is not None else Installer()
        # Which calls to play is the user's choice, held here as well as on
        # the engine, so a button pressed twice between two updates toggles
        # rather than repeating itself. Play calls is remembered between
        # sittings where the decoder is installed (Amendment 27) - and held
        # here only, until Listen: handing it to the engine lifts the launch
        # silence, and remembering a choice is not making it again.
        self._prefs = engine.trunk_follow
        if (
            not self._prefs.enabled
            and self._remembered_play()
            and self.installer.state.installed is not None
        ):
            self._prefs = replace(self._prefs, enabled=True)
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
        # The control channels read before, newest first, and who each was.
        self._recent: tuple[RecentSystem, ...] = recent_from_setting(
            None if settings is None else settings.get("trunk_recent")
        )
        # Whether a session has been asked for in this sitting. Until then
        # the page is its explanation; afterwards the lists stay, stopped or
        # not, because what they hold is what was read.
        self._started = False
        # Whether the lists are showing rather than the explanation. Hold and
        # Record calls wait for them: before a session there is nothing to
        # hold or record, and Play calls and Set up voice are enough to read.
        self._lists = False
        self._side_by_side: bool | None = None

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

        # A title and one line. The paragraph the page used to open with is
        # its empty state now (`_intro`), read once rather than every visit.
        header = QVBoxLayout()
        header.setSpacing(2)
        heading = QLabel("Trunked radio")
        set_role(heading, "title")
        header.addWidget(_heading_row(heading, self._help(topic="trunked")))
        self.subheading = QLabel(SUBTITLE)
        set_role(self.subheading, "subtitle")
        self.subheading.setWordWrap(True)
        header.addWidget(self.subheading)
        outer.addLayout(header)

        outer.addLayout(self._build_system_bar())
        # A line of its own across the page rather than beside the system's
        # name, where a small window left it a few words before the "…".
        self.status = ElidedLabel("")
        self.status.setObjectName("status")
        outer.addWidget(self.status)
        outer.addWidget(self._build_calls_bar())

        # The explanation until the first session; the calls and the side
        # panel after it.
        self.body = QStackedWidget()
        intro_page = QWidget()
        intro_row = QHBoxLayout(intro_page)
        intro_row.setContentsMargins(0, 4, 0, 0)
        # Centred between two stretches rather than by an alignment flag, for
        # the reason Discover found: a box that aligns an item measures its
        # wrapped text at the whole row's width.
        intro_row.addStretch(1)
        self.intro = self._build_intro()
        intro_row.addWidget(self.intro, 0, Qt.AlignmentFlag.AlignTop)
        intro_row.addStretch(1)
        intro_page.installEventFilter(self)
        self._intro_page = intro_page
        # Scrolled rather than squeezed: with systems to read again it is
        # taller than a 900 x 600 window has room for, and a layout out of
        # room draws its buttons over one another.
        intro_area = QScrollArea()
        intro_area.setWidgetResizable(True)
        intro_area.setFrameShape(QFrame.Shape.NoFrame)
        intro_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._paint_viewport(intro_area)
        intro_area.setWidget(intro_page)
        self.body.addWidget(intro_area)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.addWidget(self._build_calls())
        self.split.addWidget(self._build_side())
        self.split.setChildrenCollapsible(False)
        # Once the handle is dragged the side panel is the user's width; until
        # then it follows the window's.
        self._side_dragged = False
        self.split.splitterMoved.connect(self._side_moved)
        self.body.addWidget(self.split)
        outer.addWidget(self.body, 1)

    def _build_system_bar(self) -> QHBoxLayout:
        """Which control channel, the way back to one read before, and who it is."""
        row = QHBoxLayout()
        row.setSpacing(8)
        self.frequency = QDoubleSpinBox()
        self.frequency.setDecimals(5)
        self.frequency.setRange(MIN_CONTROL_HZ / 1e6, MAX_TUNE_HZ / 1e6)
        self.frequency.setSuffix(" MHz")
        # One channel of the finest raster trunked systems use.
        self.frequency.setSingleStep(0.00625)
        self.frequency.setKeyboardTracking(False)
        self.frequency.setMinimumWidth(150)
        self.frequency.setValue(self._remembered_hz() / 1e6)
        self.frequency.setToolTip(hover_text(
            "The control channel of the system to read: the one frequency of a "
            "trunked system that transmits all the time."
        ))
        self.frequency.lineEdit().returnPressed.connect(self._entered)
        panel.guard_wheel(self.frequency)
        row.addWidget(self.frequency)
        # What a control channel is, beside the box that asks for one.
        frequency_help = self._help(topic="control-channel")
        if frequency_help is not None:
            row.addWidget(frequency_help)

        # Every control channel read before, by who it turned out to be. The
        # menu is filled as it opens, so it reads at the level of the moment.
        self.recent_button = QPushButton(f"{glyph('history')}  Recent  {glyph('down')}")
        self.recent_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_button.setToolTip("Read a control channel you have read before.")
        self.recent_menu = QMenu(self.recent_button)
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.recent_button.setMenu(self.recent_menu)
        row.addWidget(self.recent_button)

        self.listen_button = QPushButton("Listen")
        set_role(self.listen_button, "primary")
        self.listen_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.listen_button.clicked.connect(self._listen_clicked)
        row.addWidget(self.listen_button)
        # Go there moves the session to a site that may be too far away to
        # hear, and then the frequency it came from is gone from the box. This
        # is the way back, for as long as there is somewhere to go back to.
        self.back_button = QPushButton("")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self._go_back)
        self.back_button.setVisible(False)
        row.addWidget(self.back_button)
        row.addSpacing(10)

        self.system = ElidedLabel("")
        self.system.setObjectName("system")
        row.addWidget(self.system, 1)
        return row

    def _build_calls_bar(self) -> QFrame:
        """What plays: the voice, recording, the hold and the skips, and one line.

        Buttons on the left and the hold on the right of one row, which
        wraps under them on a window too narrow for both; then the line
        saying what the voice is doing; then, only while there is something
        to undo, what is skipped and what is being recorded.
        """
        bar = QFrame()
        set_role(bar, "panel")
        self.calls_bar = bar
        layout = QVBoxLayout(bar)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)

        holder = QWidget()
        row = FlowLayout(holder, spacing=8, push_last=True)
        self.setup_voice = QPushButton(f"{glyph('download')}  Set up voice...")
        self.setup_voice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setup_voice.setToolTip(hover_text(
            "Fetch the voice decoder this page needs to play calls. It says what "
            "it will download, and asks, before fetching anything."
        ))
        self.setup_voice.clicked.connect(self._setup_clicked)
        row.addWidget(self.setup_voice)
        self.cancel_install = QPushButton("Cancel")
        self.cancel_install.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_install.clicked.connect(lambda: self.installer.cancel())
        row.addWidget(self.cancel_install)
        # A toggle that looks like one - lit when on, its speaker crossed out
        # when off - rather than a second accent button beside Listen, which
        # made "the main thing to press" and "switched on" the same picture.
        self.play_calls = QPushButton()
        self.play_calls.setCheckable(True)
        self.play_calls.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_calls.setToolTip(hover_text(
            "Follow each call that is in the clear and play it. The radio leaves "
            "the control channel for the length of each one, so a call that "
            "starts meanwhile is listed when it comes back."
        ))
        self.play_calls.clicked.connect(self._play_clicked)
        row.addWidget(self.play_calls)
        self.record_button = QPushButton(f"{glyph('record')}  Record calls")
        self.record_button.setCheckable(True)
        self.record_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.record_button.clicked.connect(self._record_clicked)
        row.addWidget(self.record_button)
        self.record_options = self._build_record_options()
        row.addWidget(self.record_options)
        # How the calls are followed and why one may not play, at every level.
        voice_help = self._help(topic="trunked-voice")
        if voice_help is not None:
            row.addWidget(voice_help)
        # The hold in a slot that is always there: the row keeps its last item
        # at the right, and with the hold hidden that was the question mark.
        slot = QWidget()
        slot_layout = QHBoxLayout(slot)
        slot_layout.setContentsMargins(0, 0, 0, 0)
        slot_layout.addWidget(self._build_hold())
        row.addWidget(slot)
        layout.addWidget(holder)

        self.voice_status = QLabel("")
        self.voice_status.setObjectName("callsLine")
        self.voice_status.setWordWrap(True)
        self.voice_status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.voice_status)

        # What is skipped, beside the button that undoes it, and what is being
        # recorded. The button leads its own sentence, so the two stay
        # together however the words wrap.
        self.extra_row = QWidget()
        extra = QHBoxLayout(self.extra_row)
        extra.setContentsMargins(0, 0, 0, 0)
        extra.setSpacing(10)
        self.stop_skipping = QPushButton("Stop skipping")
        self.stop_skipping.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_skipping.setToolTip("Play the talkgroups you skipped again.")
        self.stop_skipping.clicked.connect(self._stop_skipping)
        extra.addWidget(self.stop_skipping)
        self.skipped_label = ElidedLabel("")
        self.skipped_label.setObjectName("callsLine")
        extra.addWidget(self.skipped_label, 1)
        self.record_status = ElidedLabel("")
        self.record_status.setObjectName("status")
        extra.addWidget(self.record_status, 1)
        self.extra_row.setVisible(False)
        layout.addWidget(self.extra_row)
        return bar

    def _build_hold(self) -> QWidget:
        """The hold: typed in by number, and shown lit however it was set.

        For one looked up in a published list of the system. A card's Hold
        puts its number in the field, with Stop holding beside it: the
        buttons on a call's card go with the call, so without this a hold
        would outlive the only thing that could release it.
        """
        self.hold_row = QWidget()
        hold = QHBoxLayout(self.hold_row)
        hold.setContentsMargins(0, 0, 0, 0)
        hold.setSpacing(8)
        self.hold_caption = QLabel("Hold a talkgroup:")
        self.hold_caption.setObjectName("callsLine")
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
        self.hold_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hold_button.setEnabled(False)
        self.hold_button.clicked.connect(self._hold_clicked)
        hold.addWidget(self.hold_button)
        self.hold_row.setVisible(False)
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
        return self.hold_row

    def _build_record_options(self) -> QPushButton:
        """How calls are recorded and where, in a menu beside Record calls.

        The basic half of the listening screen's Recording section, which
        used to be a box heading the system's column: the format, when to
        stop, and the folder. Two things are left out on purpose. How long
        one file may run: a file here is one talkgroup's conversation, over
        long before any cap. And the hang time, which is the follower's own
        reply window, so a reply lands in the file of the call it answers.
        """
        button = QPushButton(glyph("down"))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip("How calls are recorded, and the folder they go in.")
        menu = QMenu(button)
        self.format_menu = menu.addMenu("Save as")
        self.format_group = self._choice_group(
            self.format_menu, repro.FORMAT_CHOICES, "trunk_record_format"
        )
        self.limit_menu = menu.addMenu("Stop after")
        self.limit_group = self._choice_group(
            self.limit_menu, repro.SESSION_LIMIT_CHOICES, "trunk_record_session_minutes"
        )
        menu.addSeparator()
        self.open_folder_action = menu.addAction(
            f"{glyph('folder')}  Open recording folder", self._open_recording_folder
        )
        self.open_folder_action.setToolTip(hover_text(
            "Show the recordings and their notes in a folder window. They are "
            "listed on the Recordings screen too, which can take the silence "
            "between calls out."
        ))
        button.setMenu(menu)
        self._show_record_choices()
        return button

    def _choice_group(self, menu: QMenu, choices, key: str) -> QActionGroup:
        """One of the record menu's lists: one ticked, the remembered one if any."""
        group = QActionGroup(menu)
        group.setExclusive(True)
        for caption, value in choices:
            action = menu.addAction(caption)
            action.setCheckable(True)
            action.setData(value)
            group.addAction(action)
        actions = group.actions()
        chosen = self._remembered_choice(actions, key)
        (chosen or actions[0]).setChecked(True)
        group.triggered.connect(self._record_settings_changed)
        return group

    def _remembered_choice(self, actions, key: str):
        """The action for what was chosen last time, if it is still offered."""
        if self.settings is None:
            return None
        value = self.settings.get(key)
        for action in actions:
            data = action.data()
            if data == value or (
                isinstance(value, str) and value.isdigit() and data == int(value)
            ):
                return action
        return None

    def _show_record_choices(self) -> None:
        """Each list's heading says what is chosen, so the menu answers at a glance."""
        for menu, group, caption in (
            (self.format_menu, self.format_group, "Save as"),
            (self.limit_menu, self.limit_group, "Stop after"),
        ):
            chosen = group.checkedAction()
            menu.setTitle(f"{caption}: {chosen.text()}" if chosen else caption)

    def _build_intro(self) -> QFrame:
        """What the page is for, shown where the calls will be.

        What its heading used to say on every visit, said once before the
        first session: what trunking is, where a control channel is found,
        and that the station goes quiet. And the systems read before, as
        buttons, so a second visit is one press.
        """
        intro = QFrame()
        set_role(intro, "panel")
        layout = QVBoxLayout(intro)
        layout.setContentsMargins(24, 20, 24, 22)
        layout.setSpacing(10)
        title = QLabel(INTRO_TITLE)
        set_role(title, "heading")
        layout.addWidget(title)
        self.intro_body: list[QLabel] = []
        for _ in intro_paragraphs(Level.SIMPLE):
            body = QLabel("")
            set_role(body, "body")
            body.setWordWrap(True)
            layout.addWidget(body)
            self.intro_body.append(body)
        self.intro_recent = QWidget()
        recent = QVBoxLayout(self.intro_recent)
        recent.setContentsMargins(0, 6, 0, 0)
        recent.setSpacing(6)
        recent.addWidget(_eyebrow("Read again"))
        self.intro_recent_layout = recent
        layout.addWidget(self.intro_recent)
        link = label_for("More about trunked radio", topic="trunked")
        if isinstance(link, HelpLabel):
            link.helpRequested.connect(self.helpRequested.emit)
        layout.addWidget(link, 0, Qt.AlignmentFlag.AlignLeft)
        return intro

    def _build_calls(self) -> QWidget:
        """Talking now: a card per call, in as many columns as the room allows."""
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(
            _heading_row(_eyebrow("Talking now"), self._help(topic="talkgroups"))
        )
        self.call_area = QScrollArea()
        self.call_area.setWidgetResizable(True)
        self.call_area.setFrameShape(QFrame.Shape.NoFrame)
        self.call_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._paint_viewport(self.call_area)
        holder = QWidget()
        holder.setObjectName("callList")
        self.call_layout = QVBoxLayout(holder)
        self.call_layout.setContentsMargins(0, 0, 8, 0)
        self.call_layout.setSpacing(6)
        self.empty = QLabel(talking_placeholder(None, False))
        set_role(self.empty, "empty")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.call_layout.addWidget(self.empty)
        self.grid = CardGrid(card_min=CALL_CARD_MIN_PX)
        self.call_layout.addWidget(self.grid)
        self.call_layout.addStretch(1)
        self.call_area.setWidget(holder)
        layout.addWidget(self.call_area, 1)
        return column

    def _build_side(self) -> QTabWidget:
        """Heard at every level; the system's account and its messages above."""
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setMinimumWidth(320)
        self.tabs.addTab(self._build_heard(), "Heard")
        self.tabs.addTab(self._build_system(), "System")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(LOG_LINES)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(9)
        self.log.setFont(mono)
        messages = QWidget()
        messages_layout = QVBoxLayout(messages)
        messages_layout.setContentsMargins(0, 8, 0, 0)
        messages_layout.addWidget(self.log)
        self.tabs.addTab(messages, "Messages")
        self.tabs.setCornerWidget(self._build_names_corner(), Qt.Corner.TopRightCorner)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.setTabToolTip(
            TAB_HEARD, "Every talkgroup heard since Listen was pressed."
        )
        self.tabs.setTabToolTip(
            TAB_SYSTEM,
            hover_text(
                "What the system says about itself: the sites around this one, "
                "the spare control channels and the talkgroups joined together."
            ),
        )
        self.tabs.setTabToolTip(
            TAB_MESSAGES,
            hover_text(
                "Every control message as it arrives, for checking this app's "
                "reading of the system."
            ),
        )
        return self.tabs

    def _build_names_corner(self) -> QWidget:
        """The Names menu and the question mark, in the tab bar beside Heard.

        In the tab bar's corner rather than a row of their own, which cost a
        row of the list on a short window. Shown only while Heard is.
        """
        corner = QWidget()
        row = QHBoxLayout(corner)
        row.setContentsMargins(0, 0, 0, 4)
        row.setSpacing(6)
        # Import and Export are about a whole published list of the system,
        # which is a Standard thing to have gone looking for; naming one
        # talkgroup is at every level, on its card and on its row here.
        self.names_button = QPushButton(f"Names  {glyph('down')}")
        self.names_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.names_button.setToolTip("Read this system's talkgroup names from a list.")
        names_menu = QMenu(self.names_button)
        self.import_names = names_menu.addAction(
            "Import names...", self._import_clicked
        )
        self.export_names = names_menu.addAction(
            "Export names...", self._export_clicked
        )
        self.names_button.setMenu(names_menu)
        row.addWidget(self.names_button)
        help_button = self._help(topic="talkgroups")
        if help_button is not None:
            row.addWidget(help_button)
        self.names_corner = corner
        return corner

    def _build_heard(self) -> QWidget:
        """The ledger, and under it how many of its talkgroups have names."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(6)
        self.heard = QTreeWidget()
        self.heard.setObjectName("heard")
        self.heard.setColumnCount(len(HEARD_COLUMNS))
        self.heard.setHeaderLabels(list(HEARD_COLUMNS))
        for column, tip in enumerate(HEARD_TIPS):
            self.heard.headerItem().setToolTip(column, hover_text(tip))
        self.heard.setAlternatingRowColors(True)
        self.heard.setRootIsDecorated(False)
        self.heard.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        # The name takes what the numbers leave and ends in "…" when that is
        # not enough. A sideways scroll bar on a ledger of six short columns
        # was the fault step 1's pictures found.
        self.heard.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.heard.setTextElideMode(Qt.TextElideMode.ElideRight)
        header = self.heard.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(HEARD_COLUMNS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSortIndicatorShown(True)
        header.setSectionsClickable(True)
        # Most recently heard first, the way Monitor's list leads with what
        # is busy: the ledger is for "who was that a moment ago".
        header.setSortIndicator(LAST_HEARD_COLUMN, Qt.SortOrder.AscendingOrder)
        self.heard.setSortingEnabled(True)
        # Naming in place: a double-click on a row, or the row's own menu,
        # which also holds and skips - the one list of talkgroups that are
        # not talking right now.
        self.heard.itemDoubleClicked.connect(self._heard_double_clicked)
        self.heard.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.heard.customContextMenuRequested.connect(self._heard_menu)
        layout.addWidget(self.heard, 1)
        # Names are kept per system, which is the one thing about them the
        # list cannot show, and how an import went.
        self.names_note = ElidedLabel("")
        self.names_note.setObjectName("namesNote")
        layout.addWidget(self.names_note)
        return page

    def _build_system(self) -> QScrollArea:
        """What the system says about itself, and the voice decoder's upkeep."""
        self.details = QWidget()
        self.details.setObjectName("details")
        details = QVBoxLayout(self.details)
        details.setContentsMargins(0, 10, 8, 0)
        details.setSpacing(6)
        details.addWidget(
            _heading_row(
                _eyebrow("Neighbouring sites"), self._help(topic="trunked-sites")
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
        details.addSpacing(6)
        details.addWidget(
            _heading_row(
                _eyebrow("Standby control channels"),
                self._help(topic="trunked-sites"),
            )
        )
        self.standby = _detail()
        self.standby.setText("None named yet.")
        self.standby.setToolTip(hover_text(
            "Spare frequencies this site can move its control channel to. If the "
            "one being read goes quiet, this page tries these by itself."
        ))
        details.addWidget(self.standby)
        details.addSpacing(6)
        details.addWidget(
            _heading_row(_eyebrow("Patched talkgroups"), self._help(topic="talkgroups"))
        )
        self.patches = _detail()
        self.patches.setText("None at the moment.")
        details.addWidget(self.patches)
        self.plan_heading = _eyebrow("Channel plans")
        details.addSpacing(6)
        details.addWidget(self.plan_heading)
        self.plans = _detail()
        self.plans.setText("None heard yet.")
        details.addWidget(self.plans)

        # The upkeep a person needs once a month rather than once a call:
        # which decoder, whether there is a newer one, and taking it away.
        self.decoder_box = QWidget()
        decoder = QVBoxLayout(self.decoder_box)
        decoder.setContentsMargins(0, 12, 0, 0)
        decoder.setSpacing(6)
        decoder.addWidget(
            _heading_row(_eyebrow("Voice decoder"), self._help(topic="trunked-voice"))
        )
        self.decoder = _detail()
        decoder.addWidget(self.decoder)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.update_voice = QPushButton("Check for update")
        self.update_voice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_voice.setToolTip(hover_text(
            "Ask whether a newer voice decoder has been released."
        ))
        self.update_voice.clicked.connect(self._update_clicked)
        buttons.addWidget(self.update_voice)
        self.remove_voice = QPushButton("Remove")
        self.remove_voice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_voice.clicked.connect(self._remove_clicked)
        buttons.addWidget(self.remove_voice)
        buttons.addStretch(1)
        decoder.addLayout(buttons)
        self.decoder_box.setVisible(False)
        details.addWidget(self.decoder_box)
        details.addStretch(1)

        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        # Everything in the column wraps, so a sideways scroll bar here would
        # only ever scroll a few pixels of margin back and forth.
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(self.details)
        self.detail_area = area
        return area

    @staticmethod
    def _paint_viewport(area: QScrollArea) -> None:
        """The page's background behind a scroll area, by palette.

        Never by stylesheet: one on a viewport drags every label under it
        through the stylesheet style, and each starts painting a frame.
        """
        viewport = area.viewport()
        viewport.setAutoFillBackground(True)
        palette = viewport.palette()
        palette.setColor(viewport.backgroundRole(), QColor(C.BG))
        viewport.setPalette(palette)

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

    def _remembered_play(self) -> bool:
        return bool(self.settings is not None and self.settings.get("trunk_play_calls"))

    # -- layout ------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Resize and watched is self._intro_page:
            # A fixed width, never only a maximum: wrapping text in a centred
            # box with just a maximum never settles its height (Amendment 27).
            room = event.size().width()
            self.intro.setFixedWidth(max(240, min(INTRO_MAX_PX, room)))
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self.subheading.setVisible(self.height() >= SHORT_PAGE_PX)
        self._arrange()

    def _side_moved(self, _pos: int, _index: int) -> None:
        # Only a drag moves the handle: `setSizes` does not report itself.
        if self._side_by_side:
            self._side_dragged = True

    def _tab_changed(self, index: int) -> None:
        self.names_corner.setVisible(index == TAB_HEARD)

    def _arrange(self) -> None:
        """The side panel beside the calls on a wide page, under them on a narrow one.

        Beside them it follows the window's width - a share, held between
        what Heard's columns need and what they can use - until the handle
        is dragged; after that it keeps the user's width and the calls take
        the rest, which is what a splitter's stretch does by itself.
        """
        wide = self.width() >= SIDE_BY_SIDE_PX
        turned = wide != self._side_by_side
        if not turned and (not wide or self._side_dragged):
            return
        self._side_by_side = wide
        if wide:
            if turned:
                self.split.setOrientation(Qt.Orientation.Horizontal)
                self.split.setStretchFactor(0, 1)
                self.split.setStretchFactor(1, 0)
            margins = self.layout().contentsMargins()
            room = max(self.width() - margins.left() - margins.right(), 1)
            side = side_panel_px(self.width())
            self.split.setSizes([room - side, side])
        else:
            self._side_dragged = False
            self.split.setOrientation(Qt.Orientation.Vertical)
            self.split.setStretchFactor(0, 1)
            self.split.setStretchFactor(1, 1)
            # Stated, for the reason the aircraft screen gives: a list with
            # nothing in it yet hints at nothing and would open as a strip.
            self.split.setSizes([int(share * 1000) for share in OPENING_SHARES])

    @property
    def side_by_side(self) -> bool:
        """Whether the side panel is beside the calls rather than under them."""
        return bool(self._side_by_side)

    # -- level -------------------------------------------------------------

    def set_level(self, level: Level) -> None:
        """What the system says about itself is Standard's; its workings, Expert's.

        Simple is who is talking and who has been. The neighbouring sites,
        the standby channels and the patches are for somebody following a
        system around; the channel plans and the raw messages are for
        somebody checking this app's reading of it.
        """
        self.level = level
        standard = level >= Level.STANDARD
        expert = level >= Level.EXPERT
        for column, wanted in enumerate(HEARD_LEVELS):
            self.heard.setColumnHidden(column, level < wanted)
        self.tabs.setTabVisible(TAB_SYSTEM, standard)
        self.tabs.setTabVisible(TAB_MESSAGES, expert)
        if not self.tabs.isTabVisible(self.tabs.currentIndex()):
            self.tabs.setCurrentIndex(TAB_HEARD)
        self.names_button.setVisible(standard)
        self._tab_changed(self.tabs.currentIndex())
        for widget in (self.plan_heading, self.plans):
            widget.setVisible(expert)
        for card in self._cards.values():
            card.set_level(level)
        for label, text in zip(self.intro_body, intro_paragraphs(level), strict=True):
            label.setText(text)
        self._show_recent()
        # Re-rendered now rather than at the next update: the session may be
        # stopped, and a level change that shows nothing until something
        # else happens reads as a broken control.
        self._render(self.engine.trunk_update())

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        # Somebody may have deleted the decoder's folder since last time.
        self.installer.refresh()
        self._timer.start()
        self._render(self.engine.trunk_update())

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

    def playing_name(self) -> str:
        """The talkgroup a call is being played from, by its name; "" if none.

        For the bar along the bottom, which says what the speakers are doing.
        """
        if not self.engine.receiving_trunk:
            return ""
        update = self.engine.trunk_update()
        if update is None or update.following is None:
            return ""
        return talkgroup_name(update.following.talkgroup, self._names())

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
        self._started = True
        # A frequency chosen any other way than Go there is somewhere the user
        # meant to be, and Back would only take them away from it.
        self._came_from = None
        self._show_back()
        self.status.setText("Tuning to the control channel...")
        # Listen is the person's choice, so this is where a Play calls left
        # on last time is handed over - and lifts the launch silence.
        if self.engine.trunk_follow != self._prefs:
            self.engine.set_trunk_follow(self._prefs)
        if self._radio_busy():
            self._pending_hz = int(control_hz)
            self._render(self.engine.trunk_update())
            return
        self._pending_hz = None
        self.engine.start_trunk(control_hz)
        self._render(self.engine.trunk_update())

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
        self.back_button.setText(f"{glyph('back')}  Back to {name}")
        self.back_button.setToolTip(hover_text(
            f"Read {mhz(hz)} again: the control channel you were reading before "
            "Go there."
        ))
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
        self._lists = self._started or receiving or waiting is not None
        self.body.setCurrentIndex(1 if self._lists else 0)
        self.empty.setText(talking_placeholder(update, receiving))
        if update is not None:
            self._key = key_of(update.state)
        self._render_names()
        self._render_voice(update, receiving)
        self._render_recording(receiving)
        if update is None:
            self.system.setText("")
            return
        if receiving:
            self._remember_system(update)
        state = update.state
        self.system.setText(system_title(state, self.level))
        self._show_calls(update, receiving)
        self._show_heard(state)
        if self.level >= Level.STANDARD:
            self._show_details(state, update.listening_hz)
        if self.level >= Level.EXPERT:
            self._show_log(update)

    # -- systems read before -----------------------------------------------

    def _remember_system(self, update: TrunkUpdate) -> None:
        """Put the system being read at the top of Recent, once it has said who it is.

        Under the frequency that was asked for, which is the one somebody
        would type again, even where the session has moved to a standby.
        """
        entry = recent_entry(update.requested_hz, update.state)
        if entry is None or self._recent[:1] == (entry,):
            return
        self._recent = remember(self._recent, entry)
        self._save_recent()

    def _save_recent(self) -> None:
        if self.settings is not None:
            self.settings["trunk_recent"] = recent_to_setting(self._recent)
            self.settings.save()
        self._show_recent()

    def _show_recent(self) -> None:
        """The Recent button, and the explanation's buttons, from the list."""
        self.recent_button.setVisible(bool(self._recent))
        layout = self.intro_recent_layout
        while layout.count() > 1:
            child = layout.takeAt(1).widget()
            if child is not None:
                child.setParent(None)
                child.deleteLater()
        for entry in self._recent[:INTRO_RECENT]:
            button = QPushButton(f"{glyph('history')}  {recent_text(entry, self.level)}")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(hover_text(f"Read {mhz(entry.hz)} again."))
            button.clicked.connect(
                lambda _checked=False, hz=entry.hz: self._choose_recent(hz)
            )
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        self.intro_recent.setVisible(bool(self._recent))

    def _fill_recent_menu(self) -> None:
        menu = self.recent_menu
        menu.clear()
        for entry in self._recent:
            menu.addAction(
                recent_text(entry, self.level),
                lambda hz=entry.hz: self._choose_recent(hz),
            )
        if self._recent:
            menu.addSeparator()
            menu.addAction("Forget these", self._forget_recent)

    def _choose_recent(self, hz: int) -> None:
        self.frequency.setValue(hz / 1e6)
        self._start(int(hz))

    def _forget_recent(self) -> None:
        self._recent = ()
        self._save_recent()

    # -- talking now -------------------------------------------------------

    def _show_calls(self, update: TrunkUpdate, receiving: bool) -> None:
        """Update the cards in place; re-lay them only when the set changes.

        What is drawn is `CallLinger`'s answer: the calls in progress, and
        for a couple of seconds those that have just ended, dimmed. A new
        call joins at the end and the rest stay where the eye left them,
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
        gone = [key for key in self._cards if key not in seen]
        for call, ended in shown:
            card = self._cards.get(call.key)
            if card is None:
                card = CallCard(call, level=self.level, names=names)
                card.holdRequested.connect(self._hold)
                card.skipRequested.connect(self._skip)
                card.nameRequested.connect(self._name_talkgroup)
                card.helpRequested.connect(self.helpRequested.emit)
                self._cards[call.key] = card
            card.set_nameable(self._key is not None)
            card.update_from(call, names=names, ended=ended)
            # An ended call is off the follower's list, so it has no word.
            why = None if ended else update.why_not(call)
            card.set_voice(why, installed, update.outcome, self._prefs)
        order = tuple(call.key for call, _ended in shown)
        self._fit_cards()
        if order != self._order:
            self.grid.set_cards([self._cards[key] for key in order])
        self._order = order
        # Taken out of the grid first, so it never lays out a deleted card.
        for key in gone:
            card = self._cards.pop(key)
            card.setParent(None)
            card.deleteLater()
        self.empty.setVisible(not shown)

    def _fit_cards(self) -> None:
        """Columns no narrower than the widest card can be drawn.

        `CALL_CARD_MIN_PX` is a Standard card; Expert's carries the channel
        and the priority as well, and a grid of 460 px columns ran it off
        the page under the side panel. Rounded up to a step, so a duration
        ticking from 9 s to 10 s does not flip the column count.
        """
        need = max((card.minimumSizeHint().width() for card in self._cards.values()),
                   default=0)
        step = CARD_FIT_STEP_PX
        self.grid.set_card_min(max(CALL_CARD_MIN_PX, -(-need // step) * step))

    def _drop_cards(self) -> None:
        """Take every call off Talking now, the lingering ones included."""
        self.grid.set_cards([])
        for card in self._cards.values():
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
            # before the user's newest press echoes an older object. Not
            # remembered as the user's choice: they did not make it.
            self._prefs = replace(self._prefs, enabled=False)
            self.engine.set_trunk_follow(self._prefs)
        state = self.installer.state
        self._installer_moved(state)
        state = self.installer.state
        installed = state.installed is not None
        busy = state.busy
        self.setup_voice.setVisible(not installed and not busy)
        self.cancel_install.setVisible(state.stage == "installing")
        self.play_calls.setVisible(installed and not busy)
        # Offered wherever Hold on a card is: a hold is about what plays.
        self.hold_row.setVisible(installed and not busy and self._lists)
        if self.play_calls.isChecked() != self._prefs.enabled:
            self.play_calls.setChecked(self._prefs.enabled)
        speaker = glyph("speaker" if self._prefs.enabled else "mute")
        self.play_calls.setText(f"{speaker}  Play calls")
        # A running decoder holds its own files open, and Windows will not
        # delete a program that is running.
        self.remove_voice.setEnabled(not receiving)
        self.remove_voice.setToolTip(hover_text(
            "Stop reading the control channel first: the voice decoder cannot be "
            "removed while it is running."
            if receiving
            else "Delete the voice decoder from this computer."
        ))
        if self._prefs.held != self._shown_held:
            self._shown_held = self._prefs.held
            if self._prefs.held is not None:
                self.hold_entry.setText(str(self._prefs.held))
        self._show_hold_entry()
        skipped = skipped_text(self._prefs, self._names())
        self.skipped_label.setText(skipped)
        shown_skips = installed and bool(skipped)
        self.stop_skipping.setVisible(shown_skips)
        self.skipped_label.setVisible(shown_skips)
        self.decoder.setText(
            decoder_text(state, update.voice if update else None, self.level)
        )
        self.decoder_box.setVisible(
            self.level >= Level.STANDARD and installed and not busy
        )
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
        self._show_extra_row()

    def _show_extra_row(self) -> None:
        self.extra_row.setVisible(
            not self.skipped_label.isHidden() or not self.record_status.isHidden()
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
        self.hold_button.setToolTip(hover_text(
            "Play every talkgroup again, not only the held one."
            if state.stops
            else "Play only this talkgroup, whenever it talks, and switch Play "
            "calls on if it is off."
        ))
        self.hold_entry.setToolTip(hover_text(
            held_text(self._prefs, self._names())
            if state.lit
            else "A talkgroup's number, to play its calls and nobody else's. "
            "Public listings of local radio systems give each talkgroup's number "
            "- on RadioReference it is the DEC column."
        ))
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
        """Hold a talkgroup by the number typed in."""
        talkgroup = typed_talkgroup(self.hold_entry.text())
        if talkgroup is not None:
            self._hold_number(talkgroup)

    def _hold_number(self, talkgroup: int) -> None:
        """Hold a talkgroup that may not be talking, and play calls if they were off.

        The number usually comes from a published list of the system, or
        from Heard, for a talkgroup that is not talking right now. So it
        switches Play calls on: a hold is a choice about what plays, and
        with nothing playing it would be a button that did nothing. It
        never lets a hold go, so pressing Return twice is still holding -
        the button lets go only when it says Stop holding.
        """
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
        if prefs.enabled != self._prefs.enabled and self.settings is not None:
            # Remembered for the next sitting, whichever button changed it.
            self.settings["trunk_play_calls"] = bool(prefs.enabled)
            self.settings.save()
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
        if update is not None:
            self._show_heard(update.state)

    # -- recording calls ---------------------------------------------------

    def _render_recording(self, receiving: bool) -> None:
        """The button and the line, from what the recorder is doing.

        Driven from the engine rather than from the last click, as the
        listening screen's recorder is: it stops itself at its limit, on a
        full disk, and when the session ends, and a button left pressed
        after that would be claiming a recording that is not happening.
        Standard's, like the listening screen's Recording section, and only
        beside a decoder that can play what it would record.
        """
        status = self.engine.trunk_recording
        state = self.installer.state
        installed = state.installed is not None
        offered = (
            self.level >= Level.STANDARD and installed and not state.busy and self._lists
        )
        self.record_button.setVisible(offered)
        self.record_options.setVisible(offered)
        settled = time.monotonic() >= self._record_asked_until
        if settled and self.record_button.isChecked() != status.enabled:
            self.record_button.setChecked(status.enabled)
        blocked = record_blocked(installed, receiving)
        # A running recording can always be stopped.
        self.record_button.setEnabled(status.enabled or not blocked)
        self.record_button.setToolTip(hover_text(
            blocked
            if blocked and not status.enabled
            else "Save each call as it plays, one file per talkgroup's "
            "conversation, with notes beside it saying which talkgroup and radio, "
            "and when. Turns Play calls on if it is off. It stops when pressed "
            "again, at Stop, or on leaving this screen."
        ))
        # Said only while there is something to say: what is being written,
        # or why it stopped. What the button does is its tooltip.
        line = ""
        if status.enabled or status.message:
            line = recording_text(status, receiving, installed, self._prefs)
        self.record_status.setText(line.replace("\n", "   "))
        self.record_status.setVisible(bool(line))
        self._show_extra_row()

    def _record_settings(self) -> repro.ReproSettings:
        """What the menu says, as the recorder's settings."""
        file_format = self.format_group.checkedAction().data()
        minutes = self.limit_group.checkedAction().data()
        return repro.ReproSettings(
            file_format=str(file_format),
            hang_s=CONVERSATION_S,
            max_session_s=float(minutes) * 60.0,
        )

    def _record_settings_changed(self, *_: object) -> None:
        self._show_record_choices()
        if self.settings is not None:
            self.settings.update(
                trunk_record_format=self.format_group.checkedAction().data(),
                trunk_record_session_minutes=self.limit_group.checkedAction().data(),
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
        """The names menu, the count, and the engine's copy."""
        known = self._key is not None
        count = self.talkgroups.count(self._key)
        if time.monotonic() > self._names_note_until:
            self.names_note.setText(names_text(self._key, count))
        self.import_names.setEnabled(known)
        self.export_names.setEnabled(known and count > 0)
        self.names_button.setToolTip(hover_text(
            "Read this system's talkgroup names from a list - a RadioReference "
            "talkgroup download, a trunk-recorder file, or a spreadsheet of "
            "numbers and names saved as CSV - or save yours as one."
            if known
            else "Waiting for the system to say who it is: names are kept for "
            "each system, because the same number is a different talkgroup on "
            "the next one."
        ))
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
        if self._prefs.held == talkgroup:
            lines.append("Held: only its calls are played.")
        elif talkgroup in self._prefs.skipped:
            lines.append("Skipped: its calls are not played.")
        if self._key is not None:
            lines.append("Double-click to give it a name; right-click for more.")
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
        """The pencil on a card, or a row of Heard: ask, keep, and show it at once."""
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

    def heard_actions(self, talkgroup: int) -> list[tuple[str, object]]:
        """What a Heard row's menu offers, in order: (words, what it does).

        Hold and Skip once there is a decoder to play with, as on a card -
        Heard is the one list of talkgroups that are not talking right now,
        so this is where one is held before it talks. Then the name.
        """
        actions: list[tuple[str, object]] = []
        name = talkgroup_name(talkgroup, self._names())
        if self.installer.state.installed is not None:
            if self._prefs.held == talkgroup:
                actions.append((f"Stop holding {name}", self._stop_holding))
            else:
                actions.append(
                    (
                        f"Hold {name}: play only its calls",
                        lambda: self._hold_number(talkgroup),
                    )
                )
            if talkgroup in self._prefs.skipped:
                actions.append((f"Play {name} again", lambda: self._skip(talkgroup)))
            else:
                actions.append(
                    (
                        f"Skip {name}: never play its calls",
                        lambda: self._skip(talkgroup),
                    )
                )
        if self._key is not None:
            actions.append(
                (f"Name {name}...", lambda: self._name_talkgroup(talkgroup))
            )
            if self.talkgroups.get(self._key, talkgroup) is not None:
                actions.append(
                    (
                        f"Forget the name, show Talkgroup {talkgroup}",
                        lambda: self._forget_name(talkgroup),
                    )
                )
        return actions

    def _heard_menu(self, position) -> None:
        """A row's own menu: hold or skip it, name it, or give it its number back."""
        talkgroup = self._heard_talkgroup(self.heard.itemAt(position))
        if talkgroup is None:
            return
        actions = self.heard_actions(talkgroup)
        if not actions:
            return
        menu = QMenu(self)
        for text, act in actions:
            menu.addAction(text, act)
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
            item.setToolTip(0, hover_text(tip))
        bold = item.font(0)
        if bold.bold() != group.in_call:
            bold.setBold(group.in_call)
            for column in range(len(HEARD_COLUMNS)):
                item.setFont(column, bold)
        # A held talkgroup's name in the accent, a skipped one's dimmed: the
        # row says what its menu would undo.
        if self._prefs.held == group.talkgroup:
            mark = "held"
        elif group.talkgroup in self._prefs.skipped:
            mark = "skipped"
        else:
            mark = ""
        if item.data(0, MARK_ROLE) != mark:
            item.setData(0, MARK_ROLE, mark)
            colour = {"held": C.ACCENT_TEXT, "skipped": C.TEXT_3}.get(mark, C.TEXT)
            item.setForeground(0, QColor(colour))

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
        self._clear_sites()
        for row, site in enumerate(state.neighbours):
            self._add_site(row, site, state)
        self.no_sites.setVisible(not state.neighbours)

    def _clear_sites(self) -> None:
        while self.sites_layout.count():
            child = self.sites_layout.takeAt(0).widget()
            if child is not None:
                child.setParent(None)
                child.deleteLater()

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
            button.setToolTip(hover_text(
                "Read this site's control channel instead. It carries the calls "
                "of the radios in its own area, and one nearer to you may come "
                "in better. Back, beside Stop, returns here."
            ))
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
        self._clear_sites()
        self.no_sites.setVisible(True)
        self.standby.setText("None named yet.")
        self.patches.setText("None at the moment.")
        self.plans.setText("None heard yet.")
        self.log.clear()
        self._logged_until = -1.0
        self.system.setText("")


__all__ = [
    "DEFAULT_CONTROL_HZ",
    "SIDE_BY_SIDE_PX",
    "SIDE_PX",
    "TrunkView",
    "side_panel_px",
]
