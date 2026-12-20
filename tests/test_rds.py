"""Tests for the RDS decoder, against a synthetic station.

The transmitter below is the specification read forwards - group, checkword,
differential encoding, biphase, 57 kHz - so a round trip through it exercises
every step of the receiver reading it backwards. Where a test plants a phase
or a timing error, that is a fault the real air produces and the receiver has
to survive on its own.
"""

from __future__ import annotations

import numpy as np
import pytest

from bettersdr.decode.rds import (
    NAME_REPEATS,
    NAME_WINDOW,
    RdsDecoder,
    RdsReceiver,
    block_offset,
    callsign,
    checkword,
    encode_block,
)

IF_RATE = 240_000.0
SYMBOL_RATE = 1187.5


def _group_bits(pi: int, b: int, c: int, d: int) -> list[int]:
    """One four-block group as 104 raw bits, before differential encoding."""
    words = (
        encode_block(pi, "A"),
        encode_block(b, "B"),
        encode_block(c, "C"),
        encode_block(d, "D"),
    )
    return [(word >> i) & 1 for word in words for i in range(25, -1, -1)]


def _program_service_groups(pi: int, name: str, pty: int = 10) -> list[int]:
    """The four 0A groups that spell out an eight-character station name."""
    padded = f"{name:<8.8s}"
    bits: list[int] = []
    for segment in range(4):
        b = (0 << 12) | (0 << 11) | (1 << 10) | (pty << 5) | segment
        pair = padded[segment * 2 : segment * 2 + 2]
        bits += _group_bits(pi, b, pi, (ord(pair[0]) << 8) | ord(pair[1]))
    return bits


def _radio_text_groups(pi: int, text: str, pty: int = 10) -> list[int]:
    """2A groups carrying up to 64 characters, four at a time."""
    padded = f"{text:<64.64s}"
    bits: list[int] = []
    for segment in range(16):
        chunk = padded[segment * 4 : segment * 4 + 4]
        b = (2 << 12) | (0 << 11) | (1 << 10) | (pty << 5) | segment
        bits += _group_bits(
            pi,
            b,
            (ord(chunk[0]) << 8) | ord(chunk[1]),
            (ord(chunk[2]) << 8) | ord(chunk[3]),
        )
    return bits


def mpx(
    bits: list[int],
    repeats: int = 6,
    amplitude: float = 0.05,
    quadrature: bool = False,
    noise: float = 0.0,
    rate: float = IF_RATE,
    seed: int = 7,
) -> np.ndarray:
    """A multiplex signal carrying `bits`, the way a transmitter builds one."""
    stream = bits * repeats
    # Differential encoding: the wire carries changes, not values, which is
    # what makes the receiver immune to the 180 degree ambiguity of BPSK.
    level = 0
    symbols = []
    for bit in stream:
        level ^= bit
        symbols.append(1.0 if level else -1.0)
    symbol = np.asarray(symbols, dtype=np.float64)

    sps = rate / SYMBOL_RATE
    count = int(len(symbols) * sps)
    position = np.arange(count) / sps
    index = position.astype(int)
    # Biphase: each symbol is sent as itself then its opposite, so every
    # symbol has a transition in the middle and the waveform carries no DC.
    half = np.where(position - index < 0.5, 1.0, -1.0)
    baseband = symbol[index] * half

    t = np.arange(count) / rate
    angle = 2.0 * np.pi * 57_000.0 * t
    carrier = np.sin(angle) if quadrature else np.cos(angle)
    out = amplitude * baseband * carrier
    if noise:
        out = out + np.random.default_rng(seed).normal(0.0, noise, count)
    return out.astype(np.float32)


def _receive(signal: np.ndarray, block: int = 3_277) -> RdsReceiver:
    receiver = RdsReceiver(IF_RATE)
    for start in range(0, signal.size, block):
        receiver.process(signal[start : start + block])
    return receiver


# -- the arithmetic --------------------------------------------------------


