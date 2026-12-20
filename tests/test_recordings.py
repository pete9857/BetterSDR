"""The Recordings page as redesigned (Amendment 27, step 6).

What the user asked for: simple playback for every recording, whatever band
it came from. What their own folder showed: eight of its recordings
could not be played at all - four airband sessions whose notes stopped at
their first line, listed as "empty" over three minutes of audio each, and
four early recordings with no notes. So most of this file is about what can
be played and what the list says about it: the catalog that reads the
folder, the words on a card, the order, and the page driven offscreen
against a folder written here. Nothing in it plays a sound.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bettersdr.audio import catalog, cut, extract
from bettersdr.audio import sessionlog as sl
from bettersdr.audio.catalog import RECORDING, RECUT, SONG
from bettersdr.audio.encode import Tags, write_tags
from bettersdr.ui import recordings, theme
from bettersdr.ui.levels import Level
from bettersdr.ui.recordings import RecordingsView
from bettersdr.ui.widgets import player as player_mod
from bettersdr.ui.widgets import recordingcard as card
from bettersdr.ui.widgets.player import Track, track_of

from .test_extract import DREAMS, RATE, SLOGAN, STARTED, make_clip, write_ramp


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


def bare_notes(folder: Path, stem: str, center_hz: float, seconds: float) -> Path:
    """A clip whose notes stop at their first line, as the airband sessions
    of 2026-09-18 did: the meta line and nothing else, not even an end."""
    log = sl.SessionLog(folder / f"{stem}.rrlog", RATE).start(
        {
            "format": "wav",
            "rate": RATE,
            "channels": 1,
            "center_hz": center_hz,
            "mode": "am",
            "bandwidth_hz": 25e3,
            "started": STARTED.astimezone().isoformat(timespec="seconds"),
            "station": "",
        }
    )
    write_ramp(folder / f"{stem}.wav", seconds)
    return log.path


def music_folder(folder: Path) -> None:
    """A station that named a song, a marine channel, an airband session with
    bare notes, an early recording with no notes, an IQ capture, a saved
    song and a re-cut."""
    make_clip(
        folder,
        [(20, "voice", SLOGAN), (90, "music", DREAMS), (40, "silence", SLOGAN)],
    )
    make_clip(
        folder,
        [(5, "voice", ""), (20, "silence", ""), (6, "voice", ""), (20, "silence", "")],
        stem="RR-156.800MHz-0915160000-0915160051",
        started=STARTED + timedelta(hours=1),
        center_hz=156.8e6,
        station="",
    )
    bare_notes(folder, "RR-133.650MHz-0918152623-0918152944", 133.65e6, 12.0)
    write_ramp(folder / "BetterSDR_20260828_205726Z_98100000Hz_AF.wav", 2.5)
    write_ramp(folder / "BetterSDR_20260828_143000Z_98500000Hz_IQ.wav", 1.0)
    songs = folder / extract.SONGS_FOLDER
    songs.mkdir()
    write_ramp(songs / "Fleetwood Mac - Dreams.wav", 4.0)
    recut = folder / extract.RECUT_FOLDER
    recut.mkdir()
    write_ramp(recut / "RR-156.800MHz-0915160000-0915160030.wav", 3.0)


def by_name(items, fragment: str):
    (found,) = [item for item in items if fragment in item.name]
    return found


# -- what is listed, and what can be played -------------------------------------


def test_notes_that_stop_at_their_first_line_are_measured_from_the_audio(tmp_path):
    """The airband fault: listed as empty, and unplayable, over real audio."""
    bare_notes(tmp_path, "RR-133.650MHz-0918152623-0918152944", 133.65e6, 12.0)
    (row,) = extract.listing(tmp_path)
    assert row.seconds == pytest.approx(12.0)
    assert row.problem == extract.NO_READINGS
    assert "played" in row.problem
    # No readings is not "all dead air": nothing is counted at all.
    assert (row.transmissions, row.dead_share) == (0, 0.0)
    item = catalog.from_row(row)
    assert item.playable and not item.workable
    assert item.seconds == pytest.approx(12.0)


def test_every_kind_of_file_is_listed_and_everything_that_is_sound_plays(tmp_path):
    music_folder(tmp_path)
    found = catalog.read(tmp_path)
    assert len(found.recordings) == 5
    assert [item.kind for item in found.songs] == [SONG]
    assert [item.kind for item in found.recuts] == [RECUT]
    playable = {item.name: item.playable for item in found.recordings}
    assert playable == {
        "RR-94.900MHz-0915143000-0915150000.wav": True,
        "RR-156.800MHz-0915160000-0915160051.wav": True,
        "RR-133.650MHz-0918152623-0918152944.wav": True,
        "BetterSDR_20260828_205726Z_98100000Hz_AF.wav": True,
        "BetterSDR_20260828_143000Z_98500000Hz_IQ.wav": False,
    }
    iq = by_name(found.recordings, "_IQ")
    assert iq.unplayable == catalog.NOT_SOUND
    assert found.songs[0].playable and found.recuts[0].playable


def test_only_a_recording_with_readings_can_be_worked_on(tmp_path):
    music_folder(tmp_path)
    found = catalog.read(tmp_path).recordings
    workable = {item.name: item.workable for item in found}
    assert workable["RR-94.900MHz-0915143000-0915150000.wav"]
    assert workable["RR-156.800MHz-0915160000-0915160051.wav"]
    assert not workable["RR-133.650MHz-0918152623-0918152944.wav"]
    assert not workable["BetterSDR_20260828_205726Z_98100000Hz_AF.wav"]


def test_a_file_with_no_notes_is_named_by_its_name(tmp_path):
    """The early recorder wrote UTC and hertz into the name; the unattended
    one writes local time with no year, which is the file's own year."""
    write_ramp(tmp_path / "BetterSDR_20260828_205726Z_98100000Hz_AF.wav", 2.5)
    hz, started = extract.name_facts(
        tmp_path / "BetterSDR_20260828_205726Z_98100000Hz_AF.wav"
    )
    assert hz == 98.1e6
    assert started == datetime(2026, 8, 28, 20, 57, 26, tzinfo=UTC)
    clip = tmp_path / "RR-156.800MHz-0915160000-0915160030.wav"
    write_ramp(clip, 1.0)
    year = datetime.fromtimestamp(clip.stat().st_mtime).year
    hz, started = extract.name_facts(clip)
    assert hz == pytest.approx(156.8e6)
    assert (started.year, started.month, started.day, started.hour) == (year, 9, 15, 16)
    assert extract.name_facts(tmp_path / "holiday.wav") == (0.0, None)
    (row,) = extract.listing(tmp_path)[:1]
    assert row.seconds == pytest.approx(2.5)


