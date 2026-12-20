"""The Discover page as redesigned (Amendment 27, step 2).

Most of it is plain functions: what a card is titled and what its second line
says, whose name a frequency carries, how many columns a width holds, how tall
the range picker may be. The rest has to ask Qt, because the faults it guards
against are about where a click lands and what a layout does with a width:
a click anywhere on a card must listen, except on "What is this?" and on the
explanation it opens; a line too long for its card must shorten, not widen
the column; the list's options must sit at the right of their row and drop
under it when there is no room.
"""

from __future__ import annotations

import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

from bettersdr.core.bookmarks import Bookmark, BookmarkStore, from_signal
from bettersdr.core.history import History, Station
from bettersdr.scan import classifier
from bettersdr.scan.classifier import Signal, classify, is_classification
from bettersdr.scan.detector import Detection
from bettersdr.ui import results, theme
from bettersdr.ui.discover_view import DiscoverView
from bettersdr.ui.levels import Level
from bettersdr.ui.widgets.cardgrid import (
    ACTIVITY_MIN_PX,
    CARD_MIN_PX,
    MAX_COLUMNS,
    CardGrid,
    columns_for,
)
from bettersdr.ui.widgets.elided import ElidedLabel
from bettersdr.ui.widgets.flow import FlowLayout
from bettersdr.ui.widgets.icons import glyph
from bettersdr.ui.widgets.rangepicker import (
    PICKER_HEIGHT_PX,
    PICKER_MIN_PX,
    picker_height,
)
from bettersdr.ui.widgets.signalcard import (
    LISTEN,
    OPEN_SYSTEM,
    SEP,
    SignalCard,
    action_label,
    card_text,
)


def found(hz: float, width_hz: float, snr_db: float = 25.0) -> Signal:
    """A signal the real classifier made of a detection, band plan and all."""
    return classify(
        Detection(
            center_hz=hz,
            bandwidth_hz=width_hz,
            peak_hz=hz,
            peak_dbfs=-30.0 + snr_db,
            floor_dbfs=-30.0,
        )
    )


FM = found(94_900_000, 150_000)
MARINE_16 = found(156_800_000, 12_500)


# -- what a card says --------------------------------------------------------


def test_a_named_card_says_where_it_is_on_the_line_under_the_name():
    assert card_text(FM, "KUOW") == (
        "KUOW",
        SEP.join(("FM Radio", "94.9 MHz", FM.strength.label)),
    )


def test_an_unnamed_card_is_titled_with_its_frequency_and_says_it_once():
    title, kind = card_text(FM)
    assert title == "94.9 MHz"
    assert kind == SEP.join(("FM Radio", FM.strength.label))


def test_the_monitor_names_the_kind_itself_and_adds_to_the_line():
    title, kind = card_text(FM, "", "Active channel", "up now")
    assert title == "94.9 MHz"
    assert kind.startswith("Active channel") and kind.endswith("up now")


def test_the_button_is_a_glyph_at_rest_and_says_what_it_does_when_lit():
    assert action_label(False, False) == glyph("play")
    assert action_label(True, False) == glyph("open")
    assert action_label(False, True).endswith(LISTEN)
    assert action_label(True, True).endswith(OPEN_SYSTEM)


# -- whose name a frequency carries -------------------------------------------


class Heard:
    """A history with one station in it, the way `History.find` answers."""

    def __init__(self, hz: float, name: str) -> None:
        self.history = History()
        self.history.entries.append(Station(frequency_hz=int(hz), name=name))

    def find(self, hz: float):
        return self.history.find(hz)


def test_nobody_has_named_a_station_so_its_card_has_no_name():
    assert results.known_name(FM, BookmarkStore(), History()) == ""


def test_a_station_is_called_what_it_said_it_was_last_time():
    assert results.known_name(FM, BookmarkStore(), Heard(94_900_000, "KUOW")) == "KUOW"


def test_the_users_own_name_beats_the_stations():
    saved = BookmarkStore()
    saved.add(Bookmark(name="Morning news", frequency_hz=94_900_000))
    assert results.known_name(FM, saved, Heard(94_900_000, "KUOW")) == "Morning news"


