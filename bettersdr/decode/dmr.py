"""DMR: recognising a digital two-way channel from its bursts.

DMR (ETSI TS 102 361) is what most of the digital two-way radio here is:
four-level FSK at 4800 symbols/s, two time slots on one 12.5 kHz carrier,
each slot a 30 ms burst in turn. This module reads enough of a burst to say
what a channel is - never the voice, which dsd-neo plays
(`decode/dsdneo.py`). It is the DMR half of the look Amendment 25 gave P25:
a channel's own frames, read off the air, outrank where it sits and what
shape it has.

The chain, from the top:

    window IQ -> P25's channel cut (`p25._SymbolStream`): one channel at
    48 kHz -> the look's carrier error taken out -> a narrower 5 kHz filter
    -> FM discriminator -> root-raised-cosine matched filter on the
    frequency (`SymbolReader`) -> four sync-word pairs hunted at once, each
    candidate judged by how well its sync fits -> the slot type: Golay(20,8)
    -> on a control block, BPTC(196,96) and its CRC -> what the channel says
    about itself

**The channel is cut as P25's is; the symbols are not read as P25's are.**
DMR is the same symbol rate and the same dibit mapping, so the plan was to
share the whole front end. Off the air the phase step over one symbol read
every burst of a strong channel and lost most of a weak one; the
discriminator read nearly all of both. The reason is in the two standards.
P25's C4FM is shaped for a receiver that integrates the frequency over a
symbol, which is what the phase step does. DMR's root-raised-cosine is
shaped for a matched filter on the frequency itself, and integrated over a
symbol it smears into its neighbours. The channel filter, which at 2.4 MS/s
is most of a look's cost, is shared; the symbols after it are DMR's own.

**A sync is found loosely and believed strictly.** A rectangular template
correlates with a root-raised-cosine sync at about 0.88 at best, so the
hunt takes every local peak over 0.6 and the fit decides: the 24 fitted
symbols must sit within `MAX_SYNC_RMS` of their levels. In the survey's
recordings no analog, P25, NXDN or empty channel gave one sync that close,
and a strong DMR channel gave every burst it sent.

**A sync word says who is transmitting.** Base stations (repeaters), mobiles
and radios in direct mode each have their own pair, voice and data, and the
two of a pair are symbol-wise complements - so one correlator per pair finds
both, by sign. That has a consequence worth knowing: a transmitter whose
deviation is the wrong way round sends its data sync as the voice sync. Only
the slot type can tell them apart, which is why the polarity is measured on
a data burst and never assumed from a sync.

**The slot type confirms a data burst**, the way P25's NID confirms a
frame: twenty bits under Golay(20,8) around the sync, holding the colour
code and the data type. Golay(20,8) has 256 codewords in a million, and
spheres of three errors around them cover a third of the space, so a
codeword three bits away proves nothing. Only an exact or one-error
codeword is believed. A voice sync carries no slot type: on its own it makes
a channel a best guess.

**A control block names the system.** A repeater's idle slot sends idle
bursts; a Capacity Plus channel sends control blocks (CSBKs) saying which of
its channels is the rest channel; a trunked control channel sends nothing
but them. So the CSBK itself is read: 196 bits de-interleaved, a product of
Hamming codes corrected, and a CRC-CCITT masked with A5A5 checked - except
on Capacity Max, where every block is sent under Motorola's restricted
access with a keyed CRC nobody outside the system can check, and the BPTC
has to be proof enough (`read_csbk`).

Every table here is from ETSI TS 102 361-1 V2.6.1, checked against
MMDVMHost's source, and both were checked off the air against the survey's
recordings: see docs/FACTS.md, *Conventional digital voice facts*.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..dsp.filters import FirDecimator
from .p25 import (
    CHANNEL_RATE_HZ,
    RRC_BETA,
    RRC_SPAN,
    SPS,
    P25Receiver,
    P25Sniff,
    _rrc,
    _SymbolStream,
    crc16,
    fit_sync,
    hard_dibits,
    symbols_at,
    sync_energy,
    sync_scores,
    sync_template,
)

# -- the air interface -------------------------------------------------------

SYMBOL_RATE = 4800
BURST_SYMBOLS = 132
SYNC_SYMBOLS = 24
# Where the sync sits in its burst: 49 dibits of payload and 5 of slot type
# come first, and the same follow it.
SYNC_START = 54
INFO_DIBITS = 49
SLOT_TYPE_DIBITS = 5

# Table 9.2. Each pair is voice then data, and the data sync is the voice
# sync with every symbol's sign reversed.
BS_VOICE_SYNC = 0x755FD7DF75F7
BS_DATA_SYNC = 0xDFF57D75DF5D
MS_VOICE_SYNC = 0x7F7D5DD57DFD
MS_DATA_SYNC = 0xD5D7F77FD757
DIRECT_1_VOICE_SYNC = 0x5D577F7757FF
DIRECT_1_DATA_SYNC = 0xF7FDD5DDFD55
DIRECT_2_VOICE_SYNC = 0x7DFFD5F55D5F
DIRECT_2_DATA_SYNC = 0xD7557F5FF7F5

# Who sent a burst, by which pair its sync belongs to.
REPEATER = "repeater"
RADIO = "radio"
DIRECT = "direct"
_PAIRS = (
    (REPEATER, BS_VOICE_SYNC, BS_DATA_SYNC),
    (RADIO, MS_VOICE_SYNC, MS_DATA_SYNC),
    (DIRECT, DIRECT_1_VOICE_SYNC, DIRECT_1_DATA_SYNC),
    (DIRECT, DIRECT_2_VOICE_SYNC, DIRECT_2_DATA_SYNC),
)
# Which of two sources says more about a channel: a repeater is a channel
# somebody can listen to; radios heard directly are worth saying second.
_SOURCE_RANK = {None: 0, RADIO: 1, DIRECT: 2, REPEATER: 3}

# The outer symbols' deviation: +/-1944 Hz is level 3.
DEVIATION_HZ = 1944.0
# The channel as the discriminator sees it: narrower than P25's 6 kHz cut.
# Off the air, 5 kHz read a quarter more bursts of the weak VHF channels
# than 6 kHz did, lost none of a strong one, and kept them with the carrier
# 600 Hz off; 4 kHz began to lose them again.
NARROW_CUTOFF_HZ = 5_000
# The hunt's threshold, as a normalised correlation against the sync. Low,
# because the template is rectangular and the sync is not; the fit decides.
SYNC_THRESHOLD = 0.6
# How far the 24 fitted sync symbols may sit from their levels, as an RMS in
# symbol units (the levels are 2 apart). Clean bursts off the air fit to
# 0.1-0.4, and nothing that was not DMR came under 1.0 in the survey.
MAX_SYNC_RMS = 0.8
# The most errors a slot type may carry and still confirm a burst. See the
# module docstring for why it is one and not three.
MAX_SLOT_TYPE_ERRORS = 1

# Data types (Table 6.12), the low four bits of the slot type.
DT_PI_HEADER = 0x0
DT_VOICE_LC_HEADER = 0x1
DT_TERMINATOR_WITH_LC = 0x2
DT_CSBK = 0x3
DT_MBC_HEADER = 0x4
DT_MBC_CONTINUATION = 0x5
DT_DATA_HEADER = 0x6
DT_RATE_12_DATA = 0x7
DT_RATE_34_DATA = 0x8
DT_IDLE = 0x9
DT_RATE_1_DATA = 0xA

# The CRC mask a control block's CRC is sent under (Table B.21).
CSBK_CRC_MASK = 0xA5A5

# Feature set IDs: whose control block it is. Zero is the standard's own.
FID_STANDARD = 0x00
FID_CONNECT_PLUS = 0x06
FID_MOTOROLA = 0x10
# The control blocks that name a system. Each was read off the air here and
# matched to what dsd-neo said of the same recording.
# - Capacity Plus: Motorola's channel status, which the rest channel sends
#   on its idle slot and which names the rest channel by number.
CAP_PLUS_STATUS = 0x3E
# - A Tier III control channel - Capacity Max is one - announces itself with
#   C_ALOHA and broadcasts with C_BCAST, on both slots, continuously.
TIER3_ALOHA = 0x19
TIER3_BCAST = 0x28

# What a channel is part of, as its control blocks say.
CAPACITY_PLUS = "capacity-plus"
TIER_III = "tier-3"
CONNECT_PLUS = "connect-plus"
# The systems whose channel here is the one that hands out calls: data, all
# of it, and a call is put on some other channel, which is never followed.
CONTROL_SYSTEMS = frozenset({TIER_III, CONNECT_PLUS})

# Dibit to symbol level, as for P25: +3 is 01, +1 is 00, -1 is 10, -3 is 11.
_LEVEL = np.array([1.0, 3.0, -1.0, -3.0])


def _levels(word: int) -> np.ndarray:
    dibits = [(word >> (46 - 2 * i)) & 3 for i in range(SYNC_SYMBOLS)]
    return _LEVEL[dibits]


_VOICE_LEVELS = tuple(_levels(voice) for _, voice, _ in _PAIRS)
_TEMPLATES = tuple(sync_template(levels) for levels in _VOICE_LEVELS)


class SymbolReader:
    """One look's channel, 48 kHz, to DMR symbols at +/-1 and +/-3.

    Fed what `p25._SymbolStream` has already cut out (`channel_samples`), so
    a look reading both systems pays for the channel filter once. Then, for
    the look as a whole:

    - the carrier's error is measured, as the mean phase turned between
      two samples, and taken out. A sweep's idea of where a channel is
      centred can be kilohertz out: the one conventional repeater the
      survey found sat 3 kHz below it, and without this not one of its 500
      bursts was read, because the narrow filter cut half of it away;
    - the narrow filter, then the phase turned between two samples, which
      is the frequency;
    - the root-raised-cosine on that, the other half of the transmitter's,
      so at a symbol's centre the value is the symbol for a transmitter on
      its nominal deviation.

    A look, not a stream: each call starts afresh, because the carrier's
    error is measured over the look it corrects.
    """

    def __init__(self) -> None:
        self.narrow = FirDecimator.lowpass(1, NARROW_CUTOFF_HZ, CHANNEL_RATE_HZ)
        self.matched = FirDecimator(
            _rrc(RRC_BETA, SPS, RRC_SPAN), 1, CHANNEL_RATE_HZ, np.float32
        )
        self._scale = 3.0 / (2.0 * np.pi * DEVIATION_HZ / CHANNEL_RATE_HZ)
        self.carrier_hz = 0.0

    def read(self, channel: np.ndarray) -> np.ndarray:
        x = np.asarray(channel, dtype=np.complex64)
        if x.size < 2:
            return np.zeros(0, dtype=np.float32)
        turn = float(np.angle(np.vdot(x[:-1], x[1:])))
        self.carrier_hz = turn * CHANNEL_RATE_HZ / (2.0 * np.pi)
        x = x * np.exp(-1j * turn * np.arange(x.size)).astype(np.complex64)
        self.narrow.reset()
        self.matched.reset()
        x = self.narrow.process(x)
        before = np.concatenate((x[:1], x[:-1]))
        frequency = np.angle(x * np.conj(before)).astype(np.float32)
        return (self.matched.process(frequency) * self._scale).astype(np.float32)

# --------------------------------------------------------------------------
# Coding
# --------------------------------------------------------------------------

# Golay(20,8), B.3.1: the (23,12,7) Golay code from g(x) = x^11 + x^10 + x^6
# + x^5 + x^4 + x^2 + 1, extended by a parity bit and shortened. The eight
# information bits come first - colour code, then data type - then eleven
# check bits, then the parity bit over the nineteen before it.
GOLAY_POLYNOMIAL = 0xC75


def golay_encode(info: int) -> int:
    """The 20-bit Golay(20,8) codeword for eight information bits."""
    info &= 0xFF
    remainder = info << 11
    for bit in range(18, 10, -1):
        if remainder >> bit & 1:
            remainder ^= GOLAY_POLYNOMIAL << (bit - 11)
    word = (info << 11) | remainder
    return (word << 1) | (bin(word).count("1") & 1)


_GOLAY_BOOK = np.array([golay_encode(info) for info in range(256)], dtype=np.uint32)


def golay_decode(word: int) -> tuple[int, int]:
    """(information, bit errors) for a received 20-bit word, by nearest codeword."""
    distance = np.bitwise_count(_GOLAY_BOOK ^ np.uint32(word & 0xFFFFF))
    best = int(np.argmin(distance))
    return best, int(distance[best])


# BPTC(196,96), B.1.1: 196 bits sent in the order index x 181 modulo 196,
# then a 13 x 15 matrix after one unused bit. The first nine rows are
# Hamming(15,11,3) codewords, every column a Hamming(13,9,3) one, and the
# 96 data bits are the information part of the first nine rows less the
# three reserved bits that open the first.
_BPTC_ORDER = (np.arange(196) * 181) % 196

# The parity halves of Tables B.15 and B.14: row k is the four check bits
# that information bit k contributes.
_H15_PARITY = np.array(
    [
        [1, 0, 0, 1], [1, 1, 0, 1], [1, 1, 1, 1], [1, 1, 1, 0],
        [0, 1, 1, 1], [1, 0, 1, 0], [0, 1, 0, 1], [1, 0, 1, 1],
        [1, 1, 0, 0], [0, 1, 1, 0], [0, 0, 1, 1],
    ],
    dtype=np.uint8,
)  # fmt: skip
_H13_PARITY = np.array(
    [
        [1, 1, 1, 1], [1, 1, 1, 0], [0, 1, 1, 1], [1, 0, 1, 0],
        [0, 1, 0, 1], [1, 0, 1, 1], [1, 1, 0, 0], [0, 1, 1, 0],
        [0, 0, 1, 1],
    ],
    dtype=np.uint8,
)  # fmt: skip


def _check_matrix(parity: np.ndarray) -> np.ndarray:
    """The parity-check matrix of a systematic code from its parity rows."""
    checks = parity.shape[1]
    return np.concatenate((parity.T, np.eye(checks, dtype=np.uint8)), axis=1)


_H15 = _check_matrix(_H15_PARITY)
_H13 = _check_matrix(_H13_PARITY)


def _syndrome_positions(check: np.ndarray) -> dict[int, int]:
    """Which single bit a non-zero syndrome points at, for a Hamming code."""
    weights = 1 << np.arange(check.shape[0])
    return {int(weights @ column): index for index, column in enumerate(check.T)}


_H15_ERROR = _syndrome_positions(_H15)
_H13_ERROR = _syndrome_positions(_H13)
_WEIGHTS4 = 1 << np.arange(4)


def _syndromes(lines: np.ndarray, check: np.ndarray) -> np.ndarray:
    return ((lines @ check.T) % 2) @ _WEIGHTS4


def _correct(lines: np.ndarray, check: np.ndarray, errors: dict[int, int]) -> int:
    """Correct one bit in each line of a Hamming code, in place. How many moved."""
    moved = 0
    for line, syndrome in enumerate(_syndromes(lines, check)):
        position = errors.get(int(syndrome))
        if position is not None:
            lines[line, position] ^= 1
            moved += 1
    return moved


@dataclass(frozen=True)
class BptcBlock:
    """What BPTC(196,96) carried: twelve bytes, and how sure the code is of them.

    `clean` is every row and every column a codeword once corrected - a
    product code a hundred check bits deep, so noise does not come out
    clean. `reserved` is the three bits that open the first row, which the
    standard leaves at zero and Motorola's restricted access sets.
    """

    data: bytes
    reserved: int
    corrected: int
    clean: bool


def bptc_decode(bits: np.ndarray) -> BptcBlock:
    """196 received bits, in the order sent, to the 12 bytes they carry."""
    matrix = np.asarray(bits, dtype=np.uint8)[_BPTC_ORDER][1:].reshape(13, 15).copy()
    corrected = 0
    for _ in range(5):
        columns = matrix.T.copy()
        moved = _correct(columns, _H13, _H13_ERROR)
        matrix = columns.T.copy()
        moved += _correct(matrix[:9], _H15, _H15_ERROR)
        corrected += moved
        if not moved:
            break
    clean = not (
        _syndromes(matrix.T, _H13).any() or _syndromes(matrix[:9], _H15).any()
    )
    data = np.concatenate((matrix[0, 3:11], matrix[1:9, :11].ravel()))
    reserved = int(matrix[0, 0]) << 2 | int(matrix[0, 1]) << 1 | int(matrix[0, 2])
    return BptcBlock(bytes(np.packbits(data)), reserved, corrected, clean)


@dataclass(frozen=True)
class Csbk:
    """One control block that was believed: its CRC held, or it is restricted.

    `restricted` is a block sent under Motorola's restricted access, whose
    CRC is keyed and so cannot be checked by anybody outside the system. It
    is believed on the strength of the BPTC alone, which is a clean codeword
    a hundred check bits deep; every Capacity Max block the survey heard
    was one.
    """

    opcode: int
    fid: int
    last: bool
    body: bytes
    restricted: bool = False

    @property
    def system(self) -> str | None:
        """The kind of system this block alone proves the channel belongs to."""
        if self.fid == FID_MOTOROLA and self.opcode == CAP_PLUS_STATUS:
            return CAPACITY_PLUS
        if self.opcode == TIER3_ALOHA and self.fid in (FID_STANDARD, FID_MOTOROLA):
            return TIER_III
        if self.opcode == TIER3_BCAST and self.fid == FID_STANDARD:
            return TIER_III
        if self.fid == FID_CONNECT_PLUS:
            return CONNECT_PLUS
        return None


# The most bits the BPTC may have corrected in a restricted block, whose CRC
# cannot confirm the correction.
MAX_RESTRICTED_CORRECTIONS = 3


def read_csbk(block: BptcBlock | bytes) -> Csbk | None:
    """A control block out of what the BPTC carried, or None if it is not one.

    Given bare bytes, as a test may, only the CRC can make it one.
    """
    if isinstance(block, BptcBlock):
        data, reserved = block.data, block.reserved
        trusted = block.clean and block.corrected <= MAX_RESTRICTED_CORRECTIONS
    else:
        data, reserved, trusted = bytes(block), 0, False
    if len(data) != 12:
        return None
    sent = int.from_bytes(data[10:12], "big") ^ CSBK_CRC_MASK
    restricted = False
    if crc16(data[:10]) != sent:
        if not (reserved and trusted):
            return None
        restricted = True
    return Csbk(
        opcode=data[0] & 0x3F,
        fid=data[1],
        last=bool(data[0] & 0x80),
        body=bytes(data[2:10]),
        restricted=restricted,
    )


def _bits(dibits: np.ndarray) -> np.ndarray:
    """Dibits to bits, first bit of each dibit first."""
    return np.stack((dibits >> 1, dibits & 1), axis=-1).reshape(-1).astype(np.uint8)


def _number(bits: np.ndarray) -> int:
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return value


# --------------------------------------------------------------------------
# Reading bursts
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Burst:
    """One burst a look found: whose sync, and what its slot type said.

    A confirmed burst is a data burst whose slot type decoded, and
    `inverted` is whether its transmitter's deviation is the wrong way
    round. An unconfirmed one is a sync alone: `voice` and `inverted` are
    the reading under which it is a voice sync, which is the only reading
    that needs no slot type.
    """

    source: str
    voice: bool
    inverted: bool
    confirmed: bool
    colour_code: int | None = None
    data_type: int | None = None
    csbk: Csbk | None = None
    position: float = 0.0


# The systems a control block can name, in the order their counts are kept.
SYSTEMS = (CAPACITY_PLUS, TIER_III, CONNECT_PLUS)
_NO_COLOURS = (0,) * 16
_NO_SYSTEMS = (0,) * len(SYSTEMS)


def _most(counts: tuple[int, ...]) -> int | None:
    """The index counted most often, or None if nothing was."""
    if not any(counts):
        return None
    return max(range(len(counts)), key=counts.__getitem__)


def _sum(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[int, ...]:
    return tuple(x + y for x, y in zip(a, b, strict=True))


@dataclass(frozen=True)
class DmrSniff:
    """What one or more looks at a channel found of DMR.

    `data` counts bursts whose slot type decoded to within
    `MAX_SLOT_TYPE_ERRORS` of a codeword, `voice` the voice syncs, which
    carry no slot type, and `csbks` the control blocks believed.

    The colour code and the system are counted, not overwritten, and the
    reading reports whichever was heard most: two repeaters a town apart can
    share a frequency, which is what a colour code is for, and the survey
    heard one beaconing between the transmissions of the other.
    """

    data: int = 0
    voice: int = 0
    csbks: int = 0
    colour_codes: tuple[int, ...] = _NO_COLOURS
    source: str | None = None
    inverted: bool = False
    systems: tuple[int, ...] = _NO_SYSTEMS

    @property
    def frames(self) -> int:
        return self.data + self.voice

    @property
    def certain(self) -> bool:
        """Whether something the air sent confirmed it, rather than a sync alone."""
        return self.data > 0 or self.csbks > 0

    @property
    def colour_code(self) -> int | None:
        return _most(self.colour_codes)

    @property
    def system(self) -> str | None:
        """What the channel's control blocks say it is part of, if any have."""
        most = _most(self.systems)
        return None if most is None else SYSTEMS[most]

    @property
    def repeater(self) -> bool:
        return self.source == REPEATER

    @property
    def control_channel(self) -> bool:
        """Whether this is a trunked DMR system's control channel: data, and no voice."""
        return self.system in CONTROL_SYSTEMS

    @property
    def playable(self) -> bool:
        """Whether the listening screen should play it: a channel that carries voice."""
        return self.certain and not self.control_channel

    @property
    def telling(self) -> tuple[bool, bool, int]:
        """How much a reading says, for keeping the better of two."""
        return (self.system is not None, self.certain, self.frames)

    def merged(self, later: DmrSniff) -> DmrSniff:
        """This reading and a later one of the same channel, as one."""
        certain = later if later.certain else self
        return DmrSniff(
            data=self.data + later.data,
            voice=self.voice + later.voice,
            csbks=self.csbks + later.csbks,
            colour_codes=_sum(self.colour_codes, later.colour_codes),
            source=max(
                (self.source, later.source), key=lambda source: _SOURCE_RANK[source]
            ),
            inverted=certain.inverted,
            systems=_sum(self.systems, later.systems),
        )


