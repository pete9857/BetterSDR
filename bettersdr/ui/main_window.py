"""Application shell: the window, the level selector, and startup diagnosis.

The startup path matters more than it looks. If the dongle is missing or still
bound to the Windows TV driver, the honest thing is a screen that says what to
do about it in plain English - not a stack trace and not an empty spectrum
that leaves the user wondering whether the radio is simply quiet.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import doctor, native
from ..core.bookmarks import Bookmark, BookmarkStore
from ..core.engine import Engine
from ..core.history import History
from ..core.settings import Settings
from ..core.talkgroups import TalkgroupBook
from ..scan import bandplan
from ..scan.classifier import Signal
from . import theme
from .aircraft_view import AircraftView
from .bookmarks_view import BookmarksView
from .discover_view import DiscoverView
from .learn_view import LearnView
from .levels import Level
from .listen_view import ListenView
from .recordings import RecordingsView
from .shell import NavRail, NowPlayingBar, describe, sound_state
from .theme import set_role
from .trunk_view import TrunkView
from .widgets.icons import glyph
from .widgets.stationpanel import station_info

PROBLEM_STYLE = theme.qss("""
QFrame#problem {
    background: @surface; border: 1px solid @line; border-radius: 14px;
}
QLabel#problemIcon { color: @warn; font-size: 30px; }
QLabel#problemTitle { color: @text; font-size: 20px; font-weight: 600; }
QLabel#problemBody { color: @text-2; font-size: 13px; }
""")


class ProblemView(QWidget):
    """Shown instead of the radio when the dongle is not usable yet.

    The text comes straight from `core/doctor.py`, which has no UI imports so
    that the CLI and this screen can never drift apart in what they tell the
    user. Under it, the one page that needs no radio: somebody stuck on a
    driver for their first ten minutes is not the worst reader for what an
    antenna is, and the rail's other pages are all waiting on the dongle.
    """

    learnRequested = QtSignal()

    def __init__(self, title: str, body: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet(PROBLEM_STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(48, 48, 48, 48)
        outer.addStretch(1)

        card = QFrame()
        card.setObjectName("problem")
        # A width, not a maximum: wrapped labels are only given the height
        # their text needs once the width they wrap at is settled, and a
        # card centred at its size hint never settles it - the title came
        # out cut in half and the second step missing.
        card.setFixedWidth(600)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(32, 28, 32, 30)
        layout.setSpacing(12)

        icon = QLabel(glyph("warning"))
        icon.setObjectName("problemIcon")
        heading = QLabel(title)
        heading.setObjectName("problemTitle")
        heading.setWordWrap(True)
        detail = QLabel(body)
        detail.setObjectName("problemBody")
        detail.setWordWrap(True)
        detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        layout.addWidget(icon)
        layout.addWidget(heading)
        layout.addWidget(detail)
        outer.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        self._card = card
        self.learn_link = QPushButton(
            "While you sort this out, Learn explains the radio - it needs no dongle"
        )
        set_role(self.learn_link, "link")
        self.learn_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.learn_link.clicked.connect(self.learnRequested.emit)
        outer.addSpacing(12)
        outer.addWidget(self.learn_link, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(2)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        """The card as tall as its words at the width they wrap at.

        A box layout gives an aligned item its size hint, and a wrapped
        label's hint is its height at a width Qt guesses - not at the card's
        600 px - so a two-line title was cut in half and the third step
        lost even with the width fixed. Measured inside the card's border,
        which is what the labels get: at the outside width the words were
        measured 2 px wider than they wrap at, and a line could still go.
        """
        super().resizeEvent(event)
        card = self._card
        inside = card.contentsRect()
        border = card.height() - inside.height()
        card.setMinimumHeight(card.layout().heightForWidth(inside.width()) + border)


class MainWindow(QMainWindow):
    """The whole app."""

    # The nav bar, in order, and the index of each page. Named rather than
    # numbered at the call sites: adding Learn made a literal `1` meaning the
    # listening screen the sort of thing that is right until it silently is
    # not.
    PAGES = (
        "Discover",
        "Listen",
        "Bookmarks",
        "Aircraft",
        "Trunked",
        "Recordings",
        "Learn",
    )
    DISCOVER, LISTEN, BOOKMARKS, AIRCRAFT, TRUNKED, RECORDINGS, LEARN = range(
        len(PAGES)
    )
    # The rail's glyph for each page, in the same order. Bookmarks wears the
    # star the listening screen saves with (Amendment 28).
    ICONS = ("search", "headphones", "star", "plane", "tower", "record", "book")

    def __init__(
        self,
        engine: Engine | None = None,
        level: Level = Level.STANDARD,
        settings: Settings | None = None,
        bookmarks: BookmarkStore | None = None,
        history: History | None = None,
        talkgroups: TalkgroupBook | None = None,
    ) -> None:
        super().__init__()
        # Here as well as in `app.main`, so a window built by a test or a
        # script has the same look as the one a user opens.
        theme.apply()
        self.setWindowTitle("BetterSDR")
        self.resize(1240, 800)
        # Below this the listening screen stops being usable rather than
        # merely cramped: the readout and the buttons either side of it run
        # into each other, and the control column loses the room its widest
        # row was measured to need. Qt will not go under a layout's own
        # minimum anyway - this states the intent, and stops a dragged edge
        # producing a screen nobody could take a sensible screenshot of.
        self.setMinimumSize(900, 600)
        self.engine = engine
        self.settings = settings
        # One store shared by both screens, so a frequency saved from a scan
        # result and one saved while listening land in the same list and the
        # star on either screen agrees with the other.
        self.bookmarks = bookmarks if bookmarks is not None else BookmarkStore.open()
        # One history, for the same reason there is one bookmark store: it
        # is written wherever the radio is tuned and read back by the
        # Recently played section, and two copies would have that section
        # offering a station the radio left minutes ago.
        self.history = history if history is not None else History.open()
        # The user's names for trunked talkgroups, which the Trunked screen
        # edits and saves as they change.
        self.talkgroups = (
            talkgroups if talkgroups is not None else TalkgroupBook.open()
        )
        self.view: ListenView | None = None
        self.discover: DiscoverView | None = None
        self.bookmarks_view: BookmarksView | None = None
        self.aircraft: AircraftView | None = None
        self.trunked: TrunkView | None = None
        self.recordings: RecordingsView | None = None
        self.learn = LearnView(level=level)
        self._stack: QStackedWidget | None = None
        # Which page a reader on an article should be returned to.
        # Recorded when they leave for the Learn screen, because Back
        # means the control they were looking at, and by then the
        # stack no longer knows which that was.
        self._before_learn = self.DISCOVER
        self.level = level

        root = QWidget()
        root.setObjectName("root")
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.rail = NavRail(tuple(zip(self.ICONS, self.PAGES, strict=True)), level)
        self.rail.pageClicked.connect(self._nav_clicked)
        self.rail.levelChosen.connect(self._level_changed)
        outer.addWidget(self.rail)
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        outer.addWidget(column, 1)
        self.bar = NowPlayingBar()

        if engine is None:
            # The problem stands where Discover would, as the landing screen,
            # and Learn keeps its place: it is the one page with nothing on
            # it that needs the radio. The rail's other pages wait for the
            # dongle, and Discover's button comes back to the problem.
            headline, steps = self._explain_failure()
            self.problem = ProblemView(headline, steps)
            self.problem.learnRequested.connect(
                lambda: self._nav_clicked(self.LEARN)
            )
            self._stack = QStackedWidget()
            self._stack.addWidget(self.problem)
            for _ in range(self.LEARN - 1):
                self._stack.addWidget(QWidget())
            self._stack.addWidget(self.learn)
            layout.addWidget(self._stack, 1)
            self.rail.set_enabled_pages(False, keep=(self.DISCOVER, self.LEARN))
            self.learn.set_pages(())
            self.bar.hide()
        else:
            # Discover is the landing screen at every level. Opening on a
            # spectrum is what every other SDR application does, and being
            # shown a list of what is actually out there is the entire
            # argument this one is making.
            self.discover = DiscoverView(
                engine,
                level=level,
                bookmarks=self.bookmarks,
                settings=settings,
                history=self.history,
            )
            self.view = ListenView(
                engine,
                level=level,
                settings=settings,
                bookmarks=self.bookmarks,
                history=self.history,
            )
            self.bookmarks_view = BookmarksView(self.bookmarks, level=level)
            self.aircraft = AircraftView(engine, level=level)
            self.trunked = TrunkView(
                engine, level=level, settings=settings, talkgroups=self.talkgroups
            )
            self.recordings = RecordingsView(engine.recording_dir, level=level)
            self.discover.listenRequested.connect(self._listen_to)
            # The Recording section of the control column offers the way to
            # the Recordings screen beside the folder the recordings land
            # in; the listening screen asks and does not know where it goes.
            self.view.recordingsRequested.connect(
                lambda: self._show_page(self.RECORDINGS)
            )
            # A pinned frequency on Discover, or a card on the Bookmarks page,
            # goes the same way a found signal's card does: to the listening
            # screen, with what it was saved with.
            self.discover.tuneRequested.connect(self._listen_to_bookmark)
            self.bookmarks_view.listenRequested.connect(self._listen_to_bookmark)
            self.discover.bookmarksRequested.connect(
                lambda: self._show_page(self.BOOKMARKS)
            )
            # Monitor on the Bookmarks page is Discover's monitor, held to the
            # saved channels; neither page knows the other, and this is the
            # crossing.
            self.bookmarks_view.monitorRequested.connect(self._watch_bookmarks)
            # A control channel's card goes to the Trunked screen instead,
            # because what the listening screen would make of it is a buzz.
            self.discover.trunkRequested.connect(self._open_system)
            # And so does the listening screen's word that the channel it is
            # on is one, which is the same request from somewhere else.
            self.view.trunkRequested.connect(self._open_system)
            # The step buttons either side of the frequency readout walk the
            # Discover list, so the listening screen is told what that list
            # currently is rather than reaching across to ask. Primed here as
            # well as connected: a scan whose results are already on screen
            # when the user switches level, or reopens the window, has emitted
            # its last change long before this.
            self.discover.resultsChanged.connect(self.view.set_results)
            self.view.set_results(self.discover.listed)
            # Both screens with named controls on them offer the same
            # way in, and neither knows where it goes. This is the whole
            # crossing: a control's own name is the route to what it means.
            self.discover.helpRequested.connect(self._explain)
            self.view.helpRequested.connect(self._explain)
            self.recordings.helpRequested.connect(self._explain)
            self.bookmarks_view.helpRequested.connect(self._explain)
            self.trunked.helpRequested.connect(self._explain)
            self.aircraft.helpRequested.connect(self._explain)
            self.learn.backRequested.connect(self._leave_learn)
            # An article's Go to, for the page its control is on. Every page
            # but Learn itself is there to go to.
            self.learn.pageRequested.connect(self._go_to_page)
            self.learn.set_pages(self.PAGES[: self.LEARN])
            self._stack = QStackedWidget()
            self._stack.addWidget(self.discover)
            self._stack.addWidget(self.view)
            self._stack.addWidget(self.bookmarks_view)
            self._stack.addWidget(self.aircraft)
            self._stack.addWidget(self.trunked)
            self._stack.addWidget(self.recordings)
            self._stack.addWidget(self.learn)
            layout.addWidget(self._stack, 1)
            self._bind_bar(self.view)

        layout.addWidget(self.bar)
        self.setCentralWidget(root)
        self._held = False
        # The bar reports state the views change behind its back - a station
        # naming itself, the window narrowing to 240 kS/s the moment anyone
        # tunes to the AM band, another page borrowing the radio - so it is
        # polled rather than pushed. Four times a second: quick enough that
        # a press of the speaker button is answered at once, and every label
        # in it is only set when what it says has changed.
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._refresh_bar)
        self._status_timer.start(250)
        self._refresh_bar()

    @staticmethod
    def _explain_failure() -> tuple[str, str]:
        """Why the radio would not start, in the user's terms.

        The doctor covers the driver-shaped problems. It cannot see the other
        common one - another program already holding the dongle - and telling
        someone their dongle is "ready to use" on a screen that exists because
        it was not would be worse than saying nothing.
        """
        # Asked before the doctor, because the doctor diagnoses how the
        # dongle is bound to Windows - which is the wrong answer entirely
        # when the driver itself was never loaded.
        try:
            native.load()
        except native.DriverNotFoundError as exc:
            return "BetterSDR could not load the radio driver", str(exc)

        diagnosis = doctor.diagnose()
        if not diagnosis.ok:
            steps = "\n".join(
                f"{n}.  {step}" for n, step in enumerate(diagnosis.remedy, 1)
            )
            return diagnosis.headline, steps
        return (
            "The dongle is set up correctly, but could not be started",
            "1.  Another program is probably using it. Close any other radio "
            "software and try again.\n"
            "2.  If nothing else is running, unplug the dongle, plug it back "
            "in, and restart BetterSDR.",
        )

    def _bind_bar(self, view: ListenView) -> None:
        """The bar's volume and speaker button, as the listening screen's own.

        That screen's slider and Mute box stay the one record of both -
        they are what is remembered between sittings, and what the
        Recordings screen holds - so the bar copies them in both directions
        rather than keeping a value of its own. Qt does not report a value
        set to what it already is, so neither direction can echo forever.
        """
        self.bar.volume.setValue(view.volume.value())
        self.bar.volume.valueChanged.connect(view.volume.setValue)
        view.volume.valueChanged.connect(self.bar.volume.setValue)
        view.mute.toggled.connect(lambda _on: self._refresh_bar())
        self.bar.soundPressed.connect(self._sound_pressed)
        self.bar.listenRequested.connect(lambda: self._show_page(self.LISTEN))

    def _sound_pressed(self, action: str) -> None:
        if self.engine is None or self.view is None:
            return
        if action == "start":
            # The same lift the listening screen gives on arrival, and only
            # ever by a press: the bar is on Discover at launch, and the
            # app still opens silent.
            self.engine.start_audio()
            self.view.mute.setChecked(False)
        elif action == "mute":
            self.view.mute.setChecked(True)
        elif action == "unmute":
            self.view.mute.setChecked(False)
        self._refresh_bar()

    def _level_changed(self, value: int) -> None:
        level = Level(value)
        self.level = level
        self.rail.set_level(level)
        for page in self._pages:
            if page is not None:
                page.set_level(level)
        if self.settings is not None:
            # Remembered immediately rather than at close: somebody who has
            # reached Expert should not be met by Simple tomorrow morning, and
            # a crash is exactly the session where that would happen.
            self.settings["level"] = level.name.lower()
            self.settings.save()

    def _show_page(self, index: int) -> None:
        """Switch views, and stop the ones leaving so they cost nothing.

        Every page polls the engine on a timer. A hidden page that kept
        polling would repaint widgets nobody can see and, worse, keep asking a
        scan for progress after the user has walked away from it.

        Stopping comes first, and that is not tidiness. A page can have the
        radio on loan - the aircraft screen parks it at 1090 MHz, the trunked
        screen beside a control channel - and the page arriving reads the
        radio's state to set itself up. Started first,
        the listening screen took the band plan's aircraft entry and applied
        it to the FM station underneath.
        """
        if self._stack is None:
            return
        pages = self._pages
        for position, page in enumerate(pages):
            if page is not None and position != index:
                page.stop()
        arriving = pages[index] if 0 <= index < len(pages) else None
        if index == self.LISTEN and self.engine is not None:
            # Where the speakers start. Everything before this - the landing
            # screen, an article, the aircraft map - is somebody looking
            # around, and the frequency the app opened on was chosen by the
            # settings file rather than by them. Audio carries on afterwards
            # wherever they go; this is about the launch, not about the page.
            self.engine.start_audio()
        if self.view is not None:
            # The Recordings screen plays recordings, and the air playing
            # under one is two things at once. Muted through the listening
            # screen's own Mute box, so that screen goes on saying what the
            # speakers are doing, and this is the crossing: neither view
            # knows the other exists.
            self.view.hold_mute(index == self.RECORDINGS)
            self._held = index == self.RECORDINGS
        if arriving is not None:
            arriving.start()
        self._stack.setCurrentIndex(index)
        self.rail.select(index)
        self._refresh_bar()

    @property
    def _pages(self) -> tuple:
        """Every page, in nav order. `None` where the radio never started."""
        return (
            self.discover,
            self.view,
            self.bookmarks_view,
            self.aircraft,
            self.trunked,
            self.recordings,
            self.learn,
        )

    def _nav_clicked(self, index: int) -> None:
        """A nav button, as opposed to the app switching pages on its own.

        Pressing Learn always arrives at the home page, even from an article
        that is already open. Somebody who reaches for the tab has a browsing
        question rather than the one specific question that brought them here
        from a control - and an article left over from twenty minutes ago is a
        Learn tab that appears to contain one entry.
        """
        if index == self.LEARN:
            self.learn.show_home()
        self._show_page(index)

    def _explain(self, topic: str) -> None:
        """Somebody clicked the name of a control.

        The page they were on is remembered first, because Back has to return
        them to the control they were looking at. Anything else makes the
        explanation a detour that costs them their place, which is exactly the
        thing that stops people ever clicking the second one.
        """
        if self._stack is None:
            return
        self._before_learn = self._stack.currentIndex()
        # Only on the way to a real article. A topic with no article behind it
        # is a mistake caught by the tests, and the right thing to do with it
        # at runtime is nothing at all - not to take the reader off the screen
        # they were using and strand them on a glossary they did not ask for.
        came_from = self.PAGES[self._before_learn]
        if self.learn.show_topic(topic, from_app=True, came_from=came_from):
            self._show_page(self.LEARN)

    def _go_to_page(self, name: str) -> None:
        """An article's Go to: the page its control is on."""
        if name in self.PAGES:
            self._show_page(self.PAGES.index(name))

    def _leave_learn(self) -> None:
        """Back, from an article that was opened from a control."""
        target = self._before_learn
        self._show_page(target if target != self.LEARN else self.DISCOVER)

    def _listen_to(self, signal: Signal) -> None:
        """Somebody pressed Listen on a card."""
        if self.view is None:
            return
        if self.engine is not None and self.engine.scanning:
            self.engine.stop_scan()
        # Switch first, then apply: showing the page calls the view's start(),
        # and applying the signal before that would have the view's own
        # start-up overwrite the mode the classifier chose.
        self._show_page(self.LISTEN)
        self.view.show_signal(signal)

    def _listen_to_bookmark(self, entry: Bookmark) -> None:
        """Somebody clicked a saved frequency: pinned on Discover, or on the
        Bookmarks page."""
        if self.view is None:
            return
        if self.engine is not None and self.engine.scanning:
            self.engine.stop_scan()
        # Same order as `_listen_to`, and for the same reason: the view's own
        # start-up would otherwise overwrite the mode the bookmark was saved
        # with.
        self._show_page(self.LISTEN)
        self.view.tune_to(
            entry.frequency_hz,
            entry.mode,
            entry.bandwidth_hz,
            hd_program=entry.hd_program,
        )

    def _watch_bookmarks(self, entries, phrase: str) -> None:
        """Monitor on the Bookmarks page: Discover's monitor, on those channels.

        Discover is shown first, because leaving a page stops what it runs
        and the watch lives there, with its Hold and Skip.
        """
        if self.discover is None:
            return
        self._show_page(self.DISCOVER)
        self.discover.watch_bookmarks(entries, phrase)

    def _open_system(self, control_hz: float) -> None:
        """Somebody pressed Open system on a control channel's card.

        Or Open on the Trunked screen, on the listening screen, under a
        control channel it recognised; nothing borrows the radio there, so
        the session starts at once.

        The sweep is stopped as it is for Listen, and leaving Discover stops
        a monitor session. Both stop on the DSP thread a moment later, and a
        trunked session cannot start until they have - the Trunked screen
        waits for that itself rather than being refused.
        """
        if self.trunked is None:
            return
        if self.engine is not None and self.engine.scanning:
            self.engine.stop_scan()
        self._show_page(self.TRUNKED)
        self.trunked.open_system(control_hz)

    def _refresh_bar(self) -> None:
        """What the radio is doing, and how loud, along the bottom."""
        engine = self.engine
        if engine is None or self.view is None:
            return
        band = bandplan.find(engine.center_hz)
        station = programme = ""
        frame = engine.latest()
        if frame is not None and not (engine.receiving_adsb or engine.receiving_trunk):
            info = station_info(frame.rds, frame.hd, self.level)
            station = info.name
            programme = info.text
        self.bar.show_now(
            describe(
                center_hz=engine.center_hz,
                band_name=band.name if band is not None else "",
                band_icon=band.icon if band is not None else "",
                station=station,
                programme=programme,
                scanning=engine.scanning and not engine.monitoring,
                monitoring=engine.monitoring,
                receiving_adsb=engine.receiving_adsb,
                receiving_trunk=engine.receiving_trunk,
                # The page knows the talkgroups' names; the bar only says them.
                trunk_call=(
                    self.trunked.playing_name() if self.trunked is not None else ""
                ),
            )
        )
        self.bar.show_sound(
            sound_state(
                silent=engine.silent, muted=self.view.mute.isChecked(), held=self._held
            )
        )

        recording = engine.recording
        repro = engine.repro
        calls = engine.trunk_recording
        if repro.recording:
            self.bar.recording.say(
                f"{glyph('dot')}  Recording {_clock(repro.clip_seconds)}",
                repro.clip_path or "",
            )
        elif calls.recording:
            self.bar.recording.say(
                f"{glyph('dot')}  Recording calls", calls.clip_path or ""
            )
        elif recording.active:
            self.bar.recording.say(
                f"{glyph('dot')}  Recording IQ {_clock(recording.iq_seconds)}",
                recording.iq_path or "",
            )
        else:
            self.bar.recording.say("")

        gain = engine.gain
        overloaded = gain is not None and gain.overloaded
        self.bar.overload.say(
            f"{glyph('warning')}  Overloaded" if overloaded else "",
            "The signal is too strong for the radio's input. A shorter aerial, "
            "or less gain, will make it cleaner.",
        )
        tech = ""
        if self.level is Level.EXPERT:
            rate = engine.sample_rate
            parts = [
                f"{rate / 1e6:.1f} MS/s"
                if rate >= 1_000_000
                else f"{rate / 1e3:.0f} kS/s"
            ]
            if gain is not None:
                parts.append(f"gain {gain.gain_db:.1f} dB")
            tech = "  ·  ".join(parts)
        if tech != self.bar.tech.text():
            self.bar.tech.setText(tech)
        self.bar.tech.setVisible(bool(tech))

    # -- lifecycle ---------------------------------------------------------

    def showEvent(self, event) -> None:
        if self._stack is not None:
            self._show_page(self._stack.currentIndex())
        super().showEvent(event)

    def closeEvent(self, event) -> None:
        for page in self._pages:
            if page is not None:
                page.stop()
        if self.view is not None:
            self.view.remember()
        self.bookmarks.save()
        # `leave` before `save`: the visit in progress is worth counting, and
        # the whole point of the recent list is to have last night's station
        # on the landing screen tomorrow morning.
        self.history.leave()
        self.history.save()
        if self.engine is not None:
            # Stops the radio *and* closes any recording with a valid header.
            self.engine.stop()
        super().closeEvent(event)


def _clock(seconds: float) -> str:
    seconds = int(max(0.0, seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


__all__ = ["MainWindow", "ProblemView"]
