"""Songs read off a recording and its notes.

Most of this runs over notes written by hand and WAV clips of a sample ramp,
so a cut can be checked to the sample and nothing needs the encoder. The
scripts are the ones that used to be played at the live segmenter in
`tests/test_repro.py`, before the song path moved here (Amendment 24), and
they are kept as they were so the rule can be read against its history. The
last test is the whole path: the recorder writes an MP3 and its notes from a
programme sent through the RDS decoder, and the extractor cuts the songs out
of what it left behind - as far as a synthetic station can take it.
"""

from __future__ import annotations

import os
import wave
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from bettersdr.audio import cut, encode
from bettersdr.audio import extract as ex
from bettersdr.audio import sessionlog as sl
from bettersdr.audio.library import MAX_COPIES, SongLibrary
from bettersdr.decode.songtag import SongTag

RATE = 48_000
STARTED = datetime(2026, 9, 15, 14, 30, 0, tzinfo=UTC)
# The sample ramp wraps here, so a sample's value says where in the session
# it came from and a cut across two files can be checked for continuity.
RAMP = 30_000

SLOGAN = "The Mix 94.9"
DIRTBAG = "Wheatus - Teenage Dirtbag"
DREAMS = "Fleetwood Mac - Dreams"


def write_ramp(path, seconds: float, origin_s: float = 0.0, channels: int = 1) -> None:
    frames = int(round(seconds * RATE))
    index = (np.arange(frames) + int(round(origin_s * RATE))) % RAMP
    block = np.repeat(index[:, None], channels, axis=1).astype("<i2")
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(block.tobytes())


def read_ramp(path) -> np.ndarray:
    with wave.open(str(path), "rb") as file:
        data = file.readframes(file.getnframes())
        return np.frombuffer(data, dtype="<i2").reshape(-1, file.getnchannels())[:, 0]


def make_clip(
    folder,
    script,
    *,
    stem: str = "RR-94.900MHz-0915143000-0915150000",
    started: datetime = STARTED,
    origin_s: float = 0.0,
    center_hz: float = 94.9e6,
    station: str = "KUOW",
    reason: str = sl.ENDED_STOPPED,
    gap_s: float | None = None,
    audio: bool = True,
    channels: int = 1,
    squelch: list[tuple[float, bool | None]] | None = None,
    source: str = "",
) -> ex.Clip:
    """A WAV clip and its notes from a script of `(seconds, kind, text)`.

    Written through the real log writer, in the order the live path writes
    them: the text at the start of a stretch, then one verdict a second.
    `text` may instead be an `(artist, title, album)` tuple, which is a song
    the station tagged - what HD Radio writes - and goes in as a `song`
    event. `squelch` is the gate's edges as `(seconds, open)`; a session
    sorts its events by time, so they may be written after the verdicts.
    """
    total = sum(seconds for seconds, _, _ in script)
    log = sl.SessionLog(folder / f"{stem}.rrlog", RATE).start(
        {
            "format": "wav",
            "rate": RATE,
            "channels": channels,
            "center_hz": center_hz,
            "mode": "wfm",
            "bandwidth_hz": 200e3,
            "started": started.astimezone().isoformat(timespec="seconds"),
            "station": station,
            "pi": 0x1234,
            "genre": "Rock",
            "source": source,
        }
    )
    if squelch is None:
        log.write(sl.SQUELCH, 0, open=None)
    at = 0.0
    text_now = None
    for seconds, kind, text in script:
        if text != text_now:
            if isinstance(text, tuple):
                artist, title, album = text
                log.write(
                    sl.SONG, int(at * RATE), artist=artist, title=title, album=album
                )
            else:
                log.write(sl.TEXT, int(at * RATE), text=text)
            text_now = text
        for _ in range(int(round(seconds))):
            at += 1.0
            log.write(sl.VERDICT, int(at * RATE), kind=kind, conf=0.8, db=-20.0)
    for edge_s, opened in squelch or ():
        log.write(sl.SQUELCH, int(edge_s * RATE), open=opened)
    if gap_s is not None:
        log.write(sl.GAP, int(total * RATE), seconds=gap_s)
    log.end(int(total * RATE), reason)
    if audio:
        write_ramp(folder / f"{stem}.wav", total, origin_s, channels)
    return ex.read_clip(log.path)


def session_of(folder, script, **kw) -> ex.Session:
    return ex.Session([make_clip(folder, script, **kw)])


def kept(segments):
    return [segment for segment in segments if segment.kept]


def names(folder):
    return sorted(p.name for p in folder.glob("*.wav") if not p.name.startswith("."))


# -- the rules, on notes written by hand -------------------------------------


def test_a_song_is_found_where_the_station_said_and_the_sound_agreed(tmp_path):
    session = session_of(
        tmp_path,
        [(20, "voice", SLOGAN), (90, "music", DREAMS), (40, "voice", SLOGAN)],
    )
    found = ex.find_songs(session)
    assert [segment.display for segment in kept(found)] == [DREAMS]
    song = found[0]
    # The station said so at 20 s; the sound gave no clue, so the lag.
    assert song.start_s == pytest.approx(20 - ex.DEFAULT_LAG_S)
    # ...and it ended where the title was last up, before the talking.
    assert song.end_s == pytest.approx(110.0)
    assert song.music > 0.9 and song.speech < 0.1
    assert any("station said so" in reason for reason in song.reasons)
    assert any("title was last seen" in reason for reason in song.reasons)


