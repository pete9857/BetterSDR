"""FLEX: what the 929 MHz pager band is actually transmitting.

`decode/pocsag.py` reads the pagers a hospital or a factory runs on its own
licence, and on this machine it reads them off 152.007394 MHz. It reads
nothing at all off 929-932 MHz, and that is not a fault in it: measured on
air on 2026-09-10, every busy channel in that band - 929.6125, 929.6625,
931.8625 - is FLEX, and FLEX is a different protocol at a different symbol
rate. POCSAG's slicer found 0 sync words in four seconds of solid traffic
because there were none to find. This module is the other protocol.

FLEX is Motorola's answer to POCSAG and it is synchronous, which is the one
fact that shapes everything here. POCSAG transmits a preamble whenever it has
something to say and a receiver hunts for a sync word anywhere in the stream;
FLEX runs a continuous clock - 128 frames of 1.875 s to a four-minute cycle -
and a pager is told which frame is its own so it can sleep through the other
127. So the structure is rigid and, once one sync word has been found, the
position of every remaining bit in the next 1.76 seconds is *arithmetic*
rather than a search. That is worth a great deal on an 8-bit receiver.

The chain, from the top:

    FM discriminator -> 1600 bps clock -> hunt for [A | B | ~A]
    -> mode and frame timing -> symbols at 1600 or 3200 /s, 2 or 4 level
    -> de-multiplex phases -> de-interleave blocks -> BCH(31,21)
    -> block information word -> address / vector / message fields
    -> capcode and 7-bit text

Eight things are worth knowing before reading the code.

**The codeword is POCSAG's codeword, so `pocsag.check` is imported rather
than rewritten.** Both protocols use BCH(31,21) with the same generating
polynomial and an even parity bit, laid out the same way in the 32 bits: 21
information bits, 10 check bits, parity last. The error correction, the
refusal to correct more than one bit, and the reasoning behind that refusal
are all in that module and all apply here unchanged. What differs is
everything around it.

**Fields inside a codeword are numbered from the first bit transmitted, and
that is the opposite end from POCSAG's.** POCSAG's address sits in the high
bits of the word; FLEX numbers its information bits 0 to 20 in transmission
order and packs little-endian fields at stated offsets - the cycle number at
bits 4-7, the frame number at 8-14. So every field read here goes through
`_fields`, which reverses the 21 information bits once, after which every
offset in the protocol documentation is a plain shift. Getting this backwards
does not fail loudly: it produces plausible-looking capcodes.

**The mode is read from the sync word, not detected.** There are four - 1600,
3200/2, 3200/4 and 6400/4, named bits per second over levels - and which one a
frame uses is carried by the value of the A word that opens it.
That is why all four constants are here and why `MODES` is keyed on them.
POCSAG runs all three of its baud rates at once because it has no such
marker; FLEX has one, so hunting for four patterns costs one vectorised pass
each and answers the question outright. The symbol rate is 1600 or 3200 - it
is the *bit* rate that reaches 6400, by carrying two bits per symbol.

**A frame is decoded whole, from one anchor, and the anchor is measured
rather than inherited.** The A word fixes the frame's timing: the data starts
a fixed 95 ms after its first bit - 112 bits of sync and frame information at
1600 bps, then 25 ms of Sync2 - and runs for exactly 1.76 s. So the receiver
buffers the frame and slices it in eleven vectorised passes rather than
running a symbol clock across it, and the per-block timing search only has to
cover a fraction of a symbol, because the sample clock here is accurate to
0.24 ppm - 0.4 µs of drift across a frame against a 312 µs symbol.

That only works if the anchor is right to better than half a symbol, and the
hunt cannot give it: the hunt runs at 1600 bps because Sync1 does, and its
clock is accurate to a fraction of one of *its* bits, which is up to two whole
symbols at 3200. A whole-symbol error is invisible to the block search -
every whole-symbol offset opens the eye exactly as wide as the right one, and
only the checkwords can tell them apart. So `_refine` correlates the eighty
bits of Sync1 that are known in advance against the signal, which is the
matched filter for the pattern, and takes its peak. On 929.6125 MHz that moved
the anchor a consistent 0.58 of a symbol - just past what the block search
could reach, which is exactly why the first draft read one phase in four.

**A block is interleaved, and de-interleaving it is a reshape.** The eight
codewords of a block are transmitted a column at a time - the first bit of
all eight, then the second bit of all eight - so that a 10 ms fade puts two
bit errors in each of eight codewords instead of sixteen in one. Where there
are two or four phases their bits are interleaved into the same columns.
Written as a reshape to (32, 8, phases) the whole thing is one operation, and
the fade tolerance the interleaving buys is the reason the BCH code can be
left to correct only one bit.

**A message is found by being pointed at, twice.** Each phase carries 88
codewords: a block information word saying where the address field ends and
the vector field begins, then one address word per pager, then one vector
word per address saying what type the message is and which codewords hold it.
Nothing is found by scanning for it, which means a single lost block
information word costs the whole phase - and there is no repair available,
because a guessed vector points at somebody else's message.

**Where the line between an inner and an outer symbol goes is measured on the
sync word, not on the data.** A four-level frame puts its symbols at one and
three units of deviation, so the decision belongs at two - but only if
something says what a unit is, and the obvious candidate is wrong. Taking the
scale from the block being sliced makes it depend on what is being sent, and a
block of idle filler is nearly all outer levels, so the line rides up until
nothing is inner: that read 37% of codewords where 76% were there. Sync1 is
two-level at full deviation whatever the frame behind it carries, so
`_refine` measures the level while it is measuring the timing, and one
reference serves the frame.

**What has been read off the air, and what has not.** 6400/4 is verified on
929.6125 MHz: the sync word matches at zero bit errors, the frame numbers step
51, 52, 53, 55 exactly 1.875 s apart, the frame information checksum is valid
on all four, 76% of the codewords that were not filler pass their checkwords,
and the messages are real - a plant alarm read whole and a 480-character mail
reassembled from four frames with one three-character hole in it. That also
verifies the four-level mapping, the interleaving, the tiling of the message
field and the fragment table, because a wrong answer in any of them does not
produce English.

The other three modes are *synthetic only* - `tests/synth_flex.py` transmits
them and this reads them back, which proves the arithmetic and nothing about
the air. 3200/4 has at least been *seen*: 931.8625 MHz carries it, sync
matching at zero errors, cycle 14 frame 126. And one trap is worth naming
because two hours went into it: a four-level frame whose other phase is
carrying all-ones filler has no inner symbols in it at all, so its deviation
histogram is a clean two-level one and every measurement says two-level. The
frame before it had all four levels. Do not conclude a mode from one frame.

Protocol values are from the Grayson Wireless thesis *Design and
Implementation of a Practical FLEX Paging Decoder* (frame format, block
interleaving, codeword), cross-checked field by field against the sync words
and word layouts published with jjwbruijn's POCSAG/FLEX modem, and then
against this dongle. None of it is Motorola's documentation, which is not
public; where a field is not used here it is because it could not be
confirmed, and it is left unread rather than guessed at.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace

import numpy as np

from .pocsag import LOST_CHAR, MAX_PAGES, MIN_IF_RATE_HZ, check

# --------------------------------------------------------------------------
# The protocol
# --------------------------------------------------------------------------

# Sync1 and the frame information word are always sent at this rate, whatever
# the data that follows them runs at. It is what the hunt clock is set to.
SYNC_BAUD = 1600

# Sync1 is 32 dotting bits, the A word, sixteen bits of inverted dotting, then
# A inverted. The dotting is not searched for - it carries no information the
# A word does not - so the pattern this looks for starts at A.
SYNC_B = 0x5555
SYNC_BITS = 112
FIW_BIT_OFFSET = 80

# The A word says which mode the rest of the frame is in. The low sixteen bits
# are the same in all of them; the high sixteen are the marker.
A_1600_2 = 0x78F35939
A_3200_2 = 0x84E75939
A_3200_4 = 0x4F975939
A_6400 = 0x215F5939
# A fifth pattern exists and means the network is asking pagers to resynchronise.
# It opens no data, so it is recognised and skipped rather than decoded.
A_RESYNC = 0xCB205939

FRAME_SECONDS = 1.875
BLOCK_SECONDS = 0.16
BLOCKS_PER_FRAME = 11
DATA_SECONDS = BLOCKS_PER_FRAME * BLOCK_SECONDS
SYNC2_SECONDS = 0.025
# From the first bit of the A word to the first symbol of block 0.
DATA_DELAY_SECONDS = SYNC_BITS / SYNC_BAUD + SYNC2_SECONDS

CODEWORD_BITS = 32
WORDS_PER_BLOCK = 8
WORDS_PER_PHASE = BLOCKS_PER_FRAME * WORDS_PER_BLOCK
FRAMES_PER_CYCLE = 128

# How far a 32-bit window may sit from the A word and still be taken for it.
# Four, where POCSAG allows two, because there is a great deal more evidence
# here: the same window has to match A, its own inverse 48 bits later, and the
# dotting in between, so a false hit needs 80 bits to go wrong together.
_SYNC_TOLERANCE = 4
_B_TOLERANCE = 3

# Positions across one symbol the timing estimator tries, and how much of the
# measured error it acts on. Same mechanism as `pocsag._BitTrack` and the same
# reasoning; see there for why the estimate is smoothed across blocks.
_TIMING_CANDIDATES = 16
_TIMING_GAIN = 0.35
_ENERGY_DECAY = 0.6

# Where the line between an inner and an outer four-level symbol goes, as a
# fraction of the full deviation measured on the frame's own sync word. In
# theory the levels are at one and three units and the line belongs at two, so
# two thirds; measured against 929.6125 MHz the best answer is 0.56, and the
# curve is flat from 0.55 to 0.58 and falls away either side. The difference is
# that a data symbol does not reach as far as a long run of sync dotting does.
# Taking the threshold from the *data* instead is what the first draft did, and
# it is 24 points of codeword recovery worse: how far the symbols spread
# depends on what is being sent, so a block of idle fill - which is nearly all
# outer levels - moved the line up until nothing was inner.
_INNER_OUTER = 0.56

# How long a message that says it is continued waits for the rest of itself.
#
# The protocol allows the wait to be very long: a pager may be addressed once
# per cycle, which is four minutes. A listener is not a pager, though, and a
# readable half of somebody's message held back for four minutes in case the
# rest turns up is worse than the same half shown with an ellipsis on it. In
# the traffic this was written against the continuations were immediate - a
# message on 929.6125 MHz ran across frames 51, 52, 53 and 55, which is eight
# frames end to end - so this is set to eight frames, and a fragment that has
# not been continued by then goes up marked incomplete.
FRAGMENT_SECONDS = 8 * FRAME_SECONDS

# Vector types. Only the ones that carry something readable are named; the
# rest are reported by number rather than guessed at.
VECTOR_SECURE = 0
VECTOR_SHORT_INSTRUCTION = 1
VECTOR_SHORT_MESSAGE = 2
VECTOR_NUMERIC = 3
VECTOR_SPECIAL = 4
VECTOR_ALPHANUMERIC = 5
VECTOR_HEX = 6
VECTOR_NUMBERED_NUMERIC = 7

VECTOR_NAMES = {
    VECTOR_SECURE: "secure",
    VECTOR_SHORT_INSTRUCTION: "instruction",
    VECTOR_SHORT_MESSAGE: "short",
    VECTOR_NUMERIC: "numeric",
    VECTOR_SPECIAL: "numeric",
    VECTOR_ALPHANUMERIC: "alphanumeric",
    VECTOR_HEX: "binary",
    VECTOR_NUMBERED_NUMERIC: "numeric",
}

_NUMERIC_VECTORS = frozenset(
    {VECTOR_NUMERIC, VECTOR_SPECIAL, VECTOR_NUMBERED_NUMERIC}
)

# Four bits per character. Ten digits, then the spare codes a telephone number
# and an urgent call need. Two of the sixteen are a space; that is the table,
# not a transcription slip.
NUMERIC_TABLE = "0123456789 U -]["

# The address values that are a capcode on their own, and what to subtract.
# Outside this range an address word is one half of a two-word address, or it
# is reserved for the network talking to itself rather than to a pager.
SHORT_ADDRESS_LOW = 0x008001
SHORT_ADDRESS_HIGH = 0x1E0000
SHORT_ADDRESS_BIAS = 0x8000
LONG_FIRST_HIGH = 0x008000
LONG_SECOND_LOW = 0x1F7FFF
IDLE_ADDRESS = 0x1FFFFF

# The character a transmitter pads the last codeword of a message with.
PAD_CHAR = 0x03

# The IF has to carry the deviation - +/-4.8 kHz nominal, wider than POCSAG's -
# and the modulation on top of it. The floor is POCSAG's, because the same
# argument applies and the same channel widths are involved.
MIN_IF_RATE_HZ = MIN_IF_RATE_HZ


@dataclass(frozen=True)
class Mode:
    """One of the four ways a FLEX frame can carry its data.

    `name` is how the industry writes it - bits per second over levels. Every
    other number follows from those two, which is worth having as properties
    rather than as a table: 88 codewords per phase is a constant of the
    protocol, and the higher rates reach their speed by carrying more phases
    or more bits per symbol, never by lengthening the frame.
    """

    name: str
    bps: int
    levels: int

    @property
    def phases(self) -> int:
        """How many 1600 bps streams are multiplexed together."""
        return self.bps // SYNC_BAUD

    @property
    def bits_per_symbol(self) -> int:
        return 1 if self.levels == 2 else 2

    @property
    def symbol_rate(self) -> int:
        """Symbols per second on the air - 1600 or 3200, never 6400."""
        return self.bps // self.bits_per_symbol

    @property
    def symbols_per_block(self) -> int:
        return CODEWORD_BITS * WORDS_PER_BLOCK * self.phases // self.bits_per_symbol


MODES: dict[int, Mode] = {
    A_1600_2: Mode("1600", 1600, 2),
    A_3200_2: Mode("3200/2", 3200, 2),
    A_3200_4: Mode("3200/4", 3200, 4),
    A_6400: Mode("6400/4", 6400, 4),
}


# --------------------------------------------------------------------------
# Words and fields
# --------------------------------------------------------------------------


def _reverse21(value: int) -> int:
    """The 21 information bits, first-transmitted first."""
    out = 0
    for _ in range(21):
        out = (out << 1) | (value & 1)
        value >>= 1
    return out


def _fields(word: int) -> int:
    """A checked codeword's information bits, in the order FLEX numbers them.

    Everything in this module reads fields out of the result of this with a
    plain shift and mask, which is the whole point of doing it once here. See
    the module docstring: the two protocols number their bits from opposite
    ends, and reading a FLEX field off a POCSAG-shaped word gives an answer
    that looks like a capcode.
    """
    return _reverse21((word >> 11) & 0x1FFFFF)


def checksum_ok(fields: int) -> bool:
    """The four-bit checksum the overhead words carry, in bits 0-3.

    Sum of the four nibbles above it plus the last bit, complemented. It is
    not error correction and cannot repair anything - the BCH code has already
    done what can be done - but a frame information word or a block
    information word is a codeword whose *meaning* the app then trusts
    completely, and this is a second, independent reason to trust it.
    """
    total = (
        ((fields >> 4) & 0xF)
        + ((fields >> 8) & 0xF)
        + ((fields >> 12) & 0xF)
        + ((fields >> 16) & 0xF)
        + ((fields >> 20) & 1)
    )
    return ((~total) & 0xF) == (fields & 0xF)


def _printable(text: str) -> str:
    """The reading, with anything unprintable kept off the screen."""
    return "".join(c if c.isprintable() else " " for c in text).rstrip()


@dataclass(frozen=True)
class FrameInfo:
    """Where in the four-minute cycle this frame sits."""

    cycle: int
    frame: int
    valid: bool

    @property
    def label(self) -> str:
        return f"cycle {self.cycle} frame {self.frame}"


def frame_info(word: int) -> FrameInfo:
    fields = _fields(word)
    return FrameInfo(
        cycle=(fields >> 4) & 0xF,
        frame=(fields >> 8) & 0x7F,
        valid=checksum_ok(fields),
    )


# --------------------------------------------------------------------------
# What comes out
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class FlexPage:
    """One message, as it should be read out to somebody.

    Deliberately shaped like `pocsag.Page`, because the two arrive on the same
    screen and a reader does not care which protocol a pager runs. `kind` is
    `alphanumeric`, `numeric`, `tone` for a page that carried no message, or
    `lost` for one whose codewords did not survive - the same four readings,
    and `lost` means the same thing here: this receiver had a bad afternoon,
    not the pager.

    What FLEX adds is `frame` and `cycle`, which say when in the network's own
    clock the page was sent, and `complete`. A message may be fragmented
    across frames, so a page can be shown before the rest of it has arrived;
    `complete` false says so rather than letting a half message look whole.
    """

    capcode: int
    kind: str
    text: str
    numeric: str = ""
    alpha: str = ""
    baud: int = 0
    mode: str = ""
    frame: int = -1
    cycle: int = -1
    complete: bool = True
    received: float = field(default_factory=time.time)
    errors: int = 0

    @property
    def label(self) -> str:
        """What to show when the message carries no text at all."""
        if self.kind == "tone":
            return "Beep - no message"
        if self.kind == "lost":
            return "Message lost - too damaged to read"
        if not self.complete:
            return f"{self.text} ..."
        return self.text


@dataclass(frozen=True)
class FlexState:
    """Everything heard so far. Immutable, so it can cross threads."""

    pages: tuple[FlexPage, ...] = ()
    mode: str | None = None
    codewords_ok: int = 0
    codewords_bad: int = 0
    codewords_idle: int = 0
    frames: int = 0
    last_frame: int = -1
    last_cycle: int = -1

    @property
    def baud(self) -> int | None:
        """The bit rate of the last frame read, for a display shared with POCSAG."""
        if self.mode is None:
            return None
        return int(self.mode.split("/")[0])

    @property
    def quality(self) -> float:
        """Share of codewords that arrived intact, 0 to 1."""
        total = self.codewords_ok + self.codewords_bad
        return self.codewords_ok / total if total else 0.0


# --------------------------------------------------------------------------
# Symbols
# --------------------------------------------------------------------------


class _SyncClock:
    """The 1600 bps clock the sync hunt runs on.

    The same integrate-and-dump as `pocsag._BitTrack`, for the same reasons -
    the running sum across a symbol is the matched filter for a rectangular
    one, and no whole number of samples fits in a symbol at any rate the radio
    produces. It differs in what it hands back: every bit's *position*
    travels with it, because a sync word is worth nothing here unless the
    sample it started at is known. That instant is what the whole frame is
    then measured from.

    Positions are absolute sample counts since the receiver was reset, so
    trimming the sample buffer cannot move them.
    """

    def __init__(self, if_rate: float) -> None:
        self.samples_per_bit = if_rate / SYNC_BAUD
        step = self.samples_per_bit / _TIMING_CANDIDATES
        self._offsets = (np.arange(_TIMING_CANDIDATES) - _TIMING_CANDIDATES // 2) * step
        self._centre = _TIMING_CANDIDATES // 2
        self.reset()

    def reset(self, position: float = 0.0) -> None:
        # A symbol in, not at the start: the first reading needs half a symbol
        # of samples behind it for the timing candidates to reach back into,
        # and a clock sitting exactly on the first sample has none.
        self.position = float(position) + self.samples_per_bit
        self._energy = np.zeros(_TIMING_CANDIDATES)

    @property
    def lookbehind(self) -> float:
        """Samples before `position` that have to stay in the buffer.

        A whole sync period and a little more, not one bit. The hunt only
        reports a sync word once the 112 bits behind it have all arrived, so
        by then the clock is that far past where the frame began - and the
        frame's own samples are what `_refine` needs to measure the anchor
        from. Keeping one bit, which is all the slicing needs, threw those
        samples away a moment before they were asked for.
        """
        return self.samples_per_bit * (SYNC_BITS + 4)

    def feed(
        self, samples: np.ndarray, origin: float
    ) -> tuple[np.ndarray, np.ndarray]:
        """Read whole bits out of `samples`, and re-steer the clock.

        `origin` is the absolute position of `samples[0]`. Returns the bits and
        the absolute position each one started at.
        """
        spb = self.samples_per_bit
        local = self.position - origin
        half = 0.5 * spb
        room = samples.size - 0.5 - half - local
        count = int(room // spb) if room > 0 else 0
        if count <= 0 or local < half:
            return np.zeros(0, dtype=np.uint8), np.zeros(0, dtype=np.float64)

        total = np.empty(samples.size + 1, dtype=np.float64)
        total[0] = 0.0
        np.cumsum(samples, out=total[1:])
        grid = np.arange(total.size, dtype=np.float64)

        edges = (
            local
            + self._offsets[:, None]
            + spb * np.arange(count + 1)[None, :]
        )
        run = np.interp(edges.ravel() + 0.5, grid, total).reshape(edges.shape)
        values = np.diff(run, axis=1) / spb

        energy = np.abs(values).mean(axis=1)
        self._energy = self._energy * _ENERGY_DECAY + energy * (1.0 - _ENERGY_DECAY)
        error = float(self._offsets[int(np.argmax(self._energy))])

        positions = self.position + spb * np.arange(count)
        self.position += count * spb + _TIMING_GAIN * error
        centre = values[self._centre]
        return (centre > centre.mean()).astype(np.uint8), positions


def _rolling_words(bits: np.ndarray, width: int, count: int) -> np.ndarray:
    """`count` windows of `width` bits, each packed with the first bit highest."""
    out = np.zeros(count, dtype=np.uint32)
    for shift in range(width):
        out = (out << np.uint32(1)) | bits[shift : shift + count]
    return out


@dataclass(frozen=True)
class _Sync:
    mode: Mode
    value: int
    position: float
    inverted: bool
    info: FrameInfo
    # The full-deviation level, measured on this frame's own sync word. Zero
    # until `_refine` has measured it.
    level: float = 0.0


class _Hunter:
    """Bits in, sync words out. Stateless about locking, like POCSAG's.

    A FLEX transmitter that is on the air at all sends a frame every 1.875 s,
    so a lock would only have to be reacquired every time the transmitter
    stopped - and a receiver that has to notice it lost one is a receiver with
    a recovery path to get wrong. Looking for the pattern everywhere costs
    eight vectorised comparisons per block and cannot get stuck.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._bits = np.zeros(0, dtype=np.uint8)
        self._at = np.zeros(0, dtype=np.float64)

    def feed(self, bits: np.ndarray, positions: np.ndarray) -> list[_Sync]:
        if bits.size:
            self._bits = np.concatenate((self._bits, bits))
            self._at = np.concatenate((self._at, positions))
        count = self._bits.size - SYNC_BITS
        if count <= 0:
            return []

        a_words = _rolling_words(self._bits, CODEWORD_BITS, count)
        b_words = _rolling_words(self._bits[32:], 16, count)
        tail = _rolling_words(self._bits[48:], CODEWORD_BITS, count)
        fiw = _rolling_words(self._bits[FIW_BIT_OFFSET:], CODEWORD_BITS, count)

        found: list[_Sync] = []
        for value, mode in MODES.items():
            for inverted in (False, True):
                mask = np.uint32(0xFFFFFFFF if inverted else 0)
                want = np.uint32(value) ^ mask
                errors_a = np.bitwise_count(a_words ^ want)
                errors_tail = np.bitwise_count(tail ^ want ^ np.uint32(0xFFFFFFFF))
                errors_b = np.bitwise_count(
                    b_words ^ (np.uint32(SYNC_B) ^ (mask & np.uint32(0xFFFF)))
                )
                hits = np.flatnonzero(
                    (errors_a <= _SYNC_TOLERANCE)
                    & (errors_tail <= _SYNC_TOLERANCE)
                    & (errors_b <= _B_TOLERANCE)
                )
                for index in hits.tolist():
                    word = int(fiw[index])
                    found.append(
                        _Sync(
                            mode=mode,
                            value=value,
                            position=float(self._at[index]),
                            inverted=inverted,
                            info=frame_info(word ^ (0xFFFFFFFF if inverted else 0)),
                        )
                    )

        # Everything up to `count` has been examined; the tail still needs bits
        # that have not arrived, so it stays.
        self._bits = self._bits[count:]
        self._at = self._at[count:]
        found.sort(key=lambda sync: sync.position)
        return found


