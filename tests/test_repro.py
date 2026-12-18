"""Unattended recording: the gate, the caps, and the notes beside every file.

All of it runs against a clock the test moves by hand and synthetic audio from
`tests/synth_audio.py`, so a four-hour session cap is a few milliseconds - the
same bargain `tests/test_monitor.py` made, and for the same reason: every
rule here is a statement about elapsed time.

The songs are not here any more. They are cut out of a finished recording by
`audio/extract.py`, from the notes this recorder writes, and
`tests/test_extract.py` is where every script that used to be played at the
live segmenter is played now. What is left to check of the recorder is that
the notes say what happened, at the right frame, and survive everything that
can happen to a session.
"""

from __future__ import annotations

import re
import wave

import numpy as np
import pytest

from bettersdr.audio import encode
from bettersdr.audio import repro as rr
from bettersdr.audio import sessionlog as sl
from bettersdr.decode.rds import RdsDecoder
from tests import synth_audio as sa

RATE = 48_000
# A block a second. The state machine does not care how big a block is, and
# eighty times fewer iterations makes the difference between a test file that
# runs in seconds and one nobody waits for.
BLOCK_S = 1.0

pytestmark = pytest.mark.skipif(
    not encode.available(), reason="the MP3 encoder is not installed"
)

MUSIC = sa.music(12.0, seed=1).astype(np.float32)
SPEECH = sa.speech(12.0, seed=2).astype(np.float32)
QUIET = np.zeros(int(12.0 * RATE), dtype=np.float32)
SLOGAN = "The Mix 94.9"


class Clock:
    """A clock that only moves when the test says so."""

    def __init__(self, now: float = 1_756_600_000.0) -> None:
        self.now = float(now)

    def __call__(self) -> float:
        return self.now


class Station:
    """Somewhere to point the radio, and a cursor into its audio."""

    def __init__(self, radio: rr.ReproRadio, clock: Clock) -> None:
        self.radio = radio
        self.clock = clock
        self.at = 0

    def play(
        self,
        seconds: float,
        source: np.ndarray = MUSIC,
        *,
        text: str = "",
        squelch: bool | None = None,
        center_hz: float = 94.9e6,
        station: str = "KUOW",
        stereo: bool = False,
        block_s: float = BLOCK_S,
        song: tuple[str, str, str] = ("", "", ""),
        named_by: str = "",
        call: rr.CallNote | None = None,
    ) -> None:
        frames = int(block_s * RATE)
        artist, title, album = song
        for _ in range(int(round(seconds / block_s))):
            index = np.arange(self.at, self.at + frames) % source.size
            block = source[index]
            self.at += frames
            if stereo:
                block = np.stack([block, block], axis=1)
            self.radio.feed(
                block,
                squelch_open=squelch,
                center_hz=center_hz,
                station=station,
                radio_text=text,
                genre="Rock",
                artist=artist,
                title=title,
                album=album,
                source=named_by,
                call=call,
            )
            self.clock.now += block_s


@pytest.fixture
def station(tmp_path):
    """A running Repro-Radio with no session cap, and a way to feed it."""

    def build(**settings):
        settings.setdefault("max_session_s", 0.0)
        clock = Clock()
        radio = rr.ReproRadio(
            tmp_path, rr.ReproSettings(**settings), rate=RATE, clock=clock
        )
        radio.start()
        return Station(radio, clock), radio, tmp_path

    return build


def clips(folder):
    return sorted(p.name for p in folder.glob("RR-*.mp3"))


def seconds_of(path):
    """How long a mono MP3 is, from its size. CBR is what makes this possible."""
    return path.stat().st_size / (encode.MONO_BITRATE_KBPS * 1000 / 8)


# -- naming ------------------------------------------------------------------


def test_the_name_says_where_and_when():
    """Month, day, hour, minute and second, two digits each, local time.

    Local rather than UTC, and stated as a wall-clock time here rather than
    converted, because the whole point of the short form is that somebody
    reads the time off it and matches it to what they remember hearing.
    """
    from datetime import datetime

    start = datetime(2026, 8, 31, 14, 30, 12).astimezone()
    end = datetime(2026, 8, 31, 14, 31, 45).astimezone()
    assert (
        rr.clip_name(98.5e6, start, end)
        == "RR-98.500MHz-0831143012-0831143145.mp3"
    )


