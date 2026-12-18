"""P25 voice: the calls the control channel announces, made audible.

The control channel says who is talking and where; this module is the part
that plays them. Like HD Radio it does not decode anything itself. The
decoder is **dsd-neo**, a separate GPL-3 program the user installs from the
Trunked page (`core/plugins.py`), started as a child process and spoken to,
never linked - the nrsc5 bargain, for the reasons Amendment 25 of
docs/PLAN.md gives: Phase II voice needs a TDMA receiver and the AMBE+2
vocoder, and a decoder that can crash must not take the radio with it.

What crosses the boundary, and why each is the shape it is:

* **Channel IQ goes over a loopback TCP socket.** dsd-neo's stdin takes
  demodulated audio only; I/Q arrives through `-i iqtcp:HOST:PORT:RATE:FMT`,
  with dsd-neo as the client. The engine cuts the voice channel out of its
  own window and hands over 48 kHz complex samples as `cs16`, so the window,
  the offset and the timing stay the engine's and dsd-neo only ever sees one
  centred channel. Closing the connection is how a new call is announced:
  dsd-neo reconnects at once, and a reconnect is documented to start its
  front end over and end whatever call it was following - which is exactly
  what a jump to another frequency is.
* **Audio comes back on stdout** (`-o -`), 16-bit at 8 kHz. Phase I is mono;
  Phase II keeps dsd-neo's default two-channel layout, and with the other
  slot switched off (`-V`) the one call plays in both. Both are read here and
  turned into the app's 48 kHz mono, so what leaves looks like any other
  audio block. That layout was read from dsd-neo's source rather than seen,
  so the reader also checks it on the audio itself; see `_Layout`.
* **What dsd-neo knows about the call comes over its control API**, newline
  JSON on a second loopback port (`--api`), behind a random token in a file
  only this user can read. Its `call` telemetry says whether the slot is
  active, which talkgroup it carries and whether it is encrypted - the most
  direct evidence there is that a call has ended. Everything here works
  without it, on the audio alone; it is used when it answers.

**Nothing here may block the DSP thread.** `feed` appends to a bounded queue
that drops the oldest IQ, and `begin` only sets flags, exactly as
`decode/hdradio.py` does it.

Every fact about dsd-neo's interface in this module is from its v2.14.1
documentation and source. None of it has been seen working against the real
program on this machine yet; docs/PLAN.md Amendment 25 says what to check.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from ..core import plugins
from ..dsp.correct import FrequencyShifter
from ..dsp.filters import FirDecimator, RationalResampler

# What dsd-neo writes: decoded digital voice is 8 kHz in every mode.
AUDIO_RATE_HZ = 8_000
# What it is fed. A whole multiple of every rate the trunked window uses, and
# the DSP rate dsd-neo plans by default for the P25 modes, so the stream is
# only ever decimated on its side, never resampled.
STREAM_RATE_HZ = 48_000
# The anti-alias filter in front of that: a 12.5 kHz channel reaches 6.25 kHz
# either side of its centre, and dsd-neo applies its own channel filter after
# this one. This only has to keep the 24 kHz Nyquist edge clean.
CHANNEL_CUTOFF_HZ = 8_000

PHASE_1 = 1
PHASE_2 = 2

# Un-sent IQ held while dsd-neo catches up or reconnects. Half a second
# covers a reconnect several times over, and on a new call it is what keeps
# the first syllables: the samples queued before dsd-neo is back are sent
# the moment it is.
_INPUT_QUEUE_S = 0.5
# Decoded audio waiting for the DSP thread, as in `hdradio.py`.
_AUDIO_QUEUE_S = 1.0
# A cap per read, not a quantum: the pipe returns what has arrived. 512
# frames is 64 ms of 8 kHz stereo.
_STDOUT_CHUNK = 2048
_PLAYING_TIMEOUT_S = 1.0
# How long after starting to keep trying the control API. dsd-neo starts its
# server before it starts decoding; this is patience for a slow first start.
_API_CONNECT_S = 15.0
_LOG_LINES = 40
# How a slot's state is numbered in `call` telemetry (DSD_APP_CALL_LINE_*).
CALL_IDLE = 1
CALL_ACTIVE = 2
CALL_ENDED = 3


def slot_mask(slot: int | None) -> int:
    """The `-V` and `slots_onoff_set` value that plays only `slot`.

    Bit 0 is slot 1 and bit 1 is slot 2, as dsd-neo's `-V` parser reads
    them. A Phase I call has no slot; both bits on is dsd-neo's default and
    means nothing on a carrier with one call.
    """
    if slot is None:
        return 3
    return 1 << (int(slot) & 1)


@dataclass(frozen=True)
class VoiceSetup:
    """What a decoder process is started for. Any change is a new process.

    Phase II voice is scrambled with a sequence seeded from the system's own
    identity, and the control channel has already read all three parts; with
    them given (`-X`) dsd-neo does not have to recover the code itself from
    the first scrambled bursts of every call.
    """

    phase: int
    wacn: int | None = None
    system_id: int | None = None
    nac: int | None = None

    @property
    def identity(self) -> str | None:
        """The eleven hex digits `-X` takes - WACN, system, NAC - or None."""
        parts = (self.wacn, self.system_id, self.nac)
        if any(not part for part in parts):
            return None
        wacn, system_id, nac = self.wacn or 0, self.system_id or 0, self.nac or 0
        return f"{wacn & 0xFFFFF:05X}{system_id & 0xFFF:03X}{nac & 0xFFF:03X}"

    @property
    def channels(self) -> int:
        """How many channels dsd-neo writes in this mode, as its presets set it."""
        return 1 if self.phase == PHASE_1 else 2


# Phase I is read on dsd-neo's CQPSK chain (`-mq`): it is the differential
# phase over one symbol, which `decode/p25.py` found reads both the C4FM and
# the simulcast form of the control channel here, where the FM discriminator
# read the simulcast system 8 times in 53. Whether dsd-neo's chain behaves the
# same on a C4FM voice channel has not been checked.
_PHASE_1_ARGS = ("-f1", "-mq")
_PHASE_2_ARGS = ("-f2",)


Launcher = Path | str | Sequence[str]


def _argv(launcher: Launcher) -> list[str]:
    """The program, or the interpreter and script that stand in for it in tests."""
    if isinstance(launcher, (str, Path)):
        return [str(launcher)]
    return [str(part) for part in launcher]


def command(
    launcher: Launcher,
    setup: VoiceSetup,
    iq_port: int,
    slot: int | None = None,
    api_port: int | None = None,
    token_file: Path | str | None = None,
) -> list[str]:
    """The command line for one decoder process. Pure, so it can be tested."""
    args = [
        *_argv(launcher),
        "-i",
        f"iqtcp:127.0.0.1:{int(iq_port)}:{STREAM_RATE_HZ}:cs16",
        "-o",
        "-",
        *(_PHASE_1_ARGS if setup.phase == PHASE_1 else _PHASE_2_ARGS),
        "-V",
        str(slot_mask(slot)),
    ]
    if setup.phase == PHASE_2 and setup.identity:
        args += ["-X", setup.identity]
    if api_port:
        args += ["--api", str(int(api_port))]
        if token_file:
            args += ["--api-token-file", str(token_file)]
    return args


@dataclass(frozen=True)
class SlotState:
    """One slot as dsd-neo's `call` telemetry describes it."""

    slot: int
    state: int
    talkgroup: int | None = None
    source: int | None = None
    encrypted: bool = False

    @property
    def active(self) -> bool:
        return self.state == CALL_ACTIVE

    @property
    def ended(self) -> bool:
        return self.state in (CALL_IDLE, CALL_ENDED)