def _sync_pattern(value: int, inverted: bool) -> np.ndarray:
    """The 80 bits of Sync1 that are known before they arrive, as +/-1.

    A, then the inverted dotting, then A's own complement. The frame
    information word behind them is not in here: it carries the frame number,
    which is the one thing about a sync period that is not known in advance.
    """
    word = value ^ (0xFFFFFFFF if inverted else 0)
    bits = [(word >> shift) & 1 for shift in range(31, -1, -1)]
    marker = SYNC_B ^ (0xFFFF if inverted else 0)
    bits += [(marker >> shift) & 1 for shift in range(15, -1, -1)]
    tail = word ^ 0xFFFFFFFF
    bits += [(tail >> shift) & 1 for shift in range(31, -1, -1)]
    return np.where(np.array(bits, dtype=np.int8) > 0, 1.0, -1.0)


def _refine(
    samples: np.ndarray,
    origin: float,
    position: float,
    if_rate: float,
    pattern: np.ndarray,
) -> tuple[float, float] | None:
    """Where the sync word really started, to a fraction of a data symbol.

    The hunt runs at 1600 bps because that is the rate Sync1 is sent at, and
    its clock is only ever accurate to a fraction of one of *its* bits. A
    fraction of a 1600 bps bit is up to two whole symbols at 6400, so the
    frame's data cannot be sliced from that position: the timing search inside
    a block reaches half a symbol either way and a whole-symbol error is not
    something it can see, because every whole-symbol offset opens the eye
    exactly as wide as the right one and only the checkwords can tell them
    apart.

    So the anchor is measured rather than inherited. Eighty bits of Sync1 are
    known exactly before they arrive - that is what a sync word is - so
    correlating those against the signal is the matched filter for the whole
    pattern, and its peak is the instant the frame started. Sub-sample
    resolution comes free: the correlation is evaluated on a grid finer than a
    sample and interpolated.
    """
    spb = if_rate / SYNC_BAUD
    span = np.arange(pattern.size + 1)
    steps = np.linspace(-1.0, 1.0, 65) * spb
    local = position - origin
    if local + steps[0] < 0.5 * spb:
        return None
    if local + steps[-1] + (pattern.size + 1) * spb + 1 >= samples.size:
        return None

    total = np.empty(samples.size + 1, dtype=np.float64)
    total[0] = 0.0
    np.cumsum(samples, out=total[1:])
    grid = np.arange(total.size, dtype=np.float64)
    edges = local + steps[:, None] + spb * span[None, :]
    run = np.interp(edges.ravel() + 0.5, grid, total).reshape(edges.shape)
    values = np.diff(run, axis=1)
    values = values - values.mean(axis=1, keepdims=True)
    score = values @ pattern
    best = int(np.argmax(score))
    if best in (0, steps.size - 1):
        # The peak is at the edge of what was searched, so it may be outside.
        # A sync word this far from where the clock put it is not one.
        return None
    # Three points around the peak give the top of the parabola through them,
    # which is a fraction of a step rather than a whole one.
    left, middle, right = score[best - 1], score[best], score[best + 1]
    divisor = left - 2.0 * middle + right
    shift = 0.0 if divisor == 0 else 0.5 * (left - right) / divisor
    step = steps[1] - steps[0]
    # Sync1 is two-level whatever the data behind it is, so the deviation it
    # swings between is full deviation - the outer pair of a four-level frame.
    # That is the one amplitude reference in a frame that does not depend on
    # what the frame happens to be carrying, which is why the inner/outer
    # decision is measured here rather than from the data. See `_symbol_bits`.
    level = float(np.mean(np.abs(values[best])))
    return position + steps[best] + shift * step, level


