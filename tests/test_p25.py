"""The P25 control-channel receiver: coding, messages, and the receiver.

The coding tests run the receiver's tables against `tests/synth_p25.py`, which
derives the same codes independently, and against a control message heard
off air on 769.35625 MHz on 2026-12-16. The receiver tests build a control
channel from known messages and check every one comes back, at both ends of
the window widths the app uses.
"""

from __future__ import annotations

import numpy as np
import pytest

from bettersdr.decode import p25

from . import synth_p25 as synth

# A channel-identifier message as it arrived off air: plan 0, 12.5 kHz
# channels every 6.25 kHz from 769.00625 MHz, mobiles 30 MHz higher.
OFF_AIR_IDEN_UP = bytes.fromhex("bd000325e032092ad222e70f")


# -- coding ---------------------------------------------------------------------


def test_the_deinterleave_moves_whole_dibits_and_misses_none():
    table = p25._DEINTERLEAVE
    assert np.array_equal(table[1::2], table[0::2] + 1)
    assert sorted(p25._DIBIT_ORDER.tolist()) == list(range(98))


def test_a_message_heard_off_air_passes_its_crc_and_a_flipped_bit_does_not():
    assert p25.tsbk_ok(OFF_AIR_IDEN_UP)
    damaged = bytearray(OFF_AIR_IDEN_UP)
    damaged[5] ^= 0x10
    assert not p25.tsbk_ok(bytes(damaged))
    assert synth.crc16(OFF_AIR_IDEN_UP[:10]) == p25.crc16(OFF_AIR_IDEN_UP[:10])


@pytest.mark.parametrize("nac,duid", [(0x5D1, 0x7), (0x293, 0x5), (0xFFF, 0xF), (0, 0)])
def test_the_nid_survives_seven_bit_errors(nac, duid):
    word = synth.nid(nac, duid)
    assert word == p25.nid_encode(nac, duid)
    rng = np.random.default_rng(nac)
    for bit in rng.choice(63, size=p25.MAX_NID_ERRORS, replace=False):
        word ^= 1 << (int(bit) + 1)
    assert p25.nid_decode(word) == (nac, duid, p25.MAX_NID_ERRORS)


def test_a_nid_too_damaged_to_trust_is_refused():
    word = synth.nid(0x5D1, 0x7) ^ (((1 << 20) - 1) << 10)
    assert p25.nid_decode(word) is None


def test_the_trellis_and_interleave_agree_with_the_transmitter():
    block = synth.grant(0x2049, 3101, 1010166, encrypted=True)
    assert np.array_equal(p25.trellis_encode(block), np.array(synth.encode_block(block)))


@pytest.mark.parametrize("seed", range(20))
def test_the_soft_viterbi_corrects_symbol_errors(seed):
    """About five symbols a block read as a neighbouring level, every time.

    Measured over 200 seeds on two different blocks, all 400 come back whole
    at this noise. What it is not asked to do is undo a symbol read as its
    own negative: a single one of those defeats the trellis at 39 of the 98
    positions, data-dependently - which is how an earlier version of this
    test passed on its one seed and failed when the block's contents changed.
    A phase-step receiver's errors are to the adjacent level, not across.
    """
    block = synth.grant(0x2049, 3101, 1010166)
    dibits = np.array(synth.encode_block(block))
    levels = p25._DIBIT_LEVEL[dibits].astype(float)
    noisy = levels + np.random.default_rng(seed).normal(0.0, 0.55, levels.size)
    hard = np.argmin(np.abs(noisy[:, None] - p25._DIBIT_LEVEL[None, :]), axis=1)

    assert bytes(p25.viterbi(noisy)[0]) == block
    # Proof there was something to correct: two to eight symbols a block
    # are wrong to a hard decision across these seeds.
    assert np.any(hard != dibits)


def test_status_dibits_come_out_where_they_went_in():
    data = np.arange(350) % 4
    framed = p25.insert_status(data)
    assert framed.size == 360
    assert np.array_equal(p25.strip_status(framed), data)


# -- messages -------------------------------------------------------------------


