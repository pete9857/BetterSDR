"""Songs read off a recording and its notes, with the whole session known.

`audio/repro.py` records a frequency and writes down, beside the file, what
the station was calling itself, what its RadioText said and when it changed -
or, on HD Radio, the artist and title it tagged - and what the audio sounded
like once a second. This module reads those notes
back, decides where the songs are, and cuts them out of the recording with
`audio/cut.py` - byte for byte, no decoder, no re-encode.

The rules are the ones the live segmenter arrived at over two weeks of 96.5
MHz (see the Repro-Radio section of docs/FACTS.md), run over a *timeline*
rather than over a live feed. That changes two things and nothing else:

* **The station is known before anything is named.** Live, the order a
  station writes its fields in - `Slogan - Title - Artist` on 96.5, the other
  way round one record in four - is learnt the first time an artist turns up
  with a second song, and every song before that is named on a guess. A
  slogan with no dial position in it costs two songs to recognise, and a
  slogan that *parses* as a song costs a quarter of an hour, because it is
  told from a title only by outliving one. Here the whole session's text is
  fed through `TextTracker` first, so what it learnt by the end is what it
  knows at the start. `find_songs(..., whole_session=False)` is the live
  behaviour, kept so the difference can be measured.

* **A boundary goes where the evidence says, not where the writer can still
  reach.** The live path wrote a song from a rolling buffer running ninety
  seconds behind real time and could not rewind an MP3, so every backwards
  boundary was clamped to `MAX_BACKUP_S`. There is no writer here; the file
  is cut afterwards, and the boundary that ends a song is exactly the last
  moment its title was up.

An HD Radio recording names its songs in **labelled fields** rather than a
line of text, and that changes what is asked and nothing about the rule. The
artist and the title arrive already apart, so there is no separator to find
and no field order to learn, and `songtag.tagged` only has to ask whether the
fields hold a song at all. Everything after the tag - where the song starts,
where it ends, whether it sounded like one - is the same machine, because a
station with nothing playing writes its slogan into the title field just as
readily as into RadioText, and the audio is what catches that either way.

Everything else is the same rule with the same number, and the numbers are
here rather than in `repro.py` because this is where they are used: a song is
identified by its *tag* and not by a change of text, because a great many
stations alternate the slogan with the title every few seconds; a title going
away is not a song ending, because 96.5 hides its own for a minute in the
middle of every record; what ends one early is somebody *talking*, as a run
and not a share; music readings place a boundary and never decide there
should be one; and a tag is not enough on its own - the audio has to have
been music for a floor's worth of the segment and not somebody talking for
more than a floor's worth, both floors and neither a separator.

A **session** is what the songs are found in, not a file. `DEFAULT_MAX_CLIP_S`
rolls a long recording over every hour, so a four-hour session is four files
and a song can straddle the join. Consecutive clips at one frequency with no
gap between them are put on one clock, and a song across the join is cut
from both files into one.

The **dead air** is the second thing the notes can yield, and it is the same
machine with a different rule: `find_dead_air` reads the squelch edges and
the verdicts for which stretches had anything in them, and `remove_dead_air`
writes those stretches out either as one compacted file or as one file per
transmission. And `listing` is what the Recordings screen draws: every
session in a folder, described off its notes alone, and every recording that
is not one with the reason it cannot be worked on.

No Qt, no radio, no numpy on the hot path: a folder in, songs out.
"""

from __future__ import annotations

import re
import time
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import cached_property
from pathlib import Path

from ..decode.songtag import SongTag, TextTracker, tagged
from ..scan import voice
from . import cut, encode, sessionlog
from .encode import Tags
from .library import SongLibrary
from .repro import clip_name, free_path, mhz_text
from .sessionlog import Event, Log

# -- the rules ----------------------------------------------------------------

# Where a boundary goes when the sound gives no clue - a segue from one song
# straight into the next, where nothing changed between speech and music.
# This is the typical lag of a station's playout metadata.
DEFAULT_LAG_S = 6.0
# Shorter than this is a jingle, a station identification or a song joined
# halfway through, none of which belongs in a music folder.
MIN_SONG_S = 45.0
# How long the song's own title may be absent from RadioText before the song
# is taken to be over. This is what makes the alternating stations work: a
# great many of them flip between their slogan and the song, so "the text
# changed" cannot mean "the song ended" - only the title going away for
# longer than the station's own rotation can.
#
# **Set from how long a station hides its own title, and 96.5 MHz hides it
# for a minute.** Twenty minutes logged on 2026-09-10 caught five songs, and
# every one of them went title, slogan, a sponsor's advertisement across the
# text field, slogan, title again - with the title absent for 54, 54, 55, 60
# and 54 seconds while the record went on playing. At 20 s this cut every one
# of them in two and saved both halves, so one play of `Rihanna - Diamonds`
# arrived as copy 1 and copy 2 of five. Ninety seconds is half again the
# worst of those and still far inside the shortest record anybody plays.
TAG_GAP_S = 90.0
# ...and the way out of waiting the full ninety seconds, for the case the
# backstop is slow about: the title goes and somebody starts talking. That is
# an advertisement break beginning, and gluing it to the end of the record
# before it is exactly what the old rule got wrong in the other direction.
#
# The evidence has to be *speech*, not the absence of music. Over the same
# twenty minutes, the stretches where 96.5 dropped its title while the record
# went on playing measured as somebody talking 0.00, 0.00, 0.00, 0.02 and
# 0.13 of the time - and the stretch where the music really had stopped
# measured 0.18, which is not a margin anybody can build on. What does
# separate them is that an advertisement break is *mostly* talking: half the
# readings puts a factor of three between the two, where the shares alone put
# a factor of 1.4.
TALK_GAP_S = 20.0
TALK_SHARE = 0.5
# Longer than this is RadioText that has stopped changing. The segment is
# closed and kept; nothing new starts until the text moves again.
MAX_SONG_S = 900.0
# A song announced and then *corrected* within this long is one announcement.
# HD Radio's decoder reports the title and the artist on separate lines, so
# for a moment the notes hold the new title beside the previous artist - a
# song that never existed, a fraction of a second long. Replacing the claim
# rather than closing it keeps that out of the refused list, and keeps the
# boundary the first line placed, which is the right one. Three seconds is
# longer than the two lines are ever apart and far shorter than any song.
SETTLE_S = 3.0
# How much of a segment has to have measured as music before it is saved, and
# how much of it may have measured as somebody talking. Measured off 96.5 MHz
# over a quarter of an hour, against five real songs and two real breaks:
#
#     Notorious B.I.G. - Juicy   music 0.30   voice 0.05
#     Teenage Dirtbag            music 0.53   voice 0.00
#     Teenage Dirtbag            music 0.67   voice 0.03
#     Beck - Loser               music 0.53   voice 0.00
#     Beck - Loser               music 0.46   voice 0.04
#     advertisement break        music 0.14   voice 0.18
#     news and advertisements    music 0.37   voice 0.25
#
# **The music shares overlap outright** - a rap record read as music less
# often than a news bulletin did, because `scan/voice.py` calls a drum
# machine `data` - so a threshold high enough to reject the break at 0.37
# throws away half the music on the station. That was the first version of
# this and it refused four of the five songs above.
#
# The speech shares looked clean on that sample and are not. Twenty minutes
# of the same station on 2026-09-10, measured over whole song spans:
#
#     Marcy Playground - Sex And Candy   music 0.78   voice 0.01
#     Ginuwine - Pony                    music 0.31   voice 0.13
#     West End Girls - Pet Shop Boys     music 0.42   voice 0.00
#     Bullet With Butterfly Wings        music 0.71   voice 0.00
#     Give Me One Reason                 music 0.53   voice 0.01
#     a break, nothing named             music 0.34   voice 0.18
#
# A record with a spoken passage in it reads as speech 13% of the time, so
# 0.10 refuses real songs - `Green Day - Brain Stew` was thrown away at 0.11
# on air. 0.15 sits between 0.13 and 0.18 and that is all the room there is:
# **this is a floor, not a separator**, and the real first line of defence is
# neither share - an advertisement's RadioText does not name a song, which is
# what actually keeps them out.
MIN_MUSIC_SHARE = 0.25
MAX_SPEECH_SHARE = 0.15
# How far back the audio is consulted when a boundary is being placed. What
# the sound can say about where a song began is a question about the last
# few seconds, and walking back a minute and a half through it would put the
# start of a song inside the one before it.
MUSIC_WINDOW_S = 25.0
# How long the music has to have been absent before it counts as having
# stopped, for placing a boundary.
# Real broadcast music does not read as music every single second: eight
# minutes measured off 96.5 MHz had twenty-seven one-second readings of
# `tone` or `data` scattered through one song, and a rap record read as
# `data` more often than as music. A boundary placed at the last of those
# blips is a boundary placed at random. Eight seconds is longer than most
# such runs and shorter than any advertisement - but not longer than all of
# them: twenty minutes logged on 2026-09-10 had two stretches of 17 seconds
# with no music reading in them at all, in the middle of a record that never
# stopped playing. That is why nothing decides a song is *over* from this;
# it places a boundary, and a boundary placed a few seconds out is a few
# seconds of intro, not a lost song.
MUSIC_HANG_S = 8.0

