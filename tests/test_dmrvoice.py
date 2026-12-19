"""Which slot of a DMR channel is heard, and what the screen is told.

Pure logic over the decoder's telemetry, so these need neither a decoder nor
a radio. The engine's use of it is in `tests/test_engine.py`.
"""

from __future__ import annotations

from bettersdr.decode.dmr import DmrSniff
from bettersdr.decode.dmrvoice import DmrStatus, SlotRule, setup_for
from bettersdr.decode.dsdneo import CALL_ACTIVE, CALL_ENDED, DMR, SlotState, VoiceState


def _talking(slot: int, *, encrypted: bool = False, talkgroup: int = 9) -> SlotState:
    return SlotState(
        slot=slot, state=CALL_ACTIVE, talkgroup=talkgroup, encrypted=encrypted
    )


def _ended(slot: int) -> SlotState:
    return SlotState(slot=slot, state=CALL_ENDED)


def test_the_decoder_is_told_which_way_round_the_transmitter_is():
    assert setup_for(DmrSniff(data=3)) == setup_for(DmrSniff(data=3, inverted=False))
    assert setup_for(DmrSniff(data=3)).mode == DMR
    assert setup_for(DmrSniff(data=3, inverted=True)).inverted


def test_both_slots_are_left_on_while_nobody_is_talking():
    rule = SlotRule()
    assert rule.step(()) is None
    assert rule.step((_ended(0), _ended(1))) is None
    assert rule.playing is None


def test_the_first_call_in_keeps_the_channel_until_it_ends():
    rule = SlotRule()
    assert rule.step((_talking(1),)) == 1
    # The other slot starts too: still the first one.
    assert rule.step((_talking(0), _talking(1))) == 1
    # The first one ends: the one still talking is heard.
    assert rule.step((_talking(0), _ended(1))) == 0
    assert rule.step((_ended(0), _ended(1))) is None


def test_an_encrypted_call_is_never_chosen_and_never_played():
    rule = SlotRule()
    slots = (_talking(0, encrypted=True), _talking(1))
    assert rule.step(slots) == 1
    assert not rule.silenced(slots)
    alone = (_talking(0, encrypted=True),)
    assert rule.step(alone) is None
    assert rule.silenced(alone)


def test_a_chosen_slot_is_the_only_one_heard():
    rule = SlotRule(preferred=1)
    assert rule.step(()) == 1
    assert rule.playing is None
    assert rule.step((_talking(0),)) == 1
    assert rule.playing is None
    assert rule.step((_talking(1),)) == 1
    assert rule.playing == 1


def test_the_screen_hears_about_the_call_being_played_first():
    voice = VoiceState(
        slots=(_talking(0, talkgroup=8), _talking(1, talkgroup=9)), running=True
    )
    status = DmrStatus(DmrSniff(data=4), voice=voice, slot=1, audible=True)
    assert [state.slot for state in status.talking] == [1, 0]
    assert status.heard is not None and status.heard.talkgroup == 9


def test_the_colour_code_is_the_decoders_word_where_it_has_one():
    counts = (0,) * 13 + (3, 0, 0)
    reading = DmrSniff(data=3, colour_codes=counts)
    assert DmrStatus(reading).colour_code == 13
    voice = VoiceState(slots=(SlotState(0, CALL_ACTIVE, colour_code=1),))
    assert DmrStatus(reading, voice=voice, slot=0).colour_code == 1