def test_the_song_starts_where_the_music_did_not_where_the_station_said(tmp_path):
    """RadioText is late. The live path stepped back to a fixed lag here and
    lost the intro; with the readings on a timeline the start is audible."""
    session = session_of(
        tmp_path,
        [
            (30, "voice", SLOGAN),
            (10, "music", SLOGAN),
            (80, "music", DREAMS),
            (40, "voice", SLOGAN),
        ],
    )
    (song,) = kept(ex.find_songs(session))
    assert song.start_s == pytest.approx(31.0)
    assert any("started where the music did" in reason for reason in song.reasons)


def test_an_advertisement_is_refused_by_the_sound_even_when_it_parses(tmp_path):
    session = session_of(
        tmp_path,
        [
            (20, "music", SLOGAN),
            (90, "voice", "Bobs Motors - Best Deals In Town"),
            (40, "music", SLOGAN),
        ],
    )
    (segment,) = ex.find_songs(session)
    assert not segment.kept
    assert "did not sound like music" in segment.refused


def test_a_jingle_is_too_short_to_be_a_song(tmp_path):
    session = session_of(
        tmp_path,
        [
            (20, "music", SLOGAN),
            (30, "music", "Somebody - A Jingle"),
            (40, "voice", SLOGAN),
        ],
    )
    (segment,) = ex.find_songs(session)
    assert not segment.kept
    assert "too short" in segment.refused


def test_a_title_that_goes_away_mid_record_does_not_split_the_song(tmp_path):
    """The shape of every record 96.5 MHz played in twenty minutes of air."""
    session = session_of(
        tmp_path,
        [
            (60, "music", "Wheatus - Teenage Dirtbag"),
            (10, "music", "Playing What We Want"),
            (30, "music", "Accident? Boohoff Law. Better Off With Boohoff!"),
            (20, "music", "Playing What We Want"),
            (60, "music", "Wheatus - Teenage Dirtbag"),
            (40, "voice", "Playing What We Want"),
        ],
    )
    found = ex.find_songs(session)
    assert [segment.display for segment in found] == ["Wheatus - Teenage Dirtbag"]
    assert found[0].kept
    assert found[0].start_s == 0.0
    assert found[0].end_s == pytest.approx(180.0)


def test_somebody_talking_ends_the_song_without_waiting_for_the_backstop(tmp_path):
    talking = session_of(
        tmp_path / "a",
        [(120, "music", DIRTBAG), (30, "voice", "Playing What We Want")],
    )
    (song,) = ex.find_songs(talking)
    assert song.end_s == pytest.approx(120.0)
    assert any("talking" in reason for reason in song.reasons)

    playing = session_of(
        tmp_path / "b",
        [(120, "music", DIRTBAG), (30, "music", "Playing What We Want")],
    )
    (song,) = ex.find_songs(playing)
    # Still open when the recording ended, and ended where its title was.
    assert song.end_s == pytest.approx(120.0)
    assert any("ended with the recording" in reason for reason in song.reasons)


def test_a_station_that_stops_naming_anything_still_closes_the_song(tmp_path):
    session = session_of(
        tmp_path,
        [(60, "music", DIRTBAG), (200, "music", "Playing What We Want")],
    )
    (song,) = ex.find_songs(session)
    assert song.kept
    assert song.end_s == pytest.approx(60.0)
    assert any("without its title" in reason for reason in song.reasons)


def test_a_station_that_alternates_its_slogan_still_yields_one_song(tmp_path):
    script = [(20, "voice", SLOGAN)]
    for _ in range(10):
        script += [(5, "music", DREAMS), (5, "music", SLOGAN)]
    script += [(40, "voice", SLOGAN)]
    found = ex.find_songs(session_of(tmp_path, script))
    assert [segment.display for segment in found] == [DREAMS]
    assert found[0].seconds > 80.0


def test_radiotext_that_has_stopped_moving_yields_one_song_only(tmp_path, monkeypatch):
    monkeypatch.setattr(ex, "MAX_SONG_S", 60.0)
    session = session_of(tmp_path, [(20, "voice", SLOGAN), (240, "music", DREAMS)])
    found = ex.find_songs(session)
    assert [segment.display for segment in kept(found)] == [DREAMS]
    assert any("cap" in reason for reason in found[0].reasons)


def test_a_station_with_no_song_information_yields_nothing(tmp_path):
    assert ex.find_songs(session_of(tmp_path, [(120, "music", "")])) == []


# -- the whole session known before anything is named ------------------------


def test_the_first_song_is_no_longer_lost_to_learning_the_station(tmp_path):
    """A slogan with no dial position in it costs the live path two songs
    to recognise, and a station writing `Slogan - Artist - Title` names
    every song backwards until an artist comes round twice. Offline the
    whole session is read first, and the first song is named right."""
    slogan = "Playing What We Want"
    script = []
    for song in ("Eminem - Lose Yourself", "Eminem - Stan", "Fleetwood Mac - Dreams"):
        script += [(20, "voice", slogan), (90, "music", f"{slogan} - {song}")]
    script += [(30, "voice", slogan)]
    session = session_of(tmp_path, script)

    whole = [segment.display for segment in kept(ex.find_songs(session))]
    assert whole == ["Eminem - Lose Yourself", "Eminem - Stan", "Fleetwood Mac - Dreams"]

    learning = ex.find_songs(session, whole_session=False)
    live = [segment.display for segment in kept(learning)]
    assert "Eminem - Lose Yourself" not in live
    assert "Fleetwood Mac - Dreams" not in live