# -- sessions -----------------------------------------------------------------

# How far apart two clips' wall clocks may be before they are not one
# session. A rollover at the clip cap closes one file and opens the next in
# the same block, so the second starts where the first ended to within the
# second the timestamps are written to; anything wider is a squelch that
# shut, or a recording that was stopped and started again.
CONTIGUOUS_S = 5.0


@dataclass(frozen=True)
class Clip:
    """One recording and its notes. The notes are what is read; the audio is
    touched only when something is cut out of it."""

    log: Log
    audio: Path | None

    @property
    def path(self) -> Path:
        return self.log.path

    @property
    def meta(self):
        return self.log.meta

    @property
    def format(self) -> str:
        return str(self.meta.get("format", "")).lower()

    @property
    def rate(self) -> int:
        return int(self.meta.get("rate", 0) or 0)

    @property
    def channels(self) -> int:
        return int(self.meta.get("channels", 0) or 0)

    @property
    def center_hz(self) -> float:
        return float(self.meta.get("center_hz", 0.0) or 0.0)

    @property
    def started(self) -> datetime | None:
        """When the clip began, off the wall clock in its notes."""
        try:
            return datetime.fromisoformat(str(self.meta["started"]))
        except (KeyError, TypeError, ValueError):
            return None

    @cached_property
    def seconds(self) -> float:
        """How long the clip is, from the notes - or the audio, where they
        cannot say.

        The `end` line carries the recorder's final frame count, which is the
        file's exact length. A log a crash left open reaches only as far as
        its last event, and the cutter clamps to the audio anyway. A log
        with no events at all reaches nowhere: the airband sessions of
        2026-09-18 stopped at their first line, and were listed as empty
        over three minutes of audio each. Those are measured from the file.
        """
        ended = self.log.ended
        if ended is not None:
            return float(ended.t)
        if self.log.seconds > 0 or self.audio is None:
            return self.log.seconds
        return cut.seconds_of(self.audio)

    @property
    def ended_reason(self) -> str:
        ended = self.log.ended
        return "" if ended is None else str(ended.get("reason", ""))

    @property
    def interrupted(self) -> bool:
        """Whether something else took the radio at the end of this clip."""
        return any(True for _ in self.log.of(sessionlog.GAP))

    def _key(self) -> tuple:
        return (self.center_hz, self.format, self.rate, self.channels)

    def follows(self, other: Clip) -> bool:
        """Whether this clip picks up exactly where `other` left off."""
        if self._key() != other._key() or other.interrupted:
            return False
        if other.ended_reason != sessionlog.ENDED_CLIP_LIMIT:
            return False
        first, second = other.started, self.started
        if first is None or second is None:
            return True
        expected = first + timedelta(seconds=other.seconds)
        return abs((second - expected).total_seconds()) <= CONTIGUOUS_S


def read_clip(log_path: str | Path) -> Clip:
    """A clip from its notes, with its audio found beside it if it is there."""
    log = sessionlog.read(log_path)
    audio = None
    wanted = str(log.meta.get("format", "")).lower()
    for suffix in ([wanted] if wanted else []) + [cut.MP3, cut.WAV]:
        candidate = log.path.with_suffix(f".{suffix}")
        if candidate.exists():
            audio = candidate
            break
    return Clip(log, audio)


def _order(clip: Clip) -> tuple[float, datetime]:
    """Frequency, then when: how a folder of clips is walked."""
    started = clip.started
    if started is None:
        return (clip.center_hz, datetime.min)
    return (clip.center_hz, started.replace(tzinfo=None))


def clips_in(folder: str | Path) -> list[Clip]:
    """Every recording with notes in a folder, in the order they were made."""
    found = [read_clip(path) for path in Path(folder).glob(f"*.{sessionlog.EXTENSION}")]
    return sorted(found, key=_order)