def test_checkword_round_trips_through_every_offset():
    for offset in ("A", "B", "C", "C'", "D"):
        for info in (0x0000, 0x1234, 0xABCD, 0xFFFF):
            assert block_offset(encode_block(info, offset)) == offset


def test_a_corrupt_block_is_reported_as_corrupt():
    """A single flipped bit must not pass. Half of what RDS does is refusing."""
    good = encode_block(0x4D26, "B")
    for bit in range(26):
        assert block_offset(good ^ (1 << bit)) is None


def test_known_callsigns_come_out_of_their_pi_codes():
    assert callsign(0x1000) == "KAAA"
    assert callsign(0x54A8) == "WAAA"
    assert callsign(0x994F) == "WZZZ"
    # Outside the two arithmetic ranges there is a lookup table we do not
    # carry, and no answer beats a wrong one.
    assert callsign(0x0FFF) is None
    assert callsign(0x9950) is None


def test_checkword_matches_the_generator_polynomial():
    """Divide by hand once, so the shift register cannot drift undetected."""
    info = 0x8000
    remainder = info << 10
    for shift in range(25, 9, -1):
        if remainder & (1 << shift):
            remainder ^= 0x5B9 << (shift - 10)
    assert checkword(info) == remainder


# -- the receiver ----------------------------------------------------------


def test_station_name_and_identifier_come_back_off_the_air():
    receiver = _receive(mpx(_program_service_groups(0x54A8 + 8_845, "BetterFM")))
    state = receiver.snapshot()

    assert state.synced
    assert state.pi == 0x54A8 + 8_845
    assert state.station.strip() == "BetterFM"
    assert state.pty_name == "Country"
    assert state.traffic_program
    assert state.blocks_bad == 0
    assert state.name == "BetterFM"


def test_the_callsign_is_derived_from_the_identifier():
    receiver = _receive(mpx(_program_service_groups(0x54A8, "  WAAA  ")))
    assert receiver.snapshot().callsign == "WAAA"


def test_radio_text_arrives_whole():
    message = "Now playing: something with a long title"
    receiver = _receive(mpx(_radio_text_groups(0x1234, message), repeats=2))
    assert receiver.snapshot().text == message


def test_a_quadrature_subcarrier_decodes_just_the_same():
    """The standard permits either phase, so the receiver must find the data.

    It has no pilot to refer to, so it works the angle out of the symbols
    themselves - and a decoder that assumed in-phase would silently produce
    nothing on half the stations it met.
    """
    receiver = _receive(
        mpx(_program_service_groups(0x2000, "QUADFM"), quadrature=True)
    )
    assert receiver.snapshot().station.strip() == "QUADFM"


def test_a_station_is_still_read_under_noise():
    signal = mpx(_program_service_groups(0x2468, "NOISYFM"), repeats=10, noise=0.03)
    state = _receive(signal).snapshot()
    assert state.station.strip() == "NOISYFM"
    assert state.quality > 0.8


def test_block_size_does_not_change_what_is_decoded():
    """The stream is chopped by USB transfers, not by anything RDS cares about.

    Every stage carrying history has to prove it across the boundary; a
    subcarrier oscillator or a symbol cursor that restarts each block would
    decode the first group of every block and nothing else.
    """
    signal = mpx(_program_service_groups(0x3000, "BLOCKFM"))
    for block in (512, 3_277, 20_000):
        assert _receive(signal, block=block).snapshot().station.strip() == "BLOCKFM"


def test_sync_is_found_from_an_arbitrary_starting_point():
    """A receiver switched on mid-group has to hunt for the block boundary."""
    signal = mpx(_program_service_groups(0x4000, "MIDWAYFM"))
    state = _receive(signal[7_919:]).snapshot()
    assert state.synced
    assert state.station.strip() == "MIDWAYFM"


def test_silence_decodes_to_nothing_rather_than_to_something():
    """The expensive failure mode is a receiver that invents a station."""
    quiet = np.random.default_rng(3).normal(0.0, 0.02, 240_000).astype(np.float32)
    state = _receive(quiet).snapshot()
    assert state.station.strip() == ""
    assert state.pi is None
    assert state.groups == 0


