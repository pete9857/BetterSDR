"""A DMR channel, for testing the reader that recognises one.

The reader was written against the survey's recordings of real DMR here -
Capacity Plus repeaters, Capacity Max and Connect Plus control channels, and
one conventional repeater - and those prove the coding chain, because a wrong
table anywhere fails the slot type or the CRC on every burst. What real air
cannot do is produce a colour code, a transmitter the wrong way round, or a
carrier error chosen in advance.

So this builds bursts from the other end, and like `tests/synth_p25.py` it
shares no arithmetic with the reader:

- the slot type is encoded with ETSI's generator matrix (Table B.11), where
  the reader divides by the generator polynomial;
- the BPTC's Hamming parity is MMDVMHost's equations written out bit by bit,
  where the reader builds check matrices from ETSI's Tables B.14 and B.15;
- the CRC is the bitwise register, as in `synth_p25.crc16`;
- the symbols are shaped by a root-raised-cosine designed here from its
  formula and put on the carrier as frequency.

The sync words are shared, because a test that invented its own would be
testing nothing, and so is the interleave, which the standard states as one
formula. The channel's placement in a window is `synth_p25.window`.
"""

from __future__ import annotations

import numpy as np

from bettersdr.decode import dmr

from .synth_p25 import on_air, window

SYMBOL_RATE = 4800
CHANNEL_RATE = 48_000
SPS = CHANNEL_RATE // SYMBOL_RATE
DEVIATION_HZ = 1944.0

# Table B.11, the Golay (20,8) generator matrix: one row per information bit,
# the first information bit first.
_GOLAY_ROWS = (
    0b10000000001111011010,
    0b01000000110110011001,
    0b00100000011011001101,
    0b00010000001101100111,
    0b00001000110111000110,
    0b00000100101010010111,
    0b00000010100100111110,
    0b00000001100011101011,
)

_LEVEL = {0b01: 3.0, 0b00: 1.0, 0b10: -1.0, 0b11: -3.0}

REPEATER, RADIO, DIRECT = "repeater", "radio", "direct"
_SYNCS = {
    REPEATER: (dmr.BS_VOICE_SYNC, dmr.BS_DATA_SYNC),
    RADIO: (dmr.MS_VOICE_SYNC, dmr.MS_DATA_SYNC),
    DIRECT: (dmr.DIRECT_1_VOICE_SYNC, dmr.DIRECT_1_DATA_SYNC),
}


def golay(info: int) -> int:
    """The slot type's 20 bits for eight information bits, by the matrix."""
    word = 0
    for row, generator in enumerate(_GOLAY_ROWS):
        if info >> (7 - row) & 1:
            word ^= generator
    return word


def crc16(data: bytes) -> int:
    register = 0
    for byte in data:
        for k in range(8):
            bit = (byte >> (7 - k)) & 1
            top = (register >> 15) & 1
            register = (register << 1) & 0xFFFF
            if top ^ bit:
                register ^= 0x1021
    return register ^ 0xFFFF


def csbk(opcode: int, fid: int, body: bytes = bytes(8), *, last: bool = True) -> bytes:
    """A control block's twelve bytes, CRC masked as the standard says."""
    head = bytes([(0x80 if last else 0) | (opcode & 0x3F), fid]) + bytes(body)[:8]
    head = head.ljust(10, b"\0")
    return head + (crc16(head) ^ 0xA5A5).to_bytes(2, "big")


def capacity_plus_status() -> bytes:
    """What a Capacity Plus rest channel says on its idle slot."""
    return csbk(0x3E, 0x10, bytes([0x0A, 0x0C, 0x3A, 0x30, 0, 0, 0, 0]))


def aloha(fid: int = 0x00) -> bytes:
    """A Tier III control channel's announcement of itself."""
    return csbk(0x19, fid, bytes([0x09, 0x00, 0xF6, 0xC0, 0xF9, 0, 0, 0]))


def connect_plus() -> bytes:
    """A Connect Plus control channel's block."""
    return csbk(0x01, 0x06, bytes([0x3E, 0x0A, 0x0C, 0x3A, 0x30, 0, 0, 0]))


