"""Tests for the POCSAG decoder, against a synthetic pager transmitter.

`tests/synth_pocsag.py` is the specification read forwards - preamble, sync
codeword, batches of eight frames, BCH checkword, 7-bit ASCII - so a round
trip through it exercises every step of the receiver reading it backwards.
Where a test plants a timing offset, an inverted deviation or a tuning error,
that is a fault the real air produces and the receiver has to survive on its
own.
"""

from __future__ import annotations

import numpy as np
import pytest

from bettersdr.decode import pocsag
from bettersdr.decode.pocsag import (
    IDLE_WORD,
    SYNC_WORD,
    PocsagReceiver,
    check,
    syndrome,
)
from bettersdr.dsp.demod import NfmDemodulator

from . import synth_pocsag

IF_RATE = 96_000.0


def _receive(
    signal: np.ndarray, block: int = 1_310, if_rate: float = IF_RATE
) -> PocsagReceiver:
    """Feed a whole transmission through in blocks, as the engine would.

    1,310 samples is what a 64 KB DSP block comes to at a 96 kHz IF, and no
    part of the chain is allowed to care: a stage that forgets its history at
    a block boundary ticks once per block, which is invisible in a one-shot
    test and obvious on air.
    """
    receiver = PocsagReceiver(if_rate)
    for start in range(0, signal.size, block):
        receiver.process(signal[start : start + block])
    return receiver


def _pages(receiver: PocsagReceiver) -> list:
    return [
        page for page in receiver.snapshot().pages if page.kind not in ("tone", "lost")
    ]


def _words_carrying(text: str) -> list[int]:
    """Message codewords holding exactly these characters, padding and all."""
    return synth_pocsag.alphanumeric(text)


def _transmit(pages, baud=1200, **kwargs) -> np.ndarray:
    bits = synth_pocsag.bitstream(pages)
    return synth_pocsag.deviation(bits, baud, IF_RATE, **kwargs)


# -- the checkword -----------------------------------------------------------


def test_the_checkword_matches_an_independent_long_division():
    for payload in (0x000000, 0x1FFFFF, 0x0ABCDE, 0x123456):
        word = synth_pocsag.codeword(payload)
        assert syndrome(word) == 0
        assert check(word) == (word, 0)


def test_the_standard_constants_check_out_as_codewords():
    # Both are real codewords, which is the cheapest possible confirmation
    # that the polynomial and the bit order are the ones the standard means.
    assert check(SYNC_WORD) == (SYNC_WORD, 0)
    assert check(IDLE_WORD) == (IDLE_WORD, 0)


def test_one_bad_bit_is_repaired_and_two_are_refused():
    word = synth_pocsag.codeword(0x0ABCDE)
    for bit in range(32):
        assert check(word ^ (1 << bit)) == (word, 1)
    for first in range(0, 32, 7):
        for second in range(first + 1, 32, 5):
            assert check(word ^ (1 << first) ^ (1 << second)) is None


# -- reading a message off the air -------------------------------------------


@pytest.mark.parametrize("baud", [512, 1200, 2400])
def test_an_alphanumeric_page_comes_back_whole_at_every_rate(baud):
    message = "CALL SWITCHBOARD EXT 4471"
    signal = _transmit([(1234568, 3, synth_pocsag.alphanumeric(message))], baud=baud)
    pages = _pages(_receive(signal))
    assert len(pages) == 1
    assert pages[0].capcode == 1234568
    assert pages[0].kind == "alphanumeric"
    assert pages[0].text == message
    assert pages[0].baud == baud


def test_a_numeric_page_comes_back_as_its_digits():
    signal = _transmit([(45678, 0, synth_pocsag.numeric("206-555-0142"))])
    pages = _pages(_receive(signal))
    assert len(pages) == 1
    assert pages[0].kind == "numeric"
    assert pages[0].text.startswith("206-555-0142")


@pytest.mark.parametrize("function", [0, 1, 2])
def test_text_sent_on_the_wrong_function_bits_is_still_read_as_text(function):
    # The fault this fixes: real networks carry alphanumeric pages on function
    # 0, and reading one as numeric produced a wall of digits and brackets -
    # "22U)0784-2U U-1 *9U06-*85" for a message that read "VCCTermA5.0-1111".
    # The numeric reading never fails and never comes back empty, so it can
    # only be overruled by asking whether the other reading is words.
    message = "VCCTermA5.0-1111 CALL EXT 4471"
    signal = _transmit([(1234568, function, synth_pocsag.alphanumeric(message))])
    pages = _pages(_receive(signal))
    assert len(pages) == 1
    assert pages[0].kind == "alphanumeric"
    assert pages[0].text == message
    # Both readings are kept whichever one is shown, so a doubtful page can
    # still be looked at the other way round.
    assert pages[0].alpha == message
    assert pages[0].numeric and pages[0].numeric != message


