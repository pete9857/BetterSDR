"""The companion file: what was going on while a recording was being made.

`RR-98.500MHz-0915143012-0915151012.rrlog` beside the audio, same stem, one
JSON object a line. It is what makes a recording worth keeping: the audio says
what came out of the speaker, and this says what the station was calling it,
what it sounded like, and when the squelch opened and shut - which is
everything an extractor needs to cut songs or dead air out of the file
afterwards without listening to any of it.

Three things about the shape are decisions rather than habits:

* **Every line is flushed as it is written.** That is the same property that
  makes the MP3 naming work: a session cut short by a crash leaves a log that
  is merely shorter than intended. A log that had to be closed properly to be
  readable would be the one thing in the feature that could not survive one.

* **Times are seconds into the audio file, counted in frames.** Never the wall
  clock. `audio/output.py` resamples by up to 0.5% to track the sound card, so
  across an hour the wall clock and the file disagree by seconds, and the
  extractor seeks into the *file*. `t` is the number of frames the recorder
  had written when the thing happened, divided by the rate.

* **It is read forgivingly.** The format was designed against one station and
  one version of the app. A line that does not parse is skipped, a field that
  is missing reads as absent, and an event kind nobody has heard of is kept
  rather than refused - so a log written by a later version, or the last line
  of one cut off mid-write, still yields everything that can be read.

Nothing here knows about a recorder or a station; it writes what it is
handed. `audio/repro.py` decides what goes in.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import numpy as np

EXTENSION = "rrlog"
# The format, not the app. Bumped only when a reader of the old shape would
# misread the new one - not when a field is added, which the reader tolerates.
FORMAT_VERSION = 1

# -- the events ---------------------------------------------------------------

META = "meta"
# The settled RadioText changed - to a new message, or to nothing at all.
# The empty one is logged on purpose: a song is bounded by the last moment its
# title was still up, and that is the instant the text went away, not the
# instant the next message finished arriving.
TEXT = "text"
# The station named what it is playing in *labelled* fields - `artist`,
# `title` and `album` - rather than in a line of text somebody has to parse.
# HD Radio's Program Service Data is where these come from. The blank one is
# logged for the same reason the blank text is; and the two fields arrive on
# separate lines from the decoder, so a title can be written beside the
# previous song's artist for a fraction of a second before its own arrives.
# A reader must expect that rather than treat every line as a new song.
SONG = "song"
# The station named itself, or its PI code or programme type changed.
# `source` says which signal is doing the naming - `rds` for the analog
# subcarrier, `hd` for the digital sidebands - because the two never speak at
# once and a reader's word for where a name came from should be the right one.
STATION = "station"
SOURCE_RDS = "rds"
SOURCE_HD = "hd"
# A trunked system's control channel, which names no station: what it names
# is the talkgroup each call is on, and that is what `station` carries in a
# recording made on the Trunked screen.
SOURCE_P25 = "p25"
# A DMR channel played on the listening screen. It names no station either:
# what it names is the talkgroup, the radio and the colour code of each
# transmission, in `call` lines.
SOURCE_DMR = "dmr"
# A trunked call began: which talkgroup, from which radio, on which frequency,
# as the control channel announced it. Written at the start of every
# transmission, just after the squelch line that opens it, because a reply on
# the same talkgroup is usually somebody else talking.
CALL = "call"
# What the audio sounded like over the window ending at `t`.
VERDICT = "v"
# The squelch opened or shut, at the block it happened in. `open` is None
# where no squelch is set at all, which is the normal state on a broadcast
# band and something an extractor wants to know rather than have hidden
# behind a gate that reads as permanently open.
SQUELCH = "sq"
# The audio stopped arriving: something else had the radio. `seconds` is how
# long for. Written into the log of the recording it ended.
GAP = "gap"
END = "end"

# Why a recording ended. Strings rather than an enum because they are written
# to a file that a later version reads.
ENDED_SQUELCH = "squelch"
ENDED_CLIP_LIMIT = "clip limit"
ENDED_SESSION_LIMIT = "session limit"
ENDED_STOPPED = "stopped"
ENDED_RETUNED = "retuned"
ENDED_INTERRUPTED = "interrupted"
ENDED_RECORDER = "recorder"
# A call on another talkgroup began, and a trunked recording is one
# talkgroup's conversation.
ENDED_TALKGROUP = "talkgroup"


def app_version() -> str:
    """What version of the app wrote this, for a reader that has to care."""
    try:
        return version("bettersdr")
    except PackageNotFoundError:
        return ""


@dataclass(frozen=True)
class Event:
    """One line of the log, whatever kind it is."""

    kind: str
    t: float
    fields: Mapping[str, Any] = field(default_factory=dict)

    def get(self, name: str, default: Any = None) -> Any:
        return self.fields.get(name, default)


def _plain(value: Any) -> Any:
    """What json.dumps cannot write on its own, as the plain value it stands for.

    The events are built from what the DSP measured, and a numpy scalar looks
    exactly like the Python one right up to json.dumps refusing it. The first
    time that happened it was the squelch gate, on the first line after the
    header, and every recording on a squelched channel lost its notes.
    """
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


class SessionLog:
    """The writer. One per recording; opened with the audio, closed with it.

    A fault writing the log - the disk filling, the folder going away - marks
    the log failed and is otherwise swallowed. The recording it belongs to is
    the thing that matters, and a log that could stop a recording would be a
    worse trade than a recording with no log.
    """

    def __init__(self, path: str | Path, rate: int) -> None:
        self.path = Path(path)
        self.rate = int(rate)
        self.failed: str | None = None
        self._file = None
        self.lines = 0

    @property
    def active(self) -> bool:
        return self._file is not None

    def start(self, meta: Mapping[str, Any]) -> SessionLog:
        """Open the file and write its first line."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = open(self.path, "w", encoding="utf-8")  # noqa: SIM115
        except OSError as exc:
            self.failed = str(exc)
            self._file = None
            return self
        self.write(META, 0, version=FORMAT_VERSION, app=app_version(), **meta)
        return self

    def write(self, event: str, frames: int, /, **fields: Any) -> None:
        """One event, at the moment the recorder had written `frames`.

        Positional-only, so a field can be called anything - a verdict's
        `kind`, say - without colliding with the event's own name.
        """
        if self._file is None:
            return
        line = {"e": event, "t": round(int(frames) / self.rate, 3), **fields}
        try:
            self._file.write(
                json.dumps(line, ensure_ascii=False, default=_plain) + "\n"
            )
            self._file.flush()
            self.lines += 1
        except (OSError, ValueError, TypeError) as exc:
            self.failed = str(exc)
            self._discard()

    def end(self, frames: int, reason: str, **fields: Any) -> None:
        """The last line, and the file closed. Safe when already closed."""
        self.write(END, frames, reason=reason, **fields)
        self._discard()

    def rename(self, target: Path) -> None:
        """Give the file its final name, after the audio has been given its.

        Closes first, because Windows will not rename an open file. A rename
        that fails leaves the log under its recording-time name, which is
        still beside its audio and still readable - the same choice
        `audio/repro.py` makes for the audio itself.
        """
        self._discard()
        try:
            self.path.replace(target)
        except OSError as exc:
            self.failed = str(exc)
            return
        self.path = target

    def delete(self) -> None:
        """Throw the log away, when the recording it belongs to was."""
        self._discard()
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            self.failed = str(exc)

    def _discard(self) -> None:
        file, self._file = self._file, None
        if file is not None:
            with contextlib.suppress(OSError):
                file.close()