def test_a_trunked_channel_is_named_to_the_raster_it_sits_on():
    """Three places would call 854.4875 854.487, which is not a channel."""
    assert rr.mhz_text(162_550_000) == "162.550"
    assert rr.mhz_text(94_900_000) == "94.900"
    assert rr.mhz_text(854_487_500) == "854.48750"
    assert rr.mhz_text(769_356_250) == "769.35625"
    # A kilohertz raster keeps its three places, so no name already on disk
    # would have been written any differently.
    assert rr.mhz_text(1_090_000_000) == "1090.000"
    assert rr.mhz_text(27_185_000) == "27.185"


def test_a_recording_in_progress_says_so_in_its_name():
    from datetime import datetime

    start = datetime(2026, 8, 31, 14, 30, 12).astimezone()
    assert rr.clip_name(162.55e6, start).endswith("-recording.mp3")


# -- the audio held for the verdict ------------------------------------------


def test_the_recent_audio_is_always_two_channels():
    buffer = rr._Recent(seconds=2.0, rate=1000)
    buffer.push(np.ones(1000, dtype=np.float32))
    buffer.push(np.ones((1000, 2), dtype=np.float32))
    assert buffer.tail(2.0).shape == (2000, 2)


def test_asking_for_more_than_is_held_gives_what_there_is():
    buffer = rr._Recent(seconds=2.0, rate=1000)
    buffer.push(np.ones(1000, dtype=np.float32))
    assert buffer.tail(30.0).shape == (1000, 2)


def test_the_recent_audio_holds_no_more_than_it_needs():
    """It used to be the rolling buffer a song could start in the past from,
    42 MB of it. Now it is the verdict window and a little slack, and it must
    not quietly grow back."""
    buffer = rr._Recent(rate=RATE)
    for _ in range(20):
        buffer.push(np.zeros((RATE, 2), dtype=np.float32))
    assert buffer.seconds <= rr.RECENT_S + 1.0



# -- clips -------------------------------------------------------------------


def test_a_recording_opens_when_the_squelch_does(station):
    play, radio, folder = station()
    play.play(3.0, SPEECH, squelch=False)
    assert not radio.status.recording
    play.play(3.0, SPEECH, squelch=True)
    assert radio.status.recording
    assert radio.status.clip_path.endswith("-recording.mp3")


def test_a_pause_for_breath_is_not_two_files(station):
    """The hang time. Without it the radio is left recording one half of an
    exchange per file, which is the same failure as the monitor's release."""
    play, radio, folder = station(hang_s=3.0)
    play.play(4.0, SPEECH, squelch=True)
    play.play(2.0, QUIET, squelch=False)
    assert radio.status.recording
    play.play(4.0, SPEECH, squelch=True)
    radio.stop()
    assert len(clips(folder)) == 1


def test_the_recording_closes_after_the_hang_and_is_given_its_end(station):
    play, radio, folder = station(hang_s=2.0)
    play.play(4.0, SPEECH, squelch=True)
    play.play(5.0, QUIET, squelch=False)
    assert not radio.status.recording
    names = clips(folder)
    assert len(names) == 1
    assert "-recording.mp3" not in names[0]
    # 94.900 MHz, and two full timestamps.
    assert names[0].startswith("RR-94.900MHz-")
    # ...and two full ten-digit stamps, neither of them the in-progress name.
    assert re.fullmatch(r"RR-94\.900MHz-\d{10}-\d{10}\.mp3", names[0])


def test_a_noise_burst_that_opened_the_squelch_is_thrown_away(station):
    """Measured on how long the gate was open, not on how long the file is:
    with a hang time the file is always at least the hang long, so a length
    test on the file could never discard anything."""
    play, radio, folder = station(hang_s=3.0)
    play.play(0.2, SPEECH, squelch=True, block_s=0.2)
    play.play(6.0, QUIET, squelch=False)
    assert not radio.status.recording
    assert clips(folder) == []


