"""A watch of saved channels: what it covers, what it leaves out, and why.

Monitor on the Bookmarks page hands Discover's monitor a list of saved
channels instead of a band - the memory bank every scanner since the 1970s
has had (Amendment 28). Three questions sit between the two pages, and they
are answered here, with no Qt, so the page that offers a watch and the page
that runs it cannot disagree about what it covers: which saved channels are
worth watching, what to say about the ones that are not, and which stretches
of dial the sweep has to look at.

A broadcast station is left out, and the screen says so. It is on the air
all day, so Monitor would stop on it the first time round and never leave;
the always-on bands are the ones `Band.continuous` marks - AM, FM and
Weather Radio. A trunked system's control channel is not left out here,
because nothing saved says it is one; the sweep reads its frames, and the
monitor never auditions it once it has (`Monitor.choose_target`).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from ..core.bookmarks import Bookmark, format_hz
from ..core.frontend import DEFAULT_SAMPLE_RATE, safe_sample_rate
from ..scan import bandplan
from ..scan.monitor import Watched, watch_ranges

LEFT_OUT_WHY = (
    "broadcast stations are on all the time, so Monitor would stop on one and "
    "stay there"
)


@dataclass(frozen=True)
class WatchPlan:
    """A watch of some saved channels, worked out before it starts."""

    watched: tuple[Bookmark, ...]
    left_out: tuple[Bookmark, ...]
    channels: tuple[Watched, ...]
    ranges: tuple[tuple[int, int, int], ...]

    @property
    def empty(self) -> bool:
        return not self.channels


def watchable(entry: Bookmark) -> bool:
    """Whether a saved channel is worth watching: anything but broadcast."""
    band = bandplan.find(entry.frequency_hz)
    return not (band is not None and band.continuous)


def channel_of(entry: Bookmark) -> Watched:
    """A saved channel as the monitor holds it: where, and how to hear it."""
    return Watched(
        frequency_hz=float(entry.frequency_hz),
        mode=entry.mode,
        bandwidth_hz=float(entry.bandwidth_hz),
    )


def watch_rate(channel: Watched) -> int:
    """The window a channel will actually be looked at through.

    Its band's preference, narrowed by the guard that keeps the window clear
    of 0 Hz - the same answer `rangepicker.effective_rate` gives a stretch
    of dial, asked of the bottom edge of the channel.
    """
    band = bandplan.find(channel.frequency_hz)
    preferred = band.sample_rate_hz if band is not None else None
    return safe_sample_rate(
        channel.frequency_hz - channel.tolerance_hz,
        preferred_hz=int(preferred or DEFAULT_SAMPLE_RATE),
    )


def plan(entries: Iterable[Bookmark]) -> WatchPlan:
    """Which of these to watch, which to leave out, and where to look."""
    entries = tuple(entries)
    watched = tuple(entry for entry in entries if watchable(entry))
    left_out = tuple(entry for entry in entries if not watchable(entry))
    channels = tuple(channel_of(entry) for entry in watched)
    return WatchPlan(
        watched=watched,
        left_out=left_out,
        channels=channels,
        ranges=watch_ranges(channels, watch_rate),
    )


def phrase(count: int, group: str = "") -> str:
    """What the watch is called on the status line: "Watching <this>"."""
    if group:
        return f"your {group} bookmarks"
    if count == 1:
        return "your saved channel"
    return f"your {count} saved channels"


def _named(entry: Bookmark) -> str:
    return entry.name or format_hz(entry.frequency_hz)


def left_out_note(left_out: Sequence[Bookmark]) -> str:
    """One sentence on what the watch leaves out, or nothing if it is all in."""
    if not left_out:
        return ""
    first = _named(left_out[0])
    if len(left_out) == 1:
        return f"{first} is left out: {LEFT_OUT_WHY}."
    others = len(left_out) - 1
    noun = "other" if others == 1 else "others"
    return f"{first} and {others} {noun} are left out: {LEFT_OUT_WHY}."


__all__ = [
    "LEFT_OUT_WHY",
    "WatchPlan",
    "channel_of",
    "left_out_note",
    "phrase",
    "plan",
    "watch_rate",
    "watchable",
]