def test_a_telephone_number_is_not_talked_into_being_text():
    # The other half of the bargain. A numeric page read as ASCII is junk, and
    # junk must not be mistaken for words - so the test that overrules the
    # function bits demands a whole reading of message characters.
    for digits in ("206-555-0142", "18005550199", "0-2200", "911", "4471"):
        signal = _transmit([(45678, 0, synth_pocsag.numeric(digits))])
        pages = _pages(_receive(signal))
        assert len(pages) == 1, digits
        assert pages[0].kind == "numeric", (digits, pages[0].alpha)
        assert pages[0].text.startswith(digits)


def test_a_numeric_page_announced_as_text_stays_numeric():
    # Function 3 lowers the bar for the alphanumeric reading; it does not
    # remove it. A reading that is mostly control characters is not words.
    signal = _transmit([(45678, 3, synth_pocsag.numeric("206-555-0142" * 3))])
    pages = _pages(_receive(signal))
    assert len(pages) == 1
    assert pages[0].kind == "numeric"
    assert pages[0].text.startswith("206-555-0142")


def test_a_lost_codeword_does_not_take_the_rest_of_the_message_with_it():
    # The fault this fixes, and it was the expensive one. A message codeword
    # that fails its checkword used to be dropped from the list. Twenty bits
    # do not divide into sevens, so dropping one did not cost three
    # characters - it shifted every character after it into the gap, and the
    # shifted bits sooner or later spelled an ETX and cut the page off there.
    # "SNO911: PAGEGATEWAY UNIT 12 RESPOND" came back as "SNOt@".
    message = "SNO911: PAGEGATEWAY UNIT 12 RESPOND 1400 BLK MAIN ST"
    words = synth_pocsag.alphanumeric(message)
    # Two bad bits in one codeword is refused rather than repaired, which is
    # exactly what a fade does to one.
    for index in (1, 9):
        broken = list(words)
        broken[index] ^= 0b101000
        signal = _transmit([(1234568, 0, broken)])
        pages = _pages(_receive(signal))
        assert len(pages) == 1
        page = pages[0]
        assert page.kind == "alphanumeric"
        assert page.errors == 1
        # The hole is marked, and everything on both sides of it is where it
        # was sent - the head and the tail of the message both survive.
        assert pocsag.LOST_CHAR in page.text
        # The tail is the half that used to be destroyed, and the message is
        # still exactly as long as it was sent - the hole displaced nothing.
        assert page.text.endswith("BLK MAIN ST")
        assert len(page.text) == len(message)
        intact = [
            (a, b)
            for a, b in zip(page.text, message, strict=True)
            if a != pocsag.LOST_CHAR
        ]
        assert all(a == b for a, b in intact)
        assert len(intact) >= len(message) - 8


def test_a_hole_is_not_counted_against_a_message_that_is_plainly_words():
    # A LOST_CHAR is a hole, not a character: the receiver knows it did not
    # read those bits. Counting holes against the reading would mean a page
    # that lost a codeword argued less convincingly that it was text than the
    # same page with the damage hidden, which is backwards.
    damaged = "SNO911: " + pocsag.LOST_CHAR * 4 + "GATEWAY UNIT 12 RESPOND"
    assert pocsag._text_share(damaged) == 1.0
    assert pocsag._reads_as_text(damaged)
    # But a page that is mostly hole has not been read, whatever the little
    # that came back looks like.
    assert not pocsag._reads_as_text(pocsag.LOST_CHAR * 40 + "CALL")


def test_the_padding_on_the_last_codeword_is_not_evidence_against_a_page():
    # Twenty bits do not divide into sevens, so the last codeword of a message
    # nearly always has bits left over and what they spell is padding. A real
    # page read `SNO911: PAGEGA` followed by a NAK, a SYN and a newline, and
    # those two control characters were enough to drag it under the bar and
    # show a wall of digits instead - on characters that `_display` was going
    # to drop before anybody saw them.
    padded = "SNO911: PAGEGA" + chr(0x14) + chr(0x16) + "\n"
    trimmed = pocsag._alphanumeric(_words_carrying(padded))
    assert trimmed == "SNO911: PAGEGA"
    assert pocsag._reads_as_text(trimmed)


