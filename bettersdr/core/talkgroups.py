"""Names for talkgroups: the one thing a trunked system never says about itself.

The control channel sends numbers - Talkgroup 3101, radio 1010166 - and what
each number is called is the agency's own business. Scanner listeners collect
the names into public lists for each system, and somebody who has looked one
up wants to see "Fire Dispatch" on the Trunked screen rather than 3101. This
is where those names are kept.

Pure logic, no Qt, for the reason `bookmarks.py` gives: the page that edits
the names, the import that reads a list somebody published and the recorder
that writes a name into a call's notes all have to agree about what a name is,
and the way to guarantee that is for there to be one implementation of it.

**A name belongs to a system, not to a number.** Talkgroup 3101 is the fire
dispatch on one system and a school bus fleet on the next county's, so names
are kept per system, keyed by the identity the control channel broadcasts:
its WACN and system ID (`system_key`). Neighbouring sites of one system share
the key, which is right - a site carries the same talkgroups as its
neighbours. Until the system has identified itself, which takes a second or
two after a control channel is first read, there is no key and every
talkgroup is shown by its number, which is honest.

**Import is CSV, and forgiving.** RadioReference's talkgroup download is the
list most people have; trunk-recorder's `talkgroup.csv` is the same columns,
often without a header row; and a list typed into a spreadsheet by hand is a
number and a name. All three are read, by header where there is one and by
position where there is not. Only a row with no readable number, or no name
at all, is passed over - rejecting somebody's list because one line of it is
short would be the wrong trade, as it is for bookmarks.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .settings import _open_temporary, config_dir

FILE_NAME = "talkgroups.json"
# The talkgroup field of a P25 grant is sixteen bits. Zero is not a group, and
# 65535 is "everybody" on most systems, which a list may well name.
MIN_TALKGROUP = 1
MAX_TALKGROUP = 0xFFFF
# What this module writes, and reads back: its own four columns, in words.
CSV_COLUMNS = ("talkgroup", "name", "group", "notes")

# Every heading a published list may give each column, with spaces, case and
# punctuation taken out. Order matters where two could both be present: a
# RadioReference download has a short "Alpha Tag" *and* a readable
# "Description", and the description is the one a beginner can read.
_NUMBER = ("decimal", "dec", "talkgroup", "talkgroupid", "tgid", "tg", "number", "id")
_HEX = ("hex", "hexadecimal")
_NAME = ("description", "name", "alias", "label", "talkgroupname")
_SHORT = ("alphatag", "alpha", "alias8", "shortname")
_GROUP = ("category", "group", "groupname", "department", "agency")
_NOTES = ("tag", "notes", "servicetag", "service", "comment", "comments")


def system_key(wacn: int | None, system_id: int | None) -> str | None:
    """What a system's names are filed under, or None until it has said who it is.

    The WACN and the system ID are what a P25 system broadcasts as its
    identity, and a talkgroup number is unique within that pair. Written in
    hexadecimal, as every published list of a system writes them.
    """
    if wacn is None or system_id is None:
        return None
    return f"P25 {int(wacn):05X}-{int(system_id):03X}"


def key_of(state: object) -> str | None:
    """`system_key` for a decoder snapshot, or anything else carrying the two."""
    return system_key(getattr(state, "wacn", None), getattr(state, "system_id", None))


@dataclass(frozen=True)
class TalkgroupName:
    """One talkgroup's name, and what the list it came from said about it."""

    talkgroup: int
    name: str
    # The agency or department, where a list gives one: RadioReference's
    # Category column - "County Fire", "City Police".
    group: str = ""
    # Anything else worth keeping, which on an imported list is the kind of
    # traffic - "Fire Dispatch", "Law Tac".
    notes: str = ""

    @property
    def detail(self) -> str:
        """The group and the notes as one line, for a tooltip; "" if neither."""
        return " · ".join(part for part in (self.group, self.notes) if part)