def test_a_clip_from_late_last_year_is_not_put_in_the_future(tmp_path):
    clip = tmp_path / "RR-94.900MHz-1231235900-1231235959.wav"
    write_ramp(clip, 1.0)
    # Written on 2 January: the clip began on the last day of the year before.
    written = datetime(2027, 1, 2, 9, 0).timestamp()
    os.utime(clip, (written, written))
    _, started = extract.name_facts(clip)
    assert (started.year, started.month, started.day) == (2026, 12, 31)


def test_a_saved_song_is_named_by_its_tags_then_its_name(tmp_path):
    named = tmp_path / "Fleetwood Mac - Dreams (2).wav"
    write_ramp(named, 2.0)
    item = catalog.song_from(named)
    assert (item.artist, item.title) == ("Fleetwood Mac", "Dreams")
    assert item.seconds == pytest.approx(2.0)


def test_a_saved_song_s_tags_say_where_it_was_heard(tmp_path):
    from bettersdr.audio import encode

    if encode.ID3 is None:  # pragma: no cover - mutagen is a dependency
        pytest.skip("no tag writer")
    target = tmp_path / "x.mp3"
    # The smallest MP3 the cutter will measure: two frames of silence.
    frame = bytes.fromhex("fffb9064") + bytes(413)
    target.write_bytes(frame * 4)
    write_tags(
        target,
        Tags(
            title="Dreams",
            artist="Fleetwood Mac",
            date="2026-09-16T17:06",
            comment="Recorded from 94.900 MHz by BetterSDR, named from RDS.",
        ),
    )
    item = catalog.song_from(target)
    assert (item.artist, item.title) == ("Fleetwood Mac", "Dreams")
    assert item.center_hz == pytest.approx(94.9e6)
    assert item.started is not None and item.started.day == 16