def bursts(soft: np.ndarray, threshold: float = SYNC_THRESHOLD) -> list[Burst]:
    """Every DMR burst in a block of symbols, read as far as its slot type.

    `soft` is what `SymbolReader` makes of a channel: 48 kHz, a symbol
    every ten samples, the four levels near +/-1 and +/-3. A burst whose
    sync is too near either end to read its slot type is skipped, and so is
    the payload of a control block that the block does not hold whole.
    """
    length = _TEMPLATES[0].size
    if soft.size < length + 2 * SPS:
        return []
    energy = sync_energy(soft, length)
    scores = np.stack([sync_scores(soft, template, energy) for template in _TEMPLATES])
    strength = np.abs(scores)
    best = np.max(strength, axis=0)
    found: list[Burst] = []
    reach_before = SYNC_START * SPS + SPS
    reach_after = (BURST_SYMBOLS - SYNC_START) * SPS + SPS
    first_usable = (SLOT_TYPE_DIBITS + 1) * SPS
    last_usable = soft.size - (SYNC_SYMBOLS + SLOT_TYPE_DIBITS + 1) * SPS
    taken = -length
    for hit in _peaks(best, threshold):
        if hit < first_usable or hit < taken + length:
            continue
        if hit >= last_usable:
            break
        pair = int(np.argmax(strength[:, hit]))
        sign = 1.0 if scores[pair, hit] > 0 else -1.0
        burst = _read(soft, hit, pair, sign, reach_before, reach_after)
        if burst is not None:
            found.append(burst)
            taken = hit
    return found


