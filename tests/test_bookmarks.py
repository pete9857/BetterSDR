"""The Bookmarks page, its cards, and a watch of saved channels (Amendment 28).

The page replaced the *My list* window. What it must keep is everything that
window did - listen, rename, delete, import, export, and the mark that put a
station on Discover, which is a pin now - and what it adds has to hold at
every level: the cards say no more than the level shows, the editor saves as
it goes, and Monitor never quietly drops a channel it was handed.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bettersdr.core.bookmarks import Bookmark, BookmarkStore
from bettersdr.core.history import History
from bettersdr.core.talkgroups import TalkgroupBook
from bettersdr.ui import theme, watch
from bettersdr.ui.bookmarks_view import (
    SIDE_BY_SIDE_PX,
    BookmarksView,
    monitor_choices,
    ordered,
)
from bettersdr.ui.discover_view import DiscoverView
from bettersdr.ui.levels import Level
from bettersdr.ui.main_window import MainWindow
from bettersdr.ui.widgets.bookmarkcard import BookmarkCard, card_lines, mode_label
from bettersdr.ui.widgets.icons import glyph
from bettersdr.ui.widgets.signalcard import SEP

KEXP = 90_300_000
POLICE = 155_430_000
AIRBAND = 133_650_000


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    theme.apply()
    return application


def _store(tmp_path=None) -> BookmarkStore:
    store = BookmarkStore(None if tmp_path is None else tmp_path / "bookmarks.json")
    store.add(Bookmark("KEXP", KEXP, group="FM Radio"))
    store.add(Bookmark("Dispatch", POLICE, mode="nfm", bandwidth_hz=25_000.0,
                       group="Public Safety", pinned=True))
    store.add(Bookmark("", AIRBAND, mode="am", bandwidth_hz=25_000.0,
                       group="Aircraft"))
    return store


def _page(store: BookmarkStore, level: Level = Level.STANDARD, width: int = 1300,
          confirm=None) -> BookmarksView:
    page = BookmarksView(store, level=level, confirm=confirm or (lambda *_: True))
    page.resize(width, 800)
    page.show()
    page.start()
    QApplication.processEvents()
    return page


# -- what a card says --------------------------------------------------------


def test_a_named_card_says_where_it_is_and_how_it_is_heard_if_not_the_bands_way():
    entry = Bookmark("Dispatch", POLICE, mode="nfm", bandwidth_hz=25_000.0)
    title, simple = card_lines(entry, Level.SIMPLE)
    assert title == "Dispatch"
    assert simple == SEP.join(("155.43 MHz", "Public Safety"))
    # The band's own mode goes without saying; one changed from it does not.
    assert card_lines(entry, Level.STANDARD)[1] == simple
    changed = Bookmark("Dispatch", POLICE, mode="am", bandwidth_hz=10_000.0)
    assert card_lines(changed, Level.STANDARD)[1] == SEP.join(
        ("155.43 MHz", "Public Safety", mode_label("am"))
    )
    assert card_lines(changed, Level.SIMPLE)[1] == simple


def test_an_unnamed_card_is_titled_by_its_frequency_and_does_not_say_it_twice():
    title, line = card_lines(Bookmark("", AIRBAND, mode="am"), Level.SIMPLE)
    assert title == "133.65 MHz"
    assert "133.65" not in line


def test_a_name_that_is_the_band_is_not_said_again():
    _, line = card_lines(Bookmark("Aircraft", AIRBAND, mode="am"), Level.SIMPLE)
    assert "Aircraft" not in line


# -- the order and the sections ----------------------------------------------


def test_an_hd_programme_is_said_with_the_frequency_at_every_level():
    """94.9 HD2 is another station from 94.9, so a card says which."""
    named = Bookmark("KUOW Jazz", 94_900_000, hd_program=1)
    assert card_lines(named, Level.SIMPLE) == (
        "KUOW Jazz",
        SEP.join(("94.9 MHz HD2", "FM Radio")),
    )
    assert card_lines(Bookmark("", 94_900_000, hd_program=1))[0] == "94.9 MHz HD2"


def test_two_programmes_of_one_station_are_two_cards_edited_apart(app):
    store = BookmarkStore()
    store.add(Bookmark("KUOW", 94_900_000, group="FM Radio", hd_program=0))
    store.add(Bookmark("KUOW Jazz", 94_900_000, group="FM Radio", hd_program=1))
    page = _page(store)
    assert len(page.cards) == 2
    second = page.card_for(94_900_000, program=1)
    assert second.title.text() == "KUOW Jazz"
    second.edit.click()
    assert page.editing.name == "KUOW Jazz"
    assert page.card_for(94_900_000, program=1).selected
    assert not page.card_for(94_900_000).selected
    page.editor.name.setText("Jazz24")
    page.editor.name.editingFinished.emit()
    assert [e.name for e in store] == ["KUOW", "Jazz24"]


def test_standard_draws_a_section_per_group_and_simple_one_by_frequency():
    store = _store()
    groups = [group for group, _ in ordered(list(store.entries), Level.STANDARD)]
    assert groups == ["Aircraft", "FM Radio", "Public Safety"]
    ((only, members),) = ordered(list(store.entries), Level.SIMPLE)
    assert only == ""
    assert [e.frequency_hz for e in members] == [KEXP, AIRBAND, POLICE]


def test_the_page_draws_a_card_per_bookmark_at_every_level(app):
    for level in Level:
        page = _page(_store(), level)
        assert len(page.cards) == 3
        page.close()


def test_with_nothing_saved_the_page_says_how_to_save(app):
    page = _page(BookmarkStore(), Level.SIMPLE)
    assert page.body.currentIndex() == 0
    assert "star" in page.intro_body.text()
    assert "Import" not in page.intro_body.text()
    page.set_level(Level.STANDARD)
    assert "Import" in page.intro_body.text()
    assert not page.monitor_button.isEnabled()


def test_import_and_export_arrive_at_standard(app):
    page = _page(_store(), Level.SIMPLE)
    assert not page.import_button.isVisible() and not page.export_button.isVisible()
    page.set_level(Level.STANDARD)
    QApplication.processEvents()
    assert page.import_button.isVisible() and page.export_button.isVisible()


# -- listening and pinning ---------------------------------------------------


def test_a_click_anywhere_on_a_card_listens_as_it_was_saved(app):
    page = _page(_store())
    heard: list = []
    page.listenRequested.connect(heard.append)
    card = page.card_for(AIRBAND)
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
    assert [(e.frequency_hz, e.mode) for e in heard] == [(AIRBAND, "am")]


def test_the_pin_and_the_pencil_do_not_listen(app):
    page = _page(_store())
    heard: list = []
    page.listenRequested.connect(heard.append)
    card = page.card_for(KEXP)
    card.pin.click()
    QApplication.processEvents()
    page.card_for(KEXP).edit.click()
    assert heard == []


def test_a_pin_is_saved_and_drawn_filled(app, tmp_path):
    store = _store(tmp_path)
    page = _page(store)
    page.card_for(KEXP).pin.click()
    QApplication.processEvents()
    assert store.find(KEXP).pinned
    assert BookmarkStore.open(tmp_path / "bookmarks.json").find(KEXP).pinned
    card = page.card_for(KEXP)
    assert card.pin.isChecked()
    assert card.pin.text() == glyph("pin-filled")
    assert "Pinned" in page.status.text()
    card.pin.click()
    assert not store.find(KEXP).pinned


# -- the editor --------------------------------------------------------------


def test_the_pencil_opens_the_editor_beside_the_cards_on_a_wide_page(app):
    page = _page(_store(), width=SIDE_BY_SIDE_PX + 100)
    page.card_for(POLICE).edit.click()
    QApplication.processEvents()
    assert page.editing.frequency_hz == POLICE
    assert page.editor.isVisible() and page.list_area.isVisible()
    assert page.card_for(POLICE).selected and page.card_for(POLICE).lit
    assert page.editor.name.text() == "Dispatch"
    assert page.editor.pin.isChecked()


def test_on_a_narrow_page_the_editor_takes_the_cards_place_until_done(app):
    page = _page(_store(), width=900)
    page.card_for(POLICE).edit.click()
    QApplication.processEvents()
    assert page.editor.isVisible() and not page.list_area.isVisible()
    page.editor.done.click()
    QApplication.processEvents()
    assert not page.editor.isVisible() and page.list_area.isVisible()
    assert page.editing is None


def test_every_field_is_saved_as_it_is_left(app, tmp_path):
    store = _store(tmp_path)
    page = _page(store)
    page.edit(store.find(AIRBAND))
    editor = page.editor
    editor.name.setText("Approach")
    editor.name.editingFinished.emit()
    editor.group.setCurrentText("Favourite planes")
    editor.group.lineEdit().editingFinished.emit()
    editor.mode.setCurrentIndex(editor.mode.findData("nfm"))
    editor.bandwidth.setValue(12.5)
    editor.notes.setPlainText("Busy in the morning")
    page.stop()  # leaving the page saves notes still on their timer
    saved = BookmarkStore.open(tmp_path / "bookmarks.json").find(AIRBAND)
    assert (saved.name, saved.group, saved.mode) == ("Approach", "Favourite planes",
                                                     "nfm")
    assert saved.bandwidth_hz == 12_500.0
    assert saved.notes == "Busy in the morning"
    assert page.card_for(AIRBAND).title.text() == "Approach"


def test_simple_edits_the_name_notes_and_pin_and_not_how_it_is_heard(app):
    page = _page(_store(), Level.SIMPLE)
    page.edit(page.store.find(AIRBAND))
    QApplication.processEvents()
    editor = page.editor
    assert editor.name.isVisible() and editor.notes.isVisible()
    assert editor.pin.isVisible()
    assert not editor.mode.isVisible() and not editor.group.isVisible()
    assert not editor.bandwidth.isVisible()


def test_pin_to_discover_in_the_editor_pins_the_card(app):
    store = _store()
    page = _page(store)
    page.edit(store.find(KEXP))
    page.editor.pin.setChecked(True)
    QApplication.processEvents()
    assert store.find(KEXP).pinned
    assert page.card_for(KEXP).pin.isChecked()


def test_delete_asks_once_and_a_no_keeps_it(app):
    store = _store()
    asked: list = []
    page = _page(store, confirm=lambda title, text: asked.append(text) or False)
    page.edit(store.find(KEXP))
    page.editor.delete.click()
    assert len(asked) == 1 and "KEXP" in asked[0]
    assert store.find(KEXP) is not None
    page._confirm = lambda *_: True
    page.editor.delete.click()
    QApplication.processEvents()
    assert store.find(KEXP) is None
    assert page.editing is None and page.card_for(KEXP) is None


def test_listen_in_the_editor_listens(app):
    page = _page(_store())
    heard: list = []
    page.listenRequested.connect(heard.append)
    page.edit(page.store.find(POLICE))
    page.editor.listen.click()
    assert [e.frequency_hz for e in heard] == [POLICE]


# -- exchange ----------------------------------------------------------------


def test_export_then_import_round_trips_the_list(app, tmp_path):
    page = _page(_store())
    path = tmp_path / "list.csv"
    assert page.export_to(path)
    assert "Wrote 3" in page.status.text()
    other = _page(BookmarkStore())
    assert other.import_from(path) == 3
    assert "Added 3" in other.status.text()
    assert [e.name for e in other.store.pinned] == ["Dispatch"]
    assert other.body.currentIndex() == 1


def test_an_unreadable_import_says_so_on_the_status_line(app, tmp_path):
    page = _page(_store())
    assert page.import_from(tmp_path / "missing.csv") == 0
    assert "could not be read" in page.status.text()


# -- Monitor -----------------------------------------------------------------


def test_a_watch_leaves_broadcast_stations_out_and_says_which(app):
    plan = watch.plan(_store().entries)
    assert [e.frequency_hz for e in plan.watched] == [AIRBAND, POLICE]
    assert [e.name for e in plan.left_out] == ["KEXP"]
    assert watch.left_out_note(plan.left_out).startswith("KEXP is left out")
    assert len(plan.channels) == 2 and plan.ranges
    assert {c.mode for c in plan.channels} == {"am", "nfm"}


def test_a_watch_of_only_broadcast_stations_is_nothing_to_watch(app):
    store = BookmarkStore()
    store.add(Bookmark("KEXP", KEXP))
    page = _page(store)
    assert watch.plan(store.entries).empty
    assert not page.monitor_button.isEnabled()
    assert "on all the time" in page.monitor_button.toolTip()


def test_monitor_is_one_button_at_simple_and_a_menu_of_groups_from_standard(app):
    store = _store()
    asked: list = []
    simple = _page(store, Level.SIMPLE)
    simple.monitorRequested.connect(lambda entries, phrase: asked.append(phrase))
    assert simple.monitor_button.menu() is None
    assert "KEXP is left out" in simple.monitor_button.toolTip()
    simple.monitor_button.click()
    assert asked == ["your 2 saved channels"]

    choices = monitor_choices(list(store.entries), Level.STANDARD)
    assert [label for label, *_ in choices] == [
        "All saved channels (2)", "Aircraft (1)", "FM Radio (0)", "Public Safety (1)",
    ]
    standard = _page(store, Level.STANDARD)
    actions = standard.monitor_button.menu().actions()
    assert [a.isEnabled() for a in actions] == [True, True, False, True]
    standard.monitorRequested.connect(lambda entries, phrase: asked.append(phrase))
    actions[1].trigger()
    assert asked[-1] == "your Aircraft bookmarks"


class WatchEngine:
    """As much of the engine as Discover asks to start a watch."""

    def __init__(self, busy: bool = False) -> None:
        self.scanning = False
        self.monitoring = busy
        self.started: list[dict] = []
        self.stopped = 0

    def scan_update(self):
        return None

    def monitor_update(self):
        return None

    def stop_scan(self):
        self.scanning = False

    def stop_monitor(self):
        self.stopped += 1

    def start_monitor(self, **kwargs):
        self.started.append(kwargs)


def test_discover_watches_the_saved_channels_it_is_handed(app):
    engine = WatchEngine()
    view = DiscoverView(engine, level=Level.STANDARD, bookmarks=_store())
    view.resize(1200, 800)
    view.show()
    view.watch_bookmarks(_store().entries, "your 2 saved channels")
    (started,) = engine.started
    assert started["band_name"] == "your 2 saved channels"
    assert [c.frequency_hz for c in started["channels"]] == [AIRBAND, POLICE]
    assert started["ranges"]
    assert not view.intro.isVisible()
    assert "KEXP is left out" in view._watch_note


def test_discover_waits_for_the_radio_before_it_starts_a_watch(app):
    engine = WatchEngine(busy=True)
    view = DiscoverView(engine, level=Level.STANDARD, bookmarks=_store())
    view.watch_bookmarks(_store().entries, "your 2 saved channels")
    assert engine.stopped == 1 and engine.started == []
    assert "Waiting" in view.status.text()
    engine.monitoring = False
    QTest.qWait(250)
    assert len(engine.started) == 1


# -- the window --------------------------------------------------------------


def test_bookmarks_is_the_star_on_the_rail_after_listen(app, tmp_path, monkeypatch):
    monkeypatch.setattr(
        MainWindow,
        "_explain_failure",
        staticmethod(lambda: ("No radio", "1.  Plug it in.")),
    )
    window = MainWindow(
        None,
        bookmarks=BookmarkStore.open(tmp_path / "bookmarks.json"),
        history=History.open(tmp_path / "history.json"),
        talkgroups=TalkgroupBook.open(tmp_path / "talkgroups.json"),
    )
    try:
        assert window.PAGES[window.BOOKMARKS] == "Bookmarks"
        assert window.BOOKMARKS == window.LISTEN + 1
        assert window.ICONS[window.BOOKMARKS] == "star"
        assert len(window.rail.buttons) == len(window.PAGES)
        # With no radio it waits with the others; Learn is the one kept.
        assert not window.rail.buttons[window.BOOKMARKS].isEnabled()
        assert window._stack.count() == len(window.PAGES)
        assert window._stack.widget(window.LEARN) is window.learn
    finally:
        window.close()


def test_seven_pages_fit_the_rail_at_the_smallest_window(app, tmp_path, monkeypatch):
    monkeypatch.setattr(
        MainWindow,
        "_explain_failure",
        staticmethod(lambda: ("No radio", "1.  Plug it in.")),
    )
    window = MainWindow(
        None,
        bookmarks=BookmarkStore.open(tmp_path / "bookmarks.json"),
        history=History.open(tmp_path / "history.json"),
        talkgroups=TalkgroupBook.open(tmp_path / "talkgroups.json"),
    )
    try:
        window.resize(900, 600)
        window.show()
        QApplication.processEvents()
        assert window.rail.minimumSizeHint().height() <= window.height()
        last = window.rail.buttons[-1].geometry()
        assert last.bottom() < window.rail.level_button.geometry().top()
    finally:
        window.close()


def test_a_pinned_card_on_discover_is_a_bookmark_card(app):
    store = _store()
    view = DiscoverView(WatchEngine(), bookmarks=store)
    assert all(isinstance(card, BookmarkCard) for card in view.pinned_cards)
    assert [card.entry.frequency_hz for card in view.pinned_cards] == [POLICE]


def test_a_card_alone_in_its_row_is_as_wide_as_one_in_a_full_row(app):
    """Each group is a grid of its own, so their edges have to line up."""
    store = BookmarkStore()
    store.add(Bookmark("One", AIRBAND, mode="am", group="Aircraft"))
    for index in range(4):
        store.add(Bookmark(f"Ch {index}", POLICE + index * 25_000, mode="nfm",
                           group="Public Safety"))
    page = _page(store, width=2400)
    alone = page.card_for(AIRBAND)
    beside = page.card_for(POLICE)
    assert alone.width() == beside.width()
