"""One call on a trunked system, and the words for everything the trunked page says.

The formatting is the point of this module, and it is kept apart from the
widgets for the reason `aircraftcard.py` gives: "Talkgroup 3101, in the
clear, from radio 1010166 on 853.47500 MHz, slot 2" is the whole of what the
page is for, and none of that needs a window to be tested.

A call is updated in place rather than rebuilt, like an aircraft card. Its
grant repeats every 0.3 s and its duration changes on every snapshot, so a
card thrown away and recreated five times a second would flicker and lose the
scroll position under the reader. And a card outlives its call by a couple of
seconds (`CallLinger`), because most calls are a few seconds long and one
that vanished the moment it ended was gone before it could be read.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...audio.repro import ReproStatus
from ...core.engine import TrunkUpdate
from ...core.plugins import DSD_NEO, InstallState, Release
from ...decode import p25follow as follow
from ...decode.p25 import (
    ACQUIRE_S,
    Call,
    Channel,
    ChannelPlan,
    P25State,
    Patch,
    Site,
    Talkgroup,
    Tsbk,
    message_name,
)
from ...decode.p25follow import FollowPrefs, Outcome
from ...decode.p25voice import VoiceState
from ..learn import has
from ..levels import Level
from ..theme import C, hover_text, qss, set_role
from .aircraftcard import age_text
from .elided import ElidedLabel, PhraseLabel
from .icons import glyph

Names = Mapping[int, str]

CARD_STYLE = qss("""
QFrame#callCard {
    background: @surface; border: 1px solid @line; border-radius: 10px;
}
QFrame#callCard[playing="true"] { border-color: @accent; background: @accent-soft; }
QFrame#callCard[emergency="true"] { border-color: @bad; background: @bad-soft; }
QLabel#callIcon {
    background: @field; color: @accent-text; border-radius: 10px;
    min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px;
    font-size: 20px; qproperty-alignment: AlignCenter;
}
QLabel#callTitle { color: @text; font-size: 15px; font-weight: 600; }
QLabel#callDetail { color: @text-2; font-size: 12px; }
QLabel#callReason { color: @text-3; font-size: 12px; }
QFrame#callCard[playing="true"] QLabel#callReason { color: @accent-text; }
/* A call that has just ended, kept long enough to be read: last, so it wins
   over the emergency border - the badge still says it was one. */
