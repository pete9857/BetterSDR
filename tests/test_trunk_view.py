"""Tests for what the trunked screen says, without a window.

Every line on that page is a fact the system stated, turned into words, and
every one of them has a way to be quietly wrong: a channel named to four
decimals that matches nothing in a frequency list, a call called clear when
the system never said, a talk time that sits still for a whole call and then
jumps, a standby listed as a standby for itself.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from bettersdr.core import plugins
from bettersdr.core.engine import TrunkUpdate
from bettersdr.decode import p25, p25voice
from bettersdr.decode import p25follow as follow
from bettersdr.decode.p25 import (
    ACQUIRE_S,
    Call,
    Channel,
    ChannelPlan,
    P25State,
    Patch,
    Site,
    Talkgroup,
    Tsbk,
)
from bettersdr.ui.levels import Level
from bettersdr.ui.widgets import signalcard, trunkcard
from tests import synth_p25 as synth

CONTROL_HZ = 851_012_500
SLOTTED = Channel(number=0x2000 | 395, frequency_hz=853_475_000, slot=1, tdma=True)
UNPLANNED = Channel(number=0x2000 | 395, frequency_hz=None, slot=None, tdma=False)


def call(
    talkgroup: int | None = 3101,
    *,
    target: int | None = None,
    source: int | None = 1010166,
    channel: Channel = SLOTTED,
    encrypted: bool | None = False,
    emergency: bool = False,
    priority: int = 4,
    started: float = 10.0,
    updated: float = 24.0,
) -> Call:
    return Call(
        talkgroup,
        target,
        source,
        channel,
        encrypted,
        emergency,
        priority,
        started,
        updated,
    )


def group(
    talkgroup: int = 3101,
    *,
    calls: int = 3,
    last_heard: float = 30.0,
    seconds: float = 65.0,
    encrypted_calls: int = 0,
    clear_calls: int = 3,
    last_source: int | None = 1010166,
    in_call: bool = False,
) -> Talkgroup:
    return Talkgroup(
        talkgroup,
        calls,
        1.0,
        last_heard,
        seconds,
        encrypted_calls,
        clear_calls,
        last_source,
        in_call,
    )


def system(**changes) -> P25State:
    """A system the decoder has identified, from the synthetic messages."""
    decoder = p25.P25Decoder()
    for when, block in enumerate(
        (
            synth.iden_up(0, 851_006_250, 6_250, -45_000_000),
            synth.iden_up_tdma(2, 851_012_500, 12_500),
            synth.network_status(0xA1B2C, 0x1F4, 1),
            synth.rfss_status(0x1F4, 1, 5, 1),
        )
    ):
        decoder.feed(Tsbk.from_bytes(block, float(when), 0x293))
    state = decoder.snapshot(40.0, frames=500, bad=25, last_frame=39.9)
    return replace(state, **{"messages": 475, **changes})


def update(state: P25State, listening_hz: int = CONTROL_HZ, hops: int = 0):
    return TrunkUpdate(state, CONTROL_HZ, listening_hz, hops)


# -- numbers ---------------------------------------------------------------------


def test_a_channel_is_written_to_the_raster_it_sits_on():
    """Four decimals would call 769.35625 769.3563, which no list contains."""
    assert trunkcard.mhz(769_356_250) == "769.35625 MHz"
    assert trunkcard.mhz(851_012_500) == "851.01250 MHz"
    assert trunkcard.mhz(None) == ""


def test_a_duration_is_said_the_way_people_say_it():
    assert trunkcard.duration_text(0.4) == "a moment"
    assert trunkcard.duration_text(12.2) == "12 s"
    assert trunkcard.duration_text(65.0) == "1 min 5 s"


def test_a_total_is_minutes_and_seconds():
    assert trunkcard.clock_text(245.0) == "4:05"
    assert trunkcard.clock_text(0.0) == "0:00"
    assert trunkcard.clock_text(-3.0) == "0:00"


def test_a_channel_number_is_its_plan_and_its_place_in_it():
    assert trunkcard.channel_number(0x2000 | 395) == "2-395"


# -- a call ----------------------------------------------------------------------


def test_a_talkgroup_is_its_number_until_somebody_names_it():
    """Nothing on the air carries a name, so the number is the honest answer."""
    assert trunkcard.talkgroup_name(3101) == "Talkgroup 3101"
    assert trunkcard.talkgroup_name(3101, {3101: "Fire Dispatch"}) == "Fire Dispatch"
    assert trunkcard.talkgroup_name(3101, {3101: ""}) == "Talkgroup 3101"


def test_a_named_talkgroup_keeps_its_number_where_somebody_compares_lists():
    names = {3101: "Fire Dispatch"}
    assert trunkcard.talkgroup_name(3101, names, number=True) == "Fire Dispatch (3101)"
    # A number with no name is already the number: not said twice.
    assert trunkcard.talkgroup_name(3102, names, number=True) == "Talkgroup 3102"
    assert trunkcard.call_title(call(3101), names, number=True) == "Fire Dispatch (3101)"
    row = trunkcard.heard_row(group(3101), 40.0, names=names, number=True)
    assert row[0] == "Fire Dispatch (3101)"
    assert trunkcard.heard_row(group(3101), 40.0, names=names)[0] == "Fire Dispatch"
    # Unnamed, it is the number under the column's own heading.
    assert trunkcard.heard_row(group(205), 40.0, names=names)[0] == "205"


def test_naming_says_where_names_come_from_and_how_to_undo_one():
    first = trunkcard.name_prompt(3101)
    assert "Talkgroup 3101" in first and "RadioReference" in first
    assert "keep showing its number" in first
    assert "show its number again" in trunkcard.name_prompt(3101, "Fire Dispatch")


def test_the_count_of_names_waits_for_the_system_to_say_who_it_is():
    assert trunkcard.names_text(None, 5) == ""
    assert trunkcard.names_text("P25 A1B2C-1F4", 0).startswith("No talkgroups named")
    assert trunkcard.names_text("P25 A1B2C-1F4", 1) == "1 talkgroup named on this system."
    assert trunkcard.names_text("P25 A1B2C-1F4", 12).startswith("12 talkgroups")


def test_an_import_says_what_it_took_or_why_it_took_nothing():
    assert trunkcard.import_text(1, "rr.csv") == "Took 1 name from rr.csv."
    assert trunkcard.import_text(143, "rr.csv") == "Took 143 names from rr.csv."
    nothing = trunkcard.import_text(0, "notes.txt")
    assert "notes.txt" in nothing and "numbers" in nothing


def test_the_listening_screens_notice_names_the_system_and_who_is_talking():
    from bettersdr.ui.widgets import trunknotice

    state = replace(system(), calls=(call(3101), call(3102)))
    assert trunknotice.system_line(state, Level.STANDARD).startswith(
        "P25 Phase II system 1F4"
    )
    assert trunknotice.system_line(state, Level.SIMPLE).startswith(
        "A digital trunked radio system"
    )
    standard = trunknotice.activity_line(state, Level.STANDARD)
    assert standard == "2 calls in progress   ·   95% of messages read whole"
    assert trunknotice.activity_line(state, Level.SIMPLE) == "2 calls in progress"
    quiet = replace(state, calls=())
    assert trunknotice.activity_line(quiet, Level.SIMPLE).startswith("Nobody talking")


def test_the_notice_says_little_until_the_channel_has_been_read():
    """Recognised from frame headers alone: not one message read yet."""
    from bettersdr.ui.widgets import trunknotice

    fresh = P25State(nac=0x293)
    reading = trunknotice.system_line(fresh, Level.STANDARD)
    assert reading == "Reading who the system is..."
    assert trunknotice.activity_line(fresh, Level.STANDARD) == ""


def test_a_private_call_is_titled_by_who_it_is_to():
    private = call(None, target=1234567)

    assert trunkcard.call_title(private) == "Private call to radio 1234567"
    assert trunkcard.call_title(call(None, target=None)) == "Private call"
    assert trunkcard.call_title(call(911), {911: "Countywide"}) == "Countywide"


def test_clear_or_encrypted_is_only_badged_once_the_system_has_said():
    """An update repeating a call does not carry its options.

    A call first heard through an update has no stated protection, and a
    badge guessed from nothing is a badge that is sometimes wrong.
    """
    assert trunkcard.call_badges(call(encrypted=None), Level.SIMPLE) == ()
    assert trunkcard.call_badges(call(encrypted=True), Level.SIMPLE) == ("ENCRYPTED",)
    assert trunkcard.call_badges(call(encrypted=False), Level.SIMPLE) == ("CLEAR",)


def test_an_emergency_leads_the_badges():
    badges = trunkcard.call_badges(call(emergency=True), Level.EXPERT)

    assert badges == ("EMERGENCY", "CLEAR", "PHASE II")


def test_the_phase_is_shown_from_standard_and_only_where_it_is_known():
    assert "PHASE II" not in trunkcard.call_badges(call(), Level.SIMPLE)
    assert "PHASE II" in trunkcard.call_badges(call(), Level.STANDARD)
    # Without the plan the channel could be either.
    unknown = trunkcard.call_badges(call(channel=UNPLANNED), Level.EXPERT)
    assert not any(badge.startswith("PHASE") for badge in unknown)
    fdma = Channel(0x1000 | 12, 851_087_500, None, False)
    assert "PHASE I" in trunkcard.call_badges(call(channel=fdma), Level.STANDARD)


def test_every_badge_a_call_can_carry_fits_the_card():
    """The card relabels three slots rather than rebuilding them."""
    worst = call(encrypted=True, emergency=True)

    badges = trunkcard.call_badges(worst, Level.EXPERT)

    assert len(badges) <= 3
    assert set(badges) <= set(trunkcard._BADGE_COLOURS)


def test_a_slot_is_counted_from_one_on_screen():
    """The decoder numbers slots from zero; nobody says "slot zero"."""
    assert trunkcard.channel_text(SLOTTED, Level.STANDARD) == "853.47500 MHz, slot 2"


def test_a_channel_with_no_plan_yet_is_named_by_its_number():
    assert trunkcard.channel_text(UNPLANNED, Level.STANDARD) == "channel 2-395"


def test_expert_sees_the_channel_number_the_system_used():
    text = trunkcard.channel_text(SLOTTED, Level.EXPERT)

    assert text == "853.47500 MHz, slot 2 (channel 2-395)"


def test_simple_is_told_how_long_and_nothing_else():
    assert trunkcard.call_detail(call(), Level.SIMPLE) == "Talking for 14 s"


def test_standard_is_told_who_and_where():
    detail = trunkcard.call_detail(call(), Level.STANDARD)

    assert detail.startswith("From radio 1010166 on 853.47500 MHz, slot 2")
    assert detail.endswith("talking for 14 s")
    assert "priority" not in detail


def test_a_call_with_no_source_still_says_where():
    detail = trunkcard.call_detail(call(source=None), Level.STANDARD)

    assert detail.startswith("On 853.47500 MHz")
    assert "radio" not in detail


def test_expert_is_told_the_priority():
    assert trunkcard.call_detail(call(), Level.EXPERT).endswith("priority 4")


def test_a_call_says_why_it_is_silent():
    """A screen that lists calls and plays none of them has to say so."""
    assert "key" in trunkcard.silent_reason(call(encrypted=True))
    assert "Set up voice" in trunkcard.silent_reason(call(encrypted=False))
    # Not known to be encrypted is not called encrypted.
    assert "key" not in trunkcard.silent_reason(call(encrypted=None))
    # Once the decoder is in, what is missing is the user's word.
    assert "Play calls" in trunkcard.silent_reason(
        call(), follow.WHY_OFF, installed=True
    )


def test_every_reason_the_follower_gives_has_its_own_words():
    """One sentence per reason, and none of them the fallback by accident."""
    reasons = [
        getattr(follow, name) for name in dir(follow) if name.startswith("WHY_")
    ]
    said = {
        reason: trunkcard.silent_reason(call(), reason, installed=True)
        for reason in reasons
    }
    assert len(set(said.values())) == len(reasons)
    assert said[follow.WHY_PLAYING] == "Playing now."
    # Said on every card but the playing one, so one short line.
    assert said[follow.WHY_BUSY] == "Waiting: the radio plays one call at a time."
    assert "private" in said[follow.WHY_PRIVATE].lower()


def test_a_call_already_tried_says_how_it_went():
    tried = follow.WHY_TRIED
    ended = follow.Outcome(3101, follow.ENDED, 12.0, 30.0)
    silent = follow.Outcome(3101, follow.NO_VOICE, 0.0, 30.0)
    other = follow.Outcome(999, follow.ENDED, 12.0, 30.0)
    assert trunkcard.silent_reason(call(), tried, True, ended) == "Just finished."
    said = trunkcard.silent_reason(call(), tried, True, silent)
    assert "nothing could be heard" in said
    assert trunkcard.silent_reason(call(), tried, True, other) == "Already tried."


# -- talking now, over time -------------------------------------------------------


def _drawn(shown) -> list[tuple[int | None, bool]]:
    return [(c.talkgroup, ended) for c, ended in shown]


def test_a_call_that_ends_stays_a_moment_marked_ended():
    """Most calls are a few seconds long; one that vanished as it ended was
    gone before anybody had read whose it was."""
    linger = trunkcard.CallLinger()
    assert _drawn(linger.update([call(3101)], now=0.0)) == [(3101, False)]
    assert _drawn(linger.update([], now=0.2)) == [(3101, True)]
    just_before = 0.2 + trunkcard.LINGER_S - 0.01
    assert _drawn(linger.update([], now=just_before)) == [(3101, True)]
    assert linger.update([], now=0.2 + trunkcard.LINGER_S) == ()


def test_a_card_keeps_the_newest_picture_of_its_call():
    """What lingers is the call as it was last seen, its full talk time."""
    linger = trunkcard.CallLinger()
    linger.update([call(3101, updated=12.0)], now=0.0)
    linger.update([call(3101, updated=16.0)], now=0.2)
    (lingering, ended), = linger.update([], now=0.4)
    assert ended and lingering.duration == 6.0


def test_a_talkgroup_that_talks_again_is_the_same_card_in_the_same_place():
    """One conversation is a string of short calls on one talkgroup: it reads
    as one card going quiet and lighting up again, not as cards swapping."""
    linger = trunkcard.CallLinger()
    linger.update([call(1, started=1.0), call(2, started=2.0)], now=0.0)
    assert _drawn(linger.update([call(2, started=2.0)], now=0.5)) == [
        (1, True),
        (2, False),
    ]
    # Talkgroup 1 answers: a new grant, so a later start than talkgroup 2's.
    again = [call(2, started=2.0), call(1, started=3.0)]
    assert _drawn(linger.update(again, now=1.0)) == [(1, False), (2, False)]


def test_a_new_call_joins_at_the_bottom_even_while_another_lingers():
    linger = trunkcard.CallLinger()
    linger.update([call(1, started=1.0)], now=0.0)
    linger.update([], now=0.5)
    shown = linger.update([call(7, started=5.0)], now=1.0)
    assert _drawn(shown) == [(1, True), (7, False)]
    # And when the lingering one goes, the rest close up in the same order.
    later = linger.update([call(7, started=5.0)], now=0.5 + trunkcard.LINGER_S)
    assert _drawn(later) == [(7, False)]


def test_a_private_call_lingers_by_its_own_key():
    linger = trunkcard.CallLinger()
    private = call(None, target=4242)
    linger.update([private, call(4242)], now=0.0)
    shown = linger.update([call(4242)], now=0.5)
    assert [(c.key, ended) for c, ended in shown] == [
        (("private", 4242), True),
        (("group", 4242), False),
    ]


def test_clearing_forgets_every_card():
    linger = trunkcard.CallLinger()
    linger.update([call(1)], now=0.0)
    linger.update([], now=0.2)
    linger.clear()
    assert linger.update([], now=0.3) == ()


def test_the_linger_runs_on_its_own_clock():
    """A stopped session stops the receiver's clock, so it cannot be that one."""
    moments = iter([0.0, 0.5, 0.5 + trunkcard.LINGER_S])
    linger = trunkcard.CallLinger(clock=lambda: next(moments))
    linger.update([call(1)])
    assert _drawn(linger.update([])) == [(1, True)]
    assert linger.update([]) == ()


