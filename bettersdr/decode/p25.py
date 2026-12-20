"""P25 trunked radio: reading the control channel.

A trunked system pools a handful of frequencies and hands one to each
conversation as it starts. The frequency that does the handing out is the
control channel, and it transmits continuously: who the system is, which site
this is, where the neighbouring sites are, and - every time somebody keys up -
which talkgroup has just been given which frequency, by which radio, and
whether the call is encrypted. This module reads all of that. It does not
play any voice; that is a different signal on a different frequency.

The chain, from the top:

    window IQ -> shift and decimate to one 12.5 kHz channel at 48 kHz
    -> RRC matched filter -> phase step over one symbol (4800 symbols/s)
    -> frame sync -> NID: BCH(63,16) -> TSBK: deinterleave, rate-1/2 trellis
    (soft Viterbi), CRC-16 -> messages -> the system, its sites and its calls

Four decisions are worth knowing about before reading the code.

**The symbols are read as phase steps, not as FM deviation.** P25 Phase 1 is
specified as C4FM - four-level FM at +/-600 and +/-1800 Hz - and the obvious
receiver is the FM discriminator every other two-way decoder in this app
uses. Measured off air on 2026-12-16, on two seconds of the 700 MHz system
here at 26 dB above the noise, it read 25 of 46 frame headers and only **8**
control messages whole, because that system is simulcast:
several towers on one frequency, transmitting the compatible CQPSK form whose
amplitude dips between symbols, where the discriminator's instantaneous
frequency goes wild. The phase step across one whole symbol is the same
number for both forms (1800 Hz for 1/4800 s is 135 degrees) and does not care
what the trajectory did in between. Read that way the same capture gave
**53 of 53** frames and every message in them, and the non-simulcast 800 MHz
system read the same either way.
So there is one path, and it is the one that reads both.

**A frame is anchored on its sync word, and the sync word sets the levels.**
The 48-bit sync is 24 outer symbols, so a least-squares fit of the received
values against it gives the scale *and* the offset of that frame - the
offset being whatever carrier error the slow AFC has not yet taken out. The
sync is not zero-mean, which is what makes the offset observable. The timing
is refined at the same time, by trying sub-sample offsets and keeping the one
that fits the sync best - the same idea as `decode/flex.py`, for the same
reason: the hunt only finds the frame to within a sample or two.

**Nothing is believed without its checks.** The NID is a BCH(63,16) codeword
whose 16 data bits are only 65,536 possibilities, so it is decoded by nearest
codeword against the whole book rather than by a syndrome decoder. Every
control message carries a CRC-16 after the trellis, and a message that fails
it is counted and dropped. The trellis decoder itself is a soft-decision
Viterbi: a greedy hard-decision walk - what OP25 does - tied and gave up in all
19 frames of the first capture it was tried on, because the code's codewords
are only two bits apart and a one-bit error is a tie.

**Time is the sample count.** As in `decode/adsb.py`: the receiver is fed
blocks whose duration is known exactly, so counting samples gives a clock
that is right even when the DSP thread is late, and the call timers can be
tested without waiting for them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..dsp.correct import FrequencyShifter
from ..dsp.filters import FirDecimator

# -- the air interface -------------------------------------------------------

SYMBOL_RATE = 4800
CHANNEL_RATE_HZ = 48_000
SPS = CHANNEL_RATE_HZ // SYMBOL_RATE  # 10 samples per symbol
# The channel filter's cutoff. A P25 signal occupies about +/-4.5 kHz of its
# 12.5 kHz channel; this keeps all of it and the neighbouring channel out.
CHANNEL_CUTOFF_HZ = 6_000
RRC_BETA = 0.2
RRC_SPAN = 4  # symbols either side

FRAME_SYNC = 0x5575F5FF77FF
SYNC_SYMBOLS = 24
NID_DIBITS = 32
# One status dibit is inserted after every 35 data dibits, counted from the
# first dibit of the frame sync. It says whether the inbound channel is busy
# and carries nothing this receiver wants.
STATUS_PERIOD = 36
TSBK_DIBITS = 98
MAX_TSBKS = 3
# The longest frame read here: a TSDU carrying three TSBKs, status included.
TSDU_MAX_DIBITS = 360

# The sync hunt's threshold, as a normalised correlation against a rectangular
# copy of the sync. A clean frame off air scores 0.92-0.94; noise and data
# score under 0.6.
SYNC_THRESHOLD = 0.8
# Sub-sample timing candidates tried around each hunt hit, in samples.
_TIMING_OFFSETS = np.arange(-6.0, 6.5, 0.5)
# The most bit errors a NID may carry and still be believed. BCH(63,16) has a
# minimum distance of 23, so this is well inside what the code can correct;
# the chance of random data landing this close to some codeword is about one
# in 250,000.
MAX_NID_ERRORS = 7
# How quickly the frequency tracker follows while it is still acquiring, in
# seconds. Once frames decode, each one's sync steers it instead.
AFC_SECONDS = 0.5
# How long without a decoded frame before the tracker goes back to acquiring.
LOCK_TIMEOUT_S = 2.0
# How long a control channel may go without a decoded frame before a session
# tries another one the system has named. A control channel never stops
# transmitting - a frame every 37.5 or 75 ms - so even at 2% of frames lost
# no gap is longer than a fraction of a second, and three seconds of nothing
# is the channel gone rather than a fade.
LOST_S = 3.0
# The same on arriving at a channel, which is longer because the first frame
# waits for the stream to start, the gain to be measured and the frequency
# tracker to settle.
ACQUIRE_S = 5.0

# Data unit IDs, the four bits of the NID that say what kind of frame follows.
DUID_HDU = 0x0
DUID_TDU = 0x3
DUID_LDU1 = 0x5
DUID_TSDU = 0x7
DUID_LDU2 = 0xA
DUID_PDU = 0xC
DUID_TDULC = 0xF
DUID_NAMES = {
    DUID_HDU: "voice header",
    DUID_TDU: "terminator",
    DUID_LDU1: "voice",
    DUID_TSDU: "control",
    DUID_LDU2: "voice",
    DUID_PDU: "data",
    DUID_TDULC: "terminator",
}
# The frames a call is carried in. A conventional channel and a trunked
# system's voice channel both send these; only a control channel sends
# control frames, and it never stops.
VOICE_DUIDS = frozenset({DUID_HDU, DUID_LDU1, DUID_LDU2})
# How much of a frame a short look at a channel reads: the sync, the NID,
# and the one status dibit that falls inside the NID.
HEADER_DIBITS = SYNC_SYMBOLS + NID_DIBITS + 1

# Manufacturer IDs that appear in the MFID byte of a control message. Zero is
# the standard's own; anything else is a vendor's extension.
MFID_STANDARD = 0x00
MFID_MOTOROLA = 0x90
MFID_HARRIS = 0xA4
# Only the two seen on air are named; an unknown MFID is still counted as
# vendor traffic, just not attributed to anybody.
VENDORS = {
    MFID_MOTOROLA: "Motorola",
    MFID_HARRIS: "L3Harris",
}

# -- calls -------------------------------------------------------------------

# How long a call stays on the list after the last message that mentioned it.
# A system repeats the grant of every call in progress on the control
# channel. Measured on the 800 MHz system here over 30 s and 15 talkgroups:
# the median gap between two mentions of one call was 0.30 s and 99% of them
# were under 1.2 s, so this rides out a missed repeat or two and no more.
CALL_HOLD_S = 2.0

# Slots per carrier for each IDEN_UP_TDMA channel type. Types 0-2 are FDMA,
# 3 and 5 are two-slot TDMA on 12.5 kHz, 4 is four-slot on 25 kHz.
TDMA_SLOTS = {0: 1, 1: 1, 2: 1, 3: 2, 4: 4, 5: 2}


# --------------------------------------------------------------------------
# Coding tables
# --------------------------------------------------------------------------

# BCH(63,16) generator, coefficient of x^i at index i. As printed in OP25's
# bch.cc; the order was settled off air - the other reading leaves every NID
# nine or more bits from the nearest codeword.
_BCH_GENERATOR = (
    1, 1, 0, 1, 0, 1, 0, 0, 1, 1, 0, 1, 1, 1, 0, 0,
    1, 0, 1, 1, 1, 0, 1, 1, 1, 1, 0, 1, 0, 0, 0, 0,
    1, 1, 0, 0, 1, 0, 0, 1, 1, 0, 1, 1, 0, 0, 1, 1,
)  # fmt: skip

# The block interleave for a 196-bit data block: output bit i of the
# deinterleaver is input bit `_DEINTERLEAVE[i]`. It moves bits in aligned
# pairs, so it is applied to dibits as `_DEINTERLEAVE[0::2] // 2`.
_DEINTERLEAVE = np.array([
    0, 1, 2, 3, 52, 53, 54, 55, 100, 101, 102, 103, 148, 149, 150, 151,
    4, 5, 6, 7, 56, 57, 58, 59, 104, 105, 106, 107, 152, 153, 154, 155,
    8, 9, 10, 11, 60, 61, 62, 63, 108, 109, 110, 111, 156, 157, 158, 159,
    12, 13, 14, 15, 64, 65, 66, 67, 112, 113, 114, 115, 160, 161, 162, 163,
    16, 17, 18, 19, 68, 69, 70, 71, 116, 117, 118, 119, 164, 165, 166, 167,
    20, 21, 22, 23, 72, 73, 74, 75, 120, 121, 122, 123, 168, 169, 170, 171,
    24, 25, 26, 27, 76, 77, 78, 79, 124, 125, 126, 127, 172, 173, 174, 175,
    28, 29, 30, 31, 80, 81, 82, 83, 128, 129, 130, 131, 176, 177, 178, 179,
    32, 33, 34, 35, 84, 85, 86, 87, 132, 133, 134, 135, 180, 181, 182, 183,
    36, 37, 38, 39, 88, 89, 90, 91, 136, 137, 138, 139, 184, 185, 186, 187,
    40, 41, 42, 43, 92, 93, 94, 95, 140, 141, 142, 143, 188, 189, 190, 191,
    44, 45, 46, 47, 96, 97, 98, 99, 144, 145, 146, 147, 192, 193, 194, 195,
    48, 49, 50, 51,
])  # fmt: skip
_DIBIT_ORDER = _DEINTERLEAVE[0::2] // 2

# The rate-1/2 trellis: `_TRELLIS[state][input]` is the 4-bit codeword sent
# for input dibit `input` from `state`, and the new state is the input.
_TRELLIS = np.array(
    [
        [0x2, 0xC, 0x1, 0xF],
        [0xE, 0x0, 0xD, 0x3],
        [0x9, 0x7, 0xA, 0x4],
        [0x5, 0xB, 0x6, 0x8],
    ]
)

# Dibit <-> symbol: +3 is 01, +1 is 00, -1 is 10, -3 is 11. P25, DMR and NXDN
# all agree on this.
_DIBIT_LEVEL = np.array([1.0, 3.0, -1.0, -3.0])
# Each trellis codeword is two dibits, so two symbol levels.
_CODEWORD_LEVELS = np.array(
    [[_DIBIT_LEVEL[w >> 2], _DIBIT_LEVEL[w & 3]] for w in range(16)]
)


def _sync_symbols() -> np.ndarray:
    dibits = [(FRAME_SYNC >> (46 - 2 * i)) & 3 for i in range(SYNC_SYMBOLS)]
    return _DIBIT_LEVEL[dibits]


SYNC_LEVELS = _sync_symbols()


def _bch_codebook() -> np.ndarray:
    """Every NID codeword, indexed by its 16 data bits, as a 63-bit integer."""
    generator = sum(bit << i for i, bit in enumerate(_BCH_GENERATOR))
    degree = len(_BCH_GENERATOR) - 1

    def parity(data: int) -> int:
        value = data << degree
        for bit in range(value.bit_length() - 1, degree - 1, -1):
            if value >> bit & 1:
                value ^= generator << (bit - degree)
        return value

    basis = [(1 << k) << degree | parity(1 << k) for k in range(16)]
    book = np.zeros(1 << 16, dtype=np.uint64)
    for k, word in enumerate(basis):
        # The code is linear, so the book doubles one data bit at a time.
        book[1 << k : 2 << k] = book[: 1 << k] ^ np.uint64(word)
    return book


_CODEBOOK: np.ndarray | None = None


def _codebook() -> np.ndarray:
    global _CODEBOOK
    if _CODEBOOK is None:
        _CODEBOOK = _bch_codebook()
    return _CODEBOOK


def nid_encode(nac: int, duid: int) -> int:
    """The 64-bit NID for a NAC and DUID: codeword plus the trailing parity bit.

    The last bit is 1 for the two voice frames and 0 for everything else.
    """
    word = int(_codebook()[((nac & 0xFFF) << 4) | (duid & 0xF)])
    return (word << 1) | (1 if duid in (DUID_LDU1, DUID_LDU2) else 0)


def nid_decode(nid: int) -> tuple[int, int, int] | None:
    """(NAC, DUID, bit errors) for a received NID, or None if it is too far gone."""
    distance = np.bitwise_count(_codebook() ^ np.uint64(nid >> 1))
    best = int(np.argmin(distance))
    errors = int(distance[best])
    if errors > MAX_NID_ERRORS:
        return None
    return best >> 4, best & 0xF, errors


def _crc16_table() -> list[int]:
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
        table.append(crc & 0xFFFF)
    return table


_CRC_TABLE = _crc16_table()


def crc16(data: bytes) -> int:
    """The control-message CRC: CCITT polynomial, zero start, inverted."""
    crc = 0
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC_TABLE[((crc >> 8) ^ byte) & 0xFF]
    return crc ^ 0xFFFF


def tsbk_ok(block: bytes) -> bool:
    """Whether a 12-byte control message carries its own CRC."""
    return len(block) == 12 and crc16(block[:10]) == int.from_bytes(block[10:], "big")


def trellis_encode(data: bytes) -> np.ndarray:
    """Twelve bytes to the 98 dibits that carry them, interleaved for the air."""
    bits = np.unpackbits(np.frombuffer(data, dtype=np.uint8))
    dibits = list(bits[0::2] * 2 + bits[1::2]) + [0]  # the flush dibit
    state = 0
    coded = []
    for dibit in dibits:
        word = int(_TRELLIS[state][dibit])
        coded += [word >> 2, word & 3]
        state = int(dibit)
    out = np.zeros(TSBK_DIBITS, dtype=np.uint8)
    out[_DIBIT_ORDER] = coded
    return out


def viterbi(soft: np.ndarray) -> np.ndarray:
    """Soft blocks of 98 symbols, as received, to their 12 bytes each.

    `soft` is (blocks, 98) of symbol values normalised to +/-1, +/-3. Every
    block is decoded at once; the loop is over the 49 trellis steps, not
    over samples.
    """
    soft = np.atleast_2d(soft)
    blocks = soft.shape[0]
    pairs = soft[:, _DIBIT_ORDER].reshape(blocks, 49, 2)
    # Squared distance from what was received to each codeword, every step.
    branch = ((pairs[:, :, None, :] - _CODEWORD_LEVELS[None, None]) ** 2).sum(axis=3)
    metric = np.full((blocks, 4), np.inf)
    metric[:, 0] = 0.0
    back = np.zeros((49, blocks, 4), dtype=np.int8)
    rows = np.arange(blocks)[:, None]
    for step in range(49):
        # candidate[b, s, j]: arrive in state j from state s.
        candidate = metric[:, :, None] + branch[:, step][:, _TRELLIS]
        back[step] = np.argmin(candidate, axis=1)
        metric = candidate[rows, back[step], np.arange(4)[None, :]]
    state = np.argmin(metric, axis=1)
    dibits = np.zeros((blocks, 49), dtype=np.uint8)
    for step in range(48, -1, -1):
        dibits[:, step] = state
        state = back[step, np.arange(blocks), state]
    bits = np.stack([dibits[:, :48] >> 1, dibits[:, :48] & 1], axis=2).reshape(blocks, 96)
    return np.packbits(bits, axis=1)


def _rrc(beta: float, sps: int, span: int) -> np.ndarray:
    t = np.arange(-span * sps, span * sps + 1, dtype=np.float64) / sps
    taps = np.empty_like(t)
    for i, ti in enumerate(t):
        if abs(ti) < 1e-9:
            taps[i] = 1.0 - beta + 4.0 * beta / np.pi
        elif abs(abs(ti) - 1.0 / (4.0 * beta)) < 1e-9:
            taps[i] = (beta / np.sqrt(2.0)) * (
                (1 + 2 / np.pi) * np.sin(np.pi / (4 * beta))
                + (1 - 2 / np.pi) * np.cos(np.pi / (4 * beta))
            )
        else:
            taps[i] = (
                np.sin(np.pi * ti * (1 - beta))
                + 4 * beta * ti * np.cos(np.pi * ti * (1 + beta))
            ) / (np.pi * ti * (1 - (4 * beta * ti) ** 2))
    return taps / taps.sum()


def sync_template(levels: np.ndarray) -> np.ndarray:
    """A sync word's symbol levels held for a symbol each, scaled to unit norm."""
    template = np.repeat(np.asarray(levels, dtype=np.float64), SPS)
    return (template / np.linalg.norm(template)).astype(np.float32)


