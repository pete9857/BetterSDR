"""Recognising DMR: the codes, the bursts, the sweep's look and the watch.

Everything here runs against `tests/synth_dmr.py`, which builds bursts from
the other end with none of the reader's arithmetic. The thresholds were set
from the survey's recordings of real DMR, real analog and real P25, never
from these; see docs/FACTS.md.
"""

from __future__ import annotations

import numpy as np
import pytest

from bettersdr.decode import dmr
from bettersdr.decode.p25 import _SymbolStream

from . import synth, synth_p25
from . import synth_dmr as sd

RATE = 2_400_000


def _symbols(channel: np.ndarray) -> np.ndarray:
    """A 48 kHz channel as the reader's symbols, the way a look reads it."""
    stream = _SymbolStream(48_000, 0.0)
    stream.process(channel)
    return dmr.SymbolReader().read(stream.channel_samples)


def _blocks(iq: np.ndarray, rate: float, seconds: float = 0.05):
    size = int(rate * seconds)
    for start in range(0, iq.size - size + 1, size):
        yield iq[start : start + size]


# -- the codes ----------------------------------------------------------------


def test_the_slot_type_code_is_the_standards_generator_matrix():
    for info in range(256):
        assert dmr.golay_encode(info) == sd.golay(info), info


def test_a_slot_type_one_bit_out_decodes_and_says_so():
    word = sd.golay(0x13)
    for bit in range(20):
        info, errors = dmr.golay_decode(word ^ (1 << bit))
        assert (info, errors) == (0x13, 1)
    assert dmr.golay_decode(word) == (0x13, 0)


def test_three_bits_out_is_not_believed():
    """Spheres of three errors cover a third of all words, so three proves nothing."""
    _, errors = dmr.golay_decode(sd.golay(0x13) ^ 0b111)
    assert errors > dmr.MAX_SLOT_TYPE_ERRORS


def test_a_control_block_comes_back_through_bptc():
    block = sd.capacity_plus_status()
    decoded = dmr.bptc_decode(np.array(sd.bptc(block)))
    assert decoded.data == block
    assert decoded.clean and decoded.corrected == 0 and decoded.reserved == 0


@pytest.mark.parametrize("flip", [0, 17, 95, 130, 195])
def test_bptc_corrects_a_bit_wherever_it_lands(flip):
    block = sd.connect_plus()
    bits = np.array(sd.bptc(block))
    bits[flip] ^= 1
    decoded = dmr.bptc_decode(bits)
    assert decoded.data == block
    assert decoded.clean


def test_the_reserved_bits_are_read():
    decoded = dmr.bptc_decode(np.array(sd.bptc(sd.aloha(), reserved=0b100)))
    assert decoded.reserved == 0b100


def test_noise_does_not_come_out_of_bptc_clean():
    rng = np.random.default_rng(3)
    clean = sum(
        dmr.bptc_decode(rng.integers(0, 2, 196)).clean for _ in range(200)
    )
    assert clean == 0


@pytest.mark.parametrize(
    ("block", "system"),
    [
        (sd.capacity_plus_status(), dmr.CAPACITY_PLUS),
        (sd.aloha(0x00), dmr.TIER_III),
        (sd.aloha(0x10), dmr.TIER_III),
        (sd.connect_plus(), dmr.CONNECT_PLUS),
        (sd.csbk(0x04, 0x00), None),
    ],
)
def test_a_control_block_names_its_system(block, system):
    csbk = dmr.read_csbk(block)
    assert csbk is not None
    assert csbk.system == system
    assert not csbk.restricted


def test_a_control_block_with_a_bad_crc_is_not_one():
    block = bytearray(sd.capacity_plus_status())
    block[4] ^= 0x01
    assert dmr.read_csbk(bytes(block)) is None


def _restricted(block: bytes) -> bytes:
    """The block with its CRC keyed, as Motorola's restricted access sends it."""
    return block[:10] + bytes([block[10] ^ 0x5C, block[11] ^ 0x31])


def test_a_restricted_block_is_believed_on_the_bptc_alone():
    """Every Capacity Max block the survey heard: reserved bits set, keyed CRC."""
    block = _restricted(sd.aloha(0x10))
    decoded = dmr.bptc_decode(np.array(sd.bptc(block, reserved=0b100)))
    csbk = dmr.read_csbk(decoded)
    assert csbk is not None and csbk.restricted
    assert csbk.system == dmr.TIER_III


def test_a_bad_crc_with_no_reserved_bits_is_still_refused():
    block = _restricted(sd.aloha(0x10))
    decoded = dmr.bptc_decode(np.array(sd.bptc(block, reserved=0)))
    assert dmr.read_csbk(decoded) is None