def test_a_length_is_measured_once_per_file(tmp_path, monkeypatch):
    path = tmp_path / "a.wav"
    write_ramp(path, 1.0)
    calls = []
    real = cut.load
    monkeypatch.setattr(cut, "load", lambda p: calls.append(p) or real(p))
    assert cut.seconds_of(path) == pytest.approx(1.0)
    assert cut.seconds_of(path) == pytest.approx(1.0)
    assert len(calls) == 1
    assert cut.seconds_of(tmp_path / "gone.wav") == 0.0


def test_a_recording_still_running_cannot_be_deleted(tmp_path):
    make_clip(tmp_path, [(5, "voice", "")], stem="RR-94.900MHz-0915143000-recording")
    (item,) = catalog.read(tmp_path).recordings
    assert item.running and not item.playable
    allowed, held = catalog.deletable([item])
    assert (allowed, held) == ([], [item])


# -- the words on a card --------------------------------------------------------


def test_a_card_is_titled_by_who_else_where_never_the_file(tmp_path):
    music_folder(tmp_path)
    found = catalog.read(tmp_path)
    station = by_name(found.recordings, "94.900")
    assert card.title_text(station) == "KUOW"
    assert card.fact_phrases(station)[0] == "94.9 MHz"
    marine = by_name(found.recordings, "156.800")
    assert card.title_text(marine) == "156.8 MHz"
    assert "156.8 MHz" not in card.fact_phrases(marine)
    assert card.title_text(found.songs[0]) == "Fleetwood Mac - Dreams"
    for item in (*found.recordings, *found.songs, *found.recuts):
        assert not card.title_text(item).endswith((".wav", ".mp3"))


def test_a_card_says_what_it_holds_in_its_own_terms(tmp_path):
    music_folder(tmp_path)
    found = catalog.read(tmp_path)
    assert card.contents_text(by_name(found.recordings, "94.900")) == "1 song"
    marine = card.contents_text(by_name(found.recordings, "156.800"), Level.STANDARD)
    assert marine.startswith("2 transmissions, ") and marine.endswith("% quiet")
    # The share of dead air is Standard's.
    assert card.contents_text(
        by_name(found.recordings, "156.800"), Level.SIMPLE
    ) == "2 transmissions"
    assert card.contents_text(by_name(found.recordings, "133.650")) == (
        "No readings in its notes"
    )
    assert card.contents_text(by_name(found.recordings, "_AF")) == "No notes"
    assert card.contents_text(by_name(found.recordings, "_IQ")) == "Raw IQ capture"
    assert card.contents_text(found.songs[0]) == "Saved song"
    assert card.contents_text(found.recuts[0]) == "Silence removed"


def test_a_broadcast_is_not_counted_in_transmissions(tmp_path):
    """An FM station with no song named is one long transmission, and a
    card saying "1 transmission" about it says nothing."""
    make_clip(tmp_path, [(60, "voice", "")], station="KIRO", center_hz=97.3e6)
    (item,) = catalog.read(tmp_path).recordings
    assert card.contents_text(item) == ""
    assert card.facts_text(item).startswith("97.3 MHz  ·  FM Radio")


def test_the_band_names_the_icon(tmp_path):
    music_folder(tmp_path)
    found = catalog.read(tmp_path)
    assert card.icon_name(found.songs[0]) == "music"
    assert card.icon_name(found.recuts[0]) == "cut"
    assert card.icon_name(by_name(found.recordings, "_IQ")) == "waves"
    assert card.icon_name(by_name(found.recordings, "133.650")) == "plane"


def test_a_time_carries_its_year_only_when_it_is_not_this_one():
    now = datetime(2026, 12, 19, 12, 0).astimezone()
    this_year = datetime(2026, 12, 14, 11, 9).astimezone()
    last_year = datetime(2025, 8, 28, 13, 57).astimezone()
    assert card.format_when(this_year, now) == "Mon 14 Dec 11:09"
    assert card.format_when(last_year, now) == "Thu 28 Aug 2025 13:57"
    assert card.format_when(None, now) == ""