def sync_energy(span: np.ndarray, length: int) -> np.ndarray:
    """The energy under a template of `length` samples at every lag of `span`.

    Shared by every template of that length, so a reader hunting several
    sync words at once - DMR has four pairs - measures it once.
    """
    return np.convolve(span * span, np.ones(length), mode="valid")


def sync_scores(
    span: np.ndarray, template: np.ndarray, energy: np.ndarray | None = None
) -> np.ndarray:
    """Normalised correlation of `span` against a unit-norm template, every lag.

    +1 is the sync word exactly, at any scale; -1 is its symbol-wise
    complement, which in DMR is the other sync of the pair.
    """
    if energy is None:
        energy = sync_energy(span, template.size)
    corr = np.correlate(span, template, mode="valid")
    return corr / np.sqrt(np.maximum(energy, 1e-12))


def _interpolate(soft: np.ndarray, positions: np.ndarray) -> np.ndarray:
    """`soft` read at fractional sample positions, linearly, held at either end.

    What `np.interp(positions, np.arange(soft.size), soft)` gives, without
    building that index: a reader asking about one sync in a 20 s block
    otherwise pays for the whole block every time, and a noisy channel asks
    thousands of times.
    """
    last = soft.size - 1
    p = np.clip(np.asarray(positions, dtype=np.float64), 0.0, float(last))
    base = np.minimum(np.floor(p).astype(np.intp), max(last - 1, 0))
    frac = p - base
    after = np.minimum(base + 1, last)
    return soft[base] * (1.0 - frac) + soft[after] * frac


