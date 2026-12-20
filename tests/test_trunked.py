"""The Trunked page as redesigned (Amendment 27, step 5).

The review found a page whose calls got the least room on it: three boxes
across the top, a third column of system details, and a ledger squeezed
under the calls that scrolled sideways. The user chose three things: the
side panel as tabs, Play calls remembered where the decoder is installed,
and the systems read before offered back. These tests build the page
against a stub engine and a stub installer, so they never touch a radio or
depend on what this machine has downloaded.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from bettersdr.audio.repro import ReproStatus
from bettersdr.core import plugins
from bettersdr.core.engine import TrunkUpdate
from bettersdr.core.settings import Settings
from bettersdr.decode import p25
from bettersdr.decode import p25follow as follow
from bettersdr.decode.p25 import Call, Channel, P25State, Talkgroup, Tsbk
from bettersdr.ui import shell, theme
from bettersdr.ui.levels import Level
from bettersdr.ui.trunk_view import (
    MARK_ROLE,
    SIDE_BY_SIDE_PX,
    SIDE_PX,
    TAB_MESSAGES,
    TAB_SYSTEM,
    TrunkView,
    side_panel_px,
)
from bettersdr.ui.widgets import trunkcard
from tests import synth_p25 as synth

CONTROL_HZ = 854_487_500
INSTALLED = plugins.Installed("2.14.1", Path("C:/p/v2.14.1"), Path("C:/p/v2.14.1/x.exe"))
SLOTTED = Channel(number=0x2000 | 395, frequency_hz=853_475_000, slot=1, tdma=True)


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


class StubEngine:
    """As much of the engine as the Trunked page asks of it."""

    scanning = False
    monitoring = False
    receiving_adsb = False
    muted = False

    def __init__(self) -> None:
        self.receiving_trunk = False
        self.update: TrunkUpdate | None = None
        self.prefs = follow.FollowPrefs()
        self.trunk_recording = ReproStatus()
        self.started: list[int] = []
        self.recording_dir = Path("C:/nowhere")
        self.record_settings = None

    @property
    def trunk_follow(self) -> follow.FollowPrefs:
        return self.prefs

    def set_trunk_follow(self, prefs: follow.FollowPrefs) -> None:
        self.prefs = prefs

    def trunk_update(self) -> TrunkUpdate | None:
        return self.update

    def start_trunk(self, hz: float) -> None:
        self.receiving_trunk = True
        self.started.append(int(hz))
        self.update = TrunkUpdate(P25State(), int(hz), int(hz), prefs=self.prefs)

    def stop_trunk(self) -> None:
        self.receiving_trunk = False

    def set_trunk_names(self, names) -> None:
        pass

    def set_trunk_recording_settings(self, settings) -> None:
        self.record_settings = settings

    def start_trunk_recording(self) -> None:
        self.trunk_recording = ReproStatus(enabled=True)

    def stop_trunk_recording(self) -> None:
        self.trunk_recording = ReproStatus()


class StubInstaller:
    """The voice decoder, installed or not, with nothing fetched."""

    def __init__(self, installed: bool = True) -> None:
        self.state = plugins.InstallState(installed=INSTALLED if installed else None)

    def refresh(self) -> None:
        pass

    def check(self) -> None:
        pass

    def cancel(self) -> None:
        pass

    def install(self) -> None:
        pass

    def remove(self) -> None:
        self.state = plugins.InstallState()


def identified(**changes) -> P25State:
    """A system that has said who it is, from the synthetic messages."""
    decoder = p25.P25Decoder()
    for when, block in enumerate(
        (
            synth.iden_up_tdma(2, 851_012_500, 12_500),
            synth.network_status(0xA1B2C, 0x3AB, 1),
            synth.rfss_status(0x3AB, 1, 27, 1),
        )
    ):
        decoder.feed(Tsbk.from_bytes(block, float(when), 0x293))
    state = decoder.snapshot(40.0, frames=500, bad=0, last_frame=39.9)
    return replace(state, **{"vendor": "Motorola", **changes})


def call(talkgroup: int, started: float = 30.0) -> Call:
    return Call(talkgroup, None, 1010166, SLOTTED, False, False, 4, started, 39.0)


def heard(talkgroup: int, *, encrypted: int = 1, clear: int = 1) -> Talkgroup:
    return Talkgroup(talkgroup, 3, 1.0, 35.0, 65.0, encrypted, clear, 2_757_051, False)


def page(
    engine: StubEngine | None = None,
    level: Level = Level.STANDARD,
    settings: Settings | None = None,
    installed: bool = True,
    size: tuple[int, int] = (1400, 800),
) -> TrunkView:
    view = TrunkView(
        engine or StubEngine(),
        level=level,
        settings=settings,
        installer=StubInstaller(installed),
    )
    view.resize(*size)
    view.show()
    view.start()
    QApplication.processEvents()
    return view


def reading(engine: StubEngine, state: P25State, **fields) -> None:
    """The engine reading `state` on the control channel."""
    engine.receiving_trunk = True
    engine.update = TrunkUpdate(
        state, CONTROL_HZ, CONTROL_HZ, prefs=engine.prefs, **fields
    )


# -- the page's shape -------------------------------------------------------------


def test_before_the_first_session_the_page_is_its_explanation(app):
    engine = StubEngine()
    view = page(engine, level=Level.SIMPLE)
    assert view.body.currentIndex() == 0
    assert view.intro.isVisible()
    # The paragraph says where a control channel is found, at this level.
    said = " ".join(label.text() for label in view.intro_body)
    assert "RadioReference" in said and "Trunked Radio" not in said
    view.set_level(Level.STANDARD)
    said = " ".join(label.text() for label in view.intro_body)
    assert "Trunked Radio" in said
    # The calls bar is already there: voice can be set up before Listen, and
    # Play calls chosen. What acts on calls waits for there to be some.
    assert view.calls_bar.isVisible() and view.play_calls.isVisible()
    assert view.hold_row.isHidden() and view.record_button.isHidden()
    view._listen_clicked()
    QApplication.processEvents()
    assert view.hold_row.isVisible() and view.record_button.isVisible()
    assert engine.started == [view._entered_hz()]
    assert view.body.currentIndex() == 1
    assert view.listen_button.text() == "Stop"
    # Stopped, the lists stay: what they hold is what was read.
    view._listen_clicked()
    view._tick()
    assert view.body.currentIndex() == 1
    assert view.empty.text() == trunkcard.STOPPED


def test_the_side_panel_is_tabs_that_follow_the_level(app):
    view = page(level=Level.SIMPLE)
    assert not view.tabs.isTabVisible(TAB_SYSTEM)
    assert not view.tabs.isTabVisible(TAB_MESSAGES)
    view.set_level(Level.STANDARD)
    assert view.tabs.isTabVisible(TAB_SYSTEM)
    assert not view.tabs.isTabVisible(TAB_MESSAGES)
    view.set_level(Level.EXPERT)
    assert view.tabs.isTabVisible(TAB_MESSAGES)
    # The names menu is in the tab bar's corner, and about Heard alone.
    assert not view.names_corner.isHidden() and not view.names_button.isHidden()
    view.tabs.setCurrentIndex(TAB_SYSTEM)
    assert view.names_corner.isHidden()
    # A tab levelled away is never left showing.
    view.tabs.setCurrentIndex(TAB_MESSAGES)
    view.set_level(Level.SIMPLE)
    assert view.tabs.currentIndex() == 0
    assert not view.names_corner.isHidden() and view.names_button.isHidden()


def test_the_side_panel_is_beside_the_calls_on_a_wide_page_and_under_them_below(app):
    view = page(size=(SIDE_BY_SIDE_PX + 200, 800))
    assert view.side_by_side
    view.resize(SIDE_BY_SIDE_PX - 100, 700)
    QApplication.processEvents()
    assert not view.side_by_side
    # Beside the calls it follows the window wider - the 1280 width was kept
    # all the way up to 2560 once - until the handle is dragged.
    view.resize(1300, 800)
    QApplication.processEvents()
    narrow = view.split.sizes()[1]
    view.resize(2400, 800)
    QApplication.processEvents()
    assert view.split.sizes()[1] > narrow
    view.split.moveSplitter(1700, 1)
    QApplication.processEvents()
    dragged = view.split.sizes()[1]
    view.resize(2200, 800)
    QApplication.processEvents()
    assert view.split.sizes()[1] == dragged
    low, high = SIDE_PX
    assert side_panel_px(900) == low
    assert side_panel_px(2560) == high
    assert low <= side_panel_px(1600) <= high


def test_heard_never_scrolls_sideways_at_its_narrowest(app):
    """Step 1's pictures found it scrolling sideways, even at 1920 px."""
    engine = StubEngine()
    view = page(engine, level=Level.STANDARD, size=(SIDE_BY_SIDE_PX + 10, 800))
    state = identified(talkgroups=(heard(65_000), heard(3101)))
    reading(engine, state)
    view._tick()
    QApplication.processEvents()
    header = view.heard.header()
    numbers = sum(header.sectionSize(column) for column in range(1, header.count()))
    room = view.heard.viewport().width()
    # The numbers fit beside a name column still wide enough to read.
    assert numbers + 110 <= room, (numbers, room)
    assert header.sectionSize(0) >= 110


