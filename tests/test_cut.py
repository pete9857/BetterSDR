"""The cutter: frames copied byte for byte, and samples copied exactly.

The MP3 half is checked against arithmetic rather than against the module's
own index: a CBR file at 48 kHz has a frame every 480 bytes in stereo and
every 288 in mono, with no padding, so where a frame starts is a
multiplication, and a cut is right when its bytes are the source's bytes
between two such numbers. `mutagen` then reads what came out, because it is a
second opinion that owes nothing to this code.
"""

from __future__ import annotations

import math
import wave

import numpy as np
import pytest

from bettersdr.audio import cut, encode
from tests import synth_audio

RATE = 48_000
SPF = 1152  # samples per MPEG-1 Layer III frame

pytestmark = pytest.mark.skipif(
    not encode.available(), reason="the MP3 encoder is not installed"
)


def frame_bytes(channels: int) -> int:
    return 144 * encode.bitrate_for(channels) * 1000 // RATE


def encode_mp3(path, seconds: float = 5.0, channels: int = 1):
    """What the recorder writes, for a known stretch of music."""
    audio = synth_audio.music(seconds, RATE, seed=3)
    if channels == 2:
        audio = np.stack([audio, audio * 0.5], axis=1)
    with encode.Mp3Recorder(path, RATE, channels=channels) as recorder:
        for at in range(0, len(audio), 4800):
            recorder.write(audio[at : at + 4800])
    return path.read_bytes()


def write_wav(path, samples: np.ndarray, channels: int = 1):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(samples.astype("<i2").tobytes())


def read_wav(path) -> np.ndarray:
    with wave.open(str(path), "rb") as file:
        raw = np.frombuffer(file.readframes(file.getnframes()), dtype="<i2")
        return raw.reshape(-1, file.getnchannels())


def frame_holding(seconds: float) -> int:
    return (round(seconds * RATE) + cut.DELAY_SAMPLES) // SPF


def frame_after(seconds: float) -> int:
    return math.ceil((round(seconds * RATE) + cut.DELAY_SAMPLES) / SPF)


# -- the index ----------------------------------------------------------------


@pytest.mark.parametrize("channels", [1, 2])
def test_the_frames_are_where_arithmetic_says_they_are(tmp_path, channels):
    data = encode_mp3(tmp_path / "a.mp3", channels=channels)
    rec = cut.Mp3Recording(tmp_path / "a.mp3")
    size = frame_bytes(channels)
    assert len(data) % size == 0
    assert rec.frames == len(data) // size
    assert list(rec.offsets) == [k * size for k in range(rec.frames)]
    assert set(rec.sizes) == {size}
    assert (rec.rate, rec.channels, rec.samples_per_frame) == (RATE, channels, SPF)
    assert rec.skipped == 0
    # Five seconds in, plus what the encoder holds back and pads.
    assert rec.seconds == pytest.approx(5.0, abs=0.06)


def test_the_encoder_writes_no_information_frame(tmp_path):
    """What the docstring claims of `lameenc`, checked rather than assumed."""
    data = encode_mp3(tmp_path / "a.mp3")
    assert b"Xing" not in data[:1024] and b"Info" not in data[:1024]


def test_a_recording_cut_short_loses_only_its_partial_frame(tmp_path):
    data = encode_mp3(tmp_path / "a.mp3")
    size = frame_bytes(1)
    (tmp_path / "b.mp3").write_bytes(data[: 10 * size + 100])
    rec = cut.Mp3Recording(tmp_path / "b.mp3")
    assert rec.frames == 10
    assert rec.skipped == 100


def test_bytes_that_are_not_frames_are_stepped_over(tmp_path):
    data = encode_mp3(tmp_path / "a.mp3")
    size = frame_bytes(1)
    # A hundred bytes of the wrong thing, including one that looks like a sync.
    junk = b"\xff\xfb" + b"\x00" * 98
    (tmp_path / "b.mp3").write_bytes(data[: 7 * size] + junk + data[7 * size :])
    rec = cut.Mp3Recording(tmp_path / "b.mp3")
    assert rec.frames == len(data) // size
    assert rec.skipped == len(junk)
    # ...and a cut across the join copies the frames and none of the junk.
    written = cut.cut(tmp_path / "b.mp3", tmp_path / "c.mp3", 0.0, 0.5)
    frames = written.spans[0]
    expected = data[frames.first * size : frames.last * size]
    assert (tmp_path / "c.mp3").read_bytes() == expected


def test_tags_either_end_are_not_frames(tmp_path):
    data = encode_mp3(tmp_path / "a.mp3")
    assert encode.write_tags(tmp_path / "a.mp3", encode.Tags(title="Loser"))
    tagged = (tmp_path / "a.mp3").read_bytes()
    assert tagged[:3] == b"ID3" and len(tagged) > len(data)
    (tmp_path / "b.mp3").write_bytes(tagged + b"TAG" + b"\x00" * 125)
    rec = cut.Mp3Recording(tmp_path / "b.mp3")
    assert rec.frames == len(data) // frame_bytes(1)
    assert rec.skipped == 0
    # Cutting the tagged file gives exactly what cutting the bare one does.
    (tmp_path / "bare.mp3").write_bytes(data)
    cut.cut(tmp_path / "b.mp3", tmp_path / "from_tagged.mp3", 1.0, 2.0)
    cut.cut(tmp_path / "bare.mp3", tmp_path / "from_bare.mp3", 1.0, 2.0)
    assert (tmp_path / "from_tagged.mp3").read_bytes() == (
        tmp_path / "from_bare.mp3"
    ).read_bytes()