QFrame#callCard[ended="true"] { border-color: @line; background: @bg; }
QFrame#callCard[ended="true"] QLabel#callTitle { color: @text-2; }
QFrame#callCard[ended="true"] QLabel#callDetail { color: @text-3; }
QPushButton#callButton { padding: 3px 10px; min-height: 0px; }
QPushButton#callName { padding: 1px 5px; min-height: 0px; font-size: 13px; }
""")
# The narrowest a call's card is drawn: its icon, a named talkgroup with two
# badges and the pencil, and Hold and Skip, with room between them.
CALL_CARD_MIN_PX = 460

# Each badge's colours. A badge is a fact the system stated - encryption and
# emergency come from the grant's own service options - so it is drawn only
# where the system said it, never inferred.
_BADGE_COLOURS = {
    "EMERGENCY": (C.BG, C.BAD),
    "ENCRYPTED": (C.BG, C.WARN),
    "CLEAR": (C.BG, C.GOOD),
    "PHASE I": (C.BG, C.TEXT_2),
    "PHASE II": (C.BG, C.TEXT_2),
}
_BADGE_STYLE = (
    "color: {fg}; background: {bg}; border-radius: 4px; "
    "padding: 0px 6px; font-size: 10px; font-weight: 700;"
)
# The Learn article behind each badge. A badge is the one word on the card a
# newcomer has certainly never met, so clicking it is the way to what it
# means - the same bargain as a control's own name.
BADGE_TOPICS = {
    "EMERGENCY": "talkgroups",
    "ENCRYPTED": "encrypted-calls",
    "CLEAR": "encrypted-calls",
    "PHASE I": "p25-phases",
    "PHASE II": "p25-phases",
}
_BADGE_TIPS = {
    "EMERGENCY": "A radio's emergency button was pressed. Click to read more.",
    "ENCRYPTED": "Scrambled with a key nobody else has. Click to read more.",
    "CLEAR": "Not encrypted: anybody can listen. Click to read more.",
    "PHASE I": "One call to a frequency. Click to read about the two kinds.",
    "PHASE II": "Two calls sharing one frequency. Click to read about the two kinds.",
}

QUIET = (
    "Nobody is talking right now. A call appears here the moment the system "
    "hands it a frequency."
)
WAITING = "Calls appear here once the control channel is being read."
STOPPED = "Stopped. Press Listen to read the control channel again."
# The status line while the radio is away playing a call: nothing is read off
# the control channel until it comes back.
AWAY = "Away on a call. Calls that start meanwhile are listed when it ends."

# The page before its first session: what its heading used to say on every
# visit, said once in the room the calls will take (Amendment 27).
INTRO_TITLE = "Hear who is talking on public-service radio"
_INTRO_WHAT = (
    "Police, fire and ambulance radio is mostly trunked: each call is handed "
    "whichever frequency is free, so there is no one channel to tune to. "
    "Instead, every call is announced on the system's control channel. This "
    "page reads it to show who is talking, and plays the calls once a voice "
    "decoder is set up."
)
_INTRO_FIND = (
    "Type the control channel of a system near you into the box above and "
    "press Listen. Public listings of local radio systems give each site's "
    "control channels - RadioReference is the best known."
)
# Only where the chip is: Discover offers Trunked Radio from Standard, and
# advice about a control the level does not show is advice nobody can take.
_INTRO_DISCOVER = (
    " Or scan the Trunked Radio band on the Discover screen: a control channel "
    "it recognises has an Open system button that brings it here."
)
_INTRO_QUIET = (
    "While this page reads a system, the station you were listening to goes "
    "quiet. It comes back when you press Stop or leave the page."
)


def intro_paragraphs(level: Level) -> tuple[str, ...]:
    """What the page says before its first session, at this level."""
    find = _INTRO_FIND + (_INTRO_DISCOVER if level >= Level.STANDARD else "")
    return (_INTRO_WHAT, find, _INTRO_QUIET)

# How long a call's card stays under Talking now once the call has left the
# list. The decoder already keeps a call `p25.CALL_HOLD_S` past the last
# grant that mentioned it, which is about whether the call is still going;
# this is about whether anybody has had time to read who it was, and to
# press Hold on it. Asked for on air: most calls are a few seconds long, and
# a card that went the moment its call did was gone before it was read.
LINGER_S = 2.0
# The largest talkgroup number a P25 system can carry: the field is 16 bits.
# 0 is no talkgroup at all.
MAX_TALKGROUP = 0xFFFF


# -- numbers --------------------------------------------------------------------


def mhz(hz: float | None) -> str:
    """A trunked channel the way a frequency list writes it: five decimals.

    Trunked systems sit on a 6.25 kHz raster, so 769.35625 MHz needs all five,
    and `bookmarks.format_hz` - which keeps four, for the dial - would call it
    769.3563 and match nothing anybody could look up.
    """
    if hz is None:
        return ""
    return f"{hz / 1e6:.5f} MHz"


def duration_text(seconds: float) -> str:
    """How long a call has been going, the way people say it."""
    if seconds < 1.0:
        return "a moment"
    whole = int(round(seconds))
    if whole < 60:
        return f"{whole} s"
    minutes, rest = divmod(whole, 60)
    return f"{minutes} min {rest} s"


def clock_text(seconds: float) -> str:
    """`4:05` - a total, for a column that is read down rather than across."""
    whole = int(round(max(0.0, seconds)))
    minutes, rest = divmod(whole, 60)
    return f"{minutes}:{rest:02d}"


def channel_number(number: int) -> str:
    """A channel as the system numbers it: its plan, then its place in the plan."""
    return f"{number >> 12}-{number & 0xFFF}"


def site_number(rfss: int, site: int) -> str:
    """A site's number, written once where the system's two numbers agree.

    A site is numbered within a group of sites (the RFSS, which some makers
    call a zone), and most systems give both the same number - site 12 of
    group 12 - so "12-12" says one number twice to somebody who has no idea
    why. Both are shown only where they differ, and then both are needed.
    """
    return f"{site}" if rfss == site else f"{rfss}-{site}"


# -- a call ---------------------------------------------------------------------


def talkgroup_name(
    talkgroup: int, names: Names | None = None, number: bool = False
) -> str:
    """What to call a talkgroup: the name somebody gave it, or its number.

    A system never transmits names - the number is all that is on the air -
    so a number is the honest answer until a name has been given. `number`
    keeps the number beside a name, for a list somebody is comparing with a
    published one: "Fire Dispatch (3101)".
    """
    name = (names or {}).get(talkgroup)
    if not name:
        return f"Talkgroup {talkgroup}"
    return f"{name} ({talkgroup})" if number else name


def call_title(call: Call, names: Names | None = None, number: bool = False) -> str:
    if call.private:
        return f"Private call to radio {call.target}" if call.target else "Private call"
    return talkgroup_name(call.talkgroup or 0, names, number)


def call_badges(call: Call, level: Level) -> tuple[str, ...]:
    """The flags along the top of a call, most important first.

    Clear or encrypted only once the system has said - an update repeating a
    call does not carry it, and a badge guessed from nothing is a badge that
    is sometimes wrong. The phase is Standard's: it is what decides whether a
    scanner can follow the call at all, which is a question for somebody who
    has started asking about scanners.
    """
    badges: list[str] = []
    if call.emergency:
        badges.append("EMERGENCY")
    if call.encrypted is True:
        badges.append("ENCRYPTED")
    elif call.encrypted is False:
        badges.append("CLEAR")
    if level >= Level.STANDARD and call.channel.frequency_hz is not None:
        badges.append("PHASE II" if call.channel.tdma else "PHASE I")
    return tuple(badges)


def channel_text(channel: Channel, level: Level) -> str:
    """Where a call is: the frequency, and the time slot on a shared carrier."""
    if channel.frequency_hz is None:
        # The plan that turns this number into a frequency has not been heard
        # yet. Every system repeats its plans within a few seconds.
        return f"channel {channel_number(channel.number)}"
    text = mhz(channel.frequency_hz)
    if channel.slot is not None:
        text += f", slot {channel.slot + 1}"
    if level >= Level.EXPERT:
        text += f" (channel {channel_number(channel.number)})"
    return text


DETAIL_SEPARATOR = "   ·   "


def call_facts(call: Call, level: Level, ended: bool = False) -> tuple[str, ...]:
    """The facts under the title: who, where and for how long.

    Simple is how long; the radio and the frequency are Standard's, because
    they are what somebody comparing the screen with a published list of the
    system reads first. A call that has `ended` is said in the past tense,
    since its card stays for a moment afterwards. Separate facts, so a
    narrow card breaks the line between them and never inside one.
    """
    talking = f"{'talked' if ended else 'talking'} for {duration_text(call.duration)}"
    if level < Level.STANDARD:
        return (talking[:1].upper() + talking[1:],)
    where = f"on {channel_text(call.channel, level)}"
    who = f"From radio {call.source} {where}" if call.source else f"On{where[2:]}"
    parts = [who, talking]
    if level >= Level.EXPERT and call.priority:
        parts.append(f"priority {call.priority}")
    return tuple(parts)


def call_detail(call: Call, level: Level, ended: bool = False) -> str:
    """The facts under the title as one line."""
    return DETAIL_SEPARATOR.join(call_facts(call, level, ended))


ENCRYPTED_TEXT = "Encrypted: nobody without the key can hear this."
ENDED_TEXT = "Ended a moment ago."
# How a call the radio went to turned out. Said while it is still on the list
# and again while its card lingers, so the sentence does not change under
# the reader at the moment the call leaves.
_TRIED_TEXT = {
    follow.ENDED: "Just finished.",
    follow.NO_VOICE: "Tried, but nothing could be heard on it.",
    follow.ENCRYPTED: "Tried: it turned out to be encrypted.",
}


def silent_reason(
    call: Call,
    why: str | None = None,
    installed: bool = False,
    outcome: Outcome | None = None,
    held: int | None = None,
    names: Names | None = None,
) -> str:
    """Whether this call is playing, and if not, why not - said, not wondered at.

    `why` is the follower's word for the call (`p25follow.WHY_*`), published
    by the engine with every update. Every call that is not playing has a
    reason, and it is the first one a person would want: what they chose,
    then what the system makes impossible, then the one radio being busy.
    `held` is the talkgroup being held, so a call silenced by the hold can
    say which one and how to let it go: the held talkgroup's own card, with
    its button, is gone the moment its call ends.
    """
    if why is None:
        why = follow.WHY_ENCRYPTED if call.encrypted else follow.WHY_OFF
    if why == follow.WHY_PLAYING:
        return "Playing now."
    if why == follow.WHY_PRIVATE:
        return "A private call between two radios. BetterSDR plays talkgroup calls only."
    if why == follow.WHY_ENCRYPTED:
        return ENCRYPTED_TEXT
    if why == follow.WHY_OFF:
        if installed:
            return "Press Play calls to hear calls like this one."
        return "Set up voice to hear calls like this one."
    if why == follow.WHY_SKIPPED:
        return "Skipped: you asked not to hear this talkgroup."
    if why == follow.WHY_HELD_OTHER:
        if held is None:
            return "Not played while you are holding another talkgroup."
        return (
            f"Not played: you are holding {talkgroup_name(held, names)}. "
            "Stop holding plays everybody again."
        )
    if why == follow.WHY_NO_PLAN:
        return "Waiting for the system to say which frequency this channel is."
    if why == follow.WHY_NO_IDENTITY:
        return (
            "Waiting for the system to identify itself, which this kind of call "
            "needs before it can be played."
        )
    if why == follow.WHY_BUSY:
        # Said on every card but the one playing, so kept to one short line.
        return "Waiting: the radio plays one call at a time."
    if why == follow.WHY_TRIED:
        if outcome is not None and outcome.talkgroup == call.talkgroup:
            tried = _TRIED_TEXT.get(outcome.reason)
            if tried:
                return tried
        return "Already tried."
    if why == follow.WHY_STALE:
        return "Gone quiet: this call has probably just ended."
    return "About to play."


def ended_reason(call: Call, outcome: Outcome | None = None) -> str:
    """What a card says in the seconds it stays after its call has ended.

    Where the radio went to this very call, how that turned out - the
    outcome is this call's if it is this talkgroup's and came after the call
    began. Otherwise only that it has ended: whether it could have been
    played no longer matters.
    """
    if (
        outcome is not None
        and outcome.talkgroup == call.talkgroup
        and outcome.seconds >= call.started
    ):
        tried = _TRIED_TEXT.get(outcome.reason)
        if tried:
            return tried
    return ENDED_TEXT


Key = tuple[str, int]


class CallLinger:
    """Which calls Talking now draws: those in progress, and those just ended.

    The decoder's list is the truth about what is on the air, and a call
    leaves it a couple of seconds after its last grant. On screen that was
    too quick - most calls last a few seconds, and the card was gone before
    anybody had read whose it was - so a call that leaves stays for
    `linger_s` more, marked as ended. A talkgroup that talks again inside
    that time is the same card coming back to life, which is how one
    conversation as a string of short calls reads as one card.

    Every card keeps the place it first took, new ones join at the bottom,
    and a card that comes back keeps its place too: the eye should find
    things where it left them. Pure and clock-injected, like `BadgeHold`:
    the whole point is behaviour over time. The clock is the page's own,
    not the receiver's, because a stopped session stops the receiver's.
    """

    def __init__(
        self,
        linger_s: float = LINGER_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.linger_s = float(linger_s)
        self._clock = clock
        # Screen order is insertion order, and assigning to a key that is
        # already there keeps its place.
        self._calls: dict[Key, Call] = {}
        self._gone: dict[Key, float] = {}

    def clear(self) -> None:
        """Forget everything: another system, or no session at all."""
        self._calls.clear()
        self._gone.clear()

    def update(
        self, calls: Iterable[Call], now: float | None = None
    ) -> tuple[tuple[Call, bool], ...]:
        """Take a snapshot's calls; give back each one to draw and whether it ended."""
        moment = self._clock() if now is None else now
        live = {call.key: call for call in calls}
        for key in self._calls:
            if key not in live and key not in self._gone:
                self._gone[key] = moment
        for key, call in live.items():
            self._calls[key] = call
            self._gone.pop(key, None)
        for key, gone in list(self._gone.items()):
            if moment - gone >= self.linger_s:
                del self._gone[key]
                del self._calls[key]
        return tuple((call, key in self._gone) for key, call in self._calls.items())


