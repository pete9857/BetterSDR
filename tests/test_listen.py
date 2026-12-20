"""The listening screen as the redesign left it (Amendment 27, step 3).

Built on an engine that was never started, which is enough for everything
here: no test touches the dongle, and the stores it is handed have no path,
so nothing is written anywhere.
"""

from __future__ import annotations

import os

import pytest
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from bettersdr.core.bookmarks import BookmarkStore
from bettersdr.core.engine import Engine
from bettersdr.core.history import History
from bettersdr.decode import hdradio
from bettersdr.decode.hdradio import HdProgram
from bettersdr.scan.classifier import classify
from bettersdr.scan.detector import Detection
from bettersdr.ui import theme
from bettersdr.ui.levels import Level
from bettersdr.ui.listen_view import ListenView, bookmark_texts, walk_texts
from bettersdr.ui.widgets.bookmarkpopup import (
    EDIT_TITLE,
    NEW_TITLE,
    BookmarkPopup,
    chosen_name,
)
from bettersdr.ui.widgets.elided import ClampedLabel, clamp_lines
from bettersdr.ui.widgets.icons import glyph

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# What the window's 900 px minimum leaves the page, less the rail.
NARROWEST_PAGE = 824


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


def _view(level: Level = Level.STANDARD, width: int = 1200) -> ListenView:
    view = ListenView(
        Engine(sample_rate=2_400_000),
        level=level,
        bookmarks=BookmarkStore(),
        history=History(),
    )
    view.resize(width, 700)
    view.show()
    QApplication.processEvents()
    return view


def _row_shown(widget: QWidget) -> bool:
    """Whether a column row is on screen, the wrapper and all."""
    row = widget.property("panelRow")
    return (row if isinstance(row, QWidget) else widget).isVisible()


# -- the frequency row ------------------------------------------------------


def test_the_discover_buttons_say_what_they_walk_and_give_it_up_last():
    texts = walk_texts("Previous", "<", before=True)
    assert texts == ("<  Previous found", "<  Previous", "<")
    assert walk_texts("Next", ">", before=False)[0] == "Next found  >"


def test_the_row_fits_the_narrowest_window_at_every_level(app):
    for level in Level:
        view = _view(level, NARROWEST_PAGE)
        assert view.minimumSizeHint().width() <= NARROWEST_PAGE
        # Room for the word, if not for "found".
        assert view.previous_found.text().endswith("Previous")


def test_the_two_walk_buttons_are_always_the_same_width(app):
    for width in (NARROWEST_PAGE, 1200, 2480):
        view = _view(Level.STANDARD, width)
        assert view.previous_found.width() == view.next_found.width()
    assert view.previous_found.text() == f"{glyph('left')}  Previous found"
    assert view.next_found.text() == f"Next found  {glyph('right')}"


def test_the_dial_buttons_sit_against_the_digits(app):
    view = _view(Level.STANDARD, 1800)
    readout = view.frequency.geometry()
    assert view.tune_down.geometry().right() < readout.left()
    assert readout.left() - view.tune_down.geometry().right() <= 8
    assert view.tune_up.geometry().left() - readout.right() <= 8


# -- the bookmark button ----------------------------------------------------


def _popup(view: ListenView) -> BookmarkPopup:
    view.save_star.click()
    QApplication.processEvents()
    popup = view.bookmark_popup
    assert popup is not None and popup.isVisible()
    return popup


def test_the_bookmark_button_says_what_it_does():
    """The star alone was a symbol to already know (2026-12-19)."""
    star, filled = glyph("star"), glyph("star-filled")
    assert bookmark_texts(False) == (
        f"{star}  Bookmark frequency",
        f"{star}  Bookmark",
        star,
    )
    assert bookmark_texts(True)[0] == f"{filled}  Bookmarked"
    assert bookmark_texts(True)[-1] == filled


def test_the_bookmark_button_names_the_frequency_as_it_saves_it(app):
    """Nothing is saved until the pop-up's Save, under the name typed."""
    view = _view()
    hz = view.engine.center_hz
    assert view.save_star.text() == bookmark_texts(False)[0]
    popup = _popup(view)
    assert popup.title.text() == NEW_TITLE
    assert not popup.remove_button.isVisible()
    # Not yet saved, and the click did not light the button on its own.
    assert view.bookmarks.find(hz) is None
    assert not view.save_star.isChecked()

    popup.name.setText("  The morning show ")
    popup.save_button.click()
    QApplication.processEvents()
    entry = view.bookmarks.find(hz)
    assert entry is not None and entry.name == "The morning show"
    assert not entry.pinned
    assert view.save_star.isChecked()
    assert view.save_star.text() == bookmark_texts(True)[0]
    assert view.bookmark_popup is None