def test_a_short_transmission_is_still_a_transmission(station):
    """The other side of the same threshold. Somebody saying "roger" is a
    second of audio, and it is the whole reason a scanner was left running."""
    play, radio, folder = station(hang_s=3.0)
    play.play(1.0, SPEECH, squelch=True, block_s=0.5)
    play.play(6.0, QUIET, squelch=False)
    assert len(clips(folder)) == 1


def test_the_block_that_opened_the_recording_is_in_it(station):
    """It used to be dropped, which is a fraction of a second of somebody
    starting to speak - and a whole recording, when the file was closed
    before a second block ever arrived."""
    play, radio, folder = station(hang_s=0.0)
    play.play(1.0, SPEECH, squelch=True, block_s=1.0)
    play.play(1.0, QUIET, squelch=False)
    names = clips(folder)
    assert len(names) == 1
    assert (folder / names[0]).stat().st_size > 1_000


def test_a_recording_nothing_was_ever_written_to_closes_cleanly(station):
    """`lameenc.flush` raises on an encoder that was never handed a sample,
    and pressing the button and changing your mind is not a corner case."""
    play, radio, folder = station()
    play.play(1.0, SPEECH, squelch=True)
    radio._close_clip("stopped")
    # Open one and close it without a single block going through.
    radio._open_clip(
        94.9e6, np.zeros(0, dtype=np.float32), rr._Heard(True, "", None, "", ""), "", 0.0
    )
    radio.stop()
    assert radio.status.message is None or "reached" not in radio.status.message


def test_one_long_recording_is_split_at_the_cap(station):
    play, radio, folder = station(max_clip_s=10.0)
    play.play(35.0, SPEECH, squelch=True)
    radio.stop()
    assert len(clips(folder)) == 4


def test_the_session_stops_itself_at_its_limit(station):
    play, radio, folder = station(max_session_s=20.0)
    play.play(40.0, SPEECH, squelch=True)
    assert not radio.status.enabled
    assert radio.finished
    assert "session limit" in radio.status.message
    # ...and what it had open was closed and named properly on the way out.
    assert len(clips(folder)) == 1
    assert "-recording.mp3" not in clips(folder)[0]


def test_nothing_is_recorded_once_it_has_stopped(station):
    play, radio, folder = station(max_session_s=20.0)
    play.play(40.0, SPEECH, squelch=True)
    before = clips(folder)
    play.play(30.0, SPEECH, squelch=True)
    assert clips(folder) == before


def test_no_squelch_means_record_everything(station):
    """A broadcast band sets no squelch, and the honest reading of that is
    "nothing is gating this", not "record nothing"."""
    play, radio, folder = station()
    play.play(6.0, MUSIC, squelch=None)
    assert radio.status.recording
    radio.stop()
    assert len(clips(folder)) == 1


def test_a_retune_closes_what_belonged_to_the_old_frequency(station):
    """A file whose name says one frequency must not contain another."""
    play, radio, folder = station()
    play.play(5.0, SPEECH, center_hz=162.55e6)
    play.play(5.0, SPEECH, center_hz=94.9e6)
    radio.stop()
    names = clips(folder)
    assert len(names) == 2
    assert any(name.startswith("RR-162.550MHz-") for name in names)
    assert any(name.startswith("RR-94.900MHz-") for name in names)


def test_something_else_borrowing_the_radio_closes_what_was_open(station):
    """A sweep, the aircraft screen and a monitor session all simply stop
    feeding this. Noticing the gap here means no call at each of those sites,
    and none to remember when the next such feature is written."""
    play, radio, folder = station()
    play.play(5.0, SPEECH)
    assert radio.status.recording
    # Five seconds of the radio being somewhere else entirely.
    play.clock.now += 5.0
    play.play(5.0, SPEECH)
    radio.stop()
    assert len(clips(folder)) == 2


def test_a_gain_probe_is_not_an_interruption(station):
    """340 ms of no capture is normal and must not split a recording."""
    play, radio, folder = station()
    play.play(5.0, SPEECH)
    play.clock.now += 0.4
    play.play(5.0, SPEECH)
    radio.stop()
    assert len(clips(folder)) == 1


def test_a_stereo_station_is_recorded_in_stereo(station):
    play, radio, folder = station()
    play.play(6.0, MUSIC, stereo=True)
    radio.stop()
    written = sorted(folder.glob("RR-*.mp3"))[0]
    # Stereo is twice the bitrate, so six seconds is about 96 kB rather than 48.
    assert written.stat().st_size > 80_000


