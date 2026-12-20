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

from ...decode.dmr import CAPACITY_PLUS, CONNECT_PLUS, DIRECT, RADIO, TIER_III
from ...decode.dmrvoice import DmrStatus
from ...decode.hdradio import HdState
from ...decode.rds import RdsState
from ...dsp.stereo import BLEND_MONO_FLOOR
from ..levels import Level
from ..theme import hover_text, qss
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
BADGE_DIGITAL = "badgeDigital"
BADGE_DIGITAL_IDLE = "badgeDigitalIdle"

# What each badge is *about*, as opposed to what it currently says. STEREO and
# MONO are two answers to one question and must never be on screen together,
# and a filled HD badge replaces a hollow one rather than joining it - so the
# panel keeps one slot per question and the badges compete for it.
SLOT_HD = "hd"
SLOT_STEREO = "stereo"
SLOT_TRAFFIC = "traffic"
SLOT_DIGITAL = "digital"

# Left to right, in the order they are worth reading: what is being decoded,
# then how it sounds, then what is happening this minute. A digital radio
# channel is the first question too, and never on the same channel as HD.
SLOT_ORDER = (SLOT_DIGITAL, SLOT_HD, SLOT_STEREO, SLOT_TRAFFIC)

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
TOPIC_DIGITAL = "digital-voice"
TOPIC_SLOTS = "dmr-slots"

# What the source says at Simple. The acronym is the searchable word and it is
# what the control that switches this on is called, but neither is any use to
# somebody who has not met it yet, so the plain word comes first and the name
# for it arrives with the rest of Standard.
PLAIN_CAPTION = "Station"

# One size for the whole identity line. The name is told apart by colour and
# weight rather than by being set larger, because a 16 px name beside a 12 px
# programme type is two lines of type sharing a line of space - the ragged look
# this panel was reshaped to get rid of.
PANEL_STYLE = qss("""
QFrame#stationCard {
    background: @surface; border: 1px solid @line; border-radius: 10px;
}
QLabel#stationCardCaption { color: @text-2; font-size: 13px; }
QLabel#stationCardName { color: @accent-text; font-size: 13px; font-weight: 600; }
QLabel#stationCardName[waiting="true"] {
    color: @text-3; font-weight: 400; font-style: italic;
}
QLabel#stationCardDetail { color: @text-2; font-size: 13px; }
QLabel#stationCardText { color: @text; font-size: 12px; }
QLabel#badgeHd {
    color: @on-accent; background: @accent; border: 1px solid @accent;
    border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeHdIdle {
    color: @accent; background: transparent; border: 1px solid @accent-line;
    border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeStereo {
    color: @on-accent; background: @good; border: 1px solid @good;
    border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeMono {
    color: @text-2; background: transparent; border: 1px solid @border-strong;
    border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeTraffic {
    color: @on-accent; background: @warn; border: 1px solid @warn;
    border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeDigital {
    color: @on-accent; background: @music; border: 1px solid @music;
    border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
QLabel#badgeDigitalIdle {
    color: @music; background: transparent; border: 1px solid @music-line;
    border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}
""")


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


def digital_badge(dmr: DmrStatus | None, level: Level = Level.SIMPLE) -> Badge | None:
    """The digital radio flag: being played, or only recognised.

    The HD badge's rule. Filled while the decoder's voice is what the
    speakers are playing; hollow while the channel is known to be digital
    and is not being played - nobody talking, no decoder, the switch off,
    an encrypted call or a control channel. Named DMR from Standard, where
    the acronym is the searchable word, and DIGITAL before it.
    """
    if dmr is None:
        return None
    text = "DMR" if level >= Level.STANDARD else "DIGITAL"
    if dmr.audible:
        return Badge(
            text, BADGE_DIGITAL, SLOT_DIGITAL, "Playing the voice on this channel."
        )
    return Badge(
        text,
        BADGE_DIGITAL_IDLE,
        SLOT_DIGITAL,
        "A digital radio channel. Its voice plays here when somebody talks, "
        "with voice set up and Play digital voice on.",
    )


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
    dmr: DmrStatus | None = None,
    voice_installed: bool = True,
) -> StationInfo:
    """What the panel should say about the station being listened to.

    The digital signal wins where there is one. It is the same station saying
    the same things over a channel with a checkword on it, and during an HD
    session the analog receiver is not running at all - so anything RDS had to
    say is minutes old. A DMR channel is never a broadcast one, so the two
    never meet.
    """
    badges = tuple(
        badge
        for badge in (
            digital_badge(dmr, level),
            hd_badge(hd, hd_sidebands, hd_summary),
            stereo_badge(stereo, stereo_blend),
            traffic_badge(rds),
        )
        if badge is not None
    )
    if dmr is not None:
        return _from_dmr(dmr, level, badges, voice_installed)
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
    # The last message that arrived whole, never the one being assembled:
    # that read "Ma   ne Barn" on the panel and the now-playing bar alike.
    text = rds.whole_text.strip()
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