def _row_parity(d: list[int]) -> list[int]:
    """Hamming (15,11,3) as MMDVMHost writes it."""
    return [
        d[0] ^ d[1] ^ d[2] ^ d[3] ^ d[5] ^ d[7] ^ d[8],
        d[1] ^ d[2] ^ d[3] ^ d[4] ^ d[6] ^ d[8] ^ d[9],
        d[2] ^ d[3] ^ d[4] ^ d[5] ^ d[7] ^ d[9] ^ d[10],
        d[0] ^ d[1] ^ d[2] ^ d[4] ^ d[6] ^ d[7] ^ d[10],
    ]


def _column_parity(d: list[int]) -> list[int]:
    """Hamming (13,9,3) as MMDVMHost writes it."""
    return [
        d[0] ^ d[1] ^ d[3] ^ d[5] ^ d[6],
        d[0] ^ d[1] ^ d[2] ^ d[4] ^ d[6] ^ d[7],
        d[0] ^ d[1] ^ d[2] ^ d[3] ^ d[5] ^ d[7] ^ d[8],
        d[0] ^ d[2] ^ d[4] ^ d[5] ^ d[8],
    ]


def bptc(block: bytes, reserved: int = 0) -> list[int]:
    """Twelve bytes as the 196 bits BPTC(196,96) sends, in the order sent."""
    data = [(byte >> (7 - k)) & 1 for byte in block for k in range(8)]
    rows = [[0] * 15 for _ in range(13)]
    rows[0][0:3] = [(reserved >> 2) & 1, (reserved >> 1) & 1, reserved & 1]
    rows[0][3:11] = data[0:8]
    for r in range(1, 9):
        rows[r][0:11] = data[8 + (r - 1) * 11 : 8 + r * 11]
    for r in range(9):
        rows[r][11:15] = _row_parity(rows[r][0:11])
    for c in range(15):
        parity = _column_parity([rows[r][c] for r in range(9)])
        for k in range(4):
            rows[9 + k][c] = parity[k]
    matrix = [0] + [bit for row in rows for bit in row]
    sent = [0] * 196
    for index, bit in enumerate(matrix):
        sent[(index * 181) % 196] = bit
    return sent


def _dibits(bits: list[int]) -> list[int]:
    return [bits[i] << 1 | bits[i + 1] for i in range(0, len(bits), 2)]


def _sync_dibits(word: int) -> list[int]:
    return [(word >> (46 - 2 * i)) & 3 for i in range(24)]


def data_burst(
    data_type: int,
    *,
    colour_code: int = 1,
    payload: bytes | None = None,
    source: str = REPEATER,
    reserved: int = 0,
    seed: int = 0,
) -> list[int]:
    """One 132-dibit data burst: payload, slot type, data sync, slot type, payload."""
    if payload is None:
        rng = np.random.default_rng(seed)
        bits = [int(b) for b in rng.integers(0, 2, 196)]
    else:
        bits = bptc(payload, reserved)
    slot_type = golay((colour_code & 0xF) << 4 | (data_type & 0xF))
    slot_bits = [(slot_type >> (19 - k)) & 1 for k in range(20)]
    sync = _sync_dibits(_SYNCS[source][1])
    return (
        _dibits(bits[:98])
        + _dibits(slot_bits[:10])
        + sync
        + _dibits(slot_bits[10:])
        + _dibits(bits[98:])
    )


def idle_burst(colour_code: int = 1, *, source: str = REPEATER, seed: int = 0):
    return data_burst(dmr.DT_IDLE, colour_code=colour_code, source=source, seed=seed)


def csbk_burst(block: bytes, colour_code: int = 1, *, reserved: int = 0):
    return data_burst(
        dmr.DT_CSBK, colour_code=colour_code, payload=block, reserved=reserved
    )


def voice_burst(*, source: str = REPEATER, seed: int = 0) -> list[int]:
    """A voice burst with its sync: 54 dibits of voice, the sync, 54 more."""
    rng = np.random.default_rng(seed)
    voice = [int(d) for d in rng.integers(0, 4, 108)]
    return voice[:54] + _sync_dibits(_SYNCS[source][0]) + voice[54:]


def voice_frame(*, source: str = REPEATER, seed: int = 0) -> list[int]:
    """A voice burst with no sync, as five of every six are: an EMB instead."""
    rng = np.random.default_rng(seed)
    return [int(d) for d in rng.integers(0, 4, 132)]