def test_an_ended_call_is_said_in_the_past_tense():
    assert trunkcard.call_detail(call(), Level.SIMPLE, ended=True) == (
        "Talked for 14 s"
    )
    standard = trunkcard.call_detail(call(), Level.STANDARD, ended=True)
    assert standard.endswith("talked for 14 s")
    assert "talking" not in standard


def test_an_ended_card_says_how_its_own_call_went():
    """A call the radio went to keeps saying how that turned out, in the same
    words it used a moment before it ended; any other just says it ended."""
    played = follow.Outcome(3101, follow.ENDED, 12.0, 23.5)
    assert trunkcard.ended_reason(call(), played) == "Just finished."
    silent = follow.Outcome(3101, follow.NO_VOICE, 0.0, 23.5)
    assert "nothing could be heard" in trunkcard.ended_reason(call(), silent)
    assert trunkcard.ended_reason(call()) == trunkcard.ENDED_TEXT
    # Another talkgroup's outcome, or one from before this call began.
    other = follow.Outcome(999, follow.ENDED, 12.0, 23.5)
    assert trunkcard.ended_reason(call(), other) == trunkcard.ENDED_TEXT
    earlier = follow.Outcome(3101, follow.ENDED, 3.0, 8.0)
    assert trunkcard.ended_reason(call(started=10.0), earlier) == trunkcard.ENDED_TEXT
    # Left by the user's own choice is not a way a call went.
    skipped = follow.Outcome(3101, follow.SKIPPED, 2.0, 23.5)
    assert trunkcard.ended_reason(call(), skipped) == trunkcard.ENDED_TEXT


