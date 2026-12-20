"""The listening screen: frequency, meter, spectrum, waterfall and controls.

This is a *view* onto `core.engine.Engine`. It owns no threads and touches no
device. A 30 Hz timer reads the newest frame out of the engine's mailbox and
paints it; if a frame is missed it is simply never drawn, which is the correct
behaviour for a display and the reason the mailbox is a single slot rather
than a queue.

Controls are registered with the minimum level at which they appear, so
promoting one from Standard to Simple is a one-word change. Phase 3 takes the
column from eight controls to about forty, which is why they now live in
`widgets/panel.py` under headings that hide themselves when everything under
them belongs to a higher level - a screen of empty headings reads as an app
that has broken rather than one being quiet.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence

import numpy as np
from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from ..audio import output, repro
from ..core.bookmarks import Bookmark, BookmarkStore, format_hz, hd_label
from ..core.calibrate import calibrate
from ..core.device import DEFAULT_SAMPLE_RATE
from ..core.engine import DisplayFrame, Engine
from ..core.frontend import SUPPORTED_SAMPLE_RATES, GainChoice
from ..core.history import History, Visit
from ..core.settings import Settings
from ..decode import hdradio
from ..decode.hdradio import HdProgram, HdState
from ..decode.rds import RdsState
from ..dsp import demod
from ..dsp.features import detect_hd_radio
from ..dsp.psd import WINDOWS
from ..scan import bandplan
from ..scan.classifier import Signal
from . import results
from .levels import Level
from .theme import hover_text, qss, set_role
from .widgets import colormaps, panel, viewspan
from .widgets.bookmarkpopup import BookmarkPopup
from .widgets.digitalnotice import DigitalNotice
from .widgets.elided import ClampedLabel
from .widgets.frequency import FrequencyDisplay
from .widgets.icons import glyph
from .widgets.meter import SignalMeter
from .widgets.pagerlog import PANEL_HEIGHT as PAGER_HEIGHT
from .widgets.pagerlog import PagerLog
from .widgets.panel import ControlPanel
from .widgets.spectrum import BandRibbon, SpectrumWidget
from .widgets.stationpanel import StationPanel, station_info
from .widgets.trunknotice import TrunkNotice
from .widgets.waterfall import WaterfallWidget

REFRESH_HZ = 30
# HD detection is cheap but not free, and a station does not start or stop
# carrying HD between frames. Once a second is plenty, and the same tick
# refreshes the status and recording lines.
SLOW_TICK = REFRESH_HZ

# How many recently played stations the panel offers. The history keeps more;
# a drop-down longer than this is a list to search rather than a shortcut.
RECENT_SHOWN = 12

# The two tuning buttons either side of the readout are this wide, whatever
# their label, so the digits do not shift when the step changes from band to
# band. Wide enough for the longest step this app offers - "- 12.5 kHz" is 88
# px under the application sheet - because a button whose caption is the size
# of the step it takes has nothing else to say.
NUDGE_BUTTON_WIDTH = 90
# How wide the signal meter is. It is one number and a bar, and given a share
# of the row it was a thousand pixels of bar on a 2560 screen.
METER_WIDTH = 260
# The band's description is held to this many lines under its name, so a
# long one on a small window cannot push the spectrum down the screen.
BAND_INFO_LINES = 2
# How wide the station panel may grow. Its badges sit at its right-hand end,
# and given its share of a 2560 screen they were 1200 px from the name they
# describe.
STATION_WIDTH = 760
# Steps offered where a band states no channel raster of its own. Every one
# of them is a spacing somebody actually uses somewhere on the dial, and the
# ladder is climbed until it reaches the channel being listened through: a
# step smaller than the filter moves the dial without moving the station,
# and one much larger walks past whatever is next door.
NUDGE_STEPS_HZ = (
    100,
    500,
    1_000,
    2_500,
    5_000,
    6_250,
    9_000,
    10_000,
    12_500,
    25_000,
    50_000,
    100_000,
    200_000,
    500_000,
    1_000_000,
)
# The narrowest the display range may be squeezed to, which is the same
# figure `Waterfall.set_range` opens a crossed pair back out to. Held as each
# box's own limit so the step is refused rather than undone afterwards.
MIN_RANGE_DB = 1.0
# How far the display range may be moved at all, in dBFS. The two boxes are
# opened back out to this before a fit measures the band into them.
RANGE_LIMITS_DB = (-140.0, 0.0)

FFT_SIZES = (512, 1024, 2048, 4096, 8192, 16384, 32768)
WINDOW_LABELS = {
    "hann": "Hann",
    "blackmanharris": "Blackman-Harris",
    "hamming": "Hamming",
    "flattop": "Flat top",
    "boxcar": "None (rectangular)",
}
DEEMPHASIS_CHOICES = (
    ("Automatic", "auto"),
    ("75 µs (Americas)", 75.0),
    ("50 µs (elsewhere)", 50.0),
    ("Off", None),
)

HEADER_STYLE = qss("""
QLabel { color: @text-2; }
QLabel#bandName { color: @text; font-size: 14px; font-weight: 600; }
QLabel#bandInfo { color: @text-2; }
QLabel#hdStatus { color: @text-2; }
QPushButton#stepButton { padding: 7px 12px; }
QPushButton#saveStar { padding: 7px 12px; }
QPushButton#saveStar:checked:hover { background: @accent-line; }
QSplitter::handle { background: @line; }
QSplitter::handle:hover { background: @accent-soft; }
""")


def band_headline(hz: float, level: Level) -> tuple[str, str]:
    """What the header says about a frequency: the band, and the prose.

    A plain function, like the colour maps and the digit arithmetic, because
    the interesting part is the wording and the level gating rather than the
    labels it ends up in.

    The names themselves - "Channel 16", "Television 7 to 13" - are drawn on
    the ribbon, over the piece of spectrum they describe, where they say
    something a line of text cannot: how wide the channel is and where its
    edges fall. What is left up here is the half that has nowhere else to go,
    which is the explanation. From Standard upwards that also carries the
    regulator's own phrase for the channel, the one somebody would search for
    or find printed on a chart.
    """
    band = bandplan.find(hz)
    if band is None:
        # At Simple, a stretch of dial with nothing to listen to is better
        # left quiet than explained: "licensed to mobile phone networks" is a
        # true answer to a question a beginner did not ask.
        allocation = bandplan.official(hz) if level >= Level.STANDARD else None
        if allocation is None:
            return "Unallocated", "Nothing is normally broadcast here."
        return "Unallocated", allocation.use
    channel = band.channel(hz)
    if channel is None:
        return band.name, band.description
    info = channel.use
    if channel.official and level >= Level.STANDARD:
        info = f"{info} Officially: {channel.official}."
    return band.name, info


def tuning_step_hz(band: bandplan.Band | None, bandwidth_hz: float) -> int:
    """How far one press of a tuning button should move the dial.

    A band that states a channel raster answers this outright: on FM
    broadcast the next station is 200 kHz away and nothing in between is a
    station at all. Where there is no raster - the space between the bands,
    and the amateur allocations where a signal can sit anywhere - the step
    comes off the ladder instead, taking the largest spacing that still fits
    inside the channel being listened through. That is the honest answer to
    "what is next door": a step narrower than the filter moves the readout
    without moving the station out of it, and a step much wider walks past
    things without ever hearing them.

    A plain function, like `band_headline` and the digit arithmetic, because
    what is interesting about it is the arithmetic rather than the button.
    """
    if band is not None and band.raster_hz:
        return int(round(band.raster_hz))
    width = max(float(bandwidth_hz), 0.0)
    fits = [step for step in NUDGE_STEPS_HZ if step <= width]
    return fits[-1] if fits else NUDGE_STEPS_HZ[0]


def step_frequency(
    hz: int, delta: int, band: bandplan.Band | None, bandwidth_hz: float
) -> int:
    """The frequency one press away from `hz`, in the direction of `delta`.

    Inside a band with a raster this lands on channels rather than merely
    moving by a channel's width: arriving on 98.437 MHz from a click on the
    spectrum and pressing up should give 98.5, not 98.637. So the dial is
    snapped first, and a step is only added when the snap did not already
    move in the direction asked for - which is the same rule the Discover
    step buttons follow, one signal at a time instead of one channel.
    """
    step = tuning_step_hz(band, bandwidth_hz)
    if band is not None and band.raster_hz:
        snapped = int(round(band.snap(hz)))
        if delta > 0:
            return snapped + step if snapped <= hz else snapped
        return snapped - step if snapped >= hz else snapped
    return int(hz) + delta * step


def format_step(hz: float) -> str:
    """A step size as somebody would say it: "10 kHz", "12.5 kHz", "1 MHz"."""
    for scale, unit in ((1_000_000.0, "MHz"), (1_000.0, "kHz")):
        if abs(hz) >= scale:
            value = hz / scale
            text = f"{value:.3f}".rstrip("0").rstrip(".")
            return f"{text} {unit}"
    return f"{hz:.0f} Hz"


def proportional_step(
    value: float, fraction: float = 0.05, smallest: float = 0.1
) -> float:
    """A step worth about `fraction` of the value, rounded to 1, 2 or 5.

    A fixed step is only ever right over about one decade, and the bandwidth
    box covers three and a half: 0.5 kHz for a Morse signal against 2500 kHz
    for the whole window. One kilohertz a click is a sensible move at the
    narrow end and no move at all at the wide one - 200 kHz of broadcast FM
    took two hundred presses to become 400, which is a button that does
    nothing as far as anybody pressing it can tell.

    So the step follows the value, and lands on a number somebody would have
    chosen: the largest of 1, 2 or 5 times a power of ten that is no larger
    than the fraction asked for. 200 steps by 10, 12.5 by 0.5, 2.4 by 0.1 -
    each about a twentieth of where it started, which is a change that can be
    heard and is still fine enough to stop on what you wanted.

    `smallest` is the floor, and it exists because a step below the box's own
    resolution is the original fault by another route: 0.5 kHz would step by
    0.025 and redraw the same three characters.
    """
    target = abs(float(value)) * float(fraction)
    if target <= smallest:
        return smallest
    decade = 10.0 ** math.floor(math.log10(target))
    for factor in (5.0, 2.0, 1.0):
        step = factor * decade
        if step <= target * (1.0 + 1e-9):
            return max(step, smallest)
    return max(decade, smallest)


def next_gain_db(gains: Sequence[float], value: float, steps: int) -> float:
    """The gain `steps` places along the tuner's own list, starting at `value`.

    A tuner's gain is not a number it is given but one it is *chosen from*:
    the R828D offers 29 settings, and librtlsdr answers any other value with
    the nearest of them. So a box stepping by 1 dB spends most of its clicks
    asking for a gain that already applies - 43.9 to 44.9 to 45.9 is 44.5
    three times over - and shows a figure the receiver is not running at,
    which is the app misreporting its own state as well as a button that
    looks broken.

    Stepping up therefore means the first setting *above* where we are, not
    the one after whichever is nearest: a value arrived at from anywhere -
    a measurement, a settings file, a typed number - moves in the direction
    asked for on the first press.
    """
    table = sorted({float(gain) for gain in gains})
    if not table or not steps:
        return float(value)
    if steps > 0:
        index = bisect_right(table, float(value) + _GAIN_EPSILON) + steps - 1
    else:
        index = bisect_left(table, float(value) - _GAIN_EPSILON) + steps
    return table[max(0, min(len(table) - 1, index))]


# Closer together than two of the tuner's settings ever are, and wider than
# the rounding of a decimal readout: the table is in tenths of a dB.
_GAIN_EPSILON = 1e-6


class _ProportionalSpinBox(QDoubleSpinBox):
    """A spin box whose step follows the value it is showing.

    The step is recomputed from the value rather than held, because Qt asks
    for `singleStep` at the moment of the press and the value it should be
    proportional to is the one on screen then - including after a retune has
    set it from the band plan, which no signal of ours is connected to.
    """

    def __init__(self, fraction: float = 0.05, smallest: float = 0.1) -> None:
        super().__init__()
        self._fraction = float(fraction)
        self._smallest = float(smallest)

    def stepBy(self, steps: int) -> None:  # noqa: N802 - Qt's name
        self.setSingleStep(
            proportional_step(self.value(), self._fraction, self._smallest)
        )
        super().stepBy(steps)


class _GainSpinBox(QDoubleSpinBox):
    """A gain box that steps to a gain the tuner actually has.

    Until the device says what those are it behaves like any other box, so
    the control is complete before `set_gains` is called and stays usable on
    a tuner whose list we could not read.
    """

    def __init__(self) -> None:
        super().__init__()
        self._gains: tuple[float, ...] = ()

    def set_gains(self, gains: Sequence[float]) -> None:
        """Adopt the tuner's own list, and the range that goes with it."""
        self._gains = tuple(sorted({float(gain) for gain in gains}))
        if self._gains:
            self.setRange(self._gains[0], self._gains[-1])

    def stepBy(self, steps: int) -> None:  # noqa: N802 - Qt's name
        if not self._gains:
            super().stepBy(steps)
            return
        self.setValue(next_gain_db(self._gains, self.value(), steps))


def _spin(
    minimum: float,
    maximum: float,
    value: float,
    suffix: str = "",
    decimals: int = 1,
    step: float = 1.0,
    box: QDoubleSpinBox | None = None,
) -> QDoubleSpinBox:
    box = QDoubleSpinBox() if box is None else box
    box.setRange(minimum, maximum)
    box.setDecimals(decimals)
    box.setSingleStep(step)
    box.setValue(value)
    if suffix:
        box.setSuffix(suffix)
    return box


# What the recorder offers - how long a file, how long a session, which
# format. The lists live with the recorder, because the Trunked screen offers
# the same choices and two copies would come to differ.
_REPRO_CLIP_LIMITS = repro.CLIP_LIMIT_CHOICES
_REPRO_FORMATS = repro.FORMAT_CHOICES
_REPRO_SESSION_LIMITS = repro.SESSION_LIMIT_CHOICES


