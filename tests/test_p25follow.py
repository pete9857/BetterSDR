"""Which call to follow, and when to come back - pure logic, on a made-up clock."""

from __future__ import annotations

import pytest

from bettersdr.decode.p25 import Call, Channel, P25State
from bettersdr.decode.p25follow import (
    ACQUIRE_S,
    CONVERSATION_S,
    DECODER,
    ENCRYPTED,
    ENDED,
    FRESH_S,
    HANG_S,
    NO_VOICE,
    SKIPPED,
    STOPPED,
    TRIED_S,
    WHY_BUSY,
    WHY_ENCRYPTED,
    WHY_HELD_OTHER,
    WHY_NO_IDENTITY,
    WHY_NO_PLAN,
    WHY_OFF,
    WHY_PLAYING,
    WHY_PRIVATE,
    WHY_SKIPPED,
    WHY_STALE,
    WHY_TRIED,
    WHY_WAITING,
    Follower,
    FollowPrefs,
    Target,
)
from bettersdr.decode.p25voice import SlotState

ON = FollowPrefs(enabled=True)


def _call(
    talkgroup: int | None = 101,
    channel: int = 0x1010,
    hz: int | None = 851_100_000,
    started: float = 10.0,
    updated: float | None = None,
    encrypted: bool | None = False,
    emergency: bool = False,
    tdma: bool = False,
    slot: int | None = None,
) -> Call:
    return Call(
        talkgroup=talkgroup,
        target=None if talkgroup is not None else 5_000,
        source=7,
        channel=Channel(channel, hz, slot, tdma),
        encrypted=encrypted,
        emergency=emergency,
        priority=0,
        started=started,
        updated=started if updated is None else updated,
    )


def _state(*calls: Call, identified: bool = True) -> P25State:
    if identified:
        return P25State(nac=0x293, wacn=0xBEE00, system_id=0x3A1, calls=calls)
    return P25State(nac=0x293, calls=calls)


# -- which call ------------------------------------------------------------------


def test_nothing_is_followed_until_it_is_asked_for():
    follower = Follower()
    state = _state(_call())
    assert follower.choose(10.0, state, FollowPrefs()) is None
    assert follower.why_not(state.calls[0], state, FollowPrefs(), 10.0) == WHY_OFF
    target = follower.choose(10.0, state, ON)
    assert target == Target(101, 851_100_000, None, False, 0x1010, 10.0, 7, False)


@pytest.mark.parametrize(
    ("call", "prefs", "why"),
    [
        (_call(talkgroup=None), ON, WHY_PRIVATE),
        (_call(encrypted=True), ON, WHY_ENCRYPTED),
        (_call(), FollowPrefs(True, skipped=frozenset({101})), WHY_SKIPPED),
        (_call(), FollowPrefs(True, held=202), WHY_HELD_OTHER),
        (_call(hz=None), ON, WHY_NO_PLAN),
    ],
)
def test_a_call_that_cannot_be_played_says_why(call, prefs, why):
    follower = Follower()
    state = _state(call)
    assert follower.why_not(call, state, prefs, 10.0) == why
    assert follower.choose(10.0, state, prefs) is None


def test_phase_two_waits_for_the_systems_identity():
    call = _call(tdma=True, slot=1)
    follower = Follower()
    bare = _state(call, identified=False)
    assert follower.why_not(call, bare, ON, 10.0) == WHY_NO_IDENTITY
    assert follower.choose(10.0, bare, ON) is None
    target = follower.choose(10.0, _state(call), ON)
    assert target is not None and target.tdma and target.slot == 1


def test_an_unknown_encryption_is_worth_trying():
    # `encrypted` is None until a message with the service options is heard;
    # the decoder's own telemetry is what settles it.
    follower = Follower()
    assert follower.choose(10.0, _state(_call(encrypted=None)), ON) is not None


def test_a_call_the_control_channel_has_stopped_mentioning_is_not_gone_to():
    follower = Follower()
    state = _state(_call(started=10.0, updated=10.0))
    later = 10.0 + FRESH_S + 0.1
    assert follower.why_not(state.calls[0], state, ON, later) == WHY_STALE
    assert follower.choose(later, state, ON) is None


def test_an_emergency_comes_first_then_the_newest():
    follower = Follower()
    old = _call(talkgroup=101, channel=1, started=5.0, updated=10.0)
    new = _call(talkgroup=202, channel=2, started=9.0, updated=10.0)
    urgent = _call(talkgroup=303, channel=3, started=1.0, updated=10.0, emergency=True)
    assert follower.choose(10.0, _state(old, new), ON).talkgroup == 202
    assert follower.choose(10.0, _state(old, new, urgent), ON).talkgroup == 303


def test_the_reply_wins_over_a_newer_call():
    follower = Follower()
    follower.arrive(10.0, Target.from_call(_call(talkgroup=101, channel=1)))
    follower.heard(10.5)
    follower.heard(14.0)
    follower.leave(15.6, ENDED)
    reply = _call(talkgroup=101, channel=4, started=15.7)
    other = _call(talkgroup=202, channel=5, started=15.8)
    state = _state(reply, other)
    assert follower.choose(15.9, state, ON).talkgroup == 101
    # And only for a while.
    later = _state(
        _call(talkgroup=101, channel=4, started=14.0 + CONVERSATION_S + 1, updated=30.0),
        _call(talkgroup=202, channel=5, started=14.0 + CONVERSATION_S + 2, updated=30.0),
    )
    assert follower.choose(30.0, later, ON).talkgroup == 202