def test_a_slogan_shaped_like_a_song_is_known_from_the_first_minute(tmp_path):
    """The limitation the live path had to state: a slogan that parses as
    an artist and a title is told from one only by outliving a song, so the
    first quarter of an hour of every session produced fragments."""
    slogan = "The Best Music - Variety Hits"
    songs = [f"Artist {n} - Song {n}" for n in range(8)]
    script = []
    for song in songs:
        script += [(5, "music", slogan)]
        for _ in range(10):
            script += [(5, "music", song), (5, "music", slogan)]
        script += [(30, "voice", slogan)]
    session = session_of(tmp_path, script)

    whole = [segment.display for segment in kept(ex.find_songs(session))]
    assert whole == songs
    learning = ex.find_songs(session, whole_session=False)
    assert len(kept(learning)) < len(songs)


# -- the rules, on an HD Radio recording -------------------------------------

NOTHING = ("", "", "")
DREAMS_TAGGED = ("Fleetwood Mac", "Dreams", "Rumours")
LOSER_TAGGED = ("Beck", "Loser", "Mellow Gold")


def test_a_tagged_song_is_found_without_anything_to_learn(tmp_path):
    """HD Radio names the artist and the title apart. Nothing about the
    station's field order or its slogans has to be learnt first, so the
    first song of the session is named as surely as the last."""
    session = session_of(
        tmp_path,
        [
            (20, "voice", ("96.5 Jack FM", "Playing What We Want", "")),
            (90, "music", DREAMS_TAGGED),
            (30, "voice", ("96.5 Jack FM", "Playing What We Want", "")),
            (90, "music", LOSER_TAGGED),
            (20, "voice", NOTHING),
        ],
        station="KCZC",
        center_hz=96.5e6,
        source=sl.SOURCE_HD,
    )
    for whole_session in (True, False):
        found = ex.find_songs(session, whole_session=whole_session)
        assert [segment.display for segment in kept(found)] == [
            "Fleetwood Mac - Dreams",
            "Beck - Loser",
        ]
        dreams, loser = kept(found)
        assert dreams.start_s == pytest.approx(20 - ex.DEFAULT_LAG_S)
        assert dreams.end_s == pytest.approx(110.0)
        assert dreams.album == "Rumours"
        assert dreams.source == sl.SOURCE_HD
        assert any("tagged" in reason for reason in dreams.reasons)
        assert loser.album == "Mellow Gold"
        # The station's own name in the fields was never a song.
        assert all(segment.kept for segment in found)


def test_a_title_arriving_before_its_artist_is_one_song_not_two(tmp_path):
    """nrsc5 prints the title and the artist on separate lines, so for a
    moment the notes hold the new title beside the old artist. That is a
    correction, not a song, and must not leave a refused stub behind."""
    session = session_of(
        tmp_path,
        [
            (90, "music", DREAMS_TAGGED),
            (1, "music", ("Fleetwood Mac", "Loser", "Rumours")),
            (89, "music", LOSER_TAGGED),
            (20, "voice", NOTHING),
        ],
        source=sl.SOURCE_HD,
    )
    found = ex.find_songs(session)
    assert [segment.display for segment in found] == [
        "Fleetwood Mac - Dreams",
        "Beck - Loser",
    ]
    dreams, loser = found
    assert dreams.kept and loser.kept
    # The boundary is the one the first line placed, and the corrected
    # song took its album with it.
    assert loser.start_s == pytest.approx(dreams.end_s)
    assert loser.album == "Mellow Gold"


def test_a_slogan_in_the_tag_fields_is_caught_by_the_sound(tmp_path):
    session = session_of(
        tmp_path,
        [(90, "voice", ("Jack", "Playing What We Want", ""))],
        source=sl.SOURCE_HD,
    )
    (segment,) = ex.find_songs(session)
    assert not segment.kept
    assert "did not sound like music" in segment.refused


def test_a_tagged_song_is_filed_with_the_album_the_station_named(tmp_path):
    session = session_of(
        tmp_path,
        [(20, "voice", NOTHING), (90, "music", DREAMS_TAGGED), (40, "voice", NOTHING)],
        source=sl.SOURCE_HD,
    )
    result = ex.extract_songs(session, SongLibrary(tmp_path / "Songs"))
    assert names(tmp_path / "Songs") == ["Fleetwood Mac - Dreams.wav"]
    (saved,) = result.saved
    assert saved.written.seconds == pytest.approx(96.0)
    assert saved.segment.album == "Rumours"
    # What an MP3's tags would carry: the album the station named, where it
    # named one, and the dial position otherwise.
    assert ex._album("KCZC", 96.5e6, "Rumours") == "Rumours"
    assert ex._album("KCZC", 96.5e6, "") == "KCZC 96.5 MHz"
    assert ex._named_from(sl.SOURCE_HD) == "HD Radio"
    assert ex._named_from(sl.SOURCE_RDS) == "RDS RadioText"


# -- sessions ----------------------------------------------------------------


def test_consecutive_clips_at_one_frequency_are_one_session(tmp_path):
    first = make_clip(
        tmp_path,
        [(100, "music", DREAMS)],
        stem="a",
        reason=sl.ENDED_CLIP_LIMIT,
    )
    second = make_clip(
        tmp_path,
        [(50, "music", DREAMS)],
        stem="b",
        started=STARTED + timedelta(seconds=100),
        origin_s=100.0,
    )
    (session,) = ex.sessions([second, first])
    assert session.clips == (first, second)
    assert session.seconds == pytest.approx(150.0)
    assert session.offsets == (0.0, 100.0)
    # ...and the events are on one clock.
    assert max(event.t for event in session.events) == pytest.approx(150.0)


