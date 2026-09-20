"""The companion file: written a line at a time, read back forgivingly.

Nothing here involves a recorder or a station. `tests/test_repro.py` checks
what `audio/repro.py` decides to put in the file; this checks that whatever it
puts in comes back out, including after a crash, a disk fault or a later
version adding a line nobody here has heard of.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from bettersdr.audio import sessionlog as sl

RATE = 48_000


def lines_of(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_the_first_line_is_the_meta_and_the_last_is_the_end(tmp_path):
    log = sl.SessionLog(tmp_path / "a.rrlog", RATE).start({"center_hz": 98.5e6})
    log.write(sl.TEXT, 48_000, text="Green Day - Brain Stew")
    log.end(96_000, sl.ENDED_STOPPED)
    lines = lines_of(log.path)
    assert lines[0]["e"] == sl.META
    assert lines[0]["center_hz"] == 98.5e6
    assert lines[0]["version"] == sl.FORMAT_VERSION
    assert lines[-1] == {"e": sl.END, "t": 2.0, "reason": sl.ENDED_STOPPED}
    assert not log.active


def test_time_is_frames_over_the_rate_and_nothing_else(tmp_path):
    """The extractor seeks into the *file*, and the file's clock is frames."""
    log = sl.SessionLog(tmp_path / "a.rrlog", RATE).start({})
    log.write(sl.VERDICT, 12_345, kind="music")
    assert lines_of(log.path)[-1]["t"] == pytest.approx(12_345 / RATE, abs=1e-3)


def test_every_line_is_on_the_disk_the_moment_it_is_written(tmp_path):
    """A session cut short by a crash leaves a log that is merely shorter."""
    log = sl.SessionLog(tmp_path / "a.rrlog", RATE).start({})
    log.write(sl.SQUELCH, 0, open=True)
    # Read while the writer still has the file open, and without closing it.
    assert len(lines_of(log.path)) == 2
    log.end(0, sl.ENDED_STOPPED)


def test_a_log_reads_back_as_meta_and_events(tmp_path):
    log = sl.SessionLog(tmp_path / "a.rrlog", RATE).start({"mode": "wfm"})
    log.write(sl.SQUELCH, 0, open=None)
    log.write(sl.TEXT, 4_800, text="Beck - Loser")
    log.write(sl.VERDICT, 48_000, kind="music", conf=0.8, db=-20.0)
    log.end(96_000, sl.ENDED_CLIP_LIMIT)
    read = sl.read(log.path)
    assert read.meta["mode"] == "wfm"
    kinds = [event.kind for event in read.events]
    assert kinds == [sl.SQUELCH, sl.TEXT, sl.VERDICT, sl.END]
    assert next(read.of(sl.TEXT)).get("text") == "Beck - Loser"
    assert next(read.of(sl.SQUELCH)).get("open") is None
    assert read.ended is not None and read.ended.get("reason") == sl.ENDED_CLIP_LIMIT
    assert read.seconds == pytest.approx(2.0)
    assert read.skipped == 0


def test_a_log_cut_off_mid_line_still_yields_everything_before_it(tmp_path):
    log = sl.SessionLog(tmp_path / "a.rrlog", RATE).start({})
    log.write(sl.TEXT, 0, text="one")
    log.write(sl.TEXT, 48_000, text="two")
    log._discard()
    with open(log.path, "a", encoding="utf-8") as file:
        file.write('{"e": "text", "t": 3.0, "te')
    read = sl.read(log.path)
    assert [event.get("text") for event in read.of(sl.TEXT)] == ["one", "two"]
    assert read.skipped == 1
    assert read.ended is None


def test_a_line_nobody_has_heard_of_is_kept_not_refused(tmp_path):
    path = tmp_path / "a.rrlog"
    path.write_text(
        '{"e": "meta", "t": 0, "version": 99}\n'
        '{"e": "weather", "t": 1.5, "rain": true}\n'
        "not json at all\n"
        '["a list", "not an object"]\n'
        '{"e": "text", "t": "soon", "text": "bad time"}\n'
        '{"e": "end", "t": 2.0, "reason": "stopped"}\n',
        encoding="utf-8",
    )
    read = sl.read(path)
    assert read.meta["version"] == 99
    assert [event.kind for event in read.events] == ["weather", sl.END]
    assert read.events[0].get("rain") is True
    assert read.skipped == 3


def test_a_log_that_cannot_be_opened_fails_quietly(tmp_path):
    """The recording is what matters; the notes must never be able to stop it."""
    blocked = tmp_path / "file"
    blocked.write_text("in the way")
    log = sl.SessionLog(blocked / "a.rrlog", RATE).start({})
    assert log.failed
    assert not log.active
    # ...and every later call is a no-op rather than a second fault.
    log.write(sl.TEXT, 0, text="x")
    log.end(0, sl.ENDED_STOPPED)
    log.rename(tmp_path / "b.rrlog")
    log.delete()


def test_something_json_cannot_write_marks_the_log_failed(tmp_path):
    log = sl.SessionLog(tmp_path / "a.rrlog", RATE).start({})
    log.write(sl.TEXT, 0, text=object())
    assert log.failed
    assert not log.active
    # The lines before it are still on the disk and still readable.
    assert sl.read(log.path).meta["version"] == sl.FORMAT_VERSION


def test_a_numpy_scalar_is_written_as_the_plain_value_it_stands_for(tmp_path):
    """The squelch gate arrives as np.bool_ and a level as np.float64.

    The first real airband recording lost every line after its header to
    exactly this: json.dumps refused the gate, the log closed itself, and the
    Recordings screen called ninety seconds of chatter empty.
    """
    log = sl.SessionLog(tmp_path / "a.rrlog", RATE).start({})
    log.write(sl.SQUELCH, 0, open=np.bool_(True))
    log.write(sl.VERDICT, RATE, kind="voice", conf=np.float32(0.5), db=np.float64(-20))
    log.end(2 * RATE, sl.ENDED_STOPPED)
    assert not log.failed
    read = sl.read(log.path)
    assert [e.kind for e in read.events] == [sl.SQUELCH, sl.VERDICT, sl.END]
    assert read.events[0].get("open") is True
    assert read.events[1].get("db") == -20.0


def test_a_rename_and_a_delete_follow_the_audio(tmp_path):
    log = sl.SessionLog(tmp_path / "a.rrlog", RATE).start({})
    log.end(0, sl.ENDED_STOPPED)
    log.rename(tmp_path / "b.rrlog")
    assert not (tmp_path / "a.rrlog").exists()
    assert log.path == tmp_path / "b.rrlog"
    log.delete()
    assert not (tmp_path / "b.rrlog").exists()


def test_the_log_lives_beside_its_recording_with_the_same_stem():
    audio = "RR-98.500MHz-0915143012-0915151012.mp3"
    assert sl.log_path(audio).name == "RR-98.500MHz-0915143012-0915151012.rrlog"
    assert sl.log_path("x.wav").name == "x.rrlog"