def _peaks(best: np.ndarray, threshold: float) -> np.ndarray:
    """Where the correlation tops a local hill above the threshold, in order.

    A hill is a sample above the threshold that no other within a symbol
    either side beats. Vectorised, because a noisy channel crosses the
    threshold thousands of times a second, and a sync wants looking at once.
    """
    above = np.flatnonzero(best > threshold)
    if above.size == 0:
        return above
    padded = np.pad(best, SPS, constant_values=-np.inf)
    windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * SPS + 1)
    tops = above[windows[above].argmax(axis=1) == SPS]
    return tops


def _read(
    soft: np.ndarray,
    hit: int,
    pair: int,
    sign: float,
    reach_before: int,
    reach_after: int,
) -> Burst | None:
    source = _PAIRS[pair][0]
    levels = sign * _VOICE_LEVELS[pair]
    at, scale, offset = fit_sync(soft, hit, levels)
    if scale <= 0.3:
        return None

    def values(first: int, count: int) -> np.ndarray:
        return (symbols_at(soft, at + first * SPS, count) - offset) / scale

    misfit = float(np.sqrt(np.mean((values(0, SYNC_SYMBOLS) - levels) ** 2)))
    if misfit > MAX_SYNC_RMS:
        return None

    # The polarity in which this sync is a data sync: as received if it
    # matched the data sync, reversed if it matched the voice sync.
    data_sign = -sign
    before = values(-SLOT_TYPE_DIBITS, SLOT_TYPE_DIBITS)
    after = values(SYNC_SYMBOLS, SLOT_TYPE_DIBITS)
    slot_type = data_sign * np.concatenate((before, after))
    info, errors = golay_decode(_number(_bits(hard_dibits(slot_type))))
    if errors > MAX_SLOT_TYPE_ERRORS:
        # No slot type: a voice sync as received, or the data sync of a
        # transmitter the wrong way round whose slot type did not survive.
        return Burst(
            source=source,
            voice=sign > 0,
            inverted=sign < 0,
            confirmed=False,
            position=at,
        )
    colour, data_type = info >> 4, info & 0xF
    csbk = None
    if (
        data_type == DT_CSBK
        and at - reach_before >= 0
        and at + reach_after < soft.size
    ):
        payload = data_sign * np.concatenate(
            (
                values(-SYNC_START, INFO_DIBITS),
                values(SYNC_SYMBOLS + SLOT_TYPE_DIBITS, INFO_DIBITS),
            )
        )
        csbk = read_csbk(bptc_decode(_bits(hard_dibits(payload))))
    return Burst(
        source=source,
        voice=False,
        inverted=sign > 0,
        confirmed=True,
        colour_code=colour,
        data_type=data_type,
        csbk=csbk,
        position=at,
    )


