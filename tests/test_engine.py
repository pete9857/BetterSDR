"""Tests for the engine's thread-crossing pieces.

The engine itself needs a dongle, but the two things that carry data between
threads do not, and they are where a mistake would be least visible: a mailbox
that queued instead of dropping would build unbounded latency, and a frame
whose bin frequencies were off by half a bin would put every signal on screen
at the wrong place.
"""

from __future__ import annotations

import math
import threading
from pathlib import Path

import numpy as np
import pytest

from bettersdr.audio import sessionlog
from bettersdr.audio.repro import ReproSettings
from bettersdr.core import engine as engine_module
from bettersdr.core.device import MAX_TUNE_HZ, MIN_TUNE_HZ
from bettersdr.core.engine import (
    DSP_BLOCK_BYTES,
    DSP_BLOCK_SECONDS,
    HD_ACQUIRE_TIMEOUT_S,
    SPECTRUM_HZ,
    DisplayFrame,
    Engine,
    Mailbox,
    dsp_block_bytes_for,
)
from bettersdr.decode import flex
from bettersdr.decode.hdradio import SAMPLE_RATE_HZ as HD_RATE
from bettersdr.decode.hdradio import HdState
from bettersdr.dsp.psd import DEFAULT_FFT_SIZE
from tests import synth_adsb as gen
from tests import synth_flex


def frame(bins: int = 8, center_hz: float = 100e6, rate: float = 2.4e6) -> DisplayFrame:
    return DisplayFrame(
        spectrum_db=np.zeros(bins, dtype=np.float32),
        center_hz=center_hz,
        sample_rate=rate,
        bin_width_hz=rate / bins,
        channel_power_dbfs=-30.0,
        bandwidth_hz=200_000.0,
        squelch_open=None,
        audio_latency_s=0.15,
        underruns=0,
        ring_overruns=0,
    )


# -- Mailbox ---------------------------------------------------------------


def test_empty_mailbox_reads_as_nothing():
    assert Mailbox().peek() is None


def test_newest_value_replaces_the_old_one():
    """Dropping frames is correct for a display; queueing them is not."""
    box: Mailbox[int] = Mailbox()
    for value in range(100):
        box.put(value)
    assert box.peek() == 99


def test_peek_leaves_the_value_in_place():
    box: Mailbox[str] = Mailbox()
    box.put("frame")
    assert box.peek() == "frame"
    assert box.peek() == "frame"


def test_a_writer_thread_and_a_reader_thread_do_not_tear():
    """The GUI must never see a half-written slot while the DSP thread writes."""
    box: Mailbox[int] = Mailbox()
    box.put(0)
    stop = threading.Event()
    seen: list[int | None] = []

    def writer() -> None:
        for value in range(20_000):
            box.put(value)
        stop.set()

    thread = threading.Thread(target=writer)
    thread.start()
    while not stop.is_set():
        seen.append(box.peek())
    thread.join()

    assert all(value is not None for value in seen)
    assert box.peek() == 19_999


# -- DisplayFrame ----------------------------------------------------------

def test_frame_bin_frequencies_match_the_fft_convention():
    """Must agree with psd.Spectrum, or the display and detector disagree."""
    bins, rate, center = 8, 2.4e6, 100e6
    expected = center + np.fft.fftshift(np.fft.fftfreq(bins, 1.0 / rate))
    np.testing.assert_allclose(frame(bins, center, rate).frequencies(), expected)


def test_frame_is_centred_on_the_tuned_frequency():
    freqs = frame(bins=1024).frequencies()
    assert freqs[512] == 100e6
    assert freqs[0] < 100e6 < freqs[-1]


def test_frame_cannot_be_mutated_after_it_crosses_threads():
    import dataclasses

    import pytest

    with pytest.raises(dataclasses.FrozenInstanceError):
        frame().center_hz = 1.0


def test_dsp_block_reproduces_the_default_at_full_rate():
    assert dsp_block_bytes_for(2_400_000) == DSP_BLOCK_BYTES


def test_dsp_block_covers_the_same_span_of_time_at_every_rate():
    for rate in (240_000, 960_000, 2_400_000):
        seconds = dsp_block_bytes_for(rate) / 2 / rate
        assert 0.5 * DSP_BLOCK_SECONDS <= seconds <= 1.5 * DSP_BLOCK_SECONDS, rate


@pytest.mark.parametrize("rate", [240_000, 288_000, 960_000, 1_200_000, 2_400_000])
def test_a_display_frame_can_always_be_filled_in_time(rate):
    """A block is eight FFT frames at 2.4 MS/s and less than one at 240 kS/s.

    Where it is less than one the engine carries the remainder; this checks
    the carry can never take longer than a display interval to fill, which is
    what would turn "the spectrum updates slowly" into "the spectrum stops".
    """
    samples_per_block = dsp_block_bytes_for(rate) / 2
    blocks_needed = math.ceil(DEFAULT_FFT_SIZE / samples_per_block)
    seconds = blocks_needed * samples_per_block / rate
    assert seconds <= 1.0 / SPECTRUM_HZ * 1.5, f"{rate}: {seconds*1000:.0f} ms"


# -- the tuning choke point ------------------------------------------------


def test_tuning_out_of_range_is_clamped_rather_than_raised():
    """Every tuning path goes through here, and the one that used to bypass
    the display's own clamp - click-to-tune - killed the reader thread."""
    engine = Engine()
    engine.tune(400_000)
    assert engine.center_hz == MIN_TUNE_HZ
    engine.tune(2_000_000_000)
    assert engine.center_hz == MAX_TUNE_HZ


def test_tuning_in_range_is_untouched():
    engine = Engine()
    engine.tune(94_900_000)
    assert engine.center_hz == 94_900_000


def test_asking_for_a_gain_measurement_without_a_radio_does_nothing():
    Engine().auto_gain()  # must not raise


# -- gain measurement scheduling -------------------------------------------


class FakeReader:
    """Captures submitted commands instead of touching a device."""

    def __init__(self) -> None:
        self.commands = []

    def submit(self, command) -> None:
        self.commands.append(command)


def test_two_callers_asking_at_once_produce_one_probe():
    """A band change asks, and the window change it triggers asks again. The
    probe holds the reader thread, so running it twice is a real cost - it
    emptied the audio buffer for 23 underruns on a single hop to the AM band.
    """
    engine = Engine()
    engine.reader = FakeReader()
    engine.auto_gain()
    engine.auto_gain()
    engine.auto_gain()
    assert len(engine.reader.commands) == 1


def test_a_later_ask_is_honoured_once_the_probe_has_run():
    engine = Engine()
    engine.reader = FakeReader()
    engine.auto_gain()

    class Dev:
        sample_rate = 2_400_000
        gains_db = [0.0]

        def set_manual_gain(self, on): pass
        def reset_buffer(self): pass
        def read(self, n): return np.full(n, 128, dtype=np.uint8)

    engine.reader.commands[0](Dev())
    engine.auto_gain()
    assert len(engine.reader.commands) == 2