def test_reset_forgets_the_previous_station():
    receiver = _receive(mpx(_program_service_groups(0x5000, "FIRSTFM")))
    assert receiver.snapshot().station.strip() == "FIRSTFM"
    receiver.reset()
    state = receiver.snapshot()
    assert state.pi is None
    assert state.station.strip() == ""
    assert not state.synced


def test_a_narrow_if_is_refused_rather_than_decoded_badly():
    with pytest.raises(ValueError):
        RdsReceiver(96_000.0)


# -- through the real demodulator ------------------------------------------


def test_a_station_is_read_through_the_fm_demodulator():
    """The path the app actually uses: modulated RF in, station name out.

    Everything above tests the receiver against a multiplex handed to it
    directly. This one puts that multiplex where it really lives - inside the
    frequency modulation of a broadcast carrier, under an audio tone twenty
    times its size - and takes it back out through the same demodulator that
    produces the sound.
    """
    from bettersdr.dsp.demod import WfmDemodulator

    rate = 2_400_000.0
    bits = _program_service_groups(0x54A8 + 8_845, "ONAIRFM")
    # 2 kHz of the transmitter's 75 kHz deviation goes to the subcarrier,
    # which is what the standard suggests and what the local stations use.
    subcarrier = mpx(bits, repeats=3, amplitude=2_000.0 / 75_000.0, rate=rate)
    t = np.arange(subcarrier.size) / rate
    composite = 0.4 * np.sin(2 * np.pi * 1_000.0 * t) + subcarrier
    phase = np.cumsum(2.0 * np.pi * 75_000.0 * composite / rate)
    iq = np.exp(1j * phase).astype(np.complex64)

    receiver = RdsReceiver(240_000.0)
    demodulator = WfmDemodulator(rate)
    demodulator.mpx_sink = receiver
    for start in range(0, iq.size, 32_768):
        audio = demodulator.process(iq[start : start + 32_768])
        assert np.all(np.isfinite(audio))

    state = receiver.snapshot()
    assert state.station.strip() == "ONAIRFM"
    assert state.callsign == "WNCF"
    assert state.quality > 0.95


def test_a_scrolling_name_field_falls_back_to_the_callsign():
    """Stations push song titles through the eight-character name field.

    Measured off 94.9 MHz, where the frames read " on KUOW" and "NPR's He" in
    turn. Showing whichever arrived last as the station's name is wrong twice
    a second; the callsign is right permanently.
    """
    pi = 0x54A8 + 8_845
    bits: list[int] = []
    for frame in ("Song One", "Song Two", "Song Six"):
        bits += _program_service_groups(pi, frame)
    state = _receive(mpx(bits, repeats=2)).snapshot()

    assert not state.station_steady
    assert state.station.strip().startswith("Song")
    assert state.name == "WNCF"


def test_a_station_that_keeps_its_name_still_uses_it():
    state = _receive(mpx(_program_service_groups(0x54A8, "SteadyFM"))).snapshot()
    assert state.station_steady
    assert state.name == "SteadyFM"


def _feed_name(
    decoder, name: str, times: int = 1, pi: int | None = 0x54A8
) -> None:
    """Push whole 0A frames spelling an eight-character name, `times` over.

    `pi=None` sends the identifier corrupt every time, so no callsign is ever
    known - the state the panel is in for the first moments on a station.
    """
    padded = f"{name:<8.8s}"
    for _ in range(times):
        for segment in range(4):
            b = (0 << 12) | (0 << 11) | (1 << 10) | (10 << 5) | segment
            pair = padded[segment * 2 : segment * 2 + 2]
            decoder.update(
                (pi or 0, b, pi or 0, (ord(pair[0]) << 8) | ord(pair[1])),
                (pi is not None, True, True, True),
            )