def symbols_at(soft: np.ndarray, at: float, count: int) -> np.ndarray:
    """`count` symbols of a soft stream read a symbol apart from position `at`."""
    return _interpolate(soft, at + np.arange(count) * SPS)


def fit_sync(
    soft: np.ndarray, hit: int, levels: np.ndarray
) -> tuple[float, float, float]:
    """Refine a hunt hit on a sync word: (position, scale, offset).

    The received values over the sync are fitted, by least squares, as a
    scale times the known levels plus an offset - the offset being whatever
    carrier error the slow AFC has not yet taken out - at each of a few
    sub-sample timings, and the timing that fits best is kept.
    """
    positions = hit + _TIMING_OFFSETS[:, None] + np.arange(levels.size) * SPS
    heads = _interpolate(soft, positions)
    s = np.asarray(levels, dtype=np.float64)
    s_mean = s.mean()
    s_var = np.sum((s - s_mean) ** 2)
    h_mean = heads.mean(axis=1)
    scale = ((heads - h_mean[:, None]) * (s - s_mean)).sum(axis=1) / s_var
    offset = h_mean - scale * s_mean
    residual = ((heads - scale[:, None] * s - offset[:, None]) ** 2).sum(axis=1)
    error = residual / np.maximum(scale * scale, 1e-9)
    best = int(np.argmin(error))
    return hit + float(_TIMING_OFFSETS[best]), float(scale[best]), float(offset[best])


def hard_dibits(values: np.ndarray) -> np.ndarray:
    """Normalised symbol values to dibits: +3 is 01, +1 is 00, -1 is 10, -3 is 11."""
    return np.where(
        values > 2, 1, np.where(values > 0, 0, np.where(values > -2, 2, 3))
    ).astype(np.uint8)


def strip_status(dibits: np.ndarray) -> np.ndarray:
    """A frame's dibits (or symbols) with the status dibits taken out."""
    keep = (np.arange(dibits.shape[-1]) + 1) % STATUS_PERIOD != 0
    return dibits[..., keep]


def insert_status(dibits: np.ndarray, status: int = 1) -> np.ndarray:
    """The inverse of `strip_status`, for building a frame to transmit."""
    out = []
    for dibit in dibits:
        if (len(out) + 1) % STATUS_PERIOD == 0:
            out.append(status)
        out.append(int(dibit))
    # A frame whose data ends just before a status position still carries
    # it: three TSBKs are 350 data dibits and the frame is 360.
    if (len(out) + 1) % STATUS_PERIOD == 0:
        out.append(status)
    return np.array(out, dtype=np.uint8)


# --------------------------------------------------------------------------
# Messages
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Tsbk:
    """One control message, CRC already checked. `args` is the 64-bit body."""

    opcode: int
    mfid: int
    args: int
    last: bool
    seconds: float
    nac: int

    @classmethod
    def from_bytes(cls, block: bytes, seconds: float = 0.0, nac: int = 0) -> Tsbk:
        return cls(
            opcode=block[0] & 0x3F,
            mfid=block[1],
            args=int.from_bytes(block[2:10], "big"),
            last=bool(block[0] & 0x80),
            seconds=seconds,
            nac=nac,
        )

    def field(self, start: int, width: int) -> int:
        """`width` bits of the body, counted from its first (most significant) bit."""
        return (self.args >> (64 - start - width)) & ((1 << width) - 1)


def tsbk_bytes(opcode: int, args: int, mfid: int = 0, last: bool = True) -> bytes:
    """A 12-byte control message with its CRC, for tests and the transmitter."""
    body = bytes([(0x80 if last else 0) | (opcode & 0x3F), mfid]) + args.to_bytes(
        8, "big"
    )
    return body + crc16(body).to_bytes(2, "big")


# Standard opcodes this module reads.
OP_GRP_V_CH_GRANT = 0x00
OP_GRP_V_CH_GRANT_UPDT = 0x02
OP_GRP_V_CH_GRANT_UPDT_EXP = 0x03
OP_UU_V_CH_GRANT = 0x04
OP_UU_V_CH_GRANT_UPDT = 0x06
# The two secondary control channel broadcasts. The plain form names two
# control channels; the explicit form names one, and its second field is the
# inbound channel radios transmit on, which is no use to a receiver. Which
# opcode is which is as OP25 reads them.
OP_SCCB_EXP = 0x29
OP_IDEN_UP_TDMA = 0x33
OP_IDEN_UP_VU = 0x34
OP_SCCB = 0x39
OP_RFSS_STS_BCST = 0x3A
OP_NET_STS_BCST = 0x3B
OP_ADJ_STS_BCST = 0x3C
OP_IDEN_UP = 0x3D
# Motorola's: a patch, several talkgroups joined into one for an incident.
MOT_GRG_ADD_CMD = 0x00
MOT_GRG_DEL_CMD = 0x01

# What the standard calls each message this module reads, for the log an
# Expert can open. Anything else is shown by its number: a name guessed for a
# message nothing here decodes would be a confident answer with nothing
# behind it.
OPCODE_NAMES = {
    OP_GRP_V_CH_GRANT: "GRP_V_CH_GRANT",
    OP_GRP_V_CH_GRANT_UPDT: "GRP_V_CH_GRANT_UPDT",
    OP_GRP_V_CH_GRANT_UPDT_EXP: "GRP_V_CH_GRANT_UPDT_EXP",
    OP_UU_V_CH_GRANT: "UU_V_CH_GRANT",
    OP_SCCB_EXP: "SCCB_EXP",
    OP_IDEN_UP_TDMA: "IDEN_UP_TDMA",
    OP_IDEN_UP_VU: "IDEN_UP_VU",
    OP_SCCB: "SCCB",
    OP_RFSS_STS_BCST: "RFSS_STS_BCST",
    OP_NET_STS_BCST: "NET_STS_BCST",
    OP_ADJ_STS_BCST: "ADJ_STS_BCST",
    OP_IDEN_UP: "IDEN_UP",
}
MOTOROLA_NAMES = {
    MOT_GRG_ADD_CMD: "MOT_GRG_ADD_CMD",
    MOT_GRG_DEL_CMD: "MOT_GRG_DEL_CMD",
}


