"""The pager decoder: POCSAG and FLEX on one channel, at the same time.

Two protocols carry pager traffic in this country and a receiver tuned to a
channel has no way of knowing which it is about to hear. On this machine
152.007394 MHz is POCSAG and every busy channel between 929 and 932 MHz is
FLEX - measured on air on 2026-09-10 - and the band plan cannot say which is
which, because both are licensed to the same carriers on the same channels
and a network moves from one to the other without telling anybody.

So the question is not detected; both decoders run and whichever finds its
sync word answers. That is the same bargain `decode/pocsag.py` makes with its
three baud rates, and it costs the same: measured against the NFM
demodulator's 96 kHz output, each receiver idles at 1% of a core on a channel
carrying nothing it recognises, FLEX runs at 3.5% while it is decoding, and
neither ever finds anything in the other's traffic - 40 s of solid FLEX in
all four modes gave POCSAG no sync word at all, and POCSAG at every baud gave
FLEX no frame. A false hit would need one protocol's data to spell the other's
sync pattern to within a couple of bits, and the patterns were chosen so it
does not.

This is one object on the demodulator's data slot rather than two, and not
only for tidiness. The slot is single, and the rule in `dsp/demod.py` is that
two things sharing one slot is a fault waiting for its moment; putting the
fan-out here means the demodulator still has exactly one listener, and it is
this module's job to keep the two receivers from ever needing to know about
each other. What comes out is one list of pages, in the order they arrived,
whichever protocol carried them - because the screen they go to is a list of
somebody's messages, and a reader does not care how they were sent.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .flex import FlexPage, FlexReceiver, FlexState
from .pocsag import MIN_IF_RATE_HZ, Page, PocsagReceiver, PocsagState

POCSAG = "POCSAG"
FLEX = "FLEX"

# What a page is, whichever protocol carried it. The two are shaped alike on
# purpose - see `flex.FlexPage` - and the log reads the fields they share.
AnyPage = Page | FlexPage


@dataclass(frozen=True)
class PagerState:
    """Everything heard on this channel, from both decoders. Immutable.

    `pages` is the two receivers' lists merged by arrival time and holding
    the receivers' own page objects, because the log tells a page it has
    shown from one it has not by identity. `protocol` is which of the two has
    been heard here, or None while neither has - which is the difference
    between a quiet pager channel and a channel that is not one. `heard` is
    how many times the channel has proved itself: POCSAG batches plus FLEX
    frames, and one is enough for the log to earn its place on screen.
    """

    pocsag: PocsagState = PocsagState()
    flex: FlexState = FlexState()

    @property
    def pages(self) -> tuple[AnyPage, ...]:
        if not self.flex.pages:
            return self.pocsag.pages
        if not self.pocsag.pages:
            return self.flex.pages
        merged: list[AnyPage] = [*self.pocsag.pages, *self.flex.pages]
        merged.sort(key=lambda page: page.received)
        return tuple(merged)

    @property
    def heard(self) -> int:
        return self.pocsag.batches + self.flex.frames

    @property
    def protocol(self) -> str | None:
        """Which protocol this channel carries, once one has been heard.

        Both having been heard on one channel would mean the network changed
        protocol under the receiver, and in that case the one heard most
        recently is the answer - judged by the newest page, and by codeword
        count where neither has yet produced a page.
        """
        if not self.flex.frames:
            return POCSAG if self.pocsag.batches else None
        if not self.pocsag.batches:
            return FLEX
        latest_pocsag = max((page.received for page in self.pocsag.pages), default=0.0)
        latest_flex = max((page.received for page in self.flex.pages), default=0.0)
        if latest_pocsag != latest_flex:
            return POCSAG if latest_pocsag > latest_flex else FLEX
        return POCSAG if self.pocsag.codewords_ok >= self.flex.codewords_ok else FLEX

    @property
    def baud(self) -> int | None:
        """The bit rate of whichever protocol is being read, for the status line."""
        protocol = self.protocol
        if protocol == POCSAG:
            return self.pocsag.baud
        if protocol == FLEX:
            return self.flex.baud
        return None

    @property
    def mode(self) -> str | None:
        """The FLEX mode name, bits per second over levels, where FLEX is what is here."""
        return self.flex.mode if self.protocol == FLEX else None

    @property
    def codewords_ok(self) -> int:
        return self._active_codewords()[0]

    @property
    def codewords_bad(self) -> int:
        return self._active_codewords()[1]

    def _active_codewords(self) -> tuple[int, int]:
        protocol = self.protocol
        if protocol == POCSAG:
            return self.pocsag.codewords_ok, self.pocsag.codewords_bad
        if protocol == FLEX:
            return self.flex.codewords_ok, self.flex.codewords_bad
        return 0, 0

    @property
    def quality(self) -> float:
        """Share of codewords that arrived intact, 0 to 1, for the protocol heard."""
        ok, bad = self._active_codewords()
        total = ok + bad
        return ok / total if total else 0.0


class PagerReceiver:
    """Both pager decoders behind one `process`, on the demodulator's data slot.

    Discriminator output in, the same block to each receiver, `PagerState`
    out. Nothing here looks at the samples: which protocol is on the channel
    is a question only the receivers can answer, and they answer it by
    finding their own sync word or not.
    """

    def __init__(self, if_rate: float) -> None:
        if if_rate < MIN_IF_RATE_HZ:
            raise ValueError(f"IF rate {if_rate:.0f} Hz is too narrow for pager data")
        self._if_rate = float(if_rate)
        self.pocsag = PocsagReceiver(self._if_rate)
        self.flex = FlexReceiver(self._if_rate)

    @property
    def if_rate(self) -> float:
        return self._if_rate

    @property
    def flex_heard(self) -> bool:
        """Whether this channel has been shown to carry FLEX.

        The one thing the engine wants to know on every block. FLEX is the
        half that needs a gapless sample stream - a frame is sliced whole
        from one anchor - and POCSAG is the half that does not, so the
        stream is asked for once a frame has been read and not before: on
        the ordinary two-way channel it would cost an audible blip on every
        retune for a decoder that finds nothing there.
        """
        return self.flex.frames > 0

    def reset(self) -> None:
        """Start again - after a retune there is a different transmitter."""
        self.pocsag.reset()
        self.flex.reset()

    def process(self, discriminator: np.ndarray) -> None:
        self.pocsag.process(discriminator)
        self.flex.process(discriminator)

    def snapshot(self) -> PagerState:
        return PagerState(pocsag=self.pocsag.snapshot(), flex=self.flex.snapshot())


def is_flex(page: AnyPage) -> bool:
    """Which protocol carried a page, for a screen that shows both kinds."""
    return isinstance(page, FlexPage)


__all__ = [
    "FLEX",
    "MIN_IF_RATE_HZ",
    "POCSAG",
    "AnyPage",
    "PagerReceiver",
    "PagerState",
    "is_flex",
]
