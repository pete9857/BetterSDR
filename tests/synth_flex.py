"""A FLEX transmitter, for testing the receiver that reads one.

The receiver was written against real traffic - 929.6125 MHz, cycle 13, frames
51 to 55 - which proves 6400/4 and proves it thoroughly, because a wrong
answer anywhere in the interleaving, the tiling of the message field or the
fragment table does not come out as English. What real traffic cannot do is
cover the other three modes on demand, or produce a message whose text is
known in advance so a test can say what "right" is.

So this builds frames from the other end: text in, a deviation waveform out,
at any of the four modes. It is the counterpart of `tests/synth_adsb.py` and
`tests/synth_pocsag.py` and it stops in the same place - it hands over the
discriminator output rather than IQ, because everything between the antenna
and there is `dsp/`'s business and is tested there.

Two things it deliberately does *not* share with the receiver: the BCH
encoder, and the layout of every field. Importing the receiver's own
arithmetic to test the receiver would only prove it is self-consistent, so the
parity is generated here from the polynomial and the fields are written out at
the offsets the protocol states. The sync constants are shared, because a test
that invented its own would be testing nothing.
"""

from __future__ import annotations

import numpy as np

from bettersdr.decode import flex

# g(x) = x^10 + x^9 + x^8 + x^6 + x^5 + x^3 + 1, the same code POCSAG uses.
_GENERATOR = 0x769


def encode(fields: int) -> int:
    """21 information bits, numbered as FLEX numbers them, into a codeword.

    The information goes into the top 21 bits first-transmitted-first, the ten
    parity bits follow, and the even parity bit goes last - which is POCSAG's
    layout, so `pocsag.check` reads it.
    """
    word = 0
    for bit in range(21):
        if (fields >> bit) & 1:
            word |= 1 << (31 - bit)
    # Divide the 21 information bits by the generator, most significant first.
    # The remainder lands in bits 10 to 1, which leaves bit 0 for the parity.
    remainder = word
    generator = _GENERATOR << 21
    for _ in range(21):
        if remainder & 0x80000000:
            remainder ^= generator
        remainder = (remainder << 1) & 0xFFFFFFFF
    word |= remainder >> 21
    if bin(word).count("1") & 1:
        word |= 1
    return word


def checksum(fields: int) -> int:
    """The four-bit checksum the overhead words carry in bits 0-3."""
    total = (
        ((fields >> 4) & 0xF)
        + ((fields >> 8) & 0xF)
        + ((fields >> 12) & 0xF)
        + ((fields >> 16) & 0xF)
        + ((fields >> 20) & 1)
    )
    return (~total) & 0xF


def frame_info(cycle: int, frame: int) -> int:
    fields = ((cycle & 0xF) << 4) | ((frame & 0x7F) << 8)
    return encode(fields | checksum(fields))


def block_info(first_address: int, vector_start: int) -> int:
    fields = ((first_address - 1) & 0x3) << 8 | (vector_start & 0x3F) << 10
    return encode(fields | checksum(fields))


def short_address(capcode: int) -> int:
    return encode(capcode + flex.SHORT_ADDRESS_BIAS)


def alpha_vector(start: int, words: int) -> int:
    return encode((5 << 4) | ((start & 0x7F) << 7) | ((words & 0x7F) << 14))


def numeric_vector(start: int, words: int) -> int:
    return encode((3 << 4) | ((start & 0x7F) << 7) | (((words - 1) & 0x7) << 14))


def message_header(*, continued: bool, fragment: int, number: int) -> int:
    fields = (int(continued) << 10) | ((fragment & 0x3) << 11) | ((number & 0x3F) << 13)
    return encode(fields)


def alpha_words(text: str, *, signature: int | None = 0) -> list[int]:
    """The message text, three seven-bit characters to a codeword.

    The first slot of the first codeword is the signature rather than a
    character, which is the rule for the first fragment of a message and not
    for any of the ones after it - pass `signature=None` for those.
    """
    slots = ([] if signature is None else [signature]) + [ord(c) & 0x7F for c in text]
    while len(slots) % 3:
        slots.append(flex.PAD_CHAR)
    out = []
    for at in range(0, len(slots), 3):
        fields = 0
        for index, value in enumerate(slots[at : at + 3]):
            fields |= value << (7 * index)
        out.append(encode(fields))
    return out


def numeric_words(digits: str) -> list[int]:
    """Digits, four bits each, packed straight across codeword boundaries.

    The first codeword opens with two bits belonging to the message's own
    checksum, so the digits start at bit 2 of it.
    """
    bits: list[int] = [0, 0]
    for char in digits:
        value = flex.NUMERIC_TABLE.index(char)
        bits.extend((value >> shift) & 1 for shift in range(4))
    while len(bits) % 21:
        bits.append(0)
    out = []
    for at in range(0, len(bits), 21):
        fields = 0
        for index, bit in enumerate(bits[at : at + 21]):
            fields |= bit << index
        out.append(encode(fields))
    return out