@dataclass
class TalkgroupBook:
    """Every system's talkgroup names, with JSON persistence and CSV exchange."""

    path: Path | None = None
    systems: dict[str, dict[int, TalkgroupName]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # `names` is asked five times a second by the page, for every update;
        # building a dictionary of a few hundred names each time would be
        # waste, so the answer is kept until something changes it.
        self._names: dict[str, dict[int, str]] = {}
        # Counted up on every change, so a screen can ask whether to repaint
        # rather than comparing dictionaries.
        self.revision = 0

    @classmethod
    def open(cls, path: Path | None = None) -> TalkgroupBook:
        book = cls(path=Path(path) if path else config_dir() / FILE_NAME)
        book.load()
        return book

    # -- reading -----------------------------------------------------------

    def names(self, key: str | None) -> dict[int, str]:
        """Number to name for one system - empty for an unknown or unnamed one.

        The shape every formatter on the Trunked screen already takes.
        """
        if key is None:
            return {}
        cached = self._names.get(key)
        if cached is None:
            entries = self.systems.get(key, {})
            cached = {number: entry.name for number, entry in entries.items()}
            self._names[key] = cached
        return cached

    def get(self, key: str | None, talkgroup: int) -> TalkgroupName | None:
        if key is None:
            return None
        return self.systems.get(key, {}).get(int(talkgroup))

    def entries(self, key: str | None) -> list[TalkgroupName]:
        """One system's names, in number order."""
        if key is None:
            return []
        return sorted(self.systems.get(key, {}).values(), key=lambda e: e.talkgroup)

    def count(self, key: str | None) -> int:
        return 0 if key is None else len(self.systems.get(key, {}))

    # -- editing -----------------------------------------------------------

    def set_name(
        self, key: str | None, talkgroup: int, name: str
    ) -> TalkgroupName | None:
        """Name a talkgroup, or with an empty name take its name away.

        Returns the entry now held, or None where there is none - no system
        to file it under, a number no talkgroup can have, or a name removed.
        A rename keeps what the list said about the group and its traffic,
        because somebody shortening "Fire Department Dispatch - North" to
        "Fire North" has not said anything about which department it is.
        """
        if key is None or not _valid(talkgroup):
            return None
        number = int(talkgroup)
        name = " ".join(str(name).split())
        entries = self.systems.setdefault(key, {})
        if not name:
            if entries.pop(number, None) is not None:
                self._changed(key)
            if not entries:
                self.systems.pop(key, None)
            return None
        old = entries.get(number)
        entry = TalkgroupName(
            number,
            name,
            group=old.group if old else "",
            notes=old.notes if old else "",
        )
        if entry != old:
            entries[number] = entry
            self._changed(key)
        return entry

    def add(self, key: str | None, entry: TalkgroupName) -> bool:
        """File a whole entry, replacing whatever was under its number."""
        if key is None or not _valid(entry.talkgroup) or not entry.name.strip():
            return False
        entries = self.systems.setdefault(key, {})
        if entries.get(entry.talkgroup) != entry:
            entries[entry.talkgroup] = entry
            self._changed(key)
        return True

    def remove(self, key: str | None, talkgroup: int) -> bool:
        """Take a talkgroup's name away; whether there was one to take."""
        if self.get(key, talkgroup) is None:
            return False
        self.set_name(key, talkgroup, "")
        return True

    def clear(self, key: str | None) -> None:
        if key is not None and self.systems.pop(key, None) is not None:
            self._changed(key)

    def _changed(self, key: str) -> None:
        self._names.pop(key, None)
        self.revision += 1

    # -- persistence -------------------------------------------------------

    def load(self) -> TalkgroupBook:
        """Read the file, and keep whatever of it can be read.

        An unreadable file is an empty book rather than an error, for the
        reason `Settings` gives: a list of names is not worth the app
        refusing to open over.
        """
        if self.path is None:
            return self
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self
        systems = stored.get("systems") if isinstance(stored, dict) else None
        if not isinstance(systems, dict):
            return self
        self.systems = {}
        for key, items in systems.items():
            if not isinstance(key, str) or not isinstance(items, list):
                continue
            for item in items:
                entry = _entry(item)
                if entry is not None:
                    self.systems.setdefault(key, {})[entry.talkgroup] = entry
        self._names.clear()
        self.revision += 1
        return self

    def save(self) -> bool:
        """Atomic, as `BookmarkStore.save` is: a half-written file loses every list."""
        if self.path is None:
            return False
        stored = {
            "systems": {
                key: [asdict(entry) for entry in self.entries(key)]
                for key in sorted(self.systems)
                if self.systems[key]
            }
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = _open_temporary(self.path)
            with temporary:
                json.dump(stored, temporary, indent=2)
            os.replace(temporary.name, self.path)
            return True
        except OSError:
            return False

    # -- exchange ----------------------------------------------------------

    def to_csv(self, key: str | None) -> str:
        """One system's names, in this module's own four columns."""
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for entry in self.entries(key):
            writer.writerow((entry.talkgroup, entry.name, entry.group, entry.notes))
        return buffer.getvalue()

    def from_csv(self, key: str | None, text: str, merge: bool = True) -> int:
        """Read a list of names into one system, returning how many were taken.

        A name already held under a number the list also names is replaced,
        and every other is kept - the list is somebody else's work and the
        names typed in here are the user's. `merge=False` starts the system
        afresh instead.
        """
        if key is None:
            return 0
        entries = list(read_csv(text))
        if not merge:
            self.clear(key)
        return sum(self.add(key, entry) for entry in entries)


def _valid(talkgroup: object) -> bool:
    try:
        number = int(talkgroup)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return False
    return MIN_TALKGROUP <= number <= MAX_TALKGROUP


def _entry(item: object) -> TalkgroupName | None:
    """One stored entry, or None for anything the file should not have held."""
    if not isinstance(item, dict):
        return None
    try:
        number = int(item.get("talkgroup"))
    except (TypeError, ValueError):
        return None
    name = " ".join(str(item.get("name") or "").split())
    if not name or not _valid(number):
        return None
    return TalkgroupName(
        number,
        name,
        group=str(item.get("group") or "").strip(),
        notes=str(item.get("notes") or "").strip(),
    )


# -- reading somebody else's list ------------------------------------------------


def _heading(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _find(headings: list[str], names: tuple[str, ...]) -> int | None:
    for name in names:
        if name in headings:
            return headings.index(name)
    return None


def _cell(row: list[str], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return " ".join(row[index].split())


def _number(text: str, base: int = 10) -> int | None:
    text = text.strip()
    if not text:
        return None
    try:
        number = int(text, base) if base != 10 else int(float(text))
    except ValueError:
        return None
    return number if _valid(number) else None


@dataclass(frozen=True)
class _Columns:
    number: int | None
    hex: int | None = None
    name: int | None = None
    short: int | None = None
    group: int | None = None
    notes: int | None = None


def _by_heading(row: list[str]) -> _Columns | None:
    """Which column is which, from a header row - or None if it is not one."""
    headings = [_heading(cell) for cell in row]
    columns = _Columns(
        number=_find(headings, _NUMBER),
        hex=_find(headings, _HEX),
        name=_find(headings, _NAME),
        short=_find(headings, _SHORT),
        group=_find(headings, _GROUP),
        notes=_find(headings, _NOTES),
    )
    if columns.number is None and columns.hex is None:
        return None
    if columns.name is None and columns.short is None:
        return None
    return columns


def _by_position(width: int) -> _Columns:
    """Which column is which in a list with no header row.

    Five or more columns is trunk-recorder's layout, which is
    RadioReference's: decimal, hex, alpha tag, mode, description, tag, group.
    Fewer is somebody's own list: a number, then a name, then perhaps a group
    and notes.
    """
    if width >= 5:
        return _Columns(number=0, hex=1, short=2, name=4, notes=5, group=6)
    return _Columns(number=0, name=1, group=2, notes=3)


def read_csv(text: str) -> Iterable[TalkgroupName]:
    """Every usable row of a talkgroup list, as names.

    Tab-separated lists are read too, because a table copied out of a web
    page and pasted into a text file arrives that way.
    """
    sample = text[:4096]
    delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
    rows = [row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if row]
    if not rows:
        return
    columns = _by_heading(rows[0])
    if columns is not None:
        rows = rows[1:]
    for row in rows:
        layout = columns or _by_position(len(row))
        number = _number(_cell(row, layout.number))
        if number is None:
            number = _number(_cell(row, layout.hex), 16)
        if number is None:
            continue
        name = _cell(row, layout.name) or _cell(row, layout.short)
        if not name:
            continue
        yield TalkgroupName(
            number,
            name,
            group=_cell(row, layout.group),
            notes=_cell(row, layout.notes),
        )


def read_csv_file(path: Path) -> str:
    """A list's text, whatever it was saved as.

    A spreadsheet saving CSV on Windows writes either UTF-8 with a byte-order
    mark or the old Windows code page, and a reader that guessed wrong would
    either refuse the file or name a talkgroup "ï»¿Fire".
    """
    data = Path(path).read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


__all__ = [
    "CSV_COLUMNS",
    "FILE_NAME",
    "MAX_TALKGROUP",
    "MIN_TALKGROUP",
    "TalkgroupBook",
    "TalkgroupName",
    "key_of",
    "read_csv",
    "read_csv_file",
    "system_key",
]
