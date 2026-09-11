"""FLEX: the protocol arithmetic, and a message through the whole receiver."""

from __future__ import annotations

import numpy as np
import pytest

from bettersdr.decode import flex
from bettersdr.decode.pocsag import check

from . import synth_flex

IF_RATE = 96_000.0


def receive(waveform: np.ndarray, *, block: int = 4096) -> flex.FlexState:
    """Feed a deviation waveform through in blocks, as the demodulator does.

    In blocks on purpose: a stage that forgets its history at a block boundary
    is invisible in a single-buffer test and obvious on air, and this receiver
    has to carry a frame and a half of samples across those boundaries.
    """
    receiver = flex.FlexReceiver(IF_RATE)
    scale = 2500.0  # the NFM demodulator's full-deviation scale
    for at in range(0, waveform.size, block):
        receiver.process(waveform[at : at + block] / scale)
    return receiver.snapshot()


# --------------------------------------------------------------------------
# Words and fields
# --------------------------------------------------------------------------


def test_codeword_round_trips_through_the_shared_bch_check():
    for fields in (0, 1, 0x1FFFFF, 0x0AAAAA, 0x155555, 12345):
        word = synth_flex.encode(fields)
        checked = check(word)
        assert checked is not None, f"{fields:#08x} did not check out"
        assert checked[0] == word
        assert flex._fields(word) == fields


def test_a_single_bit_error_is_corrected_and_a_double_is_refused():
    word = synth_flex.encode(0x123456)
    for bit in range(32):
        checked = check(word ^ (1 << bit))
        assert checked == (word, 1)
    assert check(word ^ 0b11) is None


def test_fields_are_numbered_from_the_first_bit_transmitted():
    # Information bit 0 is the top bit of the codeword, which is the opposite
    # end from POCSAG. A field written at offset 4 has to read back at 4.
    word = synth_flex.encode(0xF << 4)
    assert (flex._fields(word) >> 4) & 0xF == 0xF


def test_frame_info_reads_its_cycle_and_frame_and_checks_itself():
    info = flex.frame_info(synth_flex.frame_info(13, 51))
    assert (info.cycle, info.frame, info.valid) == (13, 51, True)
    # A checksum that does not add up is reported rather than trusted.
    broken = flex.frame_info(synth_flex.encode((13 << 4) | (51 << 8)))
    assert broken.valid is False


def test_short_capcode_round_trips_and_network_addresses_are_refused():
    assert flex.capcode(flex._fields(synth_flex.short_address(1234567))) == (
        1234567,
        1,
    )
    assert flex.capcode(flex.IDLE_ADDRESS) is None
    # A first word in the long range with no valid second word is not a pager.
    assert flex.capcode(0x000100, None) is None
    assert flex.capcode(0x000100, 0x000200) is None


def test_filler_is_recognised_as_filler_even_a_bit_or_two_damaged():
    assert flex._is_fill(0x00000000)
    assert flex._is_fill(0xFFFFFFFF)
    assert flex._is_fill(0xFFFFFFFF ^ 0b11)
    assert not flex._is_fill(synth_flex.encode(0x123456))


def test_mode_arithmetic_gives_five_milliseconds_a_column():
    # Every mode spends the same time on a block, whatever route it takes to
    # get there: 88 codewords a phase, 160 ms a block, 11 blocks to a frame.
    for mode in flex.MODES.values():
        assert mode.symbols_per_block / mode.symbol_rate == pytest.approx(
            flex.BLOCK_SECONDS
        )
        assert mode.phases * 1600 == mode.bps
        assert mode.bps / mode.bits_per_symbol == mode.symbol_rate


def test_the_frame_adds_up_to_its_own_length():
    # Dotting, then everything from the A word to the first data symbol, then
    # the data: 20 + 95 + 1760 ms, and the frame is 1875.
    dotting = 32 / flex.SYNC_BAUD
    assert pytest.approx(0.095) == flex.DATA_DELAY_SECONDS
    assert pytest.approx(flex.FRAME_SECONDS) == (
        dotting + flex.DATA_DELAY_SECONDS + flex.DATA_SECONDS
    )


# --------------------------------------------------------------------------
# De-interleaving
# --------------------------------------------------------------------------


def test_deinterleaving_undoes_the_transmitter_column_by_column():
    words = [[synth_flex.encode(0x100 + index) for index in range(88)]]
    bits = np.array(synth_flex._interleave(words, 0, 1), dtype=np.uint8)
    table = flex._deinterleave(bits, 1)
    assert [int(value) for value in table[0]] == words[0][:8]


def test_deinterleaving_keeps_two_phases_apart():
    first = [synth_flex.encode(0x0AAAA0 + index) for index in range(88)]
    second = [synth_flex.encode(0x155550 + index) for index in range(88)]
    bits = np.array(synth_flex._interleave([first, second], 3, 2), dtype=np.uint8)
    table = flex._deinterleave(bits, 2)
    assert [int(v) for v in table[0]] == first[24:32]
    assert [int(v) for v in table[1]] == second[24:32]


# --------------------------------------------------------------------------
# Whole frames, every mode
# --------------------------------------------------------------------------

MESSAGE = "WARD 4 BED 12 CALL EXT 2317 URGENT"


@pytest.mark.parametrize("name", ["1600", "3200/2", "3200/4", "6400/4"])
def test_every_mode_carries_a_message_end_to_end(name):
    mode = next(m for m in flex.MODES.values() if m.name == name)
    body = [synth_flex.message_header(continued=False, fragment=3, number=7)]
    body += synth_flex.alpha_words(MESSAGE)
    phases = [synth_flex.phase(capcode=1234567, body=body)]
    phases += [synth_flex.idle_phase() for _ in range(mode.phases - 1)]
    state = receive(synth_flex.transmit(phases, mode=mode, if_rate=IF_RATE))

    assert state.mode == name
    assert state.frames == 1
    assert (state.last_cycle, state.last_frame) == (3, 17)
    assert state.codewords_bad == 0
    pages = [page for page in state.pages if page.kind == "alphanumeric"]
    assert len(pages) == 1
    assert pages[0].capcode == 1234567
    assert pages[0].text == MESSAGE
    assert pages[0].complete
    assert pages[0].baud == mode.bps