def test_how_a_call_ended_is_said():
    said = trunkcard.outcome_text
    assert said(follow.Outcome(3101, follow.ENDED, 12.4, 30.0)) == (
        "Talkgroup 3101 finished after 12 s."
    )
    assert "encrypted" in said(follow.Outcome(3101, follow.NO_VOICE, 0.0, 30.0))
    assert "turned out to be encrypted" in said(
        follow.Outcome(3101, follow.ENCRYPTED, 0.0, 30.0)
    )
    # Leaving because the user turned calls off needs no sentence.
    assert said(follow.Outcome(3101, follow.STOPPED, 3.0, 30.0)) == ""


# -- the voice controls -----------------------------------------------------------

RELEASE = plugins.Release(
    version="2.14.1",
    tag="v2.14.1",
    asset="dsd-neo-msvc-x86_64-native-v2.14.1.zip",
    url="https://example.invalid/x.zip",
    size=9_058_618,
    sha256="0" * 64,
    unpacked_bytes=20_778_005,
    files=131,
)
INSTALLED = plugins.Installed("2.14.1", Path("C:/p/v2.14.1"), Path("C:/p/v2.14.1/x.exe"))


def test_the_confirmation_says_everything_before_anything_is_fetched():
    """The version, the download, the room, the place, and whose it is."""
    prompt = trunkcard.install_prompt(RELEASE, Path("C:/Users/x/plugins/dsd-neo"))
    assert "dsd-neo 2.14.1" in prompt
    assert "9.1 MB" in prompt
    assert "20.8 MB in 131 files" in prompt
    assert str(Path("C:/Users/x/plugins/dsd-neo")) in prompt
    assert "github.com/arancormonk/dsd-neo" in prompt
    assert "GNU General Public License" in prompt
    assert "other people" in prompt
    assert "may refuse to run it" in prompt
    # And never with advice about Windows' own protection.
    assert "turn off" not in prompt.lower()