def test_a_failing_probe_does_not_wedge_later_ones():
    """`_gain_pending` must clear even when the measurement raises, or every
    subsequent band change silently skips its gain measurement."""
    engine = Engine()
    engine.reader = FakeReader()
    engine.auto_gain()

    class Broken:
        sample_rate = 2_400_000

        @property
        def gains_db(self):
            raise RuntimeError("dongle went away")

        def set_manual_gain(self, on): pass

    with pytest.raises(RuntimeError):
        engine.reader.commands[0](Broken())

    engine.auto_gain()
    assert len(engine.reader.commands) == 2


# -- Phase 3 controls ------------------------------------------------------


def _drain(engine: Engine) -> None:
    """Run whatever the control surface queued for the DSP thread.

    The engine defers anything that touches a stateful DSP object so it
    happens on the thread that owns it. Without a running thread the tests
    have to turn the handle themselves.
    """
    engine._drain_commands()


def test_the_demodulator_is_built_at_unity_with_no_limiter():
    """Volume and the clip belong to the audio chain, at the end of the path.

    An AGC placed behind either of them would spend its range undoing a fixed
    attenuator, or would be unable to recover what a limiter had flattened.
    """
    engine = Engine()
    assert engine._demod.volume == 1.0
    assert engine._demod.clip is False


def test_volume_reaches_the_audio_chain_rather_than_the_demodulator():
    engine = Engine()
    engine.set_volume(0.9)
    assert engine.audio.volume == 0.9
    assert engine._demod.volume == 1.0


def test_the_speakers_are_silent_until_somebody_asks_to_listen():
    """The app opens on Discover, on a frequency nobody chose this session."""
    engine = Engine()
    assert engine.audio.mute is True
    assert engine.muted is False


def test_reaching_the_listening_screen_starts_the_audio():
    engine = Engine()
    engine.start_audio()
    assert engine.audio.mute is False


def test_muting_while_silent_stays_silent_and_is_remembered():
    """The Mute control is a wish, and the launch silence is not it."""
    engine = Engine()
    engine.set_mute(True)
    assert engine.audio.mute is True
    engine.set_mute(False)
    assert engine.audio.mute is True

    engine.start_audio()
    assert engine.audio.mute is False


def test_a_mute_asked_for_before_the_audio_started_survives_it():
    engine = Engine()
    engine.set_mute(True)
    engine.start_audio()
    assert engine.audio.mute is True


def test_starting_the_audio_again_does_not_undo_a_mute():
    """Every visit to the listening screen calls it; only the first counts."""
    engine = Engine()
    engine.start_audio()
    engine.set_mute(True)
    engine.start_audio()
    assert engine.audio.mute is True


def test_deemphasis_override_replaces_the_stage_the_mode_chose():
    engine = Engine()
    assert engine._demod.deemphasis is not None  # wfm defaults to 75 us

    engine.set_deemphasis(None)
    _drain(engine)
    assert engine._demod.deemphasis is None

    engine.set_deemphasis(50.0)
    _drain(engine)
    assert engine._demod.deemphasis is not None


def test_deemphasis_override_survives_a_rebuild():
    """Changing bandwidth rebuilds the demodulator from the mode's defaults."""
    engine = Engine()
    engine.set_deemphasis(None)
    _drain(engine)
    engine.set_bandwidth(150_000.0)
    _drain(engine)
    assert engine._demod.deemphasis is None


def test_if_noise_reduction_is_installed_at_the_if_rate():
    """Not on the raw stream: 33% of a core there against 3% here."""
    engine = Engine()
    engine.set_if_noise_reduction(True)
    _drain(engine)
    assert engine._demod.if_stage is not None
    assert engine._demod.if_stage.sample_rate == engine._demod.if_rate
    assert engine._demod.if_stage.complex_input is True

    engine.set_if_noise_reduction(False)
    _drain(engine)
    assert engine._demod.if_stage is None


def test_offset_tuning_moves_the_tuner_but_not_the_display():
    engine = Engine()
    engine.tune(94_900_000)
    assert engine.device_center_hz == 94_900_000

    engine.set_offset_tuning(250_000.0)
    assert engine.center_hz == 94_900_000
    assert engine.device_center_hz == 95_150_000


def test_offset_tuning_is_clamped_like_every_other_tuning_path():
    engine = Engine()
    engine.tune(MAX_TUNE_HZ)
    engine.set_offset_tuning(1_000_000.0)
    assert engine.device_center_hz == MAX_TUNE_HZ


def test_display_settings_rebuild_the_spectrum():
    engine = Engine()
    engine.set_display(fft_size=1024, window="blackmanharris", smoothing=0.5)
    _drain(engine)
    assert engine.fft_size == 1024
    assert engine._spectrum.window_name == "blackmanharris"
    assert engine._spectrum.smoothing == 0.5


def test_display_settings_keep_the_ones_not_given():
    engine = Engine()
    engine.set_display(fft_size=8192)
    _drain(engine)
    engine.set_display(smoothing=0.25)
    _drain(engine)
    assert engine.fft_size == 8192
    assert engine._spectrum.smoothing == 0.25


def test_an_unknown_window_is_refused_at_the_call_site():
    """Rejected here rather than on the DSP thread, where the exception would
    unwind a worker nobody is watching."""
    with pytest.raises(ValueError, match="unknown window"):
        Engine().set_display(window="not-a-window")


def test_a_rate_change_rebuilds_the_front_end_around_the_new_rate():
    """A quarter-second DC time constant at 2.4 MS/s is two and a half
    seconds at 240 kS/s if the stage is left as it was."""
    engine = Engine()
    engine._apply_sample_rate(240_000)
    assert engine.front.sample_rate == 240_000.0
    assert engine._spectrum.sample_rate == 240_000.0


def test_a_rate_change_keeps_the_display_settings():
    engine = Engine()
    engine.set_display(fft_size=1024, window="flattop", smoothing=0.3)
    _drain(engine)
    engine._apply_sample_rate(240_000)
    assert engine.fft_size == 1024
    assert engine._spectrum.window_name == "flattop"
    assert engine._spectrum.smoothing == 0.3


def test_recording_reports_nothing_when_nothing_is_recording():
    status = Engine().recording
    assert not status.active
    assert status.audio_path is None


def test_recording_opens_and_closes_files(tmp_path):
    engine = Engine()
    engine.recording_dir = tmp_path
    engine.tune(94_900_000)

    engine.start_recording(audio=True, iq=True)
    _drain(engine)
    status = engine.recording
    assert status.active
    assert "94900000Hz_AF" in (status.audio_path or "")
    assert "94900000Hz_IQ" in (status.iq_path or "")

    engine._service_recorders(
        np.full(2_048, 128, dtype=np.uint8), np.zeros(512, dtype=np.float32)
    )
    engine.stop_recording()
    _drain(engine)
    assert not engine.recording.active
    assert len(list(tmp_path.glob("*.wav"))) == 2


def test_repro_reports_nothing_when_it_is_off():
    status = Engine().repro
    assert not status.enabled
    assert not status.recording
    assert status.clip_path is None


