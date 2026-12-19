"""The voice decoder's side of the boundary, against a stand-in for dsd-neo.

dsd-neo itself has never been run by these tests or on this machine: its
interface here is what its documentation and source say, and
`tests/fake_dsdneo.py` is that, written out as a program. What these prove
is that BetterSDR keeps its half of the bargain - connects, feeds, reads,
reconnects and stops - and that the pure parts say what they should.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pytest

from bettersdr.decode import dsdneo
from bettersdr.decode.p25voice import (
    PHASE_1,
    PHASE_2,
    STREAM_RATE_HZ,
    SlotState,
    VoiceChannel,
    VoiceDecoder,
    VoiceSetup,
    command,
    mix_down,
    read_call,
    slot_mask,
    to_cs16,
)

FAKE = [sys.executable, str(Path(__file__).with_name("fake_dsdneo.py"))]


def _wait(condition, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


# -- the pure parts -------------------------------------------------------------


def test_the_slot_mask_plays_one_slot_or_both():
    assert slot_mask(None) == 3
    assert slot_mask(0) == 1
    assert slot_mask(1) == 2


def test_the_identity_is_eleven_hex_digits_or_nothing():
    setup = VoiceSetup(PHASE_2, wacn=0xBEE00, system_id=0x3A1, nac=0x293)
    assert setup.identity == "BEE003A1293"
    assert VoiceSetup(PHASE_2, wacn=0xBEE00, system_id=0x3A1).identity is None
    assert VoiceSetup(PHASE_2, wacn=0, system_id=0x3A1, nac=0x293).identity is None


def test_the_command_line_for_each_phase():
    phase_one = command("dsd-neo.exe", VoiceSetup(PHASE_1, nac=0x293), 5000)
    assert phase_one[:5] == [
        "dsd-neo.exe",
        "-i",
        f"iqtcp:127.0.0.1:5000:{STREAM_RATE_HZ}:cs16",
        "-o",
        "-",
    ]
    assert "-f1" in phase_one and "-mq" in phase_one
    assert "-X" not in phase_one
    assert phase_one[phase_one.index("-V") + 1] == "3"

    setup = VoiceSetup(PHASE_2, wacn=0xBEE00, system_id=0x3A1, nac=0x293)
    phase_two = command(["py", "fake.py"], setup, 5000, slot=1, api_port=6000,
                        token_file="t.token")
    assert phase_two[:2] == ["py", "fake.py"]
    assert "-f2" in phase_two
    assert phase_two[phase_two.index("-X") + 1] == "BEE003A1293"
    assert phase_two[phase_two.index("-V") + 1] == "2"
    assert phase_two[phase_two.index("--api") + 1] == "6000"
    assert phase_two[phase_two.index("--api-token-file") + 1] == "t.token"


def test_a_call_line_is_read_forgivingly():
    slots = read_call(
        {
            "type": "call",
            "slots": [
                {"slot": 0, "state": 2, "tg_id": 101, "src_id": 7, "enc": False},
                {"slot": 1, "state": 3, "tg_id": 0, "src_id": "x", "enc": True},
                "not a slot",
                {"slot": "?", "state": 2},
                {"slot": 0, "state": 2, "tg_id": True, "later_field": [1, 2]},
            ],
        }
    )
    assert slots == (
        SlotState(0, 2, 101, 7, False),
        SlotState(1, 3, None, None, True),
        SlotState(0, 2, None, None, False),
    )
    assert slots[0].active and slots[1].ended
    assert read_call({"type": "event"}) is None
    assert read_call("nonsense") is None


def test_the_channel_is_cut_out_and_brought_to_the_stream_rate():
    rate, offset, tone = 240_000.0, 30_000.0, 1_500.0
    t = np.arange(int(rate * 0.2)) / rate
    iq = np.exp(2j * np.pi * (offset + tone) * t).astype(np.complex64)
    # Something loud just outside the channel, which the filter must remove.
    iq += np.exp(2j * np.pi * (offset + 40_000) * t).astype(np.complex64)
    out = VoiceChannel(rate, offset).process(iq)
    assert out.size == iq.size // 5
    settled = out[out.size // 4 :]
    spectrum = np.abs(np.fft.fft(settled))
    freqs = np.fft.fftfreq(settled.size, 1 / STREAM_RATE_HZ)
    assert abs(freqs[np.argmax(spectrum)] - tone) < 20
    assert np.mean(np.abs(settled)) == pytest.approx(1.0, rel=0.05)


def test_the_channel_is_the_same_block_by_block_as_in_one_go():
    rate, offset = 240_000.0, -30_000.0
    rng = np.random.default_rng(3)
    iq = (rng.standard_normal(24_007) + 1j * rng.standard_normal(24_007)).astype(
        np.complex64
    )
    whole = VoiceChannel(rate, offset).process(iq)
    pieces = VoiceChannel(rate, offset)
    parts = [pieces.process(iq[i : i + 997]) for i in range(0, iq.size, 997)]
    joined = np.concatenate(parts)
    assert joined.size == whole.size
    np.testing.assert_allclose(joined, whole, atol=1e-4)


def test_a_window_that_is_not_a_multiple_of_the_stream_rate_is_refused():
    with pytest.raises(ValueError):
        VoiceChannel(250_000.0, 0.0)


def test_cs16_is_full_scale_and_clipped():
    data = np.frombuffer(to_cs16(np.array([1 - 1j, 0.5 + 2j], dtype=np.complex64)),
                         dtype="<i2")
    assert data.tolist() == [32767, -32767, 16384, 32767]


def _speech(seconds: float = 0.5) -> np.ndarray:
    rng = np.random.default_rng(5)
    t = np.arange(int(8_000 * seconds)) / 8_000
    voice = 6_000 * np.sin(2 * np.pi * 180 * t) + 2_000 * np.sin(2 * np.pi * 730 * t)
    return (voice + rng.normal(0, 300, t.size)).astype("<i2")


def test_two_channels_are_recognised_from_the_audio_either_way():
    mono = _speech()
    duplicated = np.repeat(mono, 2)
    one_ear = np.column_stack((mono, np.zeros_like(mono))).ravel()
    for samples, channels in ((duplicated, 2), (one_ear, 2), (mono, 1)):
        # Started on the wrong guess every time: the audio has to correct it.
        layout = dsdneo._Layout(3 - channels)
        layout.observe(samples)
        assert layout.decided
        assert layout.channels == channels


def test_silence_decides_nothing():
    layout = dsdneo._Layout(2)
    layout.observe(np.zeros(4_000, dtype="<i2"))
    assert not layout.decided and layout.channels == 2


def test_mixing_down_keeps_the_level_whichever_ear_the_call_is_in():
    mono = _speech(0.1)
    both = mix_down(np.repeat(mono, 2), 2)
    left = mix_down(np.column_stack((mono, np.zeros_like(mono))).ravel(), 2)
    right = mix_down(np.column_stack((np.zeros_like(mono), mono)).ravel(), 2)
    for out in (both, left, right):
        np.testing.assert_array_equal(out, mono.astype(np.float32))
    np.testing.assert_array_equal(mix_down(mono, 1), mono.astype(np.float32))


# -- against the stand-in --------------------------------------------------------


def _channel_iq(seconds: float) -> np.ndarray:
    rng = np.random.default_rng(1)
    n = int(STREAM_RATE_HZ * seconds)
    return (0.1 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(
        np.complex64
    )


def _feed_for(decoder: VoiceDecoder, seconds: float) -> np.ndarray:
    """Feed `seconds` of channel IQ in 20 ms blocks and collect what comes back."""
    block = _channel_iq(0.02)
    collected = []
    for _ in range(int(seconds / 0.02)):
        decoder.feed(block)
        collected.append(decoder.audio())
        time.sleep(0.002)
    _wait(lambda: False, 0.4)
    collected.append(decoder.audio())
    return np.concatenate(collected)


@pytest.fixture
def decoder():
    made = VoiceDecoder(audio_rate=48_000, path=FAKE)
    yield made
    made.stop()


@pytest.mark.parametrize("phase", [PHASE_1, PHASE_2])
def test_channel_iq_in_is_audio_out_at_the_apps_rate(decoder, phase):
    setup = VoiceSetup(phase, wacn=0xBEE00, system_id=0x3A1, nac=0x293)
    assert decoder.start(setup, slot=0 if phase == PHASE_2 else None)
    assert _wait(lambda: decoder.snapshot().connected)
    audio = _feed_for(decoder, 1.0)
    # One second in is one second out: the stereo of Phase II has been read
    # as two channels, not as mono at twice the speed.
    assert audio.size == pytest.approx(48_000, rel=0.1)
    assert audio.dtype == np.float32
    settled = audio[4_800:]
    spectrum = np.abs(np.fft.rfft(settled))
    freqs = np.fft.rfftfreq(settled.size, 1 / 48_000)
    assert abs(freqs[np.argmax(spectrum)] - 1_000) < 10
    assert np.max(np.abs(settled)) == pytest.approx(0.25, rel=0.1)
    assert decoder.snapshot().playing


def test_the_control_api_is_found_and_read(decoder, monkeypatch):
    monkeypatch.setenv("FAKE_DSDNEO_TG", "101")
    assert decoder.start(VoiceSetup(PHASE_1, nac=0x293))
    assert _wait(lambda: decoder.snapshot().api)
    decoder.feed(_channel_iq(0.1))
    assert _wait(lambda: (decoder.slot_state(None) or SlotState(0, 0)).active)
    assert decoder.slot_state(None).talkgroup == 101
    assert not decoder.needs_restart(1)


def test_an_encrypted_call_is_reported_as_one(decoder, monkeypatch):
    monkeypatch.setenv("FAKE_DSDNEO_TG", "202")
    monkeypatch.setenv("FAKE_DSDNEO_ENC", "1")
    assert decoder.start(VoiceSetup(PHASE_1, nac=0x293))
    assert _wait(lambda: decoder.snapshot().api)
    decoder.feed(_channel_iq(0.1))
    assert _wait(lambda: (decoder.slot_state(None) or SlotState(0, 0)).encrypted)


def test_a_new_call_makes_the_decoder_start_over(decoder):
    setup = VoiceSetup(PHASE_2, wacn=0xBEE00, system_id=0x3A1, nac=0x293)
    assert decoder.start(setup, slot=0)
    assert _wait(lambda: decoder.snapshot().api)
    _feed_for(decoder, 0.2)
    decoder.begin(1)
    _feed_for(decoder, 0.2)
    assert _wait(lambda: "connected 2" in decoder.snapshot().log)
    # And the slot was changed over the API rather than by starting again.
    assert _wait(lambda: "slots 2" in decoder.snapshot().log)


def test_stopping_leaves_nothing_behind(decoder):
    assert decoder.start(VoiceSetup(PHASE_1, nac=0x293))
    process, folder = decoder._process, decoder._run_dir
    assert process is not None and folder is not None and folder.exists()
    decoder.stop()
    assert process.poll() is not None
    assert not folder.exists()
    assert not decoder.running
    assert decoder.audio().size == 0
    # Fed after stopping: nothing queued, nothing raised.
    decoder.feed(_channel_iq(0.02))


def test_a_decoder_that_exits_says_so(decoder, monkeypatch):
    monkeypatch.setenv("FAKE_DSDNEO_EXIT", "3")
    assert decoder.start(VoiceSetup(PHASE_1, nac=0x293))
    assert _wait(lambda: "code 3" in decoder.snapshot().error)
    assert "giving up" in decoder.snapshot().error
    assert not decoder.running


def test_no_installed_decoder_is_a_sentence(monkeypatch, tmp_path):
    monkeypatch.setenv("BETTERSDR_PLUGINS", str(tmp_path))
    monkeypatch.delenv("BETTERSDR_DSDNEO", raising=False)
    decoder = VoiceDecoder()
    assert not decoder.start(VoiceSetup(PHASE_1, nac=0x293))
    assert decoder.snapshot().error == "The voice decoder is not installed."


def test_a_program_windows_refuses_is_reported_in_setups_words(monkeypatch):
    def refuse(*args, **kwargs):
        error = OSError("This program is blocked by an application control policy")
        error.winerror = 4551
        raise error

    monkeypatch.setattr(dsdneo.subprocess, "Popen", refuse)
    decoder = VoiceDecoder(path=Path("C:/nowhere/dsd-neo.exe"))
    assert not decoder.start(VoiceSetup(PHASE_1, nac=0x293))
    error = decoder.snapshot().error
    assert "Windows would not start dsd-neo.exe" in error
    assert "Smart App Control" in error
    assert decoder._run_dir is None


# -- DMR, for the listening screen ---------------------------------------------


def test_the_command_line_for_dmr():
    normal = command("dsd-neo.exe", VoiceSetup(dsdneo.DMR), 5000)
    assert "-fs" in normal and "-xr" not in normal
    assert "-X" not in normal and "-f1" not in normal
    assert normal[normal.index("-V") + 1] == "3"
    inverted = command("dsd-neo.exe", VoiceSetup(dsdneo.DMR, inverted=True), 5000)
    assert "-xr" in inverted


def test_a_dmr_call_line_carries_its_colour_code_and_nothing_else_does():
    (slot,) = read_call(
        {
            "type": "call",
            "slots": [
                {"slot": 1, "state": 2, "tg_id": 9, "src_id": 31,
                 "receive_kind": 1, "receive_value": 13, "receive_known": True},
            ],
        }
    )
    assert (slot.slot, slot.talkgroup, slot.colour_code) == (1, 9, 13)
    # An NXDN RAN, an unknown one and a value out of range are not colour codes.
    for entry in (
        {"receive_kind": 3, "receive_value": 5},
        {"receive_kind": 1, "receive_value": 5, "receive_known": False},
        {"receive_kind": 1, "receive_value": 16},
    ):
        (slot,) = read_call({"type": "call", "slots": [{"slot": 0, "state": 2, **entry}]})
        assert slot.colour_code is None


def test_a_talker_alias_is_read_out_of_an_event_row():
    assert dsdneo.read_alias(
        {"type": "event", "row": {"slot": 1, "alias": "  Unit 12\x07 "}}
    ) == (1, "Unit 12")
    assert dsdneo.read_alias({"type": "event", "row": {"slot": 1}}) is None
    assert dsdneo.read_alias({"type": "call"}) is None


def test_dmr_plays_in_its_mode_with_the_colour_code_and_the_alias(decoder, monkeypatch):
    monkeypatch.setenv("FAKE_DSDNEO_TG", "9")
    monkeypatch.setenv("FAKE_DSDNEO_SLOT", "1")
    monkeypatch.setenv("FAKE_DSDNEO_CC", "13")
    monkeypatch.setenv("FAKE_DSDNEO_ALIAS", "Unit 12")
    assert decoder.start(VoiceSetup(dsdneo.DMR, inverted=True))
    assert _wait(lambda: decoder.snapshot().api)
    assert _wait(lambda: any(line.startswith("mode") for line in decoder.snapshot().log))
    (mode,) = [line for line in decoder.snapshot().log if line.startswith("mode")]
    assert "-fs" in mode and "-xr" in mode
    audio = _feed_for(decoder, 1.0)
    # Two channels read as two, so one second in is one second out.
    assert audio.size == pytest.approx(48_000, rel=0.1)

    def talking():
        return [state for state in decoder.slots() if state.active]

    assert _wait(lambda: bool(talking()) and talking()[0].alias == "Unit 12")
    (state,) = talking()
    assert (state.slot, state.talkgroup, state.colour_code) == (1, 9, 13)


def test_a_dmr_slot_is_switched_over_the_link_without_a_restart(decoder):
    assert decoder.start(VoiceSetup(dsdneo.DMR))
    assert _wait(lambda: decoder.snapshot().api)
    _feed_for(decoder, 0.2)
    decoder.play_slots(1)
    _feed_for(decoder, 0.2)
    assert _wait(lambda: "slots 2" in decoder.snapshot().log)
    # The call goes on: no reconnect, unlike a new trunked call.
    assert "connected 2" not in decoder.snapshot().log
    # Asked again for what it already plays, nothing is sent.
    decoder.play_slots(1)
    assert decoder.slot == 1