def typed_talkgroup(text: str) -> int | None:
    """A talkgroup number as somebody typed it, or None if it is not one.

    Decimal, the way public listings of a system give it first - the DEC
    column on RadioReference - and the way every card on the page writes it.
    """
    text = text.strip()
    if not (text.isascii() and text.isdigit()):
        return None
    value = int(text)
    return value if 1 <= value <= MAX_TALKGROUP else None


@dataclass(frozen=True)
class HoldState:
    """How the calls row's talkgroup field and its button read right now."""

    caption: str
    button: str
    enabled: bool
    # Whether the field is showing the talkgroup being held, drawn lit.
    lit: bool
    # Whether the button lets the hold go rather than setting one.
    stops: bool


def hold_state(text: str, held: int | None) -> HoldState:
    """The field and its button, from what is in the field and what is held.

    The field is where a hold is shown as well as where one is typed: a hold
    set from a card puts its number there, lit, with Stop holding beside it,
    which is the whole of what a separate line under it used to say. The
    button is about what the field holds, so a different number typed over
    a hold offers to hold that one instead, and something that is not a
    talkgroup offers nothing.
    """
    typed = typed_talkgroup(text)
    if held is not None and typed == held:
        return HoldState("Holding talkgroup:", "Stop holding", True, True, True)
    return HoldState("Hold a talkgroup:", "Hold", typed is not None, False, False)


# -- the system -----------------------------------------------------------------


def system_title(state: P25State, level: Level) -> str:
    """Who the system is, in as many words as the level wants."""
    if state.frames == 0:
        return ""
    if level < Level.STANDARD:
        maker = f", built by {state.vendor}" if state.vendor else ""
        return f"A digital trunked radio system{maker}"
    name = "P25"
    if state.plans:
        name += " Phase II" if state.tdma else " Phase I"
    name += " system"
    if state.system_id is not None:
        name += f" {state.system_id:03X}"
    parts = [name]
    if state.rfss is not None and state.site is not None:
        parts.append(f"site {site_number(state.rfss, state.site)}")
    if state.vendor:
        parts.append(state.vendor)
    if level >= Level.EXPERT:
        if state.wacn is not None:
            parts.append(f"WACN {state.wacn:05X}")
        if state.nac is not None:
            parts.append(f"NAC {state.nac:03X}")
    return "   ·   ".join(parts)


# How many control channels the page remembers having read. A county with
# two systems and a few sites each, and room for the next county's.
RECENT_LIMIT = 8


@dataclass(frozen=True)
class RecentSystem:
    """A control channel read before, and who it turned out to be.

    Kept as the facts rather than a finished sentence, so the label follows
    the level it is read at: Simple is not shown the system's number.
    """

    hz: int
    vendor: str = ""
    system: str = ""
    site: str = ""


