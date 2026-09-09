"""What the station says about itself, gathered into one panel.

Broadcast radio is the one place on the dial where the transmitter tells you
who it is. RDS carries a name, a callsign, a programme type and a scrolling
line of text; HD Radio carries the same things over a channel with a checkword
on it, plus the artist and title of what is playing. Until now all of that
arrived on the listening screen as two anonymous lines under the band
description, with the HD and stereo flags floating beside the band name -
which put the most interesting thing the receiver knows in the least
interesting place on the screen.

This is that information as a panel of its own, beside the band. Four claims
it makes are worth stating, because each is a rule the rest of the app already
follows:

**Where the name came from is part of the answer.** The source reads RDS or
HD Radio and is the way in to the article about it, for the same reason a
Discover card says why it thinks what it thinks. A name that appeared from
nowhere is a name the reader has no way to judge.

**Who the station is, is one line.** The source, the name, the programme type
and the callsign are one sentence about one transmitter, so they are set in
one size on one line and the second line is left for what is being broadcast
right now. Two lines is also the whole panel: it sits above the spectrum, so
every row it keeps is a row of waterfall somebody does not get.

**A badge means what it says or it is not drawn, and it stays long enough to
be read.** STEREO is lit from what reached the sound card, not from the pilot,
so switching on audio noise reduction - which mixes the channels together -
puts it out. MONO is a badge of its own rather than the absence of STEREO,
because a station faded all the way to mono by the blend is something that
happened, not something missing. A hollow HD badge is a station that carries
HD and is not playing it; a filled one names the programme being decoded. And
because these are measured per frame and painted thirty times a second, a flag
on a marginal station would otherwise strobe - so `BadgeHold` gives every
badge a minimum time on screen.

**Nothing is invented to fill the panel.** A station too weak to decode looks
exactly like one that sends nothing, so the panel says what it is listening
for rather than guessing, and a mode that carries no station data at all gets
no panel instead of an empty one. `station_info` is a plain function over a
frame's decoder state, and `BadgeHold` is a plain object over an injectable
clock; both are tested without a window, and the widget only paints what they
return.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from PySide6.QtCore import Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...decode.hdradio import HdState
from ...decode.rds import RdsState
from ...dsp.stereo import BLEND_MONO_FLOOR
from ..levels import Level
from .help import HelpLabel, label_for
from .icons import glyph

# The separator between the parts of the identity line. Wide enough to read as
# a separator rather than as punctuation inside one of the parts, which matters
# because a programme type and a callsign are both short.
JOIN = "   \N{MIDDLE DOT}   "

# Badge kinds, which are also object names in the stylesheet - so a new kind is
# a constant here and a rule there and nothing else.
BADGE_HD = "badgeHd"
BADGE_HD_IDLE = "badgeHdIdle"
BADGE_STEREO = "badgeStereo"
BADGE_MONO = "badgeMono"
BADGE_TRAFFIC = "badgeTraffic"

# What each badge is *about*, as opposed to what it currently says. STEREO and
# MONO are two answers to one question and must never be on screen together,
# and a filled HD badge replaces a hollow one rather than joining it - so the
# panel keeps one slot per question and the badges compete for it.
SLOT_HD = "hd"
SLOT_STEREO = "stereo"
SLOT_TRAFFIC = "traffic"

# Left to right, in the order they are worth reading: what is being decoded,
# then how it sounds, then what is happening this minute.
SLOT_ORDER = (SLOT_HD, SLOT_STEREO, SLOT_TRAFFIC)

# How long a badge keeps its place. Both a floor on how briefly one can appear
# and a delay on it going away, because the measurements behind them are made
# per frame and painted thirty times a second: a station sitting on the edge of
# the stereo threshold would otherwise flicker its badge faster than anybody
# could read it, which looks like a fault in the app rather than a marginal
# signal. Two seconds is long enough to read a word and short enough that a
# real change still feels like a consequence of the last thing the user did.
HOLD_SECONDS = 2.0

# Which article the source opens. Both exist; the pairing is checked in
# `tests/test_widgets.py` rather than assumed, because a renamed slug would
# leave the word looking perfectly normal and quietly stop offering anything -
# the same failure `tests/test_learn.py` guards the control panel against.
TOPIC_RDS = "rds"
TOPIC_HD = "hd-radio"

# What the source says at Simple. The acronym is the searchable word and it is
# what the control that switches this on is called, but neither is any use to
# somebody who has not met it yet, so the plain word comes first and the name
# for it arrives with the rest of Standard.
PLAIN_CAPTION = "Station"

# One size for the whole identity line. The name is told apart by colour and
# weight rather than by being set larger, because a 16 px name beside a 12 px
# programme type is two lines of type sharing a line of space - the ragged look
# this panel was reshaped to get rid of.
PANEL_STYLE = """
QFrame#stationCard {
    background: #10151c; border: 1px solid #1d232b; border-radius: 6px;
}
QLabel#stationCardCaption { color: #8b98a5; font-size: 13px; }
QLabel#stationCardName { color: #5ad1ff; font-size: 13px; font-weight: 600; }
QLabel#stationCardName[waiting="true"] {
    color: #6d7b89; font-weight: 400; font-style: italic;
}
QLabel#stationCardDetail { color: #8b98a5; font-size: 13px; }
QLabel#stationCardText { color: #e6edf3; font-size: 12px; }
QLabel#badgeHd {
    color: #0b0e13; background: #5ad1ff; border: 1px solid #5ad1ff;
    border-radius: 3px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeHdIdle {
    color: #5ad1ff; background: transparent; border: 1px solid #2f5a6d;
    border-radius: 3px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeStereo {
    color: #0b0e13; background: #7ee081; border: 1px solid #7ee081;
    border-radius: 3px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeMono {
    color: #8b98a5; background: transparent; border: 1px solid #3d4650;
    border-radius: 3px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeTraffic {
    color: #0b0e13; background: #c9a33a; border: 1px solid #c9a33a;
    border-radius: 3px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
"""


@dataclass(frozen=True)
class Badge:
    """One of the small upper-case flags along the top of the panel.

    `slot` is the question the badge answers rather than the answer it gives,
    which is what lets STEREO be replaced by MONO in place instead of the two
    of them appearing side by side.
    """

    text: str
    kind: str
    slot: str
    tip: str = ""


@dataclass(frozen=True)
class StationInfo:
    """Everything the panel should say, worked out from one frame.

    `name` and `waiting` are alternatives and share a place on the identity
    line: a panel with no name yet says what it is listening for where the
    name will appear, so the line neither goes blank nor claims a name it has
    not decoded. `detail` and `quality` are kept apart because one is about
    the station and the other about how well it is being received, and only
    the second is level-gated - the panel sets them on one line.
    """

    name: str = ""
    caption: str = ""
    topic: str = ""
    detail: str = ""
    text: str = ""
    song: bool = False
    waiting: str = ""
    quality: str = ""
    badges: tuple[Badge, ...] = field(default_factory=tuple)

    @property
    def present(self) -> bool:
        """Whether there is any reason to put the panel on screen at all.

        A mode that carries no station data - single sideband, an airband
        channel, a pager frequency - gets no panel rather than an empty one,
        on the same argument as the pager log: a box that appears everywhere
        and says nothing teaches the reader to stop looking at it.
        """
        return bool(
            self.name or self.detail or self.text or self.waiting or self.badges
        )


def hd_badge(
    hd: HdState | None, sidebands: bool = False, summary: str = ""
) -> Badge | None:
    """The HD flag: what is being decoded, or what is merely on offer.

    Two different claims, drawn differently. A running session is better
    evidence than any measurement of the picture - the sidebands are not
    merely present, they are being decoded - and it names the subchannel,
    which is the only place on screen that says which of a station's
    programmes is playing. Sidebands seen in the spectrum with nothing
    decoding them are an invitation, so that badge is hollow.
    """
    if hd is not None and hd.running:
        if hd.playing:
            return Badge(
                hd.label,
                BADGE_HD,
                SLOT_HD,
                f"Playing the digital {hd.label} programme.",
            )
        return Badge("HD", BADGE_HD, SLOT_HD, "Looking for the digital signal.")
    if sidebands:
        tip = "This station also carries HD Radio - switch it on to hear it."
        return Badge(
            "HD", BADGE_HD_IDLE, SLOT_HD, f"{summary}\n{tip}" if summary else tip
        )
    return None


def stereo_badge(stereo: bool, blend: float = 1.0) -> Badge | None:
    """The stereo flag, read from the audio rather than from the pilot.

    Lit from what reached the sound card on purpose: audio noise reduction
    mixes the two channels together, and a badge still saying STEREO at that
    point would be a lie the listener has no way of catching.

    Fully blended is reported as mono rather than as stereo with nothing in
    it, which is the answer `dsp/stereo.py` gives itself - hence the shared
    floor rather than a threshold invented here.
    """
    if stereo:
        if blend < 1.0:
            return Badge(
                "STEREO",
                BADGE_STEREO,
                SLOT_STEREO,
                "Stereo, partly faded towards mono: "
                f"{blend * 100:.0f}% of the difference between the two channels "
                "is getting through, because the station is weak.",
            )
        return Badge(
            "STEREO",
            BADGE_STEREO,
            SLOT_STEREO,
            "The two channels are different - this is a stereo broadcast.",
        )
    if blend < BLEND_MONO_FLOOR:
        return Badge(
            "MONO",
            BADGE_MONO,
            SLOT_STEREO,
            "Faded all the way to mono: at this signal strength the difference "
            "between the two channels would be mostly hiss.",
        )
    return None


def traffic_badge(rds: RdsState | None) -> Badge | None:
    """A traffic announcement happening right now.

    Promoted out of the detail line into a badge because it is the one thing
    RDS says that is about this minute rather than about the station.
    """
    if rds is not None and rds.traffic_announcement:
        return Badge(
            "TRAFFIC",
            BADGE_TRAFFIC,
            SLOT_TRAFFIC,
            "A traffic announcement is on air right now.",
        )
    return None


def caption_for(source: str, level: Level) -> str:
    """What the identity line opens with.

    The source is named from Standard upwards, in the same words the control
    that switches it on uses, so that somebody who has seen "Read station
    names (RDS)" in the column can tell that this is the same thing arriving.
    """
    if not source or level < Level.STANDARD:
        return PLAIN_CAPTION
    return source


def station_info(
    rds: RdsState | None,
    hd: HdState | None,
    level: Level = Level.SIMPLE,
    *,
    stereo: bool = False,
    stereo_blend: float = 1.0,
    hd_sidebands: bool = False,
    hd_summary: str = "",
) -> StationInfo:
    """What the panel should say about the station being listened to.

    The digital signal wins where there is one. It is the same station saying
    the same things over a channel with a checkword on it, and during an HD
    session the analog receiver is not running at all - so anything RDS had to
    say is minutes old.
    """
    badges = tuple(
        badge
        for badge in (
            hd_badge(hd, hd_sidebands, hd_summary),
            stereo_badge(stereo, stereo_blend),
            traffic_badge(rds),
        )
        if badge is not None
    )
    if hd is not None and hd.running:
        return _from_hd(hd, level, badges)
    if rds is not None:
        return _from_rds(rds, level, badges)
    return StationInfo(caption=caption_for("", level), badges=badges)


def _from_hd(hd: HdState, level: Level, badges: tuple[Badge, ...]) -> StationInfo:
    """The panel during an HD session.

    The track is the one line on this screen that is a *tagged* artist and
    title rather than a string somebody has to read, so it is the only text
    the panel is willing to put a musical note against.
    """
    text = hd.track
    song = bool(text)
    if not text:
        text = hd.slogan.strip()
    parts = [hd.genre.strip()]
    if song and level >= Level.STANDARD:
        parts.append(hd.album.strip())
    waiting = ""
    if not hd.name and not text:
        waiting = (
            "Reading the station's name..."
            if hd.synced
            else "Finding the digital signal..."
        )
    return StationInfo(
        name=hd.name,
        caption=caption_for("HD Radio", level),
        topic=TOPIC_HD,
        detail=JOIN.join(part for part in parts if part),
        text=text,
        song=song,
        waiting=waiting,
        badges=badges,
    )


def _from_rds(rds: RdsState, level: Level, badges: tuple[Badge, ...]) -> StationInfo:
    """The panel on an ordinary FM station.

    RadioText gets no musical note however much it looks like a song title. A
    slogan is shaped exactly like one, and `decode/songtag.py` can only tell
    the two apart from how long each has been on the air - a judgement this
    panel is in no position to make and should not fake.
    """
    name = rds.name
    parts = []
    if rds.pty_name:
        parts.append(rds.pty_name)
    if level >= Level.STANDARD and rds.callsign and rds.callsign != name:
        parts.append(rds.callsign)
    if level >= Level.STANDARD and rds.traffic_program and not rds.traffic_announcement:
        parts.append("Carries traffic news")
    text = rds.text.strip()
    waiting = ""
    if not name and not text:
        waiting = (
            "Reading the station's name..."
            if rds.groups
            else "Listening for the station's name..."
        )
    quality = ""
    if level >= Level.EXPERT and rds.groups:
        identifier = "" if rds.pi is None else f"PI {rds.pi:04X}{JOIN}"
        quality = (
            f"{identifier}{rds.groups} groups{JOIN}"
            f"{rds.quality * 100:.0f}% of blocks intact"
        )
    return StationInfo(
        name=name,
        caption=caption_for("RDS", level),
        topic=TOPIC_RDS,
        detail=JOIN.join(parts),
        text=text,
        waiting=waiting,
        quality=quality,
        badges=badges,
    )


class BadgeHold:
    """How long a flag keeps its place, so the row stops flickering.

    Every badge on this panel is a per-frame measurement painted thirty times
    a second, and two of them sit on a threshold: the stereo pilot on a fringe
    station crosses it several times a second, and the HD sidebands come and
    go with the same fading that put them there. Followed exactly, the badges
    strobe - which reads as the app being broken rather than as the signal
    being marginal, and is unreadable either way.

    So each slot's badge gets `hold` seconds of tenure. It cannot be taken
    away before then, and it cannot be replaced by a different answer to the
    same question before then; once it has served its time, it goes as soon as
    the measurement stops reporting it. A real change of station - a retune,
    an HD session starting - clears the panel, so nothing is ever held over
    from a different transmitter.

    Pure and clock-injected on purpose: the whole point is behaviour over
    time, which no screenshot can check.
    """

    def __init__(
        self,
        hold: float = HOLD_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._hold = hold
        self._clock = clock
        self._shown: dict[str, Badge] = {}
        self._until: dict[str, float] = {}

    def clear(self) -> None:
        """Forget everything - a retune is a different transmitter."""
        self._shown.clear()
        self._until.clear()

    def update(
        self, badges: Iterable[Badge], now: float | None = None
    ) -> tuple[Badge, ...]:
        """Take this frame's badges; give back the ones to draw."""
        moment = self._clock() if now is None else now
        incoming = {badge.slot: badge for badge in badges}
        for slot, badge in incoming.items():
            shown = self._shown.get(slot)
            if shown is None or shown.text == badge.text:
                # An empty slot fills at once, and a badge still being reported
                # keeps its tenure renewed - so the delay is only ever spent on
                # something going away or changing its mind.
                self._shown[slot] = badge
                self._until[slot] = moment + self._hold
            elif moment >= self._until[slot]:
                self._shown[slot] = badge
                self._until[slot] = moment + self._hold
        for slot in [slot for slot in self._shown if slot not in incoming]:
            if moment >= self._until[slot]:
                del self._shown[slot]
                del self._until[slot]
        return tuple(self._shown[slot] for slot in SLOT_ORDER if slot in self._shown)


class _Elided(QLabel):
    """A one-line label that shortens itself rather than widening the panel.

    RadioText is sixty-four characters and this panel shares the top of the
    screen with a meter and a band description, so the honest options are to
    wrap - which moves the spectrum down the screen every time a station
    changes its message - or to elide. The whole string stays in the tooltip,
    so nothing is actually lost.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def set_full_text(self, text: str) -> None:
        if text == self._full:
            return
        self._full = text
        self.setToolTip(text.strip())
        self._paint()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._paint()

    def _paint(self) -> None:
        # Measured off the polished widget, because the size that decides it
        # is in the stylesheet at the top of this file, not in the font this
        # label was born with.
        self.ensurePolished()
        metrics = QFontMetrics(self.font())
        self.setText(
            metrics.elidedText(self._full, Qt.TextElideMode.ElideRight, self.width())
        )


class StationPanel(QFrame):
    """The station's own account of itself, beside the band it sits in.

    Two lines: who this is, then what it is playing. The first is built from
    three labels rather than one, because the source is a link into the Learn
    tab and the name is the part worth finding at a glance - but they are set
    in one size, so it reads as the single sentence it is.
    """

    helpRequested = QtSignal(str)

    def __init__(
        self, level: Level = Level.SIMPLE, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.level = level
        # The last name actually decoded. Held rather than re-read from every
        # frame because RDS publishes a name only once a whole pass of it has
        # arrived, so the field is empty in between and a panel following it
        # exactly would blink the station's name off twice a minute.
        self._name = ""
        self._hold = BadgeHold()
        self._badges: dict[str, QLabel] = {}
        self._caption: QLabel | None = None
        self._caption_key: tuple[str, str] = ("", "")
        self._build()
        self.set_level(level)
        self.set_info(StationInfo())

    # -- construction ------------------------------------------------------

    def _build(self) -> None:
        self.setObjectName("stationCard")
        self.setStyleSheet(PANEL_STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 6, 10, 6)
        outer.setSpacing(2)

        # The source, the name, what kind of station it is and the badges all
        # share one row. The gaps between the first three are the separator
        # inside the text rather than spacing in the layout, so the line reads
        # as one sentence even though it is three widgets.
        head = QHBoxLayout()
        head.setSpacing(0)
        self._caption_slot = QHBoxLayout()
        self._caption_slot.setContentsMargins(0, 0, 0, 0)
        head.addLayout(self._caption_slot)

        self.name = QLabel("")
        self.name.setObjectName("stationCardName")
        self.name.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        head.addWidget(self.name)

        # The part that gives way when the panel is narrow. The name answers
        # "what am I listening to" and the programme type refines it, so it is
        # the refinement that gets shortened.
        self.detail = _Elided()
        self.detail.setObjectName("stationCardDetail")
        head.addWidget(self.detail, 1)

        self._badge_row = QHBoxLayout()
        self._badge_row.setContentsMargins(8, 0, 0, 0)
        self._badge_row.setSpacing(4)
        # One label per question, made once and then only relabelled. Rebuilt
        # widgets were the other half of the flicker: a badge whose tooltip
        # carries the blend percentage changes on nearly every frame, and
        # tearing the label down to say so made it blink.
        for slot in SLOT_ORDER:
            label = QLabel("")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setVisible(False)
            # Centred in the row rather than filling it: a badge stretched to
            # the height of the station's name is a block of colour, not a
            # flag beside one.
            self._badge_row.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
            self._badges[slot] = label
        head.addLayout(self._badge_row)
        outer.addLayout(head)

        self.text = _Elided()
        self.text.setObjectName("stationCardText")
        outer.addWidget(self.text)

        # Measured off the polished label rather than declared, because the
        # size that decides it is in the stylesheet at the top of this file
        # and a number repeated here would drift away from it silently. The
        # waiting sentence is set in the same size as a name now, so this only
        # has to stop the row collapsing when the panel is holding neither.
        self.name.ensurePolished()
        self.name.setMinimumHeight(QFontMetrics(self.name.font()).height())

    # -- levels ------------------------------------------------------------

    def set_level(self, level: Level) -> None:
        """Take the new level.

        Nothing is shown or hidden here. What a level changes is what
        `station_info` puts in the strings - the source, the callsign, the
        engineering figures - and the view re-asks it and paints the answer,
        so there is no second copy of that rule in the widget.
        """
        self.level = level

    # -- painting ----------------------------------------------------------

    def clear(self) -> None:
        """Forget the station - a retune is a different transmitter."""
        self._name = ""
        self._hold.clear()
        self.set_info(StationInfo())

    def set_info(self, info: StationInfo) -> None:
        """Paint one `StationInfo`. Updated rather than rebuilt.

        Only the source is ever torn down and made again, and only when what
        it says has actually changed: everything else is a label whose text
        moves under it, because a panel rebuilt on every tick would take away
        a tooltip the reader was in the middle of - and, in the case of the
        badges, would flicker.

        No row is ever hidden for being empty, which is the opposite of what
        the two lines this replaced did. They sat in the vertical run of the
        header, so an empty one had to go or it pushed the spectrum down the
        screen; this panel sits beside the band instead, and a row that came
        and went as a station published its programme type would move the
        whole display by a line every time.
        """
        if info.name:
            self._name = info.name
        name = info.name or self._name
        self.name.setText(f"{JOIN}{name or info.waiting}")
        self._mark_waiting(not name and bool(info.waiting))
        # How well the subcarrier is being read joins the end of the same
        # sentence rather than taking a third line. It only exists at Expert,
        # it is the least of what is on the line, and it is therefore also the
        # first thing elided away when the panel is narrow.
        detail = JOIN.join(part for part in (info.detail, info.quality) if part)
        self.detail.set_full_text(f"{JOIN}{detail}" if detail else "")
        self.text.set_full_text(
            f"{glyph('music')}  {info.text}" if info.song and info.text else info.text
        )
        self._set_caption(info.caption or PLAIN_CAPTION, info.topic or TOPIC_RDS)
        self._set_badges(self._hold.update(info.badges))

    def _mark_waiting(self, waiting: bool) -> None:
        """Swap the name line between a station name and a sentence about one.

        A dynamic property rather than a second label, so there is exactly one
        place a name can appear and no way for the two of them to be on screen
        together.
        """
        if self.name.property("waiting") == waiting:
            return
        self.name.setProperty("waiting", waiting)
        self.name.style().unpolish(self.name)
        self.name.style().polish(self.name)

    def _set_caption(self, text: str, topic: str) -> None:
        """The source at the head of the line, and the way in to the article.

        Rebuilt rather than relabelled because `HelpLabel` binds its topic at
        construction, and the topic really does change: an HD session and an
        RDS one are two different explanations of where the name came from.

        Upper-cased here rather than by the font, because `HelpLabel` draws
        rich text and the reliable way to be sure of the result is to hand it
        the characters it is going to paint.
        """
        if self._caption_key == (text, topic) and self._caption is not None:
            return
        self._caption_key = (text, topic)
        if self._caption is not None:
            self._caption_slot.removeWidget(self._caption)
            self._caption.setParent(None)
            self._caption.deleteLater()
        caption = label_for(text.upper(), topic)
        caption.setObjectName("stationCardCaption")
        caption.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        if isinstance(caption, HelpLabel):
            caption.helpRequested.connect(self.helpRequested.emit)
        self._caption_slot.addWidget(caption)
        self._caption = caption

    def _set_badges(self, badges: tuple[Badge, ...]) -> None:
        """Relabel the three slots. Nothing here is created or destroyed."""
        shown = {badge.slot: badge for badge in badges}
        for slot, label in self._badges.items():
            badge = shown.get(slot)
            if badge is None:
                label.setVisible(False)
                continue
            if label.objectName() != badge.kind:
                # A different answer to the same question - STEREO for MONO, a
                # filled HD badge for a hollow one - is a different rule in the
                # stylesheet, and only a repolish applies it.
                label.setObjectName(badge.kind)
                label.style().unpolish(label)
                label.style().polish(label)
            if label.text() != badge.text:
                label.setText(badge.text)
            label.setToolTip(badge.tip)
            label.setVisible(True)


__all__ = [
    "BADGE_HD",
    "BADGE_HD_IDLE",
    "BADGE_MONO",
    "BADGE_STEREO",
    "BADGE_TRAFFIC",
    "HOLD_SECONDS",
    "JOIN",
    "PLAIN_CAPTION",
    "SLOT_HD",
    "SLOT_ORDER",
    "SLOT_STEREO",
    "SLOT_TRAFFIC",
    "TOPIC_HD",
    "TOPIC_RDS",
    "Badge",
    "BadgeHold",
    "StationInfo",
    "StationPanel",
    "caption_for",
    "hd_badge",
    "station_info",
    "stereo_badge",
    "traffic_badge",
]
