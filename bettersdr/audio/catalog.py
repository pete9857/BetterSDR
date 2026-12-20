"""Everything the Recordings screen lists, and what it takes to play each.

Three kinds of file live under the recordings folder. **Recordings** are
what the recorder wrote, with their notes beside them, and `extract.listing`
reads them. **Saved songs** are what the Songs tab cut out of them, in
`Songs/`, and **re-cuts** what Remove silence wrote, in `Re-Cut audio/`.
The first are what can be worked on; all three can be listened to, which is
the one thing a person does with every one of them, whatever band it came
from.

**Played, whatever it is.** A listening screen that only played music
stations was the fault this was written for (2026-12-19): the player lived
inside the Songs tab, so a marine or airband recording - the very kind the
silence remover is for - could not be heard on the screen that offered to
cut it. So every item here carries its audio and the length of each file,
and only something that is not sound at all is refused: a raw IQ capture,
a recording whose audio has gone, one still being written.

The lengths come from the notes where they say, and from the audio where
they do not (`cut.seconds_of`): a saved song and a re-cut have no notes,
and a recording from before the notes carried readings has notes that stop
at their first line.

No Qt. What the screen says about an item is `ui/widgets/recordingcard.py`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import cut, extract
from .encode import read_tags
from .library import INDEX_NAME

RECORDING = "recording"
SONG = "song"
RECUT = "recut"
KINDS = (RECORDING, SONG, RECUT)

# Why an item cannot be played, where it cannot.
NOT_SOUND = "A raw IQ capture is the radio's samples, not sound, so it cannot be played."
NO_AUDIO = "The audio for this recording is missing, so there is nothing to play."
STILL_RUNNING = "This recording is still being written. It can be played once it stops."
SILENT = "This file holds no audio."

# A saved song's comment says where it came from: "Recorded from 90.300 MHz
# by BetterSDR, named from HD Radio."
_FROM_MHZ = re.compile(r"from (\d+(?:\.\d+)?) MHz")
# "Dreams (2)" is the second copy of "Dreams"; the number is the library's.
_COPY = re.compile(r"\s*\((\d+)\)$")


@dataclass(frozen=True)
class Item:
    """One line of the list: a file, or a session of several, that can be
    listened to and perhaps worked on."""

    kind: str
    # The audio, in the order it plays, and how long each file is. A
    # session the recorder split at its time cap is several files and one
    # item, played straight through.
    files: tuple[Path, ...]
    lengths: tuple[float, ...]
    center_hz: float = 0.0
    started: datetime | None = None
    station: str = ""
    artist: str = ""
    title: str = ""
    # A recording's line from `extract.listing`: its session, its counts,
    # and why it cannot be worked on, if it cannot.
    row: extract.Row | None = None
    # The notes beside it, which go wherever the audio goes.
    notes: tuple[Path, ...] = ()
    # Why it cannot be played, or nothing.
    unplayable: str = ""
    running: bool = False
    # Everything a session's readings say, for the strip under the player.
    verdicts: extract.Verdicts | None = field(default=None, compare=False)

    @property
    def seconds(self) -> float:
        return float(sum(self.lengths))

    @property
    def offsets(self) -> tuple[float, ...]:
        """Where each file begins, in seconds from the start of the item."""
        out, total = [], 0.0
        for length in self.lengths:
            out.append(total)
            total += length
        return tuple(out)

    @property
    def playable(self) -> bool:
        return not self.unplayable and bool(self.files)

    @property
    def session(self) -> extract.Session | None:
        """The session behind a recording that can be worked on."""
        if self.row is None or not self.row.usable:
            return None
        return self.row.session

    @property
    def workable(self) -> bool:
        """Whether the Songs and Remove silence tabs can do anything with it."""
        return self.session is not None

    @property
    def problem(self) -> str:
        """Why a recording cannot be worked on, in the listing's words."""
        return self.row.problem if self.row is not None else ""

    @property
    def key(self) -> tuple[str, ...]:
        """What an item is known by across a re-read of the folder."""
        return (self.kind, *(str(path) for path in self.files or self.notes))

    @property
    def paths(self) -> tuple[Path, ...]:
        """Every file that is this item: what Delete takes away."""
        return (*self.files, *self.notes)

    @property
    def name(self) -> str:
        """The first file's name, which is how it is found in the folder."""
        first = (self.files or self.notes or (Path(""),))[0]
        return first.name


@dataclass(frozen=True)
class Catalog:
    recordings: tuple[Item, ...] = ()
    songs: tuple[Item, ...] = ()
    recuts: tuple[Item, ...] = ()

    def of(self, kind: str) -> tuple[Item, ...]:
        return {RECORDING: self.recordings, SONG: self.songs, RECUT: self.recuts}[kind]

    @property
    def empty(self) -> bool:
        return not (self.recordings or self.songs or self.recuts)


# -- recordings ---------------------------------------------------------------