def recent_entry(hz: int, state: P25State) -> RecentSystem | None:
    """What to remember about `hz`, once the system has said who it is.

    Nothing until then: a frequency that never read as a control channel
    is not one worth offering back.
    """
    if state.system_id is None:
        return None
    site = ""
    if state.rfss is not None and state.site is not None:
        site = site_number(state.rfss, state.site)
    return RecentSystem(
        int(hz), state.vendor or "", f"{state.system_id:03X}", site
    )


def recent_name(entry: RecentSystem, level: Level) -> str:
    """Who a remembered control channel belongs to: `Motorola system 3AB, site 27`."""
    name = f"{entry.vendor} system" if entry.vendor else "Trunked system"
    if level >= Level.STANDARD and entry.system:
        name += f" {entry.system}"
    if entry.site:
        name += f", site {entry.site}"
    return name


def recent_text(entry: RecentSystem, level: Level) -> str:
    """One remembered control channel, for a menu or a button."""
    return f"{mhz(entry.hz)}   ·   {recent_name(entry, level)}"


def remember(
    entries: Iterable[RecentSystem], entry: RecentSystem, limit: int = RECENT_LIMIT
) -> tuple[RecentSystem, ...]:
    """`entry` first, the rest after it in the order they were, at most `limit`.

    One per frequency: reading a channel again moves it to the top and
    takes what the system said this time.
    """
    rest = [old for old in entries if old.hz != entry.hz]
    return (entry, *rest)[: max(0, limit)]


def recent_from_setting(value: object) -> tuple[RecentSystem, ...]:
    """The remembered channels out of the settings file, forgivingly.

    The file is the user's and may have been edited, or written by another
    version: anything that is not a frequency is passed over, never raised.
    """
    if not isinstance(value, list):
        return ()
    entries: list[RecentSystem] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        try:
            hz = int(item.get("hz"))
        except (TypeError, ValueError):
            continue
        if hz <= 0 or any(entry.hz == hz for entry in entries):
            continue
        entries.append(
            RecentSystem(
                hz,
                str(item.get("vendor") or ""),
                str(item.get("system") or ""),
                str(item.get("site") or ""),
            )
        )
    return tuple(entries[:RECENT_LIMIT])


def recent_to_setting(entries: Iterable[RecentSystem]) -> list[dict]:
    return [
        {"hz": e.hz, "vendor": e.vendor, "system": e.system, "site": e.site}
        for e in entries
    ]


def waiting_text(control_hz: int, scanning: bool, monitoring: bool) -> str:
    """The status line while another screen still has the radio.

    Open system on a Discover card arrives with the sweep that found the
    channel still stopping, which takes a moment; a scan the user left
    running on its own takes until it ends. Either way the session starts
    by itself afterwards, and the line says what it is waiting for.
    """
    if scanning:
        what = "the scan on the Discover screen to finish"
    elif monitoring:
        what = "Monitor on the Discover screen to stop"
    else:
        what = "the Aircraft screen to give the radio back"
    return f"Waiting for {what}, then reading {mhz(control_hz)}..."


def status_text(update: TrunkUpdate | None, receiving: bool, level: Level) -> str:
    """One line of what the session is doing, in the user's terms.

    The share of messages read whole is the trunked page's message rate - the
    number that moves when the aerial is moved - so it is shown from
    Standard; Expert gets the counts behind it.
    """
    if update is None:
        return ""
    state = update.state
    where = mhz(update.listening_hz)
    if not receiving:
        return f"Stopped. Last read on {where}." if state.frames else ""
    if update.following is not None:
        # Asked first: with the radio away on a call nothing is read, so the
        # receiver stops calling itself locked two seconds in, and the lines
        # below would say the control channel had been lost. It has not -
        # the hunt waits for the call too - and saying so told the first
        # person to see it that something had broken. What is playing is the
        # calls bar's line; this one says why the list has stopped moving.
        return AWAY
    if update.regaining and not state.locked:
        return f"Back from the call. Finding the control channel on {where} again..."
    if state.locked:
        text = f"Reading the control channel on {where}"
        if update.listening_hz != update.requested_hz:
            text += ", a standby the system named"
        if level >= Level.STANDARD:
            text += f"   ·   {state.quality * 100:.0f}% of messages read whole"
        if level >= Level.EXPERT:
            text += f"   ·   {state.messages:,} messages, {state.bad:,} unreadable"
        return text
    if state.frames == 0:
        if state.seconds < ACQUIRE_S:
            return f"Looking for the control channel on {where}..."
        return (
            f"Nothing on {where} sounds like the control channel of a trunked "
            "system. A control channel transmits all the time, even when "
            "nobody is talking - if this frequency goes quiet, it is not one."
        )
    if update.hops:
        text = f"Lost the control channel. Trying {where}"
        if update.listening_hz != update.requested_hz:
            text += ", a standby the system named"
        return text + "..."
    if state.secondary_hz:
        return (
            f"Lost the control channel on {where}. Trying the standby channels "
            "the system named in a moment..."
        )
    return (
        f"Lost the control channel on {where}, and the system has not named a "
        "standby to try. It may come back by itself."
    )


def talking_placeholder(update: TrunkUpdate | None, receiving: bool) -> str:
    """What the Talking now list says when it has no calls in it.

    Before the first session the page shows its explanation instead of the
    lists (`intro_paragraphs`), so not receiving here means stopped.
    """
    if not receiving:
        return STOPPED
    if update is not None and update.state.locked:
        return QUIET
    return WAITING


# -- the voice --------------------------------------------------------------------


def _megabytes(count: float) -> str:
    return f"{count / 1e6:.1f} MB"


def outcome_text(outcome: Outcome, names: Names | None = None) -> str:
    """How the last call that was played ended, or "" if that needs no words."""
    title = talkgroup_name(outcome.talkgroup, names)
    if outcome.reason == follow.ENDED:
        return f"{title} finished after {duration_text(outcome.heard_s)}."
    if outcome.reason == follow.NO_VOICE:
        return (
            f"Nothing could be heard on {title}'s call: it may have been "
            "encrypted, too weak to make out, or already over."
        )
    if outcome.reason == follow.ENCRYPTED:
        return f"{title}'s call turned out to be encrypted."
    if outcome.reason == follow.SKIPPED:
        return f"Left {title}, as you asked."
    if outcome.reason == follow.DECODER:
        return "The voice decoder stopped in the middle of a call."
    return ""


