"""Cutting and joining recordings without decoding them.

`lameenc` encodes and `mutagen` tags, and nothing in the project decodes MP3:
there is no pure-wheel decoder worth adding and a bundled `ffmpeg.exe` is
exactly what the packaging phase forbids. So a song is cut out of a recording
by copying *frames* - an MP3 is a run of them, 1152 samples each, 24 ms at
48 kHz - between two boundaries, byte for byte. No re-encode, no generation
loss, no new dependency. Joining is the same operation the other way round,
because a run of frames is all an MP3 is. WAV cuts and joins on a sample.

Three things about MP3 shape what is here, and two of them were measured
rather than read:

* **The bit reservoir reaches two frames back, not one.** A Layer III frame
  may borrow bytes from the frames before it, and on the CBR streams LAME
  writes at these rates it nearly always does - `main_data_begin` averages
  475 bytes of a possible 511 against a main-data area of 444 bytes a frame
  in stereo and 267 in mono, so the first frame of a cut reaches into the two
  before it and a decoder given neither mutes it. Waiting for a frame that
  reaches nowhere is no use either: one in eight hundred does. So a cut
  begins `LEAD_FRAMES` early, and the damage lands in 48 ms that was never
  asked for rather than in the audio that was.

* **The file's clock and the recorder's clock differ by a constant.** LAME
  holds 576 samples back and the decoder the standard describes adds 529, so
  the sample the recorder counted as `t` seconds in comes out of a decoder
  `DELAY_SAMPLES` later than that. Nothing here can measure it - that would
  take a decoder - so it is LAME's stated figure, and being wrong about it
  costs one frame.

* **`lameenc` writes no Xing or Info frame**, so what the recorder wrote is
  frames from the first byte. A file from anywhere else may carry one, and it
  is a frame of silence with a table in it, so it is dropped from the timeline
  rather than played.

A recording cut short by a crash ends mid-frame, and the partial frame is
dropped the way `sessionlog.py` drops a partial line. Anything between two
frames that is not a frame is stepped over, and a resync is only believed
where the frame after it parses too, because four bytes that happen to look
like a header are not rare.
"""

from __future__ import annotations

import mmap
import wave
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

MP3 = "mp3"
WAV = "wav"

# Two frames: see the module docstring. The number is what LAME does at the
# rates `encode.py` uses, and `tests/test_cut.py` measures it against the
# encoder rather than trusting this comment.
LEAD_FRAMES = 2
# LAME's encoder delay plus the standard decoder's. Stated, not measured.
DELAY_SAMPLES = 576 + 529

_ID3V1_BYTES = 128

# -- the MP3 frame header -----------------------------------------------------

# Indexed by MPEG-1 (True) or MPEG-2/2.5 (False), then by the four-bit field.
_BITRATES_KBPS = {
    True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0),
    False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0),
}
# Indexed by the two-bit version field: 0 is MPEG-2.5, 2 is MPEG-2, 3 is MPEG-1.
_SAMPLE_RATES = {
    0: (11025, 12000, 8000),
    2: (22050, 24000, 16000),
    3: (44100, 48000, 32000),
}


@dataclass(frozen=True)
class _Header:
    """One frame's header, as the numbers the walk needs from it."""

    size: int
    rate: int
    channels: int
    samples: int
    # Where the main data starts inside the frame: past the header, the CRC if
    # there is one, and the side information.
    main: int
    side: int
    mpeg1: bool

    @property
    def shape(self) -> tuple[int, int, int]:
        """What must not change from one frame to the next in one file."""
        return self.rate, self.channels, self.samples