def test_the_confirmation_guesses_the_room_when_the_zip_would_not_say():
    prompt = trunkcard.install_prompt(
        replace(RELEASE, unpacked_bytes=None, files=None), Path("C:/p")
    )
    assert "about 27.2 MB" in prompt


def _voice(update=None, receiving=True, stage="idle", installed=INSTALLED, **more):
    install = plugins.InstallState(stage=stage, installed=installed, **more)
    return trunkcard.voice_text(update, receiving, install)


def test_the_voice_line_offers_the_decoder_until_it_is_installed():
    assert "Set up voice" in _voice(installed=None)
    assert "not included" in _voice(installed=None)


def test_the_voice_line_follows_the_install():
    assert "GitHub" in _voice(stage="checking", installed=None)
    assert _voice(
        stage="installing", installed=None, step="download", done=4_100_000,
        total=9_058_618,
    ) == "Downloading the voice decoder: 4.1 of 9.1 MB..."
    assert "80 of 131" in _voice(
        stage="installing", installed=None, step="unpack", done=80, total=131
    )
    assert _voice(stage="failed", installed=None, message="No.") == "No."


def test_a_decoder_windows_will_not_run_is_said_after_installing():
    refused = plugins.blocked_remedy("dsd-neo.exe")
    assert _voice(stage="done", message=refused) == refused


def _update(**fields) -> TrunkUpdate:
    return TrunkUpdate(state=P25State(), requested_hz=CONTROL_HZ,
                       listening_hz=CONTROL_HZ, **fields)