def install_progress(state: InstallState) -> str:
    if state.step == "check":
        return "Checking the download is what its author published..."
    if state.step == "unpack":
        return f"Unpacking the voice decoder: {state.done} of {state.total} files..."
    return (
        f"Downloading the voice decoder: {state.done / 1e6:.1f} of "
        f"{_megabytes(state.total)}..."
    )


def install_prompt(release: Release, folder: Path, listening: bool = False) -> str:
    """What the confirmation says, before anything is fetched. All of it, once.

    The version, the size of the download, the room it takes, where it goes
    and whose it is - the five things the plan promised, because this is the
    one place the app fetches anything while it runs. The same question on
    both screens that offer it; `listening` is the listening screen's
    wording for what the decoder is for and when it runs.
    """
    if release.unpacked_bytes is not None and release.files is not None:
        room = f"{_megabytes(release.unpacked_bytes)} in {release.files} files"
    else:
        room = f"about {_megabytes(3 * release.size)}"
    if listening:
        purpose = "digital radio channels like this one can be played"
        runs = (
            "it starts it while a digital channel is being played and stops it "
            "when you tune away. Nothing else is downloaded, and it can be "
            "removed again from the Trunked screen."
        )
        place = "this screen"
    else:
        purpose = "the calls on this page can be played"
        runs = (
            "it starts it when a call is played and stops it when you leave "
            "this page. Nothing else is downloaded, and it can be removed again "
            "from this page."
        )
        place = "this page"
    return "\n".join(
        [
            f"BetterSDR will download dsd-neo {release.version}, a voice decoder, so "
            f"{purpose}.",
            "",
            f"Download: {_megabytes(release.size)}, from the program's own page on "
            f"GitHub ({DSD_NEO.homepage}).",
            f"Room it takes: {room}.",
            f"Where it goes: {folder}",
            "",
            "dsd-neo is a separate program, written by other people and free "
            f"under the GNU General Public License, version 3. BetterSDR does not "
            f"include it: {runs}",
            "",
            "The download is checked against the fingerprint its author "
            "published before anything is unpacked. The program is not signed, "
            f"so Windows may refuse to run it at first; if it does, {place} "
            "will say so.",
        ]
    )


def voice_text(
    update: TrunkUpdate | None,
    receiving: bool,
    install: InstallState,
    muted: bool = False,
    names: Names | None = None,
    prefs: FollowPrefs | None = None,
) -> str:
    """The line under the voice controls: what the voice is doing, and why not.

    `prefs` is the page's own record of what the user chose, which is newer
    than the copy the engine echoes back - and, with no session running, the
    only copy there is, because nothing is being published at all.
    """
    if install.stage == "checking":
        return "Asking GitHub for the newest version of the voice decoder..."
    if install.stage == "installing":
        return install_progress(install)
    if install.stage == "failed" and install.message:
        return install.message
    if install.installed is None:
        return (
            "Calls are listed but cannot be heard without a voice decoder: "
            "dsd-neo, a free program by other people, which is not included. "
            "Set up voice says what it will download and asks first."
        )
    if install.stage == "done" and install.message:
        # Installed, and Windows would not run it.
        return install.message
    if update is not None and update.voice_error:
        return update.voice_error
    if prefs is None:
        prefs = update.prefs if update is not None else FollowPrefs()
    if not prefs.enabled:
        # What following costs - the control channel unread for the length
        # of each call - is the button's tooltip and the Learn article's.
        return "Calls are listed but not played. Press Play calls to hear them."
    if not receiving:
        return "Calls play while a control channel is being read. Press Listen to start."
    # The Mute box left the listening screen's column in the redesign; the
    # bar along the bottom carries the speaker now, on every page.
    mute = (
        " The sound is muted: press the speaker at the bottom of the window to "
        "hear it."
        if muted
        else ""
    )
    target = update.following if update is not None else None
    if target is not None:
        return (
            f"Playing {talkgroup_name(target.talkgroup, names)} on "
            f"{mhz(target.frequency_hz)}.{mute}"
        )
    if prefs.held is not None:
        parts = [f"Waiting for {talkgroup_name(prefs.held, names)} to talk."]
        state = update.state if update is not None else None
        if (
            state is not None
            and state.locked
            and all(group.talkgroup != prefs.held for group in state.talkgroups)
        ):
            # A number typed in from a published list is the usual way to
            # hold a talkgroup nobody here has heard - and the usual reason
            # for silence is that this site is not carrying it.
            parts.append(
                "It has not been heard on this site yet: a site only carries a "
                "talkgroup's calls while one of its radios is in the area."
            )
    else:
        parts = ["Waiting for somebody to talk."]
    if update is not None and update.outcome is not None:
        last = outcome_text(update.outcome, names)
        if last:
            parts.append(last)
    return " ".join(parts) + mute


# How many skipped talkgroups are named before the rest are only counted.
SKIPS_NAMED = 4


def choices_text(prefs: FollowPrefs, names: Names | None = None) -> str:
    """What the user has held or skipped, said for as long as it stands.

    Hold and Skip are pressed on a call's card, and the card goes when the
    call does - so without this line a hold outlives the only button that
    could release it, and every other call on the system sits silent with
    nothing on the page to say why it will stay that way. The page shows
    the two halves on rows of their own, each beside the button that undoes
    it; this is both, for anything that wants them as one line.
    """
    return "   ".join(
        part for part in (held_text(prefs, names), skipped_text(prefs, names)) if part
    )


def held_text(prefs: FollowPrefs, names: Names | None = None) -> str:
    """The talkgroup being held, or "" when none is."""
    if prefs.held is None:
        return ""
    return f"Holding {talkgroup_name(prefs.held, names)}: only its calls are played."


def skipped_text(prefs: FollowPrefs, names: Names | None = None) -> str:
    """The talkgroups being skipped, the first few by name, or "" for none."""
    skipped = sorted(prefs.skipped)
    if not skipped:
        return ""
    if len(skipped) == 1:
        return f"Skipping {talkgroup_name(skipped[0], names)}."
    named = ", ".join(talkgroup_name(group, names) for group in skipped[:SKIPS_NAMED])
    rest = len(skipped) - SKIPS_NAMED
    more = f" and {rest} more" if rest > 0 else ""
    return f"Skipping {len(skipped)} talkgroups: {named}{more}."


# -- recording calls ------------------------------------------------------------

RECORD_IDLE = (
    "Saves each call as it plays: one file per talkgroup's conversation, with "
    "notes beside it saying which talkgroup and radio, and when."
)