def message_name(tsbk: Tsbk) -> str:
    """What a control message is called, or its numbers where nothing here reads it."""
    if tsbk.mfid == MFID_STANDARD:
        return OPCODE_NAMES.get(tsbk.opcode, f"opcode {tsbk.opcode:02X}")
    if tsbk.mfid == MFID_MOTOROLA and tsbk.opcode in MOTOROLA_NAMES:
        return MOTOROLA_NAMES[tsbk.opcode]
    vendor = VENDORS.get(tsbk.mfid, f"vendor {tsbk.mfid:02X}")
    return f"{vendor} opcode {tsbk.opcode:02X}"


@dataclass(frozen=True)
class ChannelPlan:
    """How one of the system's channel numbers becomes a frequency.

    A grant names a channel as a 4-bit plan identifier and a 12-bit number,
    and the system broadcasts what each identifier means. On a TDMA plan the
    number also picks a time slot: two calls share one carrier.
    """

    identifier: int
    base_hz: int
    spacing_hz: int
    bandwidth_hz: int
    transmit_offset_hz: int
    slots: int = 1

    @property
    def tdma(self) -> bool:
        return self.slots > 1


@dataclass(frozen=True)
class Channel:
    """A channel number resolved: where it is, and which slot."""

    number: int
    frequency_hz: int | None
    slot: int | None
    tdma: bool


@dataclass(frozen=True)
class Site:
    """A site of this system or a neighbouring one, as the control channel names it."""

    system_id: int
    rfss: int
    site: int
    control_hz: int | None
    seconds: float

    @property
    def label(self) -> str:
        return f"Site {self.rfss}-{self.site}"


@dataclass(frozen=True)
class Call:
    """A call in progress, or one that has just ended.

    `talkgroup` is the group being spoken to; on a private call it is None and
    `target` is the radio. `source` is the radio that keyed up, when the
    system has said - the grant names it, the updates that repeat while the
    call runs do not. `encrypted` is None until a message carrying the
    service options has been heard.
    """

    talkgroup: int | None
    target: int | None
    source: int | None
    channel: Channel
    encrypted: bool | None
    emergency: bool
    priority: int
    started: float
    updated: float

    @property
    def private(self) -> bool:
        return self.talkgroup is None

    @property
    def key(self) -> tuple[str, int]:
        if self.talkgroup is not None:
            return ("group", self.talkgroup)
        return ("private", self.target or 0)

    @property
    def duration(self) -> float:
        return max(0.0, self.updated - self.started)


@dataclass(frozen=True)
class Talkgroup:
    """What has been heard from one talkgroup this session."""

    talkgroup: int
    calls: int
    first_heard: float
    last_heard: float
    seconds: float
    encrypted_calls: int
    clear_calls: int
    last_source: int | None
    in_call: bool

    @property
    def always_encrypted(self) -> bool:
        return self.encrypted_calls > 0 and self.clear_calls == 0


@dataclass(frozen=True)
class Patch:
    """Talkgroups joined into one: a call to `supergroup` reaches every member."""

    supergroup: int
    members: tuple[int, ...]
    seconds: float


@dataclass(frozen=True)
class P25State:
    """Everything the control channel has said, safe to hand across threads."""

    nac: int | None = None
    wacn: int | None = None
    system_id: int | None = None
    rfss: int | None = None
    site: int | None = None
    control_hz: int | None = None
    vendor: str | None = None
    plans: tuple[ChannelPlan, ...] = ()
    neighbours: tuple[Site, ...] = ()
    secondary_hz: tuple[int, ...] = ()
    calls: tuple[Call, ...] = ()
    talkgroups: tuple[Talkgroup, ...] = ()
    patches: tuple[Patch, ...] = ()
    frames: int = 0
    messages: int = 0
    bad: int = 0
    seconds: float = 0.0
    last_frame: float | None = None

    @property
    def locked(self) -> bool:
        """Whether a control channel has been heard in the last couple of seconds."""
        return self.last_frame is not None and self.seconds - self.last_frame < 2.0

    @property
    def identified(self) -> bool:
        return self.wacn is not None and self.system_id is not None

    @property
    def quality(self) -> float:
        """The share of control messages that arrived whole, 0-1."""
        total = self.messages + self.bad
        return self.messages / total if total else 0.0

    @property
    def tdma(self) -> bool:
        return any(plan.tdma for plan in self.plans)


@dataclass
class _Activity:
    talkgroup: int
    calls: int = 0
    first_heard: float = 0.0
    last_heard: float = 0.0
    seconds: float = 0.0
    encrypted_calls: int = 0
    clear_calls: int = 0
    last_source: int | None = None


@dataclass
class _Call:
    talkgroup: int | None
    target: int | None
    source: int | None
    channel: int
    encrypted: bool | None
    emergency: bool
    priority: int
    started: float
    updated: float
    counted_protection: bool = False


@dataclass
class _Patch:
    supergroup: int
    members: set[int] = field(default_factory=set)
    seconds: float = 0.0