def repeater(slot_1: list[list[int]], slot_2: list[list[int]], *, seed: int = 0):
    """A repeater's outbound stream: the two slots' bursts in turn, CACH between.

    Each 30 ms is a 12-dibit CACH and one burst, alternating slots, so a
    slot's bursts are 60 ms apart - which is how the survey's repeaters
    measured, 144 symbols from one burst to the next.
    """
    rng = np.random.default_rng(seed)
    out: list[int] = []
    for one, two in zip(slot_1, slot_2, strict=True):
        for burst in (one, two):
            out += [int(d) for d in rng.integers(0, 4, 12)] + burst
    return out


def _rrc(beta: float, sps: int, span: int) -> np.ndarray:
    """A root-raised-cosine pulse from its closed form, unit gain at DC."""
    t = np.arange(-span * sps, span * sps + 1) / sps
    taps = np.empty(t.size)
    for k, x in enumerate(t):
        if abs(x) < 1e-9:
            taps[k] = 1.0 - beta + 4.0 * beta / np.pi
        elif abs(abs(x) - 1.0 / (4.0 * beta)) < 1e-9:
            taps[k] = (beta / np.sqrt(2.0)) * (
                (1 + 2 / np.pi) * np.sin(np.pi / (4 * beta))
                + (1 - 2 / np.pi) * np.cos(np.pi / (4 * beta))
            )
        else:
            taps[k] = (
                np.sin(np.pi * x * (1 - beta))
                + 4 * beta * x * np.cos(np.pi * x * (1 + beta))
            ) / (np.pi * x * (1 - (4 * beta * x) ** 2))
    return taps / taps.sum()


def modulate(dibits: list[int], *, inverted: bool = False) -> np.ndarray:
    """Four-level FSK at 48 kHz: symbols shaped by a root-raised-cosine, as frequency."""
    levels = np.array([_LEVEL[d] for d in dibits])
    if inverted:
        levels = -levels
    impulses = np.zeros(levels.size * SPS)
    impulses[::SPS] = levels * SPS
    shaped = np.convolve(impulses, _rrc(0.2, SPS, 4), mode="same")
    frequency = shaped * (DEVIATION_HZ / 3.0)
    phase = 2 * np.pi * np.cumsum(frequency) / CHANNEL_RATE
    return np.exp(1j * phase).astype(np.complex64)


def rest_channel(seconds: float, *, colour_code: int = 1, seed: int = 0) -> np.ndarray:
    """A Capacity Plus rest channel with nobody talking: status blocks, both slots."""
    count = int(seconds / 0.06) + 1
    status = capacity_plus_status()
    one = [csbk_burst(status, colour_code) for _ in range(count)]
    two = [idle_burst(colour_code, seed=seed + k) for k in range(count)]
    return modulate(repeater(one, two, seed=seed))


def conventional(
    seconds: float,
    *,
    colour_code: int = 1,
    talking: bool = False,
    inverted: bool = False,
    seed: int = 0,
) -> np.ndarray:
    """A conventional repeater: idle on both slots, or a call on the first.

    A call is the voice superframe: a burst with the voice sync, then five
    without, so the sync comes round every 360 ms on that slot.
    """
    count = int(seconds / 0.06) + 1
    if talking:
        one = [
            voice_burst(seed=seed + k) if k % 6 == 0 else voice_frame(seed=seed + k)
            for k in range(count)
        ]
    else:
        one = [idle_burst(colour_code, seed=seed + k) for k in range(count)]
    two = [idle_burst(colour_code, seed=seed + 1000 + k) for k in range(count)]
    return modulate(repeater(one, two, seed=seed), inverted=inverted)


def control_channel(
    seconds: float, block: bytes, *, colour_code: int = 1, reserved: int = 0
) -> np.ndarray:
    """A trunked control channel: control blocks on both slots, continuously."""
    count = int(seconds / 0.06) + 1
    one = [csbk_burst(block, colour_code, reserved=reserved) for _ in range(count)]
    return modulate(repeater(one, list(one)))


__all__ = [
    "aloha",
    "bptc",
    "capacity_plus_status",
    "connect_plus",
    "control_channel",
    "conventional",
    "crc16",
    "csbk",
    "csbk_burst",
    "data_burst",
    "golay",
    "idle_burst",
    "modulate",
    "on_air",
    "repeater",
    "rest_channel",
    "voice_burst",
    "window",
]