def test_calls_are_cards_in_as_many_columns_as_the_room_holds(app):
    engine = StubEngine()
    view = page(engine, level=Level.SIMPLE, size=(2480, 1300))
    reading(engine, identified(calls=tuple(call(tg) for tg in (1, 2, 3, 4))))
    view._started = True
    view._tick()
    QApplication.processEvents()
    assert view.grid.columns >= 2
    assert len(view.grid.cards) == 4
    assert not view.empty.isVisible()


def test_no_card_runs_off_its_column_at_expert(app):
    """Expert's line of radio, channel and priority made a card wider than
    the grid's columns, and the second card ran under the side panel with
    its Hold and Skip out of sight."""
    engine = StubEngine()
    calls = tuple(
        replace(call(tg), source=2_759_393, priority=4, encrypted=False)
        for tg in (1821, 109, 2403, 3771)
    )
    for size in ((900, 600), (1300, 760), (1900, 1000), (2480, 1300)):
        view = page(engine, level=Level.EXPERT, size=size)
        reading(engine, identified(calls=calls))
        view._tick()
        QApplication.processEvents()
        room = view.call_area.viewport()
        for card in view.grid.cards:
            right = card.mapTo(room, card.rect().topRight()).x()
            assert right <= room.width(), (size, right, room.width())
            assert card.width() >= card.minimumSizeHint().width(), size
        view.stop()