# A DMR channel's source and system, as the panel's first line names them.
# Plain words at Simple; the kind of system, which is the searchable name,
# from Standard.
_DMR_WHO = {RADIO: "Radios on their way to a repeater", DIRECT: "Radios talking directly"}
_DMR_SYSTEMS = {
    CAPACITY_PLUS: "Capacity Plus trunked system",
    TIER_III: "Capacity Max trunked system",
    CONNECT_PLUS: "Connect Plus trunked system",
}
_OPEN_QUOTE = "\N{LEFT DOUBLE QUOTATION MARK}"
_CLOSE_QUOTE = "\N{RIGHT DOUBLE QUOTATION MARK}"
SHARED_CHANNEL = (
    "One channel of a trunked system: calls on its other channels are not heard."
)


def dmr_name(dmr: DmrStatus, level: Level) -> str:
    """Who is transmitting: the panel's name, for a DMR channel."""
    reading = dmr.reading
    if reading.control_channel:
        return "Digital radio control channel" if level < Level.STANDARD else (
            "Control channel"
        )
    if level < Level.STANDARD:
        return "Digital two-way radio"
    return _DMR_WHO.get(reading.source or "", "Repeater")


def dmr_detail(dmr: DmrStatus, level: Level) -> str:
    """The rest of the first line: the colour code and the system, from Standard."""
    if level < Level.STANDARD:
        return ""
    parts = []
    if dmr.colour_code is not None:
        parts.append(f"Colour code {dmr.colour_code}")
    system = _DMR_SYSTEMS.get(dmr.reading.system or "")
    if system:
        parts.append(system)
    return JOIN.join(parts)


def _slot_name(slot: int) -> str:
    return f"slot {slot + 1}"


def dmr_text(dmr: DmrStatus, level: Level, installed: bool = True) -> str:
    """The panel's second line: who is talking, or why nothing is playing."""
    reading = dmr.reading
    if reading.control_channel:
        return (
            "Data, not anybody talking: the system sends its calls to other "
            "channels, and BetterSDR does not follow this kind yet."
        )
    shared = f" {SHARED_CHANNEL}" if reading.system == CAPACITY_PLUS else ""
    if not dmr.enabled:
        return "Play digital voice is off, so what you hear is the signal itself."
    if not installed:
        return "Set up voice, under the controls, to hear what is said." + shared
    if dmr.error:
        return "The voice decoder is not running: the note under the controls says why."
    voice = dmr.voice
    if voice is None or not voice.connected:
        return "Starting the voice decoder..."
    talking = dmr.talking
    heard = dmr.heard
    if heard is None:
        if talking and all(state.encrypted for state in talking):
            return "An encrypted call: it cannot be played." + shared
        return "Nobody talking at the moment." + shared
    if level < Level.STANDARD:
        if len(talking) > 1:
            return "Somebody is talking. Another conversation is on the channel too."
        return "Somebody is talking."
    parts = []
    if heard.talkgroup is not None:
        parts.append(f"Talkgroup {heard.talkgroup}")
    if heard.source is not None:
        parts.append(f"radio {heard.source}")
    if heard.alias:
        parts.append(f"{_OPEN_QUOTE}{heard.alias}{_CLOSE_QUOTE}")
    parts.append(_slot_name(heard.slot))
    line = JOIN.join(parts)
    busy = [state for state in talking if state.slot != heard.slot]
    if busy:
        other = busy[0]
        what = "an encrypted call" if other.encrypted else "busy too"
        line += f"{JOIN}{_slot_name(other.slot).capitalize()} {what}"
    return line[:1].upper() + line[1:]


def _from_dmr(
    dmr: DmrStatus, level: Level, badges: tuple[Badge, ...], installed: bool = True
) -> StationInfo:
    """The panel on a DMR channel.

    Who is transmitting is the first line, as a station's name would be; the
    colour code and the system follow it from Standard, the same progressive
    disclosure the cards use. The second line is what is being said. The
    source links to the article on digital radio.
    """
    return StationInfo(
        name=dmr_name(dmr, level),
        caption=caption_for("DMR", level),
        topic=TOPIC_DIGITAL,
        detail=dmr_detail(dmr, level),
        text=dmr_text(dmr, level, installed),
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
        self.setToolTip(hover_text(text.strip()))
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
            label.setToolTip(hover_text(badge.tip))
            label.setVisible(True)


__all__ = [
    "BADGE_DIGITAL",
    "BADGE_DIGITAL_IDLE",
    "BADGE_HD",
    "BADGE_HD_IDLE",
    "BADGE_MONO",
    "BADGE_STEREO",
    "BADGE_TRAFFIC",
    "HOLD_SECONDS",
    "JOIN",
    "PLAIN_CAPTION",
    "SHARED_CHANNEL",
    "SLOT_DIGITAL",
    "SLOT_HD",
    "SLOT_ORDER",
    "SLOT_STEREO",
    "SLOT_TRAFFIC",
    "TOPIC_DIGITAL",
    "TOPIC_HD",
    "TOPIC_RDS",
    "TOPIC_SLOTS",
    "Badge",
    "BadgeHold",
    "StationInfo",
    "StationPanel",
    "caption_for",
    "digital_badge",
    "dmr_detail",
    "dmr_name",
    "dmr_text",
    "hd_badge",
    "station_info",
    "stereo_badge",
    "traffic_badge",
]