def test_a_gap_or_a_retune_or_another_frequency_is_another_session(tmp_path):
    a = make_clip(tmp_path, [(100, "music", "")], stem="a", reason=sl.ENDED_CLIP_LIMIT)
    b = make_clip(
        tmp_path,
        [(100, "music", "")],
        stem="b",
        started=STARTED + timedelta(seconds=100),
        reason=sl.ENDED_INTERRUPTED,
        gap_s=4.5,
    )
    c = make_clip(
        tmp_path,
        [(100, "music", "")],
        stem="c",
        started=STARTED + timedelta(seconds=204.5),
        reason=sl.ENDED_CLIP_LIMIT,
    )
    d = make_clip(
        tmp_path,
        [(100, "music", "")],
        stem="d",
        started=STARTED + timedelta(seconds=304.5),
        center_hz=98.1e6,
    )
    grouped = ex.sessions([a, b, c, d])
    assert [tuple(clip.path.stem for clip in s.clips) for s in grouped] == [
        ("a", "b"),
        ("c",),
        ("d",),
    ]


def test_a_recording_that_was_stopped_and_started_again_is_two_sessions(tmp_path):
    a = make_clip(tmp_path, [(100, "music", "")], stem="a", reason=sl.ENDED_CLIP_LIMIT)
    b = make_clip(
        tmp_path,
        [(100, "music", "")],
        stem="b",
        started=STARTED + timedelta(seconds=100 + ex.CONTIGUOUS_S + 1),
    )
    assert len(ex.sessions([a, b])) == 2


def test_a_folder_is_read_from_its_notes_alone(tmp_path):
    make_clip(tmp_path, [(60, "music", "")], stem="a", audio=False)
    (session,) = ex.sessions_in(tmp_path)
    assert not session.has_audio
    assert session.center_hz == 94.9e6
    assert session.wall(30.0) == STARTED + timedelta(seconds=30)


# -- the last word, which is a person's --------------------------------------
#
# The rule refused two real records out of eight on a half hour of 96.5 MHz,
# so what it says has to be overrulable. These check that overruling it
# re-measures rather than merely relabels: a row that says 46% music still
# means 46% of the stretch it now covers.


def test_a_boundary_moved_by_hand_is_measured_again_and_judged_again(tmp_path):
    session = session_of(
        tmp_path,
        [(20, "voice", SLOGAN), (90, "music", DREAMS), (40, "voice", SLOGAN)],
    )
    verdicts = ex.Verdicts(session.events)
    (song,) = kept(ex.find_songs(session))

    # Dragged out over the talking on either side: still a song, and the
    # numbers on the row follow the audio rather than being carried over.
    wider = ex.moved(song, 0.0, 150.0, verdicts)
    assert wider.start_s == 0.0 and wider.end_s == 150.0
    assert wider.music < song.music and wider.speech > song.speech
    assert wider.by_hand and wider.tag is song.tag

    # Pulled in to a few seconds: the rule says so in the same words it
    # would have used itself, and the caller decides what to do about it.
    shorter = ex.moved(song, 60.0, 80.0, verdicts)
    assert "too short to be a song" in shorter.refused
    assert not shorter.kept


def test_a_song_renamed_by_hand_keeps_its_stretch_and_loses_the_old_reasons(tmp_path):
    session = session_of(
        tmp_path,
        [(20, "voice", SLOGAN), (90, "music", DREAMS), (40, "voice", SLOGAN)],
    )
    (song,) = kept(ex.find_songs(session))
    fixed = ex.renamed(song, "Fleetwood Mac", "Dreams (Live)")
    assert fixed.display == "Fleetwood Mac - Dreams (Live)"
    assert (fixed.start_s, fixed.end_s) == (song.start_s, song.end_s)
    assert fixed.music == song.music
    assert fixed.tag.reasons == ("named by hand",)
    assert fixed.by_hand and fixed.kept


def test_a_song_added_by_hand_takes_the_station_from_the_recording(tmp_path):
    session = session_of(tmp_path, [(200, "music", "")])
    assert ex.find_songs(session) == []
    verdicts = ex.Verdicts(session.events)
    added = ex.hand_made(session, verdicts, 10.0, 130.0, "Beck", "Loser")
    assert added.display == "Beck - Loser"
    assert added.station == "KUOW"
    assert added.music > 0.9
    assert added.kept and added.by_hand
    assert "added by hand" in added.reasons


def test_save_songs_writes_what_it_is_handed_even_where_the_rule_refused(tmp_path):
    """The whole point of the Songs window, checked to the sample.

    A stretch the rule threw out for not sounding like music is written when
    somebody hands it over, the file says a person chose it, and what comes
    out is the audio that was asked for.
    """
    session = session_of(
        tmp_path,
        [(20, "music", SLOGAN), (90, "voice", "Bobs Motors - Best Deals In Town")],
    )
    (refused,) = ex.find_songs(session)
    assert not refused.kept

    result = ex.save_songs(session, SongLibrary(tmp_path / "Songs"), [refused])
    assert [saved.segment.display for saved in result.saved] == [
        "Bobs Motors - Best Deals In Town"
    ]
    (saved,) = result.saved
    ramp = read_ramp(saved.path)
    assert len(ramp) == pytest.approx(refused.seconds * RATE, abs=RATE)
    assert ramp[0] == int(round(refused.start_s * RATE)) % RAMP