def summarise(found: list[Burst]) -> DmrSniff:
    """A look's bursts as one reading of the channel.

    The polarity is the confirmed bursts' where there are any. An
    unconfirmed sync is counted as voice in that polarity only: in the other
    it is a data burst whose slot type did not survive, which proves less.
    """
    confirmed = [burst for burst in found if burst.confirmed]
    inverted = (
        sum(burst.inverted for burst in confirmed) * 2 > len(confirmed)
        if confirmed
        else False
    )
    voice = [b for b in found if not b.confirmed and b.inverted == inverted]
    csbks = [burst.csbk for burst in confirmed if burst.csbk is not None]
    colours = [0] * 16
    for burst in confirmed:
        colours[burst.colour_code] += 1
    systems = [0] * len(SYSTEMS)
    for csbk in csbks:
        if csbk.system is not None:
            systems[SYSTEMS.index(csbk.system)] += 1
    source = None
    for burst in confirmed + voice:
        if _SOURCE_RANK[burst.source] > _SOURCE_RANK[source]:
            source = burst.source
    return DmrSniff(
        data=len(confirmed),
        voice=len(voice),
        csbks=len(csbks),
        colour_codes=tuple(colours),
        source=source,
        inverted=inverted,
        systems=tuple(systems),
    )


def read_bursts(soft: np.ndarray) -> DmrSniff:
    """What a block of symbols says of DMR: `bursts`, summarised."""
    return summarise(bursts(soft))