def test_a_scan_saved_to_the_list_does_not_title_its_card_with_its_kind():
    """"Save these to my list" files every result under its label."""
    saved = BookmarkStore()
    saved.add(from_signal(FM))
    assert saved.find(FM.frequency_hz).name == "FM Radio"
    assert results.known_name(FM, saved, Heard(94_900_000, "KUOW")) == "KUOW"
    assert results.known_name(FM, saved, None) == ""


def test_a_saved_kind_the_classifier_has_since_changed_its_mind_about_is_no_name():
    """Saved as one kind, classified as another today: neither is a name."""
    saved = BookmarkStore()
    saved.add(Bookmark(name=classifier.TWO_WAY, frequency_hz=94_900_000))
    assert results.known_name(FM, saved, None) == ""


def test_a_channel_the_band_plan_names_is_called_by_that_name():
    assert results.known_name(MARINE_16) == "Channel 16"


def test_a_band_name_and_every_fixed_label_are_classifications_and_a_callsign_is_not():
    assert is_classification("FM Radio")
    assert is_classification(" Public Safety ")
    assert all(is_classification(label) for label in classifier.FIXED_LABELS)
    assert not is_classification("KUOW")


# -- how much room ------------------------------------------------------------


def test_columns_follow_the_width_never_below_one_or_above_the_most():
    assert columns_for(0) == 1
    assert columns_for(CARD_MIN_PX * 2 + 7) == 1
    assert columns_for(CARD_MIN_PX * 2 + 8) == 2
    assert columns_for(100_000) == MAX_COLUMNS


def test_the_common_screens_get_the_columns_their_room_allows():
    """The list's width when the window is maximised on each screen.

    The window less the rail, the page's margins and the scroll bar's room:
    a 1280 x 720 laptop (or a 1920 x 1080 one at 150%) and up.
    """
    room = {screen: screen - 76 - 40 - 20 for screen in (900, 1280, 1366, 1920, 2560)}
    assert [columns_for(room[s]) for s in (900, 1280, 1366, 1920, 2560)] == [
        1, 2, 2, 3, 4
    ]
    # A monitor's cards carry more, and get fewer columns for it.
    assert [columns_for(room[s], ACTIVITY_MIN_PX) for s in (1366, 1920, 2560)] == [
        1, 2, 3
    ]


def test_the_range_picker_gives_way_on_a_short_window_and_not_too_far():
    assert picker_height(2000) == PICKER_HEIGHT_PX
    assert picker_height(300) == PICKER_MIN_PX
    assert PICKER_MIN_PX < picker_height(600) <= PICKER_HEIGHT_PX


# -- asking Qt ---------------------------------------------------------------


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


def _shown(widget: QWidget, width: int = 700, height: int = 200) -> QWidget:
    widget.resize(width, height)
    widget.show()
    QApplication.processEvents()
    return widget


def _record(card: SignalCard) -> list:
    heard: list = []
    card.listenRequested.connect(lambda signal: heard.append(("listen", signal)))
    card.trunkRequested.connect(lambda hz: heard.append(("trunk", hz)))
    return heard


def test_a_click_anywhere_on_a_card_listens(app):
    card = _shown(SignalCard(FM, name="KUOW"))
    heard = _record(card)
    picked: list = []
    card.picked.connect(picked.append)
    # On the words and the icon, which pass the click up to the card, and on
    # the card's own margin.
    for where in (card.title, card.kind, card.icon):
        QTest.mouseClick(where, Qt.MouseButton.LeftButton)
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
    assert heard == [("listen", FM)] * 4
    assert picked == [FM.frequency_hz] * 4


def test_what_is_this_opens_the_explanation_and_reading_it_does_not_listen(app):
    card = _shown(SignalCard(FM))
    heard = _record(card)
    QTest.mouseClick(card.explain, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    assert card.about.isVisible()
    centre = card.about.mapTo(card, card.about.rect().center())
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=centre)
    assert heard == []


def test_enter_on_a_card_listens_as_a_click_does(app):
    card = _shown(SignalCard(FM))
    heard = _record(card)
    QTest.keyClick(card, Qt.Key.Key_Return)
    assert heard == [("listen", FM)]


def test_a_control_channel_card_opens_its_system(app):
    control = _control(FM)
    card = _shown(SignalCard(control))
    heard = _record(card)
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
    assert heard == [("trunk", float(control.frequency_hz))]


def _control(signal: Signal) -> Signal:
    """The same signal with frames that call it a control channel."""

    class Sniff:
        control_channel = True
        voice = False

    return replace(signal, p25=Sniff())