class Session:
    """Consecutive clips at one frequency, on one clock.

    Times are seconds from the first sample of the first clip. Each clip's
    events are re-timed by the length of everything before it, so a rule
    running over `events` never sees the join - and `pieces` turns a stretch
    of the session back into the stretches of file it is made of.
    """

    def __init__(self, clips: list[Clip]) -> None:
        if not clips:
            raise ValueError("A session needs at least one recording.")
        self.clips = tuple(clips)
        offsets: list[float] = []
        total = 0.0
        for clip in self.clips:
            offsets.append(total)
            total += clip.seconds
        self.offsets = tuple(offsets)
        self.seconds = total
        self.events = tuple(self._merged())
        self._recordings: dict[Path, cut.Recording] = {}

    @property
    def first(self) -> Clip:
        return self.clips[0]

    @property
    def center_hz(self) -> float:
        return self.first.center_hz

    @property
    def format(self) -> str:
        return self.first.format

    @property
    def rate(self) -> int:
        return self.first.rate

    @property
    def channels(self) -> int:
        return self.first.channels

    @property
    def started(self) -> datetime | None:
        return self.first.started

    @property
    def paths(self) -> tuple[Path, ...]:
        return tuple(clip.path for clip in self.clips)

    @property
    def has_audio(self) -> bool:
        return all(clip.audio is not None for clip in self.clips)

    def _key(self) -> tuple:
        """What two sessions must agree on to be written into one file."""
        return self.first._key()

    def _merged(self) -> list[Event]:
        """Every clip's events on the session clock, in order.

        A clip's opening line says what the station was called at that
        instant, and that is a `station` event here like any other change.
        An `end` in the middle of a session is a rollover, not an ending,
        and is dropped; the last clip's is kept.
        """
        merged: list[Event] = []
        last = len(self.clips) - 1
        placed = zip(self.clips, self.offsets, strict=True)
        for index, (clip, offset) in enumerate(placed):
            meta = clip.meta
            merged.append(
                Event(
                    sessionlog.STATION,
                    offset,
                    {
                        "station": str(meta.get("station", "") or ""),
                        "pi": meta.get("pi"),
                        "genre": str(meta.get("genre", "") or ""),
                        "source": str(meta.get("source", "") or ""),
                    },
                )
            )
            for event in clip.log.events:
                if event.kind == sessionlog.END and index != last:
                    continue
                merged.append(Event(event.kind, event.t + offset, event.fields))
        merged.sort(key=lambda event: event.t)
        return merged

    def of(self, kind: str):
        return (event for event in self.events if event.kind == kind)

    def wall(self, t: float) -> datetime | None:
        """The wall-clock time of a moment in the session, if the notes say."""
        started = self.started
        return None if started is None else started + timedelta(seconds=t)

    def _recording(self, clip: Clip) -> cut.Recording:
        if clip.audio is None:
            raise FileNotFoundError(f"There is no audio beside {clip.path.name}.")
        found = self._recordings.get(clip.audio)
        if found is None:
            found = self._recordings[clip.audio] = cut.load(clip.audio)
        return found

    def pieces(self, start_s: float, end_s: float) -> list[cut.Piece]:
        """The stretches of file that make up `[start_s, end_s)` of the session."""
        out: list[cut.Piece] = []
        for clip, offset in zip(self.clips, self.offsets, strict=True):
            begin = max(start_s, offset)
            stop = min(end_s, offset + clip.seconds)
            if stop <= begin:
                continue
            out.append((self._recording(clip), begin - offset, stop - offset))
        return out

    def __repr__(self) -> str:
        return (
            f"Session({self.center_hz / 1e6:.3f} MHz, {len(self.clips)} clips, "
            f"{self.seconds:.0f} s)"
        )


def sessions(clips: list[Clip]) -> list[Session]:
    """Group clips into sessions: each starts where the last left off."""
    ordered = sorted(clips, key=_order)
    groups: list[list[Clip]] = []
    for clip in ordered:
        if groups and clip.follows(groups[-1][-1]):
            groups[-1].append(clip)
        else:
            groups.append([clip])
    return [Session(group) for group in groups]


def sessions_in(folder: str | Path) -> list[Session]:
    return sessions(clips_in(folder))


# -- the song rule -----------------------------------------------------------


@dataclass(frozen=True)
class Segment:
    """A stretch of a session the station said was one song, and what was
    decided about it."""

    tag: SongTag
    start_s: float
    end_s: float
    music: float
    speech: float
    station: str = ""
    genre: str = ""
    # What the station said the album was, where it said - HD Radio can.
    album: str = ""
    # Which signal named it: `sessionlog.SOURCE_RDS` or `_HD`.
    source: str = ""
    # How each boundary was placed, after the tag's own reasons.
    reasons: tuple[str, ...] = ()
    # Why the rule would not keep it, or empty for a song. It is a *verdict*
    # and not a decision: `save_songs` writes whatever it is handed, because
    # the Songs window lets somebody overrule any of this.
    refused: str = ""
    # Whether a person had the last word on this one - ticked it against the
    # rule, moved a boundary, renamed it or added it outright. Carried so the
    # file can say so, the same as a segment says which signal named it.
    by_hand: bool = False

    @property
    def seconds(self) -> float:
        return self.end_s - self.start_s

    @property
    def kept(self) -> bool:
        return not self.refused

    @property
    def display(self) -> str:
        return self.tag.display


@dataclass
class _Claim:
    """The song currently on the air, according to the station."""

    tag: SongTag
    started: float
    seen_at: float
    station: str
    genre: str
    reasons: tuple[str, ...]
    album: str = ""
    source: str = ""
    # When the station announced it - which is not `started`, the boundary
    # placed back where the music began. What `SETTLE_S` is measured from.
    announced: float = 0.0
    # Closed at the song cap and not to be started again until the title
    # changes - RadioText that has stopped moving must not produce the same
    # file every quarter of an hour.
    spent: bool = False


class Verdicts:
    """What the audio sounded like, second by second, looked up by time.

    Public because the Songs window asks it the same two questions the rule
    asks - how much of a stretch was music, and how much of it was talking -
    every time somebody drags a boundary, and building it once per session
    is what keeps that answer instant.
    """

    def __init__(self, events) -> None:
        readings = sorted(
            (event.t, str(event.get("kind", "")))
            for event in events
            if event.kind == sessionlog.VERDICT
        )
        self.times = [t for t, _ in readings]
        self.kinds = [kind for _, kind in readings]

    def between(self, since: float, until: float) -> list[tuple[float, str]]:
        lo = bisect_left(self.times, since)
        hi = bisect_right(self.times, until)
        return list(zip(self.times[lo:hi], self.kinds[lo:hi], strict=True))

    def share(self, since: float, until: float, kind: str) -> float:
        """What fraction of the readings in a stretch came back as `kind`.

        Two of these decide whether a segment is kept: enough music, and not
        too much speech. They are not the same question and one does not
        imply the other - a station talking over a music bed reads as
        neither, so a segment can fail the music test with no speech in it
        at all, and a jingle with a spoken tag can pass it with plenty.
        """
        inside = self.between(since, until)
        if not inside:
            return 0.0
        return sum(reading == kind for _, reading in inside) / len(inside)

    def music_stopped(self, now: float) -> float | None:
        """The last moment music was still playing, within the window."""
        for at, kind in reversed(self.between(now - MUSIC_WINDOW_S, now)):
            if kind == voice.MUSIC:
                return at
        return None

    def music_started(self, now: float) -> float | None:
        """When the music now playing began, if the start of it was heard.

        Walked back through the music readings alone, stopping at the first
        gap longer than `MUSIC_HANG_S`. The oldest music reading in the
        window is a start too, where what came before it was long enough
        not to be a blip - the live path fell back to the fixed lag there
        and lost the intro. None where the music reaches the edge of the
        window - a segue from one song into the next - because then there is
        no audible boundary to find and the caller must fall back on the
        station's own timing.
        """
        window = self.between(now - MUSIC_WINDOW_S, now)
        heard = [at for at, kind in window if kind == voice.MUSIC]
        if not heard:
            return None
        start = heard[-1]
        for at in reversed(heard[:-1]):
            if start - at > MUSIC_HANG_S:
                return start
            start = at
        if start - window[0][0] > MUSIC_HANG_S:
            return start
        return None