def from_row(row: extract.Row) -> Item:
    """A recording's listing line as something that can be played."""
    session = row.session
    if session is not None:
        files = tuple(clip.audio for clip in session.clips if clip.audio is not None)
        lengths = tuple(
            clip.seconds for clip in session.clips if clip.audio is not None
        )
        notes = tuple(clip.path for clip in session.clips)
        verdicts = extract.Verdicts(session.events)
    else:
        files = row.paths
        lengths = (row.seconds,)
        notes = ()
        verdicts = None
    running = row.problem == extract.RUNNING
    if row.problem == extract.RAW_IQ:
        unplayable = NOT_SOUND
    elif row.problem == extract.MISSING or not files:
        unplayable = NO_AUDIO
    elif running:
        unplayable = STILL_RUNNING
    elif sum(lengths) <= 0:
        unplayable = SILENT
    else:
        unplayable = ""
    return Item(
        RECORDING,
        files,
        lengths,
        center_hz=row.center_hz,
        started=row.started,
        station=row.station,
        row=row,
        notes=notes,
        unplayable=unplayable,
        running=running,
        verdicts=verdicts,
    )


# -- what was made from them ---------------------------------------------------


def _audio_in(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        path
        for suffix in (cut.MP3, cut.WAV)
        for path in folder.glob(f"*.{suffix}")
        if not path.name.startswith(".")
    )


def _index(folder: Path) -> dict[str, dict]:
    """The song library's own record of each file, by file name.

    Read forgivingly: a missing or damaged index is no index, and the tags
    and the name say the rest.
    """
    try:
        stored = json.loads((folder / INDEX_NAME).read_text(encoding="utf-8"))
        songs = stored.get("songs", {})
    except (OSError, ValueError, AttributeError):
        return {}
    by_file: dict[str, dict] = {}
    if not isinstance(songs, dict):
        return by_file
    for entry in songs.values():
        if not isinstance(entry, dict):
            continue
        for name in entry.get("files", ()) or ():
            by_file[str(name)] = entry
    return by_file


def _when(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text.strip())
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo is not None else moment.astimezone()


def _modified(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    except OSError:
        return None


def song_from(path: Path, index: dict[str, dict] | None = None) -> Item:
    """A saved song: who and what from its tags, then the library's index,
    then its name, which the library wrote as `Artist - Title`."""
    tags = read_tags(path) if path.suffix.lower() == f".{cut.MP3}" else None
    entry = (index or {}).get(path.name, {})
    stem = _COPY.sub("", path.stem)
    named_artist, _, named_title = stem.partition(" - ")
    artist = (tags.artist if tags else "") or str(entry.get("artist", "")) or (
        named_artist.strip() if named_title else ""
    )
    title = (tags.title if tags else "") or str(entry.get("title", "")) or (
        named_title.strip() or stem
    )
    started = _when(tags.date if tags else "") or _when(str(entry.get("last", "")))
    found = _FROM_MHZ.search(tags.comment if tags else "")
    center_hz = float(found.group(1)) * 1e6 if found else 0.0
    seconds = cut.seconds_of(path)
    return Item(
        SONG,
        (path,),
        (seconds,),
        center_hz=center_hz,
        started=started or _modified(path),
        artist=artist,
        title=title,
        unplayable="" if seconds > 0 else SILENT,
    )


def recut_from(path: Path) -> Item:
    """A file Remove silence wrote: named as the recorder names a clip."""
    center_hz, started = extract.name_facts(path)
    seconds = cut.seconds_of(path)
    return Item(
        RECUT,
        (path,),
        (seconds,),
        center_hz=center_hz,
        started=started or _modified(path),
        unplayable="" if seconds > 0 else SILENT,
    )


def read(folder: str | Path) -> Catalog:
    """Everything under the recordings folder, read off the notes, the
    tags and the names - never by decoding audio. Raises `OSError` only
    where the folder itself cannot be read."""
    folder = Path(folder)
    recordings = tuple(from_row(row) for row in extract.listing(folder))
    songs_folder = folder / extract.SONGS_FOLDER
    index = _index(songs_folder)
    songs = tuple(song_from(path, index) for path in _audio_in(songs_folder))
    recuts = tuple(
        recut_from(path) for path in _audio_in(folder / extract.RECUT_FOLDER)
    )
    return Catalog(recordings, songs, recuts)


def deletable(items: list[Item]) -> tuple[list[Item], list[Item]]:
    """What Delete may take, and what it must leave: a recording still
    being written is the recorder's, not the user's, until it stops."""
    allowed = [item for item in items if not item.running]
    held = [item for item in items if item.running]
    return allowed, held


__all__ = [
    "KINDS",
    "RECORDING",
    "RECUT",
    "SONG",
    "Catalog",
    "Item",
    "deletable",
    "from_row",
    "read",
    "recut_from",
    "song_from",
]