def test_a_message_lost_to_a_weak_signal_is_not_called_a_beep():
    # An address with nothing readable after it is two different events. A
    # tone-only page is a pager beeping the way it was asked to; a page whose
    # every codeword failed is this receiver failing. Reporting both as a
    # beep is the app taking credit for its own bad afternoon.
    words = [word ^ 0b101000 for word in synth_pocsag.alphanumeric("LOST")]
    signal = _transmit([(654320, 3, words)])
    pages = _receive(signal).snapshot().pages
    assert len(pages) == 1
    assert pages[0].kind == "lost"
    assert pages[0].errors == len(words)
    assert pages[0].label == "Message lost - too damaged to read"
    # And the genuine beep is still a beep - see the test above this one.


def test_the_capcode_carries_the_frame_it_arrived_in():
    # The low three bits are never transmitted; they are which of the eight
    # frames the address codeword was placed in. A decoder that ignores that
    # gets every capcode wrong by up to seven and looks almost right.
    capcodes = [1000000 + offset for offset in range(8)]
    signal = _transmit(
        [(code, 3, synth_pocsag.alphanumeric(f"N{code % 10}")) for code in capcodes]
    )
    assert [page.capcode for page in _pages(_receive(signal))] == capcodes


def test_several_pages_in_one_transmission_all_arrive():
    messages = ["FIRST ONE", "SECOND MESSAGE HERE", "THIRD"]
    signal = _transmit(
        [
            (900008 + index, 3, synth_pocsag.alphanumeric(text))
            for index, text in enumerate(messages)
        ]
    )
    assert [page.text for page in _pages(_receive(signal))] == messages


def test_a_message_spanning_several_batches_is_not_cut_in_half():
    long_message = "THE QUICK BROWN FOX JUMPS OVER THE LAZY DOG " * 3
    signal = _transmit([(777776, 3, synth_pocsag.alphanumeric(long_message))])
    pages = _pages(_receive(signal))
    assert len(pages) == 1
    assert pages[0].text == long_message.rstrip()


def test_a_page_with_no_message_is_reported_as_a_beep():
    signal = _transmit([(654320, 1, [])])
    pages = _receive(signal).snapshot().pages
    assert len(pages) == 1
    assert pages[0].kind == "tone"
    assert pages[0].label == "Beep - no message"


def test_a_beep_stays_a_beep_when_the_idle_behind_it_takes_a_hit():
    # The fault a user found on air: a channel reading 94% of its codewords
    # intact, and page after page reported as a message lost to a weak signal.
    # A beep is an address with an idle behind it, and two bad bits anywhere
    # in that idle were enough to make the receiver blame the signal for a
    # message nobody ever sent. The idle is a fixed constant six bits from the
    # nearest other codeword, so a word two bits from it could not have been
    # anything else - and knowing that is what ends the page.
    for flips in (0b101000, 0b1000000001, 0b11):
        signal = _transmit([(654320, 1, [IDLE_WORD ^ flips])])
        state = _receive(signal).snapshot()
        assert len(state.pages) == 1
        assert state.pages[0].kind == "tone"
        assert state.pages[0].errors == 0
        # Recovered, not excused: the codeword did not arrive intact and the
        # quality figure still says so.
        assert state.codewords_bad == 1


def test_a_damaged_idle_ends_a_message_instead_of_holing_it():
    # The same recovery in the middle of a transmission. Without it the idle
    # that closes the message is taken for another codeword of it, and the
    # page ends with a hole that was never sent.
    message = "CALL SWITCHBOARD X4491"
    words = synth_pocsag.alphanumeric(message)
    signal = _transmit([(654320, 3, [*words, IDLE_WORD ^ 0b1100])])
    pages = _pages(_receive(signal))
    assert len(pages) == 1
    assert pages[0].text == message
    assert pocsag.LOST_CHAR not in pages[0].text
    assert pages[0].errors == 0


def test_a_word_far_from_the_idle_is_still_refused():
    # The recovery is a known constant recognised at two bits, not error
    # correction by another name. A message codeword that failed its
    # checkword is a hole, exactly as before.
    words = synth_pocsag.alphanumeric("SNO911: PAGEGATEWAY UNIT 12")
    broken = list(words)
    broken[1] ^= 0b101000
    pages = _pages(_receive(_transmit([(654320, 3, broken)])))
    assert len(pages) == 1
    assert pages[0].errors == 1
    assert pocsag.LOST_CHAR in pages[0].text


# -- the things the air does to it -------------------------------------------


def test_inverted_deviation_reads_the_same_message():
    # Which way round the deviation runs depends on the transmitter and on
    # which side of the tuner the channel landed. The sync codeword is what
    # says which it was, and both readings have to give the same text.
    message = "POLARITY DOES NOT MATTER"
    words = synth_pocsag.alphanumeric(message)
    for invert in (False, True):
        signal = _transmit([(112232, 3, words)], invert=invert)
        assert [page.text for page in _pages(_receive(signal))] == [message]