def test_a_held_talkgroup_is_the_only_one_followed():
    follower = Follower()
    state = _state(_call(talkgroup=101, channel=1), _call(talkgroup=202, channel=2))
    assert follower.choose(10.0, state, FollowPrefs(True, held=202)).talkgroup == 202


def test_a_call_followed_once_is_not_followed_again():
    follower = Follower()
    call = _call(updated=10.0)
    target = follower.choose(10.0, _state(call), ON)
    follower.arrive(10.0, target)
    assert follower.why_not(call, _state(call), ON, 10.0) == WHY_PLAYING
    follower.leave(13.5, NO_VOICE)
    # Its grant still repeats on the control channel.
    still = _call(updated=13.6)
    assert follower.why_not(still, _state(still), ON, 13.6) == WHY_TRIED
    assert follower.choose(13.6, _state(still), ON) is None
    # A new call on the same talkgroup is a new grant, and is tried.
    again = _call(channel=0x2020, started=14.0)
    assert follower.choose(14.0, _state(again), ON) is not None


def test_the_memory_of_tried_calls_is_let_go():
    follower = Follower()
    call = _call(updated=10.0)
    follower.arrive(10.0, follower.choose(10.0, _state(call), ON))
    follower.leave(11.0, NO_VOICE)
    later = _call(updated=10.0 + TRIED_S + 1)
    assert follower.choose(10.0 + TRIED_S + 1, _state(later), ON) is not None


def test_while_one_call_plays_the_others_are_waiting_for_the_radio():
    follower = Follower()
    playing, waiting = _call(talkgroup=101, channel=1), _call(talkgroup=202, channel=2)
    follower.arrive(10.0, Target.from_call(playing))
    state = _state(playing, waiting)
    assert follower.why_not(waiting, state, ON, 10.0) == WHY_BUSY
    assert follower.choose(10.0, state, ON) is None


def test_waiting_is_what_a_playable_call_is_before_it_is_chosen():
    follower = Follower()
    call = _call()
    assert follower.why_not(call, _state(call), ON, 10.0) == WHY_WAITING


# -- when to come back -----------------------------------------------------------


def _arrived(at: float = 10.0) -> Follower:
    follower = Follower()
    follower.arrive(at, Target.from_call(_call()))
    return follower


def test_no_voice_at_all_is_given_up_on():
    follower = _arrived()
    assert follower.step(10.0 + ACQUIRE_S - 0.1, ON) is None
    assert follower.step(10.0 + ACQUIRE_S + 0.1, ON) == NO_VOICE


def test_silence_after_the_voice_ends_the_call():
    follower = _arrived()
    follower.heard(11.0)
    follower.heard(20.0)
    assert follower.step(20.0 + HANG_S - 0.1, ON) is None
    assert follower.step(20.0 + HANG_S + 0.1, ON) == ENDED
    outcome = follower.leave(20.0 + HANG_S + 0.1, ENDED)
    assert outcome.talkgroup == 101 and outcome.heard_s == pytest.approx(9.0)
    # The conversation is timed from the last voice, not from the hang running out.
    assert outcome.seconds == 20.0
    assert follower.following is None


def test_the_decoders_own_word_is_believed_about_its_own_call():
    follower = _arrived()
    follower.heard(11.0)
    assert follower.step(11.2, ON, SlotState(0, 3, talkgroup=101)) == ENDED
    assert follower.step(11.2, ON, SlotState(0, 2, talkgroup=101, encrypted=True)) == (
        ENCRYPTED
    )


def test_an_ended_slot_before_any_voice_is_waited_out():
    # The telemetry for the slot may still describe the last call, or the
    # decoder may not have synced yet; only the timers decide then.
    follower = _arrived()
    assert follower.step(10.5, ON, SlotState(0, 3, talkgroup=101)) is None


def test_a_report_about_another_talkgroup_is_not_believed():
    follower = _arrived()
    follower.heard(11.0)
    assert follower.step(11.2, ON, SlotState(0, 3, talkgroup=999)) is None
    assert follower.step(11.2, ON, SlotState(0, 2, talkgroup=999, encrypted=True)) is None


def test_the_users_choices_bring_the_radio_back_at_once():
    follower = _arrived()
    follower.heard(10.5)
    assert follower.step(10.6, FollowPrefs()) == STOPPED
    assert follower.step(10.6, FollowPrefs(True, skipped=frozenset({101}))) == SKIPPED
    assert follower.step(10.6, FollowPrefs(True, held=202)) == SKIPPED
    assert follower.step(10.6, ON, decoder_running=False) == DECODER


def test_nothing_to_do_when_nothing_is_followed():
    follower = Follower()
    assert follower.step(10.0, ON) is None
    assert follower.leave(10.0, ENDED) is None
    follower.heard(10.0)
    assert follower.first_voice is None