def test_the_voice_line_says_what_is_playing_and_what_is_not():
    on = follow.FollowPrefs(enabled=True)
    assert "Press Play calls" in _voice(_update())
    target = follow.Target(3101, 853_475_000, 1, True, 0x2000 | 395, 10.0)
    playing = _voice(_update(prefs=on, following=target))
    assert playing.startswith("Playing Talkgroup 3101 on 853.47500 MHz.")
    assert _voice(_update(prefs=on)) == "Waiting for somebody to talk."
    held = _voice(_update(prefs=follow.FollowPrefs(True, held=202)))
    assert held == "Waiting for Talkgroup 202 to talk."
    ended = _voice(
        _update(prefs=on, outcome=follow.Outcome(3101, follow.ENDED, 4.0, 1.0))
    )
    assert ended.endswith("Talkgroup 3101 finished after 4 s.")
    assert "Press Listen" in _voice(_update(prefs=on), receiving=False)
    error = _voice(_update(prefs=on, voice_error="It stopped."))
    assert error == "It stopped."


def test_a_hold_is_said_for_as_long_as_it_stands():
    """The card that set a hold goes with its call; the hold does not.

    So the page says what is held and skipped on a line of its own - the
    one place left to undo it from once the talkgroup has stopped talking.
    """
    said = trunkcard.choices_text
    assert said(follow.FollowPrefs(True)) == ""
    held = said(follow.FollowPrefs(True, held=202))
    assert held == "Holding Talkgroup 202: only its calls are played."
    one = said(follow.FollowPrefs(True, skipped=frozenset({7})))
    assert one == "Skipping Talkgroup 7."
    both = said(follow.FollowPrefs(True, held=202, skipped=frozenset({7})))
    assert both.startswith("Holding Talkgroup 202") and "Skipping Talkgroup 7." in both
    # Named in number order, and counted once there are too many to name.
    many = said(follow.FollowPrefs(True, skipped=frozenset({9, 1, 5, 3, 7, 11})))
    assert many == (
        "Skipping 6 talkgroups: Talkgroup 1, Talkgroup 3, Talkgroup 5, "
        "Talkgroup 7 and 2 more."
    )
    # A name somebody gave it, where there is one.
    named = said(follow.FollowPrefs(True, held=202), {202: "Fire Dispatch"})
    assert "Fire Dispatch" in named


def test_the_hold_and_the_skips_are_each_said_beside_their_own_button():
    """The page gives each half a row of its own, with the button that undoes it."""
    prefs = follow.FollowPrefs(True, held=202, skipped=frozenset({7}))
    assert trunkcard.held_text(prefs) == (
        "Holding Talkgroup 202: only its calls are played."
    )
    assert trunkcard.skipped_text(prefs) == "Skipping Talkgroup 7."
    assert trunkcard.held_text(follow.FollowPrefs(True)) == ""
    assert trunkcard.skipped_text(follow.FollowPrefs(True)) == ""


def test_a_call_silenced_by_a_hold_says_which_and_how_to_let_it_go():
    reason = trunkcard.silent_reason(call(), follow.WHY_HELD_OTHER, True, held=202)
    assert "holding Talkgroup 202" in reason
    assert "Stop holding" in reason
    # Without knowing which, it still says why.
    assert "another talkgroup" in trunkcard.silent_reason(
        call(), follow.WHY_HELD_OTHER, True
    )


def test_a_talkgroup_can_be_typed_in_the_way_a_listing_gives_it():
    """Decimal, as the DEC column of a published list and every card write it."""
    typed = trunkcard.typed_talkgroup
    assert typed("3101") == 3101
    assert typed("  3101 ") == 3101
    assert typed("1") == 1
    assert typed(str(trunkcard.MAX_TALKGROUP)) == trunkcard.MAX_TALKGROUP
    for not_one in ("", "   ", "0", "65536", "0C1D", "31.01", "-5", "٣١٠١", "²"):
        assert typed(not_one) is None, not_one


def test_the_hold_is_shown_in_the_field_it_is_typed_in():
    """A hold, however it was set, is its number lit in the field with Stop
    holding beside it - which is all a separate line under it used to say."""
    state = trunkcard.hold_state
    nothing = state("", None)
    assert (nothing.caption, nothing.button) == ("Hold a talkgroup:", "Hold")
    assert not nothing.enabled and not nothing.lit and not nothing.stops
    typed = state("4501", None)
    assert typed.button == "Hold" and typed.enabled and not typed.stops
    held = state("205", 205)
    assert (held.caption, held.button) == ("Holding talkgroup:", "Stop holding")
    assert held.enabled and held.lit and held.stops
    # Another number typed over a hold offers to hold that one instead.
    switch = state("4501", 205)
    assert switch.button == "Hold" and switch.enabled
    assert not switch.lit and not switch.stops
    # And something that is not a talkgroup offers nothing, held or not.
    for text in ("", "0", "99999"):
        assert not state(text, 205).enabled, text
    # Let go, the number stays: holding it again is one press.
    after = state("205", None)
    assert after.button == "Hold" and after.enabled and not after.lit


def test_a_held_talkgroup_this_site_has_not_heard_says_why_it_may_be_quiet():
    """A number typed in from a published list is the usual way to hold a
    talkgroup nobody here has heard - and the usual reason it stays silent is
    that this site is not carrying it."""
    held = follow.FollowPrefs(True, held=202)
    reading = system()
    assert reading.locked and not reading.talkgroups
    quiet = _voice(replace(update(reading), prefs=held))
    assert quiet.startswith("Waiting for Talkgroup 202 to talk.")
    assert "not been heard on this site" in quiet
    # Heard already: nothing to explain.
    heard = replace(reading, talkgroups=(group(202),))
    assert _voice(replace(update(heard), prefs=held)) == (
        "Waiting for Talkgroup 202 to talk."
    )
    # Not reading yet: too early to say anything about the site.
    assert _voice(_update(prefs=held)) == "Waiting for Talkgroup 202 to talk."