def test_extract_songs_still_reports_what_the_rule_refused(tmp_path):
    """The button that runs the rule on its own keeps its old answer."""
    session = session_of(
        tmp_path,
        [
            (20, "music", SLOGAN),
            (90, "music", DREAMS),
            (30, "music", "Somebody - A Jingle"),
            (40, "voice", SLOGAN),
        ],
    )
    result = ex.extract_songs(session, SongLibrary(tmp_path / "Songs"))
    assert [saved.segment.display for saved in result.saved] == [DREAMS]
    assert [segment.display for segment in result.refused] == ["Somebody - A Jingle"]
    assert "too short" in result.refused[0].refused
    assert result.segments == 2


def test_the_refusal_is_worded_once_and_shared(tmp_path):
    tag = SongTag("Beck", "Loser", ())
    assert "too short to be a song" in ex.judge(tag, 10.0, 1.0, 0.0)
    assert "did not sound like music" in ex.judge(tag, 120.0, 0.0, 0.0)
    assert "did not sound like music" in ex.judge(tag, 120.0, 1.0, 0.9)
    assert ex.judge(tag, 120.0, 1.0, 0.0) == ""


# -- writing -----------------------------------------------------------------


def test_a_song_is_cut_to_the_sample_and_filed_by_the_library(tmp_path):
    session = session_of(
        tmp_path,
        [(20, "voice", SLOGAN), (90, "music", DREAMS), (40, "voice", SLOGAN)],
    )
    library = SongLibrary(tmp_path / "Songs")
    result = ex.extract_songs(session, library)
    assert names(tmp_path / "Songs") == ["Fleetwood Mac - Dreams.wav"]
    (saved,) = result.saved
    assert saved.written.seconds == pytest.approx(96.0)
    ramp = read_ramp(saved.path)
    assert ramp[0] == int(14.0 * RATE) % RAMP
    assert ramp.size == 96 * RATE
    assert library.known("Fleetwood Mac", "Dreams") == 1
    assert result.messages == ("Saved Fleetwood Mac - Dreams - Copy 1 of 5.",)


def test_a_song_across_a_clip_rollover_is_one_file_from_two(tmp_path):
    first = make_clip(
        tmp_path,
        [(30, "music", SLOGAN), (70, "music", DREAMS)],
        stem="a",
        reason=sl.ENDED_CLIP_LIMIT,
    )
    second = make_clip(
        tmp_path,
        [(50, "music", DREAMS), (40, "voice", SLOGAN)],
        stem="b",
        started=STARTED + timedelta(seconds=100),
        origin_s=100.0,
    )
    (session,) = ex.sessions([first, second])
    result = ex.extract_songs(session, SongLibrary(tmp_path / "Songs"))
    (saved,) = result.saved
    assert saved.segment.start_s == pytest.approx(24.0)
    assert saved.segment.end_s == pytest.approx(150.0)
    assert len(saved.written.spans) == 2
    ramp = read_ramp(saved.path).astype(np.int64)
    expected = (np.arange(ramp.size) + 24 * RATE) % RAMP
    assert np.array_equal(ramp, expected)


def test_five_copies_and_then_no_more(tmp_path):
    script = []
    for number in range(MAX_COPIES + 2):
        script += [
            (60, "music", f"Somebody {number} - Song {number}"),
            (60, "music", "Rush - Tom Sawyer"),
        ]
    session = session_of(tmp_path, script)
    result = ex.extract_songs(session, SongLibrary(tmp_path / "Songs"))
    tom = [name for name in names(tmp_path / "Songs") if "Tom Sawyer" in name]
    assert len(tom) == MAX_COPIES
    assert "Rush - Tom Sawyer (5).wav" in tom
    assert sum("Already have" in segment.refused for segment in result.refused) == 2


def test_a_clip_whose_audio_has_gone_is_reported_not_raised(tmp_path):
    session = session_of(
        tmp_path,
        [(20, "voice", SLOGAN), (90, "music", DREAMS), (40, "voice", SLOGAN)],
        audio=False,
    )
    result = ex.extract_songs(session, SongLibrary(tmp_path / "Songs"))
    assert result.saved == ()
    (segment,) = result.refused
    assert "Could not write" in segment.refused
    assert names(tmp_path / "Songs") == []


def test_a_stereo_recording_yields_stereo_songs(tmp_path):
    session = session_of(
        tmp_path,
        [(20, "voice", SLOGAN), (90, "music", DREAMS), (40, "voice", SLOGAN)],
        channels=2,
    )
    (saved,) = ex.extract_songs(session, SongLibrary(tmp_path / "Songs")).saved
    with wave.open(str(saved.path), "rb") as file:
        assert file.getnchannels() == 2


# -- against the live path -----------------------------------------------------

needs_encoder = pytest.mark.skipif(
    not encode.available(), reason="the MP3 encoder is not installed"
)


def test_the_thresholds_sit_between_what_was_measured_off_air():
    """The readings the two thresholds were set from, written down.

    Five real songs and two real breaks off 96.5 MHz. The point of keeping
    them here is that the music shares *overlap* - a rap record read as music
    less often than a news bulletin did - so anybody raising
    `MIN_MUSIC_SHARE` to catch a break will find they have thrown away songs,
    and will find out from this rather than from an empty folder a week
    later. The speech shares do not overlap at all.
    """
    songs = ((0.30, 0.05), (0.53, 0.00), (0.67, 0.03), (0.53, 0.00), (0.46, 0.04))
    breaks = ((0.14, 0.18), (0.37, 0.25))
    for music, speech in songs:
        assert music >= ex.MIN_MUSIC_SHARE
        assert speech <= ex.MAX_SPEECH_SHARE
    for music, speech in breaks:
        assert music < ex.MIN_MUSIC_SHARE or speech > ex.MAX_SPEECH_SHARE