# --------------------------------------------------------------------------
# A look at a channel, and a watch over one
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Look:
    """Everything one short look at a narrow channel read, on one front end."""

    p25: P25Sniff
    dmr: DmrSniff
    power: float = 0.0


class Sniffer:
    """P25's frame headers and DMR's bursts out of one look at a channel.

    The sweep's question about every narrow channel it finds. The two share
    the channel cut out of the window, which at 2.4 MS/s is most of a look's
    cost, so asking about DMR as well costs only its own symbols and its
    sync hunt. One P25 receiver per window rate, kept, as in `p25.Sniffer`:
    building one designs its channel filter.
    """

    def __init__(self) -> None:
        self._receivers: dict[float, P25Receiver] = {}
        self._symbols = SymbolReader()

    def look(self, iq: np.ndarray, sample_rate: float, offset_hz: float) -> Look:
        rate = float(sample_rate)
        if rate % CHANNEL_RATE_HZ or rate < CHANNEL_RATE_HZ:
            return Look(P25Sniff(), DmrSniff())
        receiver = self._receivers.get(rate)
        if receiver is None:
            receiver = self._receivers[rate] = P25Receiver(rate, offset_hz)
        receiver.offset_hz = float(offset_hz)
        receiver.stream.shifter.offset_hz = -float(offset_hz)
        receiver.reset()
        p25 = receiver.headers_from(receiver.stream.process(iq))
        symbols = self._symbols.read(receiver.stream.channel_samples)
        return Look(p25, read_bursts(symbols), receiver.stream.power)


