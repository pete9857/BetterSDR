"""A P25 control channel, for testing the receiver that reads one.

The receiver was written against real control channels - 769.35625 MHz, a
simulcast L3Harris system, and 854.4875 MHz, a Motorola one - which proves
the coding chain thoroughly, because a wrong table anywhere fails the CRC on
every message. What real traffic cannot do is produce a grant for a talkgroup
chosen in advance, a carrier error of a chosen size, or a window rate the
receiver has not been run at.

So this builds frames from the other end: control messages in, window IQ
out. Like `tests/synth_flex.py` it deliberately shares no arithmetic with the
receiver. The BCH parity is long division by the generator, the CRC is the
bitwise register rather than the receiver's table, the interleave is derived
from the column structure the standard describes rather than copied, and
every message field is written at the offset the protocol states. The sync
word is shared, because a test that invented its own would be testing
nothing.
"""

from __future__ import annotations

import numpy as np
from scipy import signal

from bettersdr.decode.p25 import FRAME_SYNC

SYMBOL_RATE = 4800
CHANNEL_RATE = 48_000
SPS = CHANNEL_RATE // SYMBOL_RATE

# g(x) for BCH(63,16): degree 47, as a bit mask with x^i at bit i.
_BCH_GENERATOR = 0xCD930BDD3B2B

# The rate-1/2 trellis, [state][input dibit] -> 4-bit codeword. The new state
# is the input.
_TRELLIS = (
    (0x2, 0xC, 0x1, 0xF),
    (0xE, 0x0, 0xD, 0x3),
    (0x9, 0x7, 0xA, 0x4),
    (0x5, 0xB, 0x6, 0x8),
)

_LEVEL = {0b01: 3, 0b00: 1, 0b10: -1, 0b11: -3}


def _interleave_order() -> list[int]:
    """Which codeword goes out at each position of a 49-codeword block.

    The codewords are written across rows of four and read out down the
    columns, which are 13, 12, 12 and 12 long - the first column takes the
    49th. The other way round reads plausibly and fails every CRC on air.
    """
    starts = (0, 13, 25, 37)
    order = [0] * 49
    for codeword in range(49):
        row, column = divmod(codeword, 4)
        order[starts[column] + row] = codeword
    return order


_ORDER = _interleave_order()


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


def tsbk(opcode: int, args: int, *, mfid: int = 0, last: bool = True) -> bytes:
    head = bytes([(0x80 if last else 0) | opcode, mfid]) + args.to_bytes(8, "big")
    return head + crc16(head).to_bytes(2, "big")


def _pack(*fields: tuple[int, int]) -> int:
    """(value, width) pairs, first-transmitted first, into a 64-bit body."""
    value = 0
    total = 0
    for field, width in fields:
        value = (value << width) | (field & ((1 << width) - 1))
        total += width
    assert total == 64, total
    return value


def grant(channel: int, talkgroup: int, source: int, *, encrypted=False, emergency=False):
    options = (0x80 if emergency else 0) | (0x40 if encrypted else 0) | 4
    return tsbk(0x00, _pack((options, 8), (channel, 16), (talkgroup, 16), (source, 24)))


def grant_update(channel_a: int, group_a: int, channel_b: int, group_b: int) -> bytes:
    return tsbk(
        0x02, _pack((channel_a, 16), (group_a, 16), (channel_b, 16), (group_b, 16))
    )


def private_grant(channel: int, target: int, source: int) -> bytes:
    return tsbk(0x04, _pack((channel, 16), (target, 24), (source, 24)))


