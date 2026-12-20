"""Named frequencies: the memory channels every radio has had since the 1970s.

Pure logic, no Qt, for the same reason `doctor.py` has no UI imports: the
frequency manager window, the "save this" button on a signal card and any
future import tool all have to agree about what a bookmark is, and the way to
guarantee that is for there to be one implementation of it.

A bookmark carries the mode and bandwidth alongside the frequency. That is not
padding - recalling a marine channel and getting wideband FM because the last
thing you listened to was a broadcast station is exactly the sort of "the app
is broken" moment this project exists to avoid.

Import and export are CSV rather than SDR#'s XML. CSV is what people actually
exchange in forum posts and what a spreadsheet opens, and the columns are
readable enough that someone can build a list by hand.

On an HD Radio station a bookmark also remembers which programme it was:
HD2 and HD3 are separate stations sharing one carrier, so each is a bookmark
of its own (the user asked, 2026-12-19). HD1 is not - it is the analog
broadcast's own programme in digital form - so a station saved without HD
and the same station's HD1 are one entry, found by the same key.

A bookmark can be *pinned*, which puts it on the Discover screen the app opens
on. Pinning replaced the favourite star (Amendment 28): the star now means
saved, so a second star meaning "one of my stations" was a third state nobody
could tell from the first. Files and lists written before then say
`favourite`, and both readers take that as `pinned`.
"""

from __future__ import annotations

import csv
import io
import json
import os
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .settings import _open_temporary, config_dir

# Two entries closer together than this are the same station as far as
# "is this already saved" is concerned. Wide enough to cover a click landing
# a bin or two off, narrow enough not to merge adjacent FM channels.
MATCH_TOLERANCE_HZ = 5_000.0

CSV_COLUMNS = (
    "name",
    "frequency_hz",
    "mode",
    "bandwidth_hz",
    "group",
    "pinned",
    "notes",
    # Last, so a list exported before HD was kept reads column for column
    # the same: the HD Radio programme, as a car radio writes it - "HD2".
    "hd",
)

# The column a list written before pinning used for the same flag. Read, never
# written: a list exported last year still pins what it starred.
OLD_PIN_COLUMN = "favourite"

# What a CSV writes for a pin, and everything a CSV may say to mean one.
# Deliberately generous, for the same reason `from_csv` is generous about
# everything else: somebody else's list is not going to spell it our way.
TRUTHY = frozenset(
    {"1", "true", "yes", "y", "on", "star", "favourite", "favorite", "pin", "pinned"}
)


# How many programmes the standard allows one station: HD1 to HD8.
HD_PROGRAMS = 8


def hd_label(program: int | None) -> str:
    """HD1, HD2 - what the station calls a programme - or "" for none."""
    return "" if program is None else f"HD{int(program) + 1}"


def parse_hd(text: str | None) -> int | None:
    """A CSV's `hd` column back into a programme: "HD2", "hd2" or "2".

    Forgiving, as the rest of `from_csv` is. A bare number is the HD number
    a person would type, not the programme's index, and anything unreadable
    is no HD at all rather than a lost row.
    """
    value = (text or "").strip().lower().removeprefix("hd").strip()
    try:
        number = int(value)
    except ValueError:
        return None
    return number - 1 if 1 <= number <= HD_PROGRAMS else None


def format_hz(hz: float) -> str:
    """A frequency the way it should read on a button.

    Shared with `history.py` so a station cannot be written one way in the
    saved list and another in the recent one.
    """
    if hz >= 1_000_000:
        # Trailing zeros trimmed off the number itself, not off the unit:
        # rstripping the whole string would eat the "z" of "MHz" on a
        # frequency that happened to end in one.
        return f"{f'{hz / 1e6:.4f}'.rstrip('0').rstrip('.')} MHz"
    return f"{hz / 1e3:.1f} kHz"