def test_cancelling_the_pop_up_saves_nothing(app):
    view = _view()
    popup = _popup(view)
    popup.name.setText("Not this one")
    popup.cancel_button.click()
    QApplication.processEvents()
    assert view.bookmarks.find(view.engine.center_hz) is None
    assert not view.save_star.isChecked()


def test_a_cleared_name_falls_back_to_the_suggestion(app):
    assert chosen_name("   ", "FM Radio") == "FM Radio"
    assert chosen_name("KUOW  news", "FM Radio") == "KUOW news"
    view = _view()
    popup = _popup(view)
    suggested = popup.name.text()
    popup.name.clear()
    popup.save_button.click()
    assert view.bookmarks.find(view.engine.center_hz).name == suggested


def test_a_saved_frequency_opens_the_pop_up_to_rename_or_remove(app):
    view = _view()
    hz = view.engine.center_hz
    _popup(view).save_button.click()
    QApplication.processEvents()

    popup = _popup(view)
    assert popup.title.text() == EDIT_TITLE
    assert popup.remove_button.isVisible()
    popup.name.setText("Renamed")
    popup.save_button.click()
    QApplication.processEvents()
    assert view.bookmarks.find(hz).name == "Renamed"
    assert len(view.bookmarks) == 1

    _popup(view).remove_button.click()
    QApplication.processEvents()
    assert view.bookmarks.find(hz) is None
    assert not view.save_star.isChecked()
    assert view.save_star.text() == bookmark_texts(False)[0]


def test_the_group_is_offered_from_standard(app):
    simple = _popup(_view(Level.SIMPLE))
    assert simple.group.isHidden()
    simple.reject()
    QApplication.processEvents()
    standard = _popup(_view(Level.STANDARD))
    assert not standard.group.isHidden()
    standard.reject()


def test_saving_does_not_move_the_digits(app):
    """Both wordings are measured, so the button keeps its width."""
    view = _view(Level.STANDARD, 1800)
    before = view.frequency.geometry()
    _popup(view).save_button.click()
    QApplication.processEvents()
    assert view.save_star.isChecked()
    assert view.frequency.geometry() == before


def test_the_bookmark_button_follows_a_change_made_elsewhere(app):
    view = _view()
    _popup(view).save_button.click()
    entry = view.bookmarks.find(view.engine.center_hz)
    view.bookmarks.remove(entry)
    view._sync_save_button()
    assert not view.save_star.isChecked()


def test_the_bookmark_button_is_there_at_every_level(app):
    """Saving a station you like is the most beginner thing there is."""
    for level in Level:
        view = _view(level)
        assert view.save_star.isVisible()
        assert not hasattr(view, "save_button")


def test_the_bookmark_button_keeps_its_words_on_a_usual_window(app):
    view = _view(Level.STANDARD, 1200)
    assert view.save_star.text() == bookmark_texts(False)[0]


# -- HD Radio programmes in a bookmark (2026-12-19) ------------------------

KUOW = 94_900_000
needs_hd = pytest.mark.skipif(not hdradio.available(), reason="no HD Radio decoder")


def _on_hd(view: ListenView, program: int) -> None:
    """Playing a programme of a station that has listed two."""
    view.tune_to(KUOW, "wfm", 200_000.0)
    view.hd.setChecked(True)
    view._hd_programs = (HdProgram(0), HdProgram(1))
    view.engine.set_hd_program(program)
    view._sync_save_button()


def _caption(popup: BookmarkPopup) -> str:
    return next(
        label.text()
        for label in popup.findChildren(QLabel)
        if label.property("role") == "caption" and "MHz" in label.text()
    )


@needs_hd
def test_a_bookmark_saved_on_hd2_keeps_the_programme(app):
    view = _view()
    _on_hd(view, 1)
    popup = _popup(view)
    assert _caption(popup) == "94.9 MHz HD2"
    assert popup.name.text().endswith(" HD2")
    popup.save_button.click()
    QApplication.processEvents()
    entry = view.bookmarks.find(KUOW, program=1)
    assert entry is not None and entry.hd_program == 1
    assert view.bookmarks.find(KUOW) is None
    assert view.save_star.isChecked()

    # HD1 is another station, and not saved yet.
    view.engine.set_hd_program(0)
    view._sync_save_button()
    assert not view.save_star.isChecked()
    popup = _popup(view)
    assert _caption(popup) == "94.9 MHz HD1"
    assert not popup.name.text().endswith("HD1")
    popup.save_button.click()
    assert [e.hd_program for e in view.bookmarks] == [0, 1]