def test_a_word_of_a_scrolling_name_sent_twice_is_not_a_name():
    """KEXP on 2026-12-18: the panel and the bar said the station was "The".

    The station scrolls the song through the name field a word at a time and
    sends each word more than once, so two identical frames in a row - the
    old rule - called a word of the title the station's name. With no
    callsign yet there is nothing to say, which the panel words as waiting.
    """
    decoder = RdsDecoder()
    for word in ("The", "Barn", "The", "Owl"):
        _feed_name(decoder, word, times=3, pi=None)
        state = decoder.snapshot(True, 0, 0)
        assert not state.station_steady
        assert state.name == ""


def test_a_fixed_name_is_believed_once_it_has_stopped_changing():
    decoder = RdsDecoder()
    _feed_name(decoder, "KUOW", times=NAME_REPEATS - 1)
    assert decoder.snapshot(True, 0, 0).name == decoder.snapshot(True, 0, 0).callsign
    _feed_name(decoder, "KUOW")
    assert decoder.snapshot(True, 0, 0).name == "KUOW"


def test_one_odd_frame_only_holds_the_name_back_for_a_while():
    """A frame that changes once is not a station that scrolls for ever."""
    decoder = RdsDecoder()
    _feed_name(decoder, "KUOW", times=NAME_REPEATS)
    _feed_name(decoder, "NPR News")
    assert not decoder.snapshot(True, 0, 0).station_steady
    _feed_name(decoder, "KUOW", times=NAME_WINDOW)
    assert decoder.snapshot(True, 0, 0).name == "KUOW"


# -- a message that has only half arrived ------------------------------------
#
# `RdsState.text` is the buffer as it stands, which is right for a display and
# poison for anything reading it as data. 96.5 MHz here assembles
# `96.5 Jack FM - The Real Slim Shady - Eminem` four characters at a time, and
# every state on the way is a well-formed artist and title: `96.5 k FM - The
# R`, then `...The Real Slim`, then `...Sha`. A song segmenter handed those
# starts a new song several times a second and finishes none of them.


def _feed_text(decoder, text: str, segments=range(16), pty: int = 10) -> None:
    """Push 2A groups for the given segments of a 64-character message."""
    padded = f"{text:<64.64s}"
    for segment in segments:
        chunk = padded[segment * 4 : segment * 4 + 4]
        b = (2 << 12) | (0 << 11) | (1 << 10) | (pty << 5) | segment
        decoder.update(
            (
                0x1234,
                b,
                (ord(chunk[0]) << 8) | ord(chunk[1]),
                (ord(chunk[2]) << 8) | ord(chunk[3]),
            ),
            (True, True, True, True),
        )


def test_a_half_assembled_message_is_not_called_steady():
    decoder = RdsDecoder()
    _feed_text(decoder, "96.5 Jack FM - The Real Slim Shady - Eminem", range(4))
    state = decoder.snapshot(True, 0, 0)
    # The display is welcome to show it filling in...
    assert state.text.startswith("96.5 Jack FM")
    # ...but nothing may read it as a song yet.
    assert not state.text_steady


def test_a_whole_message_is_steady():
    decoder = RdsDecoder()
    message = "96.5 Jack FM - The Real Slim Shady - Eminem"
    _feed_text(decoder, message)
    state = decoder.snapshot(True, 0, 0)
    assert state.text == message
    assert state.text_steady


def test_a_shorter_message_over_a_longer_one_is_not_steady_until_it_is_whole():
    """96.5 MHz never toggles the A/B flag, so nothing clears the buffer.

    Noticing that a segment carries something different is what stands in for
    the flag the station is not sending: everything gathered before it belongs
    to the message being replaced, so the tally starts again *and* the rest of
    the buffer is blanked. Half-assembled is half-assembled either way.
    """
    decoder = RdsDecoder()
    _feed_text(decoder, "96.5 Jack FM - The Real Slim Shady - Eminem")
    assert decoder.snapshot(True, 0, 0).text_steady

    _feed_text(decoder, "Playing What We Want", range(2))
    state = decoder.snapshot(True, 0, 0)
    assert not state.text_steady

    _feed_text(decoder, "Playing What We Want")
    state = decoder.snapshot(True, 0, 0)
    assert state.text == "Playing What We Want"
    assert state.text_steady