def test_a_card_lights_its_button_when_it_is_the_one_picked(app):
    # Beside a button holding the keyboard, because a card shown on its own
    # takes the focus, and focus lights it too.
    host = QWidget()
    layout = QVBoxLayout(host)
    other = QPushButton("elsewhere")
    layout.addWidget(other)
    card = SignalCard(FM)
    layout.addWidget(card)
    _shown(host, 700, 300)
    other.setFocus()
    QApplication.processEvents()
    assert not card.lit
    assert card.act.text() == glyph("play")
    card.set_selected(True)
    assert card.lit
    assert card.act.text().endswith(LISTEN)
    assert card.act.property("role") == "primary"
    card.set_selected(False)
    assert not card.lit
    assert card.act.property("role") == "subtle"


def test_a_line_too_long_for_its_room_is_shortened_not_widened(app):
    text = "Trunked radio control channel  ·  854.4875 MHz  ·  Strong"
    label = ElidedLabel(text)
    assert label.minimumSizeHint().width() < 60
    assert label.sizeHint().width() >= label.fontMetrics().horizontalAdvance(text)
    _shown(label, width=120, height=20)
    assert label.text() == text
    assert label.elided
    assert label.toolTip() == text
    label.resize(2000, 20)
    QApplication.processEvents()
    assert not label.elided
    assert label.toolTip() == ""


def test_the_grid_puts_cards_side_by_side_where_there_is_room(app):
    grid = CardGrid()
    cards = [QPushButton(str(n)) for n in range(5)]
    grid.set_cards(cards)
    _shown(grid, width=CARD_MIN_PX * 2 + 40, height=400)
    assert grid.columns == 2
    assert cards[1].x() > cards[0].x() and cards[1].y() == cards[0].y()
    assert cards[2].y() > cards[0].y() and cards[2].x() == cards[0].x()
    grid.resize(CARD_MIN_PX, 400)
    QApplication.processEvents()
    assert grid.columns == 1
    assert all(card.x() == cards[0].x() for card in cards)


def test_a_card_dropped_from_the_grid_is_not_left_drawn_where_it_was(app):
    grid = CardGrid()
    cards = [QPushButton(str(n)) for n in range(3)]
    grid.set_cards(cards)
    _shown(grid, width=CARD_MIN_PX, height=300)
    grid.set_cards(cards[1:])
    QApplication.processEvents()
    assert not cards[0].isVisible()


def test_the_last_item_of_a_pushed_flow_sits_at_the_right_until_it_must_wrap(app):
    holder = QWidget()
    flow = FlowLayout(holder, spacing=10, push_last=True)
    left, right = QPushButton("Scan"), QPushButton("Options")
    left.setFixedSize(100, 30)
    right.setFixedSize(200, 30)
    flow.addWidget(left)
    flow.addWidget(right)
    _shown(holder, width=600, height=80)
    assert right.geometry().right() == 599 and right.y() == left.y()
    holder.resize(250, 80)
    QApplication.processEvents()
    assert right.x() == 0 and right.y() > left.y()


class StubEngine:
    """As much of the engine as the page asks while nothing is running."""

    scanning = False
    monitoring = False

    def scan_update(self):
        return None

    def monitor_update(self):
        return None


def test_before_the_first_scan_the_list_is_the_page_explaining_itself(app):
    view = _shown(DiscoverView(StubEngine(), level=Level.SIMPLE), 1200, 800)
    assert view.intro.isVisible()
    assert not view.empty.isVisible()
    assert "Pick a band" in view.intro_body.text()
    view.set_level(Level.EXPERT)
    assert "Tick any part of the dial" in view.intro_body.text()


def test_the_lists_options_are_standard_and_saving_is_a_button_of_its_own(app):
    """*Open my list...* went to the rail with the Bookmarks page (Amendment
    28), and a menu of the one entry left would be a button that hides."""
    view = _shown(DiscoverView(StubEngine(), level=Level.SIMPLE), 1200, 800)
    assert not view.save_found.isVisible()
    assert not view.sort.isVisible()
    view.set_level(Level.STANDARD)
    QApplication.processEvents()
    assert view.save_found.isVisible()
    assert view.save_found.menu() is None
    assert view.save_found.text().endswith("Save these to Bookmarks")
    assert not view.save_found.isEnabled()