def test_repro_writes_into_the_recordings_folder(tmp_path):
    """At the root, beside the IQ captures - the two carry different prefixes
    and sort apart. It used to have a subfolder of its own; what gets one now
    is what is *derived* from a recording. See Amendment 24."""
    engine = Engine()
    engine.recording_dir = tmp_path
    engine.tune(94_900_000)
    engine.set_repro_settings(ReproSettings())
    engine.start_repro()
    _drain(engine)
    assert engine.repro.enabled

    engine._service_repro(np.zeros((4_800, 2), dtype=np.float32))
    status = engine.repro
    assert status.recording
    assert Path(status.clip_path or "").parent == tmp_path
    assert Path(status.clip_path or "").name.startswith("RR-94.900MHz-")

    engine.stop_repro()
    _drain(engine)
    assert not engine.repro.enabled


def test_repro_is_fed_nothing_while_it_is_off():
    engine = Engine()
    engine._service_repro(np.zeros((4_800,), dtype=np.float32))
    assert not engine.repro.recording


def test_an_hd_session_names_the_recording_from_its_own_signal(hd, tmp_path):
    """A half hour of 96.5 MHz recorded through HD once went into its notes
    with no station in it at all, because the recorder was only ever handed
    RDS and RDS is not running during an HD session. The digital signal
    names the station and tags the song itself, and that is what goes in."""
    engine = _running_hd(96_500_000)
    engine.recording_dir = tmp_path
    engine.set_repro_settings(ReproSettings())
    engine.start_repro()
    _drain(engine)
    assert engine._hd is not None
    engine._hd.snapshot = lambda: HdState(
        running=True,
        synced=True,
        station="KCZC",
        genre="Adult Hits",
        artist="Fleetwood Mac",
        title="Dreams",
        album="Rumours",
    )

    for _ in range(50):
        engine._service_repro(np.zeros((4_800, 2), dtype=np.float32))
    assert engine.repro.radio_text == "Fleetwood Mac - Dreams"
    engine.stop_repro()
    _drain(engine)

    (notes,) = tmp_path.glob("RR-*.rrlog")
    log = sessionlog.read(notes)
    assert log.meta["station"] == "KCZC"
    assert log.meta["genre"] == "Adult Hits"
    assert log.meta["source"] == sessionlog.SOURCE_HD
    (song,) = log.of(sessionlog.SONG)
    assert (song.get("artist"), song.get("title"), song.get("album")) == (
        "Fleetwood Mac",
        "Dreams",
        "Rumours",
    )
    assert list(log.of(sessionlog.TEXT)) == []


def test_changing_the_caps_does_not_restart_the_session(tmp_path):
    """Starting resets the session clock, and a change of hang time must not."""
    engine = Engine()
    engine.recording_dir = tmp_path
    engine.start_repro()
    _drain(engine)
    engine.set_repro_settings(ReproSettings(hang_s=9.0))
    _drain(engine)
    assert engine.repro.enabled
    assert engine._repro is not None
    assert engine._repro.settings.hang_s == 9.0
    engine.stop_repro()
    _drain(engine)


def test_stopping_the_engine_closes_a_repro_recording(tmp_path):
    """It has a file open under a name that says "recording", and closing it
    is what gives the file its end time."""
    engine = Engine()
    engine.recording_dir = tmp_path
    engine.tune(162_550_000)
    engine.start_repro()
    _drain(engine)
    for _ in range(3):
        engine._service_repro(np.full((48_000, 2), 0.2, dtype=np.float32))
    engine.stop()

    written = list(tmp_path.glob("*.mp3"))
    assert len(written) == 1
    assert "-recording.mp3" not in written[0].name
    assert written[0].name.startswith("RR-162.550MHz-")


def test_stopping_the_engine_closes_a_recording(tmp_path):
    """A WAV left without its final header length is unplayable, which loses
    the whole recording rather than its last block."""
    engine = Engine()
    engine.recording_dir = tmp_path
    engine.start_recording(iq=True)
    _drain(engine)
    engine.stop()
    assert not engine.recording.active
    written = list(tmp_path.glob("*.wav"))[0]
    assert written.stat().st_size >= 44  # a complete WAV header


def test_a_recorder_that_stops_itself_is_noticed(tmp_path):
    from bettersdr.audio.record import RecordingLimits

    engine = Engine()
    engine.recording_dir = tmp_path
    engine.recording_limits = RecordingLimits(max_bytes=1_024, min_free_bytes=0)
    engine.start_recording(iq=True)
    _drain(engine)

    for _ in range(4):
        engine._service_recorders(
            np.full(2_048, 128, dtype=np.uint8), np.zeros(0, dtype=np.float32)
        )

    status = engine.recording
    assert not status.active
    assert "size limit" in (status.message or "")


def test_capture_declines_when_the_radio_is_not_running():
    assert Engine().capture(0.1, timeout=0.1) is None


def test_capture_collects_what_it_was_asked_for():
    """The DSP thread fills the request on its way past; nothing else may
    reach into the sample stream."""
    from bettersdr.core.engine import _Capture

    request = _Capture(1_000)
    request.feed(np.ones(400, dtype=np.complex64))
    assert not request.done.is_set()
    request.feed(np.ones(900, dtype=np.complex64))
    assert request.done.is_set()
    assert request.result().size == 1_000


# -- RDS ---------------------------------------------------------------------


def test_rds_is_attached_to_broadcast_fm_and_to_nothing_else():
    engine = Engine()
    assert engine._rds is not None
    assert engine._demod.mpx_sink is engine._rds

    engine._rebuild("nfm", None)
    assert engine._rds is None


def test_narrowing_the_channel_filter_past_the_subcarrier_detaches_rds():
    """RDS sits 57 kHz off centre, so a narrow filter removes it from the air.

    Leaving the receiver attached there would burn CPU decoding a subcarrier
    the channel filter had already thrown away, and report a station that had
    simply stopped being received rather than stopped transmitting.
    """
    engine = Engine()
    engine._rebuild("wfm", 80_000.0)
    assert engine._rds is None

    engine._rebuild("wfm", 200_000.0)
    assert engine._rds is not None


def test_rds_can_be_switched_off():
    engine = Engine()
    engine.set_rds(False)
    engine._apply_rds()
    assert engine._rds is None
    assert engine._demod.mpx_sink is None


# -- pagers ------------------------------------------------------------------


def test_the_pager_decoder_is_attached_to_a_two_way_channel_and_to_nothing_else():
    """The mirror image of RDS: what pager data needs is a *narrow* FM channel.

    A broadcast station is 200 kHz wide and carries no pager traffic, so a
    decoder left attached there would cost 2% of a core for the whole time
    somebody was listening to music.
    """
    engine = Engine()
    assert engine._pager is None

    engine._rebuild("nfm", 20_000.0)
    assert engine._pager is not None
    assert engine._demod.data_sink is engine._pager

    engine._rebuild("wfm", None)
    assert engine._pager is None
    assert engine._demod.data_sink is None


def test_the_pager_decoder_runs_both_protocols_on_the_one_slot():
    """POCSAG and FLEX share a channel plan, so both listen and one answers.

    One object on the slot rather than two, because the slot is single and
    the demodulator must go on having exactly one listener - see
    `decode/pager.py` for why the protocol is not chosen from the band plan.
    """
    engine = Engine()
    engine._rebuild("nfm", 20_000.0)
    assert engine._pager.pocsag.if_rate == engine._demod.if_rate
    assert engine._pager.flex.if_rate == engine._demod.if_rate