def test_a_shorter_message_does_not_wear_the_tail_of_the_longer_one():
    """The bug that made Repro-Radio find one song per session and no more.

    The 64 characters are a buffer, so a message shorter than the one it
    replaces used to leave the old tail behind it: `Beck - Loser We Want on
    96.5 Jack FM`. `_settled` measures the run of segments that has arrived
    against the last character anybody wrote, so that tail made every shorter
    message look permanently half-built - never steady, and therefore never
    handed to the song segmenter. Only the first title of a session, arriving
    over a blank buffer, ever got through.
    """
    decoder = RdsDecoder()
    slogan = "Playing What We Want on 96.5 Jack FM"
    for message in (slogan, "Beck - Loser", slogan, "U2 - With Or Without You"):
        # As a station sends it: the segments the message needs and the one
        # it ends in - a message with no carriage return is padded with
        # spaces, so the last segment carries some - twice over, which is
        # what tells us all of it has arrived.
        segments = range(len(message) // 4 + 1)
        _feed_text(decoder, message, segments)
        _feed_text(decoder, message, segments)
        state = decoder.snapshot(True, 0, 0)
        assert state.text == message
        assert state.text_steady


def test_a_message_cut_short_by_a_lost_block_is_not_called_steady():
    """Measured on 96.5 MHz, where 15% of blocks arrive corrupt.

    `96.5 Jack FM - Brain Stew - Green Day` is 37 characters, so it ends in
    segment 9. A pass that loses segment 9 leaves an unbroken run of nine
    segments covering exactly the 36 characters that did arrive - the run
    reaches the last character anybody wrote, and every other rule says the
    message is whole. It read as steady, and the song was filed under an
    artist called `Green Da`.

    The padding is what tells the two apart: a station sending no carriage
    return pads to the end of the field, so the segment a message ends in
    carries a space with it unless the message fills all 64 characters.
    """
    decoder = RdsDecoder()
    message = "96.5 Jack FM - Brain Stew - Green Day"
    lost = len(message) // 4
    for _ in range(2):
        _feed_text(decoder, message, [n for n in range(16) if n != lost])
    state = decoder.snapshot(True, 0, 0)
    assert state.text == message[: lost * 4].rstrip()
    assert not state.text_steady

    _feed_text(decoder, message)
    state = decoder.snapshot(True, 0, 0)
    assert state.text == message
    assert state.text_steady


def test_a_message_that_ends_in_a_carriage_return_needs_no_padding():
    decoder = RdsDecoder()
    _feed_text(decoder, "Rush - Tom Sawyer\r", range(5))
    state = decoder.snapshot(True, 0, 0)
    assert state.text == "Rush - Tom Sawyer"
    assert state.text_steady


def test_a_screen_is_given_the_last_whole_message_and_never_a_fragment():
    """The panel and the bar showed "Ma   ne Barn" as it arrived (2026-12-18).

    `whole_text` is nothing until a message has arrived whole, and then that
    message until the next one has arrived whole too - not a blank while it
    is being assembled, and not the new one four characters at a time.
    """
    decoder = RdsDecoder()
    first = "96.5 Jack FM - The Real Slim Shady - Eminem"
    _feed_text(decoder, first, range(4))
    assert decoder.snapshot(True, 0, 0).whole_text == ""

    _feed_text(decoder, first)
    assert decoder.snapshot(True, 0, 0).whole_text == first

    second = "Playing What We Want"
    _feed_text(decoder, second, range(2))
    state = decoder.snapshot(True, 0, 0)
    assert state.text.startswith("Playing")
    assert state.whole_text == first

    _feed_text(decoder, second)
    assert decoder.snapshot(True, 0, 0).whole_text == second


def test_reset_forgets_the_whole_message_too():
    decoder = RdsDecoder()
    _feed_text(decoder, "Rush - Tom Sawyer\r", range(5))
    decoder.reset()
    assert decoder.snapshot(True, 0, 0).whole_text == ""