@needs_encoder
def test_songs_are_cut_out_of_what_the_recorder_left_behind(tmp_path):
    """The whole path, on a synthetic station: RadioText through the real
    decoder and its `text_steady` gate into the recorder's notes, an MP3
    written by the real encoder beside them, and the extractor cutting three
    songs out of the pair - learning the station as it goes, and then with
    the whole session known first."""
    from bettersdr.audio import repro as rr
    from tests.test_repro import MUSIC, SPEECH, Clock, Station, Transmitter

    clock = Clock()
    radio = rr.ReproRadio(
        tmp_path, rr.ReproSettings(max_session_s=0.0), rate=RATE, clock=clock
    )
    radio.start()
    play = Station(radio, clock)
    air = Transmitter()
    slogan = "Playing What We Want on 94.9 The Mix"
    programme = [
        (SPEECH, slogan, 20.0),
        (MUSIC, "Fleetwood Mac - Dreams", 80.0),
        (SPEECH, slogan, 30.0),
        (MUSIC, "Beck - Loser", 80.0),
        (SPEECH, slogan, 30.0),
        (MUSIC, "Rush - Tom Sawyer", 80.0),
        (SPEECH, slogan, 40.0),
    ]
    for source, message, seconds in programme:
        for _ in range(int(seconds / 5.0)):
            # Five seconds of radio at a time, with the text re-read from the
            # decoder each time round, which is what the engine does on
            # every block.
            play.play(5.0, source, text=air.send(message, 5.0), stereo=True)
    radio.stop()

    (session,) = ex.sessions_in(tmp_path)
    assert session.format == "mp3"
    assert session.channels == 2
    for whole_session, folder in ((False, "Learning"), (True, "Known")):
        result = ex.extract_songs(
            session, SongLibrary(tmp_path / folder), whole_session=whole_session
        )
        found = sorted(p.name for p in (tmp_path / folder).glob("*.mp3"))
        assert found == [
            "Beck - Loser.mp3",
            "Fleetwood Mac - Dreams.mp3",
            "Rush - Tom Sawyer.mp3",
        ], folder
        assert len(result.refused) == 0
        for saved in result.saved:
            # Each song is the eighty seconds the station named, give or
            # take the lag the decoder and the settling gate add at the
            # start and the slogan's arrival at the end.
            loaded = cut.load(saved.path)
            assert loaded.channels == 2
            assert 70.0 < loaded.seconds < 95.0, saved.path.name
            tags = encode.read_tags(saved.path)
            assert tags.artist and tags.title
            assert "94.9" in tags.album


# -- the dead-air rule -------------------------------------------------------


def test_dead_air_is_what_the_verdicts_called_silence_or_static(tmp_path):
    """No squelch was set, so the sound is all there is to go on."""
    session = session_of(
        tmp_path,
        [
            (10, "silence", ""),
            (5, "voice", ""),
            (20, "silence", ""),
            (6, "voice", ""),
            (1, "silence", ""),
            (4, "voice", ""),
            (30, "noise", ""),
        ],
    )
    found = ex.find_dead_air(session)
    # A verdict at t covers the second before it, so 11..15 is [10, 15];
    # then the margins. The one-second pause inside the second transmission
    # is shorter than a breath and is bridged rather than cut.
    assert found.kept == (
        (10 - ex.PREROLL_S, 15 + ex.HANG_S),
        (35 - ex.PREROLL_S, 46 + ex.HANG_S),
    )
    assert found.transmissions == 2
    assert found.seconds == 76.0
    assert found.dead_share == pytest.approx((76 - 6.5 - 12.5) / 76)
    assert found.worthwhile


def test_an_unclear_reading_is_kept_rather_than_thrown_away(tmp_path):
    session = session_of(tmp_path, [(10, "silence", ""), (3, "unclear", "")])
    (span,) = ex.find_dead_air(session).kept
    assert span == (10 - ex.PREROLL_S, 13.0)


def test_the_squelch_opening_is_kept_whatever_the_sound_read_as(tmp_path):
    """A gate somebody set is a decision, and a transmission it opened for is
    never thrown away on the say-so of a reading that caught its first
    half-second of noise. The last opening runs to the end of the file."""
    session = session_of(
        tmp_path,
        [(40, "noise", "")],
        squelch=[(0.0, False), (5.0, True), (9.0, False), (30.0, True)],
    )
    found = ex.find_dead_air(session)
    assert found.kept == ((4.5, 10.0), (29.5, 40.0))
    assert found.transmissions == 2


def test_a_click_that_opened_the_gate_is_not_a_transmission(tmp_path):
    session = session_of(
        tmp_path,
        [(20, "silence", "")],
        squelch=[(0.0, False), (5.0, True), (5.3, False)],
    )
    found = ex.find_dead_air(session)
    assert found.kept == ()
    assert not found.worthwhile