def test_the_pager_decoder_and_rds_do_not_evict_one_another():
    """Two decoders, two slots. One slot would make this silently exclusive."""
    engine = Engine()
    engine._rebuild("wfm", 200_000.0)
    assert engine._rds is not None
    assert engine._demod.mpx_sink is engine._rds
    assert engine._demod.data_sink is None

    engine._rebuild("nfm", 20_000.0)
    assert engine._demod.mpx_sink is None
    assert engine._demod.data_sink is engine._pager


def test_the_pager_decoder_can_be_switched_off():
    engine = Engine()
    engine._rebuild("nfm", 20_000.0)
    engine.set_pager(False)
    engine._apply_pager()
    assert engine._pager is None
    assert engine._demod.data_sink is None


def _on_a_pager_channel() -> Engine:
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.center_hz = 929_612_500
    engine._rebuild("nfm", 20_000.0)
    return engine


def _hear_flex(engine: Engine) -> None:
    """One FLEX frame through the receiver the engine built, as the demodulator would."""
    mode = flex.MODES[flex.A_6400]
    body = [synth_flex.message_header(continued=False, fragment=3, number=2)]
    body += synth_flex.alpha_words("BOILER 3")
    phases = [synth_flex.phase(capcode=1234567, body=body)]
    phases += [synth_flex.idle_phase() for _ in range(mode.phases - 1)]
    wave = synth_flex.transmit(phases, mode=mode, if_rate=engine._demod.if_rate)
    engine._pager.process(wave / 2500.0)
    engine._apply_pager_stream()


def test_the_pager_stream_is_earned_by_a_frame_and_not_by_the_channel():
    """FLEX slices a 1.76 s frame from one anchor, and a block read has a gap.

    Measured on 929.6125 MHz: block reads gave 2-4% of codewords intact and
    the stream gave 81-100%. The same mechanism HD Radio needs - but a
    stream restart is longer than the jitter buffer, so it is asked for only
    once a frame has been read, and every ordinary two-way channel stays on
    block reads with nothing changed about it.
    """
    engine = _on_a_pager_channel()
    assert engine._pager is not None
    assert engine.reader.gapless == []

    _hear_flex(engine)
    assert engine._pager.flex_heard
    assert engine.reader.gapless == [True]

    # Leaving the channel resets the receiver, and the stream goes with it.
    engine._reset_pager()
    assert not engine._pager.flex_heard
    assert engine.reader.gapless == [True, False]


def test_the_pager_stream_goes_when_the_decoder_comes_off():
    engine = _on_a_pager_channel()
    _hear_flex(engine)
    engine._rebuild("wfm", None)
    assert engine._pager is None
    assert engine.reader.gapless == [True, False]

    engine._rebuild("nfm", 20_000.0)
    _hear_flex(engine)
    engine.set_pager(False)
    engine._apply_pager()
    assert engine.reader.gapless == [True, False, True, False]


def test_the_pager_stream_is_not_asked_for_twice():
    # Asked on every block, so a block that changes nothing must not restart
    # the stream: every submission is a teardown.
    engine = _on_a_pager_channel()
    _hear_flex(engine)
    engine._apply_pager_stream()
    engine._apply_pager_stream()
    assert engine.reader.gapless == [True]


def test_the_pager_stream_is_not_asked_for_before_there_is_a_reader():
    engine = Engine()
    engine._rebuild("nfm", 20_000.0)
    assert engine._pager is not None
    assert engine._pager_stream is False


def test_a_sweep_puts_the_pager_stream_back_to_block_reads_and_restores_it():
    """A sweep retunes at every step, and each command tears a stream down.

    So the stream goes before the sweep starts - where `_end_hd` goes - and
    comes back after the retune and the gain probe that end it, so it starts
    on the channel being returned to.
    """
    engine = _on_a_pager_channel()
    _hear_flex(engine)
    engine.start_scan(929e6, 932e6)
    _drain(engine)
    assert engine.reader.gapless == [True, False]
    engine._end_scan()
    _drain(engine)
    # The retune that ends a sweep resets the receiver, so the channel has
    # to earn the stream again - which the next frame does.
    assert engine.reader.gapless == [True, False]
    assert not engine._pager.flex_heard
    _hear_flex(engine)
    assert engine.reader.gapless == [True, False, True]


def test_a_monitor_session_puts_the_pager_stream_back_too():
    engine = _on_a_pager_channel()
    _hear_flex(engine)
    engine.start_monitor(929e6, 932e6)
    _drain(engine)
    assert engine.reader.gapless[-1] is False
    engine._end_monitor()
    _drain(engine)
    # `center_hz` never moved, so the receiver was not reset and the channel
    # is still the one that was heard to carry FLEX.
    assert engine.reader.gapless[-1] is True


def test_the_aircraft_screen_puts_the_pager_stream_back_too():
    engine = _on_a_pager_channel()
    _hear_flex(engine)
    engine.start_adsb()
    _drain(engine)
    assert engine.reader.gapless[-1] is False
    engine._end_adsb()
    _drain(engine)
    assert engine.reader.gapless[-1] is True


# -- stereo ------------------------------------------------------------------


def test_stereo_is_attached_to_broadcast_fm_and_to_nothing_else():
    engine = Engine()
    assert engine._stereo is not None
    assert engine._demod.stereo is engine._stereo

    engine._rebuild("nfm", None)
    assert engine._stereo is None


def test_narrowing_the_channel_filter_past_the_subcarrier_detaches_stereo():
    """The difference channel reaches 53 kHz out, so a narrow filter loses it.

    A decoder left attached there would sit on a pilot the channel filter had
    already removed, and the badge would report a station that had stopped
    being received rather than one that had stopped transmitting.
    """
    engine = Engine()
    engine._rebuild("wfm", 80_000.0)
    assert engine._stereo is None

    engine._rebuild("wfm", 200_000.0)
    assert engine._stereo is not None


def test_stereo_can_be_switched_off():
    engine = Engine()
    engine.set_stereo(False)
    engine._apply_stereo()
    assert engine._stereo is None
    assert engine._demod.stereo is None


# -- scanning ----------------------------------------------------------------
#
# Two things belonged to whichever band the radio was *listening* to and
# leaked into the sweep of a different one, both reproducible from the GUI in
# the same six clicks: scan the AM band, listen to a station in it, go back to
# Discover, pick FM Radio, scan.


class FakeScanReader(FakeReader):
    """A reader that also remembers the window it was asked for."""

    def __init__(self) -> None:
        super().__init__()
        self.sample_rates: list[int] = []
        self.tuned: list[int] = []
        self.gapless: list[bool] = []

    def set_sample_rate(self, rate: int) -> None:
        self.sample_rates.append(int(rate))

    def set_gapless(self, enabled: bool, transfer_bytes: int | None = None) -> None:
        self.gapless.append(bool(enabled))

    def tune(self, hz: int) -> None:
        self.tuned.append(int(hz))