# How much of a RadioText message fits on the status line beside everything
# else it has to say. The field is 64 characters and the column is 272 px.
_STATUS_TEXT = 42


def _short(text: str) -> str:
    """A message, cut to something that fits beside the rest of the line."""
    line = " ".join(str(text).split())
    return line if len(line) <= _STATUS_TEXT else f"{line[: _STATUS_TEXT - 1]}…"


def _duration(seconds: float) -> str:
    """A length of time as somebody would say it, not as a clock shows it."""
    whole = int(max(0.0, seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def walk_texts(word: str, arrow: str, before: bool) -> tuple[str, ...]:
    """What a Discover step button can say, longest first.

    "Previous found" rather than "Previous", because the readout has two
    pairs of buttons either side of it and they move through different
    things: these walk what Discover found, the inner pair walks the dial.
    The word "found" is what tells them apart, so it is the last thing given
    up, then the word itself, leaving the arrow on the narrowest window.
    """
    def label(text: str) -> str:
        if not text:
            return arrow
        return f"{arrow}  {text}" if before else f"{text}  {arrow}"

    return (label(f"{word} found"), label(word), label(""))


def button_width(button: QPushButton, text: str) -> int:
    """How wide `button` would ask to be to show `text`, as Qt works it out.

    Asked of the style the way `QPushButton.sizeHint` asks it, so padding, a
    border and the stylesheet's own rules all count, and a different text can
    be measured without being shown.
    """
    button.ensurePolished()
    option = QStyleOptionButton()
    button.initStyleOption(option)
    option.text = text
    words = button.fontMetrics().size(Qt.TextFlag.TextShowMnemonic, text)
    return (
        button.style()
        .sizeFromContents(
            QStyle.ContentsType.CT_PushButton, option, words, button
        )
        .width()
    )


def bookmark_texts(saved: bool) -> tuple[str, ...]:
    """What the bookmark button can say, longest first.

    The star and the words, because the star alone was a symbol somebody
    had to already know (2026-12-19). It gives up "frequency" first and
    the words last, so the narrowest window keeps the star it had.
    """
    if saved:
        star = glyph("star-filled")
        return (f"{star}  Bookmarked", f"{star}  Bookmarked", star)
    star = glyph("star")
    return (f"{star}  Bookmark frequency", f"{star}  Bookmark", star)


class _FitButton(QPushButton):
    """A button that says as much as the row has room for.

    It shows the longest wording that fits the width the row gives it.
    `measure` holds the wordings it is sized by, one list per thing it can
    say, longest first: Previous found and Next found are each measured on
    the longer of the pair at each length, so they are always the same
    width as each other and the readout between them stays where it is,
    and the bookmark button on the longer of saved and not, so saving does
    not move the digits. `floor` is the shortest wording it will be
    squeezed to before the row has to find the room somewhere else.
    """

    def __init__(
        self,
        texts: Sequence[str],
        measure: Sequence[Sequence[str]],
        floor: int = -1,
    ) -> None:
        super().__init__(texts[0])
        self._texts = tuple(texts)
        self._measure = tuple(tuple(wordings) for wordings in measure)
        self._floor = floor
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # At most as wide as the longest wording, and willing to give that up
        # down to the floor before the row overflows the window.
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def set_texts(self, texts: Sequence[str]) -> None:
        self._texts = tuple(texts)
        self._fit()

    def _widths(self) -> list[int]:
        return [
            max(button_width(self, text) for text in at_length)
            for at_length in zip(*self._measure, strict=True)
        ]

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        hint = super().sizeHint()
        return QSize(self._widths()[0], hint.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        hint = super().minimumSizeHint()
        return QSize(self._widths()[self._floor], hint.height())

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        fits = [
            text
            for text, width in zip(self._texts, self._widths(), strict=True)
            if width <= self.width()
        ]
        text = fits[0] if fits else self._texts[-1]
        if text != self.text():
            self.setText(text)


def _button(text: str, checkable: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("panelButton")
    button.setCheckable(checkable)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


class _RecordButton(QPushButton):
    """A record button: red, with a record mark, and *Stop* while it records.

    The user asked for it to be red and harder to miss (2026-12-19): in a
    grey column the switch that starts an unattended session looked like
    every other row. Checked is solid red and says how to stop, because a
    pressed toggle reading "Record" is ambiguous about which way it goes.

    The words follow the check state however it was set - a click, or the
    view taking the button back up because the recorder stopped itself
    with its signals blocked - which is why both hooks repaint it.
    """

    def __init__(self, idle: str, busy: str) -> None:
        super().__init__()
        self._idle = f"{glyph('record')}  {idle}"
        self._busy = f"{glyph('stop-filled')}  {busy}"
        self.setObjectName("recordButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        set_role(self, "record")
        self.toggled.connect(self._paint)
        self._paint(False)

    def checkStateSet(self) -> None:  # noqa: N802 - Qt's name
        super().checkStateSet()
        self._paint(self.isChecked())

    def _paint(self, on: bool) -> None:
        self.setText(self._busy if on else self._idle)


class ListenView(QWidget):
    """Tune, listen, and watch the band."""

    # Somebody clicked the name of a control wanting to know what it means.
    # Passed straight up from the panel and out again without being acted on:
    # this view has no idea the Learn screen exists, the same as it has no
    # idea the Discover screen does.
    helpRequested = QtSignal(str)
    # Somebody pressed the button in the Recording section that goes to the
    # Recordings screen. Same shape, for the same reason: what is made from
    # a recording is a page of its own, and this view does not know which.
    recordingsRequested = QtSignal()
    # Somebody pressed Open on the Trunked screen under a control channel
    # this screen recognised, with the frequency it is on. The same crossing
    # a Discover card's Open system makes, and this view knows no more about
    # where it goes than the Discover screen does.
    trunkRequested = QtSignal(float)

    def __init__(
        self,
        engine: Engine,
        level: Level = Level.STANDARD,
        settings: Settings | None = None,
        bookmarks: BookmarkStore | None = None,
        history: History | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.level = level
        self.settings = settings
        self.bookmarks = bookmarks if bookmarks is not None else BookmarkStore()
        # The naming pop-up while it is open, so a test can reach it.
        self.bookmark_popup: BookmarkPopup | None = None
        self.history = history if history is not None else History()
        self._frames = 0
        self._auto_ranged = False
        # Whether the pager log is on screen, so the column it shares with
        # the controls is given opening sizes the once rather than every
        # frame - see `_refresh_pager`.
        self._pager_shown = False
        # The same, for the word that this is a trunked control channel,
        # and for the offer to hear a digital channel's voice.
        self._trunk_shown = False
        self._digital_shown = False
        # The GainChoice currently shown in the spin box, so the display
        # can follow the engine re-picking without fighting the user.
        self._shown_gain: GainChoice | None = None
        self._started = False
        self._band: bandplan.Band | None = None
        # The last thing the station said about itself, kept so that
        # saving a frequency can name it without reading its own label.
        self._station: RdsState | None = None
        # The best name anything has given for what is tuned - a callsign
        # from RDS, or the station name off the digital signal - so saving a
        # frequency can use it whichever decoder happened to find it.
        self._station_name = ""
        # Whether the Mute box is ticked on the Recordings screen's behalf,
        # and whether it was ticked before that - so only what was taken is
        # given back.
        self._mute_held = False
        self._mute_before_hold = False
        # Whether this build has an HD Radio decoder at all. Asked once: it
        # is a look at the filesystem, and the answer cannot change while the
        # app is running.
        self._hd_available = hdradio.available()
        # The programme list is kept here rather than read straight off each
        # frame, because restarting the decoder to change subchannel empties
        # it for a few seconds - and a list that vanished the moment it was
        # used would be unusable.
        self._hd_programs: tuple[HdProgram, ...] = ()
        self._hd_labels: list[str] = []
        # What the Discover screen is showing, handed over by the window. The
        # step buttons walk this and nothing else: they are a way of moving
        # through the list the user was just looking at, so they must skip
        # what that list is hiding and follow the order it is in.
        self._results: tuple[Signal, ...] = ()
        # How much of the captured window the three panes are showing, and
        # which frequency they were showing it around. One copy, here,
        # because the spectrum, the waterfall and the ribbon have to agree on
        # it exactly and none of them knows the others exist.
        self._view = viewspan.FULL
        self._view_center_hz = 0.0

        self._build()
        self._restore()
        self.set_level(level)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(int(1000 / REFRESH_HZ))

    # -- construction ------------------------------------------------------

    def _build(self) -> None:
        self.setStyleSheet(HEADER_STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addLayout(self._tuner())
        outer.addLayout(self._header())

        # A splitter rather than a fixed column, for the same reason the
        # spectrum and the waterfall are one: how much room the controls
        # deserve depends on what somebody is doing, and this screen cannot
        # know. The panel measures its own minimum, so dragging it narrower
        # than its contents - the way it used to be cut off - is not
        # something the handle can do.
        self._body = QSplitter(Qt.Orientation.Horizontal)
        self._body.addWidget(self._display())
        self._body.addWidget(self._controls())
        self._body.setStretchFactor(0, 1)
        self._body.setStretchFactor(1, 0)
        self._body.setCollapsible(0, False)
        self._body.setCollapsible(1, False)
        self._body.setHandleWidth(4)
        outer.addWidget(self._body, 1)

        # Last, because the tuning buttons are labelled with the width of the
        # channel they step by, and the control that says what that is lives
        # in the column that has only just been built.
        self._refresh_step_buttons()

    def _tuner(self) -> QHBoxLayout:
        """The readout, with two ways to move it either side.

        Outermost, a step through the Discover list. Available at every
        level, including Simple, and that is the same argument as the
        Recently played section: Simple has no mode control and no bandwidth,
        so somebody who has just been shown a list of stations needs a way to
        walk it that does not involve going back to the other screen and
        clicking Listen eleven times.

        Inside them, a step down and up the dial itself, by one channel of
        whatever band the radio is in. The digits can be wheeled and clicked,
        but a wheel is not a thing everybody has - a laptop trackpad has a
        two-finger gesture that most beginners have never used deliberately -
        and tuning is the one control on this screen that cannot be left
        without an alternative. They say how far they go rather than carrying
        an arrow, because the size of the step is the only thing about them
        worth knowing, and they auto-repeat so the dial can be walked by
        holding one down.

        The dial buttons sit against the digits they move, and the Discover
        pair out at the two edges, saying what they walk ("Previous found").
        Side by side, the four were the same box four times over and nothing
        said which pair did what (2026-12-18). Then the star, which saves the
        frequency to Bookmarks.

        The dial buttons are a fixed width and the Discover pair always the
        same width as each other, so the digits stay put rather than shifting
        when a label changes.
        """
        row = QHBoxLayout()
        row.setContentsMargins(10, 0, 10, 0)
        row.setSpacing(4)

        back = walk_texts("Previous", glyph("left"), before=True)
        ahead = walk_texts("Next", glyph("right"), before=False)
        # Each measured on the longer wording of the two at every length,
        # and never squeezed past the word: on the narrowest window it is
        # the bookmark button's words that give way, down to its star.
        self.previous_found = _FitButton(back, [back], floor=1)
        self.previous_found.setObjectName("stepButton")
        self.previous_found.clicked.connect(lambda: self._step_found(-1))

        self.next_found = _FitButton(ahead, [back], floor=1)
        self.next_found.setObjectName("stepButton")
        self.next_found.clicked.connect(lambda: self._step_found(1))

        self.tune_down = self._nudge_button(-1)
        self.tune_up = self._nudge_button(1)

        self.frequency = FrequencyDisplay(value_hz=self.engine.center_hz)
        # As wide as its digits and no wider, so the dial buttons either side
        # are against them rather than out at the edges of a stretched box.
        self.frequency.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.frequency.valueChanged.connect(self._tune)

        # Saving is the button beside the frequency it saves, wearing the
        # star the Bookmarks page wears on the rail (Amendment 28). It was a
        # row of its own in the column, three sections down from anything
        # about the station, and before that this star marked a favourite -
        # which is what a pin on the Bookmarks page is now. Then it was the
        # star alone, which the user found too easy to miss (2026-12-19), so
        # it says what it does. A pop-up names the bookmark as it is saved.
        self.save_star = _FitButton(
            bookmark_texts(False), [bookmark_texts(False), bookmark_texts(True)]
        )
        self.save_star.setObjectName("saveStar")
        self.save_star.setCheckable(True)
        self.save_star.clicked.connect(self._bookmark_clicked)

        row.addWidget(self.previous_found)
        row.addStretch(1)
        row.addWidget(self.tune_down)
        row.addWidget(self.frequency)
        row.addWidget(self.tune_up)
        row.addWidget(self.save_star)
        row.addStretch(1)
        row.addWidget(self.next_found)
        return row

    def _nudge_button(self, delta: int) -> QPushButton:
        """One of the two dial buttons. Held down, it keeps tuning.

        The repeat is what makes them a substitute for the wheel rather than
        a token gesture towards one: crossing the FM band a channel at a
        time is a hundred clicks, and about four seconds of holding.
        """
        button = _button("")
        button.setObjectName("stepButton")
        button.setFixedWidth(NUDGE_BUTTON_WIDTH)
        button.setAutoRepeat(True)
        button.setAutoRepeatDelay(400)
        button.setAutoRepeatInterval(120)
        button.clicked.connect(lambda: self._nudge(delta))
        return button

    def _header(self) -> QHBoxLayout:
        """The three answers to "what am I listening to", left to right.

        How strong it is, what this part of the dial is for, and - where the
        transmitter says anything about itself - who it is. The last of those
        used to be two unheaded lines under the band description with the HD
        and stereo flags floating up beside the band name, which buried the
        most interesting thing the receiver knows in the least interesting
        place on the screen. It is a panel of its own now, and it is only on
        screen when there is something in it.
        """
        header = QHBoxLayout()
        header.setContentsMargins(10, 0, 10, 6)
        header.setSpacing(12)
        self.meter = SignalMeter()
        # A bar and one number, at a width that reads at every size rather
        # than a share of the row that grows with the screen.
        self.meter.setFixedWidth(METER_WIDTH)
        header.addWidget(self.meter, 0, Qt.AlignmentFlag.AlignTop)

        band_box = QVBoxLayout()
        band_box.setSpacing(1)
        self.band_name = QLabel("--")
        self.band_name.setObjectName("bandName")
        # Two lines at most, the whole of it in the tooltip: a long
        # description wrapped to three on a small window and pushed the
        # spectrum down with it.
        self.band_info = ClampedLabel(BAND_INFO_LINES)
        self.band_info.setObjectName("bandInfo")
        band_box.addWidget(self.band_name)
        band_box.addWidget(self.band_info)
        band_box.addStretch(1)
        header.addLayout(band_box, 4)

        self.station = StationPanel(self.level)
        self.station.helpRequested.connect(self.helpRequested.emit)
        self.station.setVisible(False)
        self.station.setMaximumWidth(STATION_WIDTH)
        # Two lines tall and no taller, sitting on the same line as the band's
        # name beside it. Left to fill the row the card would be a box of empty
        # space with its writing pushed into the top corner, which is what it
        # looked like before the four lines it used to hold became two.
        header.addWidget(self.station, 5, Qt.AlignmentFlag.AlignTop)
        return header

    def _display(self) -> QWidget:
        display = QWidget()
        layout = QVBoxLayout(display)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.ribbon = BandRibbon(level=self.level)
        self.spectrum = SpectrumWidget()
        self.waterfall = WaterfallWidget()
        self.spectrum.tuneRequested.connect(self._tune_from_display)
        self.spectrum.bandwidthChanged.connect(self._set_bandwidth)
        self.waterfall.tuneRequested.connect(self._tune_from_display)
        # Either pane can be the one under the pointer, and both report what
        # the gesture asked for rather than acting on it alone.
        self.spectrum.viewChanged.connect(self._view_changed)
        self.waterfall.viewChanged.connect(self._view_changed)

        self._splitter = QSplitter(Qt.Orientation.Vertical)
        self._splitter.addWidget(self.spectrum)
        self._splitter.addWidget(self.waterfall)
        self._splitter.setStretchFactor(0, 4)
        self._splitter.setStretchFactor(1, 6)
        self._splitter.setHandleWidth(2)

        layout.addWidget(self.ribbon)
        layout.addWidget(self._splitter, 1)
        return display

    # -- the control column ------------------------------------------------

    def _controls(self) -> QWidget:
        self.panel = ControlPanel()
        # One connection for forty rows. Which of them offer an explanation is
        # declared at each row's own call site, so this never has to be kept
        # in step with a list somewhere else.
        self.panel.helpRequested.connect(self.helpRequested.emit)
        self._build_sound_section()
        self._build_tuning_section()
        self._build_broadcast_section()
        # Where the radio has been, then where it is kept, then the thing
        # that fills that list up on its own: the three sections about
        # frequencies as a collection, in the order somebody meets them.
        self._build_history_section()
        self._build_repro_section()
        self._build_display_section()
        self._build_processing_section()
        self._build_status_section()
        # Before `set_level` hides anything: a hidden row is not in the
        # layout's minimum, so measuring later would size the column for
        # Simple mode and cut Expert off at the right-hand edge.
        self.panel.fit_to_contents()
        # And once, so a switched-off feature's settings start out greyed
        # rather than waiting for their check box to be clicked twice.
        self._apply_gates()
        self._constrain_range()

        # The pager log goes at the foot of the same column, under the last
        # section, rather than inside the panel: the panel scrolls, and a
        # scrolling list of messages inside a scrolling list of controls is
        # two bars doing the same job badly. A splitter instead, so the
        # reader decides how much of the column the messages get - and so
        # the controls keep their own scroll position when one arrives.
        self.pager_log = PagerLog(self.level)
        # The word that the channel is a trunked system's control channel,
        # under the pager log, for the same reasons: it appears only when the
        # engine has read one, and it is a thing to read rather than a control.
        self.trunk_notice = TrunkNotice(self.level)
        self.trunk_notice.openRequested.connect(self.trunkRequested.emit)
        self.trunk_notice.helpRequested.connect(self.helpRequested.emit)
        # And the offer to hear a digital channel's voice, which needs a
        # button the station panel cannot hold: the decoder, fetched on
        # request with the Trunked page's confirmation.
        self.digital_notice = DigitalNotice(self.level)
        self.digital_notice.helpRequested.connect(self.helpRequested.emit)
        self.digital_notice.installed.connect(self.engine.voice_installed)
        self._column = QSplitter(Qt.Orientation.Vertical)
        self._column.addWidget(self.panel)
        self._column.addWidget(self.pager_log)
        self._column.addWidget(self.trunk_notice)
        self._column.addWidget(self.digital_notice)
        self._column.setStretchFactor(0, 1)
        self._column.setStretchFactor(1, 0)
        self._column.setStretchFactor(2, 0)
        self._column.setStretchFactor(3, 0)
        self._column.setCollapsible(0, False)
        self._column.setHandleWidth(2)
        return self._column

    def _build_sound_section(self) -> None:
        """What comes out of the speakers, and what the radio is pointed at.

        Audio and Radio used to be two headings, and the split between them
        was the engine's rather than the listener's: turning the volume up
        and moving the dial are one activity, and nobody doing it thinks of
        the mode control as belonging to a different part of the app from the
        volume slider. What is left in here is everything somebody touches to
        hear a particular thing at a particular loudness, and nothing else -
        so the one section a beginner never has to fold away stays seven rows
        long.
        """
        section = self.panel.section("Sound and tuning", Level.SIMPLE)

        # The volume and the mute are on the window's now-playing bar now,
        # which is on every page, and a second slider here would be two
        # controls for one setting on one screen. They are still made here
        # and still owned here, never shown: this is where the settings file
        # and the Recordings screen's hold read and write them, and the bar
        # is bound to these two by `MainWindow` rather than keeping a copy.
        self.volume = QSlider(Qt.Orientation.Horizontal, self)
        self.volume.setRange(0, 100)
        self.volume.setValue(int(self.engine.volume * 100))
        self.volume.valueChanged.connect(lambda v: self.engine.set_volume(v / 100.0))
        self.volume.hide()

        self.mute = QCheckBox("Mute", self)
        self.mute.toggled.connect(self.engine.set_mute)
        self.mute.hide()

        self.audio_device = QComboBox()
        self.audio_device.addItem("System default", None)
        for index, name in output.output_devices():
            self.audio_device.addItem(name, index)
        self.audio_device.currentIndexChanged.connect(
            lambda: self.engine.set_audio_device(self.audio_device.currentData())
        )
        section.add("Output", self.audio_device, Level.STANDARD, topic="audio-device")

        self.mode = QComboBox()
        for info in demod.mode_table():
            self.mode.addItem(info.label, info.mode)
            self.mode.setItemData(
                self.mode.count() - 1,
                hover_text(info.description),
                Qt.ItemDataRole.ToolTipRole,
            )
        self.mode.setCurrentIndex(self.mode.findData(self.engine.mode))
        self.mode.currentIndexChanged.connect(self._mode_changed)
        section.add("Mode", self.mode, Level.STANDARD, topic="mode")

        # A step of its own, because this box covers three and a half decades
        # and a fixed one is a button that does nothing at the wide end.
        self.bandwidth = _spin(
            0.1, 2_500.0, 200.0, " kHz", box=_ProportionalSpinBox(smallest=0.1)
        )
        self.bandwidth.valueChanged.connect(
            lambda khz: self.engine.set_bandwidth(khz * 1000.0)
        )
        # Where a band states no raster the tuning buttons step by the channel
        # being listened through, so their captions are wrong the moment this
        # changes and right again immediately.
        self.bandwidth.valueChanged.connect(lambda _: self._refresh_step_buttons())
        section.add("Bandwidth", self.bandwidth, Level.STANDARD, topic="bandwidth")

        self.squelch_on = QCheckBox("Squelch")
        self.squelch = _spin(-90.0, 0.0, -40.0, " dBFS")
        self.squelch_on.toggled.connect(self._squelch_changed)
        self.squelch.valueChanged.connect(self._squelch_changed)
        section.add_wide(self.squelch_on, Level.STANDARD, topic="squelch")
        section.add("Threshold", self.squelch, Level.STANDARD, topic="squelch")

    def _build_tuning_section(self) -> None:
        """The receiver itself: what reaches the demodulator, and how bent.

        Everything in here is a property of the hardware rather than of the
        station - what gain it runs at, how wide a window it captures, how
        far off its crystal is - which is why the correction switches that
        used to carry a heading of their own are in here too. That heading
        was four rows that only ever appeared at Expert, sitting immediately
        under nine rows that only ever appeared at Expert, and the reader was
        left to work out what the difference between them was meant to be.

        Raw IQ recording ends the list because what it writes is this
        section's own output: everything the aerial heard, ahead of every
        correction and of the demodulator entirely.
        """
        section = self.panel.section("Additional tuning", Level.STANDARD)

        self.gain = _spin(0.0, 49.6, 20.0, " dB", box=_GainSpinBox())
        # The tuner's own list, read once when the device was opened, so the
        # arrows move between settings the receiver actually has rather than
        # asking three times for a gain it is already running at.
        self.gain.set_gains(self.engine.gains_db)
        if self.engine.gain is not None:
            self.gain.setValue(self.engine.gain.gain_db)
        self.gain.valueChanged.connect(self.engine.set_gain)
        section.add("RF gain", self.gain, topic="rf-gain")

        measure = _button("Measure gain for this band")
        measure.clicked.connect(self.engine.auto_gain)
        measure.setToolTip(hover_text(
            "Find the highest gain that does not overload the receiver on "
            "this band."
        ))
        section.add_wide(measure, topic="rf-gain")

        self.filter_taps = QComboBox()
        for label, taps in (
            ("Normal", 24),
            ("Sharp", 48),
            ("Very sharp", 96),
            ("Soft", 12),
        ):
            self.filter_taps.addItem(label, taps)
        self.filter_taps.currentIndexChanged.connect(
            lambda: self.engine.set_filter_taps(self.filter_taps.currentData())
        )
        self.filter_taps.setToolTip(hover_text(
            "How sharply the channel's edges are cut. Sharper shuts out a "
            "strong neighbour, at some cost in processing."
        ))
        section.add(
            "Filter edge", self.filter_taps, Level.EXPERT, topic="filter-edge"
        )

        self.sample_rate = QComboBox()
        for rate in SUPPORTED_SAMPLE_RATES:
            label = (
                f"{rate / 1e6:.2f} MS/s"
                if rate >= 1_000_000
                else f"{rate / 1e3:.0f} kS/s"
            )
            self.sample_rate.addItem(label, rate)
        self.sample_rate.setCurrentIndex(
            self.sample_rate.findData(self.engine.sample_rate)
        )
        self.sample_rate.currentIndexChanged.connect(
            lambda: self.engine.set_sample_rate(self.sample_rate.currentData())
        )
        self.sample_rate.setToolTip(hover_text(
            "How much of the dial is captured at once. Below about 2 MHz a "
            "wide window drowns the station in the receiver's own noise."
        ))
        section.add("Window", self.sample_rate, Level.EXPERT, topic="sample-rate")

        self.tuner_agc = QCheckBox("Let the tuner set its own gain")
        self.tuner_agc.toggled.connect(self.engine.set_tuner_agc)
        section.add_wide(self.tuner_agc, Level.EXPERT, topic="tuner-agc")

        self.digital_agc = QCheckBox("Receiver digital AGC")
        self.digital_agc.toggled.connect(self.engine.set_digital_agc)
        section.add_wide(self.digital_agc, Level.EXPERT, topic="digital-agc")

        self.ppm = QSpinBox()
        self.ppm.setRange(-200, 200)
        self.ppm.setSuffix(" ppm")
        self.ppm.setValue(self.engine.ppm)
        self.ppm.valueChanged.connect(self.engine.set_ppm)
        section.add("Correction", self.ppm, Level.EXPERT, topic="ppm")

        self.calibrate_button = _button("Calibrate on this station")
        self.calibrate_button.clicked.connect(self._calibrate)
        section.add_wide(self.calibrate_button, Level.EXPERT, topic="ppm")

        self.bias_tee = QCheckBox("Bias tee (4.5 V on the aerial)")
        self.bias_tee.toggled.connect(self._bias_tee_toggled)
        section.add_wide(self.bias_tee, Level.EXPERT, topic="bias-tee")

        self.dc_removal = QCheckBox("Remove DC offset")
        self.iq_balance = QCheckBox("Correct IQ imbalance")
        self.swap_iq = QCheckBox("Swap I and Q")
        self.iq_balance.setToolTip(hover_text(
            "Remove the mirror image of a strong station on the far side of "
            "centre."
        ))
        for box, attribute, topic in (
            (self.dc_removal, "dc_removal", "dc-removal"),
            (self.iq_balance, "iq_balance", "iq-imbalance"),
            (self.swap_iq, "swap_iq", "swap-iq"),
        ):
            box.toggled.connect(
                lambda on, name=attribute: setattr(self.engine.front, name, on)
            )
            section.add_wide(box, Level.EXPERT, topic=topic)

        self.offset_tuning = _spin(-500.0, 500.0, 0.0, " kHz", decimals=0, step=25.0)
        self.offset_tuning.valueChanged.connect(
            lambda khz: self.engine.set_offset_tuning(khz * 1000.0)
        )
        self.offset_tuning.setToolTip(hover_text(
            "Move the spike at the middle of the window off the station you "
            "are hearing."
        ))
        section.add(
            "Offset tuning", self.offset_tuning, Level.EXPERT, topic="offset-tuning"
        )

        self.imbalance_readout = QLabel("")
        self.imbalance_readout.setWordWrap(True)
        section.add_wide(self.imbalance_readout, Level.EXPERT)

        self.record_iq = _RecordButton("Record raw IQ", "Stop recording IQ")
        self.record_iq.toggled.connect(self._record_iq_toggled)
        self.record_iq.setToolTip(hover_text(
            "Everything the aerial received, for replaying later. Large: "
            "4.8 MB every second at the widest window."
        ))
        section.add_wide(self.record_iq, Level.EXPERT, topic="iq-recording")

        self.recording_status = QLabel("")
        self.recording_status.setWordWrap(True)
        section.add_wide(self.recording_status, Level.EXPERT)
        panel.set_row_visible(self.recording_status, False)

    def _build_broadcast_section(self) -> None:
        """What a station sends alongside the sound, and whether to read it.

        Every row here asks the same shape of question - this broadcast
        carries something extra, do you want it - and not one of them changes
        what the radio is pointed at or how loud it is. HD Radio is why the
        section starts at Simple: it is a switch a beginner will reach for,
        sitting among six that they will not.
        """
        section = self.panel.section("Additional broadcast options", Level.SIMPLE)

        self.hd = QCheckBox("HD Radio")
        self.hd.setToolTip(hover_text(
            "Play the station's digital signal: clearer, and often with extra "
            "stations. It takes a few seconds to find."
        ))
        self.hd.toggled.connect(self._hd_toggled)
        section.add_wide(self.hd, Level.SIMPLE, topic="hd-radio")

        self.hd_program = QComboBox()
        self.hd_program.setToolTip(hover_text(
            "The extra stations this one carries. Switching takes a few "
            "seconds."
        ))
        self.hd_program.currentIndexChanged.connect(self._hd_program_changed)
        section.add_wide(self.hd_program, Level.SIMPLE, topic="hd-program")

        self.hd_status = QLabel("")
        self.hd_status.setObjectName("hdStatus")
        self.hd_status.setWordWrap(True)
        section.add_wide(self.hd_status, Level.SIMPLE)

        self.stereo = QCheckBox("Stereo")
        self.stereo.setChecked(self.engine.stereo_enabled)
        self.stereo.toggled.connect(self.engine.set_stereo)
        self.stereo.setToolTip(hover_text(
            "Play broadcast FM in stereo. A weak station may only manage mono, "
            "and the badge goes out when it does."
        ))
        section.add_wide(self.stereo, Level.STANDARD, topic="stereo")

        self.stereo_blend = QCheckBox("Fade to mono on weak stations")
        self.stereo_blend.setChecked(self.engine.stereo_blend)
        self.stereo_blend.toggled.connect(self.engine.set_stereo_blend)
        self.stereo_blend.setToolTip(hover_text(
            "On a distant station stereo is mostly hiss. This fades to mono "
            "as the station weakens."
        ))
        section.add_wide(self.stereo_blend, Level.EXPERT, topic="stereo-blend")

        self.rds = QCheckBox("Read station names (RDS)")
        self.rds.setChecked(self.engine.rds_enabled)
        self.rds.toggled.connect(self.engine.set_rds)
        self.rds.setToolTip(hover_text(
            "Show the station's name and what is playing, which it sends "
            "alongside the sound. Takes a few seconds."
        ))
        section.add_wide(self.rds, Level.STANDARD, topic="rds")

        self.pager = QCheckBox("Read pager messages (POCSAG and FLEX)")
        self.pager.setChecked(self.engine.pager_enabled)
        self.pager.toggled.connect(self.engine.set_pager)
        self.pager.setToolTip(hover_text(
            "Show the text messages pagers carry, in a panel under the "
            "controls."
        ))
        section.add_wide(self.pager, Level.STANDARD, topic="pager")

        self.digital_voice = QCheckBox("Play digital voice")
        self.digital_voice.setChecked(self.engine.digital_voice_enabled)
        self.digital_voice.toggled.connect(self.engine.set_digital_voice)
        self.digital_voice.setToolTip(hover_text(
            "On a digital channel BetterSDR can read, play what is said "
            "instead of the buzz."
        ))
        section.add_wide(self.digital_voice, Level.STANDARD, topic="digital-voice")

        self.dmr_slot = QComboBox()
        self.dmr_slot.addItem("First to talk", None)
        self.dmr_slot.addItem("Slot 1", 0)
        self.dmr_slot.addItem("Slot 2", 1)
        self.dmr_slot.setToolTip(hover_text(
            "A digital channel carries two conversations. Hear the first to "
            "start, or pick one."
        ))
        self.dmr_slot.currentIndexChanged.connect(self._dmr_slot_changed)
        section.add("Slot to hear", self.dmr_slot, Level.STANDARD, topic="dmr-slots")

    def _build_repro_section(self) -> None:
        """Unattended recording of whatever comes out of this frequency.

        A section of its own rather than two more rows under the tuning
        controls, because the IQ button there is a thing you press and let
        go of and this is a thing you leave running. The caps come first and
        the switch last, in the order somebody actually decides them: how
        long am I leaving this, and then, right, go.

        It was called Repro-Radio while it also cut songs out of the
        broadcast as it ran. Songs are read out of a finished recording and
        its notes now - see Amendment 24 in docs/PLAN.md - so what this
        section does is record, and that is what it is called.
        """
        section = self.panel.section("Recording", Level.STANDARD)

        self.repro_clip_limit = QComboBox()
        for caption, minutes in _REPRO_CLIP_LIMITS:
            self.repro_clip_limit.addItem(caption, minutes)
        self.repro_clip_limit.setToolTip(hover_text(
            "How long one file runs before the next is started."
        ))
        self.repro_clip_limit.activated.connect(self._repro_settings_changed)
        # "Maximum recording time" until 2026-12-18. It was the longest
        # caption in the column, and the column has one caption width for
        # every row, so it was what cut the Output box to "System defa".
        section.add("New file every", self.repro_clip_limit, topic="recording")

        self.repro_session_limit = QComboBox()
        for caption, minutes in _REPRO_SESSION_LIMITS:
            self.repro_session_limit.addItem(caption, minutes)
        self.repro_session_limit.setToolTip(hover_text(
            "How long the whole session runs before the recorder switches "
            "itself off."
        ))
        self.repro_session_limit.activated.connect(self._repro_settings_changed)
        section.add("Stop after", self.repro_session_limit, topic="recording")

        self.repro_hang = QDoubleSpinBox()
        self.repro_hang.setRange(0.0, 30.0)
        self.repro_hang.setSingleStep(0.5)
        self.repro_hang.setDecimals(1)
        self.repro_hang.setSuffix(" s")
        self.repro_hang.setValue(repro.DEFAULT_HANG_S)
        self.repro_hang.setToolTip(hover_text(
            "Keep recording this long after the signal stops, so a pause is "
            "not two files."
        ))
        self.repro_hang.valueChanged.connect(self._repro_settings_changed)
        section.add("Hang time", self.repro_hang, Level.EXPERT, topic="recording")

        self.repro_format = QComboBox()
        for caption, value in _REPRO_FORMATS:
            self.repro_format.addItem(caption, value)
        self.repro_format.setToolTip(hover_text(
            "Compressed is a fifth the size, and songs cut from it keep their "
            "names. Raw is exactly what the radio produced."
        ))
        self.repro_format.activated.connect(self._repro_settings_changed)
        section.add("Save as", self.repro_format, topic="recording")

        self.repro_button = _RecordButton(
            "Record everything on this frequency", "Stop recording"
        )
        # What it does not do is said here, before it starts: a feature that
        # runs unattended states its limits up front. Songs used to be saved
        # as the session ran; now they are cut out of the finished recording,
        # and somebody who leaves this running overnight expecting a folder
        # of songs in the morning should have been told.
        self.repro_button.setToolTip(hover_text(
            "Record until you stop it or it reaches the limits above. Songs "
            "are cut out afterwards, on the Recordings page."
        ))
        self.repro_button.toggled.connect(self._repro_toggled)
        section.add_wide(self.repro_button, topic="recording")

        # Above the status line rather than below it, because that line comes
        # and goes with the session and a button that moves out from under the
        # pointer is worse than one a row higher.
        self.repro_open = _button("Open recording folder")
        self.repro_open.setToolTip(hover_text(
            "Show the recordings and their notes, in a folder window."
        ))
        self.repro_open.clicked.connect(self._open_repro_folder)
        section.add_wide(self.repro_open, topic="recording")

        # What can be made from a recording is a screen of its own, and the
        # way there is offered beside the folder as well as on the nav bar,
        # because this section is where the recordings are made: showing
        # somebody the files and offering to work on them are different
        # requests. At every level, because it is a file operation and not
        # a radio control.
        self.repro_work = _button("Play or edit recordings...")
        self.repro_work.setToolTip(hover_text(
            "Listen back, cut out songs, or take out the silence. The radio "
            "is muted while that page is open."
        ))
        self.repro_work.clicked.connect(self.recordingsRequested.emit)
        section.add_wide(self.repro_work, Level.SIMPLE, topic="recordings")

        self.repro_status = QLabel("")
        self.repro_status.setWordWrap(True)
        section.add_wide(self.repro_status)
        panel.set_row_visible(self.repro_status, False)

    def _build_history_section(self) -> None:
        """Where the radio has been - at Simple too, where nothing else is.

        Simple has no mode control, no bandwidth and no gain, so a beginner
        who tunes away from something they were enjoying has no way back to
        it. This is that way back, and it is the one panel section that is
        more use the less of the app somebody understands.
        """
        section = self.panel.section("Recently played", Level.SIMPLE)

        self.back_button = _button("Back to the last station")
        self.back_button.setEnabled(False)
        self.back_button.clicked.connect(self._go_back)
        section.add_wide(self.back_button, topic="recently-played")

        self.recent_list = QComboBox()
        self.recent_list.setToolTip(hover_text(
            "Everything you have listened to for more than a few seconds."
        ))
        self.recent_list.activated.connect(self._recent_chosen)
        section.add_wide(self.recent_list, topic="recently-played")
        self._recent_shown: tuple[tuple[int, str], ...] = ()
        self._refresh_history_controls()

    def _build_display_section(self) -> None:
        section = self.panel.section("Display", Level.STANDARD)

        # The one row in this section that appears at Simple, and the reason
        # is the wheel: somebody who scrolls over the spectrum by accident has
        # zoomed in, and at Simple there would otherwise be nothing on screen
        # to say what happened or how to undo it. It is also plain English and
        # cannot affect what the radio is doing - only what is drawn.
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(0, viewspan.SLIDER_STEPS)
        self.zoom.setValue(0)
        self.zoom.setToolTip(hover_text(
            "Show a narrower slice of the spectrum. The wheel over it zooms "
            "too, a drag moves along it and a click tunes."
        ))
        self.zoom.valueChanged.connect(self._zoom_changed)
        section.add("Zoom", self.zoom, Level.SIMPLE, topic="zoom")

        self.colour_map = QComboBox()
        self.colour_map.addItems(colormaps.NAMES)
        self.colour_map.setCurrentText(colormaps.DEFAULT_NAME)
        self.colour_map.currentTextChanged.connect(self.waterfall.set_colour_map)
        section.add("Colours", self.colour_map, topic="colour-map")

        low, high = RANGE_LIMITS_DB
        self.range_floor = _spin(low, high, -90.0, " dB")
        self.range_ceiling = _spin(low, high, -20.0, " dB")
        self.range_floor.valueChanged.connect(self._range_changed)
        self.range_ceiling.valueChanged.connect(self._range_changed)
        section.add("Floor", self.range_floor, topic="display-range")
        section.add("Ceiling", self.range_ceiling, topic="display-range")

        fit = _button("Fit to what is on screen")
        fit.clicked.connect(self._fit_now)
        section.add_wide(fit, topic="display-range")

        self.peak_hold = QCheckBox("Peak hold")
        self.peak_hold.setChecked(True)
        self.peak_hold.toggled.connect(self.spectrum.set_peak_hold)
        section.add_wide(self.peak_hold, topic="peak-hold")

        self.fft_size = QComboBox()
        for size in FFT_SIZES:
            self.fft_size.addItem(f"{size}", size)
        self.fft_size.setCurrentIndex(self.fft_size.findData(self.engine.fft_size))
        self.fft_size.currentIndexChanged.connect(self._display_changed)
        section.add("Resolution", self.fft_size, Level.EXPERT, topic="fft-size")

        self.fft_window = QComboBox()
        for name in WINDOWS:
            self.fft_window.addItem(WINDOW_LABELS.get(name, name), name)
        self.fft_window.currentIndexChanged.connect(self._display_changed)
        section.add("Window", self.fft_window, Level.EXPERT, topic="fft-window")

        self.smoothing = _spin(0.0, 0.95, 0.0, "", decimals=2, step=0.05)
        self.smoothing.valueChanged.connect(self._display_changed)
        section.add("Smoothing", self.smoothing, Level.EXPERT, topic="smoothing")

        self.waterfall_speed = QComboBox()
        for label, frames in (("Fast", 1), ("Medium", 2), ("Slow", 4)):
            self.waterfall_speed.addItem(label, frames)
        self.waterfall_speed.currentIndexChanged.connect(
            lambda: self.waterfall.set_speed(self.waterfall_speed.currentData())
        )
        section.add(
            "Waterfall", self.waterfall_speed, Level.EXPERT, topic="waterfall-speed"
        )

        self.split = QSlider(Qt.Orientation.Horizontal)
        self.split.setRange(10, 90)
        self.split.setValue(40)
        self.split.valueChanged.connect(self._split_changed)
        section.add("Split", self.split, Level.EXPERT, topic="split")

    def _build_processing_section(self) -> None:
        section = self.panel.section("Processing", Level.EXPERT)

        self.deemphasis = QComboBox()
        for label, value in DEEMPHASIS_CHOICES:
            self.deemphasis.addItem(label, value)
        self.deemphasis.currentIndexChanged.connect(
            lambda: self.engine.set_deemphasis(self.deemphasis.currentData())
        )
        self.deemphasis.setToolTip(hover_text(
            "Undo the treble boost FM stations add before transmitting."
        ))
        section.add("De-emphasis", self.deemphasis, topic="deemphasis")

        self.noise_blanker = QCheckBox("Noise blanker")
        self.noise_blanker.setToolTip(hover_text(
            "Clip short bursts of noise: ignition, a thermostat, an electric "
            "fence."
        ))
        self.nb_threshold = _spin(1.5, 20.0, 4.0, "x", decimals=1, step=0.5)
        self.noise_blanker.toggled.connect(self._blanker_changed)
        self.nb_threshold.valueChanged.connect(self._blanker_changed)
        section.add_wide(self.noise_blanker, topic="noise-blanker")
        section.add("Above", self.nb_threshold, topic="noise-blanker")

        self.if_nr = QCheckBox("Noise reduction (radio)")
        self.if_nr_db = _spin(3.0, 30.0, 12.0, " dB", decimals=0)
        self.if_nr.toggled.connect(self._if_nr_changed)
        self.if_nr_db.valueChanged.connect(self._if_nr_changed)
        section.add_wide(self.if_nr, topic="if-noise-reduction")
        section.add("Depth", self.if_nr_db, topic="if-noise-reduction")

        self.audio_nr = QCheckBox("Noise reduction (audio)")
        self.audio_nr_db = _spin(3.0, 30.0, 12.0, " dB", decimals=0)
        self.audio_nr.toggled.connect(self._audio_nr_changed)
        self.audio_nr_db.valueChanged.connect(self._audio_nr_changed)
        section.add_wide(self.audio_nr, topic="audio-noise-reduction")
        section.add("Depth", self.audio_nr_db, topic="audio-noise-reduction")

        self.filter_audio = QCheckBox("Filter the audio")
        self.filter_audio.setToolTip(hover_text(
            "Cut the rumble and hiss outside the range of speech, which makes "
            "a weak signal easier to listen to."
        ))
        self.filter_audio.toggled.connect(
            lambda on: self.engine.audio.set_audio_filter(on)
        )
        section.add_wide(self.filter_audio, topic="audio-filter")

        self.agc_on = QCheckBox("Automatic volume (AGC)")
        self.agc_on.toggled.connect(self._agc_changed)
        section.add_wide(self.agc_on, topic="audio-agc")

        self.agc_threshold = _spin(-90.0, -10.0, -55.0, " dBFS")
        self.agc_decay = _spin(20.0, 5_000.0, 500.0, " ms", decimals=0, step=50.0)
        self.agc_slope = _spin(0.0, 10.0, 0.0, " dB")
        self.agc_hang = QCheckBox("Hold through pauses")
        self.agc_hang.setChecked(True)
        self.agc_threshold.setToolTip(hover_text(
            "Below this the gain stops rising, so a silent channel is not "
            "amplified into a roar."
        ))
        self.agc_slope.setToolTip(hover_text(
            "How many dB the output may rise for every 10 dB the input does. "
            "Zero is flat."
        ))
        for widget in (self.agc_threshold, self.agc_decay, self.agc_slope):
            widget.valueChanged.connect(self._agc_changed)
        self.agc_hang.toggled.connect(self._agc_changed)
        section.add("Threshold", self.agc_threshold, topic="agc-threshold")
        section.add("Decay", self.agc_decay, topic="agc-decay")
        section.add("Slope", self.agc_slope, topic="agc-slope")
        section.add_wide(self.agc_hang, topic="agc-hang")

    def _build_status_section(self) -> None:
        section = self.panel.section("Status", Level.EXPERT)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        section.add_wide(self.status)

    # -- levels ------------------------------------------------------------

    def set_level(self, level: Level) -> None:
        self.level = level
        self.panel.set_level(level)
        self.pager_log.set_level(level)
        self.trunk_notice.set_level(level)
        self.digital_notice.set_level(level)
        # The station panel says more from Standard up - the callsign behind
        # the name, and where the name came from - and more again at Expert,
        # where it carries how well the subcarrier is being read.
        self.station.set_level(level)
        # Both say more from Standard upwards - the ribbon names the
        # stretches no band covers, the header adds what a channel is
        # officially called - so they are redrawn here rather than waiting
        # for a retune to reword them.
        self.ribbon.set_level(level)
        self._update_band_label(self.engine.center_hz)
        # The panel shows every row that belongs at the new level, including
        # the ones this view hides for having nothing to say.
        self._refresh_broadcast_rows()
        self._refresh_recording()
        self._refresh_repro()
        frame = self.engine.latest()
        self._refresh_hd(frame)
        if frame is not None:
            self._update_station(frame)

    # -- remembered settings -----------------------------------------------

    def _restore(self) -> None:
        """Put back the display choices from last time.

        Only the display ones. Nothing here can leave the radio in a state a
        beginner would struggle to get out of, which is exactly why the bias
        tee and the correction switches are not in this list.
        """
        settings = self.settings
        if settings is None:
            return
        for widget, key in (
            (self.colour_map, "colour_map"),
            (self.fft_window, "fft_window"),
        ):
            index = widget.findData(settings[key])
            if index < 0:
                index = widget.findText(str(settings[key]))
            if index >= 0:
                widget.setCurrentIndex(index)
        index = self.fft_size.findData(int(settings["fft_size"]))
        if index >= 0:
            self.fft_size.setCurrentIndex(index)
        index = self.waterfall_speed.findData(int(settings["waterfall_speed"]))
        if index >= 0:
            self.waterfall_speed.setCurrentIndex(index)
        self.smoothing.setValue(float(settings["fft_smoothing"]))
        self.range_floor.setValue(float(settings["range_floor_db"]))
        self.range_ceiling.setValue(float(settings["range_ceiling_db"]))
        self.peak_hold.setChecked(bool(settings["peak_hold"]))
        self.volume.setValue(int(float(settings["volume"]) * 100))
        self.split.setValue(int(float(settings["split_ratio"]) * 100))
        # 0 means "never dragged", which is not the same as "as narrow as
        # possible": the panel keeps the width it measured for itself.
        remembered = int(settings["panel_width"] or 0)
        if remembered > 0:
            self.panel.set_preferred_width(remembered)
        # After `fit_to_contents` has measured the column, never before: a
        # row inside a folded section is not in the layout's minimum, and a
        # panel measured around one would be too narrow the moment it opened.
        self.panel.set_collapsed(
            str(key) for key in settings["collapsed_sections"] or ()
        )
        self.ppm.setValue(int(settings["ppm"]))
        self.rds.setChecked(bool(settings["rds"]))
        self.pager.setChecked(bool(settings["pager"]))
        self.digital_voice.setChecked(bool(settings["digital_voice"]))
        self.stereo.setChecked(bool(settings["stereo"]))
        self.stereo_blend.setChecked(bool(settings["stereo_blend"]))
        self.hd.setChecked(bool(settings["hd"]) and self._hd_available)
        # The recorder's own switch is deliberately absent: see `settings.py`.
        # What it should do once it is switched on is remembered; whether it
        # is running is not.
        self.repro_hang.setValue(float(settings["repro_hang_s"]))
        wanted = self.repro_format.findData(str(settings["repro_format"]))
        self.repro_format.setCurrentIndex(max(0, wanted))
        for widget, key in (
            (self.repro_clip_limit, "repro_max_clip_minutes"),
            (self.repro_session_limit, "repro_max_session_minutes"),
        ):
            index = widget.findData(int(settings[key]))
            if index >= 0:
                widget.setCurrentIndex(index)
        self.engine.set_repro_settings(self._repro_settings())

    def remember(self) -> None:
        """Write the display choices back. Called when the window closes."""
        settings = self.settings
        if settings is None:
            return
        settings.update(
            colour_map=self.colour_map.currentText(),
            fft_size=self.fft_size.currentData(),
            fft_window=self.fft_window.currentData(),
            fft_smoothing=self.smoothing.value(),
            waterfall_speed=self.waterfall_speed.currentData(),
            range_floor_db=self.range_floor.value(),
            range_ceiling_db=self.range_ceiling.value(),
            peak_hold=self.peak_hold.isChecked(),
            volume=self.volume.value() / 100.0,
            split_ratio=self.split.value() / 100.0,
            panel_width=self.panel.width(),
            collapsed_sections=list(self.panel.collapsed_keys),
            ppm=self.ppm.value(),
            rds=self.rds.isChecked(),
            pager=self.pager.isChecked(),
            digital_voice=self.digital_voice.isChecked(),
            stereo=self.stereo.isChecked(),
            stereo_blend=self.stereo_blend.isChecked(),
            hd=self.hd.isChecked(),
            repro_format=self.repro_format.currentData(),
            repro_hang_s=self.repro_hang.value(),
            repro_max_clip_minutes=self.repro_clip_limit.currentData(),
            repro_max_session_minutes=self.repro_session_limit.currentData(),
            frequency_hz=self.frequency.value_hz,
            mode=self.mode.currentData(),
        )
        settings.save()

    # -- control handlers --------------------------------------------------

    def _tune(self, hz: int) -> None:
        self._forget_station()
        self.engine.tune(int(hz))
        self.spectrum.reset_peak_hold()
        self._update_band_label(hz)
        self._apply_band_defaults(hz)
        self._guard_window()
        self._sync_save_button()
        # After the band defaults, not before: they are what decides the mode
        # and bandwidth this visit will be remembered with.
        self._record_visit(hz)
        self._refresh_step_buttons()

    def _apply_band_defaults(self, hz: float, force: bool = False) -> None:
        """Take mode and bandwidth from the band plan when the band changes.

        Without this, tuning from FM broadcast to the airband leaves an AM
        transmission being demodulated as wideband FM, which sounds like
        nothing at all. In Simple mode there is no mode control to fix it
        with, so getting this right is the difference between the app working
        and the app appearing broken.

        Only on a *change* of band, so a deliberate choice - listening to an
        FM station in narrow FM to cut the noise, say - survives retuning
        within that band.
        """
        band = bandplan.find(hz)
        if band is None or (band is self._band and not force):
            return
        self._band = band
        index = self.mode.findData(band.mode)
        if index >= 0:
            self.mode.setCurrentIndex(index)
        self.bandwidth.setValue(band.bandwidth_hz / 1000.0)
        # Only on a band change, for the same reason as the mode: a window
        # deliberately widened in Expert mode should survive retuning inside
        # the band it was chosen for.
        self.engine.set_sample_rate(band.sample_rate_hz or DEFAULT_SAMPLE_RATE)
        # And re-measure the gain, because how loud a band is has nothing to
        # do with how loud the last one was. `set_sample_rate` does this too
        # when it actually changes the window, so this covers the other case:
        # FM broadcast to the airband, both 2.4 MS/s and 40 dB apart.
        self.engine.auto_gain()

    def _guard_window(self) -> None:
        """Re-check the window against the frequency we just moved to.

        Unconditional, unlike the band defaults, because this one only ever
        narrows: a window reaching below 0 Hz shows the upconverter's
        oscillator rather than a station, and no user preference makes that
        the right answer. The engine does it, because only the engine knows
        whether the window it has is its own or one a sweep is borrowing.
        """
        self.engine.guard_window()
        self._sync_sample_rate()

    def _sync_sample_rate(self) -> None:
        index = self.sample_rate.findData(self.engine.sample_rate)
        if index >= 0 and index != self.sample_rate.currentIndex():
            self.sample_rate.blockSignals(True)
            self.sample_rate.setCurrentIndex(index)
            self.sample_rate.blockSignals(False)

    def show_signal(self, signal: Signal) -> None:
        """Tune to something the scanner found, the way it classified it.

        The classifier already decided what this is and how it should be
        demodulated, so that decision is applied directly rather than
        re-derived from the band plan. It is usually the same answer, but not
        always: an AM signal sitting in an amateur band is what the classifier
        actually saw, and second-guessing it here would be the app disagreeing
        with the reason it just showed the user.
        """
        self.tune_to(
            int(round(signal.frequency_hz)), signal.mode, signal.demod_bandwidth_hz
        )

    def tune_to(
        self,
        hz: int,
        mode: str | None,
        bandwidth_hz: float | None,
        hd_program: int | None = None,
    ) -> None:
        """Go to a frequency with a mode and bandwidth already decided.

        Shared by the discovery screen and the frequency manager, which both
        know more about where they are sending the radio than the band plan
        does - a saved marine channel should come back as the mode it was
        saved with, not as whatever the band it sits in usually carries.

        A bookmark saved on HD Radio also brings back its programme, with
        the switch turned on: HD2 is a station of its own, and arriving on
        its analog neighbour would be the wrong station. None leaves the
        switch as it was, which is what every bookmark from before did.
        """
        self.frequency.set_value(hz)
        self._forget_station()
        self.engine.tune(hz)
        if hd_program is not None and self._hd_available:
            # Straight after the tune, which sets HD1, and before the switch,
            # so a session starts on the programme rather than on HD1 and
            # then again, five seconds of acquisition later, on HD2.
            self.engine.set_hd_program(hd_program)
        self.spectrum.reset_peak_hold()
        self._update_band_label(hz)
        band = bandplan.find(hz)
        self._band = band
        self.engine.set_sample_rate(
            (band.sample_rate_hz if band else None) or DEFAULT_SAMPLE_RATE
        )
        self._guard_window()
        # Unconditionally, not only when the window changed: arriving from a
        # scan of the airband onto an airband card never changes the rate, and
        # the gain would still be the one measured on the FM band at startup.
        # De-duplicated inside the engine, so the common case where the rate
        # did change still runs one probe rather than two.
        self.engine.auto_gain()

        if mode is not None:
            index = self.mode.findData(mode)
            if index >= 0:
                self.mode.setCurrentIndex(index)
        if bandwidth_hz is not None:
            self.bandwidth.setValue(bandwidth_hz / 1000.0)
        if hd_program is not None:
            self._recall_hd()
        self._sync_save_button()
        self._record_visit(hz)
        self._refresh_step_buttons()

    # -- walking the Discover list -----------------------------------------

    def set_results(self, signals: Sequence[Signal]) -> None:
        """Adopt what the Discover screen is showing, cards and order alike.

        Pushed in by the window rather than pulled out of the other view, so
        this screen keeps knowing nothing about that one. An empty list is a
        perfectly ordinary state - nobody has scanned yet - and the buttons
        say so rather than disappearing, because a control that comes and
        goes is harder to find the second time than one that is greyed out.
        """
        self._results = tuple(signals)
        self._refresh_step_buttons()

    def _step_found(self, delta: int) -> None:
        target = results.neighbour(self._results, self.frequency.value_hz, delta)
        if target is not None:
            self.show_signal(target)

    def _demod_bandwidth_hz(self) -> float:
        """How wide the channel being listened through is, in hertz.

        Read off the control rather than out of the engine, because the
        engine's copy is whatever the DSP thread has got round to building
        and this is asked on every keystroke of the digit tuner.
        """
        return float(self.bandwidth.value()) * 1000.0

    def _nudge(self, delta: int) -> None:
        """One press of a tuning button: one channel down or up the dial.

        Goes through the readout rather than round it, so the digits, the
        radio and the band label all move together - and so that the clamp
        to what the dongle can actually reach is applied in exactly one
        place, which is the same reason click-to-tune sets the readout first.
        """
        hz = self.frequency.value_hz
        target = step_frequency(
            hz, delta, bandplan.find(hz), self._demod_bandwidth_hz()
        )
        self.frequency.set_value(target, notify=True)

    def _refresh_step_buttons(self) -> None:
        """Say where each button goes, from wherever the dial is right now."""
        step = format_step(
            tuning_step_hz(
                bandplan.find(self.frequency.value_hz), self._demod_bandwidth_hz()
            )
        )
        for button, sign, word in (
            (self.tune_down, "−", "Down"),
            (self.tune_up, "+", "Up"),
        ):
            button.setText(f"{sign} {step}")
            button.setToolTip(hover_text(
                f"{word} one channel, {step}. Hold it down to keep going."
            ))
        for button, delta, word in (
            (self.previous_found, -1, "Previous"),
            (self.next_found, 1, "Next"),
        ):
            target = results.neighbour(self._results, self.frequency.value_hz, delta)
            button.setEnabled(target is not None)
            if target is None:
                button.setToolTip(hover_text(
                    "Scan a band on the Discover screen and these step "
                    "through what it found."
                ))
            else:
                button.setToolTip(hover_text(
                    f"{word} of what Discover found: {target.headline}"
                ))

    def _tune_from_display(self, hz: float) -> None:
        """Click-to-tune, snapped to the band's channel raster if it has one.

        The frequency the click lands on comes off the plot's x-axis, so it
        can be anywhere the window reaches - and at the bottom of the AM band
        the window legitimately extends below the 500 kHz the dongle can tune
        to. So the readout is set first and the *clamped* value is what the
        radio is asked for, which also keeps the two showing the same number.
        """
        band = bandplan.find(hz)
        snapped = band.snap(hz) if band else hz
        self.frequency.set_value(int(round(snapped)))
        self._tune(self.frequency.value_hz)

    def _mode_changed(self) -> None:
        mode = self.mode.currentData()
        self.engine.set_mode(mode)
        default = demod.MODES[mode].default_bandwidth_hz
        self.bandwidth.blockSignals(True)
        self.bandwidth.setValue(default / 1000.0)
        self.bandwidth.blockSignals(False)
        self._refresh_broadcast_rows()

    def _refresh_broadcast_rows(self) -> None:
        """Offer only the extras the channel being listened to can carry.

        Decided by the mode, because that is what each decoder attaches to:
        stereo and RDS ride on a broadcast FM channel and nothing else, and
        the pager reader and the digital voice decoder on a two-way one. On
        AM the column used to offer all five, each a switch that could only
        ever do nothing - the argument HD Radio's switch was already hidden
        on. The setting is kept while its row is out of sight, so ticking
        RDS off on one station still has it off on the next.
        """
        mode = self.mode.currentData()
        for widget in (self.stereo, self.stereo_blend, self.rds):
            panel.set_row_visible(widget, mode == "wfm")
        for widget in (self.pager, self.digital_voice, self.dmr_slot):
            panel.set_row_visible(widget, mode == "nfm")

    def _set_bandwidth(self, hz: float) -> None:
        self.bandwidth.setValue(hz / 1000.0)

    def _apply_gates(self) -> None:
        """Grey every setting whose feature is switched off.

        A spin box beside an unticked check box takes the click, moves its
        number and changes nothing at all - which is the same complaint as an
        arrow that will not step: a control that looks live and is not. The
        values are kept rather than reset, because each handler reads them at
        the moment the feature is switched back on.

        Gathered here as well as applied from each handler, because a check
        box that starts out unticked emits nothing, so nothing would have
        greyed the rows under it until the box had been clicked twice.
        """
        self.squelch.setEnabled(self.squelch_on.isChecked())
        self.nb_threshold.setEnabled(self.noise_blanker.isChecked())
        self.if_nr_db.setEnabled(self.if_nr.isChecked())
        self.audio_nr_db.setEnabled(self.audio_nr.isChecked())
        agc = self.agc_on.isChecked()
        for field in (
            self.agc_threshold,
            self.agc_decay,
            self.agc_slope,
            self.agc_hang,
        ):
            field.setEnabled(agc)

    def _squelch_changed(self) -> None:
        self.squelch.setEnabled(self.squelch_on.isChecked())
        threshold = self.squelch.value() if self.squelch_on.isChecked() else None
        self.engine.set_squelch(threshold)

    def _constrain_range(self) -> None:
        """Keep the two ends of the display range from crossing.

        `Waterfall.set_range` opens a crossed pair back out on its own, so
        without this the arrow on Floor goes on moving a number that has
        stopped changing the picture. Held as each box's own limit rather
        than corrected afterwards: the invariant is true before every step,
        so Qt refuses the step instead - and the arrow that cannot move
        greys itself, which is the app saying why.
        """
        self.range_floor.setMaximum(self.range_ceiling.value() - MIN_RANGE_DB)
        self.range_ceiling.setMinimum(self.range_floor.value() + MIN_RANGE_DB)

    def _range_changed(self) -> None:
        self._constrain_range()
        self.waterfall.set_range(self.range_floor.value(), self.range_ceiling.value())

    def _display_changed(self) -> None:
        self.engine.set_display(
            fft_size=self.fft_size.currentData(),
            window=self.fft_window.currentData(),
            smoothing=self.smoothing.value(),
        )

    def _split_changed(self, value: int) -> None:
        total = max(1, sum(self._splitter.sizes()))
        top = int(total * value / 100)
        self._splitter.setSizes([top, total - top])

    def _fit_now(self) -> None:
        frame = self.engine.latest()
        if frame is not None:
            visible = self._visible(frame)
            self.spectrum.auto_range(visible)
            self._fit_waterfall_range(visible)

    def _visible(self, frame: DisplayFrame) -> np.ndarray:
        """The part of the transform that is actually on screen.

        The button says "Fit to what is on screen" and the automatic fit is
        the same measurement, so both have to mean the view rather than the
        window once the two can differ. Zoomed into a quiet corner beside a
        broadcast station, fitting to the whole window sets the ceiling from
        a signal the user cannot see and flattens everything they can.
        """
        spectrum = frame.spectrum_db
        bins = spectrum.size
        if self._view.zoom <= 1.0 or bins == 0 or frame.sample_rate <= 0:
            return spectrum
        low, high = viewspan.span(frame.center_hz, frame.sample_rate, self._view)
        scale = bins / frame.sample_rate
        first = int(np.floor((low - frame.center_hz) * scale)) + bins // 2
        last = int(np.ceil((high - frame.center_hz) * scale)) + bins // 2
        first = min(max(first, 0), bins - 1)
        last = min(max(last, first + 1), bins)
        return spectrum[first:last]

    def _blanker_changed(self) -> None:
        self.nb_threshold.setEnabled(self.noise_blanker.isChecked())
        self.engine.front.set_blanker(
            self.noise_blanker.isChecked(), self.nb_threshold.value()
        )

    def _if_nr_changed(self) -> None:
        self.if_nr_db.setEnabled(self.if_nr.isChecked())
        self.engine.set_if_noise_reduction(
            self.if_nr.isChecked(), self.if_nr_db.value()
        )

    def _audio_nr_changed(self) -> None:
        self.audio_nr_db.setEnabled(self.audio_nr.isChecked())
        self.engine.audio.set_noise_reduction(
            self.audio_nr.isChecked(), self.audio_nr_db.value()
        )

    def _agc_changed(self) -> None:
        for field in (self.agc_threshold, self.agc_decay, self.agc_slope, self.agc_hang):
            field.setEnabled(self.agc_on.isChecked())
        self.engine.audio.agc_enabled = self.agc_on.isChecked()
        self.engine.audio.configure_agc(
            threshold_dbfs=self.agc_threshold.value(),
            decay_ms=self.agc_decay.value(),
            slope_db=self.agc_slope.value(),
            use_hang=self.agc_hang.isChecked(),
        )

    # -- HD Radio ----------------------------------------------------------

    def _hd_toggled(self, on: bool) -> None:
        self.engine.set_hd(on)
        self._refresh_hd(self.engine.latest())
        self._sync_save_button()

    def _hd_program_changed(self) -> None:
        index = self.hd_program.currentData()
        if index is not None:
            self.engine.set_hd_program(int(index))
            # HD2 is saved or not on its own account, not on HD1's.
            self._sync_save_button()

    def _recall_hd(self) -> None:
        """Turn HD Radio on for a bookmark that was saved on it.

        Through the switch, with its signal held, so the switch says so at
        once and the engine is asked exactly once. Asked even when it is on
        already, because asking again is the engine's retry: a station given
        up on earlier this session is one the bookmark says carries HD.
        """
        if not self._hd_offered():
            return
        self.hd.blockSignals(True)
        self.hd.setChecked(True)
        self.hd.blockSignals(False)
        self._hd_toggled(True)

    def _hd_heard(self) -> int | None:
        """The HD Radio programme being played - 0 is HD1 - or None for none.

        What a bookmark saved now records. Only once the station has listed
        its programmes, which it does only if it carries HD at all, so a
        bookmark saved in the seconds before a station without HD gives up
        does not promise a digital signal that was never there.
        """
        if not (self.engine.hd_enabled and self._hd_programs and self._hd_offered()):
            return None
        return int(self.engine.hd_program)

    def _forget_station(self) -> None:
        """Drop what the last station said about itself, before leaving it.

        The subchannel list is the part that matters: HD2 on this station has
        nothing to do with HD2 on the next one, and a stale list would offer
        programmes that are not there - which costs twelve seconds of silence
        to find out. The name goes with it because a bookmark saved on the
        new frequency must not be named after the old one, and during an HD
        session the RDS receiver is not running to correct it.
        """
        self._hd_programs = ()
        self._hd_labels = []
        self._station = None
        self._station_name = ""
        # And the panel holds the last name it was given, for the same reason
        # it is held here - so it has to be told as well, or the new station
        # would open under the old one's name.
        self.station.clear()
        self.station.setVisible(False)
        # The pager receiver belongs to a channel, so it stops reading here -
        # but what it already read stays on screen, because every message in
        # the list says which frequency and what time it was heard, and
        # somebody stepping across a paging band is doing it to collect them.
        # Only the Clear log button empties that list.
        self.pager_log.reset_channel()

    def _hd_offered(self) -> bool:
        """Whether the switch is worth showing at all right now.

        Two separate questions. Whether this build has a decoder is answered
        once, at startup. Whether the band could carry HD is answered every
        time the radio moves: NRSC-5 is an FM broadcast standard, so a switch
        offered on the airband would be a control that can only ever fail,
        and offering one of those is worse than not having the feature.
        """
        if not self._hd_available:
            return False
        if self.mode.currentData() != "wfm":
            return False
        band = bandplan.find(self.engine.center_hz)
        return band is not None and band.mode == "wfm"

    def _refresh_hd(self, frame: DisplayFrame | None) -> None:
        """Follow the engine rather than assume the switch is the truth.

        A session ends itself when the station turns out not to carry HD, and
        a switch left on over that would be the app claiming to be playing a
        digital broadcast that was never there.
        """
        offered = self._hd_offered()
        # The row, not the switch: both of these carry a question mark beside
        # them, and hiding the control alone leaves that behind on its own.
        panel.set_row_visible(self.hd, offered)
        if self.hd.isChecked() != self.engine.hd_enabled:
            self.hd.blockSignals(True)
            self.hd.setChecked(self.engine.hd_enabled)
            self.hd.blockSignals(False)

        state = None if frame is None else frame.hd
        if state is not None and state.programs:
            # Only ever replaced by a longer answer. A restart empties the
            # list for a few seconds and the user is most likely reaching for
            # it exactly then.
            self._hd_programs = state.programs
        self._sync_hd_programs(state)
        # Gated on the switch, not on there being a session: it has to stay
        # put across the restart that changing subchannel costs, and it has
        # to go away when HD is off, where picking an entry would do nothing
        # anybody could see.
        panel.set_row_visible(
            self.hd_program,
            offered and self.engine.hd_enabled and len(self._hd_programs) > 1,
        )

        self.hd_status.setText(self._hd_status_text(state))
        # Hidden rather than blank: an empty word-wrapping label still takes
        # a row, and a gap under the switch reads as something missing.
        panel.set_row_visible(
            self.hd_status, offered and bool(self.hd_status.text())
        )

    def _sync_hd_programs(self, state: HdState | None) -> None:
        """Rebuild the subchannel list, but only when it has actually changed.

        Rebuilt on every frame it would fight the user, who is trying to open
        it thirty times a second.
        """
        labels = [self._hd_program_label(program) for program in self._hd_programs]
        wanted = self.engine.hd_program
        if labels != self._hd_labels:
            self._hd_labels = labels
            self.hd_program.blockSignals(True)
            self.hd_program.clear()
            for program, label in zip(self._hd_programs, labels, strict=True):
                self.hd_program.addItem(label, program.index)
            self.hd_program.blockSignals(False)
        index = self.hd_program.findData(wanted)
        if index >= 0 and index != self.hd_program.currentIndex():
            self.hd_program.blockSignals(True)
            self.hd_program.setCurrentIndex(index)
            self.hd_program.blockSignals(False)

    @staticmethod
    def _hd_program_label(program: HdProgram) -> str:
        """What a car radio would show, plus whatever the station added.

        nrsc5 prints "None" for a programme that declared no type, which is a
        name for the absence of one rather than a genre - so a programme with
        nothing to say about itself is just "HD2".
        """
        parts = [program.label]
        if program.kind:
            parts.append(program.kind)
        if program.restricted:
            # Subscription-only. Shown rather than hidden, because a listener
            # who picks it and gets silence deserves to have been told why.
            parts.append("subscription only")
        return " - ".join(parts)

    def _hd_status_text(self, state: HdState | None) -> str:
        message = self.engine.hd_message
        if message:
            return message
        if state is None or not state.running:
            return ""
        if state.playing:
            return ""
        return "Finding the HD Radio signal..."

    # -- bias tee ----------------------------------------------------------

    def _bias_tee_toggled(self, enabled: bool) -> None:
        """Guarded, because this one can damage somebody's equipment.

        4.5 V goes down the coax to whatever is plugged in. That is what a
        powered antenna amplifier wants and what a plain antenna, a splitter
        or a signal generator very much does not, so it is the one control in
        the app that asks before it acts.
        """
        if not enabled:
            self.engine.set_bias_tee(False)
            return
        answer = QMessageBox.warning(
            self,
            "Turn on the bias tee?",
            "This puts 4.5 volts down the aerial cable to power a mast-head "
            "amplifier.\n\nIf anything else is connected - a plain aerial, a "
            "splitter, another radio - that voltage can damage it. Only turn "
            "this on if you know the equipment expects it.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer is not QMessageBox.StandardButton.Yes:
            self.bias_tee.blockSignals(True)
            self.bias_tee.setChecked(False)
            self.bias_tee.blockSignals(False)
            return
        self.engine.set_bias_tee(True)

    # -- calibration -------------------------------------------------------

    def _calibrate(self) -> None:
        """Measure the crystal error against the station currently tuned.

        The whole method is a conversation rather than a button that silently
        changes a number: it says what it needs before measuring, says what it
        found afterwards, and asks before applying it.
        """
        if self.engine.scanning:
            QMessageBox.information(
                self, "Calibrate", "Wait for the scan to finish, then try again."
            )
            return
        ready = QMessageBox.question(
            self,
            "Calibrate the receiver",
            "Tune to a strong local broadcast station first - its frequency "
            "is far more accurate than this receiver's.\n\nBetterSDR will "
            "listen for half a second and measure how far off the station "
            "lands.\n\nMeasure now?",
        )
        if ready is not QMessageBox.StandardButton.Yes:
            return

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            iq = self.engine.capture(1.0)
        finally:
            QApplication.restoreOverrideCursor()

        if iq is None or iq.size < 16_384:
            QMessageBox.warning(
                self, "Calibrate", "The receiver did not deliver enough samples."
            )
            return

        result = calibrate(
            iq, self.engine.sample_rate, self.engine.center_hz, self.engine.ppm
        )
        if not (result.steady and result.trustworthy):
            QMessageBox.information(self, "Calibrate", result.summary)
            return
        apply = QMessageBox.question(
            self,
            "Calibrate",
            f"{result.summary}\n\nSet the correction to {result.ppm} ppm?",
        )
        if apply is QMessageBox.StandardButton.Yes:
            self.ppm.setValue(result.ppm)

    # -- recording ---------------------------------------------------------

    def _record_iq_toggled(self, on: bool) -> None:
        if on:
            self.engine.start_recording(iq=True)
        else:
            self.engine.stop_recording(audio=False, iq=True)

    def _repro_settings(self) -> repro.ReproSettings:
        """What the controls currently say, as the engine's own settings."""
        return repro.ReproSettings(
            enabled=self.repro_button.isChecked(),
            file_format=str(self.repro_format.currentData()),
            hang_s=float(self.repro_hang.value()),
            max_clip_s=float(self.repro_clip_limit.currentData()) * 60.0,
            max_session_s=float(self.repro_session_limit.currentData()) * 60.0,
        )

    def _repro_settings_changed(self, *_: object) -> None:
        self.engine.set_repro_settings(self._repro_settings())

    def _repro_toggled(self, on: bool) -> None:
        self.engine.set_repro_settings(self._repro_settings())
        if on:
            self.engine.start_repro()
        else:
            self.engine.stop_repro()

    def _open_repro_folder(self) -> None:
        """Show the recordings folder in the system file browser.

        The folder is made first: it does not exist until a session has
        written something, and a button that silently does nothing on a
        machine that has never recorded is the one failure nobody reports.
        """
        folder = self.engine.recording_dir
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.warning(
                self,
                "Open recording folder",
                f"Could not open {folder}.\n\n{error}",
            )
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(
                self,
                "Open recording folder",
                "Could not open a folder window. The files are in:"
                f"\n\n{folder}",
            )

    def _refresh_repro(self) -> None:
        """Say what it is doing, and take the button back up if it stopped.

        The recorder ends itself when it reaches its session limit, fills the
        disk or cannot open a file, so the button is driven from what the
        engine reports rather than from what was last clicked - the same rule
        as the raw IQ button, and for the same reason: a control claiming to
        be recording when it is not is worse than no control.
        """
        status = self.engine.repro
        if self.repro_button.isChecked() != status.enabled:
            self.repro_button.blockSignals(True)
            self.repro_button.setChecked(status.enabled)
            self.repro_button.blockSignals(False)

        parts: list[str] = []
        if status.enabled:
            if status.recording:
                parts.append(f"Recording {_duration(status.clip_seconds)}")
            else:
                parts.append("Waiting for a signal")
            if status.session_remaining is not None:
                parts.append(f"{_duration(status.session_remaining)} left")
        if status.clips:
            parts.append(f"{status.clips} files")
        if status.recording and status.radio_text:
            # What the station says it is playing, while it is being
            # recorded. Worth showing for its own sake, and it is also the
            # visible sign that the notes beside the file have something in
            # them for the song extractor to work from later.
            parts.append(f'Station sends "{_short(status.radio_text)}"')
        # A middle dot rather than a hyphen: a song title on this line
        # already contains " - ", and joining with the same thing makes the
        # artist and the count either side of it read as one phrase.
        text = " · ".join(parts)
        if status.message:
            text = f"{text}\n{status.message}" if text else status.message
        self.repro_status.setText(text)
        panel.set_row_visible(self.repro_status, bool(text))

    def _refresh_pager(self, frame: DisplayFrame) -> None:
        """Show what the pager receiver heard, and where it heard it.

        The frequency travels with the message rather than sitting in the
        heading, because the list outlives the channel: the dial position at
        the moment a page is put on screen is the one it was decoded from,
        since a retune resets the receiver before it can carry a page across.

        The pane is given its opening height when it first appears and never
        again. A splitter opens its panes at their size hints, and this one's
        contents arrive minutes after the window does - but re-stating the
        sizes on every frame would drag the handle back out from under
        anybody who had just moved it.
        """
        self.pager_log.update_state(frame.pager, frame.center_hz)
        shown = self.pager_log.isVisible()
        if shown == self._pager_shown:
            return
        self._pager_shown = shown
        if shown:
            total = max(1, sum(self._column.sizes()))
            height = min(PAGER_HEIGHT, total // 2)
            self._column.setSizes([total - height, height])

    def _refresh_trunk(self, frame: DisplayFrame) -> None:
        """Say so when the channel is a trunked system's control channel.

        Given the height it asks for when it first appears and left alone
        afterwards, for the reason `_refresh_pager` gives. Taken from the
        controls above it rather than from the pager log, whose height the
        reader may have chosen.
        """
        self.trunk_notice.update_state(frame.p25, frame.center_hz)
        shown = not self.trunk_notice.isHidden()
        if shown == self._trunk_shown:
            return
        self._trunk_shown = shown
        if shown:
            sizes = self._column.sizes()
            total = max(1, sum(sizes))
            height = min(self.trunk_notice.sizeHint().height(), total // 3)
            self._column.setSizes(
                [max(1, sizes[0] - height), sizes[1], height]
            )

    def _refresh_digital(self, frame: DisplayFrame) -> None:
        """Offer to set up the voice decoder on a digital channel that has none.

        Sized when it first appears, from the controls above it, as the
        control-channel notice is.
        """
        self.digital_notice.update_state(frame.dmr)
        shown = not self.digital_notice.isHidden()
        if shown == self._digital_shown:
            return
        self._digital_shown = shown
        if shown:
            sizes = self._column.sizes()
            total = max(1, sum(sizes))
            height = min(self.digital_notice.sizeHint().height(), total // 3)
            self._column.setSizes([max(1, sizes[0] - height), *sizes[1:3], height])

    def _dmr_slot_changed(self) -> None:
        self.engine.set_dmr_slot(self.dmr_slot.currentData())

    def _refresh_recording(self) -> None:
        """Follow the engine rather than assume the button is the truth.

        A recording stops itself when it reaches its size limit or the disk
        runs low, and a button left pressed after that would be the app
        claiming to be recording when it is not.

        Only raw IQ is driven from here now. Recording the *audio* is the
        Recording section's, which does it better than a button ever did -
        gated on the squelch, capped in two directions, and taken ahead of
        the volume control so a folder of files is not recorded at whatever
        the slider happened to be at.
        """
        status = self.engine.recording
        active = status.iq_path is not None
        if self.record_iq.isChecked() != active:
            self.record_iq.blockSignals(True)
            self.record_iq.setChecked(active)
            self.record_iq.blockSignals(False)

        if status.message:
            text = status.message
        elif active:
            text = f"Recording IQ: {status.iq_seconds:.0f} s"
        else:
            text = ""
        self.recording_status.setText(text)
        # Hidden rather than blank: an empty word-wrapping label still takes a
        # row, and a gap under the button reads as something missing. Through
        # the panel, so that saying there is something to show cannot reopen
        # a section the user has folded away.
        panel.set_row_visible(self.recording_status, bool(text))

    # -- bookmarks ---------------------------------------------------------

    def _bookmark_defaults(
        self, hz: float, program: int | None = None
    ) -> tuple[str, str]:
        """What a new bookmark here would be called, and the group it joins.

        HD2 and after carry their number, because the station's name is the
        main programme's: "KUOW HD2", not a second "KUOW". HD1 is the main
        programme, so it is the station's name alone.
        """
        band = bandplan.find(hz)
        # A station that has told us who it is names the bookmark better than
        # the band plan can: "KUOW" against "FM Radio". The callsign comes
        # first because it is the part that will still be true tomorrow - the
        # name field was reading "BBC News" when this was written.
        rds = self._station
        station = "" if rds is None else rds.callsign
        station = station or self._station_name
        # And where the station has not said, a named channel beats the band
        # it sits in: "Channel 16" against "Marine VHF", which is the group
        # this is about to be filed under anyway.
        channel = band.channel(hz) if band else None
        default = channel.name if channel is not None else (band.name if band else "")
        name = station or default
        if program and name:
            name = f"{name} {hd_label(program)}"
        return name, band.name if band else "General"

    def _bookmark_clicked(self) -> None:
        """Open the pop-up that names this frequency as it is saved.

        On a frequency already saved the same pop-up renames it or takes it
        out. The click has already toggled the button, so it is put back to
        what the list says first: the pop-up saves, not the click.
        """
        self._sync_save_button()
        hz = float(self.engine.center_hz)
        program = self._hd_heard()
        existing = self.bookmarks.find(hz, program=program or 0)
        name, group = self._bookmark_defaults(hz, program)
        fallback = name
        if existing is not None:
            name, group = existing.name, existing.group
        where = format_hz(hz)
        if program is not None:
            # The programme is said, HD1 too, so it is plain that this
            # bookmark will turn HD Radio on when it is recalled.
            where = f"{where} {hd_label(program)}"
        popup = BookmarkPopup(
            self,
            frequency=where,
            name=name,
            fallback=fallback,
            group=group,
            groups=self.bookmarks.groups,
            show_group=self.level >= Level.STANDARD,
            existing=existing is not None,
        )
        popup.saved.connect(lambda n, g: self._save_bookmark(hz, n, g, program))
        popup.removed.connect(lambda: self._remove_bookmark(hz, program))
        popup.finished.connect(lambda _result: self._bookmark_popup_closed(popup))
        self.bookmark_popup = popup
        popup.show_under(self.save_star)

    def _bookmark_popup_closed(self, popup: BookmarkPopup) -> None:
        # Only if it is still the open one: a pop-up's close can arrive
        # after the next one has opened.
        if self.bookmark_popup is popup:
            self.bookmark_popup = None

    def _save_bookmark(
        self, hz: float, name: str, group: str, program: int | None = None
    ) -> None:
        """Save this frequency under `name`, or rename the one already saved.

        What a new one saves is the mode and bandwidth being listened
        through, and the HD Radio programme if one is playing, so recalling
        it later hears it the same way. An existing one keeps how it was
        saved, its pin and its notes: the pop-up only names it. The one
        thing it learns is HD1, saved over a station first saved without
        HD, because that is the same station and the user asked for HD to
        be kept (2026-12-19).
        """
        existing = self.bookmarks.find(hz, program=program or 0)
        if existing is None:
            self.bookmarks.add(
                Bookmark(
                    name=name,
                    frequency_hz=int(hz),
                    mode=self.mode.currentData(),
                    bandwidth_hz=self.bandwidth.value() * 1000.0,
                    group=group or "General",
                    hd_program=program,
                )
            )
        else:
            changes: dict = {"name": name, "group": group or existing.group}
            if program is not None:
                changes["hd_program"] = program
            self.bookmarks.update(existing, **changes)
        self.bookmarks.save()
        self._sync_save_button()

    def _remove_bookmark(self, hz: float, program: int | None = None) -> None:
        existing = self.bookmarks.find(hz, program=program or 0)
        if existing is not None:
            self.bookmarks.remove(existing)
            self.bookmarks.save()
        self._sync_save_button()

    def _sync_save_button(self) -> None:
        """Say whether this frequency is saved.

        Also run once a second, because the list can change behind this
        screen's back - the Bookmarks page, or a scan saved on Discover. On
        HD2 it is HD2 that is asked about: a different station from HD1.
        """
        entry = self.bookmarks.find(
            self.engine.center_hz, program=self._hd_heard() or 0
        )
        saved = entry is not None
        self.save_star.setChecked(saved)
        self.save_star.set_texts(bookmark_texts(saved))
        if entry is None:
            tip = "Save this frequency to Bookmarks, with a name you choose."
        elif entry.name:
            tip = f'In your Bookmarks as "{entry.name}". Click to rename it or remove it.'
        else:
            tip = "In your Bookmarks. Click to rename it or remove it."
        self.save_star.setToolTip(hover_text(tip))

    def hold_mute(self, held: bool) -> None:
        """Mute the radio for the Recordings screen, and give it back after.

        That screen plays a recording to find where a song begins, and the
        air playing under it is two things at once. Muted through the Mute
        box rather than behind it, so this screen goes on saying what the
        speakers are doing, and given back only what was taken: somebody
        who had Mute ticked before is left with it ticked, and a Mute they
        unticked while the hold was on is theirs. Called on every page
        change by the window, so holding twice is once - a second call must
        not remember the mute it made as the user's own.
        """
        if held and not self._mute_held:
            self._mute_before_hold = self.mute.isChecked()
            self.mute.setChecked(True)
        elif not held and self._mute_held:
            if not self._mute_before_hold and self.mute.isChecked():
                self.mute.setChecked(False)
        self._mute_held = held

    # -- recently played ---------------------------------------------------

    def _record_visit(self, hz: float) -> None:
        """Tell the history where the radio has gone.

        Called from every path that tunes, with the mode and bandwidth read
        back off the controls rather than passed in - by this point they have
        been through the band plan, the classifier or a bookmark, and what is
        on screen is what the user will actually hear.
        """
        band = bandplan.find(hz)
        self.history.tune(
            hz,
            mode=self.mode.currentData(),
            bandwidth_hz=self.bandwidth.value() * 1000.0,
            group=band.name if band else "",
        )
        self._refresh_history_controls()

    def _go_back(self) -> None:
        previous = self.history.previous()
        if previous is not None:
            self._tune_to_visit(previous)

    def _recent_chosen(self, index: int) -> None:
        station = self.recent_list.itemData(index)
        if station is not None:
            self.tune_to(station.frequency_hz, station.mode, station.bandwidth_hz)
        # Back to the prompt whatever happened. Leaving the chosen station
        # showing would make the box read as "this is what is playing", which
        # it stops being the moment anyone touches the dial.
        self.recent_list.setCurrentIndex(0)

    def _tune_to_visit(self, visit: Visit) -> None:
        self.tune_to(visit.frequency_hz, visit.mode, visit.bandwidth_hz)

    def _refresh_history_controls(self) -> None:
        previous = self.history.previous()
        self.back_button.setEnabled(previous is not None)
        self.back_button.setText(
            f"Back to {previous.label}" if previous else "Back to the last station"
        )

        recent = self.history.recent(RECENT_SHOWN)
        signature = tuple((s.frequency_hz, s.label) for s in recent)
        if signature == self._recent_shown:
            return
        # Never while the list is open. Rebuilding a combo box under an open
        # popup closes it, and the history changes on its own timer - so this
        # would otherwise snatch the list shut as somebody read it.
        if self.recent_list.view().isVisible():
            return
        self._recent_shown = signature
        self.recent_list.blockSignals(True)
        self.recent_list.clear()
        self.recent_list.addItem(
            "Recently played..." if recent else "Nothing played yet", None
        )
        for station in recent:
            self.recent_list.addItem(station.label, station)
        self.recent_list.setCurrentIndex(0)
        self.recent_list.blockSignals(False)
        self.recent_list.setEnabled(bool(recent))

    def _update_band_label(self, hz: float) -> None:
        name, info = band_headline(hz, self.level)
        self.band_name.setText(name)
        self.band_info.setText(info)

    # -- refresh -----------------------------------------------------------

    def start(self) -> None:
        self._update_band_label(self.engine.center_hz)
        if not self._started:
            # Only on the very first start. This runs again every time the
            # user comes back from the discovery screen, and forcing the band
            # defaults each time would quietly throw away both a deliberate
            # mode choice and the one the classifier just made.
            self._started = True
            self._apply_band_defaults(self.engine.center_hz, force=True)
        # The band defaults can change the window without going through the
        # drop-down, which then said 2.40 MS/s over a radio running at 240 kS/s
        # on the AM band (2026-12-18).
        self._sync_sample_rate()
        self._sync_gain()
        self._sync_save_button()
        # The Trunked screen may have set the voice decoder up, or taken it
        # away, while this screen was out of sight.
        self.digital_notice.refresh()
        # The radio has been on this frequency all along - the user has only
        # come back to watching it - so this opens a visit rather than
        # continuing one, and a station listened to across two trips to the
        # Discover screen is counted once by `History.tune`'s tolerance test.
        self._record_visit(self.engine.center_hz)
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        # Accrue what this stretch was worth, but do not close the visit: the
        # radio is still playing and the user may be back in two seconds.
        # `MAX_TICK_SECONDS` is what stops the time spent away being counted.
        self.history.update()

    def _sync_gain(self) -> None:
        """Show what the engine actually picked, if it has picked again.

        Compared by identity rather than value: `choose_gain` replaces the
        whole `GainChoice`, so this fires exactly when a new measurement lands
        and never while the user is turning the control themselves.
        """
        choice = self.engine.gain
        if choice is None or choice is self._shown_gain:
            return
        self._shown_gain = choice
        self.gain.blockSignals(True)
        self.gain.setValue(choice.gain_db)
        self.gain.blockSignals(False)

    def _tick(self) -> None:
        frame = self.engine.latest()
        if frame is None:
            return
        self._frames += 1
        self._sync_gain()

        self.meter.set_level(frame.channel_power_dbfs, frame.squelch_open)
        self.spectrum.update_spectrum(
            frame.spectrum_db, frame.center_hz, frame.sample_rate
        )
        self.spectrum.set_passband(frame.center_hz, frame.bandwidth_hz)
        self.waterfall.push(frame.spectrum_db, frame.center_hz, frame.sample_rate)
        self.waterfall.set_tuned(frame.center_hz)
        self._sync_view(frame)

        if not self._auto_ranged:
            # One automatic fit on the first real frame, so the display opens
            # showing signal rather than an empty rectangle the user has to
            # calibrate themselves.
            self._auto_ranged = True
            visible = self._visible(frame)
            self.spectrum.auto_range(visible)
            self._fit_waterfall_range(visible)

        if self._frames % SLOW_TICK == 0:
            self._refresh_hd(frame)
            self._refresh_recording()
            self._refresh_repro()
            self._update_status(frame)
            self._refresh_pager(frame)
            self._refresh_trunk(frame)
            self._refresh_digital(frame)
            # Both can be changed from elsewhere: the window by the engine's
            # own guard, the saved list by its window or by Discover.
            self._sync_sample_rate()
            self._sync_save_button()
            # After `_update_status`, which is where `_station_name` is set
            # from whichever decoder found it. A name read off the air is
            # what turns "94.9 MHz" in the recent list into "KUOW".
            self.history.name(self._station_name)
            self.history.update()
            self._refresh_history_controls()

    def _sync_view(self, frame: DisplayFrame) -> None:
        """Keep the ribbon over the same stretch of dial as the two panes.

        Also re-centres the pan whenever the radio moves. A view offset is a
        fraction of the window, so it survives a retune arithmetically - and
        would then be pointing a zoomed pane several channels away from the
        station the user has just asked to listen to, because the window has
        moved under it. Zoom is a standing preference and stays; where the
        user had panned to was about the old window and does not.
        """
        if frame.center_hz != self._view_center_hz:
            self._view_center_hz = frame.center_hz
            if self._view.offset:
                self._set_view(viewspan.View(self._view.zoom, 0.0))
        low, high = viewspan.span(frame.center_hz, frame.sample_rate, self._view)
        self.ribbon.set_span(low, high, frame.center_hz)

    def _view_changed(self, zoom: float, offset: float) -> None:
        """A pane was dragged or scrolled. Put the others where it is."""
        self._set_view(viewspan.View(zoom, offset))

    def _set_view(self, view: viewspan.View) -> None:
        self._view = viewspan.clamped(*view)
        self.spectrum.set_view(*self._view)
        self.waterfall.set_view(*self._view)
        self._sync_zoom_control()

    def _sync_zoom_control(self) -> None:
        """Show the wheel's answer on the slider, without answering it back."""
        value = viewspan.slider_for_zoom(self._view.zoom)
        if value == self.zoom.value():
            return
        self.zoom.blockSignals(True)
        self.zoom.setValue(value)
        self.zoom.blockSignals(False)

    def _zoom_changed(self) -> None:
        """The slider zooms about the middle of what is on screen.

        Not about the tuned frequency: at 8x on a panned view the user is
        looking somewhere else deliberately, and a slider that dragged the
        view back to the middle of the window would undo the pan every time
        it was touched.
        """
        zoom = viewspan.zoom_for_slider(self.zoom.value())
        self._set_view(viewspan.zoomed(self._view, zoom / self._view.zoom))

    def _update_status(self, frame: DisplayFrame) -> None:
        parts = [
            f"buffer {frame.audio_latency_s * 1000:.0f} ms",
            f"underruns {frame.underruns}",
            f"overruns {frame.ring_overruns}",
        ]
        if self.engine.audio.agc_enabled:
            parts.append(f"AGC {frame.agc_gain_db:+.0f} dB")
        if self.engine.front.noise_blanker:
            parts.append(f"blanked {self.engine.front.blanked_samples}")
        if frame.stereo and frame.stereo_blend < 0.99:
            # Only while it is doing something. A permanent "stereo 100%" is
            # a number nobody reads, and its absence is then no longer the
            # signal that something changed.
            parts.append(f"stereo {frame.stereo_blend * 100:.0f}%")
        hd = frame.hd
        if hd is not None:
            # MER and BER are for the carrier as a whole, not for the
            # programme being listened to - nrsc5 filters the title and the
            # bit rate but not these. Below about 9 dB of MER the audio
            # starts dropping out, which makes it the number worth watching.
            parts.append("HD sync" if hd.synced else "HD searching")
            if hd.mer_db is not None:
                parts.append(f"MER {hd.mer_db:.0f} dB")
            if hd.ber is not None:
                parts.append(f"BER {hd.ber:.1e}")
            if hd.bit_rate_kbps is not None:
                parts.append(f"{hd.bit_rate_kbps:.0f} kbps")
        self.status.setText("   ".join(parts))
        self._update_station(frame)
        self.imbalance_readout.setText(
            f"Measured imbalance: {self.engine.front.imbalance.summary}"
            if self.engine.front.iq_balance
            else ""
        )

    def _update_station(self, frame: DisplayFrame) -> None:
        """Hand the station panel what this frame knows about the station.

        Everything about what to say lives in `station_info`, which is a plain
        function over the decoder state and is tested without a window. What is
        left here is the one thing that needs the picture as well as the
        decoders - whether the sidebands of an HD broadcast are visible on a
        station nothing is currently decoding - and the bookkeeping the rest of
        this view does with the name.
        """
        sidebands, summary = self._hd_sidebands(frame)
        info = station_info(
            frame.rds,
            frame.hd,
            self.level,
            stereo=frame.stereo,
            stereo_blend=frame.stereo_blend,
            hd_sidebands=sidebands,
            hd_summary=summary,
            dmr=frame.dmr,
            voice_installed=self.digital_notice.installer.state.installed is not None,
        )
        self.station.set_info(info)
        self.station.setVisible(info.present)
        # Held for the sake of a bookmark saved later, which wants a callsign
        # in preference to a name that may be scrolling a song title.
        self._station = frame.rds
        if info.name:
            self._station_name = info.name

    def _hd_sidebands(self, frame: DisplayFrame) -> tuple[bool, str]:
        """Whether this station also carries HD, read off the spectrum.

        Only meaningful on FM broadcast, and only when the sweep window
        actually reaches past the sidebands - `detect_hd_radio` refuses rather
        than guessing, and a refusal is not a reason to bother the user. Not
        asked at all during a session: a running decoder is better evidence
        than any measurement of the picture, and the panel says so differently.
        """
        hd = frame.hd
        if hd is not None and hd.running:
            return False, ""
        band = bandplan.find(frame.center_hz)
        if band is None or band.mode != "wfm":
            return False, ""
        try:
            result = detect_hd_radio(frame.spectrum_db, frame.bin_width_hz)
        except ValueError:
            return False, ""
        return result.present, result.summary if result.present else ""

    def _fit_waterfall_range(self, spectrum_db: np.ndarray) -> None:
        floor = float(np.percentile(spectrum_db, 30)) - 4.0
        ceiling = float(np.max(spectrum_db)) + 4.0
        self.range_floor.blockSignals(True)
        self.range_ceiling.blockSignals(True)
        # The limits the two boxes hold against each other are about stepping
        # one of them past the other. A measurement of the band is neither,
        # and both ends of it can be well above where the old pair sat - so
        # the limits are opened first and re-derived after, rather than
        # silently clamping a fit to the last hand-set floor.
        self.range_floor.setMaximum(RANGE_LIMITS_DB[1])
        self.range_ceiling.setMinimum(RANGE_LIMITS_DB[0])
        self.range_floor.setValue(floor)
        self.range_ceiling.setValue(ceiling)
        self._constrain_range()
        self.range_floor.blockSignals(False)
        self.range_ceiling.blockSignals(False)
        self.waterfall.set_range(floor, ceiling)


__all__ = ["ListenView"]