@lru_cache(maxsize=64)
def _parse(word: int) -> _Header | None:
    """The four header bytes as a big-endian int, or None where they are not one.

    Cached because a CBR file has two distinct headers in it - with and
    without the padding byte - and the walk reads one per frame.
    """
    if word >> 21 != 0x7FF:
        return None
    version = (word >> 19) & 3
    layer = (word >> 17) & 3
    if version == 1 or layer != 1:  # reserved version, or not Layer III
        return None
    bitrate_index = (word >> 12) & 15
    rate_index = (word >> 10) & 3
    if bitrate_index in (0, 15) or rate_index == 3:  # free format, or reserved
        return None
    mpeg1 = version == 3
    kbps = _BITRATES_KBPS[mpeg1][bitrate_index]
    rate = _SAMPLE_RATES[version][rate_index]
    samples = 1152 if mpeg1 else 576
    padding = (word >> 9) & 1
    size = samples // 8 * kbps * 1000 // rate + padding
    channels = 1 if ((word >> 6) & 3) == 3 else 2
    crc = 0 if (word >> 16) & 1 else 2
    # Side information: MPEG-1 carries two granules a frame, MPEG-2 one.
    side = {True: (17, 32), False: (9, 17)}[mpeg1][channels - 1]
    return _Header(size, rate, channels, samples, 4 + crc + side, side, mpeg1)


def _main_data_begin(frame: bytes, header: _Header) -> int:
    """How many bytes before its own main data this frame's audio starts.

    The first field of the side information: nine bits in MPEG-1, eight in
    MPEG-2. Zero means the frame is complete in itself.
    """
    at = header.main - header.side
    word = int.from_bytes(frame[at : at + 2], "big")
    return word >> 7 if header.mpeg1 else word >> 8


def _id3v2_size(data: mmap.mmap | bytes) -> int:
    """How many bytes of ID3v2 tag the file opens with, or zero."""
    if len(data) < 10 or data[:3] != b"ID3":
        return 0
    flags = data[5]
    sizes = data[6:10]
    if any(byte & 0x80 for byte in sizes):
        return 0
    size = 10 + (sizes[0] << 21 | sizes[1] << 14 | sizes[2] << 7 | sizes[3])
    if flags & 0x10:  # a footer, the same size as the header
        size += 10
    return min(size, len(data))


# -- the timeline -------------------------------------------------------------


@dataclass(frozen=True)
class Span:
    """What a request for `[start_s, end_s)` became once the file had a say.

    `first` and `last` are frame or sample indices, `last` exclusive. For an
    MP3, `start_s` sits up to two frames and a bit before what was asked for,
    and `end_s` up to a frame after it; for a WAV, both are the request to
    the nearest sample.
    """

    first: int
    last: int
    start_s: float
    end_s: float

    @property
    def seconds(self) -> float:
        return self.end_s - self.start_s


@dataclass(frozen=True)
class Written:
    """What came out: where, how long, and which pieces went into it.

    `seconds` is the length of the file written - what a player will report -
    and not the sum of what was asked for, which for an MP3 is shorter by the
    lead on each piece.
    """

    path: Path
    format: str
    seconds: float
    bytes: int
    spans: tuple[Span, ...]


class Recording:
    """A file that can be sliced. Opened by `load`; holds no handle."""

    format: str
    path: Path
    rate: int
    channels: int

    @property
    def seconds(self) -> float:  # pragma: no cover - subclasses provide it
        raise NotImplementedError

    def span(self, start_s: float, end_s: float) -> Span:
        """Snap a request to what the format can cut, or refuse an empty one."""
        raise NotImplementedError  # pragma: no cover

    def samples_in(self, span: Span) -> int:
        """How many samples a span is once written."""
        raise NotImplementedError  # pragma: no cover

    def _key(self) -> tuple:
        """What two recordings must agree on to be written into one file."""
        return (self.format, self.rate, self.channels)

    def _refuse(self, start_s: float, end_s: float) -> ValueError:
        return ValueError(
            f"Nothing of {self.path.name} lies between {start_s:.3f} s and "
            f"{end_s:.3f} s."
        )