def test_the_list_sorts_on_the_measurement_and_not_on_the_words(tmp_path):
    """`1:02:03` is longer than `4:05` and 162.55 MHz is above 94.9 MHz,
    which a sort on the text gets wrong both times; and a recording with
    no start time is the oldest rather than an error."""
    music_folder(tmp_path)
    items = catalog.read(tmp_path).recordings
    newest = card.ordered(items, card.NEWEST)
    oldest = card.ordered(items, card.OLDEST)
    assert newest == list(reversed(oldest)) or newest[0] is not oldest[0]
    times = [item.started for item in newest if item.started is not None]
    assert times == sorted(times, reverse=True)
    longest = card.ordered(items, card.LONGEST)
    assert [item.seconds for item in longest] == sorted(
        (item.seconds for item in items), reverse=True
    )
    by_frequency = card.ordered(items, card.FREQUENCY)
    assert [item.center_hz for item in by_frequency] == sorted(
        item.center_hz for item in items
    )
    by_name_ = [card.title_text(item).lower() for item in card.ordered(items, card.NAME)]
    assert by_name_ == sorted(by_name_)


# -- the player -------------------------------------------------------------------


def test_a_moment_is_placed_in_the_file_it_falls_in():
    track = Track(
        ("recording", "a", "b"),
        (Path("a.wav"), Path("b.wav")),
        (0.0, 3600.0),
        (3600.0, 120.0),
    )
    assert track.seconds == 3720.0
    assert track.place(10.0) == (0, 10.0)
    assert track.place(3600.0) == (1, 0.0)
    assert track.place(3650.5) == (1, 50.5)
    # Past the end is the end, never an error.
    assert track.place(9999.0) == (1, 120.0)
    assert track.place(-5.0) == (0, 0.0)


def test_the_clock_reads_where_of_how_long():
    assert player_mod.clock_text(42.9, 201.0) == "0:42 / 3:21"
    assert player_mod.clock_text(5000.0, 3723.0) == "1:02:03 / 1:02:03"


def test_a_session_split_at_the_cap_is_one_track(tmp_path):
    first = make_clip(
        tmp_path,
        [(30, "voice", "")],
        stem="one",
        reason=sl.ENDED_CLIP_LIMIT,
    )
    second = make_clip(
        tmp_path,
        [(20, "voice", "")],
        stem="two",
        started=STARTED + timedelta(seconds=30),
        origin_s=30.0,
    )
    (item,) = catalog.read(tmp_path).recordings
    assert item.files == (first.audio, second.audio)
    track = track_of(item)
    assert track.offsets == (0.0, 30.0)
    assert track.seconds == pytest.approx(50.0)
    assert track.key == item.key
    assert player_mod.track_of_session(item.session).key == track.key


def test_nothing_unplayable_becomes_a_track(tmp_path):
    music_folder(tmp_path)
    found = catalog.read(tmp_path).recordings
    assert track_of(by_name(found, "_IQ")) is None
    assert track_of(None) is None
    assert track_of(by_name(found, "_AF")) is not None


def test_the_strip_moves_the_head_by_a_drag_and_seeks_where_it_is_let_go(app):
    strip = player_mod.Strip()
    strip.resize(400, player_mod.STRIP_PX)
    strip.show_session(None, 200.0)
    strip.show()
    sought = []
    strip.seeked.connect(sought.append)
    y = player_mod.STRIP_PX // 2
    QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=QPoint(100, y))
    assert strip.head_s == pytest.approx(50.0, abs=1.0)
    QTest.mouseMove(strip, QPoint(300, y))
    assert sought == []
    QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=QPoint(300, y))
    assert sought == [pytest.approx(150.0, abs=1.0)]
    strip.close()


# -- zooming the strip ----------------------------------------------------------


def test_a_view_stays_inside_the_recording_and_no_narrower_than_ten_seconds():
    assert player_mod.fit_view(-50.0, 100.0, 600.0) == (0.0, 100.0)
    assert player_mod.fit_view(580.0, 100.0, 600.0) == (500.0, 100.0)
    assert player_mod.fit_view(0.0, 1.0, 600.0) == (0.0, player_mod.MIN_SPAN_S)
    assert player_mod.fit_view(0.0, 9000.0, 600.0) == (0.0, 600.0)
    # A recording shorter than the least view is shown whole.
    assert player_mod.fit_view(2.0, 1.0, 6.0) == (0.0, 6.0)
    assert player_mod.fit_view(5.0, 5.0, 0.0) == (0.0, 0.0)


