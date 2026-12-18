"""Following calls on a trunked system with one dongle.

A call is on a different frequency from the control channel, and on the
Motorola system here the voice channels are spread across 851-860 MHz, far
wider than any window the dongle can take. So playing a call means leaving
the control channel for the length of it and coming back - which is what
every one-dongle trunk tracker does - and while the radio is away the control
channel is not being read at all: nothing new is heard, and the system could
move its control channel without anybody noticing.

That makes the call's hang time and the hunt's patience one decision, made
here, on the receiver's sample clock (`P25Receiver.seconds`, kept running
through the excursion by `P25Receiver.idle`). Pure logic, like
`ControlHunt`: no radio, no decoder, no Qt, and every timer testable without
waiting for it.

**Which call.** One that the user's choices allow - talkgroup calls only, not
encrypted, not skipped, the held talkgroup if one is held - on a channel whose
plan has been heard, and mentioned on the control channel in the last
`FRESH_S`. Of those, an emergency first; then, for a few seconds after a call
ends, the same talkgroup again, because the answer to a question is the
other half of it; then the newest, which is the one with the most of itself
still to come.

**When to come back.** As soon as the evidence says the call is over, from
the most direct evidence there is: the decoder's own report that the slot
ended or turned out encrypted, when its control API answers; failing that,
`HANG_S` of silence after the voice; and if no voice arrives at all within
`ACQUIRE_S`, the call is given up as one that cannot be heard. A call that
is followed once is never followed again: its grant repeats on the control
channel for as long as it runs, and going back to it would be a loop.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .p25 import Call, P25State
from .p25voice import SlotState

# How long after arriving on a voice channel the first audio has to come.
# The excursion itself costs the retune and its fence (tens of ms), dsd-neo's
# reconnect and resync, and on Phase II a superframe of 360 ms before the
# first voice can be decoded. Three seconds is generous for all of it;
# beyond that the call is encrypted with nothing in the grant to say so, too
# weak to decode, or already over.
ACQUIRE_S = 3.0
# How much silence after the voice ends a call. dsd-neo writes the frames of
# a lost burst as silence and keeps writing while the radio is keyed, so a
# second and a half of nothing is the transmitter gone; the grant for the
# reply, if there is one, is waiting on the control channel.
HANG_S = 1.5
# How long after a call on one talkgroup a new call on the same talkgroup
# wins over everything but an emergency: long enough for somebody to answer.
CONVERSATION_S = 5.0
# How recently the control channel must have mentioned a call for it to be
# worth going to. A grant repeats every 0.3 s while the call runs - 99% of
# the gaps measured were under 1.2 s - so a call quieter than this for longer
# has probably ended and is only waiting out `CALL_HOLD_S` on the list.
FRESH_S = 1.2
# How long a followed call is remembered, so that it is not followed twice.
TRIED_S = 120.0
# The loudest sample in a block of decoded audio below which it counts as
# silence (-60 dBFS). dsd-neo levels speech to -20 dBFS; this is what a lost
# burst or a muted encrypted frame is, not what a quiet talker is.
VOICE_FLOOR = 0.001

# Why a followed call was left. Words for each are the page's business.
ENDED = "ended"
NO_VOICE = "no-voice"
ENCRYPTED = "encrypted"
STOPPED = "stopped"
SKIPPED = "skipped"
DECODER = "decoder"
MOVED = "moved"


@dataclass(frozen=True)
class FollowPrefs:
    """What the user has asked to hear. Set on the GUI thread, read on the DSP one."""

    enabled: bool = False
    held: int | None = None
    skipped: frozenset[int] = frozenset()

    def allows(self, talkgroup: int) -> bool:
        if talkgroup in self.skipped:
            return False
        return self.held is None or talkgroup == self.held


@dataclass(frozen=True)
class Target:
    """The call the radio has gone to listen to."""

    talkgroup: int
    frequency_hz: int
    slot: int | None
    tdma: bool
    channel: int
    started: float
    source: int | None = None
    emergency: bool = False

    @property
    def key(self) -> tuple[int, int, float]:
        """One call, as opposed to one talkgroup: the grant that started it."""
        return (self.talkgroup, self.channel, self.started)

    @classmethod
    def from_call(cls, call: Call) -> Target:
        return cls(
            talkgroup=int(call.talkgroup or 0),
            frequency_hz=int(call.channel.frequency_hz or 0),
            slot=call.channel.slot,
            tdma=call.channel.tdma,
            channel=call.channel.number,
            started=call.started,
            source=call.source,
            emergency=call.emergency,
        )


@dataclass(frozen=True)
class Outcome:
    """What happened to the last call followed, for the page to say."""

    talkgroup: int
    reason: str
    heard_s: float
    seconds: float


# Why a call on the list is not the one playing, for the page's call cards.
WHY_PLAYING = "playing"
WHY_OFF = "off"
WHY_ENCRYPTED = "encrypted"
WHY_PRIVATE = "private"
WHY_SKIPPED = "skipped"
WHY_HELD_OTHER = "held-other"
WHY_NO_PLAN = "no-plan"
WHY_NO_IDENTITY = "no-identity"
WHY_BUSY = "busy"
WHY_TRIED = "tried"
WHY_STALE = "stale"
WHY_WAITING = "waiting"


def phase_two_ready(state: P25State) -> bool:
    """Whether the system's identity is known well enough to unscramble Phase II."""
    return bool(state.wacn and state.system_id and state.nac)