class Mp3Recording(Recording):
    """The frames of an MP3, walked once: where each starts and how big it is.

    Walking a four-hour session is a few hundred thousand header reads, done
    once per file and cached by nothing, because the file may have been cut
    since.
    """

    format = MP3

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        offsets: list[int] = []
        sizes: list[int] = []
        shape: tuple[int, int, int] | None = None
        skipped = 0
        with (
            open(self.path, "rb") as file,
            mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data,
        ):
            end = len(data)
            if end >= _ID3V1_BYTES and data[end - _ID3V1_BYTES : end - 125] == b"TAG":
                end -= _ID3V1_BYTES
            at = _id3v2_size(data)
            synced = False

            def frame(at: int) -> _Header | None:
                if at + 4 > end:
                    return None
                header = _parse(int.from_bytes(data[at : at + 4], "big"))
                if header is None or at + header.size > end:
                    return None
                if shape is not None and header.shape != shape:
                    return None
                return header

            while at + 4 <= end:
                header = frame(at)
                if header is not None and not synced:
                    # A resync is believed only where the next frame parses
                    # too - or where this one ends the file.
                    after = at + header.size
                    if after != end and frame(after) is None:
                        header = None
                if header is None:
                    skipped += 1
                    at += 1
                    synced = False
                    continue
                synced = True
                if shape is None:
                    shape = header.shape
                    table = data[at + header.main : at + header.main + 4]
                    if table in (b"Xing", b"Info"):
                        at += header.size
                        continue
                offsets.append(at)
                sizes.append(header.size)
                at += header.size
            skipped += end - at
        if shape is None:
            raise ValueError(f"{self.path.name} has no MP3 frames in it.")
        self.rate, self.channels, self.samples_per_frame = shape
        self.offsets = np.asarray(offsets, dtype=np.int64)
        self.sizes = np.asarray(sizes, dtype=np.int64)
        # Bytes between frames that were not frames, tags aside.
        self.skipped = skipped

    @property
    def frames(self) -> int:
        return int(self.offsets.size)

    @property
    def seconds(self) -> float:
        return self.frames * self.samples_per_frame / self.rate

    def frame_holding(self, seconds: float) -> int:
        """The frame the recorder's sample at `seconds` decodes out of."""
        sample = int(round(seconds * self.rate)) + DELAY_SAMPLES
        return sample // self.samples_per_frame

    def span(self, start_s: float, end_s: float) -> Span:
        spf = self.samples_per_frame
        first = max(0, self.frame_holding(start_s) - LEAD_FRAMES)
        last_sample = int(round(end_s * self.rate)) + DELAY_SAMPLES
        last = max(0, min(self.frames, -(-last_sample // spf)))
        if first >= self.frames or last <= first:
            raise self._refuse(start_s, end_s)
        return Span(
            first,
            last,
            max(0, first * spf - DELAY_SAMPLES) / self.rate,
            max(0, last * spf - DELAY_SAMPLES) / self.rate,
        )

    def samples_in(self, span: Span) -> int:
        return (span.last - span.first) * self.samples_per_frame

    def _runs(self, span: Span) -> list[tuple[int, int]]:
        """The byte ranges a span is, one per contiguous run of frames."""
        offsets = self.offsets[span.first : span.last]
        sizes = self.sizes[span.first : span.last]
        breaks = np.flatnonzero(offsets[1:] != offsets[:-1] + sizes[:-1]) + 1
        starts = np.concatenate(([0], breaks))
        stops = np.concatenate((breaks, [offsets.size]))
        return [
            (int(offsets[a]), int(offsets[b - 1] + sizes[b - 1]))
            for a, b in zip(starts, stops, strict=True)
        ]


class WavRecording(Recording):
    """A WAV, cut on a sample."""

    format = WAV

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        with wave.open(str(self.path), "rb") as file:
            self.channels = file.getnchannels()
            self.rate = file.getframerate()
            self.sample_width = file.getsampwidth()
            self.samples = file.getnframes()

    @property
    def seconds(self) -> float:
        return self.samples / self.rate

    def span(self, start_s: float, end_s: float) -> Span:
        first = max(0, min(self.samples, int(round(start_s * self.rate))))
        last = max(0, min(self.samples, int(round(end_s * self.rate))))
        if last <= first:
            raise self._refuse(start_s, end_s)
        return Span(first, last, first / self.rate, last / self.rate)

    def samples_in(self, span: Span) -> int:
        return span.last - span.first

    def _key(self) -> tuple:
        return (*super()._key(), self.sample_width)


def load(path: str | Path) -> Recording:
    """Open a recording by what its name says it is."""
    path = Path(path)
    suffix = path.suffix.lower().lstrip(".")
    if suffix == MP3:
        return Mp3Recording(path)
    if suffix == WAV:
        return WavRecording(path)
    raise ValueError(f"{path.name} is not a recording this app can cut.")


# What a file was measured at, by its path, size and modification time: a
# change of any of them is a different file. The Recordings screen re-reads
# its folder every time it is arrived at, and a folder of saved songs is a
# frame walk per file otherwise - about 10 ms each, which a list of a few
# hundred would turn into a pause.
_MEASURED: dict[tuple[str, int, int], float] = {}


def seconds_of(path: str | Path) -> float:
    """How long a recording is, read from the audio itself, or 0.

    For the files whose notes cannot say: a saved song or a re-cut, which
    have none, a recording made before the notes existed, and one whose
    notes stop at their first line (the airband sessions of 2026-09-18 did,
    and were listed as empty over three minutes of audio). Never raises: a
    file that cannot be read is zero seconds long, and the screen says so.
    """
    path = Path(path)
    try:
        stat = path.stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        found = _MEASURED.get(key)
        if found is None:
            found = _MEASURED[key] = max(0.0, float(load(path).seconds))
        return found
    except (OSError, ValueError, EOFError, wave.Error):
        return 0.0


# -- writing ------------------------------------------------------------------

Piece = tuple[Recording, float, float]


def write(target: str | Path, pieces: Iterable[Piece]) -> Written:
    """Write the pieces, in order, into one file of the same format.

    Every piece must come from a recording of the same format, rate and
    channel count, and the target must be named for that format - a `.wav`
    name over a run of MP3 frames is a file nothing will play.
    """
    target = Path(target)
    pieces = list(pieces)
    if not pieces:
        raise ValueError("There is nothing to write.")
    keys = {recording._key() for recording, _, _ in pieces}
    if len(keys) != 1:
        raise ValueError("The pieces are not all the same kind of recording.")
    first = pieces[0][0]
    if target.suffix.lower().lstrip(".") != first.format:
        raise ValueError(f"{target.name} is not a {first.format.upper()} name.")
    spans = [recording.span(start, end) for recording, start, end in pieces]
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(first, Mp3Recording):
        written = _write_mp3(target, pieces, spans)
    else:
        written = _write_wav(target, pieces, spans)
    samples = sum(
        rec.samples_in(span) for (rec, _, _), span in zip(pieces, spans, strict=True)
    )
    return Written(target, first.format, samples / first.rate, written, tuple(spans))


def _write_mp3(target: Path, pieces: Sequence[Piece], spans: Sequence[Span]) -> int:
    written = 0
    with open(target, "wb") as out:
        for (recording, _, _), span in zip(pieces, spans, strict=True):
            assert isinstance(recording, Mp3Recording)
            with (
                open(recording.path, "rb") as file,
                mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data,
            ):
                for start, stop in recording._runs(span):
                    written += out.write(data[start:stop])
    return written


def _write_wav(target: Path, pieces: Sequence[Piece], spans: Sequence[Span]) -> int:
    first = pieces[0][0]
    assert isinstance(first, WavRecording)
    frame_bytes = first.channels * first.sample_width
    written = 0
    with wave.open(str(target), "wb") as out:
        out.setnchannels(first.channels)
        out.setsampwidth(first.sample_width)
        out.setframerate(first.rate)
        for (recording, _, _), span in zip(pieces, spans, strict=True):
            with wave.open(str(recording.path), "rb") as file:
                file.setpos(span.first)
                left = span.last - span.first
                # A second at a time, so an hour is never in memory at once.
                while left > 0:
                    chunk = file.readframes(min(left, recording.rate))
                    if not chunk:
                        break
                    out.writeframes(chunk)
                    written += len(chunk)
                    left -= len(chunk) // frame_bytes
    return written


def cut(source: str | Path, target: str | Path, start_s: float, end_s: float) -> Written:
    """One stretch of one recording into a file of its own."""
    return write(target, [(load(source), start_s, end_s)])


def join(sources: Iterable[str | Path], target: str | Path) -> Written:
    """Whole recordings, one after another, into one file."""
    recordings = [load(source) for source in sources]
    return write(target, [(rec, 0.0, rec.seconds) for rec in recordings])


__all__ = [
    "DELAY_SAMPLES",
    "LEAD_FRAMES",
    "MP3",
    "WAV",
    "Mp3Recording",
    "Recording",
    "Span",
    "WavRecording",
    "Written",
    "cut",
    "join",
    "load",
    "write",
]