def remaining_text(seconds: float) -> str:
    """How long a recording session has left, to the minute: `3 h 59 min`."""
    minutes = int(max(0.0, seconds) // 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    if minutes:
        return f"{minutes} min"
    return "under a minute"


def record_blocked(installed: bool, receiving: bool) -> str:
    """Why Record calls is greyed, or "" when it can be pressed.

    A call is recorded as it plays, so there has to be a decoder to play it
    and a control channel announcing calls to it.
    """
    if not installed:
        return "Set up voice first: a call is recorded as it plays."
    if not receiving:
        return (
            "Press Listen first: calls are recorded while a control channel is "
            "being read."
        )
    return ""


def recording_text(
    status: ReproStatus,
    receiving: bool,
    installed: bool,
    prefs: FollowPrefs,
) -> str:
    """The line under Record calls: what is being written, or why nothing is.

    `prefs` is the page's own record of Play calls, as for `voice_text`.
    What the recorder is doing comes from the engine, never from the
    button, because it stops itself - at its session limit, on a full disk,
    and when the session it records ends.
    """
    if not status.enabled:
        if status.message:
            return status.message
        if not installed:
            return "Calls are recorded as they play, so voice has to be set up first."
        if not receiving:
            return "Calls can be recorded while a control channel is being read."
        return RECORD_IDLE
    if not prefs.enabled:
        parts = ["Play calls is off, so nothing is being recorded"]
    elif status.recording:
        who = status.station or "a call"
        parts = [f"Recording {who}, {clock_text(status.clip_seconds)}"]
    else:
        parts = ["Waiting for a call to play"]
    if status.clips:
        parts.append(f"{status.clips} file{'' if status.clips == 1 else 's'} saved")
    if status.session_remaining is not None:
        parts.append(f"{remaining_text(status.session_remaining)} left")
    # A middle dot, as the listening screen's recording line uses.
    text = " · ".join(parts)
    if status.message:
        text = f"{text}\n{status.message}"
    return text


def decoder_text(install: InstallState, voice: VoiceState | None, level: Level) -> str:
    """Which decoder is installed, and at Expert what it is doing. Standard up."""
    found = install.installed
    if level < Level.STANDARD or found is None:
        return ""
    text = f"Voice decoder: dsd-neo {found.version}"
    if level >= Level.EXPERT:
        if voice is not None and voice.running:
            parts = ["running"]
            parts.append("receiving" if voice.connected else "waiting for it to connect")
            parts.append("control link up" if voice.api else "no control link")
            parts.append(f"{voice.audio_seconds:.0f} s of audio")
            if voice.dropped_blocks:
                parts.append(f"{voice.dropped_blocks} blocks dropped")
            text += "   ·   " + ", ".join(parts)
        else:
            text += "   ·   not running"
    return text


def site_text(site: Site, state: P25State) -> str:
    """A neighbouring site: which, and where its control channel is.

    A neighbour on another system is a linked network - the next county's,
    or a statewide one - that this system's radios can roam onto, and it
    says so by naming its system after the site rather than before it, so
    the list still reads as a list of sites.
    """
    where = mhz(site.control_hz) if site.control_hz else "frequency not known yet"
    name = f"Site {site_number(site.rfss, site.site)}"
    if state.system_id is not None and site.system_id != state.system_id:
        name += f" on system {site.system_id:03X}"
    return f"{name}   ·   {where}"


def sites_intro(state: P25State) -> str:
    """What the neighbouring sites are, said once above the list of them.

    The list on its own is a column of numbers with a button beside each,
    and the first person to see it on air asked what it meant. So the
    column says what a site is, and which one is being read, in the place
    the question is asked.
    """
    if state.rfss is not None and state.site is not None:
        here = (
            f"You are reading site {site_number(state.rfss, state.site)}. "
            "These are the sites around it"
        )
    else:
        here = "These are the sites around the one you are reading"
    return (
        f"{here}: each has towers and a control channel of its own, and carries "
        "the calls of the radios in its area. Go there reads one instead."
    )


def patch_text(patch: Patch, names: Names | None = None) -> str:
    """Talkgroups joined for an incident: a call to one is heard on all."""
    members = ", ".join(talkgroup_name(member, names) for member in patch.members)
    return f"{talkgroup_name(patch.supergroup, names)} is joined to {members}"


def plan_text(plan: ChannelPlan) -> str:
    """How one of the system's channel numbers becomes a frequency."""
    text = (
        f"Plan {plan.identifier}: from {mhz(plan.base_hz)} in "
        f"{plan.spacing_hz / 1e3:g} kHz steps, {plan.bandwidth_hz / 1e3:g} kHz wide"
    )
    if plan.tdma:
        text += f", {plan.slots} time slots to a carrier"
    if plan.transmit_offset_hz:
        direction = "higher" if plan.transmit_offset_hz > 0 else "lower"
        shift = abs(plan.transmit_offset_hz) / 1e6
        text += f"; radios transmit {shift:g} MHz {direction}"
    return text


def log_line(tsbk: Tsbk) -> str:
    """One raw control message, for the log an Expert can read."""
    return (
        f"{tsbk.seconds:9.3f}  {message_name(tsbk):<26} "
        f"{tsbk.mfid:02X}  {tsbk.args:016X}"
    )


# -- names ----------------------------------------------------------------------


def name_prompt(talkgroup: int, current: str = "") -> str:
    """The question asked when a talkgroup is given a name."""
    again = (
        "Leave it empty to show its number again."
        if current
        else "Leave it empty to keep showing its number."
    )
    return (
        f"What is Talkgroup {talkgroup} called?\n\n"
        "The system only ever sends the number. A published list of the system, "
        f"such as RadioReference's, says what each one is. {again}"
    )


def names_text(key: str | None, count: int) -> str:
    """How many of this system's talkgroups have names, for beside Import."""
    if key is None:
        return ""
    if count == 0:
        return "No talkgroups named on this system yet."
    if count == 1:
        return "1 talkgroup named on this system."
    return f"{count} talkgroups named on this system."


def import_text(taken: int, file_name: str) -> str:
    """What an import did, said once."""
    if taken == 0:
        return (
            f"Nothing usable in {file_name}: a list needs a column of talkgroup "
            "numbers and a column of names."
        )
    noun = "name" if taken == 1 else "names"
    return f"Took {taken} {noun} from {file_name}."


# -- the ledger -----------------------------------------------------------------

# Short headings, because a sortable column reserves room for its arrow
# whether or not it is the one sorted on, and the ledger is a side panel: at
# its narrowest the old ones left the name 86 px and scrolled sideways.
HEARD_COLUMNS = ("Talkgroup", "When", "Calls", "Talk time", "Speech", "Radio")
# What each heading means in full, for its tooltip.
HEARD_TIPS = (
    "The talkgroup, by the name you gave it or its number.",
    "When it was last heard.",
    "How many calls it has made since Listen was pressed.",
    "How long it has talked in all, the call in progress included.",
    "Whether its calls were in the clear, encrypted, or both.",
    "The radio that talked on it last.",
)
# The level each column appears from. A beginner's question is who has been
# talking and how much; the rest is for somebody comparing notes with a list.
HEARD_LEVELS = (
    Level.SIMPLE,
    Level.SIMPLE,
    Level.SIMPLE,
    Level.STANDARD,
    Level.STANDARD,
    Level.STANDARD,
)


def speech_text(group: Talkgroup) -> str:
    """Whether a talkgroup has been heard in the clear, from its grants."""
    if group.encrypted_calls and group.clear_calls:
        return "Both"
    if group.encrypted_calls:
        return "Encrypted"
    if group.clear_calls:
        return "Clear"
    return ""


def heard_row(
    group: Talkgroup,
    now: float,
    live_s: float = 0.0,
    names: Names | None = None,
    number: bool = False,
) -> tuple[str, ...]:
    """A talkgroup's line in the ledger, in `HEARD_COLUMNS` order.

    `live_s` is the call in progress, which the decoder only adds to the
    talkgroup's total once the call has ended - without it the column would
    sit still for the whole of a long call and then jump. `number` keeps a
    named talkgroup's number beside its name, as `talkgroup_name` says.
    """
    last = "talking now" if group.in_call else age_text(max(0.0, now - group.last_heard))
    # Under a column headed Talkgroup, an unnamed one is its number: the word
    # again on every row is what pushed the names in a side panel off its end.
    named = (names or {}).get(group.talkgroup)
    return (
        talkgroup_name(group.talkgroup, names, number) if named else str(group.talkgroup),
        last,
        str(group.calls),
        clock_text(group.seconds + live_s),
        speech_text(group),
        str(group.last_source) if group.last_source else "",
    )


def heard_keys(group: Talkgroup, now: float, live_s: float = 0.0) -> tuple:
    """What each column sorts on: the measurement, never the words."""
    return (
        group.talkgroup,
        -1.0 if group.in_call else now - group.last_heard,
        group.calls,
        group.seconds + live_s,
        speech_text(group),
        group.last_source or 0,
    )


# -- the widget -----------------------------------------------------------------


class _Badge(QLabel):
    """A badge that opens the Learn article on what it says, when it has one."""

    clicked = QtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self.topic = ""

    def show_badge(self, text: str, fg: str, bg: str) -> None:
        self.setText(text)
        self.setStyleSheet(_BADGE_STYLE.format(fg=fg, bg=bg))
        topic = BADGE_TOPICS.get(text, "")
        # Clickable only where there is somewhere to go: nothing may look
        # clickable and then do nothing.
        self.topic = topic if topic and has(topic) else ""
        self.setToolTip(hover_text(_BADGE_TIPS.get(text, "") if self.topic else ""))
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if self.topic
            else Qt.CursorShape.ArrowCursor
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if self.topic and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.topic)
            return
        super().mousePressEvent(event)