# How much of the channel one look reads, and how often, on the listening
# path. A 100 ms look holds three bursts of each slot.
WATCH_LOOK_S = 0.1
WATCH_EVERY_S = 2.0
# How a recognised channel is let go: this many seconds of looks that found
# the channel on the air and no DMR in it. A quiet channel is never let go -
# a repeater with nobody talking is off the air, and the decoder's silence
# is the honest sound of it - so only something else being transmitted
# there, an analog call on a mixed repeater, hands the channel back.
WATCH_LOST_S = 10.0
# On the air: this much above the quietest look this channel has had.
ON_AIR_DB = 6.0
# How long after a retune the first look waits. A retune does not empty the
# ring, so what arrives first can be the last channel's, and a look at a
# DMR channel just left would call an analog one DMR and swap somebody's
# conversation for silence. Longer than the ring's few blocks and the
# tuner's settling, and short beside the two seconds between looks.
WATCH_SETTLE_S = 0.25


class DmrWatch:
    """Whether the channel being listened to is DMR, and what it has said.

    The listening screen's half of recognising one; `Sniffer` is the
    sweep's. Somebody who tunes to a DMR repeater by hand hears a harsh buzz,
    so this looks for itself: a 100 ms look every two seconds, reading
    bursts only - about the cost of `p25.ControlWatch`'s look beside it, a
    fraction of a percent of a core. The looks go on once the channel is
    recognised, because what a channel says comes a burst at a time: the
    system's name is in a control block that a channel busy with a call
    does not send.

    The channel is the one at the centre of the window it is fed. Pure logic
    on the sample clock: fed blocks, asked what it knows. `recognised` is
    what earns the gapless stream and starts the decoder, and it needs a
    reading the air confirmed - a slot type or a control block - because a
    lone sync on an analog channel would otherwise swap somebody's
    conversation for silence.
    """

    def __init__(self, sample_rate: float) -> None:
        self.sample_rate = float(sample_rate)
        self._stream = _SymbolStream(self.sample_rate, 0.0)
        self._symbols = SymbolReader()
        self.looks = 0
        self.reset()

    def reset(self) -> None:
        """Forget the channel: the radio has moved, and this is a new one."""
        self._look: list[np.ndarray] = []
        self._looked = 0
        self._wait = int(WATCH_SETTLE_S * self.sample_rate)
        self._samples = 0
        self._reading: DmrSniff | None = None
        self._floor_db: float | None = None
        self._unread = 0
        self.last_frame: float | None = None

    @property
    def seconds(self) -> float:
        return self._samples / self.sample_rate

    @property
    def recognised(self) -> bool:
        return self._reading is not None and self._reading.certain

    def feed(self, iq: np.ndarray) -> None:
        """One block of the window, centred on the channel being listened to."""
        self._samples += len(iq)
        if self._wait > 0:
            self._wait -= len(iq)
            return
        self._look.append(iq)
        self._looked += len(iq)
        if self._looked < WATCH_LOOK_S * self.sample_rate:
            return
        block = np.concatenate(self._look)
        self._look, self._looked = [], 0
        self._wait = int((WATCH_EVERY_S - WATCH_LOOK_S) * self.sample_rate)
        self._examine(block)

    def _examine(self, block: np.ndarray) -> None:
        self.looks += 1
        self._stream.reset()
        self._stream.process(block)
        found = read_bursts(self._symbols.read(self._stream.channel_samples))
        power_db = 10.0 * np.log10(max(self._stream.power, 1e-20))
        floor = self._floor_db
        self._floor_db = power_db if floor is None else min(floor, power_db)
        on_air = power_db >= self._floor_db + ON_AIR_DB
        if found.frames:
            self.last_frame = self.seconds
            self._unread = 0
            self._reading = (
                found if self._reading is None else self._reading.merged(found)
            )
            return
        if self._reading is None or not on_air:
            return
        self._unread += 1
        if self._unread * WATCH_EVERY_S >= WATCH_LOST_S:
            # Something other than DMR has been on the air here for a while.
            self._reading = None
            self._unread = 0

    def snapshot(self) -> DmrSniff | None:
        """What the channel has said of itself, or None if it is not DMR."""
        return self._reading if self.recognised else None


__all__ = [
    "BS_DATA_SYNC",
    "BS_VOICE_SYNC",
    "CAPACITY_PLUS",
    "CONNECT_PLUS",
    "CONTROL_SYSTEMS",
    "DIRECT",
    "DT_CSBK",
    "DT_IDLE",
    "RADIO",
    "REPEATER",
    "TIER_III",
    "WATCH_EVERY_S",
    "WATCH_LOOK_S",
    "WATCH_LOST_S",
    "WATCH_SETTLE_S",
    "Burst",
    "Csbk",
    "DmrSniff",
    "DmrWatch",
    "Look",
    "Sniffer",
    "bptc_decode",
    "bursts",
    "golay_decode",
    "golay_encode",
    "read_bursts",
    "read_csbk",
    "summarise",
]