@dataclass(frozen=True)
class Bookmark:
    """One saved frequency and how to listen to it."""

    name: str
    frequency_hz: int
    mode: str = "wfm"
    bandwidth_hz: float = 200_000.0
    group: str = "General"
    notes: str = ""
    # Pinned to the Discover screen, where the app opens: a bookmark the user
    # wants without opening a list to find it. A flag on the bookmark rather
    # than a separate collection because a pin that could go out of step with
    # the entry it names - a different mode, a stale frequency - is two
    # records of one thing, which is the fault this module exists to avoid.
    pinned: bool = False
    # The HD Radio programme it was saved on: 0 is HD1, 1 is HD2. None is a
    # station saved as the analog broadcast, or a bookmark from before this
    # was kept, and recalling one leaves the HD switch as it is.
    hd_program: int | None = None

    @property
    def program(self) -> int:
        """Which of the station's programmes this is, the analog one being 0.

        HD1 and the analog broadcast are the same programme, so they share
        a number here: what tells two bookmarks on one frequency apart.
        """
        return self.hd_program or 0

    @property
    def key(self) -> tuple[int, int]:
        """What an entry is found by: where it is, and which programme."""
        return (self.frequency_hz, self.program)

    @property
    def frequency_text(self) -> str:
        """`94.9 MHz`, or `94.9 MHz HD2` - the way a car radio writes it."""
        shown = format_hz(self.frequency_hz)
        if self.hd_program is None:
            return shown
        return f"{shown} {hd_label(self.hd_program)}"

    @property
    def label(self) -> str:
        """`KUOW 94.9 MHz`, the way it should read on a button."""
        shown = self.frequency_text
        return f"{self.name} - {shown}" if self.name else shown

    def matches(
        self, frequency_hz: float, tolerance_hz: float = MATCH_TOLERANCE_HZ
    ) -> bool:
        return abs(self.frequency_hz - frequency_hz) <= tolerance_hz


@dataclass
class BookmarkStore:
    """An ordered list of bookmarks with JSON persistence and CSV exchange."""

    path: Path | None = None
    entries: list[Bookmark] = field(default_factory=list)

    @classmethod
    def open(cls, path: Path | None = None) -> BookmarkStore:
        store = cls(path=Path(path) if path else config_dir() / "bookmarks.json")
        store.load()
        return store

    # -- collection --------------------------------------------------------

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)

    @property
    def groups(self) -> list[str]:
        """Every group in use, in the order a list should offer them."""
        seen: dict[str, None] = {}
        for entry in self.entries:
            seen.setdefault(entry.group or "General", None)
        return sorted(seen)

    def in_group(self, group: str) -> list[Bookmark]:
        return [entry for entry in self.entries if (entry.group or "General") == group]

    @property
    def pinned(self) -> list[Bookmark]:
        """The pinned entries, in the order the list already holds them."""
        return [entry for entry in self.entries if entry.pinned]

    def find(
        self,
        frequency_hz: float,
        tolerance_hz: float = MATCH_TOLERANCE_HZ,
        program: int = 0,
    ) -> Bookmark | None:
        """The saved entry on this frequency, if there is one.

        Used to make the save control a toggle rather than a way to
        accumulate six copies of the same station. `program` is the HD
        Radio programme, 0 for the analog broadcast and HD1 alike: what
        a caller asking only about a frequency wants is the main station.
        """
        for entry in self.entries:
            if entry.program == program and entry.matches(frequency_hz, tolerance_hz):
                return entry
        return None

    # -- editing -----------------------------------------------------------

    def add(self, bookmark: Bookmark, replace_existing: bool = True) -> Bookmark:
        existing = self.find(bookmark.frequency_hz, program=bookmark.program)
        if existing is not None:
            if not replace_existing:
                return existing
            self.entries[self.entries.index(existing)] = bookmark
        else:
            self.entries.append(bookmark)
        self._sort()
        return bookmark

    def remove(self, bookmark: Bookmark) -> bool:
        try:
            self.entries.remove(bookmark)
        except ValueError:
            return False
        return True

    def rename(self, bookmark: Bookmark, name: str) -> Bookmark:
        return self.update(bookmark, name=name)

    def update(self, bookmark: Bookmark, **changes) -> Bookmark:
        """Change some of an entry's fields, returning the entry that replaced it.

        `Bookmark` is frozen, so this is a replacement rather than a mutation
        and the caller has to take the value back - which is the point. A
        stale copy held by a widget would show a pin the list disagrees with.
        The frequency is not one of the fields: it is what the entry is found
        by, and a different frequency is a different bookmark. The HD Radio
        programme is the same, except between the analog broadcast and HD1,
        which are one programme: a station saved without HD can learn it.
        """
        if "frequency_hz" in changes:
            raise ValueError("a bookmark's frequency is what it is found by")
        if "hd_program" in changes and (changes["hd_program"] or 0) != bookmark.program:
            raise ValueError("a bookmark's HD programme is what it is found by")
        if "group" in changes:
            changes["group"] = str(changes["group"] or "").strip() or "General"
        updated = replace(bookmark, **changes)
        self.entries[self.entries.index(bookmark)] = updated
        if updated.group != bookmark.group:
            self._sort()
        return updated

    def set_pinned(self, bookmark: Bookmark, pinned: bool = True) -> Bookmark:
        """Pin or unpin an entry, returning the entry that replaced it."""
        return self.update(bookmark, pinned=bool(pinned))

    def toggle_pinned(self, bookmark: Bookmark) -> Bookmark:
        return self.set_pinned(bookmark, not bookmark.pinned)

    def clear(self) -> None:
        self.entries.clear()

    def _sort(self) -> None:
        # By group then frequency: a list sorted by when things were added is
        # a list nobody can find anything in.
        self.entries.sort(
            key=lambda e: ((e.group or "General").lower(), e.frequency_hz, e.program)
        )

    # -- persistence -------------------------------------------------------

    def load(self) -> BookmarkStore:
        if self.path is None:
            return self
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self
        if isinstance(stored, list):
            self.entries = [
                _from_stored(item)
                for item in stored
                if isinstance(item, dict) and "frequency_hz" in item
            ]
            self._sort()
        return self

    def save(self) -> bool:
        """Atomic, for the same reason `Settings.save` is: a half-written file
        would lose the whole list rather than the last change."""
        if self.path is None:
            return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = _open_temporary(self.path)
            with temporary:
                json.dump([asdict(e) for e in self.entries], temporary, indent=2)
            os.replace(temporary.name, self.path)
            return True
        except OSError:
            return False

    # -- exchange ----------------------------------------------------------

    def to_csv(self) -> str:
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for entry in self.entries:
            row = {key: getattr(entry, key, "") for key in CSV_COLUMNS}
            # "yes" rather than "True": the column is meant to be readable in
            # a spreadsheet and typeable by hand, which is the whole argument
            # for CSV over SDR#'s XML.
            row["pinned"] = "yes" if entry.pinned else ""
            row["hd"] = hd_label(entry.hd_program)
            writer.writerow(row)
        return buffer.getvalue()

    def from_csv(self, text: str, merge: bool = True) -> int:
        """Read a CSV list, returning how many entries were taken from it.

        Deliberately forgiving. A row missing a name, a group or a bandwidth
        is still a usable frequency, and rejecting somebody's list because one
        line of it is short would be the wrong trade - so only an unreadable
        frequency disqualifies a row.
        """
        if not merge:
            self.clear()
        taken = 0
        for row in csv.DictReader(io.StringIO(text)):
            try:
                frequency = int(float(row.get("frequency_hz") or ""))
            except (TypeError, ValueError):
                continue
            self.add(
                Bookmark(
                    name=(row.get("name") or "").strip(),
                    frequency_hz=frequency,
                    mode=(row.get("mode") or "wfm").strip().lower(),
                    bandwidth_hz=_as_float(row.get("bandwidth_hz"), 200_000.0),
                    group=(row.get("group") or "General").strip() or "General",
                    notes=(row.get("notes") or "").strip(),
                    pinned=(row.get("pinned") or row.get(OLD_PIN_COLUMN) or "")
                    .strip()
                    .lower()
                    in TRUTHY,
                    hd_program=parse_hd(row.get("hd")),
                )
            )
            taken += 1
        return taken