class P25Decoder:
    """Control messages in, the system out. No DSP, no timing, no radio.

    Fed `Tsbk`s in the order they arrived, each stamped with the receiver's
    clock; `snapshot(now)` is the picture at that moment, with every call
    that has not been mentioned for `CALL_HOLD_S` gone from the list and
    counted into its talkgroup's history.
    """

    def __init__(self, call_hold_s: float = CALL_HOLD_S) -> None:
        self.call_hold_s = float(call_hold_s)
        self.reset()

    def reset(self) -> None:
        self.nac: int | None = None
        self.wacn: int | None = None
        self.system_id: int | None = None
        self.rfss: int | None = None
        self.site: int | None = None
        self.control_channel: int | None = None
        self.vendor: str | None = None
        self.plans: dict[int, ChannelPlan] = {}
        self.neighbours: dict[tuple[int, int, int], Site] = {}
        self.secondary: dict[int, float] = {}
        self.calls: dict[tuple[str, int], _Call] = {}
        self.activity: dict[int, _Activity] = {}
        self.patches: dict[int, _Patch] = {}
        self.messages = 0
        # The call the radio has left the control channel to listen to. Its
        # grant cannot be heard repeating while the radio is away, so the
        # silence is no evidence it has ended; the voice is - see `heard`.
        self.listening: tuple[str, int] | None = None

    # -- channel numbers ---------------------------------------------------

    def channel(self, number: int) -> Channel:
        """Resolve a 16-bit channel number against the plans heard so far."""
        plan = self.plans.get(number >> 12)
        if plan is None:
            return Channel(number, None, None, False)
        index = number & 0xFFF
        if plan.tdma:
            return Channel(
                number,
                plan.base_hz + (index // plan.slots) * plan.spacing_hz,
                index % plan.slots,
                True,
            )
        return Channel(number, plan.base_hz + index * plan.spacing_hz, None, False)

    def frequency(self, number: int | None) -> int | None:
        return None if number is None else self.channel(number).frequency_hz

    # -- messages ----------------------------------------------------------

    def feed(self, tsbk: Tsbk) -> None:
        self.messages += 1
        if self.nac is None:
            self.nac = tsbk.nac
        if tsbk.mfid != MFID_STANDARD:
            if tsbk.mfid in VENDORS:
                self.vendor = VENDORS[tsbk.mfid]
            if tsbk.mfid == MFID_MOTOROLA:
                self._motorola(tsbk)
            return
        handler = _HANDLERS.get(tsbk.opcode)
        if handler is not None:
            handler(self, tsbk)

    def _grant(self, tsbk: Tsbk) -> None:
        options = tsbk.field(0, 8)
        self._call(
            talkgroup=tsbk.field(24, 16),
            target=None,
            source=tsbk.field(40, 24) or None,
            channel=tsbk.field(8, 16),
            options=options,
            seconds=tsbk.seconds,
        )

    def _grant_update(self, tsbk: Tsbk) -> None:
        for start in (0, 32):
            channel = tsbk.field(start, 16)
            group = tsbk.field(start + 16, 16)
            if channel or group:
                self._call(group, None, None, channel, None, tsbk.seconds)

    def _grant_update_explicit(self, tsbk: Tsbk) -> None:
        self._call(
            talkgroup=tsbk.field(48, 16),
            target=None,
            source=None,
            channel=tsbk.field(16, 16),
            options=tsbk.field(0, 8),
            seconds=tsbk.seconds,
        )

    def _private_grant(self, tsbk: Tsbk) -> None:
        self._call(
            talkgroup=None,
            target=tsbk.field(16, 24),
            source=tsbk.field(40, 24) or None,
            channel=tsbk.field(0, 16),
            options=None,
            seconds=tsbk.seconds,
        )

    def _call(
        self,
        talkgroup: int | None,
        target: int | None,
        source: int | None,
        channel: int,
        options: int | None,
        seconds: float,
    ) -> None:
        key = ("group", talkgroup) if talkgroup is not None else ("private", target or 0)
        call = self.calls.get(key)
        if call is None or call.channel != channel:
            # A talkgroup moved to another channel is a new call: the old one
            # has ended, and the system has given this one a fresh grant.
            if call is not None:
                self._close(key, call)
            call = _Call(
                talkgroup, target, source, channel, None, False, 0, seconds, seconds
            )
            self.calls[key] = call
            if talkgroup is not None:
                activity = self._activity(talkgroup, seconds)
                activity.calls += 1
        call.updated = seconds
        if source:
            call.source = source
        if options is not None:
            call.emergency = bool(options & 0x80)
            call.encrypted = bool(options & 0x40)
            call.priority = options & 0x07
        if talkgroup is not None:
            activity = self._activity(talkgroup, seconds)
            activity.last_heard = seconds
            if call.source:
                activity.last_source = call.source
            if call.encrypted is not None and not call.counted_protection:
                call.counted_protection = True
                if call.encrypted:
                    activity.encrypted_calls += 1
                else:
                    activity.clear_calls += 1

    def _activity(self, talkgroup: int, seconds: float) -> _Activity:
        activity = self.activity.get(talkgroup)
        if activity is None:
            activity = _Activity(talkgroup, first_heard=seconds, last_heard=seconds)
            self.activity[talkgroup] = activity
        return activity

    def _close(self, key: tuple[str, int], call: _Call) -> None:
        self.calls.pop(key, None)
        if call.talkgroup is not None:
            activity = self._activity(call.talkgroup, call.updated)
            activity.seconds += max(0.0, call.updated - call.started)

    def _plan(self, tsbk: Tsbk) -> None:
        identifier = tsbk.field(0, 4)
        base = tsbk.field(32, 32) * 5
        spacing = tsbk.field(22, 10) * 125
        if tsbk.opcode == OP_IDEN_UP:
            bandwidth = tsbk.field(4, 9) * 125
            offset = tsbk.field(14, 8) * 250_000
            sign = tsbk.field(13, 1)
            slots = 1
        else:
            # IDEN_UP_VU and IDEN_UP_TDMA share a layout: a 4-bit field where
            # IDEN_UP has a 9-bit bandwidth, and a 13-bit offset after a sign.
            kind = tsbk.field(4, 4)
            offset = tsbk.field(9, 13) * spacing
            sign = tsbk.field(8, 1)
            if tsbk.opcode == OP_IDEN_UP_TDMA:
                slots = TDMA_SLOTS.get(kind, 1)
                bandwidth = 25_000 if kind == 4 else 12_500
            else:
                slots = 1
                bandwidth = {4: 6_250, 5: 12_500}.get(kind, 12_500)
        self.plans[identifier] = ChannelPlan(
            identifier, base, spacing, bandwidth, offset if sign else -offset, slots
        )

    def _network(self, tsbk: Tsbk) -> None:
        self.wacn = tsbk.field(8, 20)
        self.system_id = tsbk.field(28, 12)
        self.control_channel = tsbk.field(40, 16)

    def _rfss(self, tsbk: Tsbk) -> None:
        self.system_id = tsbk.field(12, 12)
        self.rfss = tsbk.field(24, 8)
        self.site = tsbk.field(32, 8)
        self.control_channel = tsbk.field(40, 16)

    def _adjacent(self, tsbk: Tsbk) -> None:
        system_id = tsbk.field(12, 12)
        rfss = tsbk.field(24, 8)
        site = tsbk.field(32, 8)
        channel = tsbk.field(40, 16)
        # The frequency is resolved now rather than stored as a number: a
        # neighbour is a place to go, and the plan that names it is this
        # site's.
        self.neighbours[(system_id, rfss, site)] = Site(
            system_id, rfss, site, self.frequency(channel), tsbk.seconds
        )

    def _secondary(self, tsbk: Tsbk) -> None:
        starts = (16,) if tsbk.opcode == OP_SCCB_EXP else (16, 40)
        for start in starts:
            channel = tsbk.field(start, 16)
            if channel and channel != 0xFFFF:
                self.secondary[channel] = tsbk.seconds

    def _motorola(self, tsbk: Tsbk) -> None:
        if tsbk.opcode == MOT_GRG_ADD_CMD:
            supergroup = tsbk.field(0, 16)
            members = {tsbk.field(start, 16) for start in (16, 32, 48)}
            members.discard(supergroup)
            members.discard(0)
            if not members:
                return
            patch = self.patches.setdefault(supergroup, _Patch(supergroup))
            patch.members |= members
            patch.seconds = tsbk.seconds
        elif tsbk.opcode == MOT_GRG_DEL_CMD:
            self.patches.pop(tsbk.field(0, 16), None)

    # -- the call being listened to ----------------------------------------

    def listen(self, talkgroup: int | None) -> None:
        """Say which talkgroup's call the radio is away listening to, or None."""
        self.listening = None if talkgroup is None else ("group", int(talkgroup))

    def heard(self, talkgroup: int, seconds: float) -> None:
        """Voice was heard on a call: it is still going, as surely as a grant says so."""
        call = self.calls.get(("group", int(talkgroup)))
        if call is None:
            return
        call.updated = max(call.updated, seconds)
        activity = self.activity.get(int(talkgroup))
        if activity is not None:
            activity.last_heard = max(activity.last_heard, seconds)

    # -- the picture -------------------------------------------------------

    def expire(self, now: float) -> None:
        for key, call in list(self.calls.items()):
            if key == self.listening:
                continue
            if now - call.updated > self.call_hold_s:
                self._close(key, call)
        for supergroup, patch in list(self.patches.items()):
            # Motorola repeats an active patch every few seconds.
            if now - patch.seconds > 30.0:
                del self.patches[supergroup]

    def snapshot(
        self, now: float, frames: int, bad: int, last_frame: float | None
    ) -> P25State:
        self.expire(now)
        calls = tuple(
            sorted(
                (
                    Call(
                        c.talkgroup,
                        c.target,
                        c.source,
                        self.channel(c.channel),
                        c.encrypted,
                        c.emergency,
                        c.priority,
                        c.started,
                        c.updated,
                    )
                    for c in self.calls.values()
                ),
                key=lambda call: call.started,
            )
        )
        live = {call.talkgroup for call in calls if call.talkgroup is not None}
        talkgroups = tuple(
            sorted(
                (
                    Talkgroup(
                        a.talkgroup,
                        a.calls,
                        a.first_heard,
                        a.last_heard,
                        a.seconds,
                        a.encrypted_calls,
                        a.clear_calls,
                        a.last_source,
                        a.talkgroup in live,
                    )
                    for a in self.activity.values()
                ),
                key=lambda t: -t.last_heard,
            )
        )
        secondary = tuple(
            hz
            for hz in (self.frequency(ch) for ch in sorted(self.secondary))
            if hz is not None
        )
        return P25State(
            nac=self.nac,
            wacn=self.wacn,
            system_id=self.system_id,
            rfss=self.rfss,
            site=self.site,
            control_hz=self.frequency(self.control_channel),
            vendor=self.vendor,
            plans=tuple(self.plans[k] for k in sorted(self.plans)),
            neighbours=tuple(
                sorted(
                    self.neighbours.values(), key=lambda s: (s.system_id, s.rfss, s.site)
                )
            ),
            secondary_hz=secondary,
            calls=calls,
            talkgroups=talkgroups,
            patches=tuple(
                Patch(p.supergroup, tuple(sorted(p.members)), p.seconds)
                for p in sorted(self.patches.values(), key=lambda p: p.supergroup)
            ),
            frames=frames,
            messages=self.messages,
            bad=bad,
            seconds=now,
            last_frame=last_frame,
        )


_HANDLERS = {
    OP_GRP_V_CH_GRANT: P25Decoder._grant,
    OP_GRP_V_CH_GRANT_UPDT: P25Decoder._grant_update,
    OP_GRP_V_CH_GRANT_UPDT_EXP: P25Decoder._grant_update_explicit,
    OP_UU_V_CH_GRANT: P25Decoder._private_grant,
    OP_IDEN_UP: P25Decoder._plan,
    OP_IDEN_UP_VU: P25Decoder._plan,
    OP_IDEN_UP_TDMA: P25Decoder._plan,
    OP_NET_STS_BCST: P25Decoder._network,
    OP_RFSS_STS_BCST: P25Decoder._rfss,
    OP_ADJ_STS_BCST: P25Decoder._adjacent,
    OP_SCCB: P25Decoder._secondary,
    OP_SCCB_EXP: P25Decoder._secondary,
}


# --------------------------------------------------------------------------
# The receiver
# --------------------------------------------------------------------------


class _SymbolStream:
    """One channel of the window, as a stream of phase steps per symbol.

    Shift, decimate to 48 kHz, take out the carrier error, matched-filter,
    and measure the phase turned through over one symbol at every sample.
    The output at a symbol centre is the symbol itself, scaled so the four
    levels land at +/-1 and +/-3: 135 degrees is 3.
    """

    def __init__(self, sample_rate: float, offset_hz: float) -> None:
        if sample_rate % CHANNEL_RATE_HZ:
            raise ValueError(
                f"sample rate {sample_rate} is not a multiple of {CHANNEL_RATE_HZ}"
            )
        self.sample_rate = float(sample_rate)
        self.factor = int(sample_rate // CHANNEL_RATE_HZ)
        self.shifter = FrequencyShifter(sample_rate, -float(offset_hz))
        self.channel = FirDecimator.lowpass(self.factor, CHANNEL_CUTOFF_HZ, sample_rate)
        self.matched = FirDecimator(_rrc(RRC_BETA, SPS, RRC_SPAN), 1, CHANNEL_RATE_HZ)
        self.reset()

    def reset(self) -> None:
        self.shifter.reset()
        self.channel.reset()
        self.matched.reset()
        self._pending = np.zeros(0, dtype=np.complex64)
        self._history = np.zeros(SPS, dtype=np.complex64)
        self._last = np.complex64(0)
        self._coarse = 0j
        self._step = 0.0  # carrier correction, radians per 48 kHz sample
        self._phase = 0.0
        # Whether frames are being decoded, which hands the frequency to the
        # sync fits. Set by the receiver.
        self.locked = False
        # The mean power of the channel in the last block, after the channel
        # filter, at the window's full scale: what a watch compares between
        # looks to tell a channel on the air from one that is quiet.
        self.power = 0.0
        # The last block's channel at 48 kHz, cut out and filtered but not
        # yet corrected or matched: what `decode/dmr.py` reads its own way.
        self.channel_samples = np.zeros(0, dtype=np.complex64)

    @property
    def carrier_offset_hz(self) -> float:
        return self._step * CHANNEL_RATE_HZ / (2 * np.pi)

    def nudge(self, offset: float, gain: float = 0.25) -> None:
        """Steer by a frame's sync offset, in symbol units.

        One unit of offset is 45 degrees per symbol - 600 Hz of carrier error
        - and the sync fit measures it to a few hundredths. That makes the
        decoded frames the frequency reference once there are any, which the
        average phase step cannot be: it reads the data as well as the error,
        and a run of one symbol is a tone it will happily lock to.
        """
        self._step += gain * offset * (np.pi / 4.0) / SPS

    def process(self, iq: np.ndarray) -> np.ndarray:
        iq = np.concatenate((self._pending, np.asarray(iq, dtype=np.complex64)))
        usable = iq.size - iq.size % self.factor
        self._pending = iq[usable:]
        if usable == 0:
            self.channel_samples = np.zeros(0, dtype=np.complex64)
            return np.zeros(0, dtype=np.float32)
        x = self.channel.process(self.shifter.process(iq[:usable]))
        self.channel_samples = x
        if x.size:
            self.power = float(np.mean(x.real * x.real + x.imag * x.imag))
        if not self.locked:
            # Acquisition: the average phase step between samples. Biased by
            # whatever the data does, but close enough to find a sync word,
            # and from then on the frames steer.
            steps = x * np.conj(np.concatenate(([self._last], x[:-1])))
            weight = min(1.0, x.size / (CHANNEL_RATE_HZ * AFC_SECONDS))
            self._coarse = (1 - weight) * self._coarse + weight * complex(np.mean(steps))
            self._step = float(np.angle(self._coarse)) if self._coarse else 0.0
        self._last = x[-1]
        angle = self._phase + self._step * np.arange(1, x.size + 1)
        self._phase = float(angle[-1] % (2 * np.pi))
        x = x * np.exp(-1j * angle).astype(np.complex64)
        y = self.matched.process(x)
        joined = np.concatenate((self._history, y))
        self._history = joined[-SPS:]
        phase = np.angle(joined[SPS:] * np.conj(joined[:-SPS]))
        return (phase * (4.0 / np.pi)).astype(np.float32)


class P25Receiver:
    """Window IQ in, control messages and the system's state out.

    `offset_hz` is where the control channel sits relative to the centre of
    the window - the engine parks the tuner a little way off it, as the
    monitor does, so the channel is not in the RTL2832U's DC notch.
    """

    def __init__(self, sample_rate: float, offset_hz: float = 0.0) -> None:
        self.sample_rate = float(sample_rate)
        self.offset_hz = float(offset_hz)
        self.stream = _SymbolStream(sample_rate, offset_hz)
        self.decoder = P25Decoder()
        self._template = sync_template(SYNC_LEVELS)
        self.reset()

    def reset(self) -> None:
        self.stream.reset()
        self.decoder.reset()
        self._soft = np.zeros(0, dtype=np.float32)
        self._base = 0  # absolute index of _soft[0], in 48 kHz samples
        self._hunt = 0  # absolute index the sync hunt resumes from
        self._samples = 0  # window samples consumed
        self.frames = 0
        self.bad = 0
        self.nid_errors = 0
        self.last_frame: float | None = None
        self.duids: dict[int, int] = {}

    @property
    def seconds(self) -> float:
        return self._samples / self.sample_rate

    def retune(self, offset_hz: float | None = None) -> None:
        """Start reading another control channel of the same system.

        The symbol stream and the sync hunt start again, because nothing in
        them belongs to the new carrier - the frequency tracker in particular
        was following the old transmitter's error. The clock and the decoder
        carry on: a secondary control channel is the same system saying the
        same things, so the calls and talkgroups heard so far are still true,
        and a clock that went back to zero would make every one of them
        minutes old or not yet started.
        """
        if offset_hz is not None:
            self.offset_hz = float(offset_hz)
            self.stream.shifter.offset_hz = -self.offset_hz
        self.stream.reset()
        self._restart_hunt()

    def _restart_hunt(self) -> None:
        self._base += self._soft.size
        self._hunt = self._base
        self._soft = np.zeros(0, dtype=np.float32)

    def idle(self, samples: int) -> None:
        """Let the clock run over samples that were not this channel's.

        While the radio is away on a voice channel, or a block from before a
        retune is being thrown away, time still passes: the calls on the
        list grow older, and the hunt's patience must be measured against
        it. Nothing is decoded.
        """
        self._samples += int(samples)

    def resume(self, offset_hz: float | None = None) -> None:
        """Come back to the same control channel after time away on a call.

        `retune` without forgetting the carrier: the transmitter and the
        dongle are the ones they were a few seconds ago, so the frequency
        error the frames had steered the tracker to is still right, and
        starting from it rather than from the slow average is a control
        channel read again within a frame or two of returning.
        """
        stream = self.stream
        step, coarse = stream._step, stream._coarse
        if offset_hz is not None:
            self.offset_hz = float(offset_hz)
            stream.shifter.offset_hz = -self.offset_hz
        stream.reset()
        stream._step, stream._coarse = step, coarse
        self._restart_hunt()

    def process(self, iq: np.ndarray) -> list[Tsbk]:
        """Feed one block; returns the control messages it completed."""
        self._samples += len(iq)
        if (
            self.last_frame is not None
            and self.seconds - self.last_frame > LOCK_TIMEOUT_S
        ):
            self.stream.locked = False
        soft = self.stream.process(iq)
        self._soft = np.concatenate((self._soft, soft))
        found: list[Tsbk] = []
        frame_samples = TSDU_MAX_DIBITS * SPS + 2 * SPS
        while True:
            start = self._hunt - self._base
            end = self._soft.size - self._template.size + 1
            if end - start <= 0:
                break
            hit = self._find_sync(start, end)
            if hit is None:
                self._hunt = self._base + max(start, end)
                break
            if hit + frame_samples + int(_TIMING_OFFSETS[-1]) + 1 > self._soft.size:
                # The frame has not all arrived; come back to it next block.
                self._hunt = self._base + hit
                break
            consumed = self._read_frame(hit, found)
            self._hunt = self._base + hit + consumed
        # Keep only what a frame starting at the hunt position could need.
        keep_from = max(0, self._hunt - self._base - SPS * 8)
        if keep_from:
            self._soft = self._soft[keep_from:]
            self._base += keep_from
        return found

    def _find_sync(self, start: int, end: int) -> int | None:
        span = self._soft[max(0, start) : end + self._template.size - 1]
        if span.size < self._template.size:
            return None
        score = sync_scores(span, self._template)
        above = np.flatnonzero(score > SYNC_THRESHOLD)
        if above.size == 0:
            return None
        first = int(above[0])
        # The peak is within a couple of symbols of the first crossing. If the
        # block ends before them the frame cannot be read yet either, and the
        # hunt resumes from here with the rest of it.
        best = first + int(np.argmax(score[first : first + 2 * SPS]))
        return max(0, start) + best

    def _symbols(self, at: float, count: int) -> np.ndarray:
        return symbols_at(self._soft, at, count)

    def _anchor(self, hit: int) -> tuple[float, float, float]:
        """Refine a hunt hit on the sync: (position, scale, offset)."""
        return fit_sync(self._soft, hit, SYNC_LEVELS)

    def _header(
        self, hit: int, dibits: int
    ) -> tuple[np.ndarray, float, int, int, int] | None:
        """Anchor the frame at `hit` and read its NID.

        `dibits` is how much of the frame to take, status dibits included.
        Returns that much of it with the status dibits taken out, the sync's
        fitted offset, and the NID's NAC, DUID and bit errors - or None where
        the anchor or the NID does not hold up.
        """
        at, scale, offset = self._anchor(hit)
        if scale <= 0.3:
            return None
        values = (self._symbols(at, dibits) - offset) / scale
        data = strip_status(values)
        hard = hard_dibits(data)
        nid = 0
        for dibit in hard[SYNC_SYMBOLS : SYNC_SYMBOLS + NID_DIBITS]:
            nid = (nid << 2) | int(dibit)
        decoded = nid_decode(nid)
        if decoded is None:
            return None
        nac, duid, errors = decoded
        return data, offset, nac, duid, errors

    def _read_frame(self, hit: int, found: list[Tsbk]) -> int:
        """Decode the frame at `hit`; returns how many samples it used."""
        header = self._header(hit, TSDU_MAX_DIBITS)
        if header is None:
            return SPS
        data, offset, nac, duid, errors = header
        if self.decoder.nac is not None and nac != self.decoder.nac:
            # Another system on the same channel, or a sync found inside the
            # data of this one that happens to decode. Either way, not ours.
            return SPS
        self.frames += 1
        self.nid_errors += errors
        self.stream.locked = True
        self.stream.nudge(offset)
        self.duids[duid] = self.duids.get(duid, 0) + 1
        self.last_frame = self.seconds
        if duid != DUID_TSDU:
            return (SYNC_SYMBOLS + NID_DIBITS) * SPS
        first = SYNC_SYMBOLS + NID_DIBITS
        blocks = data[first : first + MAX_TSBKS * TSBK_DIBITS].reshape(
            MAX_TSBKS, TSBK_DIBITS
        )
        decoded_blocks = viterbi(blocks)
        used = 0
        for block in decoded_blocks:
            used += 1
            raw = bytes(block)
            if not tsbk_ok(raw):
                self.bad += 1
                break
            tsbk = Tsbk.from_bytes(raw, self.seconds, nac)
            self.decoder.feed(tsbk)
            found.append(tsbk)
            if tsbk.last:
                break
        data_dibits = first + used * TSBK_DIBITS
        return (data_dibits + data_dibits // (STATUS_PERIOD - 1)) * SPS

    def snapshot(self) -> P25State:
        return self.decoder.snapshot(self.seconds, self.frames, self.bad, self.last_frame)

    def headers(self, iq: np.ndarray) -> P25Sniff:
        """Every frame header in one short block, and nothing past them.

        For a look at a channel rather than a session on it. A sweep holds
        each step for 50 ms, and a frame of three control messages is 75 ms,
        so waiting for whole frames - which `process` has to - would read
        nothing at all. The sync and the NID are 57 symbols, 12 ms, and the
        NID's data unit ID is the whole question: control messages or voice.
        Starts from nothing every time, as a new receiver would, because the
        last block it was handed was another channel.
        """
        self.reset()
        return self.headers_from(self.stream.process(iq))

    def headers_from(self, soft: np.ndarray) -> P25Sniff:
        """`headers` on a block already put through the symbol stream.

        For a look that reads more than P25 out of the same phase steps:
        DMR is the same four-level FSK at the same symbol rate, so
        `decode/dmr.py` reads its bursts from these very samples.
        """
        self._soft = soft
        reach = HEADER_DIBITS * SPS + int(_TIMING_OFFSETS[-1]) + 1
        counts = {"control": 0, "voice": 0, "other": 0}
        nac: int | None = None
        start = 0
        while True:
            end = soft.size - self._template.size + 1
            if end <= start:
                break
            hit = self._find_sync(start, end)
            if hit is None or hit + reach > soft.size:
                break
            header = self._header(hit, HEADER_DIBITS)
            if header is None:
                start = hit + SPS
                continue
            _data, _offset, frame_nac, duid, _errors = header
            if duid == DUID_TSDU:
                counts["control"] += 1
            elif duid in VOICE_DUIDS:
                counts["voice"] += 1
            else:
                counts["other"] += 1
            if nac is None:
                nac = frame_nac
            start = hit + (SYNC_SYMBOLS + NID_DIBITS) * SPS
        self._soft = np.zeros(0, dtype=np.float32)
        return P25Sniff(nac=nac, **counts)


# --------------------------------------------------------------------------
# Recognising a channel
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class P25Sniff:
    """What one short look at a channel found: frame headers, by kind.

    A header is a frame sync with a NID behind it that decodes to within
    `MAX_NID_ERRORS` of a codeword - about a one in 250,000 chance for
    anything that is not P25 - so one is enough to say what a channel is.
    """

    control: int = 0
    voice: int = 0
    other: int = 0
    nac: int | None = None

    @property
    def frames(self) -> int:
        return self.control + self.voice + self.other

    @property
    def control_channel(self) -> bool:
        """Whether this is the channel a trunked system announces its calls on."""
        return self.control > 0


class Sniffer:
    """`P25Receiver.headers` for a channel anywhere in a window of any rate.

    One receiver per window rate, kept: building one designs its channel
    filter, and a sweep asks about every narrow channel it finds.
    """

    def __init__(self) -> None:
        self._receivers: dict[float, P25Receiver] = {}

    def sniff(self, iq: np.ndarray, sample_rate: float, offset_hz: float) -> P25Sniff:
        """What the channel `offset_hz` from the window's centre is carrying."""
        rate = float(sample_rate)
        if rate % CHANNEL_RATE_HZ or rate < CHANNEL_RATE_HZ:
            return P25Sniff()
        receiver = self._receivers.get(rate)
        if receiver is None:
            receiver = self._receivers[rate] = P25Receiver(rate, offset_hz)
        receiver.offset_hz = float(offset_hz)
        receiver.stream.shifter.offset_hz = -float(offset_hz)
        return receiver.headers(iq)


# How much of the channel one look reads, and how long between looks, while
# the channel being listened to has not shown itself to be a control channel.
# The look is the trunked bands' sweep look (`dwell_ms: 100`), which holds a
# whole header of the 800 MHz system's 75 ms frame where 50 ms often did not.
WATCH_LOOK_S = 0.1
WATCH_EVERY_S = 2.0
# How long a recognised channel may go without a frame before it is treated
# as one that is not a control channel, and looked at again from the start.
# Long, because the first seconds after recognition are read through block
# reads' gaps until the stream the engine asks for arrives.
WATCH_LOST_S = 10.0
# How often what the channel has said is published. A snapshot sorts every
# call and talkgroup, and the display asks for one 45 times a second.
WATCH_PUBLISH_S = 0.2


class ControlWatch:
    """Whether the channel being listened to is a control channel, and whose.

    The listening screen's half of recognising one; `Sniffer` is the
    sweep's. Somebody who tunes to a control channel by hand hears a harsh
    buzz and has no way to know it is the busiest channel of a radio system
    the app can read, so this looks for itself. It costs little until it
    finds one: a 100 ms look every two seconds, reading frame headers only,
    as the sweep does - about 6.5 ms of a look at 2.4 MS/s, so a fraction
    of a percent of a core. Once a look reads control messages it reads the
    channel whole, with the session's own receiver, so the screen can name
    the system and say how well it reads. That costs what a trunked session
    costs at the same window rate, and only on a control channel.

    The channel is the one at the centre of the window it is fed, because
    the listening path has already shifted the tuned frequency there. Pure
    logic on the sample clock, like `ControlHunt`: fed blocks, asked what it
    knows. Needs the gapless stream to read whole messages, which is the
    engine's to grant once `recognised` is true - the pager decoder earns
    the stream the same way.
    """

    def __init__(self, sample_rate: float) -> None:
        self.sample_rate = float(sample_rate)
        self._sniffer = Sniffer()
        self.looks = 0
        self.reset()

    def reset(self) -> None:
        """Forget the channel: the radio has moved, and this is a new one."""
        self.receiver: P25Receiver | None = None
        self._look: list[np.ndarray] = []
        self._looked = 0
        # Samples still to pass over before the next look.
        self._wait = 0
        self._unpublished = 0
        self._state: P25State | None = None

    @property
    def recognised(self) -> bool:
        """Whether a look has read this channel's frames as control messages."""
        return self.receiver is not None

    def feed(self, iq: np.ndarray) -> None:
        """One block of the window, centred on the channel being listened to."""
        if self.receiver is not None:
            self._read(iq)
            return
        if self._wait > 0:
            self._wait -= len(iq)
            return
        self._look.append(iq)
        self._looked += len(iq)
        if self._looked < WATCH_LOOK_S * self.sample_rate:
            return
        block = np.concatenate(self._look)
        self._look, self._looked = [], 0
        self.looks += 1
        found = self._sniffer.sniff(block, self.sample_rate, 0.0)
        if found.control_channel:
            self.receiver = P25Receiver(self.sample_rate, 0.0)
            self._state = P25State(nac=found.nac)
        else:
            self._wait = int(WATCH_EVERY_S * self.sample_rate)

    def _read(self, iq: np.ndarray) -> None:
        receiver = self.receiver
        assert receiver is not None
        receiver.process(iq)
        self._unpublished += len(iq)
        if self._unpublished >= WATCH_PUBLISH_S * self.sample_rate:
            self._unpublished = 0
            self._state = receiver.snapshot()
        heard = receiver.last_frame if receiver.last_frame is not None else 0.0
        if receiver.seconds - heard > WATCH_LOST_S:
            self.reset()
            self._wait = int(WATCH_EVERY_S * self.sample_rate)

    def snapshot(self) -> P25State | None:
        """What the channel has said about its system, or None if it is not one."""
        return self._state if self.receiver is not None else None


class ControlHunt:
    """Which control channel to read, and when to give up on it for another.

    A system names its own alternatives - the secondary control channels it
    broadcasts, and the primary when the one being read is a secondary - and
    moves between them, on a schedule or because a transmitter failed. A
    session that stayed on the frequency it was opened on would go quiet the
    day the system moved, with nothing on the screen to say why.

    Pure logic against the receiver's clock, which is the sample count: it
    is right even when the DSP thread is late, and the timing can be tested
    without waiting for it. Only alternatives the system itself has named are
    tried, so with none heard it stays where it was put, and the screen
    reports the channel lost rather than wandering off to guess.
    """

    def __init__(self, requested_hz: int) -> None:
        self.requested_hz = int(requested_hz)
        self.current_hz = int(requested_hz)
        self.candidates: list[int] = [int(requested_hz)]
        # When the radio arrived on `current_hz`, on the receiver's clock.
        self.arrived = 0.0
        self.hops = 0
        # When it last came back from a voice channel, until it moves on.
        self.back: float | None = None

    def returned(self, now: float) -> None:
        """The radio is back from a voice channel: count from here, as an arrival.

        Nothing could be heard while it was away, and that silence is not the
        control channel going quiet. Measured from the return, with the
        patience an arrival gets, because the receiver has to find the frame
        sync again before it can hear anything at all.
        """
        self.arrived = float(now)
        self.back = float(now)

    def regaining(self, now: float, last_frame: float | None) -> bool:
        """Whether the radio is back from a call and not hearing the channel yet.

        Within the patience `step` gives the return, so a screen can say so
        rather than call the channel lost: until the receiver finds the frame
        sync again the receiver is not locked, and in the moment after every
        call a page reading only that said the control channel had gone.
        """
        if self.back is None:
            return False
        heard = last_frame is not None and last_frame >= self.back
        return not heard and now - self.back <= ACQUIRE_S

    def learn(self, state: P25State) -> None:
        """Add whatever control channels the system has named since last time."""
        for hz in (state.control_hz, *state.secondary_hz):
            if hz and int(hz) not in self.candidates:
                self.candidates.append(int(hz))

    def step(self, now: float, last_frame: float | None) -> int | None:
        """The frequency to move to now, or None to stay.

        `last_frame` is when the receiver last decoded anything; a frame from
        before the radio arrived here belongs to the channel it left.
        """
        heard = last_frame is not None and last_frame >= self.arrived
        quiet = now - (last_frame if heard else self.arrived)
        patience = LOST_S if heard else ACQUIRE_S
        if quiet <= patience or len(self.candidates) < 2:
            return None
        position = (
            self.candidates.index(self.current_hz)
            if self.current_hz in self.candidates
            else -1
        )
        self.current_hz = self.candidates[(position + 1) % len(self.candidates)]
        self.arrived = now
        self.back = None
        self.hops += 1
        return self.current_hz


__all__ = [
    "ACQUIRE_S",
    "CALL_HOLD_S",
    "LOST_S",
    "WATCH_EVERY_S",
    "WATCH_LOOK_S",
    "WATCH_LOST_S",
    "Call",
    "Channel",
    "ChannelPlan",
    "ControlHunt",
    "ControlWatch",
    "P25Decoder",
    "P25Receiver",
    "P25Sniff",
    "P25State",
    "Patch",
    "Site",
    "Sniffer",
    "Talkgroup",
    "Tsbk",
    "crc16",
    "message_name",
    "nid_decode",
    "nid_encode",
    "trellis_encode",
    "tsbk_bytes",
    "tsbk_ok",
    "viterbi",
]