class FakeGainDevice:
    """Just enough device for `choose_gain` to run against."""

    sample_rate = 2_400_000
    gains_db = (0.0, 20.0, 40.0)

    def __init__(self) -> None:
        self.center_freq = 0
        self.manual = False

    def set_manual_gain(self, enabled: bool) -> None:
        self.manual = bool(enabled)

    def reset_buffer(self) -> None:
        pass

    def read(self, n: int) -> np.ndarray:
        return np.full(n, 128, dtype=np.uint8)


def _scan_steps(engine: Engine) -> int:
    update = engine.scan_update()
    assert update is not None
    return update.progress.steps


def test_a_scan_does_not_inherit_the_window_it_was_listening_through():
    """The window belongs to the band being swept, not to the last station.

    Listening to an AM station leaves the engine at 240 kHz, which is right
    for listening and catastrophic for a sweep of FM broadcast: 141 steps
    instead of 12, through a window narrower than a single FM station, so the
    scan crawled across the dial and mismeasured everything it found.
    """
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.sample_rate = 240_000  # left over from the AM band

    engine.start_scan(88e6, 108e6)
    assert _scan_steps(engine) == 12


def test_a_band_that_asks_for_a_narrow_window_still_gets_one():
    """The fix above must not undo the reason `sample_rate_hz` exists: the AM
    band's own preference is still what a sweep of it uses."""
    engine = Engine()
    engine.reader = FakeScanReader()

    engine.start_scan(530e3, 1.7e6, sample_rate_hz=240_000)
    assert _scan_steps(engine) == 9


def test_a_sweep_below_the_upconverter_narrows_even_unasked():
    """A 2.4 MHz window at 530 kHz contains 0 Hz, where the V4's oscillator
    leak sits 65 dB above the noise. `safe_sample_rate` still guards this."""
    engine = Engine()
    engine.reader = FakeScanReader()

    engine.start_scan(530e3, 1.7e6)
    _drain(engine)
    assert engine.sample_rate < 2_400_000


def test_a_scan_measures_the_gain_of_the_band_it_is_about_to_sweep():
    """Coming from an AM station the tuner sits near 34 dB, over 20 dB more
    than the FM band takes without clipping the 8-bit ADC - and a clipped
    front end manufactures spurs the detector reports as stations."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_scan(88e6, 108e6)
    _drain(engine)

    assert engine.reader.commands, "no gain probe was queued for the sweep"
    device = FakeGainDevice()
    engine.reader.commands[-1](device)
    # The first tile centre, offset off-channel the way the sweep tunes.
    assert device.center_freq == 88_937_000
    assert engine.gain is not None


def test_a_failing_scan_gain_probe_does_not_abandon_the_sweep():
    """The sweep still measures at the old gain; a refused command is a
    diagnosable condition, not a reason to stop."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_scan(88e6, 108e6)
    _drain(engine)

    class Broken(FakeGainDevice):
        def set_manual_gain(self, enabled: bool) -> None:
            raise RuntimeError("dongle went away")

    engine.reader.commands[-1](Broken())  # must not raise
    assert engine.last_error is not None
    assert engine._sweeper is not None


def test_ending_a_sweep_re_measures_the_gain_for_where_it_returns_to():
    """`_probe_scan_gain` set the front end up for the band that was swept,
    which is not the band being listened to."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.center_hz = 710_000
    engine.start_scan(88e6, 108e6)
    _drain(engine)
    before = len(engine.reader.commands)

    engine._end_scan()
    assert len(engine.reader.commands) == before + 1
    assert engine.reader.tuned[-1] == 710_000


def test_a_second_end_of_scan_does_not_probe_again():
    """`stop_scan` queues `_end_scan` unconditionally and a sweep that ends on
    its own has already run it. A repeat probe is 340 ms of dead air."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_scan(88e6, 108e6)
    _drain(engine)
    engine._end_scan()
    after_first = len(engine.reader.commands)

    engine._end_scan()
    assert len(engine.reader.commands) == after_first


# -- aircraft ----------------------------------------------------------------
#
# Aircraft tracking is the first thing in the app that is a place the radio
# *goes* rather than a decoder hung off the audio path, so what is tested here
# is the borrowing and the giving back: the window, the frequency and the gain
# all belong to 1090 MHz for the duration and to the station being listened to
# afterwards.


def test_aircraft_tracking_takes_the_full_window_and_gives_it_back():
    """1090 MHz is a 1 Mbit/s data burst with half-microsecond pulses, so the
    window is a correctness requirement rather than a preference. Arriving
    from the AM band at 240 kS/s it has to widen, and put it back after."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.sample_rate = 240_000
    engine.center_hz = 710_000

    engine.start_adsb()
    _drain(engine)
    assert engine.sample_rate == 2_400_000
    assert engine.reader.tuned[-1] == 1_090_000_000
    assert engine._adsb is not None

    engine._end_adsb()
    assert engine.sample_rate == 240_000
    assert engine.reader.tuned[-1] == 710_000
    assert engine._adsb is None


def test_the_radio_is_reported_as_busy_the_instant_it_is_asked():
    """Same reason as `scanning`: the request is a command for the DSP
    thread, and a view polling at 5 Hz sees the gap between the two."""
    engine = Engine()
    engine.reader = FakeScanReader()

    engine.start_adsb()
    assert engine.receiving_adsb  # before the DSP thread has run anything
    _drain(engine)
    assert engine.receiving_adsb

    engine._end_adsb()
    assert not engine.receiving_adsb


def test_aircraft_tracking_measures_the_gain_for_1090_mhz():
    """The quietest band the app ever visits. Arriving on the FM band's
    8-12 dB would throw away most of the sky."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_adsb()
    _drain(engine)

    assert engine.reader.commands, "no gain probe was queued"
    engine.reader.commands[-1](FakeGainDevice())
    assert engine.gain is not None


def test_a_failing_gain_probe_does_not_abandon_reception():
    """A refused command is a diagnosable condition, not a reason to stop:
    the receiver still runs, at whatever gain was already set."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_adsb()
    _drain(engine)

    class Broken(FakeGainDevice):
        def set_manual_gain(self, enabled: bool) -> None:
            raise RuntimeError("dongle went away")

    engine.reader.commands[-1](Broken())  # must not raise
    assert engine.last_error is not None
    assert engine._adsb is not None


def test_a_scan_and_aircraft_tracking_do_not_both_take_the_radio():
    """Both borrow the frequency and the window and put them back. Two of
    them at once would have each restoring the other's idea of 'before'."""
    engine = Engine()
    engine.reader = FakeScanReader()

    engine.start_adsb()
    _drain(engine)
    engine.start_scan(88e6, 108e6)
    assert not engine.scanning

    engine._end_adsb()
    engine.start_scan(88e6, 108e6)
    _drain(engine)
    engine.start_adsb()
    assert not engine.receiving_adsb