class _Segmenter:
    """The song rule, one tick at a time, over a session's clock.

    Ticked at every event in the notes - a change of text, a verdict, the
    squelch moving - which is once a second at least, the resolution the
    live path had. The state is the live segmenter's with the recorder
    taken out: a claim on the song the station says is playing, when its
    title was last seen, and the verdicts to ask about the sound.
    """

    def __init__(
        self,
        verdicts: Verdicts,
        tracker: TextTracker,
        center_hz: float,
        *,
        learn: bool,
    ) -> None:
        self.verdicts = verdicts
        self.tracker = tracker
        self.center_hz = center_hz
        # Whether the tracker is still learning as the session is replayed
        # (the live behaviour), or already knows the whole of it.
        self.learn = learn
        self.claim: _Claim | None = None
        self.segments: list[Segment] = []
        # What each text names, once the tracker has stopped learning. The
        # same string is asked about once a second for as long as it is up,
        # and parsing it every time was most of the cost of a long session.
        self._tags: dict[tuple[str, ...], SongTag | None] = {}

    def tick(
        self,
        now: float,
        text: str,
        station: str,
        genre: str,
        song: tuple[str, str, str] = ("", "", ""),
        source: str = "",
    ) -> None:
        claim = self.claim
        if claim is not None and not claim.spent and now - claim.started >= MAX_SONG_S:
            # Kept, but the claim stays: RadioText that has stopped moving
            # must not produce the same file again every quarter of an hour.
            self._settle(claim, now, "ended at the cap on one song, its text unchanged")
            claim.spent = True

        tag = self._tag(text, station, now, song)
        claim = self.claim

        if tag is not None and claim is not None and tag.key == claim.tag.key:
            claim.seen_at = now
            return
        if tag is not None and claim is not None and now - claim.announced < SETTLE_S:
            # The announcement was corrected before it had settled - the
            # second of two labelled fields arriving. The same song, and the
            # boundary the first field placed still stands.
            claim.tag = tag
            claim.album = song[2]
            claim.seen_at = now
            return
        if tag is not None:
            # A different song was announced. One instant ends the old
            # segment and begins the new one, so a segue is cut once rather
            # than twice, and neither side of it is counted in both files.
            boundary, why = self._announced_at(now)
            self._close(boundary, "ended where the next song was announced")
            self.claim = _Claim(
                tag,
                boundary,
                now,
                station,
                genre,
                (why,),
                album=song[2],
                source=source,
                announced=now,
            )
            return
        if claim is None:
            return
        gone = now - claim.seen_at
        if gone >= TAG_GAP_S:
            boundary, why = self._stopped_at(now, claim)
            self._close(boundary, f"{why}, after {gone:.0f} s without its title")
        elif (
            gone >= TALK_GAP_S
            and self.verdicts.share(claim.seen_at, now, voice.VOICE) >= TALK_SHARE
        ):
            boundary, why = self._stopped_at(now, claim)
            self._close(boundary, f"{why}; somebody was talking after it")

    def _tag(
        self, text: str, station: str, now: float, song: tuple[str, str, str]
    ) -> SongTag | None:
        artist, title, _ = song
        if artist or title:
            # Labelled fields, from HD Radio. Nothing to learn about the
            # station: the fields are already apart and already in order.
            key = (artist, title, station)
            if key not in self._tags:
                self._tags[key] = tagged(artist, title, station, self.center_hz)
            return self._tags[key]
        if not text:
            return None
        if self.learn:
            self.tracker.update(text, now)
            return self.tracker.tag(text, station, self.center_hz)
        key = (text, station)
        if key not in self._tags:
            self._tags[key] = self.tracker.tag(text, station, self.center_hz)
        return self._tags[key]

    def finish(self, now: float) -> list[Segment]:
        """The session ended. Not simply now: a title that went away a
        minute ago means that minute belongs to whatever came after it."""
        claim = self.claim
        if claim is not None:
            self._close(min(now, claim.seen_at), "ended with the recording")
        return self.segments

    def _announced_at(self, now: float) -> tuple[float, str]:
        """Where a boundary goes when a *new song was announced*.

        The station said so late, so the audio is asked first: where the
        music now playing started is a far better answer than any fixed lag.
        Where it has been playing all along - one song straight into the
        next - the typical lag of a playout system is all there is to go on.
        """
        heard = self.verdicts.music_started(now)
        if heard is not None:
            return heard, (
                f"started where the music did, {now - heard:.0f} s before the "
                "station said so"
            )
        if now < DEFAULT_LAG_S:
            return 0.0, "started with the recording"
        return now - DEFAULT_LAG_S, (
            f"started {DEFAULT_LAG_S:.0f} s before the station said so, the "
            "music never having stopped"
        )

    def _stopped_at(self, now: float, claim: _Claim) -> tuple[float, str]:
        """Where a boundary goes when *the title went away*.

        Two things bound it and the earlier of them wins. The music stopping
        is one - an advertisement break begins before the text catches up.
        The last moment the station still had the title up is the other, and
        it is what answers a segue, where the music never stopped at all and
        taking the audio's word for it would run the file into the next song.
        """
        heard = self.verdicts.music_stopped(now)
        if heard is not None and heard < claim.seen_at:
            return heard, "ended where the music stopped"
        return claim.seen_at, "ended where its title was last seen"

    def _close(self, ended_at: float, why: str) -> None:
        claim, self.claim = self.claim, None
        if claim is not None and not claim.spent:
            self._settle(claim, ended_at, why)

    def _settle(self, claim: _Claim, ended_at: float, why: str) -> None:
        """Decide about a segment: a song, or a reason it is not one."""
        started = claim.started
        music = self.verdicts.share(started, ended_at, voice.MUSIC)
        speech = self.verdicts.share(started, ended_at, voice.VOICE)
        reasons = (*claim.tag.reasons, *claim.reasons, why)
        refused = judge(claim.tag, ended_at - started, music, speech)
        self.segments.append(
            Segment(
                claim.tag,
                started,
                ended_at,
                music,
                speech,
                claim.station,
                claim.genre,
                claim.album,
                claim.source,
                reasons,
                refused,
            )
        )


def find_songs(session: Session, *, whole_session: bool = True) -> list[Segment]:
    """Where the songs are in a session, and which of them are worth keeping.

    Pure: nothing is cut and nothing is written. `whole_session` feeds the
    session's text through the tracker before anything is named, so the
    field order and the slogans are known from the first song; False is the
    live path's behaviour, learning as it goes, and exists so the two can be
    compared on the same recording.
    """
    tracker = TextTracker()
    if whole_session:
        text = ""
        for event in session.events:
            if event.kind == sessionlog.TEXT:
                text = str(event.get("text", "") or "")
            tracker.update(text, event.t)
    segmenter = _Segmenter(
        Verdicts(session.events), tracker, session.center_hz, learn=not whole_session
    )
    text, station, genre, source = "", "", "", ""
    song = ("", "", "")
    for event in session.events:
        if event.kind == sessionlog.TEXT:
            text = str(event.get("text", "") or "")
        elif event.kind == sessionlog.SONG:
            song = tuple(
                str(event.get(name, "") or "") for name in ("artist", "title", "album")
            )
        elif event.kind == sessionlog.STATION:
            station = str(event.get("station", "") or "")
            genre = str(event.get("genre", "") or "")
            source = str(event.get("source", "") or "")
        segmenter.tick(event.t, text, station, genre, song, source)
    return segmenter.finish(session.seconds)


