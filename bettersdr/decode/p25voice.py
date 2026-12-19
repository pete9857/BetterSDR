"""P25 voice: the calls the control channel announces, made audible.

The control channel says who is talking and where; dsd-neo plays them. The
child process, its sockets, its audio and its control link are
`decode/dsdneo.py`, shared with the listening screen's DMR. What is left
here is what is P25's about handing a call over, and the names the Trunked
page has always imported from this module.

Two things are P25's own:

* **Phase I is read on dsd-neo's CQPSK chain** (`-mq`). It is the
  differential phase over one symbol, which `decode/p25.py` found reads both
  the C4FM and the simulcast form of the control channel here, where the FM
  discriminator read the simulcast system 8 times in 53. Whether dsd-neo's
  chain behaves the same on a C4FM voice channel has not been checked: every
  call heard here so far was Phase II.
* **Phase II voice is scrambled** with a sequence seeded from the system's
  own identity - WACN, system ID and NAC - which the control channel has
  already read. Given them (`-X`), dsd-neo does not have to recover the code
  itself from the first scrambled bursts of every call. `VoiceSetup.identity`
  is those eleven hex digits.

Phase II keeps dsd-neo's two-channel layout, and with the other slot
switched off (`-V`) the one call plays in both ears.
"""

from __future__ import annotations

from .dsdneo import (
    AUDIO_RATE_HZ,
    CALL_ACTIVE,
    CALL_ENDED,
    CALL_IDLE,
    CHANNEL_CUTOFF_HZ,
    P25_PHASE_1,
    P25_PHASE_2,
    STREAM_RATE_HZ,
    SlotState,
    VoiceChannel,
    VoiceDecoder,
    VoiceSetup,
    VoiceState,
    command,
    mix_down,
    read_call,
    slot_mask,
    to_cs16,
)

PHASE_1 = P25_PHASE_1
PHASE_2 = P25_PHASE_2


def setup_for(
    tdma: bool,
    wacn: int | None = None,
    system_id: int | None = None,
    nac: int | None = None,
) -> VoiceSetup:
    """The decoder a call needs: Phase II on a TDMA channel, Phase I otherwise."""
    return VoiceSetup(PHASE_2 if tdma else PHASE_1, wacn, system_id, nac)


__all__ = [
    "AUDIO_RATE_HZ",
    "CALL_ACTIVE",
    "CALL_ENDED",
    "CALL_IDLE",
    "CHANNEL_CUTOFF_HZ",
    "PHASE_1",
    "PHASE_2",
    "STREAM_RATE_HZ",
    "SlotState",
    "VoiceChannel",
    "VoiceDecoder",
    "VoiceSetup",
    "VoiceState",
    "command",
    "mix_down",
    "read_call",
    "setup_for",
    "slot_mask",
    "to_cs16",
]