@pytest.mark.parametrize("offset", [0.0, 0.17, 0.31, 0.5, 0.73, 0.94])
def test_an_arbitrary_arrival_phase_decodes_just_as_well(offset):
    # A transmission starts whenever it starts. A decoder that only works at
    # one alignment passes a fixed test and fails on air, which is the exact
    # shape of the ADS-B slicing bug this test exists to rule out.
    message = "ARRIVED MID SAMPLE"
    signal = _transmit([(334456, 3, synth_pocsag.alphanumeric(message))], offset=offset)
    assert [page.text for page in _pages(_receive(signal))] == [message]


def test_a_tuning_error_offsets_the_slicer_and_is_tracked_out():
    # An FM discriminator sits off zero by however far the tuning is off. At
    # a quarter of full deviation a fixed threshold at zero reads every bit
    # as a one.
    message = "OFF FREQUENCY"
    signal = synth_pocsag.channel(
        _transmit([(556678, 3, synth_pocsag.alphanumeric(message))]), dc=0.25
    )
    assert [page.text for page in _pages(_receive(signal))] == [message]


def test_a_transmitter_clock_a_hundred_ppm_out_still_reads():
    message = "SOMEBODY ELSES CLOCK"
    signal = _transmit([(778890, 3, synth_pocsag.alphanumeric(message))], ppm=100.0)
    assert [page.text for page in _pages(_receive(signal))] == [message]


def test_a_page_survives_noise():
    message = "NOISY BUT LEGIBLE"
    signal = synth_pocsag.channel(
        _transmit([(223344, 3, synth_pocsag.alphanumeric(message))]),
        noise=0.15,
        seed=7,
    )
    assert [page.text for page in _pages(_receive(signal))] == [message]


def test_the_block_size_does_not_change_what_is_decoded():
    message = "BLOCK BOUNDARIES ARE NOT AUDIBLE"
    signal = _transmit([(998874, 3, synth_pocsag.alphanumeric(message))])
    for block in (256, 1_310, 4_096, 32_768):
        assert [page.text for page in _pages(_receive(signal, block=block))] == [message]


def test_noise_alone_decodes_to_nothing_rather_than_to_something():
    noise = np.random.default_rng(3).normal(0.0, 1.0, int(IF_RATE * 3))
    state = _receive(noise).snapshot()
    assert state.pages == ()


def test_silence_decodes_to_nothing():
    state = _receive(np.zeros(int(IF_RATE * 2))).snapshot()
    assert state.pages == ()


def test_reset_forgets_the_previous_transmitter():
    signal = _transmit([(123456, 3, synth_pocsag.alphanumeric("BEFORE"))])
    receiver = _receive(signal)
    assert receiver.snapshot().pages
    receiver.reset()
    state = receiver.snapshot()
    assert state.pages == ()
    assert state.codewords_ok == 0
    assert state.baud is None


def test_a_narrow_if_is_refused_rather_than_decoded_badly():
    with pytest.raises(ValueError):
        PocsagReceiver(8_000.0)


def test_the_reported_rate_is_the_one_that_produced_the_pages():
    signal = _transmit([(556670, 3, synth_pocsag.alphanumeric("RATE"))], baud=2400)
    assert _receive(signal).snapshot().baud == 2400


# -- through the radio -------------------------------------------------------


def test_a_page_is_read_through_the_fm_demodulator():
    """End to end: FSK on a carrier, through the NFM path, out as text.

    This is the only test that exercises the tap the engine actually uses -
    the discriminator output, before the audio filter has rounded the corners
    off the bits and before any squelch could have muted them.
    """
    rate = 2_400_000.0
    message = "OFF THE AIR AND ONTO THE SCREEN"
    bits = synth_pocsag.bitstream([(1400008, 3, synth_pocsag.alphanumeric(message))])
    baseband = synth_pocsag.deviation(bits, 1200, rate, lead=0.05)
    # Phase is the integral of instantaneous frequency, so the deviation
    # accumulates rather than being written into the phase directly.
    phase = np.cumsum(2 * np.pi * 4_500.0 * baseband / rate)
    iq = (0.4 * np.exp(1j * phase)).astype(np.complex64)

    demod = NfmDemodulator(rate, bandwidth_hz=20_000.0)
    assert demod.if_rate == 96_000.0
    receiver = PocsagReceiver(demod.if_rate)
    # `data_sink`, not `mpx_sink`: the pager decoder has a tap of its own, so
    # that attaching one decoder can never quietly detach the other.
    demod.data_sink = receiver
    for start in range(0, iq.size, 32_768):
        demod.process(iq[start : start + 32_768])

    pages = _pages(receiver)
    assert [page.text for page in pages] == [message]
    assert pages[0].capcode == 1400008