def phase(*, capcode: int, body: list[int], kind: str = "alpha") -> list[int]:
    """One phase of a frame: overhead, one address, one vector, one message.

    `body` is the header codeword followed by the message's own codewords, as
    `message_header` and `alpha_words` produce them. Everything after it is the
    filler a transmitter sends when it has nothing more to say.
    """
    vector_start = 2
    start = 3
    # The length in a vector counts the message's header word along with the
    # text - which is why a receiver that treats it as the body's own length
    # reads one word into the next message.
    length = len(body)
    vector = (
        alpha_vector(start, length)
        if kind == "alpha"
        else numeric_vector(start, length)
    )
    words: list[int] = [
        block_info(1, vector_start),
        short_address(capcode),
        vector,
    ]
    words.extend(body)
    while len(words) < flex.WORDS_PER_PHASE:
        words.append(0xFFFFFFFF if len(words) % 2 else 0x00000000)
    return words[: flex.WORDS_PER_PHASE]


def idle_phase() -> list[int]:
    return [0xFFFFFFFF if index % 2 else 0x00000000 for index in range(88)]


def _interleave(words_by_phase: list[list[int]], block: int, phases: int) -> list[int]:
    """One block's bits, in the order the transmitter sends them.

    A column at a time: the same bit of all eight codewords of all phases,
    starting from the bit that goes out first.
    """
    bits: list[int] = []
    for column in range(flex.CODEWORD_BITS):
        for index in range(flex.WORDS_PER_BLOCK):
            for which in range(phases):
                word = words_by_phase[which][block * flex.WORDS_PER_BLOCK + index]
                bits.append((word >> (31 - column)) & 1)
    return bits


def transmit(
    words_by_phase: list[list[int]],
    *,
    mode: flex.Mode,
    if_rate: float,
    cycle: int = 3,
    frame: int = 17,
    deviation: float = 4800.0,
    offset: float = 0.0,
    gap_seconds: float = 0.05,
    seed: int = 0,
    noise: float = 0.0,
) -> np.ndarray:
    """One whole frame as a deviation waveform, in Hz, at `if_rate`.

    `offset` is a tuning error added to every sample, which is what the
    receiver's own slicing level has to cope with. `noise` is the standard
    deviation of the Gaussian added on top, in Hz.
    """
    if len(words_by_phase) != mode.phases:
        raise ValueError(f"{mode.name} needs {mode.phases} phases")

    inner = deviation / 3.0
    bits: list[int] = []
    # Sync1: dotting, A, inverted dotting, A inverted - all at 1600 bps.
    value = next(key for key, candidate in flex.MODES.items() if candidate is mode)
    bits.extend([1, 0] * 16)
    bits.extend((value >> shift) & 1 for shift in range(31, -1, -1))
    bits.extend((flex.SYNC_B >> shift) & 1 for shift in range(15, -1, -1))
    bits.extend(((value ^ 0xFFFFFFFF) >> shift) & 1 for shift in range(31, -1, -1))
    word = frame_info(cycle, frame)
    bits.extend((word >> shift) & 1 for shift in range(31, -1, -1))
    sync_levels = [deviation if bit else -deviation for bit in bits]
    sync_samples = _hold(sync_levels, if_rate / flex.SYNC_BAUD)

    # Sync2 trains the receiver for the new rate. Its content is not read, so
    # what it carries here is dotting at the data rate.
    sync2 = _hold(
        [deviation if index % 2 == 0 else -deviation for index in range(
            int(flex.SYNC2_SECONDS * mode.symbol_rate)
        )],
        if_rate / mode.symbol_rate,
    )

    data_bits: list[int] = []
    for block in range(flex.BLOCKS_PER_FRAME):
        data_bits.extend(_interleave(words_by_phase, block, mode.phases))
    levels: list[float] = []
    if mode.bits_per_symbol == 1:
        levels = [deviation if bit else -deviation for bit in data_bits]
    else:
        for at in range(0, len(data_bits), 2):
            sign = 1.0 if data_bits[at] else -1.0
            levels.append(sign * (deviation if data_bits[at + 1] else inner))
    data = _hold(levels, if_rate / mode.symbol_rate)

    lead = np.zeros(int(gap_seconds * if_rate))
    tail = np.zeros(int(gap_seconds * if_rate))
    out = np.concatenate((lead, sync_samples, sync2, data, tail)) + offset
    if noise:
        out = out + np.random.default_rng(seed).normal(0.0, noise, out.size)
    return out


def _hold(levels: list[float], samples_per_symbol: float) -> np.ndarray:
    """Each level held for its own symbol, on a grid that need not divide."""
    count = int(round(len(levels) * samples_per_symbol))
    which = np.minimum(
        (np.arange(count) / samples_per_symbol).astype(int), len(levels) - 1
    )
    return np.asarray(levels, dtype=np.float64)[which]


__all__ = [
    "alpha_vector",
    "alpha_words",
    "block_info",
    "checksum",
    "encode",
    "frame_info",
    "idle_phase",
    "message_header",
    "numeric_vector",
    "numeric_words",
    "phase",
    "short_address",
    "transmit",
]