# -- the last word, which is a person's --------------------------------------
#
# Everything above is the rule's answer, and the rule is wrong about real air
# often enough to matter. A half hour of 96.5 MHz on 2026-09-16 named eight
# songs and the rule kept three: two full records were thrown out for not
# sounding enough like music, on a verdict stream that called a third of every
# record `data`, and one was announced for a second and a half before the
# station went back to its slogan. None of that is recoverable by moving a
# threshold, because the same stream calls an advertisement break more musical
# than one of the records it refused.
#
# So the rule keeps its say and loses its veto. `find_songs` still decides
# what is on the list and which of it is ticked; these four functions are what
# the Songs window does with a decision afterwards, and `save_songs` writes
# whatever it is handed without asking again. A segment that somebody has
# touched carries `by_hand`, so the file it becomes can say so.


def judge(tag: SongTag, seconds: float, music: float, speech: float) -> str:
    """Why this stretch is not a song, or nothing if it is one.

    The rule's two tests and the words it refuses in, in one place, because
    a boundary moved by hand is judged by exactly the same ones - the numbers
    on the row have to keep meaning what they said before it was dragged.
    """
    if seconds < MIN_SONG_S:
        return (
            f"{tag.display} lasted {max(seconds, 0):.0f} s, which is "
            "too short to be a song."
        )
    if music < MIN_MUSIC_SHARE or speech > MAX_SPEECH_SHARE:
        return (
            f"{tag.display} did not sound like music "
            f"({music * 100:.0f}% of it did, {speech * 100:.0f}% was "
            "talking), so it was not kept."
        )
    return ""


def moved(
    segment: Segment, start_s: float, end_s: float, verdicts: Verdicts
) -> Segment:
    """The same song between different boundaries, measured again.

    The shares are re-read off the notes rather than carried over, so a row
    that says 46% music still means it after the end has been dragged a
    minute later, and the refusal is recomputed from them - a stretch pulled
    down to twenty seconds says so. What it no longer does is decide: the
    window keeps the tick.
    """
    start_s = max(0.0, float(start_s))
    end_s = max(start_s, float(end_s))
    music = verdicts.share(start_s, end_s, voice.MUSIC)
    speech = verdicts.share(start_s, end_s, voice.VOICE)
    return replace(
        segment,
        start_s=start_s,
        end_s=end_s,
        music=music,
        speech=speech,
        refused=judge(segment.tag, end_s - start_s, music, speech),
        by_hand=True,
    )


def renamed(segment: Segment, artist: str, title: str) -> Segment:
    """The same stretch under a name somebody typed.

    The tag's reasons are replaced rather than added to: they said how the
    app read the name off the air, and it is not the name any more.
    """
    tag = SongTag(artist.strip(), title.strip(), ("named by hand",))
    return replace(
        segment,
        tag=tag,
        refused=judge(tag, segment.seconds, segment.music, segment.speech),
        by_hand=True,
    )


def hand_made(
    session: Session,
    verdicts: Verdicts,
    start_s: float,
    end_s: float,
    artist: str = "",
    title: str = "",
) -> Segment:
    """A song the notes never named, bounded by hand.

    The station and the genre come from the session, because they are facts
    about the recording rather than about the song, and a file cut this way
    should still say where it came from.
    """
    station, genre, source = "", "", ""
    for event in session.of(sessionlog.STATION):
        station = str(event.get("station", "") or "") or station
        genre = str(event.get("genre", "") or "") or genre
        source = str(event.get("source", "") or "") or source
    blank = Segment(
        SongTag(artist.strip(), title.strip(), ("added by hand",)),
        0.0,
        0.0,
        0.0,
        0.0,
        station,
        genre,
        "",
        source,
        ("added by hand",),
        "",
        True,
    )
    return moved(blank, start_s, end_s, verdicts)



# -- writing the songs --------------------------------------------------------


@dataclass(frozen=True)
class Saved:
    """One song written: what was decided, and where it went."""

    segment: Segment
    path: Path
    written: cut.Written


@dataclass(frozen=True)
class Extracted:
    """What one session yielded."""

    session: Session
    saved: tuple[Saved, ...] = ()
    refused: tuple[Segment, ...] = ()
    messages: tuple[str, ...] = field(default_factory=tuple)

    @property
    def segments(self) -> int:
        return len(self.saved) + len(self.refused)


def _album(station: str, center_hz: float, album: str = "") -> str:
    """Where it came from, which is the only album a broadcast has - unless
    the station said which one, which HD Radio can."""
    if album.strip():
        return album.strip()
    dial = f"{center_hz / 1e6:.1f} MHz"
    name = station.strip()
    return f"{name} {dial}" if name else f"Off air, {dial}"


def _named_from(source: str) -> str:
    if source == sessionlog.SOURCE_HD:
        return "HD Radio"
    return "RDS RadioText"


def extract_songs(
    session: Session, library: SongLibrary, *, whole_session: bool = True
) -> Extracted:
    """Cut the songs the rule found in a session into the library's folder.

    What the app does when nobody has said otherwise: run the rule, keep
    what it kept. `save_songs` is the same writing with the choosing taken
    out, which is what the Songs window calls once somebody has been through
    the list.
    """
    found = find_songs(session, whole_session=whole_session)
    result = save_songs(session, library, [s for s in found if s.kept])
    return replace(result, refused=(*[s for s in found if not s.kept], *result.refused))


def save_songs(
    session: Session, library: SongLibrary, segments: Iterable[Segment]
) -> Extracted:
    """Cut these stretches of a session into the library's folder.

    Every segment handed over is written - the choosing happened before the
    call, and `Segment.refused` is the rule's opinion rather than a veto, so
    a song somebody ticked against the rule is cut like any other.

    The library decides what a file is called and when a song has enough
    copies, exactly as it did for the live path; the format follows the
    recording, because a cut is a copy and cannot be anything else. A song
    the cutter cannot write - a clip whose audio has gone, a stretch that
    turns out to lie past the end of the file - is reported and the rest are
    still written, because one lost song is not a reason to lose the session.
    """
    saved: list[Saved] = []
    refused: list[Segment] = []
    messages: list[str] = []
    library.extension = session.format or cut.MP3
    for segment in segments:
        placement = library.plan(segment.tag)
        if placement.path is None:
            refused.append(replace(segment, refused=placement.reason))
            continue
        try:
            written = cut.write(
                placement.path, session.pieces(segment.start_s, segment.end_s)
            )
        except (OSError, ValueError) as exc:
            refused.append(
                replace(segment, refused=f"Could not write {segment.display}: {exc}")
            )
            continue
        when = session.wall(segment.start_s)
        if session.format == cut.MP3:
            # ID3 is an MP3 thing. A WAV carries what the station said in
            # its filename and nowhere else.
            encode.write_tags(
                written.path,
                Tags(
                    title=segment.tag.title,
                    artist=segment.tag.artist,
                    album=_album(segment.station, session.center_hz, segment.album),
                    genre=segment.genre,
                    date="" if when is None else when.strftime("%Y-%m-%dT%H:%M"),
                    comment=(
                        f"Recorded from {session.center_hz / 1e6:.3f} MHz by "
                        f"BetterSDR, named from {_named_from(segment.source)}."
                        + (" Chosen by hand." if segment.by_hand else "")
                    ),
                ),
            )
        library.remember(
            segment.tag, written.path, when="" if when is None else when.isoformat()
        )
        saved.append(Saved(segment, written.path, written))
        messages.append(f"Saved {segment.display} - {placement.reason}")
    return Extracted(session, tuple(saved), tuple(refused), tuple(messages))