# -- the encoder ------------------------------------------------------------


def test_the_encoder_is_handed_nothing_above_the_broadcast_limit():
    """Analog FM stereo stops at 15 kHz - the 19 kHz pilot has to sit above
    the audio - so everything a demodulator produces above that is hiss the
    transmitter never sent. It is the most expensive thing a lossy encoder
    can be given: noise looks like signal at every frequency and there is
    nothing to mask it behind, so the bits go there instead of on the record.
    """
    from bettersdr.audio.encode import BROADCAST_AUDIO_HZ
    from bettersdr.dsp.filters import LowPass

    rng = np.random.default_rng(1)
    noise = rng.normal(0, 0.1, (RATE, 2)).astype(np.float32)
    out = LowPass(RATE, BROADCAST_AUDIO_HZ).process(noise)
    freqs = np.fft.rfftfreq(RATE, 1 / RATE)

    def level(block, low, high):
        spectrum = np.abs(np.fft.rfft(block[:, 0]))
        return 20 * np.log10(spectrum[(freqs >= low) & (freqs < high)].mean() + 1e-12)

    # Everything the broadcast carries is untouched...
    kept = level(noise, 1_000, 14_000)
    assert level(out, 1_000, 14_000) == pytest.approx(kept, abs=0.5)
    # ...and everything above it is gone.
    assert level(out, 19_000, 24_000) < level(noise, 19_000, 24_000) - 40


# -- what it is written as ---------------------------------------------------


def clips_of(folder, extension):
    return sorted(p.name for p in folder.glob(f"RR-*.{extension}"))


def test_raw_recordings_are_wav_and_playable(station):
    play, radio, folder = station(file_format="wav")
    play.play(4.0, SPEECH, squelch=True)
    play.play(6.0, QUIET, squelch=False)
    radio.stop()

    assert clips_of(folder, "mp3") == []
    written = folder / clips_of(folder, "wav")[0]
    with wave.open(str(written), "rb") as handle:
        assert handle.getframerate() == RATE
        assert handle.getsampwidth() == 2
        # Four seconds of signal plus the hang, and nothing lost off the end.
        assert handle.getnframes() / RATE > 6.0


def test_a_recording_keeps_the_format_it_was_opened_in(station):
    """The drop-down may be moved while a file is open, and a `.wav` name over
    a stream of MP3 frames is a file nothing will play."""
    play, radio, folder = station()
    play.play(4.0, SPEECH, squelch=True)
    radio.settings = rr.ReproSettings(
        enabled=True, max_session_s=0.0, file_format="wav"
    )
    play.play(6.0, QUIET, squelch=False)
    radio.stop()

    assert clips_of(folder, "wav") == []
    assert len(clips_of(folder, "mp3")) == 1


def test_an_unreadable_format_is_read_as_the_default():
    assert rr.ReproSettings(file_format="ogg").format == rr.FORMAT_MP3
    assert rr.ReproSettings(file_format=".WAV").format == rr.FORMAT_WAV


# -- the status line ---------------------------------------------------------


def test_the_status_says_what_the_station_is_sending(station):
    """What the station says it is playing is shown while it is recorded -
    which is also the visible sign that the notes have something in them."""
    play, radio, folder = station()
    play.play(30.0, SPEECH, text=SLOGAN)
    assert radio.status.radio_text == SLOGAN
    play.play(3.0, SPEECH, text="")
    assert radio.status.radio_text == ""


# -- the join between the decoder and the notes ------------------------------