@dataclass
class Follower:
    """Which call to go to, and when to come back from it."""

    following: Target | None = None
    arrived: float = 0.0
    first_voice: float | None = None
    last_voice: float | None = None
    last: Outcome | None = None
    _tried: dict[tuple[int, int, float], float] = field(default_factory=dict)

    # -- on the control channel ---------------------------------------------

    def why_not(self, call: Call, state: P25State, prefs: FollowPrefs, now: float) -> str:
        """Why `call` is not playing, or `WHY_WAITING` if nothing stops it.

        One answer per call, in the order a person would want to be told:
        what the user chose first, then what the system makes impossible,
        then what is merely a matter of the one radio being busy.
        """
        following = self.following
        if (
            following is not None
            and call.talkgroup == following.talkgroup
            and call.channel.number == following.channel
        ):
            return WHY_PLAYING
        if call.talkgroup is None:
            return WHY_PRIVATE
        if call.encrypted is True:
            return WHY_ENCRYPTED
        if not prefs.enabled:
            return WHY_OFF
        if call.talkgroup in prefs.skipped:
            return WHY_SKIPPED
        if prefs.held is not None and call.talkgroup != prefs.held:
            return WHY_HELD_OTHER
        if call.channel.frequency_hz is None:
            return WHY_NO_PLAN
        if call.channel.tdma and not phase_two_ready(state):
            return WHY_NO_IDENTITY
        if self.following is not None:
            return WHY_BUSY
        if Target.from_call(call).key in self._tried:
            return WHY_TRIED
        if now - call.updated > FRESH_S:
            return WHY_STALE
        return WHY_WAITING

    def candidates(self, now: float, state: P25State, prefs: FollowPrefs) -> list[Call]:
        """Every call that could be gone to now, best first."""
        self._forget(now)
        found = [
            call
            for call in state.calls
            if self.why_not(call, state, prefs, now) == WHY_WAITING
        ]
        last = self.last

        def rank(call: Call) -> tuple:
            conversation = (
                last is not None
                and call.talkgroup == last.talkgroup
                and now - last.seconds <= CONVERSATION_S
            )
            return (not call.emergency, not conversation, -call.started)

        return sorted(found, key=rank)

    def choose(self, now: float, state: P25State, prefs: FollowPrefs) -> Target | None:
        """The call to go to now, or None to stay on the control channel."""
        if self.following is not None or not prefs.enabled:
            return None
        found = self.candidates(now, state, prefs)
        return Target.from_call(found[0]) if found else None

    def _forget(self, now: float) -> None:
        for key, when in list(self._tried.items()):
            if now - when > TRIED_S:
                del self._tried[key]

    # -- on a voice channel --------------------------------------------------

    def arrive(self, now: float, target: Target) -> None:
        self.following = target
        self.arrived = now
        self.first_voice = None
        self.last_voice = None
        self._tried[target.key] = now

    def heard(self, now: float) -> None:
        """Audio louder than `VOICE_FLOOR` arrived from the decoder."""
        if self.following is None:
            return
        if self.first_voice is None:
            self.first_voice = now
        self.last_voice = now

    def step(
        self,
        now: float,
        prefs: FollowPrefs,
        slot: SlotState | None = None,
        decoder_running: bool = True,
    ) -> str | None:
        """A reason to go back to the control channel now, or None to stay.

        `slot` is the decoder's telemetry for the slot being followed, when
        its control API is answering. It is only believed about the call it
        names: a slot carrying another talkgroup is left to the timers, since
        a report from before the retune can still be in flight.
        """
        target = self.following
        if target is None:
            return None
        if not decoder_running:
            return DECODER
        if not prefs.enabled:
            return STOPPED
        if not prefs.allows(target.talkgroup):
            return SKIPPED
        if slot is not None and slot.talkgroup == target.talkgroup:
            if slot.encrypted:
                return ENCRYPTED
            if slot.ended and self.last_voice is not None:
                return ENDED
        if self.last_voice is None:
            return NO_VOICE if now - self.arrived > ACQUIRE_S else None
        if now - self.last_voice > HANG_S:
            return ENDED
        return None

    def leave(self, now: float, reason: str) -> Outcome | None:
        """Back to the control channel. Returns what to say about the call."""
        target = self.following
        if target is None:
            return None
        heard = 0.0
        if self.first_voice is not None and self.last_voice is not None:
            heard = self.last_voice - self.first_voice
        # A conversation is timed from the end of the voice, not from the
        # moment the hang time ran out.
        ended = self.last_voice if self.last_voice is not None else now
        self.last = Outcome(target.talkgroup, reason, heard, ended)
        self.following = None
        self.first_voice = None
        self.last_voice = None
        return self.last


__all__ = [
    "ACQUIRE_S",
    "CONVERSATION_S",
    "DECODER",
    "ENCRYPTED",
    "ENDED",
    "FRESH_S",
    "HANG_S",
    "MOVED",
    "NO_VOICE",
    "SKIPPED",
    "STOPPED",
    "VOICE_FLOOR",
    "WHY_BUSY",
    "WHY_ENCRYPTED",
    "WHY_HELD_OTHER",
    "WHY_NO_IDENTITY",
    "WHY_NO_PLAN",
    "WHY_OFF",
    "WHY_PLAYING",
    "WHY_PRIVATE",
    "WHY_SKIPPED",
    "WHY_STALE",
    "WHY_TRIED",
    "WHY_WAITING",
    "FollowPrefs",
    "Follower",
    "Outcome",
    "Target",
    "phase_two_ready",
]