def test_a_restricted_block_that_needed_much_correcting_is_refused():
    block = _restricted(sd.aloha(0x10))
    bits = np.array(sd.bptc(block, reserved=0b100))
    for flip in (3, 40, 77, 120, 160):
        bits[flip] ^= 1
    decoded = dmr.bptc_decode(bits)
    assert dmr.read_csbk(decoded) is None


# -- bursts ---------------------------------------------------------------------


def test_a_capacity_plus_rest_channel_is_read_and_named():
    found = dmr.read_bursts(_symbols(sd.rest_channel(1.0, colour_code=7)))
    assert found.certain
    assert found.colour_code == 7
    assert found.repeater
    assert found.system == dmr.CAPACITY_PLUS
    assert found.playable and not found.control_channel
    # Sixteen bursts of each slot in a second; nearly all of them are read.
    assert found.data >= 30


def test_a_conventional_repeater_names_no_system():
    found = dmr.read_bursts(_symbols(sd.conventional(1.0, colour_code=13)))
    assert found.certain and found.playable
    assert found.colour_code == 13
    assert found.system is None


def test_a_call_is_read_by_its_voice_syncs():
    found = dmr.read_bursts(_symbols(sd.conventional(2.0, talking=True)))
    # The call's slot sends the voice sync every 360 ms; the other slot idles.
    assert found.voice >= 4
    assert found.data >= 25


def test_a_voice_sync_alone_is_only_a_guess():
    burst = sd.voice_burst()
    found = dmr.read_bursts(_symbols(sd.modulate([0] * 60 + burst + [0] * 60)))
    assert found.voice == 1
    assert not found.certain and not found.playable


def test_an_inverted_transmitter_is_read_and_said_to_be():
    found = dmr.read_bursts(_symbols(sd.conventional(1.0, inverted=True)))
    assert found.certain
    assert found.inverted


def test_an_inverted_call_is_counted_as_voice_not_lost():
    found = dmr.read_bursts(_symbols(sd.conventional(2.0, talking=True, inverted=True)))
    assert found.inverted
    assert found.voice >= 4


@pytest.mark.parametrize(
    ("block", "reserved", "system"),
    [
        (sd.aloha(0x00), 0, dmr.TIER_III),
        (_restricted(sd.aloha(0x10)), 0b100, dmr.TIER_III),
        (sd.connect_plus(), 0, dmr.CONNECT_PLUS),
    ],
)
def test_a_trunked_control_channel_is_named_and_not_played(block, reserved, system):
    channel = sd.control_channel(1.0, block, reserved=reserved)
    found = dmr.read_bursts(_symbols(channel))
    assert found.system == system
    assert found.control_channel
    assert not found.playable


@pytest.mark.parametrize("source", [sd.RADIO, sd.DIRECT])
def test_who_is_transmitting_comes_from_the_sync(source):
    bursts = [sd.idle_burst(source=source, seed=k) for k in range(8)]
    found = dmr.read_bursts(_symbols(sd.modulate(sum(bursts, []))))
    assert found.certain
    assert found.source == source


def test_a_colour_code_is_the_one_heard_most():
    """Two repeaters a town apart can share a frequency; the nearer one wins."""
    near = dmr.read_bursts(_symbols(sd.conventional(1.0, colour_code=7)))
    far = dmr.read_bursts(_symbols(sd.conventional(0.2, colour_code=11)))
    assert near.merged(far).colour_code == 7
    assert far.merged(near).colour_code == 7


# -- what is not DMR --------------------------------------------------------------


def test_noise_has_no_bursts():
    rng = np.random.default_rng(1)
    noise = (rng.standard_normal(96_000) + 1j * rng.standard_normal(96_000)) * 0.05
    assert dmr.read_bursts(_symbols(noise.astype(np.complex64))).frames == 0


def test_an_analog_channel_has_no_bursts():
    station = synth.nfm_station(0.4)(96_000, 0.0, 48_000)
    assert dmr.read_bursts(_symbols(station)).frames == 0


def test_a_p25_control_channel_is_not_taken_for_dmr():
    messages = [synth_p25.network_status(0xBEE00, 0x1A2, 5)] * 60
    channel = synth_p25.c4fm(synth_p25.control_channel(0x1A2, messages)[:9600])
    assert dmr.read_bursts(_symbols(channel)).frames == 0


# -- the sweep's look ----------------------------------------------------------------


@pytest.mark.parametrize("rate", [2_400_000, 240_000])
def test_a_look_reads_dmr_through_the_window(rate):
    channel = sd.rest_channel(0.5, colour_code=3)
    offset = 37_500.0 if rate == RATE else 25_000.0
    iq = sd.window(channel, rate=rate, offset_hz=offset, snr_db=25.0)
    look = dmr.Sniffer().look(iq[: int(0.1 * rate)], rate, offset)
    assert look.dmr.certain
    assert look.dmr.colour_code == 3
    assert look.dmr.system == dmr.CAPACITY_PLUS
    assert look.p25.frames == 0