# -- reading ----------------------------------------------------------------


@dataclass(frozen=True)
class Log:
    """A whole log, read. `meta` is the first line's fields; `events` the rest."""

    path: Path
    meta: Mapping[str, Any]
    events: tuple[Event, ...]
    # Lines that could not be read, counted rather than raised: a log cut off
    # mid-line by a crash has exactly one of these, and it is the last.
    skipped: int = 0

    def of(self, kind: str) -> Iterator[Event]:
        return (event for event in self.events if event.kind == kind)

    @property
    def ended(self) -> Event | None:
        """The `end` line, or None for a log a crash left open."""
        return next((event for event in reversed(self.events) if event.kind == END), None)

    @property
    def seconds(self) -> float:
        """How far into the audio the log reaches."""
        return max((event.t for event in self.events), default=0.0)


def parse(lines: Iterable[str]) -> tuple[Mapping[str, Any], list[Event], int]:
    """Read lines into a meta mapping and a list of events, skipping what fails."""
    meta: dict[str, Any] = {}
    events: list[Event] = []
    skipped = 0
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            line = json.loads(raw)
        except ValueError:
            skipped += 1
            continue
        if not isinstance(line, dict) or not isinstance(line.get("e"), str):
            skipped += 1
            continue
        kind = line.pop("e")
        try:
            t = float(line.pop("t", 0.0))
        except (TypeError, ValueError):
            skipped += 1
            continue
        if kind == META and not meta:
            meta = line
            continue
        events.append(Event(kind, t, line))
    return meta, events, skipped


def read(path: str | Path) -> Log:
    """Read a log off the disk. Raises OSError only when the file cannot be opened."""
    path = Path(path)
    with open(path, encoding="utf-8", errors="replace") as file:
        meta, events, skipped = parse(file)
    return Log(path, meta, tuple(events), skipped)


def log_path(audio_path: str | Path) -> Path:
    """Where the log for a recording lives: beside it, same stem."""
    return Path(audio_path).with_suffix(f".{EXTENSION}")


__all__ = [
    "END",
    "ENDED_CLIP_LIMIT",
    "ENDED_INTERRUPTED",
    "ENDED_RECORDER",
    "ENDED_RETUNED",
    "ENDED_SESSION_LIMIT",
    "ENDED_SQUELCH",
    "ENDED_STOPPED",
    "EXTENSION",
    "FORMAT_VERSION",
    "GAP",
    "META",
    "SQUELCH",
    "STATION",
    "TEXT",
    "VERDICT",
    "Event",
    "Log",
    "SessionLog",
    "log_path",
    "parse",
    "read",
]