def test_a_pause_longer_than_a_breath_is_cut_and_a_shorter_one_is_not(tmp_path):
    session = session_of(
        tmp_path,
        [(30, "silence", "")],
        squelch=[
            (0.0, False),
            (2.0, True),
            (4.0, False),
            (4.0 + ex.MIN_GAP_S, True),
            (10.0, False),
            (10.0 + ex.MIN_GAP_S - 0.5, True),
            (15.0, False),
        ],
    )
    found = ex.find_dead_air(session)
    assert found.transmissions == 2
    assert found.kept == ((1.5, 5.0), (6.5, 16.0))


def test_a_recording_that_never_stops_has_no_dead_air_to_remove(tmp_path):
    session = session_of(tmp_path, [(60, "music", DREAMS)])
    found = ex.find_dead_air(session)
    assert found.kept == ((0.0, 60.0),)
    assert found.removed_s == 0.0
    assert not found.worthwhile


def test_dead_air_is_cut_out_to_the_sample_in_both_shapes(tmp_path):
    script = [
        (10, "silence", ""),
        (5, "voice", ""),
        (20, "silence", ""),
        (6, "voice", ""),
    ]
    session = session_of(tmp_path, script)
    found = ex.find_dead_air(session)

    compact = ex.remove_dead_air([session], tmp_path / "Compact")
    (written,) = compact.written
    assert written.path.name.endswith("-compacted.wav")
    # The one file has the pause between the two transmissions left in,
    # and that pause is the recording's own dead air, to the sample.
    joined = ex.spaced(found)
    kept_s = sum(end - start for start, end in joined)
    assert kept_s == pytest.approx(found.kept_s + ex.GAP_S - ex.PREROLL_S - ex.HANG_S)
    assert written.seconds == pytest.approx(kept_s)
    assert compact.removed_s == pytest.approx(found.seconds - kept_s)
    ramp = read_ramp(written.path).astype(np.int64)
    expected = np.concatenate(
        [np.arange(int(start * RATE), int(end * RATE)) % RAMP for start, end in joined]
    )
    assert np.array_equal(ramp, expected)

    each = ex.remove_dead_air([session], tmp_path / "Each", output=ex.PER_TRANSMISSION)
    assert len(each.written) == 2
    for item, (start, end) in zip(each.written, found.kept, strict=True):
        assert item.seconds == pytest.approx(end - start)
        assert read_ramp(item.path)[0] == int(start * RATE) % RAMP
    # Named for the frequency and the local time each one begins and ends,
    # exactly as the recorder names a clip.
    names_each = [p.name for p in sorted((tmp_path / "Each").glob("*.wav"))]
    assert all(name.startswith("RR-94.900MHz-") for name in names_each)
    assert len(names_each) == 2


def test_an_afternoon_of_transmissions_compacts_into_one_file(tmp_path):
    """The recorder already split a squelched channel into a clip per
    transmission, each its own session; compacting the selection joins them
    back into one file with the silence between them gone."""
    # Each clip is the transmission and then the recorder's hang, which the
    # gate had closed on and so reads as silence.
    first = make_clip(
        tmp_path,
        [(4, "voice", ""), (2, "silence", "")],
        stem="a",
        reason=sl.ENDED_SQUELCH,
        squelch=[(0.0, True), (4.0, False)],
    )
    second = make_clip(
        tmp_path,
        [(3, "voice", ""), (2, "silence", "")],
        stem="b",
        started=STARTED + timedelta(minutes=10),
        origin_s=1000.0,
        reason=sl.ENDED_SQUELCH,
        squelch=[(0.0, True), (3.0, False)],
    )
    found = ex.sessions([first, second])
    assert len(found) == 2
    result = ex.remove_dead_air(found, tmp_path / "Out")
    (written,) = result.written
    assert len(written.spans) == 2
    # The first clip's transmission, its hang, and then the pause widened to
    # `GAP_S` out of the recorder's own hang; the second, being last, ends
    # on its margin.
    pause = ex.GAP_S - ex.PREROLL_S
    assert written.seconds == pytest.approx(4.0 + pause + 4.0)
    assert result.removed_s == pytest.approx(11.0 - written.seconds)
    ramp = read_ramp(written.path).astype(np.int64)
    assert ramp[0] == 0
    assert ramp[int((4.0 + pause) * RATE)] == int(1000 * RATE) % RAMP
    result = ex.remove_dead_air(found, tmp_path / "Each", output=ex.PER_TRANSMISSION)
    assert len(result.written) == 2
    assert result.removed_s == pytest.approx(2.0)


def test_the_pause_between_transmissions_is_the_recording_s_own_dead_air(tmp_path):
    """Two transmissions a minute apart in one file are joined with the
    pause asked for between them, taken from the minute that goes, and the
    file is never padded with anything the recording did not hold."""
    session = session_of(
        tmp_path,
        [(5, "voice", ""), (60, "silence", ""), (5, "voice", ""), (5, "silence", "")],
    )
    found = ex.find_dead_air(session)
    assert found.kept == ((0.0, 6.0), (65 - ex.PREROLL_S, 71.0))
    # Widened after the first transmission, to the pause asked for.
    assert ex.spaced(found, ex.DeadAirRule(gap_s=4.0)) == (
        (0.0, 6.0 + (4.0 - ex.PREROLL_S - ex.HANG_S)),
        (65 - ex.PREROLL_S, 71.0),
    )
    # Never narrower than the margins, and the default is wider than them.
    assert ex.spaced(found, ex.DeadAirRule(gap_s=0.0)) == found.kept
    assert ex.DeadAirRule(gap_s=0.0).pause_s == ex.PREROLL_S + ex.HANG_S
    assert ex.spaced(found)[0][1] > found.kept[0][1]
    # A pause longer than the dead air there is takes all of it and no more:
    # the two stretches meet and become one.
    assert ex.spaced(found, ex.DeadAirRule(gap_s=120.0)) == ((0.0, 71.0),)
    # Trailing: the last stretch is widened too, to the end of the file at
    # most, for a session that is joined to the one after it.
    assert ex.spaced(found, ex.DeadAirRule(gap_s=4.0), trailing=True)[1] == (
        65 - ex.PREROLL_S,
        73.5,
    )
    assert ex.spaced(found, ex.DeadAirRule(gap_s=30.0), trailing=True)[1] == (
        65 - ex.PREROLL_S,
        75.0,
    )
    # ...and per transmission is untouched by any of it.
    result = ex.remove_dead_air(
        [session],
        tmp_path / "Each",
        output=ex.PER_TRANSMISSION,
        rule=ex.DeadAirRule(gap_s=10.0),
    )
    assert [w.seconds for w in result.written] == [
        pytest.approx(6.0),
        pytest.approx(6.0 + ex.PREROLL_S),
    ]