# -- the dead-air rule --------------------------------------------------------
#
# The second thing a recording and its notes can yield, and the same machine
# with a different rule: which stretches of the file had something in them.
# A stretch is *kept* where the squelch was open or where the audio read as
# anything other than silence or static, and everything else goes. That is
# deliberately more than a level gate. A live squelch is a threshold guessed
# before the session from a noise floor nobody had measured yet, and a
# broadcast band sets none at all; the verdicts are what the audio actually
# sounded like, a second at a time, and `scan/voice.py` tells static from a
# person by the shape of the sound rather than by how loud it was.
#
# The squelch's word is trusted where it was given. Somebody who set a gate
# chose it, and a transmission the gate opened for is never thrown away on
# the say-so of a reading that may have caught its first half-second of
# noise. What the verdicts add is the recording the gate could not see: an
# hour of a marine channel taken with no squelch set, where the gate has
# nothing to say and the sound says everything.

# What is kept ahead of each transmission and after it. A squelch edge is
# written at the block the gate moved in, and a verdict covers the second
# ending at it, so both bounds are already close; this is the margin that
# keeps the first syllable clear of the few tens of milliseconds the gate and
# the filters take to react, and the last one clear of the reading that ends
# at the moment it was still being said. It costs nothing between two
# transmissions this close together, because those are joined anyway.
PREROLL_S = 0.5
HANG_S = 1.0
# Shorter than this is a click, not a transmission - the same half second
# `repro.MIN_SIGNAL_S` throws a whole clip away at, and for the same reason:
# shorter than the shortest thing anybody says, longer than a click. Measured
# on what the notes say had signal in it, before any margin is added.
MIN_KEEP_S = 0.5
# A silence shorter than this is a pause inside a conversation and is kept,
# so a compacted file breathes where the speaker did rather than reading as
# one run-on sentence. The same three seconds as the recorder's default hang,
# which answers the same question about when to close a file.
MIN_GAP_S = 3.0
# What is left between two transmissions in a compacted file. The margins
# alone put a second and a half between them, which is two people talking
# over each other's tails, not a conversation; this is the pause a listener
# hears, and it is taken from the recording's own dead air rather than made
# up, because the channel's noise floor is what a pause on that channel
# sounds like and a stretch of digital silence spliced into it is more
# jarring than the gap it replaced. Two seconds is a breath between two
# people - reasoned, like the rest, not measured.
GAP_S = 2.0

# What the audio has to read as for a second of it to be thrown away. Anything
# else - including `unclear`, which is a reading the classifier would not
# stand behind - is kept: the cost of keeping a second of nothing is a second,
# and the cost of dropping a second of somebody talking is the transmission.
DEAD_KINDS = frozenset({voice.NOISE, voice.SILENCE})

# The two shapes the kept audio can be written in. The finder is the same;
# only the writing differs.
COMPACTED = "compacted"
PER_TRANSMISSION = "per transmission"

# Where the derived files go, under the recordings folder. One folder for
# each question a recording can be asked, so somebody who never asks sees
# one folder of recordings and nothing else.
SONGS_FOLDER = "Songs"
RECUT_FOLDER = "Re-Cut audio"