def _feed(decoder: p25.P25Decoder, block: bytes, seconds: float = 0.0, nac: int = 0x293):
    assert p25.tsbk_ok(block)
    decoder.feed(p25.Tsbk.from_bytes(block, seconds, nac))


def test_the_channel_plan_heard_off_air_reads_as_the_700_mhz_band():
    decoder = p25.P25Decoder()
    _feed(decoder, OFF_AIR_IDEN_UP)
    plan = decoder.plans[0]
    assert plan.base_hz == 769_006_250
    assert plan.spacing_hz == 6_250
    assert plan.bandwidth_hz == 12_500
    assert plan.transmit_offset_hz == 30_000_000
    # Channel 56 is the control channel that message was heard on.
    assert decoder.channel(56).frequency_hz == 769_356_250


def test_a_tdma_plan_puts_two_calls_on_one_carrier():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.iden_up_tdma(2, 851_012_500, 12_500))
    assert decoder.plans[2].slots == 2
    first = decoder.channel(0x2000 | 395)
    second = decoder.channel(0x2000 | 394)
    assert first.frequency_hz == second.frequency_hz == 851_012_500 + 197 * 12_500
    assert (first.slot, second.slot) == (1, 0)
    assert first.tdma


def test_the_system_names_itself():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.iden_up(0, 851_006_250, 6_250, -45_000_000))
    _feed(decoder, synth.network_status(0xA1B2C, 0x1F4, 554))
    _feed(decoder, synth.rfss_status(0x1F4, 1, 5, 554))
    _feed(decoder, synth.adjacent_status(0x1F4, 1, 4, 580))
    state = decoder.snapshot(1.0, 4, 0, 1.0)
    assert (state.wacn, state.system_id, state.rfss, state.site) == (
        0xA1B2C,
        0x1F4,
        1,
        5,
    )
    assert state.control_hz == 851_006_250 + 554 * 6_250
    assert [(s.rfss, s.site, s.control_hz) for s in state.neighbours] == [
        (1, 4, 851_006_250 + 580 * 6_250)
    ]
    assert state.identified


def test_a_grant_starts_a_call_and_its_updates_keep_it_going():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.iden_up(0, 851_006_250, 6_250, -45_000_000))
    _feed(decoder, synth.grant(400, 3101, 1010166, encrypted=False), 0.0)
    for t in (1.0, 2.0, 3.0, 4.0):
        _feed(decoder, synth.grant_update(400, 3101, 0, 0), t)
    state = decoder.snapshot(5.0, 0, 0, 5.0)
    (call,) = state.calls
    assert call.talkgroup == 3101
    assert call.source == 1010166
    assert call.encrypted is False
    assert call.channel.frequency_hz == 851_006_250 + 400 * 6_250
    assert call.duration == pytest.approx(4.0)
    (group,) = state.talkgroups
    assert (group.calls, group.clear_calls, group.in_call) == (1, 1, True)


def test_a_call_nobody_mentions_any_more_is_over():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.grant(400, 3101, 1010166), 0.0)
    _feed(decoder, synth.grant_update(400, 3101, 0, 0), 1.0)
    assert len(decoder.snapshot(1.0 + p25.CALL_HOLD_S - 0.1, 0, 0, None).calls) == 1
    state = decoder.snapshot(1.0 + p25.CALL_HOLD_S + 0.1, 0, 0, None)
    assert state.calls == ()
    (group,) = state.talkgroups
    assert group.seconds == pytest.approx(1.0)
    assert not group.in_call


def test_a_talkgroup_given_another_channel_is_a_new_call():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.grant(400, 3101, 1), 0.0)
    _feed(decoder, synth.grant(410, 3101, 2), 1.0)
    state = decoder.snapshot(1.0, 0, 0, None)
    assert [c.channel.number for c in state.calls] == [410]
    assert state.talkgroups[0].calls == 2