@needs_hd
def test_hd1_saved_over_a_station_saved_without_hd_teaches_it_hd(app):
    view = _view()
    view.tune_to(KUOW, "wfm", 200_000.0)
    _popup(view).save_button.click()
    QApplication.processEvents()
    assert view.bookmarks.find(KUOW).hd_program is None
    _on_hd(view, 0)
    popup = _popup(view)
    assert popup.title.text() == EDIT_TITLE
    popup.save_button.click()
    assert len(view.bookmarks) == 1
    assert view.bookmarks.find(KUOW).hd_program == 0


@needs_hd
def test_hd_still_being_looked_for_is_not_saved_as_hd(app):
    """A station that has not listed its programmes may have none."""
    view = _view()
    view.tune_to(KUOW, "wfm", 200_000.0)
    view.hd.setChecked(True)
    popup = _popup(view)
    assert _caption(popup) == "94.9 MHz"
    popup.save_button.click()
    assert view.bookmarks.find(KUOW).hd_program is None


@needs_hd
def test_recalling_an_hd2_bookmark_turns_hd_on_at_that_programme(app):
    view = _view()
    view.hd.setChecked(False)
    view.tune_to(KUOW, "wfm", 200_000.0, hd_program=1)
    assert view.hd.isChecked()
    assert view.engine.hd_enabled
    assert view.engine.hd_program == 1


@needs_hd
def test_recalling_a_bookmark_without_hd_leaves_the_switch_alone(app):
    view = _view()
    view.hd.setChecked(False)
    view.tune_to(KUOW, "wfm", 200_000.0)
    assert not view.hd.isChecked() and not view.engine.hd_enabled
    view.hd.setChecked(True)
    view.tune_to(96_500_000, "wfm", 200_000.0)
    assert view.hd.isChecked() and view.engine.hd_program == 0


def test_an_hd_bookmark_on_a_channel_hd_cannot_be_on_is_heard_without_it(app):
    """Its mode changed on the Bookmarks page: the switch is not offered."""
    view = _view()
    view.hd.setChecked(False)
    view.tune_to(KUOW, "nfm", 12_500.0, hd_program=1)
    assert not view.hd.isChecked() and not view.engine.hd_enabled


# -- the record buttons -----------------------------------------------------


def test_the_record_buttons_are_red_and_say_how_to_stop(app):
    view = _view(Level.EXPERT)
    for button, idle, busy in (
        (view.repro_button, "Record everything on this frequency", "Stop recording"),
        (view.record_iq, "Record raw IQ", "Stop recording IQ"),
    ):
        assert button.property("role") == "record"
        assert button.text() == f"{glyph('record')}  {idle}"
        # Set the way the view takes it back up: with its signals blocked.
        button.blockSignals(True)
        button.setChecked(True)
        button.blockSignals(False)
        assert button.text() == f"{glyph('stop-filled')}  {busy}"
        button.blockSignals(True)
        button.setChecked(False)
        button.blockSignals(False)
        assert button.text() == f"{glyph('record')}  {idle}"


# -- the column -------------------------------------------------------------


def test_broadcast_switches_are_offered_only_where_they_can_work(app):
    view = _view(Level.STANDARD)
    view.mode.setCurrentIndex(view.mode.findData("wfm"))
    assert _row_shown(view.stereo) and _row_shown(view.rds)
    assert not _row_shown(view.pager) and not _row_shown(view.digital_voice)

    view.mode.setCurrentIndex(view.mode.findData("nfm"))
    assert not _row_shown(view.stereo) and not _row_shown(view.rds)
    assert _row_shown(view.pager) and _row_shown(view.digital_voice)
    assert view.dmr_slot.isVisible()

    view.mode.setCurrentIndex(view.mode.findData("am"))
    for widget in (view.stereo, view.rds, view.pager, view.digital_voice):
        assert not _row_shown(widget)
    assert not view.dmr_slot.isVisible()


def test_a_hidden_field_takes_its_caption_with_it(app):
    """"Slot to hear" left over nothing on an FM station."""
    view = _view(Level.STANDARD)
    view.mode.setCurrentIndex(view.mode.findData("wfm"))
    caption = view.dmr_slot.property("panelCaption")
    assert isinstance(caption, QWidget)
    assert not caption.isVisible()
    view.mode.setCurrentIndex(view.mode.findData("nfm"))
    assert caption.isVisible()