def test_zooming_keeps_the_anchor_where_it_was_asked_to_be():
    # Halved about the middle: the anchor in the middle of the new view.
    assert player_mod.zoom_view(600.0, 600.0, 2.0, 200.0) == (50.0, 300.0)
    # About the pointer at a quarter of the way across: it stays there.
    start, shown = player_mod.zoom_view(600.0, 600.0, 4.0, 300.0, 0.25)
    assert shown == 150.0
    assert start + 0.25 * shown == pytest.approx(300.0)
    # Near an end the fit wins, rather than showing time that is not there.
    assert player_mod.zoom_view(600.0, 600.0, 2.0, 10.0) == (0.0, 300.0)
    assert player_mod.zoom_view(300.0, 600.0, 0.5, 590.0) == (0.0, 600.0)


def test_the_view_turns_the_page_when_the_head_runs_off_it():
    assert player_mod.follow_view(100.0, 60.0, 600.0, 130.0) == 100.0
    assert player_mod.follow_view(100.0, 60.0, 600.0, 161.0) == pytest.approx(155.0)
    # Never past the end.
    assert player_mod.follow_view(500.0, 60.0, 600.0, 599.0) == 540.0


def test_the_ruler_marks_round_times_far_enough_apart_to_read():
    # Forty-eight minutes across a thousand pixels: every five minutes.
    assert player_mod.tick_step(2879.0, 1000) == 300.0
    # Ten seconds across the same: every second.
    assert player_mod.tick_step(10.0, 1000) == 1.0
    # Twelve hours across three hundred: whole hours, more than one.
    assert player_mod.tick_step(43200.0, 300) % 3600 == 0
    assert player_mod.tick_step(43200.0, 300) > 3600
    assert player_mod.tick_times(358.5, 11.0, 1.0) == [float(s) for s in range(359, 370)]
    assert player_mod.tick_times(0.0, 900.0, 300.0) == [0.0, 300.0, 600.0, 900.0]


def test_a_time_read_off_a_zoomed_strip_carries_its_tenths():
    assert player_mod.moment_text(358.64, 600.0) == "5:58"
    assert player_mod.moment_text(358.64, 30.0) == "5:58.6"
    assert player_mod.span_text(600.0, 600.0) == "Showing all"
    assert player_mod.span_text(179.9, 2879.0) == "Showing 2:59"
    assert player_mod.span_text(11.2, 2879.0) == "Showing 11 s"


def test_a_zoomed_strip_draws_only_what_is_in_view():
    verdicts = extract.Verdicts(
        [
            sl.Event(sl.VERDICT, float(t), {"kind": "music" if t < 100 else "voice"})
            for t in range(200)
        ]
    )
    whole = player_mod.bands(verdicts, 200.0, 200, smooth_s=0.0)
    assert [kind for _, _, kind in whole] == ["music", "voice"]
    late = player_mod.bands(verdicts, 200.0, 100, smooth_s=0.0, start=150.0, shown=50.0)
    assert [kind for _, _, kind in late] == ["voice"]
    across = player_mod.bands(verdicts, 200.0, 100, smooth_s=0.0, start=90.0, shown=20.0)
    # Twenty seconds across a hundred pixels, the change at the middle - to
    # a column, since the readings are a second apart.
    (_, _, before), (edge, _, after) = across
    assert (before, after) == ("music", "voice")
    assert edge == pytest.approx(50, abs=1)