def test_a_mistuned_channel_still_reads(monkeypatch):
    # The discriminator sits off zero by however far the tuning is off, and
    # slicing about the wrong level turns every symbol into the same symbol.
    mode = flex.MODES[flex.A_3200_2]
    body = [synth_flex.message_header(continued=False, fragment=3, number=1)]
    body += synth_flex.alpha_words(MESSAGE)
    phases = [synth_flex.phase(capcode=999999, body=body), synth_flex.idle_phase()]
    waveform = synth_flex.transmit(
        phases, mode=mode, if_rate=IF_RATE, offset=1200.0, noise=150.0
    )
    state = receive(waveform)
    assert [page.text for page in state.pages if page.kind == "alphanumeric"] == [
        MESSAGE
    ]


def test_an_inverted_channel_still_reads():
    # Which way round the deviation runs is the transmitter's business, and the
    # sync word is what says which way it went.
    mode = flex.MODES[flex.A_1600_2]
    body = [synth_flex.message_header(continued=False, fragment=3, number=2)]
    body += synth_flex.alpha_words(MESSAGE)
    waveform = -synth_flex.transmit(
        [synth_flex.phase(capcode=555444, body=body)], mode=mode, if_rate=IF_RATE
    )
    state = receive(waveform)
    assert [page.text for page in state.pages if page.kind == "alphanumeric"] == [
        MESSAGE
    ]


def test_a_numeric_page_reads_as_digits():
    mode = flex.MODES[flex.A_1600_2]
    digits = "5551234567"
    body = synth_flex.numeric_words(digits)
    phases = [synth_flex.phase(capcode=42424, body=body, kind="numeric")]
    state = receive(synth_flex.transmit(phases, mode=mode, if_rate=IF_RATE))
    pages = [page for page in state.pages if page.kind == "numeric"]
    assert len(pages) == 1
    assert pages[0].text.startswith(digits)


def test_a_lost_codeword_holds_its_place_rather_than_shifting_the_text():
    # Twenty-one bits is three characters, so a hole has to stay a hole: the
    # characters after it were sent where they were sent. Same argument as
    # POCSAG's, and the same consequence if it is got wrong.
    words = [None if index == 1 else word for index, word in enumerate(
        synth_flex.alpha_words("ABCDEFGHIJKL", signature=0)
    )]
    text, errors = flex._alphanumeric(words, 0, len(words), True)
    assert errors == 1
    assert text.startswith("AB")
    assert flex.LOST_CHAR * 3 in text
    assert text.endswith("GHIJKL")


def test_a_message_is_assembled_across_frames_and_says_when_it_is_not_whole():
    mode = flex.MODES[flex.A_1600_2]
    halves = ("FIRST HALF OF THE MESSAGE ", "AND THE SECOND HALF")
    pieces = []
    for index, (fragment, text) in enumerate(zip((3, 0), halves, strict=True)):
        body = [
            synth_flex.message_header(
                continued=index == 0, fragment=fragment, number=9
            )
        ]
        body += synth_flex.alpha_words(
            text, signature=0 if fragment == 3 else None
        )
        pieces.append(
            synth_flex.transmit(
                [synth_flex.phase(capcode=777, body=body)],
                mode=mode,
                if_rate=IF_RATE,
                frame=20 + index,
            )
        )
    state = receive(np.concatenate(pieces))
    joined = [page for page in state.pages if page.kind == "alphanumeric"]
    assert len(joined) == 1
    assert joined[0].complete
    assert joined[0].text.replace(flex.LOST_CHAR, "").startswith(halves[0].strip())
    assert halves[1].strip() in joined[0].text


def test_filler_is_not_counted_against_the_channel():
    # Every unused codeword is filler, and half of it is not a valid codeword.
    # Counting it would tell a listener that half the traffic on a perfect
    # channel failed, which is the app being wrong about itself.
    mode = flex.MODES[flex.A_1600_2]
    state = receive(
        synth_flex.transmit(
            [synth_flex.idle_phase()], mode=mode, if_rate=IF_RATE
        )
    )
    assert state.frames == 1
    assert state.codewords_bad == 0
    assert state.codewords_idle == flex.WORDS_PER_PHASE
    assert state.pages == ()


def test_nothing_is_found_in_noise():
    noise = np.random.default_rng(7).normal(0.0, 2000.0, int(3.0 * IF_RATE))
    state = receive(noise)
    assert state.pages == ()
    assert state.frames == 0


def test_a_narrow_if_is_refused_rather_than_read_badly():
    with pytest.raises(ValueError):
        flex.FlexReceiver(flex.MIN_IF_RATE_HZ - 1.0)


def test_reset_forgets_the_channel():
    mode = flex.MODES[flex.A_1600_2]
    body = [synth_flex.message_header(continued=False, fragment=3, number=3)]
    body += synth_flex.alpha_words(MESSAGE)
    waveform = synth_flex.transmit(
        [synth_flex.phase(capcode=31415, body=body)], mode=mode, if_rate=IF_RATE
    )
    receiver = flex.FlexReceiver(IF_RATE)
    for at in range(0, waveform.size, 4096):
        receiver.process(waveform[at : at + 4096] / 2500.0)
    assert receiver.snapshot().pages
    receiver.reset()
    assert receiver.snapshot() == flex.FlexState()