def test_a_section_with_nothing_that_applies_loses_its_heading(app):
    view = _view(Level.STANDARD)
    view.mode.setCurrentIndex(view.mode.findData("am"))
    view._refresh_hd(None)
    section = next(
        s for s in view.panel._sections if s.key == "additional-broadcast-options"
    )
    assert not section.header.isVisible()


def test_a_switch_out_of_sight_keeps_its_setting(app):
    view = _view(Level.STANDARD)
    view.mode.setCurrentIndex(view.mode.findData("wfm"))
    view.rds.setChecked(False)
    view.mode.setCurrentIndex(view.mode.findData("am"))
    view.mode.setCurrentIndex(view.mode.findData("wfm"))
    assert not view.rds.isChecked()
    assert not view.engine.rds_enabled


def test_the_drop_downs_read_whole(app):
    """At six characters the Output box said "System defa" at every size."""
    view = _view(Level.EXPERT, NARROWEST_PAGE)
    view.mode.setCurrentIndex(view.mode.findData("nfm"))
    QApplication.processEvents()
    for box in (view.audio_device, view.dmr_slot):
        text = box.itemText(0)
        assert box.width() > box.fontMetrics().horizontalAdvance(text) + 20, text


def test_a_heading_that_stops_being_first_measures_itself_again(app):
    """Recently played's text sat on its own rule at Standard (2026-12-18).

    At Simple on the AM band it is the first heading, drawn without the room
    above it; going to Standard made it an ordinary heading again under the
    old size, and made Sound and tuning first under the ordinary one.
    """
    from bettersdr.ui.widgets.panel import ControlPanel

    column = ControlPanel()
    top = column.section("Top", Level.SIMPLE)
    top.add_wide(QWidget(), Level.STANDARD)
    second = column.section("Second", Level.SIMPLE)
    second.add_wide(QWidget(), Level.SIMPLE)
    third = column.section("Third", Level.SIMPLE)
    third.add_wide(QWidget(), Level.SIMPLE)
    column.resize(300, 600)
    column.set_level(Level.SIMPLE)
    column.show()
    QApplication.processEvents()
    assert second.header.height() < third.header.height()

    column.set_level(Level.STANDARD)
    QApplication.processEvents()
    assert second.header.height() == third.header.height()
    assert top.header.height() < third.header.height()


def test_the_window_box_says_what_the_radio_is_running_at(app):
    """It said 2.40 MS/s over 240 kS/s on the AM band at launch."""
    view = _view(Level.EXPERT)
    view.engine.set_sample_rate(240_000)
    view._sync_sample_rate()
    assert view.sample_rate.currentData() == 240_000


def test_a_card_pressed_mid_sweep_is_listened_to_through_its_own_window(app):
    """The fault as reported (2026-12-18), through the screen's own path: AM
    1150 kHz, a scan of 2 m, and a repeater's card pressed before the sweep
    let go. The picture came up at 240 kHz and would not zoom out, because
    the sweep handed back the AM window when it ended."""
    from tests.test_engine import FakeScanReader

    view = _view()
    engine = view.engine
    engine.reader = FakeScanReader()
    engine.center_hz = 1_150_000
    engine.sample_rate = 240_000
    engine.start_scan(144e6, 148e6)
    engine._drain_commands()

    repeater = classify(
        Detection(
            center_hz=146_959_581,
            bandwidth_hz=12_500,
            peak_hz=146_959_581,
            peak_dbfs=-10.0,
            floor_dbfs=-30.0,
        )
    )
    engine.stop_scan()
    view.show_signal(repeater)
    engine._drain_commands()
    assert engine.center_hz == 146_959_581
    assert engine.sample_rate == 2_400_000
    view._sync_sample_rate()
    assert view.sample_rate.currentData() == 2_400_000


# -- the band's description -------------------------------------------------


def test_a_description_is_held_to_two_lines_and_says_where_it_was_cut(app):
    font = QFont("Segoe UI")
    font.setPixelSize(13)
    text = (
        "Ordinary AM radio stations. These travel a long way at night, when the "
        "signal bounces off the upper atmosphere, so you may hear places "
        "hundreds of miles away."
    )
    lines = clamp_lines(text, font, 300, 2)
    assert len(lines) == 2
    assert lines[-1].endswith("…")
    assert clamp_lines("Short.", font, 300, 2) == ["Short."]
    assert clamp_lines("", font, 300, 2) == []


def test_the_label_keeps_its_height_and_offers_the_rest(app):
    label = ClampedLabel(2)
    label.resize(260, label.height())
    label.setText("Short.")
    height = label.height()
    assert label.toolTip() == ""
    label.setText("word " * 80)
    assert label.height() == height
    assert label.clamped
    assert label.toolTip().startswith("word word")