def _from_stored(item: dict) -> Bookmark:
    """One entry of `bookmarks.json`, whichever version of the app wrote it.

    Unknown keys are dropped, so a file from a newer version still opens; a
    file from before pinning says `favourite`, which is what a pin was then.
    """
    fields = set(Bookmark.__annotations__)
    values = {key: item[key] for key in item.keys() & fields}
    if "pinned" not in values and OLD_PIN_COLUMN in item:
        values["pinned"] = bool(item[OLD_PIN_COLUMN])
    # A programme the standard does not have is no programme: an entry that
    # asked for HD9 would turn the switch on for a station nobody can hear.
    program = values.get("hd_program")
    if not (isinstance(program, int) and 0 <= program < HD_PROGRAMS):
        values["hd_program"] = None
    return Bookmark(**values)


def _as_float(value: str | None, default: float) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def from_signal(signal: object, group: str = "Found by scanning") -> Bookmark:
    """Turn a scan result into a bookmark, keeping the classifier's decision.

    The scanner already worked out what this is and how to demodulate it, and
    a bookmark that threw that away would recall the frequency but not the
    station - which on the airband is the difference between hearing a pilot
    and hearing nothing at all.
    """
    return Bookmark(
        name=str(getattr(signal, "label", "") or ""),
        frequency_hz=int(round(float(signal.frequency_hz))),
        mode=str(getattr(signal, "mode", "wfm")),
        bandwidth_hz=float(getattr(signal, "demod_bandwidth_hz", 200_000.0)),
        group=group,
        notes=str(getattr(signal, "description", "") or ""),
    )


__all__ = [
    "CSV_COLUMNS",
    "MATCH_TOLERANCE_HZ",
    "OLD_PIN_COLUMN",
    "HD_PROGRAMS",
    "TRUTHY",
    "Bookmark",
    "BookmarkStore",
    "format_hz",
    "from_signal",
    "hd_label",
    "parse_hd",
]