def wheel(widget, x: int, notches: float, modifiers=Qt.KeyboardModifier.NoModifier):
    at = QPointF(x, player_mod.STRIP_PX / 2)
    event = QWheelEvent(
        at,
        widget.mapToGlobal(at),
        QPoint(0, 0),
        QPoint(0, int(120 * notches)),
        Qt.MouseButton.NoButton,
        modifiers,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_the_strip_zooms_on_the_head_and_seeks_inside_what_it_shows(app):
    strip = player_mod.Strip()
    strip.resize(400, player_mod.STRIP_PX)
    strip.show_session(None, 400.0)
    strip.show()
    views = []
    strip.viewChanged.connect(lambda start, shown: views.append((start, shown)))
    strip.set_head(300.0)
    strip.zoom(4.0)
    # A hundred seconds with the head in the middle of them.
    assert strip.view == (250.0, 100.0)
    assert views == [(250.0, 100.0)]
    # A click a quarter of the way across is a quarter of the way into the
    # view, not into the recording.
    y = player_mod.STRIP_PX // 2
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(100, y))
    assert strip.head_s == pytest.approx(275.0, abs=0.5)
    # The wheel zooms about the pointer: the moment under it stays under it.
    under = strip.view_start + 0.75 * strip.view_shown
    wheel(strip, 300, 1)
    assert strip.view_shown == pytest.approx(100.0 / player_mod.WHEEL_STEP)
    assert strip.view_start + 0.75 * strip.view_shown == pytest.approx(under, abs=0.5)
    # Shift and the wheel move along; down is later.
    start = strip.view_start
    wheel(strip, 300, -1, Qt.KeyboardModifier.ShiftModifier)
    assert strip.view_start == pytest.approx(
        start + player_mod.PAN_SHARE * strip.view_shown
    )
    strip.show_all()
    assert strip.view == (0.0, 400.0)
    assert not strip.zoomed_in
    # A new recording is shown whole.
    strip.zoom(8.0)
    strip.show_session(None, 120.0)
    assert strip.view == (0.0, 120.0)
    strip.close()


def test_playing_turns_the_page_unless_the_view_was_moved_off_the_head(app):
    strip = player_mod.Strip()
    strip.resize(400, player_mod.STRIP_PX)
    strip.show_session(None, 600.0)
    strip.set_head(100.0)
    strip.zoom(10.0)
    assert strip.view == (70.0, 60.0)
    strip.set_head(129.0, follow=True)
    assert strip.view_start == 70.0
    strip.set_head(131.0, follow=True)
    assert strip.view_start == pytest.approx(131.0 - player_mod.FOLLOW_AT * 60.0)
    # Moved away by hand: the head runs on without dragging the view back.
    strip.pan_to(400.0)
    strip.set_head(200.0, follow=True)
    assert strip.view_start == 400.0
    # A jump the user made - a skip, a song picked - brings it back.
    strip.set_head(200.0)
    strip.show_head()
    assert strip.view == (170.0, 60.0)


def test_the_player_s_zoom_buttons_say_what_is_in_view(app, tmp_path):
    make_clip(tmp_path, [(20, "voice", SLOGAN), (90, "music", DREAMS)])
    (item,) = catalog.read(tmp_path).recordings
    panel = player_mod.PlayerPanel()
    panel.resize(700, 160)
    panel.show()
    assert not panel.zoom_in_button.isEnabled()
    panel.set_track(track_of(item))
    app.processEvents()
    assert panel.zoom_label.text() == "Showing all"
    assert not panel.zoom_label.isEnabled()
    assert not panel.zoom_out_button.isEnabled()
    assert panel.zoom_in_button.isEnabled()
    assert panel.scroll.isHidden()
    panel.place_head(55.0)
    panel.zoom_in()
    shown = item.seconds / player_mod.ZOOM_STEP
    assert panel.strip.view == (pytest.approx(55.0 - shown / 2), pytest.approx(shown))
    assert panel.zoom_label.text() == player_mod.span_text(shown, item.seconds)
    assert panel.zoom_out_button.isEnabled()
    assert not panel.scroll.isHidden()
    # The scrollbar moves the view, in tenths of a second.
    panel.scroll.setValue(0)
    assert panel.strip.view_start == 0.0
    for _ in range(8):
        panel.zoom_in()
    assert panel.strip.view_shown == player_mod.MIN_SPAN_S
    assert not panel.zoom_in_button.isEnabled()
    panel.zoom_label.click()
    assert not panel.strip.zoomed_in
    assert panel.scroll.isHidden()
    panel.shutdown()
    panel.close()


# -- the page ------------------------------------------------------------------


def page(app, folder: Path, level: Level = Level.STANDARD, **kw) -> RecordingsView:
    view = RecordingsView(folder, level=level, **kw)
    view.resize(1400, 800)
    view.show()
    app.processEvents()
    return view