def test_encryption_and_emergency_come_from_the_grant():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.grant(400, 3102, 7, encrypted=True), 0.0)
    _feed(decoder, synth.grant(402, 911, 8, emergency=True), 0.0)
    calls = {c.talkgroup: c for c in decoder.snapshot(0.5, 0, 0, None).calls}
    assert calls[3102].encrypted and not calls[3102].emergency
    assert calls[911].emergency and calls[911].encrypted is False
    groups = {g.talkgroup: g for g in decoder.snapshot(0.5, 0, 0, None).talkgroups}
    assert groups[3102].always_encrypted


def test_an_update_alone_does_not_claim_to_know_about_encryption():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.grant_update(400, 123, 0, 0), 0.0)
    (call,) = decoder.snapshot(0.5, 0, 0, None).calls
    assert call.encrypted is None
    assert call.source is None


def test_a_private_call_has_a_target_and_no_talkgroup():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.private_grant(400, 1234567, 7654321), 0.0)
    (call,) = decoder.snapshot(0.5, 0, 0, None).calls
    assert call.private
    assert (call.target, call.source) == (1234567, 7654321)
    assert decoder.snapshot(0.5, 0, 0, None).talkgroups == ()


def test_a_motorola_patch_joins_talkgroups_and_a_patch_of_itself_is_nothing():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.patch(3201, 3201, 3202), 0.0)
    _feed(decoder, synth.patch(3203, 3203, 3203), 0.0)
    state = decoder.snapshot(1.0, 0, 0, None)
    assert [(p.supergroup, p.members) for p in state.patches] == [(3201, (3202,))]
    assert state.vendor == "Motorola"


# -- the receiver ---------------------------------------------------------------

MESSAGES = [
    synth.iden_up(0, 851_006_250, 6_250, -45_000_000),
    synth.network_status(0xA1B2C, 0x1F4, 554),
    synth.rfss_status(0x1F4, 1, 5, 554),
    synth.grant(400, 3101, 1010166),
    synth.grant(410, 3102, 1031521, encrypted=True),
    synth.grant_update(400, 3101, 410, 3102),
] * 4


def _run(iq: np.ndarray, rate: float, offset_hz: float, block: int):
    receiver = p25.P25Receiver(rate, offset_hz)
    got = []
    for start in range(0, iq.size, block):
        got += receiver.process(iq[start : start + block])
    return receiver, got


def _bodies(tsbks):
    return [(t.opcode, t.mfid, t.args) for t in tsbks]


def _expected():
    return _bodies(p25.Tsbk.from_bytes(m) for m in MESSAGES)