# -- the status line ---------------------------------------------------------------


def test_a_call_being_played_is_said_on_the_status_line_not_a_lost_channel(app):
    engine = StubEngine()
    view = page(engine)
    target = follow.Target(3101, 853_475_000, 1, True, 0x2000 | 395, 10.0)
    reading(engine, identified(last_frame=30.0), following=target)
    view._tick()
    assert view.status.text() == trunkcard.AWAY
    # And the bar along the bottom names the talkgroup.
    assert view.playing_name() == "Talkgroup 3101"
    now = shell.describe(
        center_hz=1e8, receiving_trunk=True, trunk_call=view.playing_name()
    )
    assert now.title == "Talkgroup 3101" and "Playing a call" in now.subtitle


# -- Play calls, remembered --------------------------------------------------------


def test_play_calls_left_on_is_on_next_time_and_waits_for_listen(app, tmp_path):
    """Remembered, but not acted on at launch: handing it to the engine lifts
    the launch silence, so it goes across when Listen is pressed."""
    settings = Settings(tmp_path / "settings.json")
    settings["trunk_play_calls"] = True
    engine = StubEngine()
    view = page(engine, settings=settings)
    assert view.play_calls.isChecked()
    assert not engine.prefs.enabled
    view._listen_clicked()
    assert engine.prefs.enabled


def test_play_calls_is_not_taken_up_without_a_decoder(app, tmp_path):
    settings = Settings(tmp_path / "settings.json")
    settings["trunk_play_calls"] = True
    view = page(settings=settings, installed=False)
    assert not view._prefs.enabled
    assert not view.play_calls.isVisible()
    assert view.setup_voice.isVisible()


def test_pressing_play_calls_is_remembered_and_the_engine_giving_up_is_not(
    app, tmp_path
):
    settings = Settings(tmp_path / "settings.json")
    engine = StubEngine()
    view = page(engine, settings=settings)
    view.play_calls.click()
    assert Settings(tmp_path / "settings.json")["trunk_play_calls"] is True
    # The decoder fails: the button untics, so one press tries again - but
    # the user did not choose that, and next time it is still on.
    reading(engine, identified(), voice_error="It stopped.")
    engine.update = replace(engine.update, prefs=view._prefs)
    view._tick()
    assert not view.play_calls.isChecked()
    assert Settings(tmp_path / "settings.json")["trunk_play_calls"] is True
    view.play_calls.click()
    view.play_calls.click()
    assert Settings(tmp_path / "settings.json")["trunk_play_calls"] is False


def test_the_toggle_looks_like_one(app):
    view = page()
    assert view.play_calls.isCheckable()
    # Not the page's primary: that is Listen alone.
    assert view.play_calls.property("role") != "primary"
    assert view.listen_button.property("role") == "primary"
    off = view.play_calls.text()
    view.play_calls.click()
    assert view.play_calls.text() != off


# -- systems read before ----------------------------------------------------------