class CallCard(QFrame):
    """One call in progress: who, whether it is playing or why not, and where.

    Hold and Skip are the monitor's two buttons, for the same two wishes:
    play only this talkgroup, and never play this one. They are drawn only
    on a talkgroup call once a voice decoder is installed - a button whose
    effect cannot be heard is a button that looks broken. Name is drawn on a
    talkgroup call once the system has said who it is, because a name is
    filed under the system (`core/talkgroups.py`) and before then there is
    nowhere to put one.
    """

    holdRequested = QtSignal(int)
    skipRequested = QtSignal(int)
    nameRequested = QtSignal(int)
    # A badge was clicked: the Learn article on what it means.
    helpRequested = QtSignal(str)

    def __init__(
        self,
        call: Call,
        level: Level = Level.SIMPLE,
        names: Names | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.key = call.key
        self.level = level
        self.setObjectName("callCard")
        self.setStyleSheet(CARD_STYLE)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 8)
        outer.setSpacing(12)
        self.icon = QLabel()
        self.icon.setObjectName("callIcon")
        self.icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        outer.addWidget(self.icon)

        column = QVBoxLayout()
        column.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        # Ends in "…" rather than widening the card: a name somebody gave a
        # talkgroup can be as long as they like, and the grid's columns are
        # only as wide as the widest card can be drawn.
        self.title = ElidedLabel("")
        self.title.setObjectName("callTitle")
        title_row.addWidget(self.title)
        # Relabelled rather than rebuilt, as the station panel does it: three
        # slots is every badge a call can carry at once.
        self.badges = [_Badge() for _ in range(3)]
        for badge in self.badges:
            badge.clicked.connect(self.helpRequested.emit)
            title_row.addWidget(badge)
        # Naming is about the title, so it is beside the title: a pencil
        # rather than a third button among Hold and Skip, which are about
        # what plays. Drawn whether or not calls can be played - a talkgroup
        # is worth a name whether or not it can be heard.
        self.name_button = QPushButton(glyph("edit"))
        self.name_button.setObjectName("callName")
        set_role(self.name_button, "subtle")
        self.name_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.name_button.setToolTip(hover_text(
            "Give this talkgroup a name. The system only ever sends its number; "
            "a published list of the system says what each one is."
        ))
        self.name_button.clicked.connect(self._name_clicked)
        self.name_button.setVisible(False)
        title_row.addWidget(self.name_button)
        title_row.addStretch(1)
        column.addLayout(title_row)
        # Wrapped between its facts on a narrow card: Expert's line of radio,
        # channel and priority, on one label, ran the next card off the grid.
        self.detail = PhraseLabel(DETAIL_SEPARATOR)
        self.detail.setObjectName("callDetail")
        column.addWidget(self.detail)
        self.reason = QLabel()
        self.reason.setObjectName("callReason")
        self.reason.setWordWrap(True)
        column.addWidget(self.reason)
        outer.addLayout(column, 1)

        self.hold_button = QPushButton("Hold")
        self.hold_button.setObjectName("callButton")
        self.hold_button.setCheckable(True)
        self.hold_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hold_button.setToolTip(hover_text(
            "Play only this talkgroup, and keep coming back to it whenever it "
            "talks. Press again, or Stop holding beside Play calls once this "
            "call has gone, to hear everybody."
        ))
        self.hold_button.clicked.connect(self._hold_clicked)
        outer.addWidget(self.hold_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.skip_button = QPushButton("Skip")
        self.skip_button.setObjectName("callButton")
        self.skip_button.setCheckable(True)
        self.skip_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip_button.setToolTip(hover_text(
            "Never play this talkgroup while this screen is open. It stays on "
            "the lists, and Stop skipping, under Play calls, plays it again."
        ))
        self.skip_button.clicked.connect(self._skip_clicked)
        outer.addWidget(self.skip_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self._latest = call
        self._names = names
        self._shown_badges: tuple[str, ...] | None = None
        self._emergency = False
        self._playing = False
        # Whether the call has left the list and the card is only lingering.
        self.ended = False
        self._shown_ended = False
        self._why: str | None = None
        self._held: int | None = None
        self._installed = False
        self._outcome: Outcome | None = None
        self.update_from(call, names)
        self.set_voice(None, installed=False)

    def update_from(
        self, call: Call, names: Names | None = None, ended: bool | None = None
    ) -> None:
        """Repaint from a newer snapshot of the same call.

        `ended` says whether the call has left the list and the card is only
        lingering (`CallLinger`); None keeps what was last said.
        """
        if call.key != self.key:
            return
        self._latest = call
        if names is not None:
            self._names = names
        if ended is not None:
            self.ended = ended
        playing = self._why == follow.WHY_PLAYING and not self.ended
        if playing:
            self.icon.setText(glyph("speaker"))
        else:
            self.icon.setText(glyph("key") if call.encrypted else glyph("walkie"))
        self.title.setText(
            call_title(call, self._names, number=self.level >= Level.STANDARD)
        )
        self.detail.set_phrases(call_facts(call, self.level, self.ended))
        if self.ended:
            reason = ended_reason(call, self._outcome)
        else:
            reason = silent_reason(
                call, self._why, self._installed, self._outcome, self._held, self._names
            )
        self.reason.setText(reason)
        badges = call_badges(call, self.level)
        if badges != self._shown_badges:
            self._shown_badges = badges
            for slot, badge in enumerate(self.badges):
                if slot < len(badges):
                    fg, bg = _BADGE_COLOURS[badges[slot]]
                    badge.show_badge(badges[slot], fg, bg)
                    badge.setVisible(True)
                else:
                    badge.setVisible(False)
        if (
            call.emergency != self._emergency
            or playing != self._playing
            or self.ended != self._shown_ended
        ):
            self._emergency = call.emergency
            self._playing = playing
            self._shown_ended = self.ended
            # Qt re-reads a property selector only when told to.
            self.setProperty("emergency", "true" if call.emergency else "false")
            self.setProperty("playing", "true" if playing else "false")
            self.setProperty("ended", "true" if self.ended else "false")
            self.style().unpolish(self)
            self.style().polish(self)
            for child in (
                self.title,
                self.detail,
                self.reason,
                self.name_button,
                self.hold_button,
                self.skip_button,
            ):
                self.style().unpolish(child)
                self.style().polish(child)

    def set_voice(
        self,
        why: str | None,
        installed: bool,
        outcome: Outcome | None = None,
        prefs: FollowPrefs | None = None,
    ) -> None:
        """What the voice is doing about this call, from the newest update."""
        self._why = why
        self._installed = installed
        self._outcome = outcome
        prefs = prefs or FollowPrefs()
        self._held = prefs.held
        group = self._latest.talkgroup
        offered = installed and group is not None
        for button in (self.hold_button, self.skip_button):
            # Asked of the button itself: `isVisible` is false for every
            # child of a card that is not on screen yet.
            if button.isHidden() == offered:
                button.setVisible(offered)
        held = group is not None and prefs.held == group
        skipped = group is not None and group in prefs.skipped
        self.hold_button.setChecked(held)
        self.hold_button.setText("Holding" if held else "Hold")
        self.skip_button.setChecked(skipped)
        self.skip_button.setText("Skipped" if skipped else "Skip")
        self.update_from(self._latest)

    def set_level(self, level: Level) -> None:
        self.level = level
        self.update_from(self._latest)

    def set_nameable(self, nameable: bool) -> None:
        """Whether to offer Name: a talkgroup call, once the system has said who it is."""
        offered = nameable and self._latest.talkgroup is not None
        if self.name_button.isHidden() == offered:
            self.name_button.setVisible(offered)

    def _name_clicked(self) -> None:
        if self._latest.talkgroup is not None:
            self.nameRequested.emit(int(self._latest.talkgroup))

    def _hold_clicked(self) -> None:
        if self._latest.talkgroup is not None:
            self.holdRequested.emit(int(self._latest.talkgroup))

    def _skip_clicked(self) -> None:
        if self._latest.talkgroup is not None:
            self.skipRequested.emit(int(self._latest.talkgroup))


__all__ = [
    "DETAIL_SEPARATOR",
    "AWAY",
    "BADGE_TOPICS",
    "CALL_CARD_MIN_PX",
    "ENDED_TEXT",
    "HEARD_COLUMNS",
    "HEARD_TIPS",
    "HEARD_LEVELS",
    "INTRO_TITLE",
    "LINGER_S",
    "MAX_TALKGROUP",
    "RECENT_LIMIT",
    "RECORD_IDLE",
    "STOPPED",
    "CallCard",
    "CallLinger",
    "HoldState",
    "RecentSystem",
    "intro_paragraphs",
    "recent_entry",
    "recent_from_setting",
    "recent_name",
    "recent_text",
    "recent_to_setting",
    "remember",
    "call_badges",
    "call_detail",
    "call_facts",
    "call_title",
    "channel_text",
    "choices_text",
    "decoder_text",
    "ended_reason",
    "install_progress",
    "install_prompt",
    "outcome_text",
    "voice_text",
    "waiting_text",
    "clock_text",
    "duration_text",
    "heard_keys",
    "heard_row",
    "held_text",
    "hold_state",
    "import_text",
    "log_line",
    "mhz",
    "name_prompt",
    "names_text",
    "patch_text",
    "plan_text",
    "record_blocked",
    "recording_text",
    "remaining_text",
    "silent_reason",
    "skipped_text",
    "site_number",
    "site_text",
    "sites_intro",
    "speech_text",
    "status_text",
    "system_title",
    "talkgroup_name",
    "talking_placeholder",
    "typed_talkgroup",
]