def _symbol_bits(values: np.ndarray, mode: Mode, level: float = 0.0) -> np.ndarray:
    """Soft symbols in, bits out, one or two per symbol.

    The slicing level is the block's own mean rather than zero: the
    discriminator sits off centre by however far the tuning is off, and over
    160 ms of a balanced transmission the mean *is* that offset.

    Four-level symbols sit at +/-1 and +/-3 units of deviation, so the mean of
    their absolute values is two units and that is where the scale comes from
    - measured from the block in hand rather than assumed, because the
    deviation a transmitter actually runs is its own business. The sign of a
    symbol gives one bit and whether it is an outer level gives the other,
    which is a Gray code: the two levels either side of any decision differ in
    one bit, so the commonest error costs one bit and not two.
    """
    centred = values - values.mean()
    if mode.bits_per_symbol == 1:
        return (centred > 0.0).astype(np.uint8)
    reference = level if level > 0.0 else float(np.percentile(np.abs(centred), 85))
    high = centred > 0.0
    outer = np.abs(centred) > _INNER_OUTER * reference
    pairs = np.empty((centred.size, 2), dtype=np.uint8)
    pairs[:, 0] = high
    pairs[:, 1] = outer
    return pairs.ravel()


def _deinterleave(bits: np.ndarray, phases: int) -> np.ndarray:
    """One block's bits in, `phases` x 8 codewords out.

    The block is transmitted a column at a time: the first bit of all eight
    codewords of all phases, then the second bit of all eight, and so on for
    32 columns. Which makes the de-interleaver a reshape - and the first
    column the *top* bit of each codeword, because FLEX numbers its bits from
    the first one sent and `pocsag.check` expects the parity bit last.
    """
    table = bits.reshape(CODEWORD_BITS, WORDS_PER_BLOCK, phases).astype(np.uint32)
    weights = (np.uint32(1) << np.arange(CODEWORD_BITS - 1, -1, -1, dtype=np.uint32))
    return (table * weights[:, None, None]).sum(axis=0, dtype=np.uint32).T


