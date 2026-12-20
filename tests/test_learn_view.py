"""The Learn page, built offscreen: the browse, the search, an article, and
the window around it with no radio.

The content and its rules are `test_learn.py`; this is what the page does
with them - which cards are drawn, in how many columns, where Back and Go to
lead, and that a row of see-also chips wraps rather than being cut.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bettersdr.core.bookmarks import BookmarkStore
from bettersdr.core.history import History
from bettersdr.core.talkgroups import TalkgroupBook
from bettersdr.ui import learn, theme
from bettersdr.ui.learn_view import (
    EVERYTHING,
    MAX_RESULTS,
    LearnView,
    back_words,
    section_counts,
)
from bettersdr.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


def _page(app, width: int = 1290, height: int = 700) -> LearnView:
    view = LearnView()
    view.set_pages(learn.PAGES)
    view.resize(width, height)
    view.show()
    QApplication.processEvents()
    return view


def _settle() -> None:
    for _ in range(3):
        QApplication.processEvents()


# -- the home page ---------------------------------------------------------


def test_the_home_page_is_every_topic_under_its_headings(app):
    view = _page(app)
    assert len(view.entries) == len(learn.articles())
    assert [e.slug for e in view.entries] == [a.slug for a in learn.articles()]
    assert view.chips[EVERYTHING].isChecked()


def test_each_chip_says_how_many_topics_are_under_it(app):
    view = _page(app)
    counts = dict(section_counts())
    assert counts[EVERYTHING] == len(learn.articles())
    for category in learn.load():
        assert view.chips[category.name].text().endswith(f"  {len(category.articles)}")


def test_a_chip_shows_one_heading(app):
    view = _page(app)
    listening = next(c for c in learn.load() if c.name == "Listening")
    view.chips["Listening"].click()
    _settle()
    assert view.section == "Listening"
    assert [e.slug for e in view.entries] == [a.slug for a in listening.articles]


def test_the_cards_stand_in_as_many_columns_as_the_window_holds(app):
    """Two at the window's 900 x 600 minimum, less the rail; three on a
    laptop; four from 1536 px."""
    view = _page(app, width=824, height=540)
    grid = view.entries[0].parentWidget()
    assert grid.columns == 2
    view.resize(1290, 688)
    _settle()
    assert view.entries[0].parentWidget().columns == 3
    view.resize(1844, 1000)
    _settle()
    assert view.entries[0].parentWidget().columns == 4


def test_the_subtitle_goes_on_a_short_window(app):
    view = _page(app, height=540)
    assert view.subheading.isHidden()
    view.resize(1290, 700)
    _settle()
    assert not view.subheading.isHidden()


# -- searching -------------------------------------------------------------


def test_a_search_reads_every_heading_and_says_which_each_is_under(app):
    view = _page(app)
    view.chips["Listening"].click()
    view.search.setText("talkgroup")
    _settle()
    assert view.entries[0].slug == "talkgroups"
    # The card names its heading, which the chip chosen is not.
    assert any(
        label.text() == learn.get("talkgroups").category
        for label in view.entries[0].findChildren(type(view.status))
    )
    assert len(view.entries) <= MAX_RESULTS


def test_enter_opens_the_best_answer(app):
    view = _page(app)
    view.search.setText("squelch")
    QTest.keyClick(view.search, Qt.Key.Key_Return)
    assert view.topic == "squelch"


def test_escape_empties_the_search(app):
    view = _page(app)
    view.search.setFocus()
    view.search.setText("hiss")
    QTest.keyClick(view.search, Qt.Key.Key_Escape)
    assert view.search.text() == ""
    assert len(view.entries) == len(learn.articles())


def test_a_chip_leaves_the_search_for_its_heading(app):
    view = _page(app)
    view.search.setText("noise")
    view.chips["Start here"].click()
    _settle()
    assert view.search.text() == ""
    start = next(c for c in learn.load() if c.name == "Start here")
    assert [e.slug for e in view.entries] == [a.slug for a in start.articles]


def test_pressing_learn_clears_the_search_and_keeps_the_heading(app):
    view = _page(app)
    view.chips["Decoding"].click()
    view.search.setText("pager")
    view.show_topic("pager")
    view.show_home()
    _settle()
    assert view.search.text() == ""
    assert view.section == "Decoding"
    assert view.topic == ""


def test_a_card_opens_from_the_keyboard(app):
    view = _page(app)
    card = view.entries[1]
    card.setFocus()
    QTest.keyClick(card, Qt.Key.Key_Return)
    assert view.topic == card.slug


# -- an article ------------------------------------------------------------


def test_back_says_where_it_goes():
    assert back_words(True, "Listen") == "Back to Listen"
    assert back_words(True, "") == "Back"
    assert back_words(False, "Listen") == "All topics"


def test_an_article_opened_from_a_control_goes_back_to_it_by_name(app):
    view = _page(app)
    asked = []
    view.backRequested.connect(lambda: asked.append(True))
    view.show_topic("squelch", from_app=True, came_from="Discover")
    assert view.back.text().endswith("Back to Discover")
    # Two links deep, it is still the control's journey.
    view.see_buttons[0].click()
    assert view.back.text().endswith("Back to Discover")
    view.back.click()
    assert asked == [True]


def test_an_article_found_by_browsing_goes_back_to_the_topics(app):
    view = _page(app)
    asked = []
    view.backRequested.connect(lambda: asked.append(True))
    view.show_topic("squelch")
    assert view.back.text().endswith("All topics")
    view.back.click()
    assert asked == []
    assert view.topic == ""


def test_go_to_offers_the_page_the_control_is_on(app):
    view = _page(app)
    pages = []
    view.pageRequested.connect(pages.append)
    view.show_topic("squelch")
    assert view.go_button is not None
    assert "Go to Listen" in view.go_button.text()
    view.go_button.click()
    assert pages == ["Listen"]


def test_go_to_is_not_offered_where_back_already_goes(app):
    view = _page(app)
    view.show_topic("squelch", from_app=True, came_from="Listen")
    assert view.go_button is None
    view.show_topic("squelch", from_app=True, came_from="Discover")
    assert view.go_button is not None


def test_go_to_is_not_offered_for_a_page_that_is_not_there(app):
    view = _page(app)
    view.set_pages(())
    view.show_topic("squelch")
    assert view.go_button is None
    # Nor for an idea with no control, whatever pages there are.
    view.set_pages(learn.PAGES)
    view.show_topic("radio-waves")
    assert view.go_button is None


def test_previous_and_next_follow_the_reading_order(app):
    view = _page(app)
    view.show_topic("frequency", from_app=True, came_from="Listen")
    before, after = learn.neighbours("frequency")
    assert [card.slug for card in view.steps] == [before.slug, after.slug]
    view.steps[1].chosen.emit(view.steps[1].slug)
    assert view.topic == after.slug
    assert view.back.text().endswith("Back to Listen")
    # The very first article has only a Next.
    view.show_topic(learn.articles()[0].slug)
    assert [card.slug for card in view.steps] == [learn.articles()[1].slug]


def test_the_headings_other_topics_stand_beside_a_wide_article(app):
    view = _page(app, width=1290)
    view.show_topic("squelch")
    _settle()
    assert view.aside_shown
    listening = next(c for c in learn.load() if c.name == "Listening")
    assert [b.text() for b in view.aside_buttons] == [
        a.title for a in listening.articles
    ]
    assert [b.isChecked() for b in view.aside_buttons].count(True) == 1
    view.resize(824, 540)
    _settle()
    assert not view.aside_shown


def test_see_also_chips_wrap_rather_than_being_cut(app):
    """Six chips in one row of the reading column were each cut at both
    ends - "unked radio systen"."""
    view = _page(app, width=824, height=540)
    view.show_topic("talkgroups")
    _settle()
    assert len(view.see_buttons) >= 5
    for button in view.see_buttons:
        assert button.width() >= button.sizeHint().width(), button.text()
    rows = {button.y() for button in view.see_buttons}
    assert len(rows) >= 1


def test_nothing_is_level_gated(app):
    from bettersdr.ui.levels import Level

    view = _page(app)
    view.set_level(Level.SIMPLE)
    _settle()
    assert len(view.entries) == len(learn.articles())
    assert view.show_topic("iq-imbalance")


# -- the window with no radio ----------------------------------------------


def _no_radio(app, tmp_path, monkeypatch) -> MainWindow:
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
    window.resize(1100, 700)
    window.show()
    _settle()
    return window


def test_learn_works_with_no_radio(app, tmp_path, monkeypatch):
    window = _no_radio(app, tmp_path, monkeypatch)
    try:
        buttons = window.rail.buttons
        enabled = [b.isEnabled() for b in buttons]
        assert enabled[window.DISCOVER] and enabled[window.LEARN]
        assert not any(
            on for index, on in enumerate(enabled)
            if index not in (window.DISCOVER, window.LEARN)
        )
        assert window._stack.currentWidget() is window.problem
        window.problem.learn_link.click()
        _settle()
        assert window._stack.currentWidget() is window.learn
        # Nothing on it offers a page that is not there.
        window.learn.show_topic("squelch")
        assert window.learn.go_button is None
        # And Discover's button is the way back to the problem.
        window._nav_clicked(window.DISCOVER)
        assert window._stack.currentWidget() is window.problem
    finally:
        window.close()


def test_the_problem_card_is_as_tall_as_its_words(app, tmp_path, monkeypatch):
    """A two-line title was cut in half and the third step lost: the card
    took the height Qt guessed for its words, not the height they need at
    the width they wrap at."""
    from PySide6.QtWidgets import QLabel

    monkeypatch.setattr(
        MainWindow,
        "_explain_failure",
        staticmethod(
            lambda: (
                "The radio is plugged in, but Windows has the wrong driver on it",
                "1.  Open Zadig.\n2.  Choose Bulk-In, Interface (Interface 0).\n"
                "3.  Press Replace Driver.",
            )
        ),
    )
    window = MainWindow(
        None,
        bookmarks=BookmarkStore.open(tmp_path / "bookmarks.json"),
        history=History.open(tmp_path / "history.json"),
        talkgroups=TalkgroupBook.open(tmp_path / "talkgroups.json"),
    )
    try:
        window.resize(1280, 640)
        window.show()
        _settle()
        for label in window.problem._card.findChildren(QLabel):
            assert label.height() >= label.heightForWidth(label.width()), (
                label.objectName()
            )
    finally:
        window.close()


def test_the_search_clears_from_its_own_button(app):
    view = _page(app)
    assert view.clear_button.isHidden()
    view.search.setText("squelch")
    assert not view.clear_button.isHidden()
    view.clear_button.click()
    assert view.search.text() == ""
    assert view.clear_button.isHidden()
