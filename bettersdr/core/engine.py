"""The radio engine: everything between the dongle and the screen.

This owns the second of the three threads. The reader thread fills a ring
buffer; this drains it, demodulates to audio, measures a spectrum, and drops
the result into a single-slot mailbox. The GUI thread reads that mailbox on a
timer and never blocks, never queues, and never touches the device.

Keeping the engine out of `ui/` is deliberate: `listen.py` proves the audio
path with no Qt loaded at all, so an audio fault and a UI fault stay
distinguishable. The GUI is a view onto this, not the owner of it.
"""

from __future__ import annotations

import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from ..audio import sessionlog
from ..audio.output import AudioSink
from ..audio.record import (
    AudioRecorder,
    IqRecorder,
    RecordingLimits,
    timestamped_name,
)
from ..audio.repro import CallNote, ReproRadio, ReproSettings, ReproStatus
from ..decode import dmrvoice, hdradio
from ..decode.adsb import (
    FREQUENCY_HZ as ADSB_FREQUENCY_HZ,
)
from ..decode.adsb import (
    MIN_SAMPLE_RATE_HZ as ADSB_MIN_SAMPLE_RATE_HZ,
)
from ..decode.adsb import (
    AdsbReceiver,
    AdsbState,
)
from ..decode.dmr import DmrWatch
from ..decode.dmrvoice import DmrStatus, SlotRule
from ..decode.hdradio import (
    OCCUPIED_BANDWIDTH_HZ as HD_BANDWIDTH_HZ,
)
from ..decode.hdradio import (
    SAMPLE_RATE_HZ as HD_SAMPLE_RATE_HZ,
)
from ..decode.hdradio import (
    HdRadio,
    HdState,
)
from ..decode.p25 import (
    CHANNEL_RATE_HZ as P25_CHANNEL_RATE_HZ,
)
from ..decode.p25 import (
    MFID_STANDARD,
    OP_GRP_V_CH_GRANT,
    OP_GRP_V_CH_GRANT_UPDT,
    OP_GRP_V_CH_GRANT_UPDT_EXP,
    Call,
    ControlHunt,
    ControlWatch,
    P25Receiver,
    P25State,
    Tsbk,
)
from ..decode.p25follow import (
    DECODER,
    MOVED,
    VOICE_FLOOR,
    Follower,
    FollowPrefs,
    Outcome,
    Target,
)
from ..decode.p25voice import (
    PHASE_1,
    PHASE_2,
    VoiceChannel,
    VoiceDecoder,
    VoiceSetup,
    VoiceState,
)
from ..decode.pager import (
    MIN_IF_RATE_HZ as PAGER_MIN_IF_RATE_HZ,
)
from ..decode.pager import (
    PagerReceiver,
    PagerState,
)
from ..decode.rds import MIN_IF_RATE_HZ, RdsReceiver, RdsState
from ..dsp import convert, demod
from ..dsp.chain import AudioChain, FrontEnd
from ..dsp.correct import FrequencyShifter
from ..dsp.denoise import SpectralNoiseReduction
from ..dsp.filters import DEFAULT_TAPS_PER_PHASE, Deemphasis
from ..dsp.psd import DEFAULT_FFT_SIZE, WINDOWS, Spectrum
from ..dsp.stereo import MIN_MPX_RATE_HZ, StereoDecoder
from ..scan import voice
from ..scan.classifier import Signal
from ..scan.detector import DEFAULT_THRESHOLD_DB
from ..scan.monitor import (
    DEFAULT_AUDITION_S,
    HOLDING,
    Monitor,
    MonitorState,
    Watched,
)
from ..scan.sweeper import (
    DEFAULT_PASSES,
    DEFAULT_SETTLE_S,
    TUNE_OFFSET_HZ,
    Sweeper,
    SweepProgress,
    SweepRange,
    SweepResult,
)
from .device import DEFAULT_SAMPLE_RATE, Device
from .frontend import GainChoice, choose_gain, safe_center_hz, safe_sample_rate
from .reader import GAPLESS_BYTES, Reader, read_bytes_for

# How much of the ring to take per pass. 64 KB is ~14 ms at 2.4 MS/s, which
# keeps the meter and spectrum responsive without making the loop spin.
DSP_BLOCK_BYTES = 65_536
# As with the reader's read size, what matters is the span of time a block
# covers rather than its size in bytes. 64 KB is 14 ms at 2.4 MS/s and 137 ms
# at 240 kS/s, and handing the audio sink 137 ms of audio at a time - against
# a 150 ms target buffer - underruns on every block.
DSP_BLOCK_SECONDS = DSP_BLOCK_BYTES / 2 / 2_400_000