def test_a_look_takes_out_a_channel_the_sweep_centred_badly():
    """The one conventional repeater here sat 3 kHz below where the sweep put it."""
    channel = sd.conventional(0.5, colour_code=13)
    iq = sd.window(channel, rate=RATE, offset_hz=37_500.0, carrier_error_hz=-3_000.0)
    look = dmr.Sniffer().look(iq[: int(0.1 * RATE)], RATE, 37_500.0)
    assert look.dmr.certain
    assert look.dmr.colour_code == 13


def test_a_look_still_reads_p25():
    messages = [synth_p25.network_status(0xBEE00, 0x1A2, 5)] * 100
    channel = synth_p25.cqpsk(synth_p25.control_channel(0x1A2, messages, per_frame=3))
    iq = synth_p25.window(channel, rate=RATE, offset_hz=37_500.0)
    look = dmr.Sniffer().look(iq[: int(0.1 * RATE)], RATE, 37_500.0)
    assert look.p25.control_channel
    assert look.dmr.frames == 0


def test_a_look_at_a_rate_it_cannot_read_reads_nothing():
    look = dmr.Sniffer().look(np.zeros(1000, np.complex64), 250_000, 0.0)
    assert look.dmr.frames == 0 and look.p25.frames == 0


# -- the listening path's watch ----------------------------------------------


def test_the_watch_recognises_a_repeater_at_its_first_look():
    iq = sd.window(sd.conventional(0.5, colour_code=13), rate=RATE, offset_hz=0.0)
    watch = dmr.DmrWatch(RATE)
    for block in _blocks(iq, RATE):
        watch.feed(block)
    assert watch.recognised
    assert watch.looks == 1
    reading = watch.snapshot()
    assert reading is not None and reading.colour_code == 13


def test_the_watch_looks_every_couple_of_seconds_and_finds_nothing_in_noise():
    watch = dmr.DmrWatch(RATE)
    for _ in range(int(5.0 / 0.05)):
        watch.feed(synth.noise(int(0.05 * RATE), rms=0.01))
    assert watch.looks == 3
    assert not watch.recognised
    assert watch.snapshot() is None


def test_a_quiet_repeater_stays_recognised():
    """Nobody talking is the repeater off the air, not the channel changing."""
    iq = sd.window(sd.conventional(0.5), rate=RATE, offset_hz=0.0, amplitude=0.3)
    watch = dmr.DmrWatch(RATE)
    for block in _blocks(iq, RATE):
        watch.feed(block)
    assert watch.recognised
    for _ in range(int(30.0 / 0.05)):
        watch.feed(synth.noise(int(0.05 * RATE), rms=0.004))
    assert watch.recognised


def test_something_else_on_the_air_hands_the_channel_back():
    """A mixed repeater carrying an analog call for longer than WATCH_LOST_S."""
    watch = dmr.DmrWatch(RATE)
    # The quiet channel first, so the watch knows what off the air is.
    for _ in range(int(2.0 / 0.05)):
        watch.feed(synth.noise(int(0.05 * RATE), rms=0.004))
    iq = sd.window(sd.conventional(0.5), rate=RATE, offset_hz=0.0, amplitude=0.3)
    for block in _blocks(iq, RATE):
        watch.feed(block)
    assert watch.recognised
    analog = synth.nfm_station(0.3)
    for k in range(int((dmr.WATCH_LOST_S + 4.0) / 0.05)):
        watch.feed(analog(int(0.05 * RATE), 0.0, RATE) + synth.noise(
            int(0.05 * RATE), rms=0.004, seed=k
        ))
    assert not watch.recognised


def test_a_new_channel_starts_unrecognised():
    iq = sd.window(sd.conventional(0.5), rate=RATE, offset_hz=0.0)
    watch = dmr.DmrWatch(RATE)
    for block in _blocks(iq, RATE):
        watch.feed(block)
    watch.reset()
    assert not watch.recognised and watch.snapshot() is None


def test_what_the_last_channel_left_in_the_ring_is_not_read_as_this_one():
    """A retune does not empty the ring, so the first look waits it out."""
    old = sd.window(sd.conventional(0.5), rate=RATE, offset_hz=0.0, amplitude=0.3)
    watch = dmr.DmrWatch(RATE)
    watch.reset()
    leftover = old[: int(0.2 * RATE)]
    assert leftover.size < dmr.WATCH_SETTLE_S * RATE
    for block in _blocks(leftover, RATE):
        watch.feed(block)
    for _ in range(int(3.0 / 0.05)):
        watch.feed(synth.noise(int(0.05 * RATE), rms=0.004))
    assert watch.looks >= 1
    assert not watch.recognised