def test_narrowing_the_window_stops_aircraft_tracking_and_says_so():
    """Below 2 MS/s the bit slicer is interpolating detail that is not in the
    data. Sitting there decoding nothing while the screen claims to be
    listening is the one outcome worse than stopping."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_adsb()
    _drain(engine)

    engine.center_hz = 94_900_000
    engine._apply_sample_rate(240_000)
    assert engine._adsb is None
    assert not engine.receiving_adsb
    assert engine.last_error is not None
    # The tuner still has to come back, or the radio sits at 1090 MHz while
    # `center_hz` says 94.9 and the app has quietly gone deaf. The window the
    # user just asked for is theirs to keep, though.
    assert engine.reader.tuned[-1] == 94_900_000
    assert engine._adsb_resume_rate is None


def test_a_window_change_that_is_still_wide_enough_rebuilds_the_receiver():
    """Every timing number in the receiver comes from the sample rate, so one
    that outlived a rate change would be reading a grid that had moved."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_adsb()
    _drain(engine)
    first = engine._adsb

    engine._apply_sample_rate(2_048_000)
    assert engine._adsb is not None
    assert engine._adsb is not first
    assert engine._adsb.sample_rate == 2_048_000


def test_a_second_stop_does_not_probe_again():
    """`stop_adsb` queues `_end_adsb` unconditionally and a window change can
    have ended reception already. A repeat probe is 340 ms of dead air."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_adsb()
    _drain(engine)
    engine._end_adsb()
    after_first = len(engine.reader.commands)

    engine._end_adsb()
    assert len(engine.reader.commands) == after_first


def test_a_decoded_aircraft_reaches_the_mailbox():
    """The whole path from a block of IQ to something a view can show."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_adsb()
    _drain(engine)

    even_lat, even_lon = gen.cpr_encode(47.6, -122.3, odd=False)
    iq = gen.burst(
        [
            gen.squitter(0x4B1234, gen.identity_me("BAW49")),
            gen.squitter(
                0x4B1234,
                gen.position_me(11, 31_000, False, even_lat, even_lon),
            ),
        ],
        rate=2_400_000,
    )
    engine._feed_adsb(iq)

    state = engine.adsb_update()
    assert state is not None
    assert [plane.address for plane in state.aircraft] == ["4B1234"]
    assert state.aircraft[0].callsign == "BAW49"
    assert state.aircraft[0].altitude_ft == 31_000


def test_an_empty_sky_is_published_the_moment_reception_is_asked_for():
    """Otherwise a view polling every 200 ms repopulates itself from the last
    session's aircraft in the gap before the DSP thread acts."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_adsb()
    _drain(engine)
    engine._feed_adsb(
        gen.burst([gen.squitter(0x4B1234, gen.identity_me("BAW49"))], rate=2_400_000)
    )
    assert engine.adsb_update().aircraft

    engine._end_adsb()
    engine.start_adsb()
    assert engine.adsb_update().aircraft == ()


def test_the_frequency_being_listened_to_survives_the_excursion():
    """`center_hz` means the frequency the *user* is on, and every view reads
    it to set itself up. Moving it to 1090 MHz had the listening screen take
    the band plan's aircraft entry - `raw` mode, and the 49.6 dB a quiet band
    asks for - and apply both to the FM station underneath. A sweep borrows
    the tuner without touching it, and so does this."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.center_hz = 94_900_000

    engine.start_adsb()
    _drain(engine)
    assert engine.center_hz == 94_900_000
    assert engine.reader.tuned[-1] == 1_090_000_000

    engine._end_adsb()
    assert engine.center_hz == 94_900_000
    assert engine.reader.tuned[-1] == 94_900_000


def test_the_gain_measured_on_the_way_back_cannot_be_suppressed():
    """The listening screen asks for a gain the instant it is shown, which
    during an aircraft session means a probe queued at 1090 MHz. Going through
    `auto_gain` here let that one stand in for this one, and an FM station
    came back 50 dB into overload - measured off air, with no RDS and no
    stereo to show for it."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.center_hz = 94_900_000
    engine.start_adsb()
    _drain(engine)

    engine.auto_gain()  # what the arriving screen does
    before = len(engine.reader.commands)
    engine._end_adsb()

    # A probe of its own, queued behind the retune rather than skipped
    # because somebody else's was already in flight.
    assert len(engine.reader.commands) == before + 1
    assert engine.reader.tuned[-1] == 94_900_000
    engine.gain = None
    engine.reader.commands[-1](FakeGainDevice())
    assert engine.gain is not None


def test_the_audio_stays_parked_until_every_probe_has_landed():
    """Two probes overlap on the way back: the listening screen asks for one
    the instant it is shown, and `_end_adsb` submits its own behind the
    retune. A boolean cleared by the first unparked the audio while the second
    was still running, which measured 5 to 12 underruns off air - and none at
    all on the same path with no view starting up beside it."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_adsb()
    _drain(engine)
    engine.reader.commands[-1](FakeGainDevice())  # the one for 1090 MHz

    engine.auto_gain()  # what the arriving screen does
    engine._end_adsb()
    assert engine.probing

    engine.reader.commands[-2](FakeGainDevice())
    assert engine.probing, "unparked while the second probe was still to run"
    engine.reader.commands[-1](FakeGainDevice())
    assert not engine.probing


# -- HD Radio ----------------------------------------------------------------
#
# The digital programme is the first feature that borrows the radio without
# going anywhere: it keeps the frequency and takes the window, at a rate no
# demodulator can be built for. So what these check is the borrowing - what is
# taken, what comes back, and what happens to a station that turns out not to
# carry HD at all. The decoder itself is somebody else's program and is
# exercised in `tests/test_hdradio.py`.


class FakeHdRadio:
    """The nrsc5 child process, without the child process."""

    started: list[FakeHdRadio] = []

    def __init__(self, program: int = 0, audio_rate: int = 48_000, path=None) -> None:
        self.program = int(program)
        self.audio_rate = int(audio_rate)
        self.running = False
        self.stopped = False
        self.fed = 0
        self.pending = np.zeros((0, 2), dtype=np.float32)

    def start(self) -> bool:
        self.running = True
        FakeHdRadio.started.append(self)
        return True

    def stop(self) -> None:
        self.running = False
        self.stopped = True

    def feed(self, raw) -> None:
        self.fed += len(raw)

    def audio(self) -> np.ndarray:
        block, self.pending = self.pending, np.zeros((0, 2), dtype=np.float32)
        return block

    def snapshot(self) -> HdState:
        return HdState(running=self.running, program=self.program)


@pytest.fixture
def hd(monkeypatch):
    """A decoder that costs nothing to start, and a build that has one."""
    FakeHdRadio.started = []
    monkeypatch.setattr(engine_module, "HdRadio", FakeHdRadio)
    monkeypatch.setattr(engine_module.hdradio, "available", lambda: True)
    return FakeHdRadio


def _listening(center_hz: int = 94_900_000) -> Engine:
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.center_hz = center_hz
    return engine


def _running_hd(center_hz: int = 94_900_000) -> Engine:
    engine = _listening(center_hz)
    engine.set_hd(True)
    _drain(engine)
    return engine


def test_a_session_borrows_the_window_and_leaves_the_frequency_alone(hd):
    """HD rides on the same carrier as the analog broadcast.

    So unlike a sweep or the aircraft screen this excursion does not go
    anywhere - and `center_hz` must not move, because every view reads it to
    decide what the radio is pointed at.
    """
    engine = _running_hd()
    assert engine.sample_rate == HD_RATE
    assert engine.reader.sample_rates[-1] == HD_RATE
    assert engine.center_hz == 94_900_000
    assert engine.reader.tuned == []


