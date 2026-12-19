"""A DMR channel on the listening screen, made audible.

The listening path recognises a DMR channel for itself (`dmr.DmrWatch`);
dsd-neo plays it (`decode/dsdneo.py`). What is left here is the part that is
DMR's own and the engine's to apply: which decoder the reading asks for,
which of the channel's two slots is heard, and what the screen is told.

**Two slots, one voice.** A DMR repeater carries two conversations at once,
one in each 30 ms slot. dsd-neo writes them one to an ear, and the app
plays mono, so both at once would be two people talking over each other.
The slot that started first is the one heard, and it keeps the channel
until its call ends, the way a person listening would. Where the user has
picked a slot, that one is heard and nothing else. Either way the change
goes over dsd-neo's control link (`slots_onoff_set`) with no restart.

**An encrypted call is not played.** The app passes no keys and offers no
field for one, by Amendment 26's decision, so a slot dsd-neo reports
encrypted is never chosen, and nothing comes out while it is the only one
talking. The screen says it is encrypted, in the Trunked page's words.

Pure logic, like `p25follow.py`: the telemetry in, a slot out.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .dmr import DmrSniff
from .dsdneo import DMR, SlotState, VoiceSetup, VoiceState


def setup_for(reading: DmrSniff) -> VoiceSetup:
    """The decoder a channel needs: DMR, told which way round the transmitter is."""
    return VoiceSetup(DMR, inverted=reading.inverted)


class SlotRule:
    """Which slot of a DMR channel is heard, block by block.

    `preferred` is the user's choice, counted from 0 as dsd-neo counts
    them, or None to let the first call in have it. `playing` is the slot
    being heard now, or None while nobody clear is talking - when both slots
    are left on, so whichever speaks next is heard from its first syllable
    rather than after the telemetry has caught up.
    """

    def __init__(self, preferred: int | None = None) -> None:
        self.preferred = preferred
        self.playing: int | None = None

    def step(self, slots: Sequence[SlotState]) -> int | None:
        """The slot to tell the decoder to play, or None for both."""
        clear = [state.slot for state in slots if state.active and not state.encrypted]
        if self.preferred is not None:
            self.playing = self.preferred if self.preferred in clear else None
            return self.preferred
        if self.playing not in clear:
            self.playing = clear[0] if clear else None
        return self.playing

    def silenced(self, slots: Sequence[SlotState]) -> bool:
        """Whether what is coming out is an encrypted call and must not play.

        Only when no clear call has the channel: with one chosen, the other
        slot is switched off at the decoder and its audio never arrives.
        """
        if self.playing is not None:
            return False
        return any(state.active and state.encrypted for state in slots)


@dataclass(frozen=True)
class DmrStatus:
    """A DMR channel being listened to, for the screen. Safe across threads.

    `reading` is what the air has said of the channel (`dmr.DmrWatch`).
    `enabled` is the user's *Play digital voice*. `voice` is the decoder's
    own account where one is running; `slot` the slot being heard, from 0;
    and `audible` whether its audio is what the speakers are playing now.
    `error` is why the decoder is not running when it was wanted.
    """

    reading: DmrSniff
    enabled: bool = True
    voice: VoiceState | None = None
    slot: int | None = None
    audible: bool = False
    error: str = ""

    @property
    def talking(self) -> tuple[SlotState, ...]:
        """The slots carrying a call, the one being heard first."""
        if self.voice is None:
            return ()
        active = sorted(
            self.voice.active, key=lambda state: (state.slot != self.slot, state.slot)
        )
        return tuple(active)

    @property
    def heard(self) -> SlotState | None:
        """The call being played, if one is."""
        if self.voice is None or self.slot is None:
            return None
        state = self.voice.slot(self.slot)
        return state if state is not None and state.active else None

    @property
    def colour_code(self) -> int | None:
        """The colour code, the decoder's word first: it reads every burst."""
        heard = self.heard
        if heard is not None and heard.colour_code is not None:
            return heard.colour_code
        return self.reading.colour_code


__all__ = ["DMR", "DmrStatus", "SlotRule", "setup_for"]