def iden_up(identifier: int, base_hz: int, spacing_hz: int, offset_hz: int) -> bytes:
    sign = 1 if offset_hz >= 0 else 0
    return tsbk(
        0x3D,
        _pack(
            (identifier, 4),
            (12_500 // 125, 9),
            (sign, 1),
            (abs(offset_hz) // 250_000, 8),
            (spacing_hz // 125, 10),
            (base_hz // 5, 32),
        ),
    )


def iden_up_tdma(identifier: int, base_hz: int, spacing_hz: int, kind: int = 3) -> bytes:
    return tsbk(
        0x33,
        _pack(
            (identifier, 4),
            (kind, 4),
            (0, 1),
            (45_000_000 // spacing_hz, 13),
            (spacing_hz // 125, 10),
            (base_hz // 5, 32),
        ),
    )


def network_status(wacn: int, system_id: int, channel: int) -> bytes:
    return tsbk(
        0x3B, _pack((0, 8), (wacn, 20), (system_id, 12), (channel, 16), (0x70, 8))
    )


def rfss_status(system_id: int, rfss: int, site: int, channel: int) -> bytes:
    return tsbk(
        0x3A,
        _pack(
            (0, 8),
            (0, 4),
            (system_id, 12),
            (rfss, 8),
            (site, 8),
            (channel, 16),
            (0x70, 8),
        ),
    )


def adjacent_status(system_id: int, rfss: int, site: int, channel: int) -> bytes:
    return tsbk(
        0x3C,
        _pack(
            (0, 8),
            (3, 4),
            (system_id, 12),
            (rfss, 8),
            (site, 8),
            (channel, 16),
            (0x70, 8),
        ),
    )


def secondary_control(rfss: int, site: int, channel_a: int, channel_b: int) -> bytes:
    """The plain form: two control channels of this site."""
    return tsbk(
        0x39,
        _pack(
            (rfss, 8), (site, 8), (channel_a, 16), (0x70, 8), (channel_b, 16), (0x70, 8)
        ),
    )


def secondary_control_explicit(rfss: int, site: int, transmit: int, receive: int):
    """The explicit form: one control channel, and the one radios answer it on."""
    return tsbk(
        0x29,
        _pack((rfss, 8), (site, 8), (transmit, 16), (0, 8), (receive, 16), (0x70, 8)),
    )


def patch(supergroup: int, *members: int) -> bytes:
    groups = list(members) + [supergroup] * (3 - len(members))
    return tsbk(
        0x00,
        _pack((supergroup, 16), (groups[0], 16), (groups[1], 16), (groups[2], 16)),
        mfid=0x90,
    )


# -- coding -------------------------------------------------------------------


def bch_parity(data: int) -> int:
    remainder = data << 47
    for bit in range(62, 46, -1):
        if remainder >> bit & 1:
            remainder ^= _BCH_GENERATOR << (bit - 47)
    return remainder


def nid(nac: int, duid: int) -> int:
    data = (nac << 4) | duid
    voice = duid in (0x5, 0xA)
    return ((data << 47 | bch_parity(data)) << 1) | int(voice)


def encode_block(block: bytes) -> list[int]:
    """Twelve bytes to 98 interleaved dibits."""
    bits = []
    for byte in block:
        bits += [(byte >> (7 - k)) & 1 for k in range(8)]
    inputs = [bits[i] << 1 | bits[i + 1] for i in range(0, 96, 2)] + [0]
    state = 0
    codewords = []
    for dibit in inputs:
        codewords.append(_TRELLIS[state][dibit])
        state = dibit
    out = []
    for position in range(49):
        word = codewords[_ORDER[position]]
        out += [word >> 2, word & 3]
    return out


def frame(nac: int, blocks: list[bytes], *, length: int | None = None, seed: int = 0):
    """One TSDU as dibits, status dibits included, padded to `length`."""
    sync = [(FRAME_SYNC >> (46 - 2 * i)) & 3 for i in range(24)]
    word = nid(nac, 0x7)
    data = sync + [(word >> (62 - 2 * i)) & 3 for i in range(32)]
    for k, block in enumerate(blocks):
        # The last-block flag is the transmitter's to set.
        flagged = (
            bytes([(block[0] & 0x7F) | (0x80 if k == len(blocks) - 1 else 0)])
            + block[1:10]
        )
        flagged += crc16(flagged).to_bytes(2, "big")
        data += encode_block(flagged)
    out = []
    for dibit in data:
        if (len(out) + 1) % 36 == 0:
            out.append(0b01)
        out.append(dibit)
    if length is not None:
        rng = np.random.default_rng(seed)
        while len(out) < length:
            out.append(int(rng.integers(0, 4)))
    return out


def voice_frame(nac: int, duid: int = 0x5, seed: int = 0) -> list[int]:
    """A voice frame's sync and NID, then 1,728 bits of anything.

    Only the header is real. A channel recogniser reads no further, and the
    voice itself is the decoder's business, not this receiver's.
    """
    sync = [(FRAME_SYNC >> (46 - 2 * i)) & 3 for i in range(24)]
    word = nid(nac, duid)
    data = sync + [(word >> (62 - 2 * i)) & 3 for i in range(32)]
    out = []
    for dibit in data:
        if (len(out) + 1) % 36 == 0:
            out.append(0b01)
        out.append(dibit)
    return out + filler(864 - len(out), seed)


def filler(count: int, seed: int = 0) -> list[int]:
    """Random dibits: what a receiver hears before and after the frames it wants."""
    return [int(d) for d in np.random.default_rng(seed).integers(0, 4, count)]


def control_channel(
    nac: int, messages: list[bytes], *, per_frame: int = 3, seed: int = 0
):
    """Messages packed into back-to-back TSDUs, as dibits, with filler either side."""
    dibits: list[int] = filler(200, seed + 1000)
    for k in range(0, len(messages), per_frame):
        dibits += frame(nac, messages[k : k + per_frame], length=360, seed=seed + k)
    return dibits + filler(400, seed + 2000)


# -- modulation ---------------------------------------------------------------


def _c4fm_pulse(beta: float = 0.2, span: int = 8) -> np.ndarray:
    """The C4FM frequency pulse: raised cosine times an inverse sinc.

    The inverse sinc is the transmitter's half of a bargain - a receiver that
    integrates the frequency over one symbol applies a sinc, and the product
    is a raised cosine again, with no symbol bleeding into the next. Leave it
    out and the synthetic signal is harder to read than any real one.
    """
    n = 2 * span * SPS
    f = np.fft.fftfreq(n, 1 / CHANNEL_RATE)
    t_sym = 1 / SYMBOL_RATE
    a = np.abs(f)
    low, high = (1 - beta) / (2 * t_sym), (1 + beta) / (2 * t_sym)
    rc = np.where(a <= low, 1.0, 0.0)
    roll = (a > low) & (a <= high)
    rc[roll] = 0.5 * (1 + np.cos(np.pi * t_sym / beta * (a[roll] - low)))
    x = np.pi * f * t_sym
    inverse_sinc = np.where(
        np.abs(x) < 1e-9, 1.0, x / np.where(np.abs(x) < 1e-9, 1.0, np.sin(x))
    )
    h = np.real(np.fft.fftshift(np.fft.ifft(rc * inverse_sinc)))
    return h / h.sum() * SPS


def c4fm(dibits: list[int]) -> np.ndarray:
    """Four-level FM at +/-600 and +/-1800 Hz, as one transmitter sends it."""
    levels = np.array([_LEVEL[d] for d in dibits], dtype=float)
    impulses = np.zeros(levels.size * SPS)
    impulses[::SPS] = levels
    shaped = np.convolve(impulses, _c4fm_pulse(), mode="same")
    phase = 2 * np.pi * np.cumsum(shaped * 600.0) / CHANNEL_RATE
    return np.exp(1j * phase).astype(np.complex64)


def cqpsk(dibits: list[int]) -> np.ndarray:
    """The linear form simulcast systems send: a phase step of 45 degrees per level."""
    levels = np.array([_LEVEL[d] for d in dibits], dtype=float)
    points = np.exp(1j * np.cumsum(levels * np.pi / 4))
    impulses = np.zeros(points.size * SPS, dtype=complex)
    impulses[::SPS] = points
    beta = 0.2
    t = np.arange(-6 * SPS, 6 * SPS + 1) / SPS
    with np.errstate(divide="ignore", invalid="ignore"):
        rrc = (
            np.sin(np.pi * t * (1 - beta)) + 4 * beta * t * np.cos(np.pi * t * (1 + beta))
        ) / (np.pi * t * (1 - (4 * beta * t) ** 2))
    rrc[t == 0] = 1 - beta + 4 * beta / np.pi
    edge = np.isclose(np.abs(t), 1 / (4 * beta))
    rrc[edge] = (beta / np.sqrt(2)) * (
        (1 + 2 / np.pi) * np.sin(np.pi / (4 * beta))
        + (1 - 2 / np.pi) * np.cos(np.pi / (4 * beta))
    )
    out = np.convolve(impulses, rrc, mode="same")
    return (out / np.sqrt(np.mean(np.abs(out) ** 2))).astype(np.complex64)


def simulcast(channel: np.ndarray, delay_symbols: float = 0.35, ratio: float = 0.7):
    """Two towers on one frequency: a second, weaker copy arriving late."""
    delay = int(round(delay_symbols * SPS))
    late = np.concatenate((np.zeros(delay, dtype=channel.dtype), channel[:-delay]))
    return (channel + ratio * np.exp(1j * 1.1) * late).astype(np.complex64)


def on_air(channel: np.ndarray, *, amplitude: float = 0.05, seed: int = 0):
    """A channel at 48 kHz as a station for `tests/synth.Air`.

    Each read starts somewhere new in it, as a sweep arriving at a channel
    that has been transmitting all along does - so whether a short look
    catches a frame header is a matter of where it lands, as it is on air.
    """
    rng = np.random.default_rng(seed)

    def make(n: int, offset_hz: float, rate: float) -> np.ndarray:
        factor = int(rate) // CHANNEL_RATE
        need = -(-n // factor) + 1
        start = int(rng.integers(0, channel.size - need))
        # The noise is the Air's; this adds next to none of its own.
        wide = window(
            channel[start : start + need],
            rate=int(rate),
            offset_hz=offset_hz,
            snr_db=90.0,
            amplitude=amplitude,
        )
        return wide[:n]

    return make


def window(
    channel: np.ndarray,
    *,
    rate: int = 2_400_000,
    offset_hz: float = 37_500.0,
    carrier_error_hz: float = 0.0,
    snr_db: float = 25.0,
    amplitude: float = 0.3,
    seed: int = 0,
) -> np.ndarray:
    """A 48 kHz channel placed `offset_hz` from the centre of a wider window."""
    factor = rate // CHANNEL_RATE
    wide = (
        signal.resample_poly(channel, factor, 1)
        if factor > 1
        else channel.astype(complex)
    )
    t = np.arange(wide.size) / rate
    wide = amplitude * wide * np.exp(2j * np.pi * (offset_hz + carrier_error_hz) * t)
    rng = np.random.default_rng(seed)
    # The noise is stated against the signal in the 12.5 kHz channel, not the
    # whole window, which is how a channel's SNR is quoted.
    in_channel = amplitude**2 / 10 ** (snr_db / 10)
    sigma = np.sqrt(in_channel * rate / 12_500 / 2)
    noise = sigma * (rng.standard_normal(wide.size) + 1j * rng.standard_normal(wide.size))
    return (wide + noise).astype(np.complex64)