def test_the_stream_is_asked_for_after_the_probe_and_dropped_before_the_rest(hd):
    """A gain probe reads the device directly, which cannot happen while a
    stream is running - so gapless mode goes on last and comes off first."""
    engine = _running_hd()
    assert engine.reader.gapless == [True]
    assert engine.reader.commands, "the probe must be queued before the stream"

    engine.set_hd(False)
    _drain(engine)
    assert engine.reader.gapless == [True, False]


def test_the_window_it_borrows_has_no_demodulator_that_fits(hd):
    """1,488,375 is not a whole multiple of 48 kHz, and `demod.create`
    refuses rather than silently resampling by an awkward ratio - which is
    right, and is why the engine has to not ask. Asking raised on the DSP
    thread, which is the radio going deaf with nothing on screen to say why.
    """
    engine = _running_hd()
    assert engine.sample_rate % 48_000 != 0
    assert engine._demod.sample_rate == 2_400_000


def test_a_setting_chosen_during_a_session_is_applied_when_it_ends(hd):
    """There is no demodulator to apply it to at the time, and dropping it
    would be a control that silently does nothing while HD is on."""
    engine = _running_hd()
    engine.set_bandwidth(150_000.0)
    _drain(engine)
    assert engine._demod.bandwidth_hz != 150_000.0

    engine.set_hd(False)
    _drain(engine)
    assert engine.sample_rate == 2_400_000
    assert engine._demod.bandwidth_hz == 150_000.0


def test_ending_a_session_gives_back_the_window_the_tuner_and_the_gain(hd):
    engine = _running_hd()
    radio = engine._hd
    probes = len(engine.reader.commands)

    engine.set_hd(False)
    _drain(engine)
    assert radio.stopped
    assert engine._hd is None
    assert engine.sample_rate == 2_400_000
    assert engine.reader.sample_rates[-1] == 2_400_000
    assert engine.reader.tuned[-1] == 94_900_000
    # Measured at the window being returned to, not the one being left: the
    # neighbouring channels are back inside it.
    assert len(engine.reader.commands) == probes + 1


def test_offset_tuning_is_put_away_for_the_session_and_comes_back(hd):
    """The decoder reads the bytes ahead of the front-end chain, so a shift
    applied in software never reaches it - nrsc5 would be handed a station
    sitting a few hundred kHz off the middle of its window."""
    engine = _listening()
    engine.set_offset_tuning(300_000.0)
    engine.set_hd(True)
    _drain(engine)
    assert engine.front.offset_hz == 0.0
    assert engine.reader.tuned[-1] == 94_900_000

    engine.set_hd(False)
    _drain(engine)
    assert engine.front.offset_hz == 300_000.0
    assert engine.reader.tuned[-1] == 95_200_000


def test_asking_for_a_different_window_says_what_to_come_back_to(hd):
    """There is exactly one rate nrsc5 accepts, so a request during a session
    cannot be a request to change the window."""
    engine = _running_hd()
    engine.set_sample_rate(1_200_000)
    assert engine.sample_rate == HD_RATE
    assert engine._hd_resume_rate == 1_200_000

    engine.set_hd(False)
    _drain(engine)
    assert engine.sample_rate == 1_200_000


def test_re_asserting_the_current_window_leaves_the_resume_window_alone(hd):
    """`_guard_window` does this on every retune, and during a session the
    current window is the HD one - which is not a window the app otherwise
    uses, so narrowing it to the nearest one would quietly take a listener
    from 2.4 MS/s to 1.44 the moment they moved the dial."""
    engine = _running_hd()
    engine.set_sample_rate(engine.sample_rate)
    assert engine._hd_resume_rate == 2_400_000


def test_a_station_with_no_hd_hands_it_back_and_keeps_the_switch(hd):
    """The switch is a standing wish, not a command about one station.

    Leaving a receiver silent because a digital signal the station never
    advertised failed to appear is exactly the kind of dead end a beginner
    cannot diagnose - so the analog broadcast comes back on its own, and the
    next station still gets its chance.
    """
    engine = _running_hd()
    engine._hd_started -= HD_ACQUIRE_TIMEOUT_S + 1.0
    assert engine._feed_hd(np.zeros(16, dtype=np.uint8)).size == 0

    assert engine._hd is None
    assert engine.sample_rate == 2_400_000
    assert engine.hd_enabled
    assert "normal broadcast" in engine.hd_message
    # And not retried on this station, however many blocks go past.
    engine._apply_hd()
    assert engine._hd is None

    engine.tune(88_500_000)
    _drain(engine)
    assert engine._hd is not None


def test_a_session_is_not_offered_outside_broadcast_fm(hd):
    """NRSC-5 is an FM broadcast standard. Running the decoder anywhere else
    would be a feature that can only ever fail."""
    engine = _running_hd()
    engine.set_mode("nfm")
    _drain(engine)
    assert engine._hd is None
    assert engine.sample_rate == 2_400_000

    engine.set_mode("wfm")
    _drain(engine)
    assert engine._hd is not None


def test_the_subchannel_does_not_travel_across_the_dial(hd):
    """HD2 on one station has nothing whatever to do with HD2 on the next,
    and asking for it on a station that has only HD1 costs twelve seconds of
    silence to discover."""
    engine = _running_hd()
    engine.set_hd_program(1)
    _drain(engine)
    assert engine._hd.program == 1

    engine.tune(88_500_000)
    _drain(engine)
    assert engine.hd_program == 0
    assert engine._hd.program == 0


def test_a_programme_change_restarts_the_decoder_and_nothing_else(hd):
    """nrsc5 takes a programme change only as a console keypress, which a
    pipe cannot deliver, so the only way to ask is a new process. The window
    and the gain are already right and must not be paid for twice."""
    engine = _running_hd()
    windows, probes = len(engine.reader.sample_rates), len(engine.reader.commands)
    first = engine._hd

    engine.set_hd_program(1)
    _drain(engine)
    assert first.stopped
    assert len(FakeHdRadio.started) == 2
    assert engine._hd.program == 1
    assert len(engine.reader.sample_rates) == windows
    assert len(engine.reader.commands) == probes


def test_retuning_to_where_we_already_are_costs_nothing(hd):
    """Every click on the spectrum is a retune, and a restart is five and a
    half seconds of silence."""
    engine = _running_hd()
    radio = engine._hd
    engine.tune(94_900_000)
    _drain(engine)
    assert engine._hd is radio
    assert len(FakeHdRadio.started) == 1


def test_a_sweep_takes_the_window_back_before_recording_what_to_resume(hd):
    """A sweep must take nothing from the band it was listening to, and the
    HD window is the least representative one the app ever holds."""
    engine = _running_hd()
    engine.start_scan(88e6, 108e6)
    _drain(engine)
    assert engine._hd is None
    assert engine._resume_rate == 2_400_000
    assert engine._resume_hz == 94_900_000


def test_the_session_comes_back_after_a_sweep(hd):
    engine = _running_hd()
    engine.start_scan(88e6, 108e6)
    _drain(engine)
    engine._end_scan()
    _drain(engine)
    assert engine._hd is not None
    assert engine.sample_rate == HD_RATE