def test_an_empty_folder_is_the_page_explaining_itself(app, tmp_path):
    view = page(app, tmp_path)
    assert view.body.currentIndex() == 0
    words = " ".join(label.text() for label in view.intro_body)
    assert "Record everything on this frequency" in words
    assert "Record calls" in words
    view.set_level(Level.SIMPLE)
    words = " ".join(label.text() for label in view.intro_body)
    assert "Record calls" not in words
    view.close()


def test_arriving_picks_the_newest_and_loads_it_to_play(app, tmp_path):
    music_folder(tmp_path)
    view = page(app, tmp_path)
    assert view.body.currentIndex() == 1
    first = view.listed()[0]
    assert view.current() is first
    assert view.player.track is not None and view.player.track.key == first.key
    assert view.player.play_button.isEnabled()
    view.close()


def test_every_card_that_is_sound_loads_the_player(app, tmp_path):
    music_folder(tmp_path)
    view = page(app, tmp_path)
    for kind in (RECORDING, SONG, RECUT):
        view.show_kind(kind)
        for row in range(view.list.count()):
            view.list.setCurrentRow(row)
            item = view.current()
            assert (view.player.track is not None) == item.playable, item.name
            assert view.player.play_button.isEnabled() == item.playable
            if not item.playable:
                assert item.unplayable in view.player.note.text()
    view.close()


def test_the_chips_count_each_kind_and_keep_each_pick(app, tmp_path):
    music_folder(tmp_path)
    view = page(app, tmp_path)
    assert view.kind_chips[RECORDING].text().endswith("5")
    assert view.kind_chips[SONG].text().endswith("1")
    assert view.kind_chips[RECUT].text().endswith("1")
    marine = next(i for i, item in enumerate(view.listed()) if "156.800" in item.name)
    view.list.setCurrentRow(marine)
    picked = view.current().key
    view.show_kind(SONG)
    assert view.current().kind == SONG
    assert view.work.currentWidget() is view.note
    view.show_kind(RECORDING)
    assert view.current().key == picked
    view.refresh()
    assert view.current().key == picked
    view.close()


def test_the_tabs_are_offered_only_where_they_can_do_something(app, tmp_path):
    music_folder(tmp_path)
    view = page(app, tmp_path)
    rows = {item.name: row for row, item in enumerate(view.listed())}
    view.list.setCurrentRow(rows["RR-94.900MHz-0915143000-0915150000.wav"])
    assert view.work.currentWidget() is view.tabs
    assert view.tabs.currentIndex() == recordings.SONGS_TAB
    view.list.setCurrentRow(rows["RR-156.800MHz-0915160000-0915160051.wav"])
    assert view.tabs.currentIndex() == recordings.SILENCE_TAB
    assert view.silence_button.isEnabled()
    view.list.setCurrentRow(rows["RR-133.650MHz-0918152623-0918152944.wav"])
    assert view.work.currentWidget() is view.note
    assert view.note.text() == extract.NO_READINGS
    view.close()


def test_the_song_editor_is_shown_only_for_a_song(app, tmp_path):
    music_folder(tmp_path)
    view = page(app, tmp_path)
    rows = {item.name: row for row, item in enumerate(view.listed())}
    view.list.setCurrentRow(rows["RR-94.900MHz-0915143000-0915150000.wav"])
    assert not view.songs.editor.isHidden()
    assert view.songs.current() is not None
    # The song lies along the foot of the player's strip.
    assert len(view.player.strip.songs) == 1
    view.list.setCurrentRow(rows["RR-156.800MHz-0915160000-0915160051.wav"])
    view.tabs.setCurrentIndex(recordings.SONGS_TAB)
    assert view.songs.editor.isHidden()
    assert view.songs.list_stack.currentWidget() is view.songs.none
    assert "No station named a song" in view.songs.none.text()
    assert view.player.strip.songs == []
    view.close()


def test_space_in_the_list_plays_and_pauses(app, tmp_path, monkeypatch):
    music_folder(tmp_path)
    view = page(app, tmp_path)
    pressed = []
    monkeypatch.setattr(view.player, "toggle", lambda: pressed.append(True))
    view.list.setFocus()
    QTest.keyClick(view.list, Qt.Key.Key_Space)
    assert pressed == [True]
    view.close()