def test_an_information_frame_from_another_encoder_is_dropped(tmp_path):
    """A file from elsewhere opens with a frame of silence carrying a table."""
    data = encode_mp3(tmp_path / "a.mp3")
    size = frame_bytes(1)
    header = cut._parse(int.from_bytes(data[:4], "big"))
    assert header is not None
    info = bytearray(data[:size])
    info[4:] = b"\x00" * (size - 4)
    info[header.main : header.main + 4] = b"Info"
    (tmp_path / "b.mp3").write_bytes(bytes(info) + data)
    rec = cut.Mp3Recording(tmp_path / "b.mp3")
    assert rec.frames == len(data) // size
    assert rec.offsets[0] == size


def test_a_file_with_no_frames_in_it_is_refused(tmp_path):
    (tmp_path / "a.mp3").write_bytes(b"\x00" * 5000)
    with pytest.raises(ValueError, match="no MP3 frames"):
        cut.Mp3Recording(tmp_path / "a.mp3")


# -- cutting ------------------------------------------------------------------


@pytest.mark.parametrize("channels", [1, 2])
def test_a_cut_is_the_source_bytes_between_two_frames(tmp_path, channels):
    data = encode_mp3(tmp_path / "a.mp3", channels=channels)
    size = frame_bytes(channels)
    written = cut.cut(tmp_path / "a.mp3", tmp_path / "b.mp3", 1.0, 3.0)
    first = frame_holding(1.0) - cut.LEAD_FRAMES
    last = frame_after(3.0)
    assert (tmp_path / "b.mp3").read_bytes() == data[first * size : last * size]
    assert written.spans == (
        cut.Span(
            first,
            last,
            (first * SPF - cut.DELAY_SAMPLES) / RATE,
            (last * SPF - cut.DELAY_SAMPLES) / RATE,
        ),
    )
    assert written.bytes == (last - first) * size
    assert written.seconds == pytest.approx((last - first) * SPF / RATE)


def test_a_cut_starts_two_frames_early_and_ends_a_frame_late(tmp_path):
    encode_mp3(tmp_path / "a.mp3")
    span = cut.load(tmp_path / "a.mp3").span(1.0, 3.0)
    assert 1.0 - 3 * SPF / RATE < span.start_s < 1.0 - 2 * SPF / RATE
    assert 3.0 <= span.end_s < 3.0 + SPF / RATE


def test_two_frames_of_lead_hold_everything_the_first_kept_frame_reaches_for(
    tmp_path,
):
    """`LEAD_FRAMES` measured against the encoder, not stated.

    Every frame's `main_data_begin` must fit inside the main-data area of the
    `LEAD_FRAMES` frames before it - and there must be frames that need both,
    or the second one is a frame of somebody else's audio for nothing.
    """
    for channels in (1, 2):
        data = encode_mp3(tmp_path / f"{channels}.mp3", 20.0, channels)
        size = frame_bytes(channels)
        header = cut._parse(int.from_bytes(data[:4], "big"))
        assert header is not None
        area = size - header.main
        begins = [
            cut._main_data_begin(data[at : at + size], header)
            for at in range(0, len(data), size)
        ]
        assert max(begins) <= cut.LEAD_FRAMES * area
        assert max(begins) > (cut.LEAD_FRAMES - 1) * area


def test_the_start_of_the_file_has_nothing_before_it(tmp_path):
    encode_mp3(tmp_path / "a.mp3")
    span = cut.load(tmp_path / "a.mp3").span(0.0, 1.0)
    assert span.first == 0 and span.start_s == 0.0


def test_a_request_past_the_end_is_given_what_there_is(tmp_path):
    encode_mp3(tmp_path / "a.mp3")
    rec = cut.load(tmp_path / "a.mp3")
    span = rec.span(4.0, 60.0)
    assert span.last == rec.frames
    # ...to the file's last frame, given in the recorder's time.
    assert span.end_s == pytest.approx(rec.seconds - cut.DELAY_SAMPLES / RATE)


def test_a_request_with_nothing_in_it_is_refused(tmp_path):
    encode_mp3(tmp_path / "a.mp3")
    rec = cut.load(tmp_path / "a.mp3")
    with pytest.raises(ValueError, match="Nothing of"):
        rec.span(3.0, 2.0)
    with pytest.raises(ValueError, match="Nothing of"):
        rec.span(60.0, 70.0)