def test_aircraft_tracking_takes_the_window_back_too(hd):
    engine = _running_hd()
    engine.start_adsb()
    _drain(engine)
    assert engine._hd is None
    assert engine._adsb_resume_rate == 2_400_000

    engine._end_adsb()
    _drain(engine)
    assert engine._hd is not None


# -- sweeping several stretches of dial at once -------------------------------
#
# The Expert discovery screen lets several ranges be selected together. The
# two things a sweep of one band set up once - the window and the gain - now
# have to be set up per range, because those are precisely the two this app
# has measured to belong to the band rather than to the session.


class LoudBandDevice(FakeGainDevice):
    """A device where one band is loud and the other is quiet.

    Which is the whole point of measuring per range: 1090 MHz asks for
    49.6 dB where the FM band takes 20-33 on the same aerial, so a probe on
    one is not an answer for the other.
    """

    def __init__(self, loud_from: float = 88e6, loud_to: float = 108e6) -> None:
        super().__init__()
        self.loud = (loud_from, loud_to)
        self.gain_db = 0.0

    def read(self, n: int) -> np.ndarray:
        loud = self.loud[0] <= self.center_freq <= self.loud[1]
        # Level rises with gain, so stepping down from maximum reaches the
        # target sooner on the loud band than on the quiet one.
        swing = (127 if loud else 8) * (self.gain_db / max(self.gains_db))
        phase = np.arange(n) * (np.pi / 2)
        return np.clip(128 + swing * np.sin(phase), 0, 255).astype(np.uint8)


class FakeGainReader(FakeScanReader):
    """A reader that runs a submitted command against a fake device."""

    def __init__(self, device=None) -> None:
        super().__init__()
        self.device = device if device is not None else LoudBandDevice()
        self.gains: list[object] = []

    def submit(self, command) -> None:
        super().submit(command)
        command(self.device)

    def set_gain(self, db) -> None:
        self.gains.append(db)


AM = (530e3, 1.7e6, 240_000)
FM = (88e6, 108e6, None)


def test_a_scan_can_cover_several_ranges_at_once():
    engine = Engine()
    engine.reader = FakeScanReader()

    engine.start_scan(ranges=[AM, FM])
    assert _scan_steps(engine) == 9 + 12


def test_each_range_keeps_its_own_window():
    """One rate for a selection spanning AM and FM is wrong about one of them
    whichever way it goes: 2.4 MHz at 530 kHz is the upconverter's own
    oscillator leak, and 240 kHz across FM is narrower than one station."""
    engine = Engine()
    planned = engine.plan_ranges([AM, FM])
    assert [span.sample_rate for span in planned] == [240_000.0, 2_400_000.0]


def test_crossing_a_range_boundary_changes_the_window():
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_scan(ranges=[AM, FM])
    _drain(engine)
    sweeper = engine._sweeper
    assert sweeper is not None
    assert engine.sample_rate == 240_000

    while sweeper.current_rate == 240_000:
        sweeper._step_index += 1
    engine._prepare_sweep_step(sweeper, park_audio=True)
    assert engine.sample_rate == 2_400_000
    assert engine.reader.sample_rates[-1] == 2_400_000


def test_nothing_happens_in_the_middle_of_a_range():
    """A single-band sweep must cost exactly what it always did."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_scan(88e6, 108e6)
    _drain(engine)
    sweeper = engine._sweeper
    assert sweeper is not None
    before = len(engine.reader.commands)
    for _ in range(len(sweeper.steps)):
        engine._prepare_sweep_step(sweeper, park_audio=True)
        sweeper._step_index += 1
    assert len(engine.reader.commands) == before


def test_the_gain_is_measured_once_per_range_and_then_reused():
    """A probe is 340 ms of dead air. Three passes over sixty ranges would be
    minutes of it; setting a gain already measured is one register write."""
    engine = Engine()
    engine.reader = FakeGainReader()
    engine.start_scan(ranges=[AM, FM], passes=3)
    _drain(engine)
    sweeper = engine._sweeper
    assert sweeper is not None

    # One probe has already run, for the range the sweep starts on.
    assert len(engine.reader.commands) == 1
    for _ in range(3):
        for index in range(len(sweeper.steps)):
            sweeper._step_index = index
            engine._prepare_sweep_step(sweeper, park_audio=True)
    assert len(engine.reader.commands) == 2
    assert sorted(engine._sweep_gains) == [0, 1]
    # The two ranges genuinely wanted different gains, which is why measuring
    # once for the whole sweep would have been wrong...
    assert engine._sweep_gains[0] != engine._sweep_gains[1]
    # ...and every later crossing sets the measured one instead of measuring
    # again. Five crossings after the first two: three passes, two boundaries
    # each, minus the pass that ends on the second range.
    assert len(engine.reader.gains) == 4


def test_a_watched_channel_is_auditioned_through_its_own_range_window():
    """An AM station auditioned through a 2.4 MHz window is the oscillator
    leak drowning it - the fault `safe_sample_rate` exists for. Which window
    the sweep happened to stop on is not the right answer."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_monitor(ranges=[AM, FM], band_name="2 ranges")
    _drain(engine)
    assert engine._range_containing(1_000_000) == 0
    assert engine._range_containing(94_900_000) == 1
    assert engine._range_containing(500_000_000) is None

    engine.sample_rate = 2_400_000
    engine._sweep_range_index = 1
    engine._use_sweep_range(0, engine._monitor_ranges[0].sample_rate, 1_037_000, False)
    assert engine.sample_rate == 240_000


def test_a_monitor_of_several_ranges_sweeps_all_of_them():
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_monitor(ranges=[AM, FM])
    _drain(engine)
    sweeper = engine._monitor_sweeper
    assert sweeper is not None
    assert len(sweeper.steps) == 9 + 12
    assert sweeper.passes == 1


def test_an_empty_selection_starts_nothing():
    """Nothing selected is a real state, not a sweep of zero hertz."""
    engine = Engine()
    engine.reader = FakeScanReader()
    engine.start_scan(ranges=[])
    assert not engine.scanning
    engine.start_monitor(ranges=[])
    assert not engine.monitoring


def test_repro_notes_carry_what_only_the_engine_knows(tmp_path):
    """Mode and bandwidth are the receiver's, not the recorder's, and the
    notes beside a recording are where they are written down."""
    engine = Engine()
    engine.recording_dir = tmp_path
    engine.tune(94_900_000)
    engine.set_repro_settings(ReproSettings())
    engine.start_repro()
    _drain(engine)
    # Longer than `MIN_SIGNAL_S`, or the clip and its notes are thrown away.
    engine._service_repro(np.zeros((48_000, 2), dtype=np.float32))
    clip = Path(engine.repro.clip_path or "")
    log = sessionlog.read(sessionlog.log_path(clip))
    assert log.meta["mode"] == engine.mode
    assert log.meta["bandwidth_hz"] == engine._demod.bandwidth_hz
    assert log.meta["center_hz"] == 94_900_000.0
    engine.stop_repro()
    _drain(engine)
    assert not sessionlog.log_path(clip).exists()
    assert len(list(tmp_path.glob("*.rrlog"))) == 1