def test_saving_the_list_files_it_in_bookmarks_and_says_so(app):
    store = BookmarkStore()
    view = _shown(
        DiscoverView(StubEngine(), level=Level.STANDARD, bookmarks=store), 1200, 800
    )
    view._asked = True
    view._show((FM, found(98_100_000, 150_000)))
    view.save_found.click()
    assert len(store) == 2
    assert "Saved 2" in view.save_found.text()
    assert "Bookmarks" in view.status.text()


# -- pinned frequencies ------------------------------------------------------


def _pinned_store() -> BookmarkStore:
    store = BookmarkStore()
    store.add(Bookmark(name="KUOW", frequency_hz=94_900_000, pinned=True))
    store.add(Bookmark(name="Marine 16", frequency_hz=156_800_000, mode="nfm",
                       bandwidth_hz=12_500.0, group="Marine VHF", pinned=True))
    store.add(Bookmark(name="Not pinned", frequency_hz=98_100_000))
    return store


def test_pinned_frequencies_are_under_the_explanation_before_the_first_scan(app):
    view = _shown(
        DiscoverView(StubEngine(), level=Level.SIMPLE, bookmarks=_pinned_store()),
        1200,
        800,
    )
    assert view.intro.isVisible() and view.pinned.isVisible()
    assert [c.title.text() for c in view.pinned_cards] == ["KUOW", "Marine 16"]
    # Under it, and as wide as it.
    assert view.pinned.geometry().top() > view.intro.geometry().bottom()
    assert view.pinned.width() == view.intro.width()
    # Cards that only listen: the pin and the pencil are the Bookmarks page's.
    assert all(c.pin is None and c.edit is None for c in view.pinned_cards)


def test_a_pinned_card_listens_the_way_it_was_saved(app):
    view = _shown(
        DiscoverView(StubEngine(), level=Level.SIMPLE, bookmarks=_pinned_store()),
        1200,
        800,
    )
    heard: list = []
    view.tuneRequested.connect(heard.append)
    marine = view.pinned_cards[1]
    QTest.mouseClick(marine, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
    assert [(e.frequency_hz, e.mode) for e in heard] == [(156_800_000, "nfm")]


def test_nothing_pinned_is_the_screen_a_first_run_always_saw(app):
    store = BookmarkStore()
    store.add(Bookmark(name="Saved, not pinned", frequency_hz=98_100_000))
    view = _shown(DiscoverView(StubEngine(), bookmarks=store), 1200, 800)
    assert view.intro.isVisible()
    assert not view.pinned.isVisible()


def test_pins_make_way_for_a_list_and_are_drawn_again_on_arrival(app):
    store = _pinned_store()
    view = _shown(DiscoverView(StubEngine(), bookmarks=store), 1200, 800)
    view._asked = True
    view._show((FM,))
    QApplication.processEvents()
    assert not view.intro.isVisible() and not view.pinned.isVisible()
    # Pinned elsewhere, then the page arrived at again.
    fresh = _shown(DiscoverView(StubEngine(), bookmarks=store), 1200, 800)
    store.set_pinned(store.find(98_100_000), True)
    fresh.start()
    fresh.stop()
    assert len(fresh.pinned_cards) == 3


def test_the_link_over_the_pins_goes_to_the_bookmarks_page(app):
    view = _shown(
        DiscoverView(StubEngine(), bookmarks=_pinned_store()), 1200, 800
    )
    asked: list = []
    view.bookmarksRequested.connect(lambda: asked.append(True))
    view.edit_pins.click()
    assert asked == [True]


def test_found_signals_are_cards_titled_by_name_and_the_picked_one_stays_lit(app):
    bookmarks = BookmarkStore()
    bookmarks.add(Bookmark(name="Morning news", frequency_hz=94_900_000))
    view = _shown(
        DiscoverView(StubEngine(), level=Level.STANDARD, bookmarks=bookmarks),
        1200,
        800,
    )
    other = found(98_100_000, 150_000)
    view._asked = True
    view._show((FM, other))
    QApplication.processEvents()
    titles = sorted(card.title.text() for card in view._cards)
    assert titles == ["98.1 MHz", "Morning news"]
    assert not view.intro.isVisible()
    assert view.save_found.isEnabled()
    first = view._cards[0]
    QTest.mouseClick(first, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
    assert first.selected and first.lit
    assert not any(card.selected for card in view._cards[1:])