def test_the_pages_own_choice_is_newer_than_the_engines_echo():
    """With no session running nothing is published, so the last update says
    calls are off however long ago Play calls was pressed."""
    on = follow.FollowPrefs(enabled=True)
    install = plugins.InstallState(installed=INSTALLED)
    said = trunkcard.voice_text(_update(), False, install, prefs=on)
    assert "Press Listen" in said


def test_a_muted_radio_is_said_while_calls_play():
    on = follow.FollowPrefs(enabled=True)
    install = plugins.InstallState(installed=INSTALLED)
    said = trunkcard.voice_text(_update(prefs=on), True, install, muted=True)
    # The Mute box left the listening screen's column in the redesign; the
    # bar's speaker is where the sound is turned back on, on every page.
    assert "speaker at the bottom of the window" in said
    assert "Listen screen" not in said


def test_the_decoder_is_named_from_standard_and_its_workings_at_expert():
    install = plugins.InstallState(installed=INSTALLED)
    voice = p25voice.VoiceState(running=True, connected=True, api=False,
                                audio_seconds=42.0)
    assert trunkcard.decoder_text(install, voice, Level.SIMPLE) == ""
    assert trunkcard.decoder_text(install, voice, Level.STANDARD) == (
        "Voice decoder: dsd-neo 2.14.1"
    )
    expert = trunkcard.decoder_text(install, voice, Level.EXPERT)
    assert "running, receiving, no control link, 42 s of audio" in expert
    assert trunkcard.decoder_text(plugins.InstallState(), voice, Level.EXPERT) == ""
    assert trunkcard.decoder_text(install, None, Level.EXPERT).endswith("not running")


# -- the system ------------------------------------------------------------------


def test_nothing_is_said_about_a_system_before_a_frame_of_it():
    assert trunkcard.system_title(P25State(), Level.EXPERT) == ""


def test_simple_gets_a_sentence_and_no_numbers():
    title = trunkcard.system_title(system(vendor="Motorola"), Level.SIMPLE)

    assert title == "A digital trunked radio system, built by Motorola"


def test_standard_gets_the_system_and_the_site():
    title = trunkcard.system_title(system(vendor="Motorola"), Level.STANDARD)

    assert title.startswith("P25 Phase II system 1F4")
    assert "site 1-5" in title
    assert "WACN" not in title
    assert "NAC" not in title


def test_expert_gets_the_network_and_the_access_code():
    title = trunkcard.system_title(system(), Level.EXPERT)

    assert "WACN A1B2C" in title
    assert "NAC 293" in title


def test_the_phase_is_only_claimed_once_a_plan_has_been_heard():
    title = trunkcard.system_title(system(plans=()), Level.STANDARD)

    assert title.startswith("P25 system 1F4")


# -- the status line -------------------------------------------------------------


def test_a_session_that_has_read_nothing_is_looking():
    state = P25State(seconds=1.0)

    text = trunkcard.status_text(update(state), True, Level.SIMPLE)

    assert text.startswith("Looking for the control channel on 851.01250 MHz")


def test_a_frequency_that_never_decodes_is_said_not_to_be_a_control_channel():
    state = P25State(seconds=ACQUIRE_S + 1.0)

    text = trunkcard.status_text(update(state), True, Level.SIMPLE)

    assert "sounds like the control channel" in text
    assert "not one" in text


def test_reading_shows_how_much_arrives_whole_from_standard():
    simple = trunkcard.status_text(update(system()), True, Level.SIMPLE)
    standard = trunkcard.status_text(update(system()), True, Level.STANDARD)
    expert = trunkcard.status_text(update(system()), True, Level.EXPERT)

    assert simple == "Reading the control channel on 851.01250 MHz"
    assert "95% of messages read whole" in standard
    assert "unreadable" not in standard
    assert "25 unreadable" in expert


def test_reading_a_standby_says_so():
    """The box says one frequency and the radio is on another: explain it."""
    standby = update(system(), 852_881_250, hops=1)

    text = trunkcard.status_text(standby, True, Level.SIMPLE)

    assert "852.88125 MHz" in text
    assert "standby" in text


def test_a_lost_channel_says_what_happens_next():
    lost = system(last_frame=30.0)
    assert not lost.locked

    waiting = trunkcard.status_text(
        update(replace(lost, secondary_hz=(852_881_250,))),
        True,
        Level.SIMPLE,
    )
    trying = trunkcard.status_text(update(lost, 852_881_250, hops=1), True, Level.SIMPLE)
    alone = trunkcard.status_text(update(lost), True, Level.SIMPLE)

    assert "standby" in waiting and "in a moment" in waiting
    assert trying.startswith("Lost the control channel. Trying 852.88125 MHz")
    assert "has not named a standby" in alone


def test_a_call_being_played_is_not_a_lost_control_channel():
    """With the radio away on a call nothing is read, so two seconds in the
    receiver stops calling itself locked - and the line said the control
    channel had been lost while a call played normally. The hunt waits for
    the call, so nothing had been."""
    away = system(last_frame=30.0)
    assert not away.locked
    target = follow.Target(3101, 853_475_000, 1, True, 0x2000 | 395, 10.0)
    playing = replace(
        update(replace(away, secondary_hz=(852_881_250,))), following=target
    )
    for level in Level:
        text = trunkcard.status_text(playing, True, level)
        assert text == trunkcard.AWAY
        assert "Lost" not in text
    # Back from it, before the channel is heard again, is not lost either.
    back = replace(update(replace(away, secondary_hz=(852_881_250,))), regaining=True)
    text = trunkcard.status_text(back, True, Level.STANDARD)
    assert text.startswith("Back from the call.") and "Lost" not in text
    # Once heard it reads as ever, the flag or no.
    assert trunkcard.status_text(
        replace(update(system()), regaining=True), True, Level.SIMPLE
    ).startswith("Reading the control channel")
    # Stopped is still stopped, whatever was playing when it stopped.
    stopped = trunkcard.status_text(replace(update(system()), following=target), False,
                                    Level.SIMPLE)
    assert stopped.startswith("Stopped.")