def dsp_block_bytes_for(sample_rate_hz: float) -> int:
    raw = int(sample_rate_hz * 2 * DSP_BLOCK_SECONDS)
    return max(4_096, (raw // 512) * 512)
# Spectrum frames per second. Deliberately above the 30 Hz display rate so the
# GUI never waits on a frame, and far below the block rate so we do not compute
# frames nobody will look at.
SPECTRUM_HZ = 45.0
# How often the aircraft list is republished while ADS-B is running. Far
# slower than the spectrum on purpose: an aircraft reports about twice a
# second, so a faster rate only re-sorts a list that has not changed.
ADSB_UPDATE_HZ = 5.0
# The window a trunked session reads its control channel through. The P25
# receiver wants a whole multiple of its 48 kHz channel rate, and the
# narrowest window the app uses is also the cheapest for a channel 12.5 kHz
# wide: 2.9% of a core, against 14.7% at 2.4 MS/s.
TRUNK_SAMPLE_RATE_HZ = 240_000
# How often what the control channel has said is republished. Same reasoning
# as the aircraft list: a call's grant repeats every 0.3 s, so a faster rate
# only rebuilds a list that has not changed.
TRUNK_UPDATE_HZ = 5.0
# How many raw control messages travel with each update, for the log an
# Expert can open. The busier local system sends about forty a second, so
# this is several seconds of them - enough for a view polling at 5 Hz to
# collect every one without the engine keeping a history of its own.
TRUNK_LOG_LENGTH = 200
# How wide a trunked voice channel is, for a recording's notes. Every voice
# channel either local system has granted is on a 12.5 kHz plan.
TRUNK_CHANNEL_HZ = 12_500.0
# The messages that announce or repeat a group call - the ones worth asking
# the follower about the moment they arrive, rather than at the next publish.
_GRANTS = frozenset(
    {OP_GRP_V_CH_GRANT, OP_GRP_V_CH_GRANT_UPDT, OP_GRP_V_CH_GRANT_UPDT_EXP}
)
# How long an HD Radio session waits for the digital signal before handing
# the station back to the analog receiver. Acquisition was measured at 5.5 s
# on a strong local station, so this is twice that with margin: long enough
# that a station which does carry HD is never abandoned mid-search, short
# enough that leaving the switch on over a station which does not costs a few
# seconds of quiet rather than a radio that is silent until somebody works
# out why.
HD_ACQUIRE_TIMEOUT_S = 12.0
# What a block produces when the radio is doing something that is not
# listening. Shared rather than allocated per block, and shaped so the
# recorders can be handed it without a special case.
_NO_AUDIO = np.zeros(0, dtype=np.float32)


class Mailbox[T]:
    """A single slot where the newest value wins.

    Not a queue on purpose. If the GUI stalls for a moment we want it to
    resume with the current picture, not to work through a backlog of stale
    ones - dropping frames is the correct behaviour for a display.
    """

    def __init__(self) -> None:
        self._value: T | None = None
        self._lock = threading.Lock()

    def put(self, value: T) -> None:
        with self._lock:
            self._value = value

    def peek(self) -> T | None:
        """The latest value, left in place."""
        with self._lock:
            return self._value


@dataclass(frozen=True)
class DisplayFrame:
    """One update for the GUI. Immutable, so it can cross threads freely."""

    spectrum_db: np.ndarray
    center_hz: float
    sample_rate: float
    bin_width_hz: float
    channel_power_dbfs: float
    bandwidth_hz: float
    squelch_open: bool | None
    audio_latency_s: float
    underruns: int
    ring_overruns: int
    # How much the AGC is currently adding. Worth showing rather than hiding:
    # an AGC winding 40 dB of gain into a channel is the explanation for why
    # the noise got louder when the signal went away.
    agc_gain_db: float = 0.0
    # What the station says about itself, where it says anything. None
    # means nothing is listening for it - a mode other than broadcast FM,
    # or the feature switched off - which is a different thing from a
    # station that carries no RDS, and the view says so differently.
    rds: RdsState | None = None
    # The digital programme, where one is being decoded. None means no HD
    # session is running, which is a different thing from a session that has
    # not found the signal yet - that one is running with `synced` false, and
    # the screen says so differently.
    hd: HdState | None = None
    # The pager traffic on this channel, where anything is listening for it.
    # None means nothing is - a mode or a channel too wide to carry pager
    # data, or the feature switched off - which is a different thing from a
    # quiet channel, and the screen says so differently. Both protocols are
    # in here: which one the channel carries is the receiver's finding.
    pager: PagerState | None = None
    # The trunked system whose control channel is being listened to, where
    # the channel has been recognised as one (`p25.ControlWatch`). None means
    # it has not - a channel that is not one, one not yet looked at, or a
    # mode that is never one - and the screen shows nothing at all.
    p25: P25State | None = None
    # The DMR channel being listened to, where the channel has been
    # recognised as one (`dmr.DmrWatch`), and how its voice is being played.
    # None means it has not, and the screen says nothing about DMR at all.
    dmr: DmrStatus | None = None
    # Whether what just went to the sound card was two different channels.
    # Reported from the audio rather than from the pilot on purpose: audio
    # noise reduction mixes down, so a pilot-only flag would light the
    # indicator while both ears heard the same thing.
    stereo: bool = False
    # How much of the difference channel survived the blend, 0 to 1. 1.0 when
    # nothing is being blended away and when nothing is decoding stereo at
    # all, so a screen can show the number only when it is below 1 and say
    # nothing the rest of the time.
    stereo_blend: float = 1.0

    def frequencies(self) -> np.ndarray:
        """Absolute frequency of each bin, low to high."""
        bins = self.spectrum_db.size
        return self.center_hz + (np.arange(bins) - bins // 2) * self.bin_width_hz


@dataclass(frozen=True)
class ScanUpdate:
    """One update from a scan in progress, or the finished article.

    Carries the list found so far as well as the progress, so the discovery
    screen fills in as the sweep moves rather than staying empty until the end.
    `result` is set only on the last update.
    """

    progress: SweepProgress
    signals: tuple[Signal, ...]
    result: SweepResult | None = None

    @property
    def complete(self) -> bool:
        return self.result is not None


@dataclass(frozen=True)
class TrunkUpdate:
    """What a trunked session has read, and where it is reading it.

    `listening_hz` is the control channel being read now, which is not always
    the one that was asked for: a system moves its control channel, and the
    session follows it to the alternatives the system itself has named -
    `hops` counts how often. `log` is the most recent control messages,
    oldest first.

    The rest is the voice. `following` is the call the radio has left the
    control channel to play, if any - while it is set, nothing new is being
    read, which the page has to say. `outcome` is how the last one ended,
    `voice` the decoder's own account of itself, and `prefs` the choices the
    session is acting on, echoed so the page can tell whether its newest
    ones have arrived. `voice_error` is why following stopped by itself.
    `regaining` is the moment after a call, when the radio is back on the
    control channel and has not heard it yet - not a channel lost.
    `why` is, for each call on the list, the follower's reason for it not
    being the one playing - a `p25follow.WHY_*` word - worked out here,
    because the follower belongs to the DSP thread and the page may not ask
    it anything.
    """

    state: P25State
    requested_hz: int
    listening_hz: int
    hops: int = 0
    log: tuple[Tsbk, ...] = ()
    following: Target | None = None
    outcome: Outcome | None = None
    voice: VoiceState | None = None
    prefs: FollowPrefs = FollowPrefs()
    voice_error: str = ""
    why: tuple[tuple[tuple[str, int], str], ...] = ()
    regaining: bool = False

    def why_not(self, call: Call) -> str | None:
        """The follower's word for `call`, or None if it was not on the list."""
        for key, why in self.why:
            if key == call.key:
                return why
        return None


@dataclass(frozen=True)
class RecordingStatus:
    """What the recorders are doing, for a status line that tells the truth."""

    audio_seconds: float = 0.0
    audio_path: str | None = None
    iq_seconds: float = 0.0
    iq_path: str | None = None
    message: str | None = None

    @property
    def active(self) -> bool:
        return self.audio_path is not None or self.iq_path is not None


class _Capture:
    """A one-shot request for raw IQ, filled by the DSP thread.

    The calibration assistant needs a block of samples that nothing has
    touched, and the DSP thread is the only place they exist. Rather than give
    another thread a way in, the request is left here and collected on the way
    past.
    """

    def __init__(self, samples: int) -> None:
        self.wanted = int(samples)
        self.blocks: list[np.ndarray] = []
        self.done = threading.Event()
        self.collected = 0

    def feed(self, iq: np.ndarray) -> None:
        take = min(iq.size, self.wanted - self.collected)
        if take > 0:
            self.blocks.append(iq[:take].copy())
            self.collected += take
        if self.collected >= self.wanted:
            self.done.set()

    def result(self) -> np.ndarray:
        if not self.blocks:
            return np.zeros(0, dtype=np.complex64)
        return np.concatenate(self.blocks)


class _ReaderSource:
    """Presents the reader thread to a sweeper as something tunable.

    Retuning has to be ordered against the sample stream, which is the whole
    reason the reader takes commands rather than exposing the device: the
    command runs between two reads, so once it has run every byte that arrives
    afterwards is on the new frequency. What is already in the ring is not, and
    is dropped - measuring the previous step's spectrum at this step's
    frequency would put signals in the wrong place, which is the one mistake a
    scanner must not make.
    """

    def __init__(self, reader: Reader, settle_s: float = DEFAULT_SETTLE_S) -> None:
        self.reader = reader
        self.settle_s = float(settle_s)

    def tune(self, hz: int) -> None:
        retuned = threading.Event()

        def command(device: Device) -> None:
            device.center_freq = int(hz)
            device.reset_buffer()
            retuned.set()

        self.reader.submit(command)
        retuned.wait(timeout=1.0)
        if self.settle_s > 0:
            # The tuner's PLL is still moving for a moment after the register
            # write, so these samples are neither one frequency nor the other.
            time.sleep(self.settle_s)
        self.reader.ring.clear()

    def read(self, samples: int) -> np.ndarray | None:
        raw = self.reader.ring.read(samples * 2, timeout=2.0)
        return None if raw is None else convert.to_complex(raw)


class Engine:
    """Owns the device, both worker threads, and the audio sink."""

    def __init__(
        self,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        fft_size: int = DEFAULT_FFT_SIZE,
        audio_device: int | str | None = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.audio_device = audio_device

        self.device: Device | None = None
        self.reader: Reader | None = None
        self.sink: AudioSink | None = None
        self.gain: GainChoice | None = None
        # The settings this tuner offers, read once while the device is still
        # ours and kept here afterwards. A gain control that steps by a fixed
        # number of dB spends most of its presses asking for a value
        # librtlsdr rounds back to the one already in effect, so the view
        # needs the list - and the device belongs to the reader thread from
        # the moment it starts, which is why this is read rather than asked
        # for later.
        self.gains_db: tuple[float, ...] = ()
        self.last_error: str | None = None

        self.center_hz = 98_500_000
        self.mode = "wfm"
        self.volume = 0.5
        self.squelch_dbfs: float | None = None
        self.ppm = 0
        # "auto" means whatever the mode says, which is 75 microseconds for
        # broadcast FM and nothing for the rest. Only an Expert user has a
        # reason to override it, and only one of them - 50 microseconds
        # outside the Americas - is ever the right answer.
        self.deemphasis_us: float | str | None = "auto"
        self.if_noise_reduction = False
        self.if_reduction_db = 12.0
        # Taps per polyphase branch in the channel filter - SDR#'s "filter
        # order". The default is right for 8-bit data; raising it is for
        # pushing a strong neighbour off a weak channel.
        self.filter_taps = DEFAULT_TAPS_PER_PHASE
        # Costs 2.4% of a core and only runs on broadcast FM, so it is on
        # by default: a station's own name is the single most useful thing
        # this app can put on the screen.
        self.rds_enabled = True
        self._rds: RdsReceiver | None = None
        # Pager traffic, on the same tap. On by default for the same reason
        # RDS is: it costs 2% of a core for POCSAG and FLEX together, it
        # only attaches on a two-way FM channel narrow enough to be one, and
        # a beginner who tunes across a paging transmitter has no way of
        # knowing to go and switch it on.
        self.pager_enabled = True
        self._pager: PagerReceiver | None = None
        # Whether the reader is streaming gaplessly for it. FLEX slices a
        # 1.76 s frame from one anchor, and the gap between two block reads
        # shifts every symbol after it: measured on 929.6125 MHz, block reads
        # gave 2-4% of codewords intact and the stream gave 81-100%. Same
        # mechanism as HD Radio, fenced the same way - every excursion that
        # borrows the radio puts it back to block reads first. Asked for
        # only once a frame has been read on the channel, because a stream
        # restart is longer than the jitter buffer: a retune on the stream
        # measured two audio underruns against none on block reads, and
        # every walkie-talkie and weather channel would otherwise pay that
        # for a decoder that finds nothing there. The sync hunter finds
        # frames through the gaps - the first live run read two in ten
        # seconds - so the stream arrives a frame or two late and not never.
        self._pager_stream = False
        # Whether the channel being listened to is a trunked system's control
        # channel: a look at it every couple of seconds while it is not known
        # to be one, and a reading of it once it is. Attached on the same
        # narrow FM channels as the pager decoder, and it earns the same
        # stream the same way - by reading what it is for.
        self._p25_watch: ControlWatch | None = None
        # The same question for DMR, asked beside it on the same channels.
        # Once a channel is recognised, its voice is played by dsd-neo in
        # place of the buzz the demodulator makes of it: the decoder, the
        # channel cut out for it, which slot is heard, and whether its audio
        # is what the sound card is open for - the monitor's question again,
        # because a digital channel with nobody talking is silent.
        # `digital_voice_enabled` is the user's *Play digital voice* and
        # `dmr_slot` their choice of slot, None for whichever speaks first.
        self._dmr_watch: DmrWatch | None = None
        self.digital_voice_enabled = True
        self.dmr_slot: int | None = None
        self._dmr_voice: VoiceDecoder | None = None
        self._dmr_channel: VoiceChannel | None = None
        self._dmr_slots = SlotRule()
        self._dmr_audible = False
        # Why the decoder is not running where it was wanted. A start that
        # failed would fail again on the next block, so it is not retried
        # until something changes: a retune, the switch, or an install.
        self._dmr_error = ""
        self._dmr_refused = False
        # Decoders being shut down off the DSP thread: stopping a child
        # process can take a moment, and a retune should not wait for it.
        self._retiring: list[threading.Thread] = []
        # Broadcast FM has been stereo since 1961 and the difference channel
        # is right there in the multiplex, so this is on by default too. It
        # costs nothing on any other mode, where no decoder is attached.
        self.stereo_enabled = True
        # Whether to fade the difference channel out as a station weakens.
        # The difference channel sits where FM noise is worst, so on a fringe
        # station stereo is the loudest thing about it - but that is a
        # judgement about noise rather than a fact, so it is a switch.
        self.stereo_blend = True
        self._stereo: StereoDecoder | None = None
        self._stereo_out = False
        # Aircraft tracking is a place the radio *goes*, not a decoder hung
        # off the audio path: 1090 MHz has nothing to listen to and the
        # receiver needs the whole 2.4 MHz window. So it is shaped like a
        # scan - park the audio, remember where to come back to - rather than
        # like RDS.
        self._adsb: AdsbReceiver | None = None
        # HD Radio. Shaped like neither of the above: it is a decoder, like
        # RDS, but it needs its own window and it *replaces* the sound rather
        # than annotating it, like an excursion. The switch is a standing
        # wish rather than a command - it stays on across retunes and the
        # engine starts a session wherever one is possible - because a
        # listener who wants the digital programme wants it on every station
        # that has one, not on the one station they happened to press it on.
        self.hd_enabled = False
        self.hd_program = 0
        # Why the last session stopped, for a screen that has to explain a
        # switch that is on with nothing coming out of it.
        self.hd_message = ""
        self._hd: HdRadio | None = None
        self._hd_resume_rate: int | None = None
        self._hd_resume_offset = 0.0
        self._hd_acquired = False
        self._hd_started = 0.0
        # The station and programme the running decoder was started for, so
        # retuning to where we already are does not cost a restart.
        self._hd_key: tuple[int, int] | None = None
        # Set when a station has been given its 12 seconds and produced
        # nothing. Keeps the switch on - the next station may well carry HD -
        # while stopping this one from being retried forever.
        self._hd_gave_up = False

        # The two optional chains either side of the demodulator. Both are a
        # no-op until something is switched on; see `dsp/chain.py`.
        self.front = FrontEnd(float(sample_rate))
        self.audio = AudioChain(float(demod.AUDIO_RATE))
        self.audio.volume = self.volume
        # Nothing reaches the speakers until somebody asks to listen. The app
        # opens on Discover, pointed at whatever frequency it was left on,
        # and that is as likely to be hiss as a station - so playing at
        # launch means greeting the user with static from a screen that has
        # no volume control on it. `start_audio` lifts this once and never
        # puts it back: after that the radio goes on playing behind Discover
        # like any other screen, because by then it is what was chosen.
        self.muted = False
        self._silent = True
        self.audio.mute = True

        self.recording_dir = Path.home() / "BetterSDR Recordings"
        self.recording_limits = RecordingLimits()
        self._audio_recorder: AudioRecorder | None = None
        self._iq_recorder: IqRecorder | None = None
        self._recording_message: str | None = None
        # Unattended recordings go in the recordings directory itself, beside
        # the raw IQ captures the button makes. They used to have a folder of
        # their own, from when a manual audio recording lived at the root and
        # would have been buried among them; now the two kinds of file carry
        # different prefixes and sort into two blocks, and what is *derived*
        # from a recording - the songs, the re-cut audio - is what gets a
        # folder each. See Amendment 24 in docs/PLAN.md.
        self.repro_settings = ReproSettings()
        self._repro: ReproRadio | None = None
        # The Trunked screen's recorder: the same machine, a separate object.
        # Shared, it would be one switch on two screens, and turning it on to
        # record calls would leave it recording the station the listening
        # screen goes back to. It runs only inside a trunked session and ends
        # with it. What its notes call the station is the talkgroup last
        # played, held between calls so the quiet after one is not written
        # down as the station changing.
        self.trunk_repro_settings = ReproSettings()
        self._trunk_repro: ReproRadio | None = None
        self._trunk_record_station = ""
        # The user's names for the talkgroups of the system being read, for
        # the recorder's notes. Replaced whole, never changed in place, so the
        # DSP thread reads one complete table or the next.
        self._trunk_names: Mapping[int, str] = {}
        self._capture: _Capture | None = None

        self._block_bytes = dsp_block_bytes_for(sample_rate)
        self._carry = np.empty(0, dtype=np.complex64)
        self._spectrum = Spectrum(fft_size=fft_size, sample_rate=float(sample_rate))
        self._demod = demod.create(self.mode, float(sample_rate), volume=1.0)
        self._demod.clip = False
        # What the demodulator *would* be built as. Kept apart from the
        # object itself because an HD Radio session runs at a window no
        # demodulator can be built for, and a mode or bandwidth chosen during
        # one has to survive until the window comes back. See `_rebuild`.
        self._wanted_mode = self.mode
        self._wanted_bandwidth_hz = self._demod.bandwidth_hz
        self._apply_rds()
        self._apply_pager()
        self._apply_stereo()
        self._mailbox: Mailbox[DisplayFrame] = Mailbox()
        self._scan_mailbox: Mailbox[ScanUpdate] = Mailbox()
        self._adsb_mailbox: Mailbox[AdsbState] = Mailbox()
        self._monitor_mailbox: Mailbox[MonitorState] = Mailbox()
        self._commands: queue.Queue[Callable[[], None]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

        # Owned by the DSP thread once a scan starts. Listening and scanning
        # are the same thread taking turns, not two consumers of one ring:
        # two things draining the same buffer would each get half the samples.
        self._sweeper: Sweeper | None = None
        self._scan_source: _ReaderSource | None = None
        # The window to hand back. There is no frequency to hand back: a
        # sweep never moves `center_hz`, so it returns to whatever that says
        # when it ends - which is not where it started if somebody tuned
        # while it ran. See `_end_scan`.
        self._resume_rate: int | None = None
        # Held around the three windows a sweep, a monitor session and the
        # aircraft screen take and give back (`_resume_rate`,
        # `_monitor_resume_rate`, `_adsb_resume_rate`). The DSP thread lends
        # and returns them; `set_sample_rate`, on the GUI thread, rewrites
        # one while it is out. A card pressed before the sweep lets go of
        # the radio does exactly that, and without the lock the request can
        # land just after the hand-back and be lost, or leave a window
        # looking lent that nothing will ever return.
        self._loan_lock = threading.Lock()
        # A sweep may cover several stretches of dial at once, and each has
        # its own window width and its own gain - which are the two things
        # this app has measured to be per-band rather than per-session. Which
        # stretch the tuner is currently set up for, and what each of them
        # measured, so a three-pass sweep pays for the probe once per stretch
        # rather than once per pass.
        self._sweep_range_index: int | None = None
        self._sweep_gains: dict[int, GainChoice | None] = {}
        # Set the instant a scan is asked for, cleared when the sweep ends.
        # See `scanning` for why this is not just "is there a sweeper".
        self._scan_wanted = threading.Event()
        # The same again for aircraft tracking, for the same reason: a view
        # polling at 20 Hz must not see "not receiving" in the gap between
        # the request and the DSP thread acting on it.
        self._adsb_wanted = threading.Event()
        # Where the tuner is parked while it is on loan. Deliberately *not*
        # `center_hz`, which means the frequency the user is listening to -
        # see `_begin_adsb`.
        self._adsb_center_hz: int | None = None
        self._adsb_resume_rate: int | None = None
        self._adsb_published = 0.0

        # Trunked radio: the control channel of a P25 system. A place the
        # radio goes, like the aircraft screen, and shaped like it - with HD
        # Radio's one addition: the stream is gapless for the whole session,
        # because a control channel cannot be read through the gaps between
        # block reads at all (0 messages from 101 frames, measured off air).
        self._trunk: P25Receiver | None = None
        self._trunk_hunt: ControlHunt | None = None
        self._trunk_log: deque[Tsbk] = deque(maxlen=TRUNK_LOG_LENGTH)
        self._trunk_mailbox: Mailbox[TrunkUpdate] = Mailbox()
        self._trunk_wanted = threading.Event()
        # Where the tuner is parked, for the same reason as `_adsb_center_hz`.
        self._trunk_center_hz: int | None = None
        self._trunk_resume_rate: int | None = None
        self._trunk_resume_offset = 0.0
        self._trunk_published = 0.0
        # Set once the ring holds nothing but samples from where the session
        # is parked. See `_park_trunk` for why this is not optional.
        self._trunk_fence = threading.Event()
        # The voice: what the user has asked to hear, set from the GUI thread
        # as one frozen object so the DSP thread can never read half of it;
        # which call is being followed; the decoder process; the channel cut
        # out of the window for it; and whether the sound card is open for
        # it, which is the monitor's `_monitor_playing` question again.
        self._trunk_prefs = FollowPrefs()
        self._trunk_follow = Follower()
        self._trunk_voice: VoiceDecoder | None = None
        self._trunk_channel: VoiceChannel | None = None
        self._trunk_playing = False
        self._trunk_voice_error = ""
        # The choices that ran into `_trunk_voice_error`. Following stays off
        # until the user asks again - a new object - rather than retrying the
        # same failing start at every grant.
        self._trunk_refused: FollowPrefs | None = None

        # Monitoring: a sweep that never ends, with short excursions onto
        # whatever it finds busy. Shaped like the scan it is built out of -
        # it borrows the window, the tuner and the gain and gives all three
        # back - with one difference that changes the parking rule: it plays
        # audio while it is holding a channel. See `_monitor_step`.
        self._monitor: Monitor | None = None
        self._monitor_sweeper: Sweeper | None = None
        self._monitor_source: _ReaderSource | None = None
        self._monitor_wanted = threading.Event()
        # The listening screen's `center_hz` must not move for an excursion,
        # the same rule the sweep and the aircraft screen follow, so where the
        # tuner actually is lives here.
        self._monitor_center_hz: int | None = None
        # The window the session runs through, and the one to put back after.
        self._monitor_rate: int | None = None
        self._monitor_ranges: tuple[SweepRange, ...] = ()
        self._monitor_resume_rate: int | None = None
        self._monitor_threshold_db = DEFAULT_THRESHOLD_DB
        # The demodulator built for whatever channel is being listened to,
        # cached against what it was built for: a hold is thousands of blocks
        # through one filter, and rebuilding it per block would be the only
        # expensive thing in the loop.
        self._audition: demod.Demodulator | None = None
        self._audition_key: tuple[str, float, int] | None = None
        self._audition_shift: FrequencyShifter | None = None
        self._audition_audio: list[np.ndarray] = []
        self._audition_frames = 0
        # True while a held channel's audio is going to the sound card, which
        # is the one thing that unparks the sink during a monitor session.
        self._monitor_playing = False
        # Set while a gain measurement is queued on the reader thread, so two
        # callers asking at once produce one probe rather than two.
        self._gain_pending = threading.Event()
        # How many probes are actually in flight, which is a different
        # question from whether another one would be de-duplicated: the
        # excursion paths deliberately do not de-duplicate, so two can be
        # queued at once. A boolean cleared by the first of them unparked the
        # audio while the second was still running - measured at 5 to 12
        # underruns on the way back from the aircraft screen, and at none at
        # all on the same path without a view starting up beside it.
        self._probe_lock = threading.Lock()
        self._probes = 0
        # Whether audio is currently parked for the duration of one. See
        # `_run`; the DSP thread owns this and nothing else touches it.
        self._sink_parked = False

    # -- lifecycle ---------------------------------------------------------

    @property
    def probing(self) -> bool:
        """Whether any gain measurement is running on the reader thread.

        Every probe is time with no capture in flight - 340 ms of it on a
        strong band - so this is what parks the audio. Counted rather than
        flagged because two probes can legitimately overlap.
        """
        return self._probes > 0

    def _probe_started(self) -> None:
        with self._probe_lock:
            self._probes += 1

    def _probe_finished(self) -> None:
        with self._probe_lock:
            self._probes = max(0, self._probes - 1)

    def start(self, center_hz: int | None = None) -> Engine:
        if self._thread is not None:
            return self
        if center_hz is not None:
            self.center_hz = int(center_hz)

        self.device = Device()
        self.device.open()
        self.device.configure(
            center_freq=self.device_center_hz,
            sample_rate=self.sample_rate,
            ppm=self.ppm,
        )
        # Before the reader starts, so the probe reads have the device to
        # themselves - afterwards only the reader thread may touch it.
        self.gains_db = tuple(self.device.gains_db)
        self.gain = choose_gain(self.device)

        self.reader = Reader(
            self.device, block_bytes=read_bytes_for(self.sample_rate)
        )
        self.reader.start()
        self.reader.wait_until_running()
        self.sink = AudioSink(rate=demod.AUDIO_RATE, device=self.audio_device).start()
        # The demodulator was built before there was a reader to stream for
        # it, so ask again now that there is one.
        self._commands.put(self._apply_pager_stream)

        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="sdr-dsp", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        # Before the thread is joined, so a recording in progress is closed
        # with a valid WAV header rather than left for the operating system to
        # tidy up. A truncated header makes the file unplayable, which would
        # lose the whole recording rather than its last block.
        self._end_recording(audio=True, iq=True)
        # Same reasoning, and one more: the unattended recorder has a file
        # open under a name that says "recording", and closing it here is
        # what gives it the end time in its name.
        self._end_repro()
        self._end_trunk_repro()
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        # After the join, so the thread that owns it is definitely gone. A
        # child process outliving the app is the one failure mode a bundled
        # decoder must not have.
        if self._hd is not None:
            self._hd.stop()
            self._hd = None
        if self._trunk_voice is not None:
            self._trunk_voice.stop()
            self._trunk_voice = None
        if self._dmr_voice is not None:
            self._dmr_voice.stop()
            self._dmr_voice = None
        self._join_retired(timeout=3.0)
        if self.reader is not None:
            self.reader.stop()
            self.reader = None
        if self.sink is not None:
            self.sink.stop()
            self.sink = None
        if self.device is not None:
            self.device.close()
            self.device = None

    def __enter__(self) -> Engine:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # -- controls, all callable from the GUI thread ------------------------

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def latest(self) -> DisplayFrame | None:
        return self._mailbox.peek()

    def tune(self, center_hz: int) -> None:
        # Clamped here rather than trusted from the caller: this is the one
        # choke point every tuning path goes through, and a frequency the
        # dongle cannot reach is rejected on the reader thread where nobody
        # can see it. See `frontend.safe_center_hz`.
        moved = safe_center_hz(center_hz) != self.center_hz
        self.center_hz = safe_center_hz(center_hz)
        if self.reader is not None and not self.receiving_trunk:
            # Not while a trunked session holds the radio: the tuner is
            # parked beside a control channel, and moving it would leave the
            # session reading nothing while it said it was listening. The new
            # frequency is what the session hands back to when it ends.
            self.reader.tune(self.device_center_hz)
        if moved:
            # A station that had no HD gets another chance at the next one,
            # which is the whole point of the switch being a standing wish.
            self._hd_gave_up = False
            # And the subchannel does not travel: HD2 on one station has
            # nothing whatever to do with HD2 on the next, so asking for it
            # again on a station that has only HD1 would cost twelve seconds
            # of silence to discover.
            self.hd_program = 0
        # A new frequency is a new station, and the old one's name lingering
        # on screen over somebody else's signal is worse than a blank.
        self._commands.put(self._reset_rds)
        self._commands.put(self._reset_pager)
        self._commands.put(self._reset_stereo)
        # A new carrier needs a new decoder - nrsc5 cannot be moved to one -
        # and a station arrived at with the switch already on needs a session
        # starting. Queued in this order so the second is a no-op when the
        # first has already done the work.
        self._commands.put(self._restart_hd)
        self._commands.put(self._apply_hd)

    @property
    def device_center_hz(self) -> int:
        """Where the *tuner* is parked, which is not always what is displayed.

        With offset tuning on they differ: the hardware sits to one side and
        the front-end chain mixes the wanted signal back to the middle, so the
        DC spike lands somewhere harmless instead of on top of the carrier
        being listened to. Everything user-facing still talks about
        `center_hz`; only the reader is told the other number.
        """
        return safe_center_hz(self.center_hz + self.front.offset_hz)

    def auto_gain(self) -> None:
        """Re-pick the RF gain for whatever the radio is pointed at now.

        Gain used to be chosen once, in `start`, for whichever band the app
        happened to open on - and the FM band is the loudest thing the dongle
        ever sees, so that one measurement stepped the tuner down near the
        bottom of its range. Tuning from there to the AM band kept the FM
        setting and the station was barely audible; the fix from the user's
        side was to find the RF gain control and wind it up by hand, which is
        exactly the knowledge this app exists to not require.

        Runs on the reader thread because `choose_gain` reads from the device
        directly and the reader owns it. That blocks capture for the length of
        the probe, so it belongs at the moments the front end genuinely
        changed - a new band, a new window width - and not on every retune.
        """
        if self.reader is None or self._gain_pending.is_set():
            # Already queued and not yet run. A band change asks for this and
            # so does the window change it triggers, and the probe is the one
            # thing on the reader thread long enough to matter: measured at
            # ~85 ms on the AM band, where running it twice emptied the audio
            # buffer and cost 23 underruns for a single hop.
            return
        self._gain_pending.set()
        self._probe_started()

        def command(device: Device) -> None:
            try:
                self.gain = choose_gain(device)
            finally:
                self._gain_pending.clear()
                self._probe_finished()

        self.reader.submit(command)

    def set_gain(self, gain_db: float) -> None:
        if self.reader is not None:
            self.reader.set_gain(gain_db)

    def set_volume(self, volume: float) -> None:
        # A bare float assignment, so it takes effect on the next block with no
        # need to round-trip through the command queue. Applied at the end of
        # the audio chain rather than inside the demodulator, so an AGC in
        # front of it cannot spend its range undoing the setting.
        self.volume = float(volume)
        self.audio.volume = self.volume

    def set_mute(self, muted: bool) -> None:
        self.muted = bool(muted)
        self.audio.mute = self._silent or self.muted

    def start_audio(self) -> None:
        """Somebody has asked to hear the radio; lift the launch silence.

        Called every time the listening screen is shown and whenever the
        monitor is started with audio, and it does something only the first
        time. There is deliberately no counterpart: silence at launch is
        about the app having chosen the frequency rather than the user, and
        that stops being true the moment they arrive. Muting after this is
        the Mute control's job alone - which is also why this has to happen
        no later than the listening screen appearing, because that is the
        screen the checkbox is on and an unticked box over silence would be
        the app lying about its own state.
        """
        self._silent = False
        self.audio.mute = self.muted

    @property
    def silent(self) -> bool:
        """Whether the launch silence is still on: nobody has asked to hear it.

        Read by the window's now-playing bar, which is on every page and so
        has to tell "not started" from "muted" - the first is a Play button,
        the second a speaker with a line through it, and showing either as the
        other is the app misdescribing its own speakers.
        """
        return self._silent

    def set_audio_device(self, device: int | str | None) -> None:
        """Play through a different sound card.

        The stream has to be torn down and rebuilt, so this runs on the DSP
        thread - the only one that writes to the sink. A device that will not
        open leaves the old one running rather than leaving the app silent
        with no way back.
        """
        self.audio_device = device
        self._commands.put(lambda: self._swap_sink(device))

    def _swap_sink(self, device: int | str | None) -> None:
        previous = self.sink
        if previous is not None:
            previous.stop()
        try:
            self.sink = AudioSink(rate=demod.AUDIO_RATE, device=device).start()
        except Exception as exc:  # noqa: BLE001 - a bad device is not fatal
            self.last_error = f"That audio device could not be opened: {exc}"
            self.sink = previous
            if previous is not None:
                previous.start()

    def set_mode(self, mode: str, bandwidth_hz: float | None = None) -> None:
        """Swap the demodulator. Runs on the DSP thread, which owns it."""
        self.mode = mode
        self._commands.put(lambda: self._rebuild(mode, bandwidth_hz))
        # HD Radio exists only on broadcast FM, so leaving that mode ends a
        # session and coming back to it starts one.
        self._commands.put(self._apply_hd)

    def set_sample_rate(self, sample_rate_hz: int) -> None:
        """Change how wide a window the radio looks through.

        Narrowing it is how the HF bands become listenable at all - see
        `frontend.safe_sample_rate` - so this is a correctness control, not
        just a display preference. The request is clamped the same way
        everywhere else is, because a caller asking for a window that reaches
        0 Hz is asking for the upconverter's oscillator instead of a station.
        """
        if self._hd_resume_rate is not None:
            # An HD Radio session holds the window, and holds it at exactly
            # one rate: 1,488,375 S/s is fixed by the standard and there is
            # no other value nrsc5 will accept. So a request now is not a
            # request to change the window - it is a statement of what to
            # come back to when the session ends.
            #
            # `_guard_window` re-asserts the current rate on every retune,
            # and during a session that *is* the HD rate. It is not one of
            # the windows the app otherwise uses, so it is read as "leave the
            # resume window alone" rather than narrowed to the nearest one -
            # which would quietly take a listener from 2.4 MS/s to 1.44 the
            # moment they moved the dial.
            wanted = int(sample_rate_hz)
            if wanted == HD_SAMPLE_RATE_HZ:
                wanted = self._hd_resume_rate
            self._hd_resume_rate = safe_sample_rate(
                self.center_hz, preferred_hz=wanted
            )
            return
        if self._trunk_resume_rate is not None:
            # A trunked session holds the window at the rate its receiver was
            # built for, so the same as HD Radio: a request now is a statement
            # of what to come back to.
            self._trunk_resume_rate = safe_sample_rate(
                self.center_hz, preferred_hz=int(sample_rate_hz)
            )
            return
        rate = safe_sample_rate(self.center_hz, preferred_hz=int(sample_rate_hz))
        with self._loan_lock:
            # A sweep, a monitor session or the aircraft screen has the
            # window, at whatever rate its stretch of dial wants. So the same
            # as for HD Radio, a request now is what to come back to. A card
            # pressed while the sweep is still running asks for its band's
            # window a moment before the sweep lets go. Answered as a change
            # instead, that request was a no-op against the sweep's own
            # 2.4 MS/s. The sweep then handed back the window from before it:
            # 240 kHz from an AM station, around a 2 m repeater that could not
            # be zoomed out to see its neighbours (2026-12-18).
            if self._resume_rate is not None:
                self._resume_rate = rate
                return
            if self._monitor_resume_rate is not None:
                self._monitor_resume_rate = rate
                return
            if self._adsb_resume_rate is not None:
                self._adsb_resume_rate = rate
                return
            if rate == self.sample_rate:
                return
            self.sample_rate = rate
        if self.reader is not None:
            self.reader.set_sample_rate(rate)
            # After the rate command, so the probe measures through the new
            # window. Narrowing it is what moves the upconverter's oscillator
            # out of view, and the whole point of doing so is the headroom it
            # frees up - which is only collected by measuring again.
            self.auto_gain()
        self._commands.put(lambda: self._apply_sample_rate(rate))

    def guard_window(self) -> None:
        """Narrow the window if the frequency just tuned to needs it.

        The listening screen's re-check after every retune, which only ever
        narrows (`frontend.safe_sample_rate`). It used to re-assert
        `sample_rate` directly. While a sweep, a monitor session or the
        aircraft screen has the window, that is the *borrowed* rate, and
        `set_sample_rate` now reads a request then as what to come back to.
        So a card pressed mid-sweep would have its band's window replaced by
        whichever range the sweep was crossing. There is nothing to check
        while the window is out anyway: the one handed back is checked
        against the frequency as it is returned (`_hand_back_window`). HD
        Radio and a trunked session still take the re-assertion, which their
        own branches of `set_sample_rate` read correctly.
        """
        with self._loan_lock:
            if (
                self._resume_rate is not None
                or self._monitor_resume_rate is not None
                or self._adsb_resume_rate is not None
            ):
                return
            current = self.sample_rate
        self.set_sample_rate(current)

    def _hand_back_window(self, rate: int | None) -> None:
        """Put back the window an excursion borrowed. `_loan_lock` held.

        Checked against the frequency being returned to rather than trusted,
        because that may not be where the excursion found the radio:
        somebody can tune while a sweep runs, and the guard is skipped while
        the window is out. Called before the caller clears its loan, so a
        `set_sample_rate` waiting on the lock sees the window it is changing
        and not the borrowed one.
        """
        if rate is None:
            return
        rate = safe_sample_rate(self.center_hz, preferred_hz=rate)
        if rate == self.sample_rate:
            return
        self.sample_rate = rate
        if self.reader is not None:
            self.reader.set_sample_rate(rate)
        self._apply_sample_rate(rate)

    def set_bandwidth(self, bandwidth_hz: float) -> None:
        self._commands.put(lambda: self._rebuild(self.mode, bandwidth_hz))

    def set_squelch(self, threshold_dbfs: float | None) -> None:
        self.squelch_dbfs = threshold_dbfs
        self._commands.put(lambda: self._rebuild(self.mode, None))

    # -- front end, display and hardware -----------------------------------

    def set_stereo(self, enabled: bool) -> None:
        """Decode the 38 kHz difference channel on broadcast FM."""
        self.stereo_enabled = bool(enabled)
        self._commands.put(self._apply_stereo)

    def set_stereo_blend(self, enabled: bool) -> None:
        """Fade towards mono as a station gets too weak to carry stereo."""
        self.stereo_blend = bool(enabled)
        self._commands.put(self._apply_stereo)

    def set_rds(self, enabled: bool) -> None:
        """Read the data a broadcast FM station sends alongside its audio."""
        self.rds_enabled = bool(enabled)
        self._commands.put(self._apply_rds)

    def set_pager(self, enabled: bool) -> None:
        """Read the text messages on a pager channel, POCSAG or FLEX."""
        self.pager_enabled = bool(enabled)
        self._commands.put(self._apply_pager)

    def set_digital_voice(self, enabled: bool) -> None:
        """Play a DMR channel's voice through the decoder, or its raw sound.

        On by default. Off is for anybody who wants to hear the signal
        itself; the channel is still recognised and the screen still says
        what it is.
        """
        self.digital_voice_enabled = bool(enabled)
        self._commands.put(self._retry_digital_voice)

    def set_dmr_slot(self, slot: int | None) -> None:
        """Hear only one slot of a DMR channel, counted from 0, or None for either."""
        self.dmr_slot = None if slot is None else int(slot) & 1
        self._commands.put(self._apply_dmr_slot)

    def voice_installed(self) -> None:
        """The decoder has just been set up: try it again where it was missing."""
        self._commands.put(self._retry_digital_voice)

    def set_hd(self, enabled: bool) -> None:
        """Listen to the digital programme instead of the analog one.

        This is a wish rather than a command. HD Radio only exists on
        broadcast FM, needs the whole radio at a window nothing else uses,
        and takes about five and a half seconds to find - so the switch says
        "use it wherever it is available" and the engine starts and stops
        sessions to match. Retuning to a station with no HD falls back to the
        analog broadcast on its own and leaves the switch on for the next one.
        """
        self.hd_enabled = bool(enabled)
        if self.hd_enabled:
            # Pressing it again is an explicit retry, including on a station
            # that has already been given up on.
            self._hd_gave_up = False
            self.hd_message = ""
        self._commands.put(self._apply_hd)

    def set_hd_program(self, index: int) -> None:
        """Switch to another of the station's digital programmes.

        HD2 and HD3 are separate broadcasts sharing one carrier, and they are
        most of the reason to want this feature at all. Changing to one costs
        the acquisition again: nrsc5 takes a programme change only as a
        console keypress, which a pipe cannot deliver, so the only way to ask
        for a different one is a new process.
        """
        program = max(0, min(hdradio.MAX_PROGRAMS - 1, int(index)))
        if program == self.hd_program:
            return
        self.hd_program = program
        self._hd_gave_up = False
        self._commands.put(self._restart_hd)
        self._commands.put(self._apply_hd)

    @property
    def hd_available(self) -> bool:
        """Whether this build has a decoder to run at all."""
        return hdradio.available()

    @property
    def hd_running(self) -> bool:
        radio = self._hd
        return radio is not None and radio.running

    def set_deemphasis(self, tau_us: float | str | None) -> None:
        """`"auto"`, `None` for off, or 50 / 75 microseconds."""
        self.deemphasis_us = tau_us
        self._commands.put(self._apply_deemphasis)

    def set_if_noise_reduction(
        self, enabled: bool, reduction_db: float | None = None
    ) -> None:
        self.if_noise_reduction = bool(enabled)
        if reduction_db is not None:
            self.if_reduction_db = float(reduction_db)
        self._commands.put(self._apply_if_noise_reduction)

    def set_filter_taps(self, taps_per_phase: int) -> None:
        """How sharp the channel filter's skirt is, in taps per branch."""
        self.filter_taps = max(4, int(taps_per_phase))
        self._commands.put(lambda: self._rebuild(self.mode, self._demod.bandwidth_hz))

    def set_offset_tuning(self, offset_hz: float) -> None:
        """Park the tuner to one side and mix the signal back in software.

        Both halves have to move together, so this is not just a chain
        setting: the shift is only correct if the hardware actually went where
        the chain thinks it did.
        """
        self.front.set_offset_hz(offset_hz)
        if self._hd_resume_rate is not None:
            # The HD decoder is fed the bytes straight off the ring, ahead of
            # the front-end chain, so a shift applied in software would never
            # reach it. The offset is put away for the session - see
            # `_begin_hd` - and this only changes what comes back.
            self._hd_resume_offset = float(offset_hz)
            self.front.set_offset_hz(0.0)
            return
        if self._trunk_resume_rate is not None:
            # Put away for a trunked session too - see `_begin_trunk`.
            self._trunk_resume_offset = float(offset_hz)
            self.front.set_offset_hz(0.0)
            return
        if self.reader is not None:
            self.reader.tune(self.device_center_hz)

    def set_display(
        self,
        fft_size: int | None = None,
        window: str | None = None,
        smoothing: float | None = None,
    ) -> None:
        """Change how the spectrum is measured.

        Not merely a display preference: the scanner shares `dsp/psd.py` and
        inherits the FFT size, so these settings change what a detection
        threshold is measured against as well as what the picture looks like.
        The levels stay calibrated dBFS through all of it, which is what makes
        that safe.
        """
        if window is not None and window not in WINDOWS:
            raise ValueError(f"unknown window {window!r}; expected one of {WINDOWS}")
        self._commands.put(lambda: self._apply_display(fft_size, window, smoothing))

    @property
    def fft_size(self) -> int:
        return self._spectrum.fft_size

    def set_ppm(self, ppm: int) -> None:
        """Correct for the dongle's crystal being a few parts per million out."""
        self.ppm = int(ppm)
        if self.reader is None:
            return

        def command(device: Device) -> None:
            device.freq_correction_ppm = self.ppm
            # The correction is applied when a frequency is programmed, so the
            # tuner keeps the old one until it is told to move. Without this
            # the calibration appears to do nothing until the next retune.
            device.center_freq = self.device_center_hz

        self.reader.submit(command)

    def set_bias_tee(self, enabled: bool) -> None:
        """Switch the antenna port's 4.5 V supply.

        Never called without the user having agreed to it in words: it feeds
        DC into whatever is plugged in, and equipment that was not expecting
        it can be damaged. `Device.set_bias_tee` says the same thing; this
        repeats it because the engine is where the GUI reaches it.
        """
        if self.reader is not None:
            self.reader.submit(lambda device: device.set_bias_tee(bool(enabled)))

    def set_tuner_agc(self, enabled: bool) -> None:
        """Hand gain control to the tuner, or take it back.

        Turning it on abandons the gain `choose_gain` measured. That is a
        legitimate Expert choice on a quiet band and a poor one on the FM
        band, where the front end overloads.
        """
        if self.reader is None:
            return
        if enabled:
            self.reader.set_gain(None)
        elif self.gain is not None:
            self.reader.set_gain(self.gain.gain_db)

    def set_digital_agc(self, enabled: bool) -> None:
        """The RTL2832U's own digital AGC, which is not the tuner's."""
        if self.reader is not None:
            self.reader.submit(lambda device: device.set_agc(bool(enabled)))

    # -- recording ---------------------------------------------------------

    @property
    def recording(self) -> RecordingStatus:
        audio, iq = self._audio_recorder, self._iq_recorder
        return RecordingStatus(
            audio_seconds=audio.seconds if audio is not None else 0.0,
            audio_path=str(audio.path) if audio is not None else None,
            iq_seconds=iq.seconds if iq is not None else 0.0,
            iq_path=str(iq.path) if iq is not None else None,
            message=self._recording_message,
        )

    @property
    def repro(self) -> ReproStatus:
        """What the unattended recorder is doing, or a blank status when off.

        The object is kept after a session ends rather than dropped, so the
        reason it ended - the session limit, a full disk - survives to be
        read. A view polling this sees `enabled` go false and takes the
        button back up itself, the same way a recorder that stopped at its
        size limit un-presses Record raw IQ.
        """
        return self._repro.status if self._repro is not None else ReproStatus()

    def set_repro_settings(self, settings: ReproSettings) -> None:
        """The caps and the switches. Applied on the DSP thread, which owns
        the state machine and everything it has open."""
        self.repro_settings = settings
        self._commands.put(lambda: self._apply_repro(settings))

    def start_repro(self) -> None:
        self._commands.put(self._begin_repro)

    def stop_repro(self) -> None:
        self._commands.put(self._end_repro)

    @property
    def trunk_recording(self) -> ReproStatus:
        """What the Trunked screen's recorder is doing, or a blank status when off.

        Kept after it stops, like `repro`, so the reason it stopped survives
        to be read.
        """
        recorder = self._trunk_repro
        return recorder.status if recorder is not None else ReproStatus()

    def set_trunk_recording_settings(self, settings: ReproSettings) -> None:
        """The format and the caps for recording calls; `enabled` is not read."""
        self.trunk_repro_settings = settings
        self._commands.put(lambda: self._apply_trunk_repro(settings))

    def start_trunk_recording(self) -> None:
        """Record each call as it plays, until stopped or the session ends.

        Refused with no session running: there would be nothing to record,
        and a recorder switched on with nothing feeding it is a button
        claiming something is happening. Recording calls needs them played
        as well, which is the page's to ask for - see `set_trunk_follow`.
        """
        self._commands.put(self._begin_trunk_repro)

    def stop_trunk_recording(self) -> None:
        self._commands.put(self._end_trunk_repro)

    def start_recording(self, audio: bool = False, iq: bool = False) -> None:
        """Open a recording. Runs on the DSP thread, which owns the files."""
        self._commands.put(lambda: self._begin_recording(audio, iq))

    def stop_recording(self, audio: bool = True, iq: bool = True) -> None:
        self._commands.put(lambda: self._end_recording(audio, iq))

    # -- calibration -------------------------------------------------------

    def capture(self, seconds: float = 0.5, timeout: float = 5.0) -> np.ndarray | None:
        """Collect raw IQ off the DSP thread, for the calibration assistant.

        Blocks the caller. That is acceptable for an explicit "measure this"
        button and would not be for anything on the display path, which is why
        this is the only synchronous route into the sample stream.
        """
        if not self.running or self.scanning:
            return None
        request = _Capture(int(self.sample_rate * max(0.05, seconds)))
        self._capture = request
        try:
            if not request.done.wait(timeout):
                return None
        finally:
            self._capture = None
        return request.result()

    # -- scanning ----------------------------------------------------------

    @property
    def scanning(self) -> bool:
        """Whether a scan is wanted, not whether one has started yet.

        Deliberately not `self._sweeper is not None`. Starting a scan queues a
        command for the DSP thread, so the sweeper appears a fraction of a
        second after the caller asks for it - and a view polling at 20 Hz sees
        "not scanning" in that gap and concludes the scan has already finished.
        Off air that left the discovery screen stuck on "Listening around
        108.7 MHz" after a completed sweep, because its one chance to write the
        summary had been spent before the sweep began.
        """
        return self._scan_wanted.is_set()

    def scan_update(self) -> ScanUpdate | None:
        """The latest news from a scan, or the finished result. Never blocks."""
        return self._scan_mailbox.peek()

    def plan_ranges(
        self, wanted: Sequence[tuple[float, float, int | None]]
    ) -> tuple[SweepRange, ...]:
        """Turn stretches of dial into stretches with a window each.

        The window belongs to the band being swept, not to whatever the
        receiver happens to be listening through. This used to fall back to
        `self.sample_rate`, and listening to an AM station leaves that at
        240 kHz: a sweep of FM broadcast started afterwards planned 141
        steps instead of 12, through a window narrower than one FM station,
        so every width and shape it measured was wrong as well as slow.
        A band that wants something narrower says so in `sample_rate_hz`.

        The bottom of each range is where the window is most likely to reach
        below 0 Hz, so that is what the guard is asked about. Sweeping the
        AM band at 2.4 MHz would otherwise report the upconverter's own
        oscillator as the strongest station in Seattle - and a selection that
        covers both AM and FM has to answer that question once per range,
        because one answer for both is wrong about one of them whichever way
        it goes.
        """
        return tuple(
            SweepRange(
                float(low_hz),
                float(high_hz),
                float(
                    safe_sample_rate(
                        low_hz, preferred_hz=int(rate or DEFAULT_SAMPLE_RATE)
                    )
                ),
            )
            for low_hz, high_hz, rate in wanted
            if high_hz > low_hz
        )

    def start_scan(
        self,
        low_hz: float = 0.0,
        high_hz: float = 0.0,
        threshold_db: float = DEFAULT_THRESHOLD_DB,
        passes: int = DEFAULT_PASSES,
        sample_rate_hz: int | None = None,
        ranges: Sequence[tuple[float, float, int | None]] | None = None,
    ) -> None:
        """Sweep one or more ranges and report what is in them.

        Audio stops for the duration - the radio is somewhere else entirely
        for most of it - and resumes on the frequency it was tuned to before.

        `ranges` is `(low, high, preferred window)` per stretch of dial and
        supersedes `low_hz`/`high_hz` when given. They are swept in frequency
        order, each through the window it asked for.
        """
        if (
            self.reader is None
            or self.scanning
            or self.receiving_adsb
            or self.monitoring
            or self.receiving_trunk
        ):
            return
        planned = self.plan_ranges(
            list(ranges) if ranges else [(low_hz, high_hz, sample_rate_hz)]
        )
        if not planned:
            return
        sweeper = Sweeper(
            planned[0].low_hz,
            planned[0].high_hz,
            planned[0].sample_rate,
            fft_size=self._spectrum.fft_size,
            threshold_db=threshold_db,
            passes=passes,
            ranges=planned,
        )
        self._scan_wanted.set()
        self._scan_mailbox.put(ScanUpdate(progress=sweeper.progress, signals=()))
        self._commands.put(lambda: self._begin_scan(sweeper))

    def stop_scan(self) -> None:
        """Abandon a scan and go back to listening."""
        self._commands.put(self._end_scan)

    # -- monitoring --------------------------------------------------------

    @property
    def monitoring(self) -> bool:
        """Whether a monitor session is wanted, not whether it has started.

        Same reasoning as `scanning` and `receiving_adsb`, and the same fault
        without it: a view polling at 20 Hz sees "not monitoring" in the gap
        between the request and the DSP thread acting on it, and concludes
        the session already ended.
        """
        return self._monitor_wanted.is_set()

    def monitor_update(self) -> MonitorState | None:
        """The ledger as it stands, or None before the first pass completes."""
        return self._monitor_mailbox.peek()

    def start_monitor(
        self,
        low_hz: float = 0.0,
        high_hz: float = 0.0,
        band_name: str = "",
        threshold_db: float = DEFAULT_THRESHOLD_DB,
        sample_rate_hz: int | None = None,
        listen: bool = True,
        audition_s: float = DEFAULT_AUDITION_S,
        ranges: Sequence[tuple[float, float, int | None]] | None = None,
        channels: Sequence[Watched] = (),
    ) -> None:
        """Watch a range indefinitely, stopping on anything that talks.

        With `channels`, the session is held to those channels - the saved
        ones a Bookmarks page hands over, swept through `ranges` planned from
        them by `monitor.watch_ranges` - and each is heard the way it was
        saved. Nothing else about the session differs.

        The radio is on loan for the whole session, exactly as it is for a
        sweep - the frequency being listened to is remembered and restored,
        and `center_hz` never moves, so a view arriving mid-session still
        reads the dial the user believes they are on.

        The one way this differs from every other excursion in the app: audio
        plays while a channel is being held. That is the feature, so `_run`'s
        parking rule asks the monitor rather than assuming silence.
        """
        if (
            self.reader is None
            or self.scanning
            or self.receiving_adsb
            or self.monitoring
            or self.receiving_trunk
        ):
            return
        # The window belongs to the band being watched, never to whatever the
        # receiver was listening through - the same leak `start_scan`
        # documents, and it would be worse here because the wrong window
        # persists for the whole session rather than for five seconds.
        planned = self.plan_ranges(
            list(ranges) if ranges else [(low_hz, high_hz, sample_rate_hz)]
        )
        if not planned:
            return
        monitor = Monitor(
            min(span.low_hz for span in planned),
            max(span.high_hz for span in planned),
            band_name=band_name,
            audition_s=audition_s,
            listen=listen,
            channels=channels,
        )
        if listen:
            # A monitor session plays what it stops on, so starting one is a
            # request to hear the radio - the only one that does not arrive
            # through the listening screen.
            self.start_audio()
        self._monitor_threshold_db = float(threshold_db)
        self._monitor_ranges = planned
        self._monitor_rate = int(planned[0].sample_rate)
        self._monitor_wanted.set()
        self._monitor_mailbox.put(monitor.snapshot())
        self._commands.put(lambda: self._begin_monitor(monitor))

    def stop_monitor(self) -> None:
        """Give the radio back and go on listening to whatever it was on."""
        self._commands.put(self._end_monitor)

    def monitor_skip(self, frequency_hz: float) -> None:
        """Leave this channel now and stop going back to it."""
        self._commands.put(lambda: self._monitor_command("skip", frequency_hz))

    def monitor_hold(self, frequency_hz: float) -> None:
        """Stay on this channel until told otherwise."""
        self._commands.put(lambda: self._monitor_command("hold", frequency_hz))

    def monitor_release(self, frequency_hz: float = 0.0) -> None:
        """Undo a hold and let the sweep resume when the channel goes quiet."""
        self._commands.put(lambda: self._monitor_command("release", frequency_hz))

    def monitor_resume(self, frequency_hz: float) -> None:
        """Undo a skip, so the channel is offered again."""
        self._commands.put(lambda: self._monitor_command("unskip", frequency_hz))

    # -- aircraft ----------------------------------------------------------

    @property
    def receiving_adsb(self) -> bool:
        """Whether aircraft tracking is wanted, not whether it has started.

        Same reasoning as `scanning`: the request is a command for the DSP
        thread, so a view polling at 20 Hz would otherwise see "not receiving"
        in the gap and conclude the radio had given up.
        """
        return self._adsb_wanted.is_set()

    def adsb_update(self) -> AdsbState | None:
        """The current sky, or None if nothing has been decoded yet."""
        return self._adsb_mailbox.peek()

    def start_adsb(self) -> None:
        """Point the radio at 1090 MHz and read what aircraft say about
        themselves.

        This takes the radio over completely - a different frequency, the full
        window, its own gain - so it is shaped like a scan rather than like
        RDS: audio stops for the duration and the frequency being listened to
        comes back afterwards. There is nothing to listen to at 1090 MHz; the
        signal is a 1 Mbit/s data burst and the audio path would only hiss.
        """
        if (
            self.reader is None
            or self.scanning
            or self.receiving_adsb
            or self.monitoring
            or self.receiving_trunk
        ):
            return
        # Emptied here rather than when the receiver is built, so a view
        # polling every 200 ms cannot repopulate itself from the last
        # session's aircraft in the gap before the DSP thread acts.
        self._adsb_mailbox.put(AdsbState())
        self._adsb_wanted.set()
        self._commands.put(self._begin_adsb)

    def stop_adsb(self) -> None:
        """Go back to the frequency that was being listened to."""
        self._commands.put(self._end_adsb)

    # -- trunked radio -----------------------------------------------------

    @property
    def receiving_trunk(self) -> bool:
        """Whether a trunked session is wanted, not whether it has started.

        Same reasoning as `receiving_adsb`.
        """
        return self._trunk_wanted.is_set()

    def trunk_update(self) -> TrunkUpdate | None:
        """What the control channel has said, or None before any session."""
        return self._trunk_mailbox.peek()

    def start_trunk(self, control_hz: float) -> None:
        """Read a trunked system's control channel.

        Takes the radio over the way aircraft tracking does - its own window,
        its own frequency, its own gain - and plays nothing: the control
        channel is data, and the calls it announces are on other frequencies.

        Asked while a session is already running, this moves it - another
        system, or a neighbouring site of this one - without handing the
        radio back and borrowing it again.
        """
        if (
            self.reader is None
            or self.scanning
            or self.receiving_adsb
            or self.monitoring
        ):
            return
        hz = safe_center_hz(control_hz)
        # Emptied here rather than when the receiver is built, for the reason
        # `start_adsb` gives: a view polling at 5 Hz would otherwise fill
        # itself from the last system in the gap before the DSP thread acts.
        self._trunk_mailbox.put(TrunkUpdate(P25State(), hz, hz, prefs=self._trunk_prefs))
        self._trunk_wanted.set()
        self._commands.put(lambda: self._open_trunk(hz))

    def stop_trunk(self) -> None:
        """Go back to the frequency that was being listened to."""
        self._commands.put(self._end_trunk)

    @property
    def trunk_follow(self) -> FollowPrefs:
        return self._trunk_prefs

    def set_trunk_follow(self, prefs: FollowPrefs) -> None:
        """Which calls to play: none, all that can be heard, one talkgroup's.

        A plain assignment of a frozen object, read by the DSP thread at its
        next decision, so there is nothing to queue and nothing to tear.
        Turning it on is a request to hear the radio, as starting the monitor
        with audio is, so it lifts the launch silence the same way.
        """
        self._trunk_prefs = prefs
        if prefs.enabled:
            self.start_audio()

    def set_trunk_names(self, names: Mapping[int, str]) -> None:
        """The user's names for this system's talkgroups, for recording calls.

        The system only sends numbers, so a recording's notes would otherwise
        say only "Talkgroup 3101" and the Recordings screen would list a
        folder of numbers. A plain assignment of a fresh copy, read by the
        DSP thread when a call starts - nothing to queue and nothing to tear.
        """
        self._trunk_names = dict(names)

    # -- DSP thread --------------------------------------------------------

    def _begin_scan(self, sweeper: Sweeper) -> None:
        if self.reader is None:
            return
        # First, so the window it hands back is the one recorded below as
        # what to resume on. A sweep must take nothing from the band it was
        # listening to, and the HD window is the least representative one the
        # app ever holds.
        self._end_hd()
        self._end_dmr_voice()
        self._end_pager_stream()
        with self._loan_lock:
            self._resume_rate = self.sample_rate
        self._sweeper = sweeper
        self._sweep_range_index = None
        self._sweep_gains = {}
        self._scan_source = _ReaderSource(self.reader)
        if self.sink is not None:
            # Rather than let it starve for the length of the sweep: an
            # underrun count is how the audio path reports a real fault, and
            # filling it with expected ones would make it useless.
            self.sink.stop()
        # The window and the gain for the first range, which is the same work
        # every later range needs when the sweep reaches it.
        self._prepare_sweep_step(sweeper, park_audio=True)

    def _prepare_sweep_step(self, sweeper: Sweeper, park_audio: bool) -> None:
        """Set the front end up for the stretch of dial about to be measured.

        A sweep of one band did this once, in `_begin_scan`. A sweep of
        several has to do it at every boundary, because the two things it
        sets are exactly the two this app has measured to belong to the band
        rather than to the session: the window - 240 kHz on the AM band
        against 2.4 MHz on FM - and the gain, which is 30 dB apart between
        them on the same aerial.

        Nothing at all happens in the middle of a range, which is every step
        but a handful, so a single-band sweep costs one comparison per step
        and behaves exactly as it did before.

        `park_audio` is what separates the two callers. A sweep has stopped
        the sink for its whole duration and `_apply_sample_rate` would start
        it again mid-sweep; a monitor session legitimately plays sound and
        lets `_run`'s parking rule decide, which is what the flag
        `_apply_sample_rate` clears is for.
        """
        self._use_sweep_range(
            sweeper.current_range_index,
            sweeper.current_rate,
            sweeper.current_hz,
            park_audio=park_audio,
        )

    def _use_sweep_range(
        self, index: int, rate_hz: float, probe_hz: int, park_audio: bool
    ) -> None:
        """Put the window and the gain where one stretch of dial wants them."""
        reader = self.reader
        if reader is None or index == self._sweep_range_index:
            return
        self._sweep_range_index = index
        rate = int(rate_hz)
        if rate != self.sample_rate:
            self.sample_rate = rate
            reader.set_sample_rate(rate)
            self._apply_sample_rate(rate)
            if park_audio and self.sink is not None:
                self.sink.stop()
        if index in self._sweep_gains:
            # Measured on an earlier pass over this same stretch. Setting a
            # gain is one register write; measuring one is 340 ms of dead
            # air, and paying that three times per range per scan would turn
            # a sixty-range sweep into minutes of probing.
            gain = self._sweep_gains[index]
            if gain is not None and gain != self.gain:
                self.gain = gain
                # The decibels, not the measurement. `Reader.set_gain` takes
                # a number or None for the tuner's own AGC.
                reader.set_gain(gain.gain_db)
            return
        self._probe_scan_gain(probe_hz, index)

    def _probe_scan_gain(self, probe_hz: int, index: int = 0) -> None:
        """Measure the gain for the band about to be swept.

        Gain belongs to the band, and a sweep points the front end somewhere
        entirely different from wherever it was listening. Arriving from an AM
        station the tuner sits near 34 dB, which is over 20 dB more than the
        FM band takes without pinning the 8-bit ADC at the rails - and a
        clipped front end manufactures spurs right across the sweep, which the
        detector then dutifully reports as stations. The other direction is
        just as wrong and quieter about it: sweeping the AM band on the FM
        band's 8-12 dB leaves 25 dB of signal on the table, so the weak half
        of the list never crosses the threshold.

        Measured at the *first step's* frequency rather than where the radio
        was, which is the whole point, and deliberately not through
        `auto_gain`: that probes wherever the tuner happens to be parked, and
        it de-duplicates against `_gain_pending`, which would let a probe
        queued moments before the scan stand in for this one.

        No sink parking here - the audio is already stopped for the length of
        the sweep - and no `_gain_pending` either, so the measurement
        `_end_scan` takes on the way back is not suppressed by this one.
        """
        reader = self.reader
        if reader is None:
            return
        first = safe_center_hz(probe_hz)
        self._probe_started()

        def command(device: Device) -> None:
            try:
                device.center_freq = first
                device.reset_buffer()
                self.gain = choose_gain(device)
                self._sweep_gains[index] = self.gain
            except Exception as exc:  # noqa: BLE001 - never abandon the sweep
                # A refused command is a diagnosable condition, not a reason
                # to stop: the sweep still measures, just at the old gain.
                self.last_error = f"Could not measure the gain to scan with: {exc}"
            finally:
                self._probe_finished()

        reader.submit(command)

    def _end_scan(self) -> None:
        sweeper, self._sweeper = self._sweeper, None
        # `stop_scan` queues this unconditionally and a sweep that ends on its
        # own has already run it, so a second pass through here must not
        # repeat the work - a gain probe in particular is 340 ms of dead air.
        swept = sweeper is not None
        self._scan_source = None
        self._sweep_range_index = None
        self._sweep_gains = {}
        self._scan_wanted.clear()
        if sweeper is not None:
            self._scan_mailbox.put(
                ScanUpdate(
                    progress=sweeper.progress,
                    signals=sweeper.signals(),
                    result=sweeper.result(),
                )
            )
        with self._loan_lock:
            # Before the retune, so the reader's queue puts the window back
            # the way it was and only then moves the tuner.
            self._hand_back_window(self._resume_rate)
            self._resume_rate = None
        if swept:
            # To wherever `center_hz` says now, not to where the sweep found
            # the radio. A sweep never moves it, so the two differ only when
            # somebody tuned while it ran: a card pressed before the sweep
            # let go. Going back to the old frequency then put the radio on
            # the AM station it had left, under a readout saying 146.96 MHz.
            self.tune(self.center_hz)
            # After the retune, so the probe measures at the frequency being
            # returned to. `_probe_scan_gain` set the front end up for the
            # band that was swept, which is not the band being listened to
            # unless the user scanned the one they were already on; leaving it
            # would hand back a station 25 dB down, or a clipped one.
            self.auto_gain()
        if self.sink is not None:
            self.sink.start()
        # Queued rather than called, so it runs after the `_restart_hd` that
        # the retune above put on the queue - which would otherwise restart a
        # session started here a moment earlier and pay the acquisition twice.
        self._commands.put(self._apply_hd)
        # After that, so an HD session started there is seen and the pager
        # stream stays off; and after the retune and the probe above, so the
        # stream starts on the channel being returned to.
        self._commands.put(self._apply_pager_stream)

    def _scan_step(self) -> None:
        sweeper, source = self._sweeper, self._scan_source
        if sweeper is None or source is None:
            return
        if sweeper.complete:
            self._end_scan()
            return

        # Before the retune, so the window and the gain are already the ones
        # this stretch of dial asked for by the time any of its samples are
        # captured. The reader runs its queue in order between two reads, so
        # the tune below cannot overtake them.
        self._prepare_sweep_step(sweeper, park_audio=True)
        source.tune(sweeper.current_hz)
        iq = source.read(sweeper.dwell_samples)
        if iq is None:
            self._end_scan()
            return
        sweeper.feed(iq)
        self._publish_scan_frame(sweeper)
        self._scan_mailbox.put(
            ScanUpdate(progress=sweeper.progress, signals=sweeper.signals())
        )
        if sweeper.complete:
            self._end_scan()

    def _publish_scan_frame(self, sweeper: Sweeper) -> None:
        """Keep the spectrum and waterfall alive while the sweep runs.

        A frozen display for the length of a scan reads as a hang. This shows
        the window actually moving across the band, which is both honest and
        the best explanation of what scanning is that the app can give.
        """
        spectrum_db = sweeper.last_spectrum_db
        if spectrum_db is None or self.reader is None:
            return
        self._mailbox.put(
            DisplayFrame(
                spectrum_db=spectrum_db,
                center_hz=sweeper.last_center_hz,
                sample_rate=float(self.sample_rate),
                bin_width_hz=self._spectrum.bin_width_hz,
                channel_power_dbfs=float(np.max(spectrum_db)),
                bandwidth_hz=self._demod.bandwidth_hz,
                squelch_open=None,
                audio_latency_s=0.0,
                underruns=0 if self.sink is None else self.sink.underruns,
                ring_overruns=self.reader.ring.overruns,
            )
        )

    # -- monitoring, on the DSP thread -------------------------------------

    def _begin_monitor(self, monitor: Monitor) -> None:
        """Take the radio for the length of the session.

        Ordered exactly as `_begin_scan` is - the HD session ended first so
        the window recorded is the one being listened through, then the
        window, then the gain at the first step's frequency - because it is
        the same borrowing with a longer lease. The audio sink is *not*
        stopped here: `_run`'s parking rule owns that, and unlike every other
        excursion in the app this one legitimately plays sound part of the
        time.
        """
        if self.reader is None:
            return
        self._end_hd()
        self._end_dmr_voice()
        self._end_pager_stream()
        with self._loan_lock:
            self._monitor_resume_rate = self.sample_rate
        self._monitor = monitor
        self._monitor_source = _ReaderSource(self.reader)
        self._monitor_sweeper = self._new_monitor_sweeper()
        self._monitor_playing = False
        self._sweep_range_index = None
        self._sweep_gains = {}
        # The window and the gain for the first stretch of dial. The rest are
        # set as the sweep reaches them, exactly as they are for a scan; the
        # sink is left alone because `_run` owns the parking here.
        self._prepare_sweep_step(self._monitor_sweeper, park_audio=False)

    def _new_monitor_sweeper(self) -> Sweeper:
        """One pass of the range, as a throwaway sweeper.

        A single pass rather than the sweep's three, and that is the design
        rather than a shortcut. The sweep's persistence gate exists so that a
        list appearing after five seconds does not then reshuffle itself; here
        the ledger *is* the persistence gate, and it is a better one - a
        channel's sighting count is both what decides it is real and the
        number the user came to this screen to see.
        """
        monitor = self._monitor
        planned = self._monitor_ranges
        if not planned:
            low = monitor.low_hz if monitor is not None else 0.0
            high = monitor.high_hz if monitor is not None else 0.0
            planned = (SweepRange(low, high, float(self.sample_rate)),)
        return Sweeper(
            planned[0].low_hz,
            planned[0].high_hz,
            planned[0].sample_rate,
            fft_size=self._spectrum.fft_size,
            threshold_db=self._monitor_threshold_db,
            passes=1,
            ranges=planned,
        )

    def _monitor_command(self, action: str, frequency_hz: float) -> None:
        """A Skip, Hold or Release from the screen, run on the DSP thread.

        Queued rather than called directly for the same reason every other
        control is: the monitor's state machine is read by `_monitor_step` on
        this thread and nothing else may reach into it.
        """
        monitor = self._monitor
        if monitor is None:
            return
        if action == "skip":
            monitor.skip(frequency_hz)
        elif action == "hold":
            monitor.hold(frequency_hz)
        elif action == "unskip":
            monitor.unskip(frequency_hz)
        else:
            monitor.release_hold()
        if monitor.phase != HOLDING:
            # A skip while the radio was sitting on that very channel leaves
            # it parked with nothing to do; put it back to sweeping and drop
            # the audio with it.
            self._end_audition()
        self._monitor_mailbox.put(monitor.snapshot())

    def _end_monitor(self) -> None:
        """Give back the window, the tuner and the gain, in that order.

        Reached from `stop_monitor`, which queues it unconditionally, so like
        `_end_scan` and `_end_adsb` a second pass must not repeat the work: a
        gain probe is 340 ms of dead air.
        """
        monitor, self._monitor = self._monitor, None
        watched = monitor is not None
        self._monitor_sweeper = None
        self._monitor_source = None
        self._monitor_ranges = ()
        self._sweep_range_index = None
        self._sweep_gains = {}
        self._monitor_wanted.clear()
        self._end_audition()
        if monitor is not None:
            self._monitor_mailbox.put(monitor.snapshot())
        with self._loan_lock:
            self._hand_back_window(self._monitor_resume_rate)
            self._monitor_resume_rate = None
        if watched and self.reader is not None:
            # `center_hz` never moved, so this is a retune only in the
            # hardware's terms - the same line `_end_adsb` ends on, and for
            # the same reason.
            self.reader.tune(self.device_center_hz)
            self._probe_gain_directly("listening again")
        self._commands.put(self._apply_hd)
        self._commands.put(self._apply_pager_stream)

    def _monitor_step(self) -> None:
        """One turn of the session: either a sweep step or a moment of audio."""
        monitor = self._monitor
        if monitor is None:
            return
        if monitor.target_hz is None:
            self._monitor_sweep_step()
        else:
            self._monitor_listen_step()

    def _monitor_sweep_step(self) -> None:
        """Measure one tile, and decide what to do at the end of a pass."""
        monitor, sweeper = self._monitor, self._monitor_sweeper
        source = self._monitor_source
        if monitor is None or sweeper is None or source is None:
            return
        # Same reasoning as the scan's: the window and the gain belong to the
        # stretch of dial about to be measured, and a session watching six of
        # them crosses a boundary several times a cycle.
        self._prepare_sweep_step(sweeper, park_audio=False)
        source.tune(sweeper.current_hz)
        iq = source.read(sweeper.dwell_samples)
        if iq is None:
            self._end_monitor()
            return
        sweeper.feed(iq)
        self._publish_scan_frame(sweeper)
        if not sweeper.complete:
            return

        monitor.note_pass(sweeper.signals())
        self._monitor_mailbox.put(monitor.snapshot())
        target = monitor.choose_target()
        if target is None:
            self._monitor_sweeper = self._new_monitor_sweeper()
            return
        monitor.begin_audition(target)
        if not self._begin_audition(target):
            monitor.resume()
            self._monitor_sweeper = self._new_monitor_sweeper()
        self._monitor_mailbox.put(monitor.snapshot())

    def _begin_audition(self, frequency_hz: float) -> bool:
        """Park on one channel and build the receiver for it.

        The tuner goes `TUNE_OFFSET_HZ` past the channel and the block is
        shifted back in software, for the reason the sweep does the same
        thing: the RTL2832U's own DC offset sits at the middle of the window,
        and a narrow channel demodulated with that inside it has a thump on it
        that no amount of gain will fix. The shift keeps its phase across
        blocks, so a hold that lasts a minute has no seam in it.
        """
        monitor, source = self._monitor, self._monitor_source
        if monitor is None or source is None:
            return False
        signal = monitor.signal_at(frequency_hz)
        if signal is None:
            return False
        # Before anything is built, because both the receiver below and the
        # shifter are designed around `self.sample_rate`. A session watching
        # the AM band alongside anything else would otherwise audition an AM
        # station through whatever window the sweep happened to stop on, and
        # a 2.4 MHz window down there is the upconverter's own oscillator
        # leak drowning the station - the fault `safe_sample_rate` exists for.
        index = self._range_containing(frequency_hz)
        if index is not None:
            self._use_sweep_range(
                index,
                self._monitor_ranges[index].sample_rate,
                int(round(frequency_hz)) + TUNE_OFFSET_HZ,
                park_audio=False,
            )
        device_hz = safe_center_hz(int(round(frequency_hz)) + TUNE_OFFSET_HZ)
        key = (signal.mode, float(signal.demod_bandwidth_hz), int(self.sample_rate))
        if self._audition is None or key != self._audition_key:
            try:
                receiver = demod.create(
                    signal.mode,
                    float(self.sample_rate),
                    bandwidth_hz=float(signal.demod_bandwidth_hz),
                    volume=1.0,
                )
            except Exception as exc:  # noqa: BLE001 - never abandon the session
                # A mode or a width this window cannot build a receiver for.
                # The channel simply goes un-listened-to; the sweep carries on
                # and the ledger keeps counting it.
                self.last_error = f"Could not listen to that channel: {exc}"
                return False
            receiver.clip = False
            self._audition = receiver
            self._audition_key = key
        else:
            self._audition.reset()
        # The channel sits `frequency - device_hz` off the middle of the
        # window, which is minus the offset above; shifting by its negation
        # puts it at DC where the receiver's channel filter is centred.
        self._audition_shift = FrequencyShifter(
            float(self.sample_rate), float(device_hz) - float(frequency_hz)
        )
        self._audition_audio = []
        self._audition_frames = 0
        self._monitor_center_hz = device_hz
        # Through the sweep's own source, which submits the retune, waits for
        # the reader to run it between two reads, lets the PLL settle and
        # then empties the ring. Anything already captured belongs to the tile
        # this was sweeping a moment ago, and demodulating that as this
        # channel would be listening to the wrong frequency entirely.
        source.tune(device_hz)
        return True

    def _range_containing(self, frequency_hz: float) -> int | None:
        """Which of the watched stretches of dial a channel sits in.

        The narrowest one that holds it, for the same reason `bandplan.find`
        picks the narrowest band: a selection may legitimately contain a
        stretch nested inside another, and the specific one is the one whose
        window preference was chosen with that channel in mind.
        """
        holding = [
            index
            for index, span in enumerate(self._monitor_ranges)
            if span.low_hz <= frequency_hz <= span.high_hz
        ]
        if not holding:
            return None
        return min(holding, key=lambda index: self._monitor_ranges[index].width_hz)

    def _end_audition(self) -> None:
        """Drop the receiver and stop the sound. The sweep owns the radio again."""
        self._audition_shift = None
        self._audition_audio = []
        self._audition_frames = 0
        self._monitor_center_hz = None
        self._monitor_playing = False

    def _monitor_listen_step(self) -> None:
        """A block of a channel the monitor is auditioning or holding.

        One path for both, because they are the same receiver doing the same
        work: the only differences are which question the answer is handed to
        and whether the audio goes to the sound card.
        """
        monitor, reader = self._monitor, self.reader
        receiver = self._audition
        if monitor is None or reader is None or receiver is None:
            return
        target = monitor.target_hz
        if target is None:
            self._end_audition()
            return
        raw = reader.ring.read(self._block_bytes, timeout=0.5)
        if raw is None:
            if reader.last_error:
                self.last_error = reader.last_error
                self._end_monitor()
            return
        iq = convert.to_complex(raw)
        if self._audition_shift is not None:
            iq = self._audition_shift.process(iq)
        audio = receiver.process(iq)
        self._publish_monitor_frame(iq, receiver)
        if not audio.size:
            return

        # Classified *before* the audio chain and played after it. That order
        # is not tidiness: the AGC's whole job is to flatten the loudness
        # swings that are the strongest evidence for speech, so a verdict
        # taken from what reaches the sound card would report a rider's
        # settings rather than what is on the air.
        self._audition_audio.append(audio)
        self._audition_frames += int(audio.shape[0])
        if self._monitor_playing and self.sink is not None:
            self.sink.write(self.audio.process(audio))

        wanted = int(monitor.audition_s * demod.AUDIO_RATE)
        if self._audition_frames < wanted:
            return
        clip = np.concatenate(self._audition_audio)
        self._audition_audio = []
        self._audition_frames = 0
        verdict = voice.classify(clip, float(demod.AUDIO_RATE))
        if monitor.phase == HOLDING:
            staying = monitor.note_hold(target, verdict)
        else:
            staying = monitor.note_audition(target, verdict)
            # The first window is what decides whether this is worth hearing,
            # so the sound card only opens once the answer is yes. Opening it
            # for every audition would put a click on the front of every
            # channel the monitor merely glanced at.
            self._monitor_playing = staying
        if not staying:
            self._end_audition()
            self._monitor_sweeper = self._new_monitor_sweeper()
        self._monitor_mailbox.put(monitor.snapshot())

    def _publish_monitor_frame(
        self, iq: np.ndarray, receiver: demod.Demodulator
    ) -> None:
        """Keep the picture alive while the radio is parked on one channel.

        The spectrum is measured on the *shifted* block, so the channel being
        listened to sits in the middle of it - which is both what a listener
        expects and honest, because that is where the receiver is looking.
        The frame is therefore labelled with the channel's frequency, not with
        where the tuner is parked, which is `TUNE_OFFSET_HZ` away from it.
        """
        monitor = self._monitor
        if monitor is None or monitor.target_hz is None or self.reader is None:
            return
        if self._carry.size:
            iq = np.concatenate((self._carry, iq))
        spectrum_db = self._spectrum.process(iq)
        used = iq.size - (iq.size % self._spectrum.fft_size)
        self._carry = iq[used:].copy()
        if not spectrum_db.size:
            return
        self._mailbox.put(
            DisplayFrame(
                spectrum_db=spectrum_db,
                center_hz=float(monitor.target_hz),
                sample_rate=float(self.sample_rate),
                bin_width_hz=self._spectrum.bin_width_hz,
                channel_power_dbfs=receiver.channel_power_dbfs,
                bandwidth_hz=receiver.bandwidth_hz,
                squelch_open=None,
                audio_latency_s=0.0 if self.sink is None else self.sink.latency_s,
                underruns=0 if self.sink is None else self.sink.underruns,
                ring_overruns=self.reader.ring.overruns,
            )
        )

    # -- aircraft, on the DSP thread ---------------------------------------

    def _begin_adsb(self) -> None:
        """Take the radio to 1090 MHz and start the receiver.

        Ordered the way `_begin_scan` is, and for the same reasons: the window
        is set before the tuner moves, so the reader's queue puts both in
        place in one go, and the gain is measured last, at the frequency the
        receiver will actually run on. The audio sink is not touched here -
        `_run` parks it for as long as `self._adsb` is set, which keeps one
        mechanism responsible for parking rather than two.

        The tuner is moved directly rather than through `tune`, and that is
        the line that matters here. `center_hz` means *the frequency the user
        is listening to*, and every view reads it to decide what the radio is
        pointed at - so a screen shown during the excursion configures itself
        for 1090 MHz. Measured off air: leaving this screen took the listening
        screen through the band plan's aircraft entry, which gave an FM
        station `raw` mode and the 49.6 dB the quiet 1090 MHz band had asked
        for - 50 dB into overload, with no RDS and no stereo. A sweep borrows
        the tuner without touching `center_hz` for exactly this reason; so
        does this.
        """
        if self.reader is None:
            return
        # Before the window is recorded, for the same reason as `_begin_scan`:
        # what comes back has to be the window that was being listened
        # through, not the one HD Radio was borrowing.
        self._end_hd()
        self._end_dmr_voice()
        self._end_pager_stream()
        # ADS-B is 1 Mbit/s and the pulses are half a microsecond, so this is
        # the one feature in the app with a hard floor under the window width
        # rather than a preference about it. `safe_sample_rate` cannot narrow
        # anything at 1090 MHz - it only guards windows that would reach 0 Hz
        # - so the full rate is what arrives.
        rate = safe_sample_rate(
            ADSB_FREQUENCY_HZ, preferred_hz=int(DEFAULT_SAMPLE_RATE)
        )
        if rate < ADSB_MIN_SAMPLE_RATE_HZ:
            self._adsb_wanted.clear()
            self.last_error = (
                "Aircraft tracking needs a wider window than this radio can "
                "give at 1090 MHz."
            )
            return
        # Recorded only now, once the window is really taken. A refusal
        # takes nothing, and a window recorded as lent that nothing hands
        # back would turn every later `set_sample_rate` into a wish.
        with self._loan_lock:
            self._adsb_resume_rate = self.sample_rate
        if rate != self.sample_rate:
            self.sample_rate = rate
            self.reader.set_sample_rate(rate)
            self._apply_sample_rate(rate)
        self._adsb_center_hz = safe_center_hz(ADSB_FREQUENCY_HZ)
        # Offset tuning is carried the same way `device_center_hz` carries it,
        # so the front end's shift lands the signal in the middle and the
        # display label stays honest. The decoder itself could not care less:
        # it works on magnitude, which a frequency shift does not change.
        self.reader.tune(safe_center_hz(ADSB_FREQUENCY_HZ + self.front.offset_hz))
        self._adsb = AdsbReceiver(float(self.sample_rate))
        self._adsb_published = 0.0
        self._probe_gain_directly("aircraft tracking")

    def _probe_gain_directly(self, what: str) -> None:
        """Measure the gain wherever the tuner is now, without de-duplicating.

        Gain belongs to the band, and 1090 MHz is the quietest the app ever
        visits: an aircraft 200 km away arrives a few dB above the noise, and
        going there on the FM band's 8-12 dB would throw away most of the sky.
        `choose_gain` steps down only for clipping, so on a quiet band it
        accepts a high setting almost at once. Coming back is the same problem
        in reverse - 49.6 dB measured at 1090 MHz turns an FM station into a
        solid wall.

        Deliberately not through `auto_gain`, at either end. That suppresses a
        probe while one is already queued, and the queued one may have been
        measured somewhere else entirely: the listening screen asks for a gain
        the instant it is shown, which during an aircraft session means
        1090 MHz. Submitting directly puts this measurement behind the retune
        in the reader's queue, so it is the last word. `_probe_scan_gain`
        exists for the mirror image of this.

        It still joins the probe count, because this is 340 ms on the reader
        thread with no capture in flight and the audio has to be parked for
        it. It does not touch `_gain_pending`: that flag means "another probe
        would be redundant", which is exactly what this one is not.
        """
        reader = self.reader
        if reader is None:
            return
        self._probe_started()

        def command(device: Device) -> None:
            try:
                self.gain = choose_gain(device)
            except Exception as exc:  # noqa: BLE001 - never abandon reception
                self.last_error = f"Could not measure the gain for {what}: {exc}"
            finally:
                # In a `finally` for the same reason `auto_gain` does it: a
                # count left standing parks the audio for good.
                self._probe_finished()

        reader.submit(command)

    def _end_adsb(self) -> None:
        """Put the radio back where it was listening.

        `stop_adsb` queues this unconditionally and it is also reached when
        the window is taken below what the receiver needs, so like `_end_scan`
        a second pass must not repeat the work - a gain probe in particular is
        340 ms of dead air.
        """
        receiver, self._adsb = self._adsb, None
        was_receiving = receiver is not None
        self._adsb_wanted.clear()
        self._adsb_center_hz = None
        with self._loan_lock:
            # Before the retune, so the window is back the way it was and only
            # then does the tuner move. Same order as `_end_scan`.
            self._hand_back_window(self._adsb_resume_rate)
            self._adsb_resume_rate = None
        if was_receiving and self.reader is not None:
            # `center_hz` never moved, so this is a retune only in the
            # hardware's terms: it puts the tuner back under the frequency the
            # user believed they were on the whole time.
            self.reader.tune(self.device_center_hz)
            # After the retune, so the probe measures at the frequency being
            # returned to. 1090 MHz takes a far higher gain than any broadcast
            # band, and leaving it would hand back a clipped station.
            self._probe_gain_directly("listening again")
        # Queued for the same reason as in `_end_scan`.
        self._commands.put(self._apply_hd)
        self._commands.put(self._apply_pager_stream)

    def _feed_adsb(self, iq: np.ndarray) -> None:
        """Hand one block to the receiver and republish the sky, slowly.

        The receiver keeps its own clock from the sample count, so it is fed
        every block; only the snapshot is throttled. An aircraft reports about
        twice a second, so rebuilding the list at the block rate would sort
        the same list forty times over.
        """
        receiver = self._adsb
        if receiver is None:
            return
        receiver.process(iq)
        now = time.perf_counter()
        if now - self._adsb_published < 1.0 / ADSB_UPDATE_HZ:
            return
        self._adsb_published = now
        self._adsb_mailbox.put(receiver.snapshot())

    def _apply_adsb_rate(self, rate: int) -> None:
        """Follow a window change, or give up honestly if it is too narrow.

        Every timing number in the receiver is derived from the sample rate,
        so one that outlived a rate change would be reading a grid that had
        moved. Below the floor there is no receiver to rebuild: reception
        stops and says so, rather than sitting there decoding nothing while
        the screen claims to be listening.

        Stopping this way still hands the tuner back - otherwise it would sit
        at 1090 MHz while `center_hz` said 94.9 and the app would simply have
        gone deaf - but it keeps the window the user just asked for. Only what
        was borrowed is returned.
        """
        if self._adsb is None:
            return
        if rate >= ADSB_MIN_SAMPLE_RATE_HZ:
            self._adsb = AdsbReceiver(float(rate))
            return
        self._adsb = None
        self._adsb_wanted.clear()
        self._adsb_center_hz = None
        self._adsb_resume_rate = None
        if self.reader is not None:
            self.reader.tune(self.device_center_hz)
            self._probe_gain_directly("listening again")
        self.last_error = (
            "Aircraft tracking stopped: the window is now too narrow to "
            "read 1 Mbit/s data bursts."
        )

    # -- trunked radio, on the DSP thread ----------------------------------

    def _open_trunk(self, control_hz: int) -> None:
        """Start a session, or move the one that is running.

        Decided here rather than in `start_trunk`, because only this thread
        knows whether a session is actually running: Stop then Listen, pressed
        quickly, queues an `_end_trunk` the caller cannot see the result of,
        and a move decided on the calling thread would arrive after it and
        find nothing to move.
        """
        if self._trunk is None:
            self._begin_trunk(control_hz)
        else:
            self._move_trunk(control_hz)

    def _begin_trunk(self, control_hz: int) -> None:
        """Take the radio to a control channel and start reading it.

        `_begin_adsb`'s order, for its reasons - the window before the tuner,
        the gain last and at the channel the session will read - and
        `_begin_hd`'s two additions. Offset tuning is put away, because the
        session parks the tuner beside the channel itself and an offset of up
        to 500 kHz would put the channel outside a 240 kHz window. And the
        stream goes gapless last, after the probe, which reads the device
        directly.

        `center_hz` does not move, for the reason `_begin_adsb` gives.
        """
        if self.reader is None:
            self._trunk_wanted.clear()
            return
        # Set again on this thread: an `_end_trunk` queued by a Stop just
        # before the Listen that queued this has cleared it.
        self._trunk_wanted.set()
        self._end_hd()
        self._end_dmr_voice()
        self._end_pager_stream()
        self._trunk_resume_rate = self.sample_rate
        self._trunk_resume_offset = self.front.offset_hz
        if self._trunk_resume_offset:
            self.front.set_offset_hz(0.0)
        if self.sample_rate != TRUNK_SAMPLE_RATE_HZ:
            self.sample_rate = TRUNK_SAMPLE_RATE_HZ
            self.reader.set_sample_rate(TRUNK_SAMPLE_RATE_HZ)
            self._apply_sample_rate(TRUNK_SAMPLE_RATE_HZ)
        self._start_trunk_receiver(control_hz)
        self.reader.set_gapless(True)

    def _start_trunk_receiver(self, control_hz: int) -> None:
        """A fresh receiver, parked beside `control_hz`, with the gain measured there.

        A new receiver is a new clock, so the follower starts over with it:
        the calls it remembers having followed are stamped in the old one's
        time, and a call being followed belongs to the system being left.
        """
        self._abandon_call()
        self._trunk_log.clear()
        self._trunk_published = 0.0
        offset = self._park_trunk(control_hz)
        self._trunk = P25Receiver(float(self.sample_rate), offset)
        self._trunk_hunt = ControlHunt(control_hz)
        self._trunk_follow = Follower()
        self._probe_gain_directly("trunked radio")

    def _park_trunk(self, control_hz: int) -> float:
        """Put the tuner beside a channel; returns where it lands in the window.

        The control channel, or the voice channel of a call being followed:
        both are one 12.5 kHz channel read through the same narrow window,
        and both need the fence for the same reason.

        `TUNE_OFFSET_HZ` to one side, the sweep's own number, so the
        RTL2832U's DC spike is never on the channel - and it divides none of
        the rasters, so it is never on a neighbouring one either.

        The ring still holds whatever was captured before the retune, and a
        receiver fed it reads the *old* channel: the first live move from one
        system to another decoded one frame of the system it had just left,
        adopted that system's NAC, and refused every frame of the new one for
        as long as it ran. So a fence follows the retune: queued behind it,
        it empties the ring and sets `_trunk_fence`, and `_run` asks the
        fence *before* each read - a block read after it was set cannot hold
        anything from before the retune, and any other block is thrown away.
        The sweep does the same thing by waiting; this one cannot wait,
        because the stream it would be waiting on is the one it is reading.
        """
        center = safe_center_hz(control_hz + TUNE_OFFSET_HZ)
        self._trunk_center_hz = center
        reader = self.reader
        if reader is not None:
            fence = self._trunk_fence
            fence.clear()
            reader.tune(center)

            def settled(_device: Device) -> None:
                reader.ring.clear()
                fence.set()

            reader.submit(settled)
        return float(control_hz - center)

    def _move_trunk(self, control_hz: int) -> None:
        """Read a different system, or another site of this one.

        A new site is a new receiver - its identity, its channel plans and
        its neighbours are its own - but the window, the offset and the
        stream stay borrowed, so nothing is handed back to be taken again.
        The gain is measured afresh, because another site is another
        transmitter at another distance.
        """
        if self.reader is None:
            return
        self._start_trunk_receiver(control_hz)

    def _hop_trunk(self, control_hz: int) -> None:
        """Follow the system to another of its own control channels.

        The receiver keeps its decoder and its clock - see
        `P25Receiver.retune` - so the talkgroups heard so far stay on the
        screen. No gain probe: it is the same site, and while the hunt is
        cycling a probe at each stop would be 340 ms of every five spent
        reading nothing.
        """
        receiver = self._trunk
        if receiver is None:
            return
        receiver.retune(self._park_trunk(control_hz))

    def _end_trunk(self) -> None:
        """Put the radio back where it was listening.

        Everything borrowed goes back in the order it was taken, as
        `_end_hd` puts it: the stream first, because nothing after it may
        touch the device while a stream is running, then the offset, the
        window, the frequency, and a gain measured at the frequency being
        returned to. Reached twice when Stop is pressed after the page has
        already been left, so a second pass must not repeat the probe.

        The voice decoder goes last, after the radio is back: stopping a
        child process can take a second, and that second is better spent
        with the station already playing than with the tuner still parked.

        Recording calls ends here too, first, with the call it was writing:
        it records a session and there is no longer one.
        """
        self._end_trunk_repro()
        self._abandon_call()
        self._trunk = None
        self._trunk_hunt = None
        self._trunk_wanted.clear()
        self._trunk_center_hz = None
        borrowed = self._trunk_resume_rate is not None
        if borrowed and self.reader is not None:
            self.reader.set_gapless(False)
        if self._trunk_resume_offset:
            self.front.set_offset_hz(self._trunk_resume_offset)
            self._trunk_resume_offset = 0.0
        if self._trunk_resume_rate is not None:
            if self._trunk_resume_rate != self.sample_rate:
                self.sample_rate = self._trunk_resume_rate
                if self.reader is not None:
                    self.reader.set_sample_rate(self.sample_rate)
                self._apply_sample_rate(self.sample_rate)
            self._trunk_resume_rate = None
        if borrowed and self.reader is not None:
            self.reader.tune(self.device_center_hz)
            self._probe_gain_directly("listening again")
        # Queued for the same reason as in `_end_scan`.
        self._commands.put(self._apply_hd)
        self._commands.put(self._apply_pager_stream)
        decoder, self._trunk_voice = self._trunk_voice, None
        if decoder is not None:
            decoder.stop()
        self._trunk_voice_error = ""
        self._trunk_refused = None

    def _feed_trunk(self, iq: np.ndarray, fresh: bool = True) -> np.ndarray:
        """Hand one block to the receiver, follow the system, republish slowly.

        The receiver is fed every block - its clock is the sample count - and
        the hunt is asked every block too, because it is two comparisons;
        only the snapshot, which sorts every call and talkgroup, is throttled.
        `fresh` is whether the fence was up before the block was read; a
        block that was not is from wherever the tuner was before, and is
        dropped whole, though the time it covers still passes. See
        `_park_trunk`.

        Returns the audio of a call being followed, or nothing. Which call to
        go to is asked whenever a grant arrives, so a new call is joined
        within a block of the system announcing it, and at the publish rate
        otherwise - for a call that was waiting behind another one.
        """
        receiver, hunt = self._trunk, self._trunk_hunt
        if receiver is None or hunt is None:
            return _NO_AUDIO
        if self._trunk_follow.following is not None:
            return self._feed_call(iq, fresh)
        if not fresh:
            receiver.idle(len(iq))
            return _NO_AUDIO
        found = receiver.process(iq)
        self._trunk_log.extend(found)
        move = hunt.step(receiver.seconds, receiver.last_frame)
        if move is not None:
            self._hop_trunk(move)
        prefs = self._follow_prefs()
        granted = (
            prefs.enabled
            and move is None
            and any(
                tsbk.mfid == MFID_STANDARD and tsbk.opcode in _GRANTS for tsbk in found
            )
        )
        now = time.perf_counter()
        due = now - self._trunk_published >= 1.0 / TRUNK_UPDATE_HZ
        if not (due or granted):
            return _NO_AUDIO
        state = receiver.snapshot()
        if due:
            # From the snapshot rather than the messages: the decoder has
            # already turned channel numbers into frequencies, which the hunt
            # needs.
            hunt.learn(state)
        if prefs.enabled and move is None:
            target = self._trunk_follow.choose(receiver.seconds, state, prefs)
            if target is not None:
                self._follow(target, state)
        if due:
            self._publish_trunk(state, now)
        return _NO_AUDIO

    def _trunk_audio(self, iq: np.ndarray, fresh: bool = True) -> np.ndarray:
        """One block of a trunked session: the call's audio to play, if any.

        After the AGC and before the volume - what the speakers get is the
        caller's to finish - and only while the call is still being
        followed: the block that ended it is the tail of a call already
        left. The Trunked screen's recorder is handed the block here, call
        or quiet, so that what is recorded is exactly what is played.
        """
        block = self._feed_trunk(iq, fresh=fresh)
        call = _NO_AUDIO
        if block.size and self._trunk_follow.following is not None:
            call = self.audio.body(block)
        self._service_trunk_repro(call, len(iq))
        return call

    def _publish_trunk(self, state: P25State, now: float) -> None:
        hunt = self._trunk_hunt
        if hunt is None:
            return
        self._trunk_published = now
        decoder = self._trunk_voice
        receiver = self._trunk
        clock = receiver.seconds if receiver is not None else state.seconds
        prefs = self._follow_prefs()
        follower = self._trunk_follow
        why = tuple(
            (call.key, follower.why_not(call, state, prefs, clock))
            for call in state.calls
        )
        self._trunk_mailbox.put(
            TrunkUpdate(
                state=state,
                requested_hz=hunt.requested_hz,
                listening_hz=hunt.current_hz,
                hops=hunt.hops,
                log=tuple(self._trunk_log),
                following=self._trunk_follow.following,
                outcome=self._trunk_follow.last,
                voice=None if decoder is None else decoder.snapshot(),
                prefs=self._trunk_prefs,
                voice_error=self._trunk_voice_error,
                why=why,
                regaining=receiver is not None
                and hunt.regaining(clock, receiver.last_frame),
            )
        )

    # -- trunked voice, on the DSP thread ----------------------------------

    def _follow_prefs(self) -> FollowPrefs:
        """The user's choices, unless the decoder has just refused to act on them.

        A start that failed - the decoder missing, or Windows refusing it -
        would fail again at the next grant, a few tenths of a second later,
        and again after that. So the choices that met the failure are put
        aside until the user asks for calls again with new ones, which is
        also when the message saying why is cleared. Turning calls off in
        the meantime keeps the message: the page does exactly that, to untick
        its button, and the reason has to outlast it.
        """
        prefs = self._trunk_prefs
        refused = self._trunk_refused
        if refused is None:
            return prefs
        if prefs is refused or not prefs.enabled:
            return replace(prefs, enabled=False)
        self._trunk_refused = None
        self._trunk_voice_error = ""
        return prefs

    def _refuse(self, message: str) -> None:
        self._trunk_voice_error = message
        self._trunk_refused = self._trunk_prefs

    def _follow(self, target: Target, state: P25State) -> None:
        """Leave the control channel for a call.

        The decoder is started for this system and phase if it is not already
        running for them, and is otherwise told a new call is coming, which is
        cheap. The tuner is parked beside the call exactly as it is beside
        the control channel, fence and all. The gain is the control channel's:
        the voice channels come from the same towers, and a probe would cost
        the first 340 ms of every call.
        """
        receiver = self._trunk
        if receiver is None or self.reader is None:
            return
        setup = VoiceSetup(
            mode=PHASE_2 if target.tdma else PHASE_1,
            wacn=state.wacn,
            system_id=state.system_id,
            nac=state.nac,
        )
        decoder = self._trunk_voice
        if (
            decoder is None
            or decoder.setup != setup
            or not decoder.running
            or decoder.needs_restart(target.slot)
        ):
            if decoder is None:
                decoder = VoiceDecoder(audio_rate=demod.AUDIO_RATE)
            if not decoder.start(setup, target.slot):
                self._refuse(
                    decoder.snapshot().error or "The voice decoder would not start."
                )
                self._trunk_voice = None
                return
            self._trunk_voice = decoder
        else:
            decoder.begin(target.slot)
        offset = self._park_trunk(target.frequency_hz)
        self._trunk_channel = VoiceChannel(float(self.sample_rate), offset)
        self._trunk_follow.arrive(receiver.seconds, target)
        receiver.decoder.listen(target.talkgroup)
        self._trunk_playing = False

    def _feed_call(self, iq: np.ndarray, fresh: bool) -> np.ndarray:
        """One block of a call: to the decoder, and its audio back.

        The receiver's clock keeps running, so the follower's timers and the
        call list stay in the same time as everything else; and the call
        being played is kept on the list by its voice, since its grant
        cannot be heard repeating from here.
        """
        receiver, follower = self._trunk, self._trunk_follow
        decoder, channel = self._trunk_voice, self._trunk_channel
        target = follower.following
        if receiver is None or target is None:
            return _NO_AUDIO
        receiver.idle(len(iq))
        now = receiver.seconds
        if decoder is None or channel is None:
            self._unfollow(DECODER)
            return _NO_AUDIO
        if fresh:
            decoder.feed(channel.process(iq))
        block = decoder.audio()
        if block.size and float(np.max(np.abs(block))) > VOICE_FLOOR:
            follower.heard(now)
            receiver.decoder.heard(target.talkgroup, now)
        reason = follower.step(
            now, self._follow_prefs(), decoder.slot_state(target.slot), decoder.running
        )
        if reason is not None:
            self._unfollow(reason)
        wall = time.perf_counter()
        if wall - self._trunk_published >= 1.0 / TRUNK_UPDATE_HZ:
            self._publish_trunk(receiver.snapshot(), wall)
        return block

    def _unfollow(self, reason: str) -> None:
        """Back to the control channel after a call, with everything it knew.

        The receiver resumes rather than starting again - see
        `P25Receiver.resume` - and the hunt counts its patience from the
        return, because the silence while the radio was away was not the
        control channel going quiet.
        """
        receiver, hunt, follower = self._trunk, self._trunk_hunt, self._trunk_follow
        now = receiver.seconds if receiver is not None else 0.0
        follower.leave(now, reason)
        self._trunk_channel = None
        self._trunk_playing = False
        decoder = self._trunk_voice
        if decoder is not None:
            # Whatever is still on its way from the call just left must not
            # be the first thing heard of the next one.
            decoder.audio()
            if not decoder.running:
                self._refuse(decoder.snapshot().error or "The voice decoder stopped.")
                decoder.stop()
                self._trunk_voice = None
        if receiver is None or hunt is None:
            return
        receiver.decoder.listen(None)
        receiver.resume(self._park_trunk(hunt.current_hz))
        hunt.returned(now)

    def _abandon_call(self) -> None:
        """Forget a call being followed, for a caller that is moving the radio itself."""
        follower = self._trunk_follow
        if follower.following is None:
            return
        receiver = self._trunk
        follower.leave(receiver.seconds if receiver is not None else 0.0, MOVED)
        if receiver is not None:
            receiver.decoder.listen(None)
        self._trunk_channel = None
        self._trunk_playing = False

    # -- HD Radio, on the DSP thread ---------------------------------------

    def _hd_possible(self) -> bool:
        """Whether a session could run right now.

        Every one of these can change under the user, which is why the answer
        is recomputed rather than remembered: a decoder to run, broadcast FM
        to point it at, and a radio that is not already on loan to a sweep or
        to the aircraft screen. `wfm` is the test for the band because HD
        Radio is an FM-band standard - on any other mode there is nothing for
        nrsc5 to find, and it would spend the whole session saying so.
        """
        return (
            self.hd_enabled
            and not self._hd_gave_up
            and self.mode == "wfm"
            and self.reader is not None
            and self._sweeper is None
            and self._adsb is None
            and self._trunk is None
            and hdradio.available()
        )

    def _apply_hd(self) -> None:
        """Bring the session into line with what is currently possible."""
        if self._hd_possible():
            if self._hd is None:
                self._begin_hd()
        elif self._hd is not None:
            self._end_hd()

    def _begin_hd(self) -> None:
        """Hand the station over to the digital decoder.

        Shaped like `_begin_adsb`, for the same reasons, with one difference
        that matters: **the frequency does not move.** HD Radio rides on the
        same carrier as the analog broadcast, so this borrows the window and
        nothing else, and `center_hz` stays exactly where the listener put it.

        What it borrows is unusual enough to state plainly. 1,488,375 S/s is
        fixed by the NRSC-5 standard and is not a whole multiple of 48 kHz -
        31.0078 - so for as long as this holds the radio there is **no
        demodulator at all**: `_rebuild` has nothing it can build and the
        analog audio path is not running. That is why the digital programme
        replaces the sound rather than being mixed into it, and it is the one
        thing to hold in mind for the rest of this section.

        Ordered the way the other two excursions are: the window before the
        tuner, the gain last and at the window the session will run through.
        """
        if self.reader is None or self._hd is not None:
            return
        if not self._start_hd_decoder():
            return
        self._hd_resume_rate = self.sample_rate
        # Offset tuning is put away for the duration. The decoder reads the
        # raw bytes off the ring, ahead of the front-end chain, so a shift
        # applied in software never reaches it - nrsc5 would be handed a
        # station sitting a few hundred kHz off the middle of its window and
        # would search for a frame that was not there. It comes back with the
        # window.
        self._hd_resume_offset = self.front.offset_hz
        moved = self._hd_resume_offset != 0.0
        if moved:
            self.front.set_offset_hz(0.0)
        self.sample_rate = HD_SAMPLE_RATE_HZ
        self.reader.set_sample_rate(HD_SAMPLE_RATE_HZ)
        self._apply_sample_rate(HD_SAMPLE_RATE_HZ)
        if moved:
            self.reader.tune(self.device_center_hz)
        # Narrowing from 2.4 MS/s takes the neighbouring channels out of the
        # window, which is headroom the front end can spend - and the digital
        # sidebands sit 12 to 18 dB below the carrier, so it is headroom the
        # part we are here for actually needs. Free at this moment either
        # way: nothing is playing for the next few seconds regardless.
        self._probe_gain_directly("HD Radio")
        # Last, and that order is the whole of it: the probe reads the
        # device directly, which cannot happen while a stream is running.
        # From here on several USB transfers stay in flight, because the
        # gap between one read and the next is the difference between this
        # decoding and not - see `core/reader.py`.
        self.reader.set_gapless(True, GAPLESS_BYTES)

    def _start_hd_decoder(self) -> bool:
        """Launch nrsc5 for the current station and programme.

        Touches neither the window nor the gain, so `_restart_hd` can use it
        for a programme change without paying for either.
        """
        radio = HdRadio(program=self.hd_program, audio_rate=demod.AUDIO_RATE)
        if not radio.start():
            # A build with no decoder, or one somebody deleted. The switch
            # goes off rather than sitting on over silence.
            self.hd_enabled = False
            self.hd_message = (
                radio.snapshot().error or "The HD Radio decoder would not start."
            )
            self.last_error = self.hd_message
            return False
        self._hd = radio
        self._hd_acquired = False
        self._hd_started = time.perf_counter()
        self._hd_key = (int(self.center_hz), self.hd_program)
        self.hd_message = ""
        return True

    def _restart_hd(self) -> None:
        """Point the decoder at whatever the radio is on now.

        nrsc5 locks onto one carrier and one programme and neither can be
        changed by talking to it, so a new station or a new subchannel costs
        a new process and the acquisition with it. The window and the gain
        are already right, so nothing else moves - and a retune that did not
        actually go anywhere costs nothing at all.
        """
        radio = self._hd
        if radio is None:
            return
        if self._hd_key == (int(self.center_hz), self.hd_program):
            return
        self._hd = None
        radio.stop()
        if not self._start_hd_decoder():
            self._end_hd()

    def _end_hd(self) -> None:
        """Give the station back to the analog receiver.

        Everything borrowed goes back in the order it was taken - the offset,
        then the window, then the frequency, then a fresh gain measurement at
        the window being returned to. Putting the window back is what rebuilds
        the demodulator, so it is also the moment the analog path exists
        again.

        Reached from several directions and sometimes twice, so like
        `_end_scan` and `_end_adsb` it must not repeat the work: a gain probe
        is 340 ms of dead air.
        """
        radio, self._hd = self._hd, None
        if radio is not None:
            radio.stop()
        self._hd_acquired = False
        self._hd_key = None
        borrowed = self._hd_resume_rate is not None
        if borrowed and self.reader is not None:
            # Before everything below, because none of it can touch the
            # device until the stream has been torn down: a rate change, a
            # retune and a gain probe all talk to it directly.
            self.reader.set_gapless(False)
        if self._hd_resume_offset:
            self.front.set_offset_hz(self._hd_resume_offset)
            self._hd_resume_offset = 0.0
        if self._hd_resume_rate is not None:
            if self._hd_resume_rate != self.sample_rate:
                self.sample_rate = self._hd_resume_rate
                if self.reader is not None:
                    self.reader.set_sample_rate(self.sample_rate)
                self._apply_sample_rate(self.sample_rate)
            self._hd_resume_rate = None
        if borrowed and self.reader is not None:
            self.reader.tune(self.device_center_hz)
            self._probe_gain_directly("listening again")
        # The mode may have changed to a two-way channel while HD held the
        # radio, in which case the pager decoder has been attached and waiting
        # for the stream this session was using.
        self._apply_pager_stream()

    def _feed_hd(self, raw: np.ndarray) -> np.ndarray:
        """Give the decoder a block and take back whatever it has finished.

        The bytes go across untouched: `cu8` on nrsc5's stdin is byte for
        byte what the ring buffer already holds, so the whole conversion is
        the absence of one.
        """
        radio = self._hd
        if radio is None:
            return _NO_AUDIO
        radio.feed(raw)
        if not radio.running:
            self.hd_message = radio.snapshot().error or "The HD Radio decoder stopped."
            self._end_hd()
            return _NO_AUDIO
        audio = radio.audio()
        if audio.shape[0]:
            return audio
        if (
            not self._hd_acquired
            and time.perf_counter() - self._hd_started > HD_ACQUIRE_TIMEOUT_S
        ):
            # This station does not carry HD, or does not carry it strongly
            # enough to decode indoors. Falling back is the whole reason the
            # switch survives it: leaving a receiver silent because a digital
            # signal it never advertised failed to appear is exactly the kind
            # of dead end a beginner cannot diagnose.
            self._hd_gave_up = True
            self.hd_message = (
                "Could not pick up HD Radio here - playing the normal "
                "broadcast instead."
            )
            self._end_hd()
        return _NO_AUDIO

    def _apply_sample_rate(self, rate: int) -> None:
        """Rebuild everything that was built around the old rate.

        The spectrum and the demodulator both bake the rate into their filter
        design, and `_publish_scan_frame` reports this spectrum's bin width
        alongside the sweeper's data - so letting the two disagree would put
        every frequency on the display wrong.
        """
        # The ring was emptied when the rate changed, so the sink is about to
        # run dry for as long as it takes to refill. That starvation is
        # expected, and letting it land in the underrun count is how the one
        # number that reports a real audio fault stops meaning anything -
        # measured at 25 underruns for a single hop from FM down to the AM
        # band. Same reasoning as `_begin_scan`; `start` re-primes with
        # silence and keeps the running total.
        if self.sink is not None:
            self.sink.stop()
        self._block_bytes = dsp_block_bytes_for(rate)
        # Samples captured at the old rate must not end up in a frame measured
        # at the new one.
        self._carry = np.empty(0, dtype=np.complex64)
        self._spectrum = Spectrum(
            fft_size=self._spectrum.fft_size,
            sample_rate=float(rate),
            window=self._spectrum.window_name,
            smoothing=self._spectrum.smoothing,
        )
        # Every filter in the front-end chain was designed around the old
        # rate, and a DC tracker with a quarter-second time constant at
        # 2.4 MS/s is a two-and-a-half second one at 240 kS/s.
        self.front.set_sample_rate(float(rate))
        # HD Radio's 1,488,375 S/s is not a whole multiple of 48 kHz, and
        # `demod.create` refuses rather than silently resampling by an
        # awkward ratio - which is right, and is why the check is here rather
        # than a try/except around it. There is no demodulator to build at
        # that window and none is needed; `_run` is feeding nrsc5 instead.
        # What the demodulator *would* be is kept on `_wanted_mode` and
        # `_wanted_bandwidth_hz`, so `_end_hd` putting the window back is
        # also what builds it again, with any choice made in the meantime.
        if rate % demod.AUDIO_RATE == 0:
            self._rebuild(self._wanted_mode, self._wanted_bandwidth_hz)
        self._apply_adsb_rate(rate)
        if self.sink is not None:
            self.sink.start()
            # Say so, whatever `_run` last believed. A rate change inside a
            # parked stretch leaves the loop thinking the audio is still
            # parked, so it never parks it again and the sink plays into
            # whatever comes next - which for the way back from the aircraft
            # screen into an HD session is a gain probe and a five-second
            # acquisition. Measured at 162 underruns on exactly that path.
            self._sink_parked = False

    def _apply_display(
        self, fft_size: int | None, window: str | None, smoothing: float | None
    ) -> None:
        current = self._spectrum
        self._spectrum = Spectrum(
            fft_size=current.fft_size if fft_size is None else int(fft_size),
            sample_rate=float(self.sample_rate),
            window=current.window_name if window is None else window,
            smoothing=current.smoothing if smoothing is None else float(smoothing),
        )
        # Samples gathered for the old transform are the wrong length for the
        # new one, and half a frame of them would put a seam in the first row.
        self._carry = np.empty(0, dtype=np.complex64)

    def _apply_deemphasis(self) -> None:
        """Override the mode's own de-emphasis, if the user asked for one.

        Set on the instance rather than plumbed through `demod.create`,
        because only the FM modes have the stage at all and the factory takes
        one keyword set for every mode.
        """
        if self.deemphasis_us == "auto" or not hasattr(self._demod, "deemphasis"):
            return
        self._demod.deemphasis = (
            None
            if self.deemphasis_us is None
            else Deemphasis(self._demod.if_rate, float(self.deemphasis_us))
        )

    def _apply_if_noise_reduction(self) -> None:
        self._demod.if_stage = (
            SpectralNoiseReduction(
                self._demod.if_rate,
                complex_input=True,
                reduction_db=self.if_reduction_db,
            )
            if self.if_noise_reduction
            else None
        )

    def _apply_rds(self) -> None:
        """Attach or detach the RDS receiver, on the DSP thread.

        Three things have to be true at once, and all of them can change under
        the user: broadcast FM, the feature on, and an IF wide enough to still
        contain a subcarrier 57 kHz off centre. Narrowing the channel filter
        past about 120 kHz removes RDS from the signal itself - so the
        receiver goes away rather than sitting there decoding nothing.
        """
        wanted = (
            self.rds_enabled
            and hasattr(self._demod, "mpx_sink")
            and self._demod.if_rate >= MIN_IF_RATE_HZ
            and self._demod.bandwidth_hz >= 2.0 * 60_000.0
        )
        if not wanted:
            self._rds = None
        elif self._rds is None or self._rds.if_rate != self._demod.if_rate:
            self._rds = RdsReceiver(self._demod.if_rate)
        if hasattr(self._demod, "mpx_sink"):
            self._demod.mpx_sink = self._rds

    def _reset_rds(self) -> None:
        if self._rds is not None:
            self._rds.reset()

    def _apply_pager(self) -> None:
        """Attach or detach the pager decoder, on the DSP thread.

        The same shape as `_apply_rds` with the conditions turned round.
        Pager data is not a subcarrier riding above the audio, it *is* the
        deviation - so what it needs is a two-way FM channel rather than a
        broadcast one. The upper bound on the bandwidth is what keeps it off
        broadcast FM, where it would find nothing and cost CPU for the whole
        time somebody was listening to music.

        One decoder, and it runs both protocols: which of POCSAG and FLEX a
        channel carries is not something the band plan can say, so
        `decode/pager.py` lets each find its own sync word and reports
        whichever did.
        """
        wanted = (
            self.pager_enabled
            and hasattr(self._demod, "data_sink")
            and self._demod.if_rate >= PAGER_MIN_IF_RATE_HZ
            and 10_000.0 <= self._demod.bandwidth_hz <= 50_000.0
        )
        if not wanted:
            self._pager = None
        elif self._pager is None or self._pager.if_rate != self._demod.if_rate:
            self._pager = PagerReceiver(self._demod.if_rate)
        if hasattr(self._demod, "data_sink"):
            self._demod.data_sink = self._pager
        self._apply_watches()
        self._apply_pager_stream()

    def _apply_watches(self) -> None:
        """Watch for a control channel and for DMR, or stop, on the DSP thread.

        On a narrow FM channel only - what a control channel is tuned as,
        what tuning into either trunked band chooses by itself, and what
        every two-way band is - and on a window the channel rate divides,
        which is every rate the app offers. Not switchable: a look every two
        seconds is a fraction of a percent of a core each, and what follows
        happens only on a channel that is one, where the alternative is a
        buzz with nothing said.

        A DMR channel's decoder was started for the channel as cut out of
        this window, so a new window, or none, is a new decoder.
        """
        wanted = (
            getattr(self._demod, "mode", "") == "nfm"
            and 6_000.0 <= self._demod.bandwidth_hz <= 25_000.0
            and self.sample_rate % P25_CHANNEL_RATE_HZ == 0
        )
        rate = float(self.sample_rate)
        if not wanted:
            self._p25_watch = None
            if self._dmr_watch is not None:
                self._dmr_watch = None
                self._end_dmr_voice()
            return
        if self._p25_watch is None or self._p25_watch.sample_rate != rate:
            self._p25_watch = ControlWatch(self.sample_rate)
        if self._dmr_watch is None or self._dmr_watch.sample_rate != rate:
            self._dmr_watch = DmrWatch(self.sample_rate)
            self._end_dmr_voice()

    def _reset_pager(self) -> None:
        if self._pager is not None:
            self._pager.reset()
        if self._p25_watch is not None:
            self._p25_watch.reset()
        if self._dmr_watch is not None:
            self._dmr_watch.reset()
        # A new frequency is a new channel, and a new decoder if it is DMR.
        self._end_dmr_voice()
        self._dmr_refused = False
        self._dmr_error = ""
        # A new frequency is a channel that has not yet earned the stream.
        self._apply_pager_stream()

    def _pager_stream_wanted(self) -> bool:
        """Whether the reader should be streaming for the listening path's decoders.

        The pager decoder's, the control-channel watch's and a DMR
        channel's decoder's: only once the channel has been shown to carry
        FLEX, to be a control channel, or to be DMR worth playing - block
        reads lost 3.5-7% of a DMR channel's bursts even unloaded - and only
        while the radio is nobody else's. A sweep and a monitor
        session retune constantly, and a stream that has to be torn down
        around every command would make each step dearer; the aircraft
        screen, HD Radio and a trunked session each hold the radio in a mode
        where neither is fed, and HD and a trunked session run a stream of
        their own.
        """
        earned = (
            (self._pager is not None and self._pager.flex_heard)
            or (self._p25_watch is not None and self._p25_watch.recognised)
            or self._dmr_voice is not None
        )
        return (
            earned
            and self.reader is not None
            and self._hd is None
            and self._sweeper is None
            and self._monitor is None
            and self._adsb is None
            and self._trunk is None
        )

    def _apply_pager_stream(self) -> None:
        """Bring the reader into line with `_pager_stream_wanted`, on the DSP thread.

        Submits only on a change, because switching costs a stream restart
        and this is asked on every block, on every rebuild and at the end of
        every excursion.
        """
        wanted = self._pager_stream_wanted()
        if wanted == self._pager_stream:
            return
        self._pager_stream = wanted
        if self.reader is not None:
            self.reader.set_gapless(wanted)

    def _end_pager_stream(self) -> None:
        """Back to block reads, before anything borrows the radio.

        Called where `_end_hd` is, and for the same reason: everything an
        excursion does next talks to the device, and a stream in flight turns
        each of those into a teardown and a restart.
        """
        if not self._pager_stream:
            return
        self._pager_stream = False
        if self.reader is not None:
            self.reader.set_gapless(False)

    # -- the listening path, and a DMR channel's voice, on the DSP thread ----

    def _listen(self, iq: np.ndarray) -> np.ndarray:
        """One block of the listening path: the audio to play, before the volume.

        The demodulator always runs - the meter, the squelch and the pager
        tap read it - and so do the watches, on the window as the
        demodulator saw it, after the front end, so the channel listened to
        is at its centre. On a DMR channel being played, the decoder's
        audio takes the demodulator's place in front of the audio chain,
        where HD Radio's does, so volume, mute, the AGC and the recorder
        follow it with no code of their own; the demodulator's is set aside.
        """
        demodulated = self._demod.process(iq)
        if self._p25_watch is not None:
            self._p25_watch.feed(iq)
        if self._dmr_watch is not None:
            self._dmr_watch.feed(iq)
        voice = self._digital_voice(iq)
        if (
            self._pager is not None
            or self._p25_watch is not None
            or self._dmr_watch is not None
        ):
            # The block just demodulated may have been the frame that proves
            # this channel is FLEX, a control channel or DMR worth playing.
            self._apply_pager_stream()
        if voice is None:
            return self.audio.body(demodulated)
        return self.audio.body(voice) if voice.size else _NO_AUDIO

    def _dmr_wanted(self) -> bool:
        """Whether this channel's voice should be coming from the decoder.

        A channel the air has confirmed is DMR, that is not a trunked
        system's control channel - which is data, and plays nothing - with
        the switch on and no failed start since anything changed.
        """
        watch = self._dmr_watch
        reading = None if watch is None else watch.snapshot()
        return (
            self.digital_voice_enabled
            and not self._dmr_refused
            and reading is not None
            and reading.playable
        )

    def _digital_voice(self, iq: np.ndarray) -> np.ndarray | None:
        """The decoder's audio for one block, or None to play the demodulator.

        Starts the decoder the first time the channel is worth playing and
        stops it when it is not; an empty block is a decoder with nobody to
        play, which is silence and not the buzz. Never blocks: a decoder
        that has to go is stopped on a thread of its own (`_retire`).
        """
        watch = self._dmr_watch
        if watch is None or not self._dmr_wanted():
            if self._dmr_voice is not None:
                self._end_dmr_voice()
            return None
        reading = watch.snapshot()
        assert reading is not None
        setup = dmrvoice.setup_for(reading)
        decoder = self._dmr_voice
        if decoder is not None and not decoder.running:
            self._refuse_dmr(decoder.snapshot().error or "The voice decoder stopped.")
            return None
        if decoder is None or decoder.setup != setup:
            decoder = self._start_dmr_voice(setup)
            if decoder is None:
                return None
        channel = self._dmr_channel
        if channel is not None:
            decoder.feed(channel.process(iq))
        slots = decoder.slots()
        decoder.play_slots(self._dmr_slots.step(slots))
        block = decoder.audio()
        if self._dmr_slots.silenced(slots):
            block = _NO_AUDIO
        if self._dmr_audible and not decoder.playing:
            # A second of nothing: the transmission is over, and the sound
            # card is let go on the next pass.
            self._dmr_audible = False
        return block

    def _start_dmr_voice(self, setup: VoiceSetup) -> VoiceDecoder | None:
        """A decoder for the channel listened to; None, with a reason, if not."""
        self._end_dmr_voice()
        decoder = VoiceDecoder(audio_rate=demod.AUDIO_RATE)
        if not decoder.start(setup, self.dmr_slot):
            self._refuse_dmr(
                decoder.snapshot().error or "The voice decoder would not start."
            )
            return None
        self._dmr_voice = decoder
        # The listening path has already put the channel at the centre of
        # its window, so the channel is cut out with no shift.
        self._dmr_channel = VoiceChannel(float(self.sample_rate), 0.0)
        self._dmr_slots = SlotRule(self.dmr_slot)
        self._dmr_audible = False
        self._dmr_error = ""
        return decoder

    def _refuse_dmr(self, message: str) -> None:
        """Say why the decoder is not playing, and go back to the demodulator."""
        self._dmr_error = message
        self._dmr_refused = True
        self._end_dmr_voice()

    def _end_dmr_voice(self) -> None:
        """Let the decoder go and play the demodulator again. Never blocks.

        Called where `_end_hd` is, before anything borrows the radio, and
        at every retune and every new window: a new channel is a new
        decoder. The stream it earned is the caller's to give back.
        """
        decoder, self._dmr_voice = self._dmr_voice, None
        self._dmr_channel = None
        self._dmr_audible = False
        self._dmr_slots = SlotRule(self.dmr_slot)
        if decoder is not None:
            self._retire(decoder)

    def _retire(self, decoder: VoiceDecoder) -> None:
        """Stop a decoder on a thread of its own, so the radio plays on meanwhile."""
        thread = threading.Thread(target=decoder.stop, name="voice-stop", daemon=True)
        thread.start()
        self._retiring = [old for old in self._retiring if old.is_alive()]
        self._retiring.append(thread)

    def _join_retired(self, timeout: float | None = None) -> None:
        """Wait for decoders still being stopped: none may outlive the app."""
        for thread in self._retiring:
            thread.join(timeout)
        self._retiring = [old for old in self._retiring if old.is_alive()]

    def _retry_digital_voice(self) -> None:
        """Something changed that may let the decoder start: try again."""
        self._dmr_refused = False
        self._dmr_error = ""

    def _apply_dmr_slot(self) -> None:
        """The user's choice of slot, from the next block on, with no restart."""
        self._dmr_slots.preferred = self.dmr_slot

    def _dmr_status(self) -> DmrStatus | None:
        """What the screen is told about a DMR channel, or None if it is not one."""
        watch = self._dmr_watch
        reading = None if watch is None else watch.snapshot()
        if reading is None:
            return None
        decoder = self._dmr_voice
        return DmrStatus(
            reading=reading,
            enabled=self.digital_voice_enabled,
            voice=None if decoder is None else decoder.snapshot(),
            slot=self._dmr_slots.playing,
            audible=self._dmr_audible,
            error=self._dmr_error,
        )

    def _dmr_call_note(self) -> CallNote | None:
        """The notes' word for the transmission being played, as the decoder reads it.

        The shape *Record calls* already writes, with the colour code where a
        trunked call has its phase: a conventional channel's talkgroup means
        something only on that channel, and the colour code is what tells
        two repeaters on one frequency apart.
        """
        decoder = self._dmr_voice
        slot = self._dmr_slots.playing
        if decoder is None or slot is None:
            return None
        state = next((each for each in decoder.slots() if each.slot == slot), None)
        if state is None or not state.active or state.talkgroup is None:
            return None
        return CallNote(
            talkgroup=state.talkgroup,
            radio=state.source,
            frequency_hz=int(self.center_hz),
            slot=slot,
            mode=dmrvoice.DMR,
            colour_code=state.colour_code,
            alias=state.alias,
        )

    def _apply_stereo(self) -> None:
        """Attach or detach the stereo decoder, on the DSP thread.

        The same three conditions as RDS, for the same reasons, with one
        number changed: the difference channel sits at 23-53 kHz rather than
        at 57, so it survives a slightly narrower IF. Narrowing the channel
        filter past about 106 kHz removes it from the signal, at which point
        the honest thing is to stop claiming the station is in stereo.
        """
        wanted = (
            self.stereo_enabled
            and hasattr(self._demod, "stereo")
            and self._demod.if_rate >= MIN_MPX_RATE_HZ
            and self._demod.bandwidth_hz >= 2.0 * 53_000.0
        )
        if not wanted:
            self._stereo = None
        elif self._stereo is None or self._stereo.sample_rate != self._demod.if_rate:
            self._stereo = StereoDecoder(self._demod.if_rate)
        if self._stereo is not None:
            self._stereo.blend_enabled = self.stereo_blend
        if hasattr(self._demod, "stereo"):
            self._demod.stereo = self._stereo

    def _reset_stereo(self) -> None:
        if self._stereo is not None:
            self._stereo.reset()

    def _rebuild(self, mode: str, bandwidth_hz: float | None) -> None:
        # Recorded before anything else, so a mode or a bandwidth chosen
        # while HD Radio holds the window is applied when the window comes
        # back rather than quietly dropped. Resolved to a number here because
        # `None` means "the mode's own default", and that has to be answered
        # while the mode is still the one being asked about.
        self._wanted_mode = mode
        self._wanted_bandwidth_hz = (
            float(bandwidth_hz)
            if bandwidth_hz is not None
            else demod.MODES[mode].default_bandwidth_hz
        )
        if self.sample_rate % demod.AUDIO_RATE:
            return
        self._demod = demod.create(
            mode,
            float(self.sample_rate),
            bandwidth_hz=bandwidth_hz,
            # Unity, with the limiter off: volume and the final clip belong to
            # `AudioChain`, at the end of the path, so the AGC in front of
            # them has the full range to work with.
            volume=1.0,
            squelch_dbfs=self.squelch_dbfs,
            filter_taps=self.filter_taps,
        )
        self._demod.clip = False
        self._apply_deemphasis()
        self._apply_if_noise_reduction()
        self._apply_rds()
        self._apply_pager()
        self._apply_stereo()

    # -- recording, on the DSP thread --------------------------------------

    def _begin_recording(self, audio: bool, iq: bool) -> None:
        self._recording_message = None
        if audio and self._audio_recorder is None:
            name = timestamped_name(self.center_hz, "AF")
            # The header is written once, so the channel count is decided
            # here from what is being heard right now. A station that drops
            # its pilot mid-recording keeps the file it started.
            recorder = AudioRecorder(
                self.recording_dir / name,
                demod.AUDIO_RATE,
                self.recording_limits,
                channels=2 if self._stereo_out else 1,
            ).start()
            self._audio_recorder = recorder if recorder.active else None
            self._recording_message = recorder.stopped_reason
        if iq and self._iq_recorder is None:
            name = timestamped_name(self.center_hz, "IQ")
            recorder = IqRecorder(
                self.recording_dir / name, self.sample_rate, self.recording_limits
            ).start()
            self._iq_recorder = recorder if recorder.active else None
            self._recording_message = recorder.stopped_reason or self._recording_message

    def _begin_repro(self) -> None:
        if self._repro is None:
            self._repro = ReproRadio(
                self.recording_dir,
                self.repro_settings,
                self.recording_limits,
                rate=demod.AUDIO_RATE,
            )
        self._repro.settings = self.repro_settings
        self._repro.start()

    def _end_repro(self) -> None:
        if self._repro is not None:
            self._repro.stop()

    def _apply_repro(self, settings: ReproSettings) -> None:
        """A change of switches mid-session, without ending the session.

        `enabled` is deliberately not read from here: starting and stopping
        go through their own commands, because starting resets the session
        clock and a change of hang time must not.
        """
        if self._repro is None:
            return
        self._repro.settings = replace(
            settings, enabled=self._repro.settings.enabled
        )

    def _service_repro(self, audio: np.ndarray, samples: int = 0) -> None:
        """Hand the recorder the block, with what the station says about it.

        Fed the audio from *before* the volume and the limiter - see
        `AudioChain.body` - because an unattended recording that carries the
        volume the listener happened to leave the app at is a folder of files
        nobody can use.

        What the station says about itself goes into the notes written
        beside every recording, and which signal is asked depends on which
        one is being listened to. During an HD session it is the digital
        signal's Program Service Data - the station's name, and the artist,
        title and album as labelled fields - and never RDS: the analog path
        is not running then, so what the receiver last decoded is minutes
        old and belongs to whatever was being listened to before. A half-hour
        recording of 96.5 MHz through HD once went into its notes with no
        station in it at all, because this only ever asked RDS.

        Only *settled* RadioText is handed over. The screen is welcome to
        watch a message fill in a few characters at a time; the notes are
        read later as data, and an extractor fed the buffer as it stood would
        read `96.5 Jack FM - The R` as a song, and then read the next four
        characters of the same message as a different one.
        """
        repro = self._repro
        if repro is None or not repro.settings.enabled:
            return
        station = text = genre = artist = title = album = source = ""
        pi = None
        squelch = self._demod.squelch
        gate = None if squelch is None else squelch.is_open
        call = None
        mode = self.mode
        if self._dmr_voice is not None:
            # A DMR channel being played is gated by its voice, not by the
            # analog squelch: the carrier of an idle repeater opens that,
            # and nobody is talking. Each transmission gets a `call` line.
            # Between transmissions the decoder says nothing at all, so the
            # recorder is handed the silence the block stands for, as it is
            # between a trunked system's calls - handed nothing, it would
            # never see the hang run out and close the file.
            gate = self._dmr_audible
            call = self._dmr_call_note()
            source = sessionlog.SOURCE_DMR
            mode = dmrvoice.DMR
            if not gate and not audio.size and samples:
                frames = int(round(samples * demod.AUDIO_RATE / self.sample_rate))
                audio = np.zeros(frames, dtype=np.float32)
        elif self._hd is not None:
            hd = self._hd.snapshot()
            station, genre = hd.name, hd.genre
            artist, title, album = hd.artist, hd.title, hd.album
            source = sessionlog.SOURCE_HD
        elif self._rds is not None:
            rds = self._rds.snapshot()
            station, genre, pi = rds.name, rds.pty_name, rds.pi
            text = rds.text if rds.text_steady else ""
            source = sessionlog.SOURCE_RDS
        repro.feed(
            audio,
            squelch_open=gate,
            center_hz=float(self.center_hz),
            station=station,
            radio_text=text,
            genre=genre,
            pi=pi,
            mode=mode,
            bandwidth_hz=float(self._demod.bandwidth_hz),
            artist=artist,
            title=title,
            album=album,
            source=source,
            call=call,
        )

    # -- recording calls, on the DSP thread ------------------------------------

    def _begin_trunk_repro(self) -> None:
        if self._trunk is None:
            return
        if self._trunk_repro is None:
            self._trunk_repro = ReproRadio(
                self.recording_dir,
                self.trunk_repro_settings,
                self.recording_limits,
                rate=demod.AUDIO_RATE,
            )
        self._trunk_repro.settings = self.trunk_repro_settings
        self._trunk_record_station = ""
        self._trunk_repro.start()

    def _end_trunk_repro(self) -> None:
        if self._trunk_repro is not None and self._trunk_repro.settings.enabled:
            self._trunk_repro.stop()

    def _apply_trunk_repro(self, settings: ReproSettings) -> None:
        """A change of format or cap mid-session; see `_apply_repro`."""
        recorder = self._trunk_repro
        if recorder is None:
            return
        recorder.settings = replace(settings, enabled=recorder.settings.enabled)

    def _service_trunk_repro(self, body: np.ndarray, samples: int) -> None:
        """Hand the Trunked screen's recorder one block: a call, or the quiet between.

        The gate is the follower - open while a call is being played, shut
        while the radio is back reading the control channel - so what is
        recorded is what was played, and only that. `body` is the call's
        audio after the AGC and before the volume, as for any unattended
        recording; while a call is followed it may be empty, because the
        decoder answers in bursts, and an empty block keeps the session
        alive without writing anything.

        Between calls the recorder is handed silence as long as the block
        stands for. A trunked system has nothing to say between its calls,
        and a recorder handed nothing at all would take the pause for the
        radio being borrowed and close the file before the reply that
        belongs in it.

        The file is named for the control channel the user asked for - a
        hop to a standby is the same system, and Go there is another one and
        starts another file - and its notes call the station the talkgroup.
        """
        recorder, hunt = self._trunk_repro, self._trunk_hunt
        if recorder is None or hunt is None or not recorder.settings.enabled:
            return
        target = self._trunk_follow.following
        note = None
        if target is not None:
            audio = body
            note = self._call_note(target)
            self._trunk_record_station = note.name or f"Talkgroup {target.talkgroup}"
        else:
            frames = int(round(samples * demod.AUDIO_RATE / self.sample_rate))
            audio = np.zeros(frames, dtype=np.float32)
        recorder.feed(
            audio,
            squelch_open=target is not None,
            center_hz=float(hunt.requested_hz),
            station=self._trunk_record_station,
            mode="p25",
            bandwidth_hz=TRUNK_CHANNEL_HZ,
            source=sessionlog.SOURCE_P25,
            call=note,
        )

    def _call_note(self, target: Target) -> CallNote:
        """What the recording's notes say about the call being played.

        The system's identity comes from the last published snapshot rather
        than a fresh one, which sorts every call and talkgroup and is
        throttled for that reason; it changes only when the session moves.
        """
        update = self._trunk_mailbox.peek()
        state = update.state if update is not None else P25State()
        return CallNote(
            talkgroup=target.talkgroup,
            name=self._trunk_names.get(target.talkgroup, ""),
            radio=target.source,
            frequency_hz=target.frequency_hz,
            phase=2 if target.tdma else 1,
            slot=target.slot,
            emergency=target.emergency,
            system={
                "wacn": state.wacn,
                "system_id": state.system_id,
                "nac": state.nac,
                "rfss": state.rfss,
                "site": state.site,
            },
        )

    def _end_recording(self, audio: bool, iq: bool) -> None:
        if audio and self._audio_recorder is not None:
            self._audio_recorder.stop()
            self._audio_recorder = None
        if iq and self._iq_recorder is not None:
            self._iq_recorder.stop()
            self._iq_recorder = None

    def _service_recorders(self, raw: np.ndarray, audio: np.ndarray) -> None:
        """Feed both recorders, and notice when either has stopped itself.

        A recorder that hit its size limit or ran the disk low closes its own
        file. Dropping the reference here is what turns that into something
        the status line can report, rather than a recording that silently
        stopped growing.
        """
        if self._iq_recorder is not None:
            self._iq_recorder.write(raw)
            if not self._iq_recorder.active:
                self._recording_message = self._iq_recorder.stopped_reason
                self._iq_recorder = None
        if self._audio_recorder is not None and audio.size:
            self._audio_recorder.write(audio)
            if not self._audio_recorder.active:
                self._recording_message = self._audio_recorder.stopped_reason
                self._audio_recorder = None

    def _drain_commands(self) -> None:
        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                return
            command()

    def _run(self) -> None:
        reader = self.reader
        if reader is None or self.sink is None:
            return
        interval = 1.0 / SPECTRUM_HZ
        last_frame = 0.0

        while not self._stop.is_set():
            self._drain_commands()
            # Re-read rather than bound once at the top of the thread:
            # choosing a different sound card replaces the sink object, and a
            # loop holding the old one would keep writing into a stream that
            # is no longer playing anywhere.
            sink = self.sink
            if sink is None:
                break
            if self._sweeper is not None:
                self._scan_step()
                continue

            # A gain probe runs on the reader thread and reads the device
            # directly, so no samples are captured while it does. That is
            # brief on a quiet band - it accepts a high gain almost at once -
            # but on the FM band it walks most of the tuner's table two reads
            # at a time, measured at about 340 ms, which is twice the jitter
            # buffer. So audio is parked for the duration rather than left to
            # starve: an underrun count full of expected underruns cannot
            # report a real fault. Same reasoning as `_begin_scan`.
            # Aircraft tracking parks it too, for its whole duration: the
            # radio is 1090 MHz away from anything anybody wanted to hear.
            # One expression, so parking cannot be started by one mechanism
            # and ended by the other.
            # An HD session parks it too, but only until the digital signal
            # arrives: acquisition is a known five and a half seconds of
            # silence, and forty expected underruns every time somebody
            # presses the switch is how the one number that reports a real
            # audio fault stops meaning anything. After that the sink stays
            # open - a drop-out mid-session is the signal going away, which
            # is worth seeing rather than papering over, and reopening the
            # sound card at every flutter would put a gap in the audio in
            # exactly the conditions that least need one.
            # A monitor session is the one excursion that sometimes plays
            # sound. It is parked while it sweeps and while it is deciding
            # what a channel is, and unparked for as long as it holds one -
            # which is the whole feature, so the question is asked of the
            # session rather than assumed from the fact that one is running.
            # A trunked session is the monitor's question again: parked while
            # it reads the control channel, which is data, and open for as
            # long as a call is playing. So is a DMR channel being played:
            # the decoder writes nothing between transmissions, and a sound
            # card left open over that would count an underrun a block.
            parked = (
                self.probing
                or self._adsb is not None
                or (self._trunk is not None and not self._trunk_playing)
                or (self._hd is not None and not self._hd_acquired)
                or (self._monitor is not None and not self._monitor_playing)
                or (self._dmr_voice is not None and not self._dmr_audible)
            )
            if parked != self._sink_parked:
                self._sink_parked = parked
                if parked:
                    sink.stop()
                else:
                    sink.start()

            if self._monitor is not None:
                # After the parking decision rather than before it, unlike the
                # sweep above: a monitor session opens and closes the sound
                # card as it goes, so it has to pass through here every turn
                # instead of short-circuiting past it.
                self._monitor_step()
                continue

            # Asked before the read, not after: see `_park_trunk`.
            trunk_fresh = self._trunk_fence.is_set()
            raw = reader.ring.read(self._block_bytes, timeout=0.5)
            if raw is None:
                if reader.last_error:
                    self.last_error = reader.last_error
                    break
                continue

            # IQ recording is taken here, from the raw bytes, ahead of every
            # correction and every demodulator. That is deliberate: a capture
            # is meant to be replayable through software that does not exist
            # yet, and one written from further down the path would carry this
            # session's noise blanker and IQ correction baked in.
            iq = self.front.process(convert.to_complex(raw))
            if self._adsb is not None:
                # No demodulator and no audio. Mode S is a 1 Mbit/s data
                # burst: the audio path would produce hiss at the cost of
                # 63 ms per second of radio, and the sink is parked anyway.
                self._feed_adsb(iq)
                self._stereo_out = False
                audio = body = _NO_AUDIO
            elif self._trunk is not None:
                # The control channel is data and plays nothing. A call being
                # followed plays through the same chain as everything else,
                # and opens the sound card with its first audio, as HD does -
                # but only while the call is still being followed: the block
                # that ended it is the tail of a call already left.
                call = self._trunk_audio(iq, fresh=trunk_fresh)
                self._stereo_out = False
                # Never handed to the listening screen's recorder: its notes
                # would name the station the dial is on, which this is not.
                # The Trunked screen's own recorder has had it already.
                body = _NO_AUDIO
                audio = _NO_AUDIO
                if call.size:
                    audio = self.audio.output(call)
                    if not self._trunk_playing:
                        self._trunk_playing = True
                        self._sink_parked = False
                        sink.start()
                    sink.write(audio)
            elif self._hd is not None:
                # Fed from `raw`, not from `iq`: `cu8` is byte for byte what
                # nrsc5 reads, and the front-end chain is bypassed for the
                # decoder because a shift or a blanker applied here would be
                # something the digital receiver was never designed to see.
                # `iq` is still built above, and still drives the spectrum.
                block = self._feed_hd(raw)
                body = self.audio.body(block) if block.size else _NO_AUDIO
                audio = self.audio.output(body)
                self._stereo_out = audio.ndim > 1 and audio.shape[1] > 1
                if audio.size:
                    if not self._hd_acquired:
                        # The first digital audio of the session. Unparked
                        # here rather than at the top of the next pass, so
                        # the block that ended the wait is the first one
                        # heard rather than the one thrown away.
                        self._hd_acquired = True
                        self._sink_parked = False
                        sink.start()
                    sink.write(audio)
            else:
                body = self._listen(iq)
                audio = self.audio.output(body)
                self._stereo_out = audio.ndim > 1 and audio.shape[1] > 1
                if self._dmr_voice is None:
                    sink.write(audio)
                elif audio.size:
                    # A digital channel's first audio after a quiet spell.
                    # Unparked here, as HD's first audio is, so the block
                    # that ended the wait is heard rather than thrown away.
                    if not self._dmr_audible:
                        self._dmr_audible = True
                        self._sink_parked = False
                        sink.start()
                    sink.write(audio)
            self._service_recorders(raw, audio)
            self._service_repro(body, len(iq))

            capture = self._capture
            if capture is not None:
                capture.feed(iq)

            # The display FFT needs a whole frame's worth of samples. A block
            # is eight frames at 2.4 MS/s but less than one at the 240 kS/s
            # the AM band uses, so the remainder is carried rather than
            # dropped - without this the spectrum silently stops updating the
            # moment the window narrows, while the audio carries on fine.
            self._carry = (
                np.concatenate((self._carry, iq)) if self._carry.size else iq
            )
            if self._carry.size < self._spectrum.fft_size:
                continue

            now = time.perf_counter()
            if now - last_frame < interval:
                self._carry = self._carry[-self._spectrum.fft_size :]
                continue
            last_frame = now
            spectrum_db = self._spectrum.process(self._carry)
            self._carry = np.empty(0, dtype=np.complex64)
            if spectrum_db.size == 0:
                continue
            # With the demodulator bypassed its last readings are from
            # whatever was being listened to minutes ago, so the strongest
            # thing in the window is reported instead - true, and about the
            # only meaningful level for a band of half-microsecond bursts.
            listening = self._adsb is None and self._hd is None and self._trunk is None
            squelch = self._demod.squelch if listening else None
            self._mailbox.put(
                DisplayFrame(
                    spectrum_db=spectrum_db,
                    # Where the samples came from, which during an aircraft
                    # session is not what the radio is tuned to in the user's
                    # terms. Labelling 1090 MHz data 94.9 MHz would put every
                    # signal on the display in the wrong place, which is the
                    # one mistake a spectrum must not make.
                    center_hz=float(
                        self._adsb_center_hz
                        if self._adsb_center_hz is not None
                        else self._trunk_center_hz
                        if self._trunk_center_hz is not None
                        else self.center_hz
                    ),
                    sample_rate=float(self.sample_rate),
                    bin_width_hz=self._spectrum.bin_width_hz,
                    channel_power_dbfs=(
                        self._demod.channel_power_dbfs
                        if listening
                        else float(np.max(spectrum_db))
                    ),
                    # During an HD session the passband marker covers the
                    # whole hybrid signal - the analog core plus both digital
                    # sidebands - which is the clearest explanation the
                    # display can give of where the extra sound is coming
                    # from. The demodulator's own figure is for a window that
                    # is not currently being used.
                    bandwidth_hz=(
                        HD_BANDWIDTH_HZ
                        if self._hd is not None
                        else self._demod.bandwidth_hz
                    ),
                    squelch_open=None if squelch is None else squelch.is_open,
                    audio_latency_s=sink.latency_s,
                    underruns=sink.underruns,
                    ring_overruns=reader.ring.overruns,
                    agc_gain_db=self.audio.agc.gain_db if self.audio.agc_enabled else 0.0,
                    # The analog path is not running during an HD session,
                    # so whatever the RDS receiver last decoded is minutes
                    # old. The digital signal carries the same information
                    # and carries it better; `hd` is where the screen reads
                    # it from.
                    rds=(
                        None
                        if self._rds is None or self._hd is not None
                        else self._rds.snapshot()
                    ),
                    hd=None if self._hd is None else self._hd.snapshot(),
                    pager=(
                        None if self._pager is None else self._pager.snapshot()
                    ),
                    p25=(
                        self._p25_watch.snapshot()
                        if listening and self._p25_watch is not None
                        else None
                    ),
                    dmr=self._dmr_status() if listening else None,
                    stereo=self._stereo_out,
                    stereo_blend=(
                        1.0 if self._stereo is None else self._stereo.blend
                    ),
                )
            )


__all__ = [
    "DisplayFrame",
    "Engine",
    "Mailbox",
    "RecordingStatus",
    "ReproStatus",
    "ScanUpdate",
    "TrunkUpdate",
]