@pytest.mark.parametrize("rate", [2_400_000, 240_000])
def test_every_message_is_read_at_both_ends_of_the_window_widths(rate):
    dibits = synth.control_channel(0x293, MESSAGES)
    offset = 37_500.0 if rate > 240_000 else 25_000.0
    iq = synth.window(synth.c4fm(dibits), rate=rate, offset_hz=offset)
    # The reader's block, which divides into neither decimation evenly.
    receiver, got = _run(iq, rate, offset, 65_536 * rate // 2_400_000 + 7)
    assert _bodies(got) == _expected()
    state = receiver.snapshot()
    assert state.nac == 0x293
    assert state.wacn == 0xA1B2C
    assert {c.talkgroup for c in state.calls} == {3101, 3102}
    assert state.quality == 1.0
    assert state.locked


def test_block_by_block_reads_exactly_what_one_block_reads():
    dibits = synth.control_channel(0x293, MESSAGES)
    iq = synth.window(synth.cqpsk(dibits), rate=240_000, offset_hz=25_000.0)
    _, whole = _run(iq, 240_000, 25_000.0, iq.size)
    _, pieces = _run(iq, 240_000, 25_000.0, 1_003)
    assert _bodies(whole) == _bodies(pieces) == _expected()


def test_two_towers_on_one_frequency_are_read_in_the_linear_form():
    # The 700 MHz system here is simulcast and sends the linear form; this is
    # its shape, a second tower a fifth of a symbol late at half the strength.
    # A third of a symbol is the edge - one sequence in six loses a frame
    # there - so the test stays inside it rather than on it. And it proves
    # only that the receiver reads this; it cannot show the discriminator
    # failing, because this model does not make it fail and the real system
    # did. See the P25 facts in docs/FACTS.md.
    dibits = synth.control_channel(0x5D1, MESSAGES)
    channel = synth.simulcast(synth.cqpsk(dibits), delay_symbols=0.2, ratio=0.5)
    iq = synth.window(channel, rate=240_000, offset_hz=25_000.0)
    _, got = _run(iq, 240_000, 25_000.0, 4_096)
    assert _bodies(got) == _expected()


@pytest.mark.parametrize("error_hz", [-500.0, 400.0])
def test_a_carrier_off_frequency_is_followed(error_hz):
    dibits = synth.control_channel(0x293, MESSAGES)
    iq = synth.window(
        synth.c4fm(dibits), rate=240_000, offset_hz=25_000.0, carrier_error_hz=error_hz
    )
    receiver, got = _run(iq, 240_000, 25_000.0, 4_096)
    assert len(got) >= len(MESSAGES) - 3
    assert receiver.stream.carrier_offset_hz == pytest.approx(error_hz, abs=60.0)


def test_another_system_on_the_channel_is_ignored_once_one_is_heard():
    ours = synth.control_channel(0x293, MESSAGES[:6], seed=1)
    theirs = synth.control_channel(0x123, [synth.grant(400, 999, 1)] * 3, seed=2)
    iq = synth.window(synth.c4fm(ours + theirs), rate=240_000, offset_hz=25_000.0)
    receiver, got = _run(iq, 240_000, 25_000.0, 4_096)
    assert all(t.nac == 0x293 for t in got)
    assert 999 not in {t.talkgroup for t in receiver.snapshot().talkgroups}


def test_noise_alone_is_not_a_control_channel():
    rng = np.random.default_rng(3)
    iq = (
        0.05 * (rng.standard_normal(480_000) + 1j * rng.standard_normal(480_000))
    ).astype(np.complex64)
    receiver, got = _run(iq, 240_000, 25_000.0, 4_096)
    assert got == []
    assert receiver.frames == 0
    assert not receiver.snapshot().locked


def test_retuning_keeps_what_was_heard_and_reads_the_new_carrier():
    """A secondary control channel is the same system saying the same things,
    so the ledger stays and the clock carries on - but the carrier is new, and
    it sits somewhere else in the window."""
    first = synth.window(
        synth.c4fm(synth.control_channel(0x293, MESSAGES)),
        rate=240_000,
        offset_hz=25_000.0,
    )
    receiver, _ = _run(first, 240_000, 25_000.0, 4_096)
    before = receiver.seconds
    heard = {group.talkgroup for group in receiver.snapshot().talkgroups}

    receiver.retune(-37_000.0)
    later = [synth.grant(420, 4321, 99), synth.grant_update(420, 4321, 0, 0)] * 6
    second = synth.window(
        synth.cqpsk(synth.control_channel(0x293, later, seed=5)),
        rate=240_000,
        offset_hz=-37_000.0,
    )
    got = []
    for start in range(0, second.size, 4_096):
        got += receiver.process(second[start : start + 4_096])

    assert got
    assert min(tsbk.seconds for tsbk in got) > before
    state = receiver.snapshot()
    assert heard | {4321} <= {group.talkgroup for group in state.talkgroups}
    assert state.wacn == 0xA1B2C


def test_a_message_is_named_by_the_standard_or_by_its_numbers():
    def name(block: bytes) -> str:
        return p25.message_name(p25.Tsbk.from_bytes(block))

    assert name(synth.grant(400, 1, 2)) == "GRP_V_CH_GRANT"
    assert name(synth.patch(3201, 3202)) == "MOT_GRG_ADD_CMD"
    # Nothing here reads these, so nothing here names them.
    assert name(synth.tsbk(0x2C, 0)) == "opcode 2C"
    assert name(synth.tsbk(0x05, 0, mfid=0xA4)) == "L3Harris opcode 05"
    assert name(synth.tsbk(0x05, 0, mfid=0x10)) == "vendor 10 opcode 05"


# -- following the system -------------------------------------------------------


def test_the_plain_secondary_broadcast_names_two_control_channels():
    decoder = p25.P25Decoder()
    _feed(decoder, synth.iden_up(0, 851_006_250, 6_250, -45_000_000))
    _feed(decoder, synth.secondary_control(1, 5, 88, 300))
    assert decoder.snapshot(1.0, 0, 0, None).secondary_hz == (
        851_006_250 + 88 * 6_250,
        851_006_250 + 300 * 6_250,
    )


def test_the_explicit_form_names_one_because_its_second_is_the_way_back():
    """The second channel of the explicit form is the one radios transmit on.
    A receiver sent there hears nothing, so it must never become a place for
    the session to go looking."""
    decoder = p25.P25Decoder()
    _feed(decoder, synth.iden_up(0, 851_006_250, 6_250, -45_000_000))
    _feed(decoder, synth.secondary_control_explicit(1, 5, 88, 300))
    assert decoder.snapshot(1.0, 0, 0, None).secondary_hz == (851_006_250 + 88 * 6_250,)


def _named(control_hz=None, secondary=()) -> p25.P25State:
    return p25.P25State(control_hz=control_hz, secondary_hz=tuple(secondary))


def test_with_nothing_named_the_hunt_stays_where_it_was_put():
    """Guessing would be wandering off; the screen reports the channel lost."""
    hunt = p25.ControlHunt(851_000_000)
    assert hunt.step(600.0, None) is None
    assert hunt.step(600.0, last_frame=1.0) is None
    assert hunt.current_hz == 851_000_000


def test_a_channel_that_goes_quiet_is_left_for_one_the_system_named():
    hunt = p25.ControlHunt(851_000_000)
    hunt.learn(_named(851_000_000, [852_000_000]))
    assert hunt.step(10.0 + p25.LOST_S - 0.1, last_frame=10.0) is None
    assert hunt.step(10.0 + p25.LOST_S + 0.1, last_frame=10.0) == 852_000_000
    assert hunt.current_hz == 852_000_000
    assert hunt.hops == 1


def test_arriving_on_a_channel_is_given_longer_than_losing_one():
    hunt = p25.ControlHunt(851_000_000)
    hunt.learn(_named(None, [852_000_000]))
    assert p25.ACQUIRE_S > p25.LOST_S
    assert hunt.step(p25.ACQUIRE_S - 0.1, None) is None
    assert hunt.step(p25.ACQUIRE_S + 0.1, None) == 852_000_000


def test_a_frame_from_the_channel_it_left_does_not_count_for_the_new_one():
    hunt = p25.ControlHunt(851_000_000)
    hunt.learn(_named(None, [852_000_000]))
    assert hunt.step(20.0, last_frame=10.0) == 852_000_000
    # Still the frame from 10 s, which was heard on the channel it left.
    assert hunt.step(20.0 + p25.ACQUIRE_S - 0.1, last_frame=10.0) is None
    assert hunt.step(20.0 + p25.ACQUIRE_S + 0.1, last_frame=10.0) == 851_000_000


def test_back_from_a_call_the_hunt_says_it_is_regaining_not_lost():
    """The moment after every call, before the frame sync is found again,
    was reported on the Trunked page as the control channel lost."""
    hunt = p25.ControlHunt(851_000_000)
    hunt.learn(_named(851_000_000, [852_000_000]))
    assert not hunt.regaining(10.0, last_frame=9.0)
    hunt.returned(30.0)
    # The last frame was heard before the radio went to the call.
    assert hunt.regaining(30.5, last_frame=20.0)
    assert hunt.step(30.5, last_frame=20.0) is None
    # Heard again: regained.
    assert not hunt.regaining(31.0, last_frame=30.8)
    # Not heard within the patience an arrival gets: that is a loss, and
    # the hunt moves on, after which there is nothing to be regaining.
    assert not hunt.regaining(30.0 + p25.ACQUIRE_S + 0.1, last_frame=20.0)
    assert hunt.step(30.0 + p25.ACQUIRE_S + 0.1, last_frame=20.0) == 852_000_000
    assert not hunt.regaining(30.0 + p25.ACQUIRE_S + 0.2, last_frame=20.0)


def test_the_hunt_comes_round_again_and_learns_each_name_once():
    hunt = p25.ControlHunt(851_000_000)
    hunt.learn(_named(851_000_000, [852_000_000, 853_000_000]))
    hunt.learn(_named(851_000_000, [853_000_000, 852_000_000]))
    assert hunt.candidates == [851_000_000, 852_000_000, 853_000_000]
    seen = []
    now = 0.0
    for _ in range(4):
        now += p25.ACQUIRE_S + 0.1
        seen.append(hunt.step(now, None))
    assert seen == [852_000_000, 853_000_000, 851_000_000, 852_000_000]


def test_opened_on_a_standby_the_hunt_learns_the_primary_from_the_system():
    hunt = p25.ControlHunt(852_000_000)
    hunt.learn(_named(851_000_000, [852_000_000]))
    assert hunt.candidates == [852_000_000, 851_000_000]


# -- recognising a channel from one short look -----------------------------------

# The sweep's look in the trunked bands: 100 ms in whole 4096-point frames.
LOOK = 241_664


def _look(channel, rate=2_400_000, offset_hz=-412_500.0, start=10_000):
    """One look at a channel that has been transmitting all along."""
    factor = rate // synth.CHANNEL_RATE
    piece = channel[start : start + LOOK // factor + 1]
    return synth.window(piece, rate=rate, offset_hz=offset_hz)[: LOOK * rate // 2_400_000]


def _voice(nac=0x293, frames=8):
    dibits = []
    for k in range(frames):
        dibits += synth.voice_frame(nac, 0x5 if k % 2 == 0 else 0xA, seed=k)
    return dibits


@pytest.mark.parametrize("start", [9_000, 10_200, 11_400, 12_600])
def test_one_short_look_reads_a_control_channel_header(start):
    """Wherever it lands: 100 ms always holds one header of a 75 ms frame."""
    channel = synth.cqpsk(synth.control_channel(0x293, MESSAGES * 4))
    found = p25.Sniffer().sniff(_look(channel, start=start), 2_400_000, -412_500.0)
    assert found.control_channel
    assert found.nac == 0x293
    assert found.voice == 0


def test_a_look_through_a_narrow_window_reads_it_too():
    channel = synth.cqpsk(synth.control_channel(0x293, MESSAGES * 4))
    iq = _look(channel, rate=240_000, offset_hz=25_000.0)
    assert p25.Sniffer().sniff(iq, 240_000, 25_000.0).control_channel


def test_the_simulcast_form_is_recognised():
    channel = synth.simulcast(
        synth.cqpsk(synth.control_channel(0x5D1, MESSAGES * 4)),
        delay_symbols=0.2,
        ratio=0.5,
    )
    found = p25.Sniffer().sniff(_look(channel), 2_400_000, -412_500.0)
    assert found.control_channel
    assert found.nac == 0x5D1


def test_a_look_a_little_off_the_channel_still_reads_it():
    """The sweep hands over the detector's centroid, a few hundred hertz out."""
    channel = synth.cqpsk(synth.control_channel(0x293, MESSAGES * 4))
    iq = _look(channel)
    assert p25.Sniffer().sniff(iq, 2_400_000, -412_500.0 + 450.0).control_channel


def test_a_voice_channel_is_p25_and_not_a_control_channel():
    # A voice frame is 180 ms, so a look can fall between two headers; this
    # one starts just before the second.
    found = p25.Sniffer().sniff(
        _look(synth.cqpsk(_voice()), start=8_000), 2_400_000, -412_500.0
    )
    assert found.voice > 0
    assert found.control == 0
    assert not found.control_channel


def test_noise_and_an_analog_channel_are_not_p25():
    rng = np.random.default_rng(5)
    noise = (rng.standard_normal(LOOK) + 1j * rng.standard_normal(LOOK)).astype(
        np.complex64
    )
    sniffer = p25.Sniffer()
    assert sniffer.sniff(noise, 2_400_000, -412_500.0).frames == 0
    t = np.arange(48_000) / 48_000
    analog = np.exp(2j * np.pi * np.cumsum(2_500 * np.sin(2 * np.pi * 800 * t)) / 48_000)
    iq = synth.window(analog.astype(np.complex64), offset_hz=-412_500.0)[:LOOK]
    assert sniffer.sniff(iq, 2_400_000, -412_500.0).frames == 0


def test_a_window_the_channel_rate_does_not_divide_is_not_looked_at():
    assert p25.Sniffer().sniff(np.zeros(1_000, np.complex64), 1_000_000, 0.0).frames == 0


def test_a_look_starts_afresh_whatever_the_last_one_heard():
    """One sniffer asks about every channel in a sweep, and one system's NAC
    must not make the next channel's frames look like somebody else's."""
    sniffer = p25.Sniffer()
    first = synth.cqpsk(synth.control_channel(0x293, MESSAGES * 4))
    second = synth.cqpsk(synth.control_channel(0x5D1, MESSAGES * 4, seed=3))
    assert sniffer.sniff(_look(first), 2_400_000, -412_500.0).nac == 0x293
    assert sniffer.sniff(_look(second), 2_400_000, -412_500.0).nac == 0x5D1


# -- watching the channel being listened to --------------------------------------


def _blocks(iq: np.ndarray, rate: int, seconds: float = 0.0137):
    """The listening path's blocks: 64 KB at 2.4 MS/s, the same span narrower."""
    step = max(1, int(rate * seconds))
    for start in range(0, iq.size, step):
        yield iq[start : start + step]


def _noise(seconds: float, rate: int, seed: int = 9) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(seconds * rate)
    return (0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(
        np.complex64
    )


@pytest.mark.parametrize("rate", [240_000, 2_400_000])
def test_a_control_channel_being_listened_to_is_recognised_and_named(rate):
    """Tuned to by hand: the channel is at the centre of the window."""
    channel = synth.cqpsk(synth.control_channel(0x293, MESSAGES * 2))
    iq = synth.window(channel, rate=rate, offset_hz=0.0)
    watch = p25.ControlWatch(rate)
    assert watch.snapshot() is None
    for block in _blocks(iq, rate):
        watch.feed(block)
    assert watch.recognised
    assert watch.looks == 1
    state = watch.snapshot()
    assert state is not None
    assert (state.wacn, state.system_id, state.nac) == (0xA1B2C, 0x1F4, 0x293)
    assert (state.rfss, state.site) == (1, 5)
    assert state.quality > 0.9


def test_a_channel_that_is_not_one_costs_a_look_every_couple_of_seconds():
    rate = 240_000
    watch = p25.ControlWatch(rate)
    for block in _blocks(_noise(5.0, rate), rate):
        watch.feed(block)
    assert not watch.recognised
    assert watch.snapshot() is None
    # 0.1 s looks two seconds apart: at 0.1, 2.2 and 4.3 s.
    assert watch.looks == 3


def test_a_voice_channel_is_not_taken_for_a_control_channel():
    rate = 240_000
    iq = synth.window(synth.cqpsk(_voice(frames=12)), rate=rate, offset_hz=0.0)
    watch = p25.ControlWatch(rate)
    for block in _blocks(iq, rate):
        watch.feed(block)
    assert not watch.recognised


def test_a_recognised_channel_that_goes_quiet_is_let_go():
    rate = 240_000
    channel = synth.cqpsk(synth.control_channel(0x293, MESSAGES))
    watch = p25.ControlWatch(rate)
    for block in _blocks(synth.window(channel, rate=rate, offset_hz=0.0), rate):
        watch.feed(block)
    assert watch.recognised
    for block in _blocks(_noise(p25.WATCH_LOST_S + 1.0, rate), rate):
        watch.feed(block)
    assert not watch.recognised
    assert watch.snapshot() is None


def test_a_new_channel_is_watched_from_the_start():
    rate = 240_000
    channel = synth.cqpsk(synth.control_channel(0x293, MESSAGES))
    watch = p25.ControlWatch(rate)
    for block in _blocks(synth.window(channel, rate=rate, offset_hz=0.0), rate):
        watch.feed(block)
    watch.reset()
    assert not watch.recognised
    assert watch.snapshot() is None