class Transmitter:
    """A station's RadioText field, sent as a station sends it.

    Segments at a time, as many as the message needs and the one it ends in -
    a message with no carriage return is padded to the end of the field, so
    the last segment carries some of that padding - round and round, through
    the gate `core/engine.py` puts in front of the segmenter, which is
    `text_steady`. Everything either side of this join has its own tests; the
    join itself had none, and the fault lived exactly there: a message shorter
    than the one it replaced was never called steady, so a station that
    alternates its slogan with the song produced one recognised song per
    session and then nothing. The notes are what read the text now, and
    `tests/test_extract.py` plays the same programme through this into them
    and then asks the extractor what it finds.
    """

    # RadioText gets a few groups a second in a normal group mix.
    SEGMENTS_PER_SECOND = 3

    def __init__(self) -> None:
        self.decoder = RdsDecoder()
        self.message = ""
        self._next = 0

    def send(self, message: str, seconds: float) -> str:
        """Transmit for `seconds`; the settled text, or empty, comes back."""
        if message != self.message:
            self.message, self._next = message, 0
        padded = f"{message:<64.64s}"
        segments = min(16, len(message.rstrip()) // 4 + 1)
        for _ in range(int(round(seconds * self.SEGMENTS_PER_SECOND))):
            index = self._next % segments
            self._next += 1
            chunk = padded[index * 4 : index * 4 + 4]
            block = (2 << 12) | (1 << 10) | (10 << 5) | index
            self.decoder.update(
                (
                    0x1234,
                    block,
                    (ord(chunk[0]) << 8) | ord(chunk[1]),
                    (ord(chunk[2]) << 8) | ord(chunk[3]),
                ),
                (True, True, True, True),
            )
        state = self.decoder.snapshot(True, 0, 0)
        return state.text if state.text_steady else ""


# -- the notes beside every recording ----------------------------------------


def logs(folder):
    return sorted(p.name for p in folder.glob("RR-*.rrlog"))


def log_of(folder, index=0):
    return sl.read(sorted(folder.glob("RR-*.rrlog"))[index])


def test_every_recording_has_notes_beside_it_with_the_same_name(station):
    play, radio, folder = station()
    play.play(5.0, SPEECH, squelch=True)
    radio.stop()
    (clip,) = clips(folder)
    (log,) = logs(folder)
    assert log == clip.replace(".mp3", ".rrlog")
    assert "-recording." not in log


def test_the_notes_say_what_was_being_recorded(station):
    play, radio, folder = station(hang_s=1.0)
    play.play(5.0, MUSIC, squelch=None, center_hz=96.5e6, station="JACK", stereo=True)
    radio.stop()
    log = log_of(folder)
    assert log.meta["center_hz"] == 96.5e6
    assert log.meta["channels"] == 2
    assert log.meta["rate"] == RATE
    assert log.meta["format"] == "mp3"
    assert log.meta["station"] == "JACK"
    assert log.meta["settings"]["hang_s"] == 1.0
    assert log.meta["started"].startswith("2025")
    assert log.ended.get("reason") == sl.ENDED_STOPPED
    assert log.ended.t == pytest.approx(5.0)


def test_a_recording_too_short_to_keep_takes_its_notes_with_it(station):
    play, radio, folder = station()
    play.play(0.2, SPEECH, squelch=True, block_s=0.1)
    play.play(5.0, QUIET, squelch=False)
    assert clips(folder) == []
    assert logs(folder) == []


def test_the_squelch_is_noted_at_its_edges_and_at_the_start(station):
    play, radio, folder = station(hang_s=10.0)
    play.play(3.0, SPEECH, squelch=True)
    play.play(2.0, QUIET, squelch=False)
    play.play(3.0, SPEECH, squelch=True)
    radio.stop()
    edges = [(e.t, e.get("open")) for e in log_of(folder).of(sl.SQUELCH)]
    assert edges == [(0.0, True), (3.0, False), (5.0, True)]


def test_no_squelch_is_noted_as_none_rather_than_as_open(station):
    """An extractor deciding what was dead air needs to know the gate was
    never measuring anything, not be told it was open the whole time."""
    play, radio, folder = station()
    play.play(3.0, MUSIC, squelch=None)
    radio.stop()
    edges = [(e.t, e.get("open")) for e in log_of(folder).of(sl.SQUELCH)]
    assert edges == [(0.0, None)]


def test_the_text_is_noted_when_it_changes_and_when_it_goes(station):
    play, radio, folder = station()
    play.play(2.0, MUSIC, text="")
    play.play(3.0, MUSIC, text="Beck - Loser")
    play.play(2.0, MUSIC, text="")
    play.play(3.0, MUSIC, text="Beck - Loser")
    radio.stop()
    seen = [(e.t, e.get("text")) for e in log_of(folder).of(sl.TEXT)]
    assert seen == [(2.0, "Beck - Loser"), (5.0, ""), (7.0, "Beck - Loser")]


def test_the_station_naming_itself_is_noted(station):
    play, radio, folder = station()
    play.play(2.0, MUSIC, station="")
    play.play(2.0, MUSIC, station="KUOW")
    radio.stop()
    log = log_of(folder)
    assert log.meta["station"] == ""
    (named,) = log.of(sl.STATION)
    assert (named.t, named.get("station")) == (2.0, "KUOW")


def test_a_song_the_station_tagged_is_noted_in_its_own_fields(station):
    """HD Radio names the song in labelled fields rather than a line of text,
    and the notes keep them apart - a reader should not have to re-split
    what arrived already split. The blank is written like the blank text."""
    play, radio, folder = station()
    dreams = ("Fleetwood Mac", "Dreams", "Rumours")
    play.play(2.0, MUSIC, station="KCZC", named_by=sl.SOURCE_HD)
    play.play(3.0, MUSIC, station="KCZC", named_by=sl.SOURCE_HD, song=dreams)
    play.play(2.0, MUSIC, station="KCZC", named_by=sl.SOURCE_HD)
    radio.stop()
    log = log_of(folder)
    assert log.meta["source"] == sl.SOURCE_HD
    assert list(log.of(sl.TEXT)) == []
    seen = [
        (e.t, e.get("artist"), e.get("title"), e.get("album")) for e in log.of(sl.SONG)
    ]
    assert seen == [(2.0, *dreams), (5.0, "", "", "")]


def test_which_signal_named_the_station_is_noted_with_the_name(station):
    """An HD session ending hands the naming back to RDS; the notes say so,
    because a reader's word for where a name came from should be right."""
    play, radio, folder = station()
    play.play(2.0, MUSIC, station="KCZC", named_by=sl.SOURCE_HD)
    play.play(2.0, MUSIC, station="KCZC", named_by=sl.SOURCE_RDS)
    radio.stop()
    log = log_of(folder)
    assert log.meta["source"] == sl.SOURCE_HD
    (named,) = log.of(sl.STATION)
    assert (named.t, named.get("station"), named.get("source")) == (2.0, "KCZC", "rds")


def test_the_status_line_shows_a_tagged_song_as_one_line(station):
    play, radio, folder = station()
    play.play(1.0, MUSIC, song=("Beck", "Loser", ""), named_by=sl.SOURCE_HD)
    assert radio.status.radio_text == "Beck - Loser"
    play.play(1.0, MUSIC, text="Beck - Loser")
    assert radio.status.radio_text == "Beck - Loser"
    play.play(1.0, MUSIC)
    assert radio.status.radio_text == ""


def test_what_the_audio_sounded_like_is_noted_once_a_second(station):
    """The notes are what songs will be cut from later, so the readings have
    to be in them."""
    play, radio, folder = station()
    play.play(6.0, MUSIC, squelch=None)
    radio.stop()
    verdicts = list(log_of(folder).of(sl.VERDICT))
    assert 4 <= len(verdicts) <= 6
    assert all(v.get("kind") for v in verdicts)
    assert all(isinstance(v.get("db"), float) for v in verdicts)
    assert all(0.0 <= v.get("conf") <= 1.0 for v in verdicts)
    # A reading is taken at the end of its window, so none is at zero.
    assert verdicts[0].t > 0.0
    assert verdicts[-1].t <= 6.0


def test_time_in_the_notes_is_frames_into_the_file_not_the_clock(station):
    """A gain probe stalls the clock 340 ms and the file not at all."""
    play, radio, folder = station()
    play.play(2.0, MUSIC, text="")
    play.clock.now += 0.4
    play.play(2.0, MUSIC, text="Beck - Loser")
    radio.stop()
    (text,) = log_of(folder).of(sl.TEXT)
    assert text.t == pytest.approx(2.0)


def test_the_notes_say_why_a_recording_ended(station):
    play, radio, folder = station(hang_s=1.0, max_clip_s=10.0)
    play.play(4.0, SPEECH, squelch=True)
    play.play(3.0, QUIET, squelch=False)
    play.play(25.0, SPEECH, squelch=True)
    play.play(5.0, SPEECH, squelch=True, center_hz=162.55e6)
    play.clock.now += 5.0
    play.play(5.0, SPEECH, squelch=True, center_hz=162.55e6)
    radio.stop()
    reasons = [log_of(folder, i).ended.get("reason") for i in range(len(logs(folder)))]
    assert sorted(reasons) == sorted(
        [
            sl.ENDED_SQUELCH,
            sl.ENDED_CLIP_LIMIT,
            sl.ENDED_CLIP_LIMIT,
            sl.ENDED_RETUNED,
            sl.ENDED_INTERRUPTED,
            sl.ENDED_STOPPED,
        ]
    )


def test_an_interruption_is_noted_with_how_long_it_lasted(station):
    play, radio, folder = station()
    play.play(5.0, SPEECH)
    play.clock.now += 5.0
    play.play(5.0, SPEECH)
    radio.stop()
    first, second = (log_of(folder, i) for i in range(2))
    (gap,) = first.of(sl.GAP)
    assert gap.t == pytest.approx(5.0)
    assert gap.get("seconds") == pytest.approx(6.0)
    assert list(second.of(sl.GAP)) == []


def test_the_session_limit_is_noted_as_the_reason(station):
    play, radio, folder = station(max_session_s=20.0)
    play.play(40.0, SPEECH, squelch=True)
    assert log_of(folder).ended.get("reason") == sl.ENDED_SESSION_LIMIT


def test_a_recording_that_rolls_over_starts_its_notes_afresh(station):
    """The text up when the cap rolled the file is the text at the start of
    the next one, at zero, so a song across the boundary can be found."""
    play, radio, folder = station(max_clip_s=10.0)
    play.play(25.0, MUSIC, text="Beck - Loser")
    radio.stop()
    second = log_of(folder, 1)
    assert [(e.t, e.get("text")) for e in second.of(sl.TEXT)] == [(0.0, "Beck - Loser")]
    assert [(e.t, e.get("open")) for e in second.of(sl.SQUELCH)] == [(0.0, None)]


def test_raw_recordings_get_notes_too(station):
    play, radio, folder = station(file_format="wav")
    play.play(3.0, SPEECH, squelch=True)
    radio.stop()
    (log,) = logs(folder)
    (clip,) = clips_of(folder, "wav")
    assert log == clip.replace(".wav", ".rrlog")
    assert log_of(folder).meta["format"] == "wav"


def test_notes_that_cannot_be_written_do_not_stop_the_recording(station, monkeypatch):
    play, radio, folder = station()
    monkeypatch.setattr(
        sl.SessionLog, "start", lambda self, meta: setattr(self, "failed", "no") or self
    )
    play.play(5.0, SPEECH, squelch=True)
    radio.stop()
    assert len(clips(folder)) == 1
    assert logs(folder) == []
    assert "notes" in radio.status.message


# -- a trunked system ------------------------------------------------------------
#
# The Trunked screen's recorder is this one, with the follower as its squelch:
# open while a call plays, shut between calls, and handed silence rather than
# nothing then. What it adds is the talkgroup, which is what a recording of a
# trunked system is *of*.

CONTROL_HZ = 854_487_500
SYSTEM = {"wacn": 0xA1B2C, "system_id": 0x1F4, "nac": 0x293, "rfss": 1, "site": 5}


def talkgroup(number: int = 3101, radio: int | None = 1010166) -> rr.CallNote:
    return rr.CallNote(number, radio, 853_475_000, 2, 1, system=SYSTEM)


def trunked(play, seconds, source=SPEECH, *, number=3101, radio=1010166, on=True):
    """A call on `number` for `seconds`, or with `on` false the quiet after it."""
    play.play(
        seconds,
        source if on else QUIET,
        squelch=on,
        center_hz=CONTROL_HZ,
        station=f"Talkgroup {number}",
        named_by=sl.SOURCE_P25,
        call=talkgroup(number, radio) if on else None,
    )


def test_a_call_and_the_reply_to_it_are_one_recording(station):
    """The hang is the reply window: the answer belongs with the question."""
    play, radio, folder = station(hang_s=5.0)
    trunked(play, 4.0, radio=1)
    trunked(play, 3.0, on=False)
    trunked(play, 4.0, radio=2)
    radio.stop()
    assert len(clips(folder)) == 1
    log = log_of(folder)
    calls = [(e.t, e.get("talkgroup"), e.get("radio")) for e in log.of(sl.CALL)]
    assert calls == [(0.0, 3101, 1), (7.0, 3101, 2)]
    edges = [(e.t, e.get("open")) for e in log.of(sl.SQUELCH)]
    assert edges == [(0.0, True), (4.0, False), (7.0, True)]
    # The quiet between them is in the file, as long as it was.
    assert log.ended.t == pytest.approx(11.0)


def test_another_talkgroup_is_another_recording_even_inside_the_hang(station):
    play, radio, folder = station(hang_s=5.0)
    trunked(play, 4.0, number=3101)
    trunked(play, 1.0, on=False)
    trunked(play, 4.0, number=205)
    radio.stop()
    assert len(clips(folder)) == 2
    first, second = log_of(folder, 0), log_of(folder, 1)
    assert first.meta["station"] == "Talkgroup 3101"
    assert first.ended.get("reason") == sl.ENDED_TALKGROUP
    assert first.ended.t == pytest.approx(5.0)
    assert second.meta["station"] == "Talkgroup 205"
    assert [e.get("talkgroup") for e in second.of(sl.CALL)] == [205]
    assert list(second.of(sl.STATION)) == []


def test_the_same_radio_keying_up_again_is_a_call_of_its_own(station):
    """A call is noted at every transmission, not only when its fields change."""
    play, radio, folder = station(hang_s=5.0)
    trunked(play, 3.0)
    trunked(play, 2.0, on=False)
    trunked(play, 3.0)
    radio.stop()
    assert [e.t for e in log_of(folder).of(sl.CALL)] == [0.0, 5.0]


def test_a_call_is_noted_with_everything_the_control_channel_said(station):
    play, radio, folder = station(hang_s=1.0)
    trunked(play, 3.0)
    radio.stop()
    log = log_of(folder)
    (call,) = log.of(sl.CALL)
    assert dict(call.fields) == {
        "talkgroup": 3101,
        "radio": 1010166,
        "frequency_hz": 853_475_000,
        "phase": 2,
        "slot": 1,
        "emergency": False,
    }
    # The talkgroup's number means something only on the system that
    # numbered it, so the system is in the first line.
    assert log.meta["system"] == SYSTEM
    assert log.meta["source"] == sl.SOURCE_P25
    assert log.meta["center_hz"] == CONTROL_HZ
    assert clips(folder)[0].startswith("RR-854.48750MHz-")


def test_a_recording_that_is_not_trunked_says_nothing_about_a_system(station):
    play, radio, folder = station(hang_s=1.0)
    play.play(3.0, SPEECH, squelch=True)
    radio.stop()
    log = log_of(folder)
    assert "system" not in log.meta
    assert list(log.of(sl.CALL)) == []


def test_the_status_names_the_talkgroup_being_recorded(station):
    play, radio, folder = station(hang_s=2.0)
    trunked(play, 3.0)
    assert radio.status.station == "Talkgroup 3101"
    trunked(play, 4.0, on=False)
    assert not radio.status.recording
    assert radio.status.station == ""


def test_a_gate_held_open_with_nothing_to_write_still_holds_the_recording(station):
    """A trunked call's decoder gives nothing for the second and a half the
    radio waits after the voice before leaving. The reply window counts from
    when the call was let go, not from its last sound."""
    play, radio, folder = station(hang_s=2.0)
    trunked(play, 2.0)
    for _ in range(3):
        radio.feed(
            np.zeros(0, dtype=np.float32),
            squelch_open=True,
            center_hz=CONTROL_HZ,
            station="Talkgroup 3101",
            source=sl.SOURCE_P25,
            call=talkgroup(),
        )
        play.clock.now += 1.0
    trunked(play, 1.0, on=False)
    assert radio.status.recording
    trunked(play, 2.0, on=False)
    assert not radio.status.recording
    # Nothing was written for the three empty seconds, and the hang ran from
    # the last of them: two seconds of call, two of quiet.
    assert log_of(folder).ended.t == pytest.approx(4.0)