def _union(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Overlapping or touching stretches merged, in order."""
    out: list[tuple[float, float]] = []
    for start, end in sorted(spans):
        if end <= start:
            continue
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def _live_spans(session: Session) -> list[tuple[float, float]]:
    """Every stretch of the session the notes say had something in it.

    A verdict at `t` is a reading of the audio ending at `t`, so it stands
    for the stretch back to the reading before it. A squelch opening stands
    for everything up to the next squelch line, whatever the verdicts made of
    it. `open: null` is a recording with no gate set and says nothing.
    """
    spans: list[tuple[float, float]] = []
    last_verdict: float | None = None
    opened: float | None = None
    for event in session.events:
        if event.kind == sessionlog.VERDICT:
            since = 0.0 if last_verdict is None else last_verdict
            if str(event.get("kind", "")) not in DEAD_KINDS:
                spans.append((since, event.t))
            last_verdict = event.t
        elif event.kind == sessionlog.SQUELCH:
            if opened is not None:
                spans.append((opened, event.t))
                opened = None
            if event.get("open") is True:
                opened = event.t
    if opened is not None:
        spans.append((opened, session.seconds))
    return _union(spans)


@dataclass(frozen=True)
class DeadAir:
    """What the dead-air rule made of one session: what to keep, and how
    much would go."""

    session: Session
    # What is kept, with the margins on, in order. Empty for a session that
    # was nothing but dead air.
    kept: tuple[tuple[float, float], ...]
    # How many stretches had signal in them once the pauses inside them were
    # bridged - the transmissions, on a two-way channel. The same as
    # `len(kept)` unless two were close enough for their margins to touch.
    transmissions: int

    @property
    def seconds(self) -> float:
        return self.session.seconds

    @property
    def kept_s(self) -> float:
        return sum(end - start for start, end in self.kept)

    @property
    def removed_s(self) -> float:
        return max(0.0, self.seconds - self.kept_s)

    @property
    def dead_share(self) -> float:
        """What fraction of the session is dead air, 0 for an empty one."""
        return self.removed_s / self.seconds if self.seconds > 0 else 0.0

    @property
    def worthwhile(self) -> bool:
        """Whether running the rule would change anything worth a file."""
        return bool(self.kept) and self.removed_s >= MIN_GAP_S

    @property
    def unchanged(self) -> bool:
        """Whether what is kept is the whole recording, to the frame."""
        return len(self.kept) == 1 and self.removed_s < 0.05


@dataclass(frozen=True)
class DeadAirRule:
    """The numbers the dead-air rule runs with. The defaults are the ones
    above; the Recordings screen offers the two a listener might want to
    move, and a test can move any of them."""

    min_gap_s: float = MIN_GAP_S
    preroll_s: float = PREROLL_S
    hang_s: float = HANG_S
    min_keep_s: float = MIN_KEEP_S
    gap_s: float = GAP_S

    @property
    def pause_s(self) -> float:
        """The pause a compacted file has between transmissions: the gap
        asked for, and never less than the margins that keep the syllables."""
        return max(self.gap_s, self.preroll_s + self.hang_s)


DEFAULT_RULE = DeadAirRule()


def find_dead_air(session: Session, rule: DeadAirRule = DEFAULT_RULE) -> DeadAir:
    """Where the silence and static are in a session, and what to keep.

    Pure: nothing is cut and nothing is written. The kept stretches are the
    ones the notes say had signal in them, less anything too short to be a
    transmission, with pauses shorter than `min_gap_s` bridged and the
    margins added either side - so the file that comes out of them begins
    just before somebody spoke and ends just after.
    """
    live = [
        (start, end)
        for start, end in _live_spans(session)
        if end - start >= rule.min_keep_s
    ]
    bridged: list[tuple[float, float]] = []
    for start, end in live:
        if bridged and start - bridged[-1][1] < rule.min_gap_s:
            bridged[-1] = (bridged[-1][0], end)
        else:
            bridged.append((start, end))
    total = session.seconds
    padded = [
        (max(0.0, start - rule.preroll_s), min(total, end + rule.hang_s))
        for start, end in bridged
    ]
    return DeadAir(session, tuple(_union(padded)), len(bridged))


def spaced(
    found: DeadAir, rule: DeadAirRule = DEFAULT_RULE, *, trailing: bool = False
) -> tuple[tuple[float, float], ...]:
    """The kept stretches with `rule.pause_s` of the recording's own dead
    air left between them, for joining into one file.

    `find_dead_air` keeps the margins that protect a first and a last
    syllable and nothing more, which is right for a file per transmission
    and wrong for a join. The pause is widened out of what would have been
    cut, after each transmission, as far as the recording holds it - never
    made up, so two transmissions the recorder split into two clips with
    nothing between them stay as close as the clips leave them. `trailing`
    leaves the pause after the last stretch too, for a session that is
    joined to the next one.
    """
    extra = rule.pause_s - rule.preroll_s - rule.hang_s
    if extra <= 0 or not found.kept:
        return found.kept
    widened: list[tuple[float, float]] = []
    for index, (start, end) in enumerate(found.kept):
        if index + 1 < len(found.kept):
            limit = found.kept[index + 1][0]
        elif trailing:
            limit = found.seconds
        else:
            limit = end
        widened.append((start, max(end, min(end + extra, limit))))
    return tuple(_union(widened))


@dataclass(frozen=True)
class Recut:
    """What one run of the dead-air rule wrote."""

    sessions: tuple[Session, ...]
    written: tuple[cut.Written, ...] = ()
    removed_s: float = 0.0
    messages: tuple[str, ...] = ()

    @property
    def paths(self) -> tuple[Path, ...]:
        return tuple(item.path for item in self.written)


def _stem(session: Session, start_s: float, end_s: float) -> str:
    """The recorder's own naming for a stretch of a session: where and when.

    Local wall-clock times off the notes where they have them, and the
    seconds into the session where a log has none, so the name still says
    which stretch of which recording it is.
    """
    started, ended = session.wall(start_s), session.wall(end_s)
    if started is not None and ended is not None:
        return Path(clip_name(session.center_hz, started, ended)).stem
    return f"RR-{mhz_text(session.center_hz)}MHz-{start_s:.0f}s-{end_s:.0f}s"


def _run_stem(run: list[tuple[Session, DeadAir]]) -> str:
    """One name for a run of sessions: from the first kept moment of the
    first to the last kept moment of the last."""
    first, found_first = run[0]
    last, found_last = run[-1]
    if first is last:
        return _stem(first, found_first.kept[0][0], found_last.kept[-1][1])
    begin = first.wall(found_first.kept[0][0])
    finish = last.wall(found_last.kept[-1][1])
    if begin is None or finish is None:
        return _stem(first, found_first.kept[0][0], first.seconds)
    return Path(clip_name(first.center_hz, begin, finish)).stem


def _write_recut(
    folder: Path, stem: str, pieces: list[cut.Piece], extension: str
) -> cut.Written:
    return cut.write(free_path(folder / f"{stem}.{extension}"), pieces)


def _unchanged(session: Session) -> str:
    return (
        f"{session.first.path.stem}: no silence or static worth taking out, so "
        "nothing was written."
    )


def remove_dead_air(
    sessions: list[Session],
    folder: str | Path,
    *,
    output: str = COMPACTED,
    rule: DeadAirRule = DEFAULT_RULE,
) -> Recut:
    """Write every session's kept audio into `folder`, without its dead air,
    in one of two shapes.

    **Compacted** is one file per run of sessions at one frequency in one
    format: a long broadcast, or an afternoon of a channel the recorder
    already split into a clip per transmission, joined back into one
    listenable file with the silence between them gone. **Per transmission**
    is one timestamped file for each kept stretch, the way a scanner log
    reads. Neither writes over a recording: what comes out is derived from
    it, and a derived file that destroyed its source would be the one place
    in the app where a second opinion becomes impossible.

    A session the cutter cannot write - a clip whose audio has gone - is
    reported and the rest are still written.
    """
    if output not in (COMPACTED, PER_TRANSMISSION):
        raise ValueError(f"{output!r} is not a way of writing dead air out.")
    folder = Path(folder)
    written: list[cut.Written] = []
    messages: list[str] = []
    removed = 0.0
    ordered = sorted(sessions, key=lambda s: _order(s.first))
    # Sessions are written in runs: everything at one frequency, in one
    # format, in the order it was recorded, is one compacted file.
    runs: list[list[tuple[Session, DeadAir]]] = []
    for session in ordered:
        found = find_dead_air(session, rule)
        if not found.kept:
            messages.append(
                f"{session.first.path.stem}: nothing but silence and static, "
                "so nothing was written."
            )
            continue
        if runs and runs[-1][0][0]._key() == session._key():
            runs[-1].append((session, found))
        else:
            runs.append([(session, found)])
    for run in runs:
        extension = run[0][0].format
        if output == PER_TRANSMISSION:
            for session, found in run:
                if found.unchanged:
                    # The one file this would write is the recording again.
                    messages.append(_unchanged(session))
                    continue
                removed += found.removed_s
                for start, end in found.kept:
                    try:
                        piece = _write_recut(
                            folder,
                            _stem(session, start, end),
                            session.pieces(start, end),
                            extension,
                        )
                    except (OSError, ValueError) as exc:
                        messages.append(f"Could not write {session}: {exc}")
                        break
                    written.append(piece)
            continue
        if len(run) == 1 and run[0][1].unchanged:
            # A compacted file of one recording with nothing to take out is
            # a copy of it, and a copy is not what was asked for. A run of
            # several is different: the joining is the point there.
            messages.append(_unchanged(run[0][0]))
            continue
        try:
            pieces: list[cut.Piece] = []
            last = len(run) - 1
            for index, (session, found) in enumerate(run):
                # With the pause between transmissions left in, out of the
                # dead air that would otherwise go.
                stretches = spaced(found, rule, trailing=index < last)
                removed += found.seconds - sum(end - start for start, end in stretches)
                for start, end in stretches:
                    pieces.extend(session.pieces(start, end))
            written.append(
                _write_recut(folder, f"{_run_stem(run)}-compacted", pieces, extension)
            )
        except (OSError, ValueError) as exc:
            messages.append(f"Could not write {run[0][0]}: {exc}")
    return Recut(tuple(ordered), tuple(written), removed, tuple(messages))


# -- what a folder holds ------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """One line of the Recordings screen: a session, or a file that cannot
    be worked on and the reason it cannot.

    Read off the notes alone, so a folder of hours lists in an instant. A
    recording with no notes - written before they existed, or by the IQ
    recorder - is listed all the same and disabled with the reason on the
    row: the honest answer is that the app cannot read that file, not that
    the file is uninteresting.

    Two counts, because there are two kinds of recording. A broadcast
    station names its songs and the notes carry them; a two-way channel -
    marine, a walkie-talkie band, the airband - names nothing and is a run
    of transmissions with dead air between them, and that is the recording
    the silence remover exists for. A row that said only how many songs it
    held would call the second kind empty, so it says how many
    transmissions too, off the same dead-air rule that measures the share.
    """

    session: Session | None
    paths: tuple[Path, ...]
    center_hz: float
    started: datetime | None
    seconds: float
    station: str
    # How many songs the notes name, how many stretches had something in
    # them, and how much of the session is dead air.
    songs: int
    transmissions: int
    dead_share: float
    # Why nothing can be done with it, or empty.
    problem: str = ""

    @property
    def usable(self) -> bool:
        return not self.problem

    @property
    def name(self) -> str:
        return self.paths[0].stem if self.paths else ""


# A log that is still being written gets a verdict line every second. One
# under its recording-time name that has not been touched for this long was
# left behind by a crash, and is a recording like any other.
RUNNING_S = 15.0


def _running(log_path: Path) -> bool:
    """Whether the recorder still has this clip open.

    Told by the name and the clock together: a clip carries `-recording` in
    place of its end time until it closes, and a crash leaves it that way,
    so the name alone cannot say. The notes are what settle it - they grow
    every second while the recording runs.
    """
    if not log_path.stem.endswith("-recording"):
        return False
    try:
        return time.time() - log_path.stat().st_mtime < RUNNING_S
    except OSError:
        return False


def _station_of(session: Session) -> str:
    """The last name the station gave itself, or nothing."""
    named = ""
    for event in session.of(sessionlog.STATION):
        named = str(event.get("station", "") or "") or named
    return named


MISSING = "The audio for this recording is missing."
RUNNING = "This recording is still running."
EMPTY = "This recording is empty."
# Said of a recording that can be played and not cut: the songs and the dead
# air are both found from the readings in the notes, and these have none.
NO_READINGS = (
    "Its notes say nothing about what was heard in it, so it can be played "
    "but not cut."
)
NO_NOTES = "This recording has no notes beside it, so it can be played but not cut."
RAW_IQ = (
    "This is a raw IQ capture - the radio's samples, not sound. SDR#, HDSDR "
    "and GNU Radio can open it."
)


def has_readings(session: Session) -> bool:
    """Whether the notes say anything about what the recording sounded like.

    A reading a second, or the squelch moving: what both rules work from. A
    gate with no level set (`open: null`) says nothing.
    """
    for event in session.events:
        if event.kind == sessionlog.VERDICT:
            return True
        if event.kind == sessionlog.SQUELCH and event.get("open") is not None:
            return True
    return False


def describe(session: Session) -> Row:
    problem = ""
    if not session.has_audio:
        problem = MISSING
    elif _running(session.clips[-1].path):
        problem = RUNNING
    elif session.seconds <= 0:
        problem = EMPTY
    elif not has_readings(session):
        problem = NO_READINGS
    if problem == NO_READINGS:
        # Nothing to count transmissions or dead air with, and a share of
        # 100% read off no readings would be the notes' silence passed off
        # as the recording's.
        return Row(
            session,
            tuple(clip.audio or clip.path for clip in session.clips),
            session.center_hz,
            session.started,
            session.seconds,
            _station_of(session),
            0,
            0,
            0.0,
            problem,
        )
    dead_air = find_dead_air(session)
    return Row(
        session,
        tuple(clip.audio or clip.path for clip in session.clips),
        session.center_hz,
        session.started,
        session.seconds,
        _station_of(session),
        sum(segment.kept for segment in find_songs(session)),
        dead_air.transmissions,
        dead_air.dead_share,
        problem,
    )


# The two ways the app has named a recording. The listening screen's
# recorder writes `BetterSDR_20260828_143000Z_98500000Hz_AF.wav` - UTC, the
# frequency in hertz, AF for sound and IQ for samples - and the unattended
# one writes `RR-98.500MHz-0831143012-0831143145.mp3`, in local time with no
# year, which is what the Remove silence tab names its files too.
_CAPTURE_NAME = re.compile(r"^BetterSDR_(\d{8}_\d{6})Z_(\d+)Hz_(AF|IQ)$")
_CLIP_NAME = re.compile(r"^RR-(\d+(?:\.\d+)?)MHz-(\d{10})(?:-|$)")


def is_iq(path: Path) -> bool:
    return path.stem.endswith("_IQ")


def name_facts(path: Path) -> tuple[float, datetime | None]:
    """The frequency and the moment a recording began, read off its name.

    For a file with no notes to say: a recording from before the notes
    existed, an IQ capture, a re-cut. `(0.0, None)` for a name that is
    neither of the app's. The clip names carry no year, so it is the one
    the file was last written in - a step back a year where that would put
    the recording after the file.
    """
    stem = path.stem
    capture = _CAPTURE_NAME.match(stem)
    if capture is not None:
        try:
            started = datetime.strptime(capture.group(1), "%Y%m%d_%H%M%S")
        except ValueError:
            return float(capture.group(2)), None
        return float(capture.group(2)), started.replace(tzinfo=UTC)
    clip = _CLIP_NAME.match(stem)
    if clip is None:
        return 0.0, None
    center_hz = float(clip.group(1)) * 1e6
    try:
        written = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    except OSError:
        written = datetime.now().astimezone()
    started = None
    # The year goes in before the parse, not after: 29 February only parses
    # in a leap year, and a name parsed without one is ambiguous to Python.
    for year in (written.year, written.year - 1):
        try:
            started = datetime.strptime(
                f"{year:04d}{clip.group(2)}", "%Y%m%d%H%M%S"
            ).replace(tzinfo=written.tzinfo)
        except ValueError:
            continue
        if started <= written + timedelta(days=1):
            break
    return center_hz, started


def _orphan(path: Path) -> Row:
    """A recording with no notes beside it: listed, measured, and played,
    but never cut - there is nothing to cut it by."""
    center_hz, started = name_facts(path)
    problem = RAW_IQ if is_iq(path) else NO_NOTES
    seconds = cut.seconds_of(path)
    return Row(None, (path,), center_hz, started, seconds, "", 0, 0, 0.0, problem)


def listing(folder: str | Path) -> list[Row]:
    """Every session in a folder, then every recording that is not one."""
    folder = Path(folder)
    rows = [describe(session) for session in sessions_in(folder)]
    noted = {path for row in rows for path in row.paths}
    orphans = [
        path
        for suffix in (cut.MP3, cut.WAV)
        for path in folder.glob(f"*.{suffix}")
        if path not in noted and not path.name.startswith(".")
    ]
    rows.extend(_orphan(path) for path in sorted(orphans))
    return rows


__all__ = [
    "CONTIGUOUS_S",
    "DEFAULT_LAG_S",
    "EMPTY",
    "GAP_S",
    "MAX_SONG_S",
    "MAX_SPEECH_SHARE",
    "MIN_MUSIC_SHARE",
    "MIN_SONG_S",
    "MISSING",
    "MUSIC_HANG_S",
    "MUSIC_WINDOW_S",
    "NO_NOTES",
    "NO_READINGS",
    "RAW_IQ",
    "RUNNING",
    "TAG_GAP_S",
    "TALK_GAP_S",
    "TALK_SHARE",
    "Clip",
    "Extracted",
    "Saved",
    "Segment",
    "Session",
    "Verdicts",
    "clips_in",
    "describe",
    "extract_songs",
    "find_songs",
    "hand_made",
    "has_readings",
    "is_iq",
    "judge",
    "listing",
    "moved",
    "name_facts",
    "read_clip",
    "renamed",
    "save_songs",
    "spaced",
    "sessions",
    "sessions_in",
]
