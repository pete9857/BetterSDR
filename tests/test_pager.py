"""The pager decoder: both protocols on one tap, and one list out."""

from __future__ import annotations

import numpy as np
import pytest

from bettersdr.decode import flex, pager
from bettersdr.decode.flex import FlexPage, FlexState
from bettersdr.decode.pocsag import Page, PocsagState

from . import synth_flex, synth_pocsag

IF_RATE = 96_000.0
# The NFM demodulator's full-deviation scale: what a discriminator hands
# over is deviation divided by this.
SCALE = 2500.0


def receive(waveform: np.ndarray, *, block: int = 4096) -> pager.PagerState:
    receiver = pager.PagerReceiver(IF_RATE)
    for at in range(0, waveform.size, block):
        receiver.process(waveform[at : at + block])
    return receiver.snapshot()


def flex_frame(text: str, *, frame: int = 17) -> np.ndarray:
    mode = flex.MODES[flex.A_6400]
    body = [synth_flex.message_header(continued=False, fragment=3, number=2)]
    body += synth_flex.alpha_words(text)
    phases = [synth_flex.phase(capcode=1234567, body=body)]
    phases += [synth_flex.idle_phase() for _ in range(mode.phases - 1)]
    return synth_flex.transmit(phases, mode=mode, if_rate=IF_RATE, frame=frame) / SCALE


def pocsag_burst(text: str, *, baud: int = 1200) -> np.ndarray:
    pages = [(1234568, 3, synth_pocsag.alphanumeric(text))]
    bits = np.asarray(synth_pocsag.bitstream(pages))
    return synth_pocsag.deviation(bits, baud, IF_RATE)


# --------------------------------------------------------------------------
# Which protocol
# --------------------------------------------------------------------------


def test_a_flex_channel_is_read_as_flex_and_pocsag_stays_quiet():
    """Neither decoder finds anything in the other's traffic.

    Measured, not assumed: forty seconds of FLEX in every mode gave POCSAG no
    sync word, and POCSAG at every baud gave FLEX no frame. A false hit
    would need one protocol's data to spell the other's sync pattern, and
    the patterns were chosen so it does not. This is what lets both run at
    once rather than one being guessed from the band plan.
    """
    state = receive(flex_frame("BOILER 3 PRESSURE HIGH"))
    assert state.protocol == pager.FLEX
    assert state.pocsag.batches == 0
    assert state.flex.frames == 1
    assert [page.text for page in state.pages] == ["BOILER 3 PRESSURE HIGH"]
    assert state.baud == 6400
    assert state.mode == "6400/4"


def test_a_pocsag_channel_is_read_as_pocsag_and_flex_stays_quiet():
    state = receive(pocsag_burst("CALL SWITCHBOARD"))
    assert state.protocol == pager.POCSAG
    assert state.flex.frames == 0
    assert state.pocsag.batches > 0
    assert [page.text for page in state.pages] == ["CALL SWITCHBOARD"]
    assert state.baud == 1200
    assert state.mode is None


def test_nothing_is_found_in_noise():
    noise = np.random.default_rng(3).normal(0.0, 0.3, int(IF_RATE * 4))
    state = receive(noise)
    assert state.protocol is None
    assert state.heard == 0
    assert state.pages == ()
    assert state.baud is None
    assert state.quality == 0.0


def test_quality_is_the_protocol_being_heard_and_not_a_blend_of_both():
    # A FLEX channel's codeword count must not be diluted by the POCSAG
    # receiver's zero, or the other way round.
    state = pager.PagerState(
        flex=FlexState(codewords_ok=76, codewords_bad=24, frames=1),
        pocsag=PocsagState(codewords_ok=0, codewords_bad=1000, batches=0),
    )
    assert state.protocol == pager.FLEX
    assert state.quality == pytest.approx(0.76)
    assert (state.codewords_ok, state.codewords_bad) == (76, 24)


def test_a_channel_that_changed_protocol_reports_the_one_heard_last():
    """Both heard on one channel is a network that moved; the newer page wins."""
    old = Page(capcode=1, function=3, kind="alphanumeric", text="OLD", received=10.0)
    new = FlexPage(capcode=2, kind="alphanumeric", text="NEW", received=20.0)
    state = pager.PagerState(
        pocsag=PocsagState(pages=(old,), batches=3),
        flex=FlexState(pages=(new,), frames=2),
    )
    assert state.protocol == pager.FLEX
    other = pager.PagerState(
        pocsag=PocsagState(pages=(old,), batches=3),
        flex=FlexState(pages=(FlexPage(capcode=2, kind="tone", text="", received=5.0),),
                       frames=2),
    )
    assert other.protocol == pager.POCSAG


# --------------------------------------------------------------------------
# One list
# --------------------------------------------------------------------------


def test_pages_from_both_protocols_come_out_in_arrival_order_as_the_same_objects():
    """The log tells a page it has shown from one it has not by identity."""
    first = Page(capcode=1, function=3, kind="alphanumeric", text="A", received=1.0)
    second = FlexPage(capcode=2, kind="alphanumeric", text="B", received=2.0)
    third = Page(capcode=3, function=3, kind="alphanumeric", text="C", received=3.0)
    state = pager.PagerState(
        pocsag=PocsagState(pages=(first, third), batches=1),
        flex=FlexState(pages=(second,), frames=1),
    )
    assert [page.text for page in state.pages] == ["A", "B", "C"]
    assert state.pages[0] is first
    assert state.pages[1] is second
    assert state.heard == 2


def test_the_same_objects_come_back_from_one_snapshot_to_the_next():
    receiver = pager.PagerReceiver(IF_RATE)
    receiver.process(flex_frame("FIRST"))
    before = receiver.snapshot().pages
    receiver.process(np.zeros(4096))
    after = receiver.snapshot().pages
    assert len(before) == 1
    assert after[0] is before[0]


def test_reset_forgets_both_channels():
    receiver = pager.PagerReceiver(IF_RATE)
    receiver.process(flex_frame("GONE"))
    receiver.process(pocsag_burst("ALSO GONE"))
    assert receiver.snapshot().pages
    receiver.reset()
    state = receiver.snapshot()
    assert state.pages == ()
    assert state.heard == 0
    assert state.protocol is None


def test_a_narrow_if_is_refused_rather_than_read_badly():
    with pytest.raises(ValueError):
        pager.PagerReceiver(pager.MIN_IF_RATE_HZ / 2)


def test_is_flex_tells_the_two_kinds_of_page_apart():
    assert pager.is_flex(FlexPage(capcode=1, kind="tone", text=""))
    assert not pager.is_flex(Page(capcode=1, function=0, kind="tone", text=""))
