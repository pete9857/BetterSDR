"""Unattended recording: what came out of a frequency while nobody was listening.

**Clips.** While the squelch is open, the audio is written to a file. When the
squelch closes the recording stays open for a hang time, because the gap
between two overs in a conversation is silence on the same channel and a file
per sentence is not what anybody meant. Files are named
`RR-162.550MHz-0831143012-0831143145.mp3`, so a folder of them sorts by
frequency and then by time, and every one says exactly what stretch of the
afternoon it covers. On a broadcast station, where nothing ever closes
the squelch, this is simply a continuous recording cut into pieces by the
per-recording time cap.

**A trunked system is recorded the same way, with the follower as the
squelch.** The Trunked screen has a recorder of its own, open while a call is
being played and shut while the radio reads the control channel, and handed
silence between calls rather than nothing, because nothing is what the radio
being borrowed looks like. Its files are named for the control channel, and
each one is one talkgroup's conversation - see `CallNote`.

**Either format, and the choice is the user's.** MP3 for a night of it, WAV
for anything anybody might later measure - see `FORMAT_MP3` for the sizes.
The two recorders share `record._Recorder`, so the caps, the disk guard and
the naming are one implementation whichever is chosen; what differs is the
extension, the 15 kHz band limit the lossy encoder needs, and whether a song
cut out of it later can carry ID3 tags. A format is fixed when a file is
opened rather than read when it closes, because the control can be moved
while one is running.

**Notes.** Every recording is written with a companion file beside it -
`audio/sessionlog.py`, same stem, `.rrlog` - saying what the station was
calling itself, what its RadioText said and when it changed - or, on HD
Radio, the artist and title it tagged - what the audio sounded like once a
second, and when the squelch opened and shut. Times in
it are frames into the audio file, never the wall clock. There is no switch
for it: it is a few kilobytes an hour, and it is what lets songs or dead air
be cut out of the recording *afterwards*, by `audio/extract.py`, with the
whole session known.

That is where the song feature lives now, and it used to live here. The
first version of this module decided what a song was while the song was
still playing, and nearly everything difficult about it followed from that:
a 42 MB rolling buffer so a boundary could be placed backwards into it, a
writer deliberately running ninety seconds behind real time, and a station
whose field order and slogan could only be learnt after the first song had
gone by. None of that was the hard part of the problem; it was the cost of
answering the question early. The rules were not deleted - they moved to
`extract.py`, where they run over a recording's notes with the whole session
known first. Amendment 24 in docs/PLAN.md is the argument in full.

Three things about what is left are worth setting out:

* **The volume knob must not reach the file.** `dsp/chain.py` applies volume
  and mute at the very end of the audio path, which is right for the sound
  card and wrong for a recording somebody will play back next week. The tap
  is `AudioChain.body` - after the AGC, before the volume - so an unattended
  session recorded at a whisper is not a folder of whispered files. This is a
  deliberate difference from `record.py`, which taps `AudioChain.process`
  because a recording somebody starts by hand is a record of what they were
  hearing, volume and all.

* **What the audio sounds like is measured and written down, never acted
  on.** `scan/voice.py` reads a verdict off 0.8 s once a second and it goes
  straight into the notes. The thresholds built on top of those readings -
  how much of a song has to be music, how much talking ends one - stay
  re-runnable because they are computed *from* the verdict stream by the
  extractor; freezing the measurement and not the rules is the right way
  round.

* **The squelch is noted at its edges, not sampled.** A gate that opened
  between two verdict ticks is a transmission a sampler would place up to a
  second wrong, and a second is the start of a word.

The whole thing is a state machine over blocks with an injectable clock, the
same shape as `scan/monitor.py`, so all of it can be tested without a radio,
a sound card or an hour of waiting.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from ..scan import voice
from . import encode, sessionlog
from .encode import Mp3Recorder
from .record import AudioRecorder, RecordingLimits
from .sessionlog import SessionLog

AUDIO_RATE = 48_000

# -- what a recording is written as -----------------------------------------

# Two answers, and they are a real choice rather than a preference. MP3 is
# what an unattended session wants: 20 kB a second in stereo, so a night of it
# is a few hundred megabytes and a folder of songs is something a phone will
# play. WAV is what anybody who might later *measure* a recording wants -
# 16-bit PCM straight off `AudioChain.body`, no lossy encoder, no 15 kHz band
# limit - at 96 kB a second in stereo, which is very nearly five times the
# disk and the reason it is not the default.
#
# It is also the answer when there is no encoder: `lameenc` is an ordinary
# dependency and an environment built before it was listed has none, which
# used to mean recording refused to start at all. Now it means one of the
# two formats is unavailable.
FORMAT_MP3 = "mp3"
FORMAT_WAV = "wav"
FORMATS: tuple[str, ...] = (FORMAT_MP3, FORMAT_WAV)

# How the choice is offered, wherever a recording can be started - the
# listening screen's Recording section and the menu beside the Trunked screen's
# Record calls.
# Two entries and no more: the trade is size against fidelity, and everything
# else - the bit rate, the band limit, the tags - is decided from that one
# answer rather than offered as four more rows. Here rather than in either
# screen, so the two cannot come to offer different lists.
FORMAT_CHOICES: tuple[tuple[str, str], ...] = (
    ("Compressed (.mp3)", FORMAT_MP3),
    ("Raw (.wav)", FORMAT_WAV),
)
# What the two caps offer, in minutes. Fixed choices rather than a pair of
# hours-and-minutes spin boxes: two numbers per cap is four fields in a 272 px
# column, and nobody has ever wanted a recording that runs for 1 h 47 m.
CLIP_LIMIT_CHOICES: tuple[tuple[str, int], ...] = (
    ("5 minutes", 5),
    ("15 minutes", 15),
    ("30 minutes", 30),
    ("1 hour", 60),
    ("2 hours", 120),
    ("4 hours", 240),
)
SESSION_LIMIT_CHOICES: tuple[tuple[str, int], ...] = (
    ("30 minutes", 30),
    ("1 hour", 60),
    ("2 hours", 120),
    ("4 hours", 240),
    ("8 hours", 480),
    ("12 hours", 720),
)

# -- clips -------------------------------------------------------------------

# How long the squelch may stay shut before a recording is closed. The gap
# between two overs is a second or two; the same reasoning as the monitor's
# release timer, and the same failure if it is too short - the radio is left
# recording one half of an exchange per file.
DEFAULT_HANG_S = 3.0
# How long one recording may run before it is closed and the next is started.
# An hour: long enough that a normal session is one file per station, short
# enough that a night of it is a folder rather than a single object no player
# will seek inside.
DEFAULT_MAX_CLIP_S = 3600.0
# How long the whole session may run before the recorder switches itself off.
# Four hours, which is the "I am going to bed" default rather than a limit -
# anything longer is a deliberate choice and the control is right there.
DEFAULT_MAX_SESSION_S = 4 * 3600.0
# How long the audio may stop arriving before the session is treated as
# having been interrupted. Anything that borrows the radio - a sweep, the
# aircraft screen, a monitor session - simply stops feeding this, so there is
# no call to make at each of those sites and no new one to remember when the
# next such feature is written. Two seconds: longer than the 340 ms a gain
# probe costs and than any block the ring can be slow with, shorter than the
# briefest sweep. It matters because a file whose name says one frequency
# must not contain another, and because the notes count time in frames into
# the file - so a stretch where nothing arrived has to be written down as a
# gap, or an extractor joining consecutive recordings into one session would
# read straight across it.
FEED_GAP_S = 2.0

# Below this much *signal* a recording is not worth keeping - a squelch that
# opened on a noise burst rather than on somebody transmitting. Measured on
# how long the gate was open and not on how long the file is, because the file
# always contains the hang time as well: with a three second hang, a file
# length test could never discard anything. Half a second, which is shorter
# than the shortest thing anybody says and longer than a click.
MIN_SIGNAL_S = 0.5

# -- what the audio sounds like ---------------------------------------------

# How often the audio is asked what it sounds like, and how much of it is
# handed over each time. 0.8 s costs 3.6 ms - see the monitor facts - so at
# one reading a second this is under half a percent of a core, and it is
# paid while a recording is open, because every reading goes into the
# recording's notes.
VERDICT_EVERY_S = 1.0
VERDICT_WINDOW_S = 0.8
# How much audio is held for that reading: the window, and enough slack that
# a block arriving just before the tick does not leave it short.
RECENT_S = 2 * VERDICT_WINDOW_S


def mhz_text(center_hz: float) -> str:
    """A recording's frequency in its name: `162.550`, or `854.48750`.

    Three decimal places, because every band-plan raster is a whole number
    of kilohertz and three is what a person reads at a glance - and five
    where three would name a different frequency. A trunked system sits on
    a 6.25 kHz raster, and three places turn its control channel 854.4875
    into 854.487, which is not a channel anybody can look up - the fault
    the Discover cards once had. Five is what `trunkcard.mhz` writes.
    """
    text = f"{center_hz / 1e6:.3f}"
    if abs(float(text) * 1e6 - center_hz) > 1.0:
        text = f"{center_hz / 1e6:.5f}"
    return text


def clip_name(
    center_hz: float,
    start: datetime,
    end: datetime | None = None,
    extension: str = encode.EXTENSION,
) -> str:
    """`RR-98.500MHz-0831143012-0831143145.mp3`.

    Three decimal places on the megahertz, where that says the frequency,
    and five where it would not - see `mhz_text`. Within one frequency the
    names are the same length, which is what makes them sort by time.

    The timestamp is month, day, hour, minute and second, two digits each, in
    **local** time. The year is left out because the only thing a name has to
    do is separate one afternoon's recordings from the next and say which is
    which, and the file's own date carries the year anyway. Local rather than
    UTC because these are the one set of files a person reads the time off
    directly: a recording made at eight in the evening that calls itself the
    next day is not a name anybody can match to what they remember hearing.
    The cost is that the hour before a daylight-saving change and the hour
    after it produce the same name, and `free_path` already numbers those.

    `end` of None is the name a recording carries while it is still running.
    It is renamed when it closes, which is possible at all only because an MP3
    has no header to go back and fix - so a file left behind by a crash is a
    playable recording with an honest name, not a broken one.
    """
    stamp = "%m%d%H%M%S"
    tail = end.astimezone().strftime(stamp) if end is not None else "recording"
    head = start.astimezone().strftime(stamp)
    return f"RR-{mhz_text(center_hz)}MHz-{head}-{tail}.{extension}"


@dataclass(frozen=True)
class ReproSettings:
    """What the user asked for. Persisted; see `core/settings.py`."""

    enabled: bool = False
    hang_s: float = DEFAULT_HANG_S
    max_clip_s: float = DEFAULT_MAX_CLIP_S
    max_session_s: float = DEFAULT_MAX_SESSION_S
    # `mp3` or `wav`; anything else is read as the default rather than
    # raising, because this arrives from a settings file that may have been
    # written by a different version.
    file_format: str = FORMAT_MP3

    @property
    def format(self) -> str:
        """The format to write, whatever the settings file said."""
        wanted = str(self.file_format).lstrip(".").lower()
        return wanted if wanted in FORMATS else FORMAT_MP3


@dataclass(frozen=True)
class CallNote:
    """The trunked call a block of audio belongs to, as its control channel said.

    A trunked system has no station. It hands each call whichever frequency
    is free, so what a recording of one is *of* is the talkgroup. A call on
    another talkgroup closes the open recording and starts the next, so one
    file holds one conversation - a call and the replies to it - and nothing
    else, and the screen listing recordings can say whose it is.

    The fields go into the notes at the start of every transmission, as a
    `call` event. `system` goes into the first line, because a talkgroup's
    number means something only within the system that numbered it, and a
    list of names for them is keyed by that.
    """

    talkgroup: int
    radio: int | None = None
    frequency_hz: int = 0
    phase: int = 1
    slot: int | None = None
    emergency: bool = False
    system: Mapping[str, Any] = field(default_factory=dict, compare=False)
    # What the user calls the talkgroup (`core/talkgroups.py`), or "" for a
    # talkgroup with no name. The system never sends one, so this is the
    # user's word at the time of the call, written down beside the number.
    name: str = ""
    # "" for a P25 call, whose `phase` says how it was carried; "dmr" for a
    # DMR channel played on the listening screen, which has no phase and
    # carries a colour code instead. `alias` is the talker alias a DMR radio
    # sends, where one did: text its owner typed in, kept as a label.
    mode: str = ""
    colour_code: int | None = None
    alias: str = ""

    def fields(self) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "talkgroup": int(self.talkgroup),
            "radio": None if self.radio is None else int(self.radio),
            "frequency_hz": int(self.frequency_hz),
        }
        if self.mode:
            fields["mode"] = self.mode
            fields["colour_code"] = (
                None if self.colour_code is None else int(self.colour_code)
            )
        else:
            fields["phase"] = int(self.phase)
        fields["slot"] = None if self.slot is None else int(self.slot)
        fields["emergency"] = bool(self.emergency)
        if self.name:
            fields["name"] = self.name
        if self.alias:
            fields["alias"] = self.alias
        return fields


@dataclass(frozen=True)
class _Heard:
    """What arrived with one block, besides the audio.

    Everything a recording's notes may have to record a change of. `gate` is
    the squelch - None where there is none - and the rest is what the
    receiver knew about the station at that block.
    """

    gate: bool | None
    station: str
    pi: int | None
    genre: str
    text: str
    # The station's song in labelled fields, where the signal carries them -
    # HD Radio's Program Service Data - and blank where it does not.
    artist: str = ""
    title: str = ""
    album: str = ""
    # Which signal is doing the naming: `sessionlog.SOURCE_RDS` or `_HD`.
    source: str = ""
    # The trunked call being played, or None - between calls, and anywhere
    # that is not a trunked system.
    call: CallNote | None = None

    @property
    def song(self) -> tuple[str, str, str]:
        return (self.artist, self.title, self.album)


# What `_note` compares the first block of a recording against, so that the
# first block's state is always written down. None is a legitimate squelch
# reading, which is why it cannot be the sentinel.
_UNSEEN = object()


@dataclass(frozen=True)
class ReproStatus:
    """What the recorder is doing, for a status line that tells the truth."""

    enabled: bool = False
    recording: bool = False
    clip_path: str | None = None
    clip_seconds: float = 0.0
    clips: int = 0
    session_seconds: float = 0.0
    session_remaining: float | None = None
    # The last settled RadioText the station sent - or, on HD Radio, the
    # artist and title it tagged, as one line. Reported so the screen can
    # show the station naming what it plays while it is being recorded -
    # which is also the visible sign that the notes beside the recording
    # have something in them worth cutting songs out of later.
    radio_text: str = ""
    # What the open recording's notes last called the station - on the
    # Trunked screen, the talkgroup - or nothing with no recording open.
    station: str = ""
    message: str | None = None


class _Recent:
    """The last couple of seconds of audio, for asking what it sounded like.

    Always two channels. A station that drops its pilot mid-recording would
    otherwise change the shape of what the verdict is read off, and at under
    two seconds the doubling costs nothing. Held as blocks and joined only
    when asked, so the push on every block is an append and not a copy.
    """

    def __init__(self, seconds: float = RECENT_S, rate: int = AUDIO_RATE) -> None:
        self.rate = int(rate)
        self.capacity = int(seconds * self.rate)
        self._blocks: deque[np.ndarray] = deque()
        self._frames = 0

    def push(self, audio: np.ndarray) -> None:
        block = np.asarray(audio, dtype=np.float32)
        if block.size == 0:
            return
        if block.ndim == 1:
            block = np.repeat(block[:, None], 2, axis=1)
        elif block.shape[1] == 1:
            block = np.repeat(block, 2, axis=1)
        elif block.shape[1] > 2:
            block = block[:, :2]
        self._blocks.append(block)
        self._frames += block.shape[0]
        while self._blocks and self._frames - self._blocks[0].shape[0] >= self.capacity:
            self._frames -= self._blocks.popleft().shape[0]

    def tail(self, seconds: float) -> np.ndarray:
        """The last `seconds` of audio, as one `(frames, 2)` array.

        Whatever of it is held: a caller asking for more than there is gets
        what there is, and decides for itself whether that is enough.
        """
        wanted = min(int(seconds * self.rate), self._frames)
        if wanted <= 0:
            return np.zeros((0, 2), dtype=np.float32)
        taken: list[np.ndarray] = []
        have = 0
        for block in reversed(self._blocks):
            taken.append(block)
            have += block.shape[0]
            if have >= wanted:
                break
        return np.concatenate(list(reversed(taken)), axis=0)[-wanted:]

    def clear(self) -> None:
        self._blocks.clear()
        self._frames = 0

    @property
    def seconds(self) -> float:
        return self._frames / self.rate


class ReproRadio:
    """The whole feature: one object, fed one block at a time.

    Owns its recorders, and touches no device and no Qt. The clock is
    injected so a four-hour session cap can be tested in a millisecond, the
    same bargain `scan/monitor.py` made.
    """

    def __init__(
        self,
        folder: str | Path,
        settings: ReproSettings | None = None,
        limits: RecordingLimits | None = None,
        rate: int = AUDIO_RATE,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.folder = Path(folder)
        self.settings = settings or ReproSettings()
        self.limits = limits or RecordingLimits()
        self.rate = int(rate)
        self._clock = clock

        self._session_started: float | None = None
        self._message: str | None = None
        self._finished = False
        self._center_hz: float | None = None
        self._last_fed = 0.0
        self._radio_text = ""

        # Clips
        self._clip: Mp3Recorder | None = None
        self._clip_started_wall = datetime.now(UTC)
        self._clip_center_hz = 0.0
        # The format each open recording was started in. Kept per recording
        # rather than read from the settings when it closes, because the
        # drop-down can be moved while a file is open and a `.wav` name over
        # a stream of MP3 frames is a file nothing will play.
        self._clip_extension = FORMAT_MP3
        self._clip_open_until = 0.0
        self._clip_signal_s = 0.0
        self._clips = 0
        # The talkgroup the open recording is of, on a trunked system; None
        # anywhere else. See `CallNote`.
        self._clip_talkgroup: int | None = None
        # The notes beside the open recording, and the last state of each
        # thing they record a change of, so a change is written once.
        self._log: SessionLog | None = None
        self._noted_gate: object = _UNSEEN
        self._noted_call: CallNote | None = None
        self._noted_text = ""
        self._noted_song: tuple[str, str, str] = ("", "", "")
        self._noted_station: tuple[str, int | None, str, str] = ("", None, "", "")

        # What the audio sounds like
        self._recent = _Recent(RECENT_S, self.rate)
        self._last_verdict_at = 0.0

    # -- what is written ---------------------------------------------------

    @property
    def _extension(self) -> str:
        return self.settings.format

    def _recorder(
        self, path: Path, channels: int, extension: str
    ) -> Mp3Recorder | AudioRecorder:
        """A recorder of the chosen format, with the same limits either way.

        The two share `record._Recorder`, so everything above this - the size
        cap, the disk guard, `seconds`, `stopped_reason`, the rename when the
        file closes - is one implementation and not two.
        """
        if extension == FORMAT_WAV:
            return AudioRecorder(path, self.rate, self.limits, channels=channels)
        return Mp3Recorder(path, self.rate, self.limits, channels=channels)

    # -- clock -------------------------------------------------------------

    def _now(self) -> float:
        return float(self._clock()) if self._clock is not None else time.monotonic()

    def _wall(self) -> datetime:
        """Wall time for a filename.

        Taken from the injected clock where there is one, so a test's timeline
        and the names of the files it produces are the same timeline.
        """
        if self._clock is None:
            return datetime.now(UTC)
        return datetime.fromtimestamp(self._now(), UTC)

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> ReproStatus:
        """Begin a session. Restarting one that ran out resets its clock."""
        if self._extension == FORMAT_MP3 and not encode.available():
            # WAV needs nothing that is not in the standard library, so this
            # is a refusal of one format rather than of the feature.
            self._message = encode.unavailable_reason()
            self.settings = replace(self.settings, enabled=False)
            return self.status
        self._session_started = self._now()
        self._last_fed = self._session_started
        self._finished = False
        self._message = None
        self.settings = replace(self.settings, enabled=True)
        return self.status

    def stop(
        self, reason: str | None = None, *, ended: str = sessionlog.ENDED_STOPPED
    ) -> ReproStatus:
        """End the session, closing and naming what is still open.

        `ended` is what the open recording's notes are told - the user
        stopping it is the default, and a cap or a failed recorder says so.
        """
        self._close_clip(ended)
        self.settings = replace(self.settings, enabled=False)
        self._session_started = None
        self._radio_text = ""
        self._recent.clear()
        if reason:
            self._message = reason
        return self.status

    def interrupt(self, gap_s: float | None = None) -> None:
        """The radio moved, or something else took it. Close what was open.

        A file whose name says one frequency must not contain another, so the
        recording is closed here rather than allowed to run across the break.
        The audio held for the verdict goes too, because a reading taken
        across the break would be half of one frequency and half of another.

        `gap_s` is how long the audio stopped arriving for, where that is what
        happened; None means the frequency changed under a running feed. The
        difference goes into the recording's notes, because an extractor
        joining consecutive recordings into one session needs to know
        whether anything came between them.
        """
        if gap_s is not None and self._log is not None:
            self._log.write(
                sessionlog.GAP, self._clip_frames, seconds=round(gap_s, 3)
            )
        self._close_clip(
            sessionlog.ENDED_RETUNED if gap_s is None else sessionlog.ENDED_INTERRUPTED
        )
        self._radio_text = ""
        self._recent.clear()
        self._last_verdict_at = 0.0

    # -- the block ---------------------------------------------------------

    def feed(
        self,
        audio: np.ndarray,
        *,
        squelch_open: bool | None,
        center_hz: float,
        station: str = "",
        radio_text: str = "",
        genre: str = "",
        pi: int | None = None,
        mode: str = "",
        bandwidth_hz: float = 0.0,
        artist: str = "",
        title: str = "",
        album: str = "",
        source: str = "",
        call: CallNote | None = None,
    ) -> None:
        """One block of audio, taken *before* volume and mute are applied.

        `squelch_open` of None means no squelch is set, which is the normal
        state on a broadcast band. That is treated as permanently open: the
        user asked to record this frequency, and the honest reading of "no
        squelch" is "nothing is gating this", not "record nothing".

        Everything after the audio and the squelch is only ever written down,
        into the notes beside the recording, and decides nothing here.
        `radio_text` should be the *settled* RadioText - `RdsState.text_steady`
        - because the notes are read later as data, and a message caught
        four characters at a time is a dozen messages that never existed.
        `artist`, `title` and `album` are the same thing said in labelled
        fields, which is what HD Radio sends instead of a text line; `source`
        says which of the two signals is speaking.

        `call` is the one exception to deciding nothing: on a trunked system
        it is what a recording is of, and a call on another talkgroup ends
        the open recording - see `CallNote`. It is None between calls, which
        changes nothing.
        """
        if not self.settings.enabled or self._session_started is None:
            return
        now = self._now()

        limit = self.settings.max_session_s
        if limit and now - self._session_started >= limit:
            self._finished = True
            self.stop(
                "Recording reached its session limit and stopped.",
                ended=sessionlog.ENDED_SESSION_LIMIT,
            )
            return

        # Asked of every block rather than only while a clip is open: a
        # retune during the hang would otherwise run one station's audio into
        # the next.
        moved = self._center_hz is not None and center_hz != self._center_hz
        # A gap in the audio means something else had the radio. What was open
        # belongs to before it.
        gap = now - self._last_fed
        self._last_fed = now
        if gap > FEED_GAP_S:
            self.interrupt(gap_s=gap)
        elif moved:
            self.interrupt()
        self._center_hz = center_hz
        if audio.size == 0:
            # Nothing to write, but a gate held open still holds the recording
            # open: the hang counts from the last moment the signal was there,
            # not from the last block that happened to carry audio. A trunked
            # call's decoder answers in bursts, and gives nothing at all for
            # the second and a half the radio waits after the voice before it
            # leaves - which would otherwise come off the reply window.
            if self._clip is not None and squelch_open is not False:
                self._clip_open_until = now + max(0.0, self.settings.hang_s)
            return

        heard = _Heard(
            squelch_open,
            station,
            pi,
            genre,
            radio_text,
            artist,
            title,
            album,
            source,
            call,
        )
        self._radio_text = radio_text or " - ".join(
            part for part in (artist.strip(), title.strip()) if part
        )
        if (
            call is not None
            and self._clip is not None
            and call.talkgroup != self._clip_talkgroup
        ):
            # Another talkgroup is another conversation, and another file -
            # even inside the hang, which is there for the reply. The audio
            # held for the verdict goes too, as at a retune: a reading taken
            # across the change would be half of each.
            self._close_clip(sessionlog.ENDED_TALKGROUP)
            self._recent.clear()
            self._last_verdict_at = 0.0
        self._recent.push(audio)
        self._service_clip(audio, heard, center_hz, now, mode, bandwidth_hz)
        if self._clip is not None:
            self._measure(now)

    # -- clips -------------------------------------------------------------

    def _service_clip(
        self,
        audio: np.ndarray,
        heard: _Heard,
        center_hz: float,
        now: float,
        mode: str,
        bandwidth_hz: float,
    ) -> None:
        gate_open = True if heard.gate is None else bool(heard.gate)
        if gate_open:
            self._clip_open_until = now + max(0.0, self.settings.hang_s)

        if self._clip is None:
            if not gate_open:
                return
            self._open_clip(center_hz, audio, heard, mode, bandwidth_hz)
            if self._clip is None:
                return
            # ...and then fall through, so the block that opened the file is
            # written into it. Returning here dropped the first block of every
            # recording, which is a fraction of a second of somebody starting
            # to speak - and, for a recording closed straight away, left a
            # file with nothing in it at all.

        # Noted before the block is written, because whatever changed did so
        # at the start of this block and not at the end of it.
        self._note(heard)
        if gate_open:
            self._clip_signal_s += audio.shape[0] / self.rate
        self._clip.write(audio)
        if not self._clip.active:
            # The recorder stopped itself, which now only ever means the size
            # cap or the disk - the time cap is enforced here, where the
            # difference between "roll over to the next file" and "something
            # is wrong" is known.
            self._message = self._clip.stopped_reason
            self._finish_clip(sessionlog.ENDED_RECORDER)
            self.stop(ended=sessionlog.ENDED_RECORDER)
            return
        if self._clip.seconds >= self.settings.max_clip_s:
            self._finish_clip(sessionlog.ENDED_CLIP_LIMIT)
            if now < self._clip_open_until:
                self._open_clip(center_hz, audio, heard, mode, bandwidth_hz)
            return
        if now >= self._clip_open_until:
            self._finish_clip(sessionlog.ENDED_SQUELCH)

    def _open_clip(
        self,
        center_hz: float,
        audio: np.ndarray,
        heard: _Heard,
        mode: str,
        bandwidth_hz: float,
    ) -> None:
        started = self._wall()
        channels = 2 if audio.ndim > 1 and audio.shape[1] > 1 else 1
        extension = self._extension
        path = self.folder / clip_name(center_hz, started, extension=extension)
        recorder = self._recorder(path, channels, extension).start()
        if not recorder.active:
            self._message = recorder.stopped_reason
            self.stop(ended=sessionlog.ENDED_RECORDER)
            return
        self._clip = recorder
        self._clip_signal_s = 0.0
        self._clip_started_wall = started
        self._clip_center_hz = center_hz
        self._clip_extension = extension
        self._clip_talkgroup = None if heard.call is None else heard.call.talkgroup
        # The notes. What is known about the station at this instant goes in
        # the first line; anything that changes after it is an event.
        self._noted_gate = _UNSEEN
        self._noted_call = None
        self._noted_text = ""
        self._noted_song = ("", "", "")
        self._noted_station = (heard.station, heard.pi, heard.genre, heard.source)
        header: dict[str, Any] = {
            "format": extension,
            "rate": self.rate,
            "channels": channels,
            "center_hz": float(center_hz),
            "mode": mode,
            "bandwidth_hz": float(bandwidth_hz),
            "started": started.astimezone().isoformat(timespec="seconds"),
            "station": heard.station,
            "pi": heard.pi,
            "genre": heard.genre,
            "source": heard.source,
            "settings": {
                "hang_s": self.settings.hang_s,
                "max_clip_s": self.settings.max_clip_s,
                "max_session_s": self.settings.max_session_s,
            },
        }
        if heard.call is not None:
            header["system"] = dict(heard.call.system)
        self._log = SessionLog(sessionlog.log_path(path), self.rate).start(header)

    @property
    def _clip_frames(self) -> int:
        """Where the open recording has got to, in the notes' time base."""
        return 0 if self._clip is None else int(self._clip.frames_written)

    def _note(self, heard: _Heard) -> None:
        """Write down whatever changed since the last block."""
        log = self._log
        if log is None:
            return
        at = self._clip_frames
        if heard.gate != self._noted_gate:
            self._noted_gate = heard.gate
            log.write(sessionlog.SQUELCH, at, open=heard.gate)
        if heard.call != self._noted_call:
            # Forgotten between calls, so the next call is written down even
            # when it is the same radio again on the same talkgroup.
            self._noted_call = heard.call
            if heard.call is not None:
                log.write(sessionlog.CALL, at, **heard.call.fields())
        if heard.text != self._noted_text:
            self._noted_text = heard.text
            log.write(sessionlog.TEXT, at, text=heard.text)
        if heard.song != self._noted_song:
            self._noted_song = heard.song
            log.write(
                sessionlog.SONG,
                at,
                artist=heard.artist,
                title=heard.title,
                album=heard.album,
            )
        station = (heard.station, heard.pi, heard.genre, heard.source)
        if station != self._noted_station:
            self._noted_station = station
            log.write(
                sessionlog.STATION,
                at,
                station=heard.station,
                pi=heard.pi,
                genre=heard.genre,
                source=heard.source,
            )

    def _close_clip(self, ended: str) -> None:
        if self._clip is not None:
            self._finish_clip(ended)

    def _finish_clip(self, ended: str) -> None:
        """Close the file and give it its end time.

        A recording with too little signal in it is deleted rather than left
        as a two-second file: a folder of those is how an unattended session
        on a noisy channel becomes unreadable. Its notes go with it.
        """
        recorder, self._clip = self._clip, None
        log, self._log = self._log, None
        if recorder is None:
            return
        recorder.stop()
        if self._clip_signal_s < MIN_SIGNAL_S:
            recorder.path.unlink(missing_ok=True)
            if log is not None:
                log.delete()
            return
        if log is not None:
            log.end(int(recorder.frames_written), ended)
        final = free_path(
            recorder.path.with_name(
                clip_name(
                    self._clip_center_hz,
                    self._clip_started_wall,
                    self._wall(),
                    extension=self._clip_extension,
                )
            )
        )
        self._clips += 1
        try:
            recorder.path.replace(final)
        except OSError:
            # The recording is on disk under its in-progress name, which is
            # still a playable file that says where and when it started. That
            # is a much better outcome than losing it over a rename - and the
            # notes keep the same name, so the two stay a pair.
            self._message = f"Could not rename {recorder.path.name}."
            return
        if log is not None:
            log.rename(sessionlog.log_path(final))
            if log.failed:
                self._message = (
                    f"The notes for {final.name} could not be written in full."
                )

    # -- what the audio sounds like ---------------------------------------

    def _measure(self, now: float) -> None:
        """One reading of what the audio sounds like, into the notes."""
        if now - self._last_verdict_at < VERDICT_EVERY_S:
            return
        clip = self._recent.tail(VERDICT_WINDOW_S)
        if clip.shape[0] < int(voice.MIN_SECONDS * self.rate):
            return
        self._last_verdict_at = now
        verdict = voice.classify(clip, float(self.rate))
        if self._log is not None:
            # At the end of the window, which is the block just written.
            self._log.write(
                sessionlog.VERDICT,
                self._clip_frames,
                kind=verdict.kind,
                conf=round(float(verdict.confidence), 2),
                db=round(float(verdict.features.level_dbfs), 1),
            )

    # -- reporting ---------------------------------------------------------

    @property
    def status(self) -> ReproStatus:
        now = self._now()
        elapsed = now - self._session_started if self._session_started else 0.0
        limit = self.settings.max_session_s
        return ReproStatus(
            enabled=self.settings.enabled,
            recording=self._clip is not None,
            clip_path=None if self._clip is None else str(self._clip.path),
            clip_seconds=0.0 if self._clip is None else self._clip.seconds,
            clips=self._clips,
            session_seconds=elapsed,
            session_remaining=max(0.0, limit - elapsed) if limit else None,
            radio_text=self._radio_text,
            station="" if self._clip is None else self._noted_station[0],
            message=self._message,
        )

    @property
    def finished(self) -> bool:
        """Whether the session ended by reaching its own limit."""
        return self._finished


def free_path(path: Path) -> Path:
    """`path`, or the first numbered variant of it that does not exist.

    Two recordings can legitimately want one name - a station whose clock puts
    two clips in the same second - and overwriting one of them silently is how
    an unattended session loses a recording nobody knows was made.
    """
    if not path.exists():
        return path
    for number in range(2, 100):
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path


__all__ = [
    "CLIP_LIMIT_CHOICES",
    "FORMATS",
    "FORMAT_CHOICES",
    "FORMAT_MP3",
    "FORMAT_WAV",
    "SESSION_LIMIT_CHOICES",
    "CallNote",
    "DEFAULT_HANG_S",
    "DEFAULT_MAX_CLIP_S",
    "DEFAULT_MAX_SESSION_S",
    "FEED_GAP_S",
    "MIN_SIGNAL_S",
    "VERDICT_EVERY_S",
    "VERDICT_WINDOW_S",
    "ReproRadio",
    "ReproSettings",
    "ReproStatus",
    "clip_name",
    "free_path",
    "mhz_text",
]