def test_a_system_read_is_offered_back_by_who_it_was(app, tmp_path):
    settings = Settings(tmp_path / "settings.json")
    engine = StubEngine()
    view = page(engine, settings=settings, level=Level.STANDARD)
    assert not view.recent_button.isVisible()
    view._start(CONTROL_HZ)
    reading(engine, identified())
    view._tick()
    stored = Settings(tmp_path / "settings.json")["trunk_recent"]
    assert stored == [
        {"hz": CONTROL_HZ, "vendor": "Motorola", "system": "3AB", "site": "1-27"}
    ]
    assert view.recent_button.isVisible()
    view._fill_recent_menu()
    words = [action.text() for action in view.recent_menu.actions()]
    assert words[0] == "854.48750 MHz   ·   Motorola system 3AB, site 1-27"
    assert words[-1] == "Forget these"


def test_a_remembered_system_is_one_press_from_the_explanation(app, tmp_path):
    settings = Settings(tmp_path / "settings.json")
    settings["trunk_recent"] = [{"hz": 769_356_250, "vendor": "L3Harris"}]
    engine = StubEngine()
    view = page(engine, settings=settings, level=Level.SIMPLE)
    assert view.intro_recent.isVisible()
    buttons = [
        view.intro_recent_layout.itemAt(i).widget()
        for i in range(1, view.intro_recent_layout.count())
    ]
    assert len(buttons) == 1 and "L3Harris system" in buttons[0].text()
    buttons[0].click()
    assert engine.started == [769_356_250]
    assert view.frequency.value() == pytest.approx(769.35625)


def test_forgetting_the_list_hides_it(app, tmp_path):
    settings = Settings(tmp_path / "settings.json")
    settings["trunk_recent"] = [{"hz": 769_356_250}]
    view = page(settings=settings)
    view._forget_recent()
    assert not view.recent_button.isVisible()
    assert Settings(tmp_path / "settings.json")["trunk_recent"] == []


# -- what plays --------------------------------------------------------------------


def test_heard_holds_and_skips_a_talkgroup_that_is_not_talking(app):
    """The one list of talkgroups not talking right now, so the place to hold
    one before it talks - which turns Play calls on, as a typed hold does."""
    engine = StubEngine()
    view = page(engine)
    reading(engine, identified(talkgroups=(heard(3101), heard(205))))
    view._tick()
    words = [text for text, _act in view.heard_actions(3101)]
    assert words[0].startswith("Hold Talkgroup 3101")
    assert words[1].startswith("Skip Talkgroup 3101")
    assert any(text.startswith("Name Talkgroup 3101") for text in words)
    dict(view.heard_actions(3101))[words[0]]()
    assert engine.prefs.held == 3101 and engine.prefs.enabled
    assert view.hold_entry.text() == "3101"
    # The row says what its menu would undo.
    assert view._items[3101].data(0, MARK_ROLE) == "held"
    assert view.heard_actions(3101)[0][0] == "Stop holding Talkgroup 3101"
    skip = view.heard_actions(205)[1]
    skip[1]()
    assert 205 in engine.prefs.skipped
    assert view.stop_skipping.isVisible()
    assert view.heard_actions(205)[1][0] == "Play Talkgroup 205 again"
    assert view._items[205].data(0, MARK_ROLE) == "skipped"


def test_without_a_decoder_heard_only_names(app):
    engine = StubEngine()
    view = page(engine, installed=False)
    reading(engine, identified(talkgroups=(heard(3101),)))
    view._tick()
    words = [text for text, _act in view.heard_actions(3101)]
    assert words == ["Name Talkgroup 3101..."]


def test_recording_is_standard_and_its_options_are_a_menu(app, tmp_path):
    settings = Settings(tmp_path / "settings.json")
    settings["trunk_record_format"] = "wav"
    view = page(settings=settings, level=Level.SIMPLE)
    view._start(CONTROL_HZ)
    assert not view.record_button.isVisible()
    view.set_level(Level.STANDARD)
    assert view.record_button.isVisible() and view.record_options.isVisible()
    assert view.format_group.checkedAction().data() == "wav"
    assert view.format_menu.title().startswith("Save as: ")
    mp3 = next(a for a in view.format_group.actions() if a.data() == "mp3")
    mp3.trigger()
    assert Settings(tmp_path / "settings.json")["trunk_record_format"] == "mp3"
    assert view._record_settings().file_format == "mp3"


def test_the_decoders_upkeep_is_in_the_system_tab(app):
    view = page(level=Level.SIMPLE)
    assert view.decoder_box.isHidden()
    view._start(CONTROL_HZ)
    view.set_level(Level.STANDARD)
    view.tabs.setCurrentIndex(TAB_SYSTEM)
    QApplication.processEvents()
    assert view.decoder_box.isVisible()
    assert view.update_voice.isVisible() and view.remove_voice.isVisible()