def test_plus_and_minus_in_the_list_zoom_the_player(app, tmp_path):
    music_folder(tmp_path)
    view = page(app, tmp_path)
    view.list.setFocus()
    assert not view.player.strip.zoomed_in
    QTest.keyClick(view.list, Qt.Key.Key_Plus)
    assert view.player.strip.zoomed_in
    QTest.keyClick(view.list, Qt.Key.Key_Minus)
    assert not view.player.strip.zoomed_in
    view.close()


def test_the_player_is_the_foot_of_the_page_under_save_ticked_songs(app, tmp_path):
    """Where the user asked for it (2026-12-19): under the button that
    finishes the Songs tab, and outside what scrolls."""
    music_folder(tmp_path)
    view = page(app, tmp_path)
    rows = {item.name: row for row, item in enumerate(view.listed())}
    view.list.setCurrentRow(rows["RR-94.900MHz-0915143000-0915150000.wav"])
    app.processEvents()
    save = view.songs.save_button
    bottom = save.mapTo(view, QPoint(0, save.height())).y()
    top = view.player.mapTo(view, QPoint(0, 0)).y()
    assert bottom <= top <= bottom + 30
    assert not view.detail_area.isAncestorOf(view.player)
    view.close()


def test_delete_asks_then_moves_a_recording_and_its_notes(app, tmp_path):
    music_folder(tmp_path)
    moved: list[Path] = []
    asked: list[str] = []

    def trash(path: Path) -> bool:
        moved.append(path)
        path.unlink()
        return True

    def confirm(title, text, action):
        asked.append(text)
        return True

    view = page(app, tmp_path, trash=trash, confirm=confirm)
    rows = {item.name: row for row, item in enumerate(view.listed())}
    view.list.setCurrentRow(rows["RR-156.800MHz-0915160000-0915160051.wav"])
    view.delete_button.click()
    assert len(asked) == 1 and "Recycle Bin" in asked[0]
    assert "notes go with it" in asked[0]
    assert sorted(path.suffix for path in moved) == [".rrlog", ".wav"]
    assert not any("156.800" in item.name for item in view.listed())
    assert "Moved" in view.status.text()
    view.close()


def test_delete_that_is_declined_moves_nothing(app, tmp_path):
    music_folder(tmp_path)
    moved: list[Path] = []
    view = page(
        app,
        tmp_path,
        trash=lambda path: moved.append(path) or True,
        confirm=lambda *_: False,
    )
    view.delete_button.click()
    assert moved == []
    assert len(view.listed()) == 5
    view.close()


def test_a_deleted_song_leaves_the_library_s_index(app, tmp_path):
    from bettersdr.audio.library import SongLibrary
    from bettersdr.decode.songtag import SongTag

    music_folder(tmp_path)
    folder = tmp_path / extract.SONGS_FOLDER
    library = SongLibrary(folder, extension="wav")
    library.remember(
        SongTag("Fleetwood Mac", "Dreams"), folder / "Fleetwood Mac - Dreams.wav"
    )
    assert SongLibrary(folder).load().song_count == 1

    def trash(path: Path) -> bool:
        path.unlink()
        return True

    view = page(app, tmp_path, trash=trash, confirm=lambda *_: True)
    view.show_kind(SONG)
    view.delete_button.click()
    assert view.listed() == []
    assert SongLibrary(folder).load().song_count == 0
    view.close()


@pytest.mark.parametrize(("width", "height"), [(824, 540), (1204, 580), (2484, 1300)])
def test_the_page_fits_the_room_it_is_given(app, tmp_path, width, height):
    """The window's 900 x 600 minimum leaves the page 824 x 540; before the
    detail scrolled, the page asked for 779 px and could not fit."""
    music_folder(tmp_path)
    view = page(app, tmp_path)
    view.resize(width, height)
    app.processEvents()
    assert view.minimumSizeHint().height() <= height
    assert view.side_by_side == (width >= recordings.SIDE_BY_SIDE_PX)
    # The player is on screen without scrolling.
    top = view.player.mapTo(view, QPoint(0, 0)).y()
    assert top + view.player.height() <= height
    view.close()


def test_the_list_column_follows_the_window_within_its_bounds():
    low, high = recordings.LIST_COLUMN_PX
    assert recordings.list_column_px(1000) == low
    assert recordings.list_column_px(1300) == pytest.approx(1300 * 0.32, abs=1)
    assert recordings.list_column_px(3000) == high