def _is_fill(word: int) -> bool:
    """Whether a codeword is the filler a phase with nothing to say sends.

    A transmitter pads its unused codewords with alternating words of all
    ones and all zeros, and neither is a message. The all-zero one is a valid
    codeword and the all-one one is not, so counting them tells a listener
    that half the codewords on a perfectly received idle channel failed -
    which is the app being wrong about itself. They are set aside instead, and
    `FlexState.quality` is the share of the codewords that were *sent* as
    information.

    Two bits of slack because a fade lands on filler as readily as on a
    message, and a word one bit from all-ones was never anything else: the
    code's minimum distance is six. Same argument as the damaged idle codeword
    in `decode/pocsag.py`, and the same tolerance.
    """
    return bin(word).count("1") <= 2 or bin(word ^ 0xFFFFFFFF).count("1") <= 2


@dataclass(frozen=True)
class _Frame:
    """One frame's worth of codewords, and how they arrived."""

    words: list[list[int | None]]
    ok: int
    bad: int
    idle: int


class _FrameReader:
    """One frame's samples in, one frame's checked codewords out.

    Eleven blocks, each re-measuring its own timing across a fraction of a
    symbol. The anchor from the sync word is good to a small part of a symbol
    already; this is here because a block is the unit the interleaving works
    in, so a block that lands badly should cost one block rather than the rest
    of the frame.
    """

    def __init__(
        self, if_rate: float, mode: Mode, inverted: bool, level: float = 0.0
    ) -> None:
        self.if_rate = float(if_rate)
        self.mode = mode
        self.inverted = inverted
        self.level = float(level)
        self.samples_per_symbol = self.if_rate / mode.symbol_rate
        step = self.samples_per_symbol / _TIMING_CANDIDATES
        self._offsets = (np.arange(_TIMING_CANDIDATES) - _TIMING_CANDIDATES // 2) * step

    def read(self, samples: np.ndarray, start: float) -> _Frame:
        """Slice the whole frame. `start` is block 0's first symbol, in `samples`."""
        mode = self.mode
        words: list[list[int | None]] = [
            [None] * WORDS_PER_PHASE for _ in range(mode.phases)
        ]
        ok = bad = idle = 0

        total = np.empty(samples.size + 1, dtype=np.float64)
        total[0] = 0.0
        np.cumsum(samples, out=total[1:])
        grid = np.arange(total.size, dtype=np.float64)
        count = mode.symbols_per_block

        for block in range(BLOCKS_PER_FRAME):
            at = start + block * BLOCK_SECONDS * self.if_rate
            values = self._slice(total, grid, at, count, samples.size)
            if values is None:
                break
            if self.inverted:
                values = -values
            table = _deinterleave(
                _symbol_bits(values, mode, self.level), mode.phases
            )
            for phase in range(mode.phases):
                for index in range(WORDS_PER_BLOCK):
                    word = int(table[phase, index])
                    if _is_fill(word):
                        idle += 1
                        continue
                    checked = check(word)
                    if checked is None:
                        bad += 1
                        continue
                    ok += 1
                    words[phase][block * WORDS_PER_BLOCK + index] = checked[0]
        return _Frame(words=words, ok=ok, bad=bad, idle=idle)

    def _slice(
        self,
        total: np.ndarray,
        grid: np.ndarray,
        at: float,
        count: int,
        limit: int,
    ) -> np.ndarray | None:
        """`count` symbols from `at`, at whichever offset opens the eye widest."""
        spb = self.samples_per_symbol
        half = 0.5 * spb
        if at < half or at + (count + 1) * spb + half >= limit:
            return None
        edges = at + self._offsets[:, None] + spb * np.arange(count + 1)[None, :]
        run = np.interp(edges.ravel() + 0.5, grid, total).reshape(edges.shape)
        values = np.diff(run, axis=1) / spb
        centred = values - values.mean(axis=1, keepdims=True)
        return values[int(np.argmax(np.abs(centred).mean(axis=1)))]


# --------------------------------------------------------------------------
# Addresses, vectors and messages
# --------------------------------------------------------------------------


def capcode(first: int, second: int | None = None) -> tuple[int, int] | None:
    """The pager number an address word or pair of them stands for.

    Returns the capcode and how many words it took, or None where the words
    are not a pager at all: the address space also holds the network talking
    to itself - temporary addresses, operator messages, information services -
    and an idle codeword. Reading one of those as somebody's pager number
    would put a real message against a number that does not exist.
    """
    if first == IDLE_ADDRESS:
        return None
    if SHORT_ADDRESS_LOW <= first <= SHORT_ADDRESS_HIGH:
        return first - SHORT_ADDRESS_BIAS, 1
    if 1 <= first <= LONG_FIRST_HIGH:
        # The first word of a two-word address. The second has to be in the
        # top range for the pair to mean anything; anything else is a lost
        # codeword or a form this does not read, and both are left alone.
        if second is None or second < LONG_SECOND_LOW or second >= IDLE_ADDRESS:
            return None
        return ((IDLE_ADDRESS - second) * 0x8000) + 0x1F8001 + first + 1, 2
    return None


@dataclass(frozen=True)
class _Vector:
    kind: int
    start: int
    length: int
    checksum: int


def _vector(fields: int) -> _Vector:
    kind = (fields >> 4) & 0x7
    start = (fields >> 7) & 0x7F
    if kind in _NUMERIC_VECTORS:
        return _Vector(kind, start, 1 + ((fields >> 14) & 0x7), (fields >> 17) & 0xF)
    return _Vector(kind, start, (fields >> 14) & 0x7F, 0)


@dataclass
class _Fragment:
    """A message being assembled out of however many frames it takes."""

    capcode: int
    number: int
    mode: str
    baud: int
    kind: str
    text: str
    # When the wall clock said it arrived, for the log; and how far into the
    # stream it arrived, which is what it is timed out against. Wall time is
    # the wrong clock for that: a capture read off disk gets through a minute
    # of radio in a second, and a decoder whose behaviour depends on how fast
    # its input is handed to it cannot be tested. Same argument as POCSAG
    # expiring a message on a count of bits.
    started: float
    opened: float
    errors: int
    damaged: bool
    frame: int
    cycle: int


def _alphanumeric(
    words: list[int | None], start: int, length: int, skip_signature: bool
) -> tuple[str, int]:
    """Three seven-bit characters per codeword. Returns the text and the damage.

    A codeword that failed its checkword holds its place, for exactly the
    reason `pocsag._alphanumeric` spells out at length: the characters after a
    hole are where they were sent, not three positions to the left of it. It
    is cheaper here - twenty-one bits is three whole characters - but the
    consequence of getting it wrong is the same message turning to noise.

    The first seven bits of a message's first codeword are not a character.
    They are a checksum over the text, which this does not verify: it covers
    the fragment rather than the codeword, the BCH check has already spoken
    for every character individually, and a reading that disagreed with it
    would have nothing to offer but silence.
    """
    out: list[str] = []
    errors = 0
    for offset in range(length):
        index = start + offset
        if not 0 <= index < len(words):
            break
        word = words[index]
        if word is None:
            errors += 1
            out.extend([LOST_CHAR] * 3)
            continue
        fields = _fields(word)
        for slot in range(3):
            if offset == 0 and slot == 0 and skip_signature:
                continue
            out.append(chr((fields >> (7 * slot)) & 0x7F))
    text = "".join(out)
    # Everything from the padding character on is the transmitter filling out
    # its last codeword, not anything anybody sent.
    for stop in ("\x03", "\x04"):
        text = text.split(stop)[0]
    return text, errors


def _numeric(words: list[int | None], start: int, length: int) -> tuple[str, int]:
    """Four bits per character, packed straight across codeword boundaries.

    Which is why this reads bits rather than words: twenty-one does not divide
    by four, so a character routinely spans two codewords and the stream has
    to be rebuilt before it can be cut up. A lost codeword contributes
    twenty-one bits of nothing and every character it touches is a hole, the
    same as the alphanumeric reading.
    """
    bits: list[int | None] = []
    errors = 0
    for offset in range(length):
        index = start + offset
        if not 0 <= index < len(words):
            break
        word = words[index]
        # The first codeword of a numeric message opens with two bits of the
        # message's own checksum, so its characters start at bit 2.
        low = 2 if offset == 0 else 0
        if word is None:
            errors += 1
            bits.extend([None] * (21 - low))
            continue
        fields = _fields(word)
        bits.extend((fields >> bit) & 1 for bit in range(low, 21))

    out: list[str] = []
    for at in range(0, len(bits) - 3, 4):
        nibble = bits[at : at + 4]
        if any(bit is None for bit in nibble):
            out.append(LOST_CHAR)
            continue
        value = sum(bit << shift for shift, bit in enumerate(nibble))
        out.append(NUMERIC_TABLE[value])
    return "".join(out).rstrip(), errors


class _Assembler:
    """Checked codewords in, finished pages out.

    One of these per receiver rather than per phase: a message fragmented
    across frames can continue in a different phase of a later frame, so the
    table of half-finished messages belongs above the phase walk.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._open: dict[tuple[int, int], _Fragment] = {}

    def expire(self, elapsed: float) -> list[FlexPage]:
        """Give up on messages whose continuation never arrived.

        What was received is reported rather than discarded, marked
        incomplete. Half of somebody's message with an honest ellipsis on the
        end is worth more than nothing at all, and the alternative is a
        receiver that silently drops every page whose second half was lost -
        which looks exactly like a channel with no traffic on it.
        """
        out: list[FlexPage] = []
        for key, fragment in list(self._open.items()):
            if elapsed - fragment.opened >= FRAGMENT_SECONDS:
                del self._open[key]
                out.append(self._finish(fragment, complete=False))
        return out

    def frame(
        self,
        words_by_phase: list[list[int | None]],
        mode: Mode,
        info: FrameInfo,
        elapsed: float,
    ) -> list[FlexPage]:
        out: list[FlexPage] = []
        for words in words_by_phase:
            out.extend(self._phase(words, mode, info, elapsed))
        return out

    def _phase(
        self,
        words: list[int | None],
        mode: Mode,
        info: FrameInfo,
        elapsed: float,
    ) -> list[FlexPage]:
        """Walk one phase's 88 codewords: overhead, addresses, vectors, text."""
        out: list[FlexPage] = []
        head = words[0]
        if head is None:
            # Nothing in the phase can be found without it. There is no repair
            # available and no scan to fall back on - see the module docstring.
            return out
        fields = _fields(head)
        if not checksum_ok(fields):
            return out
        first_address = ((fields >> 8) & 0x3) + 1
        vector_start = (fields >> 10) & 0x3F
        if not first_address < vector_start <= WORDS_PER_PHASE:
            return out

        at = first_address
        while at < vector_start:
            address_word = words[at]
            if address_word is None:
                at += 1
                continue
            second = words[at + 1] if at + 1 < vector_start else None
            found = capcode(
                _fields(address_word),
                None if second is None else _fields(second),
            )
            if found is None:
                at += 1
                continue
            number, size = found
            vector_at = vector_start + (at - first_address)
            if vector_at >= WORDS_PER_PHASE:
                break
            page = self._message(
                words, number, size, vector_at, mode, info, elapsed
            )
            if page is not None:
                out.append(page)
            at += size
        return out

    def _message(
        self,
        words: list[int | None],
        number: int,
        address_words: int,
        vector_at: int,
        mode: Mode,
        info: FrameInfo,
        elapsed: float,
    ) -> FlexPage | None:
        vector_word = words[vector_at]
        if vector_word is None:
            # The address arrived and what to do with it did not. That is this
            # receiver's failure, not a pager beeping, and it says so.
            return self._lost(number, mode, info)
        vector = _vector(_fields(vector_word))
        if vector.kind in (VECTOR_SHORT_INSTRUCTION, VECTOR_SHORT_MESSAGE):
            return FlexPage(
                capcode=number,
                kind="tone",
                text="",
                baud=mode.bps,
                mode=mode.name,
                frame=info.frame,
                cycle=info.cycle,
            )
        if vector.kind not in _NUMERIC_VECTORS and vector.kind != VECTOR_ALPHANUMERIC:
            # Secure and binary vectors carry something this cannot read. An
            # address was still seen, which is worth reporting as a beep -
            # what is not acceptable is inventing text for it.
            return FlexPage(
                capcode=number,
                kind="tone",
                text="",
                baud=mode.bps,
                mode=mode.name,
                frame=info.frame,
                cycle=info.cycle,
            )

        # Where a message's header sits depends on how long its address was,
        # and the length in the vector counts that header wherever it is. A
        # one-word address puts it at the front of the message itself; a
        # two-word address has a second vector word and puts it there, leaving
        # the whole of the message field to the text.
        #
        # The messages in a phase tile it exactly, and that is what this was
        # checked against: on 929.6125 MHz three messages with vectors reading
        # (13, 45), (57, 27) and (83, 6) occupy words 13-56, 57-82 and 83-87,
        # which fills the 88 of the phase with nothing left over and nothing
        # overlapping. Taking the length as the body's own puts every message
        # one word into the next one, and the last of them past the end.
        body_length = max(0, vector.length - 1)
        if address_words == 1:
            header_at = vector.start
            body_at = vector.start + 1
        else:
            header_at = vector_at + 1
            body_at = vector.start
        if not 0 <= header_at < WORDS_PER_PHASE:
            return None

        if vector.kind in _NUMERIC_VECTORS:
            # A numeric message has no header of its own: its first codeword
            # opens with two bits of the message's own checksum and then goes
            # straight into digits, and nothing in it is a fragment number.
            # Reading one out of it anyway is reading somebody's telephone
            # number as a promise that the rest is coming, and the message
            # then waits for a continuation that was never going to arrive.
            text, errors = _numeric(words, header_at, vector.length)
            return self._finish(
                _Fragment(
                    capcode=number,
                    number=-1,
                    mode=mode.name,
                    baud=mode.bps,
                    kind="numeric",
                    text=text,
                    started=time.time(),
                    opened=elapsed,
                    errors=errors,
                    damaged=False,
                    frame=info.frame,
                    cycle=info.cycle,
                ),
                complete=True,
            )

        header = words[header_at]
        if header is None:
            # The message's own header did not survive, so which fragment it
            # is and what it continues are unknown - but every codeword of the
            # text passed its own checkword and is worth reading out. It goes
            # up marked incomplete, with the hole at the front where the
            # unknown is. Refusing it here would throw away a page this
            # receiver *did* read, which is a worse answer than an honest
            # ellipsis: it was two messages out of three on the first frame
            # ever decoded.
            continued = False
            first = False
            message_no = -1
        else:
            head = _fields(header)
            continued = bool((head >> 10) & 1)
            first = ((head >> 11) & 0x3) == 3
            message_no = (head >> 13) & 0x3F

        text, errors = _alphanumeric(words, body_at, body_length, first)
        kind = "alphanumeric"
        if header is None:
            return self._finish(
                _Fragment(
                    capcode=number,
                    number=-1,
                    mode=mode.name,
                    baud=mode.bps,
                    kind=kind,
                    text=LOST_CHAR + text,
                    started=time.time(),
                    opened=elapsed,
                    errors=errors + 1,
                    damaged=True,
                    frame=info.frame,
                    cycle=info.cycle,
                ),
                complete=False,
            )

        key = (number, message_no)
        if first:
            fragment = _Fragment(
                capcode=number,
                number=message_no,
                mode=mode.name,
                baud=mode.bps,
                kind=kind,
                text=text,
                started=time.time(),
                opened=elapsed,
                errors=errors,
                damaged=False,
                frame=info.frame,
                cycle=info.cycle,
            )
        else:
            fragment = self._open.pop(key, None)
            if fragment is None:
                # A continuation whose opening was never heard. What it says is
                # real and its capcode is real; what is missing is the front of
                # it, and the ellipsis is the honest way to show that.
                fragment = _Fragment(
                    capcode=number,
                    number=message_no,
                    mode=mode.name,
                    baud=mode.bps,
                    kind=kind,
                    text=LOST_CHAR + text,
                    started=time.time(),
                    opened=elapsed,
                    errors=errors,
                    damaged=True,
                    frame=info.frame,
                    cycle=info.cycle,
                )
            else:
                fragment.text += text
                fragment.errors += errors
        if continued:
            self._open[key] = fragment
            return None
        return self._finish(fragment, complete=not fragment.damaged)

    def _lost(self, number: int, mode: Mode, info: FrameInfo) -> FlexPage:
        return FlexPage(
            capcode=number,
            kind="lost",
            text="",
            baud=mode.bps,
            mode=mode.name,
            frame=info.frame,
            cycle=info.cycle,
            errors=1,
        )

    def _finish(self, fragment: _Fragment, complete: bool) -> FlexPage:
        text = _printable(fragment.text)
        kind = fragment.kind
        if not text.replace(LOST_CHAR, "").strip():
            kind = "lost" if fragment.errors else "tone"
        return FlexPage(
            capcode=fragment.capcode,
            kind=kind,
            text=text,
            numeric=text if kind == "numeric" else "",
            alpha=text if kind == "alphanumeric" else "",
            baud=fragment.baud,
            mode=fragment.mode,
            frame=fragment.frame,
            cycle=fragment.cycle,
            complete=complete,
            received=fragment.started,
            errors=fragment.errors,
        )


# --------------------------------------------------------------------------
# The receiver
# --------------------------------------------------------------------------


class FlexReceiver:
    """The whole chain: discriminator output in, `FlexState` out.

    Lives on the demodulator's data slot, exactly where `PocsagReceiver`
    lives and for the same reason: what it needs is the frequency deviation
    itself, before the audio filter has rounded the corners off the symbols
    and before a squelch has muted them.

    It buffers up to one frame of samples - 1.76 s, which is 1.4 MB at a
    96 kHz IF - because a frame is the unit FLEX interleaves and addresses in,
    and there is no way to read the first block of one without the eleventh.
    That is the cost of a synchronous protocol and it is paid once.
    """

    def __init__(self, if_rate: float) -> None:
        if if_rate < MIN_IF_RATE_HZ:
            raise ValueError(f"IF rate {if_rate:.0f} Hz is too narrow for FLEX")
        self._if_rate = float(if_rate)
        self._clock = _SyncClock(self._if_rate)
        self._hunter = _Hunter()
        self._assembler = _Assembler()
        self.reset()

    @property
    def if_rate(self) -> float:
        return self._if_rate

    @property
    def frames(self) -> int:
        """How many frames have been read since the last reset.

        Cheaper than a snapshot, for the one caller that asks on every block:
        the engine, deciding whether this channel has earned the gapless
        stream a frame-oriented protocol needs.
        """
        return self._frames

    def reset(self) -> None:
        """Start again - after a retune there is a different transmitter."""
        self._buffer = np.zeros(0, dtype=np.float64)
        self._origin = 0.0
        self._clock.reset(0.0)
        self._hunter.reset()
        self._assembler.reset()
        self._pending: _Sync | None = None
        self._floor = 0.0
        self._elapsed = 0.0
        self._pages: list[FlexPage] = []
        self._mode: str | None = None
        self._ok = 0
        self._bad = 0
        self._idle = 0
        self._frames = 0
        self._last = FrameInfo(-1, -1, False)

    def process(self, discriminator: np.ndarray) -> None:
        block = np.asarray(discriminator, dtype=np.float64).ravel()
        if block.size == 0:
            return
        self._buffer = (
            np.concatenate((self._buffer, block)) if self._buffer.size else block.copy()
        )
        self._elapsed += block.size / self._if_rate

        bits, positions = self._clock.feed(self._buffer, self._origin)
        for sync in self._hunter.feed(bits, positions):
            # A frame already being waited for owns the next 1.875 s, and the
            # dotting inside a frame can match a sync word by chance. The floor
            # is what stops one frame being decoded twice from two hits.
            if sync.position < self._floor:
                continue
            anchor = _refine(
                self._buffer,
                self._origin,
                sync.position,
                self._if_rate,
                _sync_pattern(sync.value, sync.inverted),
            )
            if anchor is None:
                continue
            where, level = anchor
            self._pending = replace(sync, position=where, level=level)
            self._floor = where + FRAME_SECONDS * self._if_rate * 0.5
        self._settle()
        self._collect(self._assembler.expire(self._elapsed))
        self._trim()

    def _settle(self) -> None:
        """Decode the frame being waited for, once all of it has arrived."""
        sync = self._pending
        if sync is None:
            return
        start = sync.position + DATA_DELAY_SECONDS * self._if_rate
        needed = start + (DATA_SECONDS + 0.01) * self._if_rate
        end = self._origin + self._buffer.size
        if end < needed:
            return

        # One symbol of margin in front, because the timing candidates reach
        # back half of one and `np.interp` would quietly clamp instead.
        margin = self._if_rate / sync.mode.symbol_rate + 2.0
        first = int(np.floor(start - margin))
        offset = first - self._origin
        if offset < 0:
            # The samples went past before the frame could be assembled. Drop
            # it rather than decode a frame missing its front.
            self._pending = None
            return
        segment = self._buffer[int(offset) : int(needed - self._origin) + 2]
        reader = _FrameReader(
            self._if_rate, sync.mode, sync.inverted, sync.level
        )
        frame = reader.read(segment, start - first)
        self._pending = None
        self._ok += frame.ok
        self._bad += frame.bad
        self._idle += frame.idle
        self._frames += 1
        if frame.ok:
            self._mode = sync.mode.name
            self._last = sync.info
        self._collect(
            self._assembler.frame(
                frame.words, sync.mode, sync.info, self._elapsed
            )
        )

    def _collect(self, pages: list[FlexPage]) -> None:
        if not pages:
            return
        self._pages.extend(pages)
        if len(self._pages) > MAX_PAGES:
            del self._pages[: len(self._pages) - MAX_PAGES]

    def _trim(self) -> None:
        """Drop samples nothing can still want.

        The clock needs a symbol behind where it is; a frame being waited for
        needs everything from its own beginning. Whichever is further back
        decides, and the buffer is cut there.
        """
        keep = self._clock.position - self._clock.lookbehind
        if self._pending is not None:
            keep = min(keep, self._pending.position)
        drop = int(keep - self._origin)
        if drop <= 0:
            return
        drop = min(drop, self._buffer.size)
        self._buffer = self._buffer[drop:].copy()
        self._origin += drop

    def snapshot(self) -> FlexState:
        return FlexState(
            pages=tuple(self._pages),
            mode=self._mode,
            codewords_ok=self._ok,
            codewords_bad=self._bad,
            codewords_idle=self._idle,
            frames=self._frames,
            last_frame=self._last.frame,
            last_cycle=self._last.cycle,
        )


__all__ = [
    "BLOCKS_PER_FRAME",
    "DATA_DELAY_SECONDS",
    "DATA_SECONDS",
    "FRAME_SECONDS",
    "MIN_IF_RATE_HZ",
    "MODES",
    "NUMERIC_TABLE",
    "SYNC_BAUD",
    "VECTOR_NAMES",
    "WORDS_PER_PHASE",
    "FlexPage",
    "FlexReceiver",
    "FlexState",
    "FrameInfo",
    "Mode",
    "capcode",
    "checksum_ok",
    "frame_info",
]