def test_a_stopped_session_says_where_it_last_read():
    text = trunkcard.status_text(update(system()), False, Level.SIMPLE)

    assert text == "Stopped. Last read on 851.01250 MHz."
    assert trunkcard.status_text(update(P25State()), False, Level.SIMPLE) == ""
    assert trunkcard.status_text(None, False, Level.SIMPLE) == ""


def test_an_empty_call_list_says_why_it_is_empty():
    """Before the first session the page is its explanation, so a list with
    no session behind it has been stopped."""
    assert trunkcard.talking_placeholder(None, False) == trunkcard.STOPPED
    assert trunkcard.talking_placeholder(update(P25State()), True) == trunkcard.WAITING
    assert trunkcard.talking_placeholder(update(system()), True) == trunkcard.QUIET


def test_the_explanation_says_where_control_channels_are_found():
    # By the name of the chip that sweeps them, which the band plan carries,
    # and the name of the button a recognised one carries...
    standard = " ".join(trunkcard.intro_paragraphs(Level.STANDARD))
    assert "Trunked Radio" in standard
    assert signalcard.OPEN_SYSTEM in standard
    assert "RadioReference" in standard
    # ...but only where the chip is: Discover offers it from Standard.
    simple = " ".join(trunkcard.intro_paragraphs(Level.SIMPLE))
    assert "RadioReference" in simple
    assert "Trunked Radio" not in simple and signalcard.OPEN_SYSTEM not in simple
    assert "goes quiet" in simple


def test_waiting_for_the_radio_says_what_for_and_where_it_will_go():
    """Open system arrives while the sweep that found the channel is stopping."""
    scan = trunkcard.waiting_text(854_487_500, scanning=True, monitoring=False)
    assert "scan on the Discover screen" in scan
    assert "854.48750 MHz" in scan
    watch = trunkcard.waiting_text(854_487_500, scanning=False, monitoring=True)
    assert "Monitor" in watch
    aircraft = trunkcard.waiting_text(854_487_500, scanning=False, monitoring=False)
    assert "Aircraft" in aircraft


# -- systems read before ----------------------------------------------------------


def test_a_system_is_remembered_once_it_has_said_who_it_is():
    """A frequency that never read as a control channel is not offered back."""
    assert trunkcard.recent_entry(854_487_500, P25State()) is None
    entry = trunkcard.recent_entry(
        854_487_500, system(vendor="Motorola", rfss=1, site=27)
    )
    assert entry == trunkcard.RecentSystem(854_487_500, "Motorola", "1F4", "1-27")
    same = trunkcard.recent_entry(769_356_250, system(rfss=9, site=9, vendor=None))
    assert same.site == "9" and same.vendor == ""


def test_a_remembered_system_reads_at_the_level_it_is_read_at():
    entry = trunkcard.RecentSystem(854_487_500, "Motorola", "3AB", "1-27")
    assert trunkcard.recent_name(entry, Level.SIMPLE) == "Motorola system, site 1-27"
    assert trunkcard.recent_name(entry, Level.STANDARD) == (
        "Motorola system 3AB, site 1-27"
    )
    assert trunkcard.recent_text(entry, Level.SIMPLE).startswith("854.48750 MHz")
    bare = trunkcard.RecentSystem(769_356_250)
    assert trunkcard.recent_name(bare, Level.EXPERT) == "Trunked system"


def test_reading_a_system_again_moves_it_to_the_top_and_the_list_is_kept_short():
    one, two = trunkcard.RecentSystem(1), trunkcard.RecentSystem(2)
    listed = trunkcard.remember((one, two), trunkcard.RecentSystem(2, "Motorola"))
    assert [e.hz for e in listed] == [2, 1]
    assert listed[0].vendor == "Motorola"
    many: tuple = ()
    for hz in range(1, 20):
        many = trunkcard.remember(many, trunkcard.RecentSystem(hz))
    assert len(many) == trunkcard.RECENT_LIMIT
    assert many[0].hz == 19


def test_the_remembered_list_survives_a_settings_file_somebody_edited():
    entries = (
        trunkcard.RecentSystem(854_487_500, "Motorola", "3AB", "1-27"),
        trunkcard.RecentSystem(769_356_250),
    )
    stored = trunkcard.recent_to_setting(entries)
    assert trunkcard.recent_from_setting(stored) == entries
    junk = [{"hz": "x"}, "text", {"hz": -5}, {"vendor": "no frequency"},
            {"hz": 769_356_250}, {"hz": 769_356_250, "vendor": "twice"}]
    assert trunkcard.recent_from_setting(junk) == (trunkcard.RecentSystem(769_356_250),)
    for nothing in (None, "", {}, 12):
        assert trunkcard.recent_from_setting(nothing) == ()


# -- what the system says about itself -------------------------------------------


def test_a_neighbour_on_this_system_is_a_site():
    site = Site(0x1F4, 1, 4, 854_631_250, 3.0)

    assert trunkcard.site_text(site, system()) == "Site 1-4   ·   854.63125 MHz"