def test_a_session_of_nothing_writes_nothing_and_says_so(tmp_path):
    session = session_of(tmp_path, [(30, "silence", "")])
    result = ex.remove_dead_air([session], tmp_path / "Out")
    assert result.written == ()
    assert not (tmp_path / "Out").exists()
    (message,) = result.messages
    assert "nothing but silence and static" in message


def test_a_missing_recording_is_reported_and_the_rest_still_written(tmp_path):
    gone = make_clip(
        tmp_path, [(5, "voice", ""), (10, "silence", "")], stem="gone", audio=False
    )
    here = make_clip(
        tmp_path,
        [(5, "voice", ""), (10, "silence", "")],
        stem="here",
        started=STARTED + timedelta(minutes=1),
        center_hz=162.55e6,
    )
    result = ex.remove_dead_air(
        [ex.Session([gone]), ex.Session([here])], tmp_path / "Out"
    )
    assert len(result.written) == 1
    assert any("no audio" in message for message in result.messages)


def test_a_folder_lists_off_its_notes_with_what_cannot_be_worked_on(tmp_path):
    session_of(
        tmp_path,
        [(20, "voice", SLOGAN), (90, "music", DREAMS), (40, "silence", SLOGAN)],
    )
    write_ramp(tmp_path / "RR-162.550MHz-0901120000-0901120030.wav", 3.0)
    write_ramp(tmp_path / "BetterSDR_20260828_143000Z_98500000Hz_IQ.wav", 1.0)
    rows = ex.listing(tmp_path)
    assert [row.usable for row in rows] == [True, False, False]
    first = rows[0]
    assert first.center_hz == 94.9e6
    assert first.station == "KUOW"
    assert first.seconds == 150.0
    assert first.songs == 1
    assert first.transmissions == 1
    assert first.dead_share == pytest.approx((40 - ex.HANG_S) / 150)
    assert "raw IQ" in rows[1].problem
    assert "no notes" in rows[2].problem


def test_a_recording_still_running_is_listed_but_not_offered(tmp_path):
    clip = make_clip(
        tmp_path, [(5, "voice", "")], stem="RR-94.900MHz-0915143000-recording"
    )
    (row,) = ex.listing(tmp_path)
    assert "still running" in row.problem
    # ...and one a crash left behind under that name is a recording like any
    # other, told apart by its notes having stopped growing.
    old = clip.path.stat().st_mtime - 2 * ex.RUNNING_S
    os.utime(clip.path, (old, old))
    (row,) = ex.listing(tmp_path)
    assert row.usable


def test_dead_air_is_cut_out_of_what_the_recorder_left_behind(tmp_path):
    """The whole path on a two-way channel with no squelch set: the recorder
    writes one MP3 and its notes, the verdicts inside say where the silence
    was, and the compacted file is the talking alone."""
    from bettersdr.audio import repro as rr
    from tests import synth_audio as sa
    from tests.test_repro import SPEECH, Clock, Station

    silence = sa.silence(12.0, seed=3).astype(np.float32)
    clock = Clock()
    radio = rr.ReproRadio(
        tmp_path, rr.ReproSettings(max_session_s=0.0), rate=RATE, clock=clock
    )
    radio.start()
    play = Station(radio, clock)
    for source, seconds in (
        (silence, 20.0),
        (SPEECH, 8.0),
        (silence, 20.0),
        (SPEECH, 6.0),
    ):
        play.play(seconds, source, squelch=None)
    radio.stop()

    (session,) = ex.sessions_in(tmp_path)
    found = ex.find_dead_air(session)
    assert found.transmissions == 2
    assert 10.0 < found.kept_s < 20.0
    result = ex.remove_dead_air([session], tmp_path / "Out")
    (written,) = result.written
    assert written.format == "mp3"
    joined_s = sum(end - start for start, end in ex.spaced(found))
    assert written.seconds == pytest.approx(joined_s, abs=0.2)


def test_a_recording_with_nothing_to_take_out_is_not_copied(tmp_path):
    """A compacted file of one recording with no dead air is the recording
    again, and a copy is not what was asked for."""
    session = session_of(tmp_path, [(60, "music", DREAMS)])
    for output in (ex.COMPACTED, ex.PER_TRANSMISSION):
        result = ex.remove_dead_air([session], tmp_path / "Out", output=output)
        assert result.written == ()
        assert result.removed_s == 0.0
        assert "nothing was written" in result.messages[0]