def test_what_comes_out_reads_as_an_mp3_to_somebody_else(tmp_path):
    from mutagen.mp3 import MP3

    encode_mp3(tmp_path / "a.mp3", channels=2)
    written = cut.cut(tmp_path / "a.mp3", tmp_path / "b.mp3", 1.0, 3.0)
    info = MP3(str(tmp_path / "b.mp3")).info
    assert info.sample_rate == RATE and info.channels == 2
    assert info.bitrate == encode.STEREO_BITRATE_KBPS * 1000
    assert info.length == pytest.approx(written.seconds, abs=0.03)


def test_several_pieces_of_one_recording_become_one_file(tmp_path):
    """The compacted output of the silence remover is this."""
    data = encode_mp3(tmp_path / "a.mp3")
    size = frame_bytes(1)
    rec = cut.load(tmp_path / "a.mp3")
    written = cut.write(tmp_path / "b.mp3", [(rec, 0.5, 1.0), (rec, 3.0, 4.0)])
    expected = b"".join(data[s.first * size : s.last * size] for s in written.spans)
    assert (tmp_path / "b.mp3").read_bytes() == expected
    assert len(written.spans) == 2


def test_joining_is_the_frames_of_each_file_one_after_another(tmp_path):
    a = encode_mp3(tmp_path / "a.mp3", 2.0)
    b = encode_mp3(tmp_path / "b.mp3", 3.0)
    assert encode.write_tags(tmp_path / "b.mp3", encode.Tags(title="tagged"))
    written = cut.join([tmp_path / "a.mp3", tmp_path / "b.mp3"], tmp_path / "ab.mp3")
    assert (tmp_path / "ab.mp3").read_bytes() == a + b
    joined = cut.load(tmp_path / "ab.mp3")
    assert joined.frames == (len(a) + len(b)) // frame_bytes(1)
    assert written.seconds == pytest.approx(joined.seconds)


# -- refusals -----------------------------------------------------------------


def test_pieces_of_different_kinds_are_not_written_into_one_file(tmp_path):
    encode_mp3(tmp_path / "mono.mp3", 1.0, 1)
    encode_mp3(tmp_path / "stereo.mp3", 1.0, 2)
    write_wav(tmp_path / "a.wav", np.zeros(RATE))
    with pytest.raises(ValueError, match="not all the same"):
        cut.join([tmp_path / "mono.mp3", tmp_path / "stereo.mp3"], tmp_path / "x.mp3")
    with pytest.raises(ValueError, match="not all the same"):
        cut.join([tmp_path / "mono.mp3", tmp_path / "a.wav"], tmp_path / "x.mp3")


def test_the_target_must_be_named_for_what_goes_in_it(tmp_path):
    encode_mp3(tmp_path / "a.mp3", 1.0)
    with pytest.raises(ValueError, match="not a MP3 name"):
        cut.cut(tmp_path / "a.mp3", tmp_path / "b.wav", 0.0, 1.0)


def test_only_recordings_the_app_writes_are_cut(tmp_path):
    (tmp_path / "a.flac").write_bytes(b"fLaC")
    with pytest.raises(ValueError, match="not a recording"):
        cut.load(tmp_path / "a.flac")
    with pytest.raises(ValueError, match="nothing to write"):
        cut.write(tmp_path / "b.mp3", [])


# -- WAV ----------------------------------------------------------------------


def test_a_wav_is_cut_on_the_sample(tmp_path):
    ramp = np.arange(2 * RATE) % 20_000 - 10_000
    write_wav(tmp_path / "a.wav", ramp)
    written = cut.cut(tmp_path / "a.wav", tmp_path / "b.wav", 0.5, 1.25)
    first, last = round(0.5 * RATE), round(1.25 * RATE)
    assert written.spans == (cut.Span(first, last, 0.5, 1.25),)
    assert np.array_equal(read_wav(tmp_path / "b.wav")[:, 0], ramp[first:last])
    assert written.seconds == pytest.approx(0.75)


def test_a_stereo_wav_stays_stereo_and_a_long_one_is_written_in_pieces(tmp_path):
    left = np.arange(3 * RATE) % 1000
    stereo = np.stack([left, -left], axis=1)
    write_wav(tmp_path / "a.wav", stereo, channels=2)
    cut.cut(tmp_path / "a.wav", tmp_path / "b.wav", 0.25, 2.75)
    out = read_wav(tmp_path / "b.wav")
    assert out.shape == (round(2.5 * RATE), 2)
    assert np.array_equal(out, stereo[round(0.25 * RATE) : round(2.75 * RATE)])


def test_wavs_join_sample_for_sample(tmp_path):
    a = np.arange(RATE) % 100
    b = np.arange(RATE // 2) % 100 + 500
    write_wav(tmp_path / "a.wav", a)
    write_wav(tmp_path / "b.wav", b)
    written = cut.join([tmp_path / "a.wav", tmp_path / "b.wav"], tmp_path / "ab.wav")
    assert np.array_equal(read_wav(tmp_path / "ab.wav")[:, 0], np.concatenate([a, b]))
    assert written.seconds == pytest.approx(1.5)
    with wave.open(str(tmp_path / "ab.wav"), "rb") as file:
        assert (file.getframerate(), file.getsampwidth()) == (RATE, 2)