def test_a_neighbour_on_another_system_says_which():
    site = Site(0x2A1, 2, 3, 855_381_250, 3.0)

    assert trunkcard.site_text(site, system()).startswith("Site 2-3 on system 2A1")


def test_a_site_numbered_the_same_twice_is_numbered_once():
    """"Site 12-12" says one number twice to somebody who cannot know why.

    It is how the 700 MHz system here numbers every site it names.
    """
    assert trunkcard.site_number(12, 12) == "12"
    assert trunkcard.site_number(2, 12) == "2-12"
    site = Site(0x1F4, 12, 12, 854_631_250, 3.0)
    assert trunkcard.site_text(site, system()) == "Site 12   ·   854.63125 MHz"
    title = trunkcard.system_title(system(rfss=9, site=9), Level.STANDARD)
    assert "site 9" in title and "9-9" not in title


def test_the_neighbours_say_what_a_site_is_and_which_is_being_read():
    """The list's own heading answers the question the first look at it asked."""
    intro = trunkcard.sites_intro(system(rfss=9, site=9))
    assert intro.startswith("You are reading site 9.")
    assert "control channel of its own" in intro
    assert "Go there" in intro
    # Before the system has named its own site, it still says what they are.
    unnamed = trunkcard.sites_intro(system(rfss=None, site=None))
    assert "You are reading" not in unnamed and "Go there" in unnamed


def test_a_neighbour_whose_plan_is_unknown_says_so():
    site = Site(0x1F4, 1, 6, None, 3.0)

    assert "not known yet" in trunkcard.site_text(site, system())


def test_a_patch_names_both_sides():
    text = trunkcard.patch_text(Patch(3201, (3202, 1501), 20.0), {1501: "Mutual Aid"})

    assert text == "Talkgroup 3201 is joined to Talkgroup 3202, Mutual Aid"


def test_a_plan_says_how_a_number_becomes_a_frequency():
    fdma = trunkcard.plan_text(ChannelPlan(0, 851_006_250, 6_250, 12_500, -45_000_000))
    tdma = trunkcard.plan_text(ChannelPlan(2, 851_012_500, 12_500, 12_500, 0, slots=2))

    assert fdma == (
        "Plan 0: from 851.00625 MHz in 6.25 kHz steps, 12.5 kHz wide; "
        "radios transmit 45 MHz lower"
    )
    assert tdma.endswith("2 time slots to a carrier")
    assert "transmit" not in tdma


def test_a_log_line_is_fixed_width_so_the_columns_line_up():
    grant = Tsbk.from_bytes(synth.grant(0x2000 | 395, 3101, 1010166), 12.5, 0x293)
    other = Tsbk.from_bytes(synth.network_status(0xA1B2C, 0x1F4, 1), 3.0, 0x293)

    first, second = trunkcard.log_line(grant), trunkcard.log_line(other)

    assert "GRP_V_CH_GRANT" in first
    assert len(first) == len(second)
    assert first.index(" 00 ") == second.index(" 00 ")


# -- the ledger ------------------------------------------------------------------


def test_a_talkgroup_in_a_call_is_talking_now():
    row = trunkcard.heard_row(group(in_call=True), now=40.0)

    assert row[1] == "talking now"


def test_the_talk_time_counts_the_call_still_going():
    """The decoder adds a call to the total when it ends; the row cannot wait."""
    row = trunkcard.heard_row(group(seconds=65.0, in_call=True), 40.0, live_s=10.0)
    keys = trunkcard.heard_keys(group(seconds=65.0, in_call=True), 40.0, live_s=10.0)

    assert row[3] == "1:15"
    assert keys[3] == 75.0


def test_speech_is_what_the_grants_said():
    assert trunkcard.speech_text(group(encrypted_calls=0, clear_calls=2)) == "Clear"
    assert trunkcard.speech_text(group(encrypted_calls=2, clear_calls=0)) == "Encrypted"
    assert (
        trunkcard.speech_text(group(encrypted_calls=1, clear_calls=1))
        == "Both"
    )
    assert trunkcard.speech_text(group(encrypted_calls=0, clear_calls=0)) == ""


def test_a_row_has_a_cell_and_a_key_for_every_column():
    for live in (True, False):
        row = trunkcard.heard_row(group(in_call=live), 40.0)
        keys = trunkcard.heard_keys(group(in_call=live), 40.0)
        assert len(row) == len(keys) == len(trunkcard.HEARD_COLUMNS)
    assert len(trunkcard.HEARD_LEVELS) == len(trunkcard.HEARD_COLUMNS)


def test_last_heard_sorts_on_the_time_and_puts_a_live_call_first():
    """Sorted on the words, "35 s ago" would come before "5 s ago"."""
    live = trunkcard.heard_keys(group(in_call=True), 40.0)[1]
    recent = trunkcard.heard_keys(group(last_heard=35.0), 40.0)[1]
    older = trunkcard.heard_keys(group(last_heard=5.0), 40.0)[1]

    assert live < recent < older


def test_a_beginner_sees_who_was_talking_and_how_much():
    shown = [
        column
        for column, level in zip(
            trunkcard.HEARD_COLUMNS, trunkcard.HEARD_LEVELS, strict=True
        )
        if level <= Level.SIMPLE
    ]

    assert shown == ["Talkgroup", "When", "Calls"]
    assert len(trunkcard.HEARD_TIPS) == len(trunkcard.HEARD_COLUMNS)