def _identifier(value: object) -> int | None:
    """A radio or talkgroup number, or None for a missing, zero or non-integer one."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return int(value)


def read_call(record: object) -> tuple[SlotState, ...] | None:
    """The slots out of one telemetry line, or None if it is not a `call` line.

    Read forgivingly: a field missing, of the wrong type or added in a later
    release is skipped rather than fatal, because the program on the far
    side is released every week or two and this parser is not.
    """
    if not isinstance(record, dict) or record.get("type") != "call":
        return None
    slots = []
    for entry in record.get("slots") or ():
        if not isinstance(entry, dict):
            continue
        try:
            slot = int(entry.get("slot", 0))
            state = int(entry.get("state", 0))
        except (TypeError, ValueError):
            continue
        talkgroup = entry.get("tg_id")
        source = entry.get("src_id")
        slots.append(
            SlotState(
                slot=slot,
                state=state,
                talkgroup=_identifier(talkgroup),
                source=_identifier(source),
                encrypted=bool(entry.get("enc", False)),
            )
        )
    return tuple(slots)


@dataclass(frozen=True)
class VoiceState:
    """A snapshot of the decoder, safe to hand across threads."""

    running: bool = False
    connected: bool = False
    api: bool = False
    playing: bool = False
    setup: VoiceSetup | None = None
    slots: tuple[SlotState, ...] = ()
    audio_seconds: float = 0.0
    dropped_blocks: int = 0
    error: str = ""
    log: tuple[str, ...] = ()

    def slot(self, slot: int | None) -> SlotState | None:
        """What the telemetry says about one slot; slot 1 on a Phase I carrier."""
        wanted = 0 if slot is None else int(slot)
        for state in self.slots:
            if state.slot == wanted:
                return state
        return None


class VoiceChannel:
    """One voice channel cut out of the trunked window, at the stream rate.

    The engine parks the tuner beside the channel, as it does for the control
    channel, so the RTL2832U's DC spike is never on it; this is the shift
    back and the decimation to 48 kHz.
    """

    def __init__(self, sample_rate: float, offset_hz: float) -> None:
        if sample_rate % STREAM_RATE_HZ:
            raise ValueError(
                f"sample rate {sample_rate} is not a multiple of {STREAM_RATE_HZ}"
            )
        self.factor = int(sample_rate // STREAM_RATE_HZ)
        self.shifter = FrequencyShifter(sample_rate, -float(offset_hz))
        self.channel = FirDecimator.lowpass(self.factor, CHANNEL_CUTOFF_HZ, sample_rate)
        self._pending = np.zeros(0, dtype=np.complex64)

    def process(self, iq: np.ndarray) -> np.ndarray:
        iq = np.concatenate((self._pending, np.asarray(iq, dtype=np.complex64)))
        usable = iq.size - iq.size % self.factor
        self._pending = iq[usable:]
        if usable == 0:
            return np.zeros(0, dtype=np.complex64)
        return self.channel.process(self.shifter.process(iq[:usable]))


def mix_down(samples: np.ndarray, channels: int) -> np.ndarray:
    """Interleaved int16 to mono float32 at the same scale.

    Two channels become the louder of each pair rather than their mean: the
    call is in both ears or in one, and a mean would play the second case
    6 dB quieter than the first for no reason the listener could hear.
    """
    if channels != 2:
        return np.asarray(samples, dtype=np.float32)
    pairs = np.asarray(samples).reshape(-1, 2).astype(np.float32)
    left, right = pairs[:, 0], pairs[:, 1]
    return np.where(np.abs(left) >= np.abs(right), left, right)


def to_cs16(iq: np.ndarray) -> bytes:
    """Complex samples at full scale 1.0 as interleaved little-endian int16."""
    values = np.asarray(iq, dtype=np.complex64).view(np.float32)
    return np.clip(np.round(values * 32767.0), -32768, 32767).astype("<i2").tobytes()


class _Layout:
    """How many channels the audio on stdout really has.

    The answer is fixed by dsd-neo's decode preset - one for Phase I, two for
    Phase II - which was read from its source and has not been watched on
    this machine. Getting it wrong would play every call at half or double
    speed, so the audio is asked as well. With one slot switched off, each
    frame of a Phase II stream is either the same sample twice - the call in
    both ears - or a sample beside an exact zero - the call in one ear and
    the silent slot in the other. Adjacent samples of real mono speech are
    almost never either. Decided once, on the first few hundred pairs that
    are not silence: a two-channel stream is one or the other in every one of
    them, so it takes no more than that to tell, and a wrong guess costs a
    twentieth of a second of audio rather than half of one.
    """

    SAMPLES = 800

    def __init__(self, channels: int) -> None:
        self.channels = int(channels)
        self.decided = False
        self._paired = 0
        self._pairs = 0

    def observe(self, samples: np.ndarray) -> None:
        if self.decided:
            return
        pairs = samples.reshape(-1, 2).astype(np.int32)
        loud = np.abs(pairs).max(axis=1) > 64
        if not loud.any():
            return
        pairs = pairs[loud]
        left, right = pairs[:, 0], pairs[:, 1]
        paired = (left == right) | (left == 0) | (right == 0)
        self._paired += int(np.count_nonzero(paired))
        self._pairs += pairs.shape[0]
        if self._pairs * 2 < self.SAMPLES:
            return
        share = self._paired / self._pairs
        if share >= 0.9:
            self.channels = 2
            self.decided = True
        elif share <= 0.1:
            self.channels = 1
            self.decided = True


class VoiceDecoder:
    """The dsd-neo child process, as a block-oriented stage.

    `start` launches it for one system and phase; `begin` announces each new
    call on it; `feed` and `audio` are the DSP thread's two calls every block,
    and both return at once whatever the child is doing. Four worker threads
    belong to one instance and go with it in `stop`.
    """

    def __init__(self, audio_rate: int = 48_000, path: Launcher | None = None) -> None:
        self.audio_rate = int(audio_rate)
        # The installed dsd-neo when None. Tests hand in a stand-in instead.
        self.path = path
        self.setup: VoiceSetup | None = None
        self.dropped_blocks = 0

        self._process: subprocess.Popen[bytes] | None = None
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._state = VoiceState()
        self._log: deque[str] = deque(maxlen=_LOG_LINES)
        self._run_dir: Path | None = None
        self._slot: int | None = None

        self._server: socket.socket | None = None
        self._client: socket.socket | None = None
        self._drop_client = threading.Event()
        self._input: deque[bytes] = deque()
        self._input_bytes = 0
        self._input_cap = int(STREAM_RATE_HZ * 4 * _INPUT_QUEUE_S)
        self._input_ready = threading.Condition()

        self._api_port = 0
        self._token = ""
        self._commands: deque[dict] = deque()

        self._audio: deque[np.ndarray] = deque()
        self._audio_frames = 0
        self._audio_cap = int(self.audio_rate * _AUDIO_QUEUE_S)
        self._audio_lock = threading.Lock()
        self._audio_total = 0
        self._last_audio = 0.0

        self._resampler = RationalResampler(self.audio_rate, AUDIO_RATE_HZ)
        self._layout = _Layout(1)
        self._partial = b""

    # -- state -------------------------------------------------------------

    @property
    def running(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None

    @property
    def playing(self) -> bool:
        return self.running and time.monotonic() - self._last_audio < _PLAYING_TIMEOUT_S

    def _update(self, **fields: object) -> None:
        with self._lock:
            self._state = replace(self._state, **fields)  # type: ignore[arg-type]

    def slot_state(self, slot: int | None) -> SlotState | None:
        """The telemetry for one slot, without the cost of a whole snapshot."""
        with self._lock:
            state = self._state
        return state.slot(slot)

    def snapshot(self) -> VoiceState:
        with self._lock:
            state = self._state
        return replace(
            state,
            running=self.running,
            playing=self.playing,
            setup=self.setup,
            audio_seconds=self._audio_total / self.audio_rate,
            dropped_blocks=self.dropped_blocks,
            log=tuple(self._log),
        )

    # -- lifecycle ---------------------------------------------------------

    def start(self, setup: VoiceSetup, slot: int | None = None) -> bool:
        """Launch the decoder for one system and phase. False with a reason set."""
        self.stop()
        path = self.path if self.path is not None else plugins.executable()
        if path is None:
            self._update(error="The voice decoder is not installed.")
            return False
        self.setup = setup
        self._slot = slot
        self._stopping.clear()
        self._drop_client.clear()
        self._log.clear()
        self._layout = _Layout(setup.channels)
        self._partial = b""
        self._resampler.reset()
        self._last_audio = 0.0
        with self._lock:
            self._state = VoiceState(setup=setup)

        try:
            self._server = socket.create_server(("127.0.0.1", 0))
            self._server.settimeout(0.2)
            iq_port = self._server.getsockname()[1]
            self._api_port = _free_port()
            self._run_dir = Path(tempfile.mkdtemp(prefix="bettersdr-voice-"))
            self._token = secrets.token_hex(16)
            token_file = self._run_dir / "api.token"
            token_file.write_text(self._token + "\n", encoding="ascii")
        except OSError as error:
            self._cleanup()
            self._update(
                error=f"The voice decoder could not be given a connection: {error}"
            )
            return False

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._process = subprocess.Popen(
                command(path, setup, iq_port, slot, self._api_port, token_file),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(self._run_dir),
                env=plugins.child_environment(),
                creationflags=flags,
                bufsize=0,
            )
        except OSError as error:
            self._process = None
            self._cleanup()
            if plugins.blocked(error):
                message = plugins.blocked_remedy(Path(_argv(path)[0]).name)
            else:
                message = f"The voice decoder would not start: {error}"
            self._update(error=message)
            return False

        self._update(running=True)
        self._threads = [
            threading.Thread(target=self._serve, name="voice-iq", daemon=True),
            threading.Thread(target=self._drain, name="voice-stdout", daemon=True),
            threading.Thread(target=self._watch, name="voice-stderr", daemon=True),
            threading.Thread(target=self._control, name="voice-api", daemon=True),
        ]
        for thread in self._threads:
            thread.start()
        return True

    def stop(self) -> None:
        """Shut the decoder down and let go of everything it was holding."""
        self._stopping.set()
        with self._input_ready:
            self._input.clear()
            self._input_bytes = 0
            self._input_ready.notify_all()
        process, self._process = self._process, None
        self._cleanup_sockets()
        if process is not None:
            # Ended before its pipes are closed. nrsc5 can be closed first
            # because closing its stdin is what ends it; this one has no stdin,
            # and closing a pipe another thread is blocked reading need not
            # return until the far end writes or goes.
            with contextlib.suppress(OSError):
                process.terminate()
            try:
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                process.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=1.0)
            for stream in (process.stdout, process.stderr):
                with contextlib.suppress(OSError):
                    if stream is not None:
                        stream.close()
        for thread in self._threads:
            thread.join(timeout=1.0)
        self._threads = []
        with self._audio_lock:
            self._audio.clear()
            self._audio_frames = 0
        self._cleanup()
        self._update(running=False, connected=False, api=False, playing=False)

    def _cleanup_sockets(self) -> None:
        for sock in (self._client, self._server):
            if sock is not None:
                with contextlib.suppress(OSError):
                    sock.close()
        self._client = None
        self._server = None

    def _cleanup(self) -> None:
        self._cleanup_sockets()
        if self._run_dir is not None:
            shutil.rmtree(self._run_dir, ignore_errors=True)
            self._run_dir = None

    # -- the DSP thread's calls --------------------------------------------

    def begin(self, slot: int | None) -> None:
        """A new call: this slot, from whatever frequency comes next. Never blocks.

        The IQ connection is dropped, so dsd-neo reconnects and starts its
        front end over rather than reading the new channel as a fade of the
        old one, and what it said about the last call is forgotten. The slot
        is changed over the control API; `needs_restart` says when that is
        not answering and a fresh `start` is the only way, which is the
        caller's decision because it is the one thing here that takes time.
        """
        with self._input_ready:
            self._input.clear()
            self._input_bytes = 0
        with self._audio_lock:
            self._audio.clear()
            self._audio_frames = 0
        self._drop_client.set()
        self._update(slots=())
        if slot_mask(slot) != slot_mask(self._slot):
            self._slot = slot
            self._commands.append(
                {
                    "id": "slot",
                    "cmd": "slots_onoff_set",
                    "params": {"value": slot_mask(slot)},
                }
            )

    def needs_restart(self, slot: int | None) -> bool:
        """Whether this slot can only be had by starting the program again.

        True when the slot differs from the one it was started for and the
        control API has never answered - the switch would be queued and
        never delivered, and the call would play the wrong talkgroup or
        nothing at all.
        """
        if slot_mask(slot) == slot_mask(self._slot):
            return False
        return not self.snapshot().api

    def feed(self, iq: np.ndarray) -> None:
        """Hand over a block of 48 kHz channel IQ. Never blocks."""
        if not self.running or iq.size == 0:
            return
        data = to_cs16(iq)
        with self._input_ready:
            self._input.append(data)
            self._input_bytes += len(data)
            while self._input_bytes > self._input_cap and len(self._input) > 1:
                self._input_bytes -= len(self._input.popleft())
                self.dropped_blocks += 1
            self._input_ready.notify()

    def audio(self) -> np.ndarray:
        """Everything decoded since the last call, as `(frames,)` float32."""
        with self._audio_lock:
            if not self._audio:
                return np.zeros(0, dtype=np.float32)
            blocks = list(self._audio)
            self._audio.clear()
            self._audio_frames = 0
        return np.concatenate(blocks)

    # -- worker threads ----------------------------------------------------

    def _serve(self) -> None:
        """Accept dsd-neo's IQ connection and keep it fed, blocking here and nowhere."""
        while not self._stopping.is_set():
            server = self._server
            if server is None:
                return
            try:
                client, _ = server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            client.settimeout(2.0)
            self._client = client
            self._drop_client.clear()
            self._update(connected=True)
            self._send(client)
            with contextlib.suppress(OSError):
                client.close()
            self._client = None
            self._update(connected=False)

    def _send(self, client: socket.socket) -> None:
        while not self._stopping.is_set() and not self._drop_client.is_set():
            with self._input_ready:
                while (
                    not self._input
                    and not self._stopping.is_set()
                    and not self._drop_client.is_set()
                ):
                    self._input_ready.wait(0.1)
                if self._stopping.is_set() or self._drop_client.is_set():
                    return
                block = self._input.popleft()
                self._input_bytes -= len(block)
            try:
                client.sendall(block)
            except OSError:
                return

    def _drain(self) -> None:
        """Read audio, mix it to mono, convert it to the app's rate, and queue it."""
        process = self._process
        if process is None or process.stdout is None:
            return
        while not self._stopping.is_set():
            try:
                chunk = process.stdout.read(_STDOUT_CHUNK)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            data = self._partial + chunk if self._partial else chunk
            # Four bytes is one stereo frame or two mono samples, and dsd-neo
            # writes whole frames, so cutting on four never splits a frame.
            usable = len(data) - len(data) % 4
            self._partial = data[usable:]
            if usable == 0:
                continue
            samples = np.frombuffer(data[:usable], dtype="<i2")
            self._layout.observe(samples)
            mono = mix_down(samples, self._layout.channels)
            block = self._resampler.process(mono / 32768.0)
            if block.size == 0:
                continue
            with self._audio_lock:
                self._audio.append(block)
                self._audio_frames += block.size
                self._audio_total += block.size
                while self._audio_frames > self._audio_cap and len(self._audio) > 1:
                    self._audio_frames -= self._audio.popleft().size
            self._last_audio = time.monotonic()

    def _watch(self) -> None:
        """Keep the last lines of the log, and turn an exit into a message."""
        process = self._process
        if process is None or process.stderr is None:
            return
        try:
            for raw in process.stderr:
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    self._log.append(line)
        except (OSError, ValueError):
            return
        if self._stopping.is_set():
            return
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=1.0)
        code = process.poll()
        last = self._log[-1] if self._log else ""
        message = f"The voice decoder stopped (code {code})."
        if last:
            message += f" It last said: {last}"
        self._update(running=False, error=message)

    def _control(self) -> None:
        """Talk to dsd-neo's control API for as long as it runs."""
        began = time.monotonic()
        ever = False
        while not self._stopping.is_set() and self.running:
            try:
                address = ("127.0.0.1", self._api_port)
                with socket.create_connection(address, timeout=1.0) as sock:
                    ever = True
                    self._session(sock)
            except OSError:
                pass
            self._update(api=False)
            if not ever and time.monotonic() - began > _API_CONNECT_S:
                return
            self._stopping.wait(0.3)

    def _session(self, sock: socket.socket) -> None:
        sock.settimeout(0.2)
        self._write(
            sock, {"id": "auth", "cmd": "auth", "params": {"token": self._token}}
        )
        self._write(
            sock, {"id": "sub", "cmd": "subscribe", "params": {"topics": ["call"]}}
        )
        buffer = b""
        while not self._stopping.is_set():
            while self._commands:
                self._write(sock, self._commands.popleft())
            try:
                chunk = sock.recv(65_536)
            except TimeoutError:
                continue
            if not chunk:
                return
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                self._answer(line)

    @staticmethod
    def _write(sock: socket.socket, message: dict) -> None:
        sock.sendall(json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n")

    def _answer(self, line: bytes) -> None:
        try:
            record = json.loads(line)
        except ValueError:
            return
        if not isinstance(record, dict):
            return
        if record.get("id") == "sub" and record.get("ok"):
            self._update(api=True)
            return
        slots = read_call(record)
        if slots is not None:
            self._update(slots=slots, api=True)


def _free_port() -> int:
    """A loopback port nothing is listening on, for dsd-neo's API to take."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


__all__ = [
    "AUDIO_RATE_HZ",
    "CALL_ACTIVE",
    "CALL_ENDED",
    "CALL_IDLE",
    "PHASE_1",
    "PHASE_2",
    "STREAM_RATE_HZ",
    "SlotState",
    "VoiceChannel",
    "VoiceDecoder",
    "VoiceSetup",
    "VoiceState",
    "command",
    "mix_down",
    "read_call",
    "slot_mask",
    "to_cs16",
]
