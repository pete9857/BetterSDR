"""The Learn screen: a home page to browse and search, and one article.

Two ways in, and they are not the same journey.

The first is arriving from a control. Somebody is looking at a row called
"Threshold", clicks the word, and lands on the article about it. They did not
come here to browse; they came with a question, and the screen has to answer
it and then get out of the way - which is why an article opened that way keeps
a Back button that goes to the page they came from, by name, not to this
screen's own home page.

The second is pressing Learn. Nobody arriving that way has a specific
question, so they get the home page: everything the app can explain, under
chips for the headings it is grouped by, in the order a beginner meets it,
with a search box beside the title. Browsing is offered before searching
because you cannot search for a word you have not met yet, which is the exact
predicament this whole tab exists for. The cards stand in as many columns as
the window holds (`cardgrid.columns_for`), each with the one-sentence summary
that says whether it is the one wanted - seventy titles alone is an index, and
an index only helps somebody who already knows the vocabulary.

An article is a reading column, never wider than a comfortable line, centred
on the page; beside it on a wide window, the other articles under the same
heading; at its foot, the one before and the one after in reading order, so
the "Start here" heading can be read straight through. Where the control it
explains lives on one page, *Where to find it* offers to go there
(`pageRequested`): the window decides what that means, as it does for Back.

Like every other page here this is a *view*. It touches no device, owns no
threads and does not even poll - it is the one screen in the app with nothing
live on it, so `start` and `stop` have nothing to do beyond satisfying the
page protocol the window expects. That is also why it is the one page the
window still offers when there is no radio.

**Nothing on this screen is level-gated**, and that is a deliberate exception
to the rule the rest of the UI follows. Levels decide what you may change,
never what you may understand; somebody in Simple mode who has read the words
"RF gain" and wants to know what they mean is precisely the reader this was
built for, and the fact that they cannot yet see that control is not a reason
to withhold the explanation of it.
"""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QEvent, Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import learn
from .learn import Article
from .levels import Level
from .theme import C, hover_text, qss, set_role
from .widgets.cardgrid import CardGrid
from .widgets.elided import ElidedLabel
from .widgets.flow import FlowLayout
from .widgets.icons import glyph

BACKGROUND = C.BG

# How many search results to draw. Beyond this the list has stopped being an
# answer and started being the glossary again, and the right response is a
# better query - which the status line says out loud rather than leaving the
# reader to scroll and wonder.
MAX_RESULTS = 24

SUBTITLE = (
    "What every control and word in the app means. Click a control's name on "
    "any page to come straight here."
)
# Below this height the page drops its subtitle, as the other pages do.
SHORT_PAGE_PX = 560
# The narrowest a topic's card is drawn: a title, two other names and a
# summary that wraps to two or three lines. Two columns at 900 x 600, three on
# a laptop, four from 1536 px.
ENTRY_MIN_PX = 340
# A paragraph the full width of a large window is two hundred characters a
# line, about twice what anybody reads comfortably.
READING_PX = 720
# The other articles under the same heading, beside the one being read, where
# the page has room for both.
ASIDE_PX = 250
ASIDE_GAP_PX = 40
ASIDE_FROM_PX = READING_PX + ASIDE_GAP_PX + ASIDE_PX + 40
SEARCH_PX = 380

# The section chip that shows every heading at once.
EVERYTHING = ""

VIEW_STYLE = qss("""
QWidget#learn { background: @bg; }
QWidget#learnList, QWidget#articleBody { background: @bg; }

/* One topic in the browse or search list. A whole card is the target rather
   than a link inside it: the summary is the half that tells you whether you
   want the article, so clicking it has to open the article. */
QFrame#entry:hover, QFrame#entry:focus { border-color: @accent; }
QLabel#entryTitle { color: @text; font-size: 14px; font-weight: 600; }
QLabel#entrySummary { color: @text-2; font-size: 13px; }
QLabel#entryAlso, QLabel#entrySection { color: @text-3; font-size: 12px; }

/* The search box's own clear button: Qt's sits low and over the border of a
   rounded field, and is drawn in a light grey of its own. */
QToolButton#searchClear {
    background: transparent; border: none; border-radius: 10px;
    color: @text-3; font-size: 10px; padding: 3px; min-height: 0px;
}
QToolButton#searchClear:hover { background: @hover; color: @text; }

QLabel#articleTitle { color: @text; font-size: 26px; font-weight: 600; }
QLabel#articleAlso { color: @text-3; font-size: 12px; }
QLabel#articleSummary { color: @text; font-size: 15px; }
QLabel#articleBodyText { color: @text-2; font-size: 14px; }
QLabel#articleWhere { color: @text-2; font-size: 13px; }

/* The articles under the same heading, beside the one being read. */
QPushButton#asideTopic {
    background: transparent; border: none; border-radius: 6px;
    color: @text-2; text-align: left; padding: 5px 10px;
}
QPushButton#asideTopic:hover { background: @field; color: @text; }
QPushButton#asideTopic:checked {
    background: @accent-soft; color: @accent-text; font-weight: 600;
}

/* The article before and after, at the foot. */
QFrame#step {
    background: @surface; border: 1px solid @line; border-radius: 10px;
}
QFrame#step:hover, QFrame#step:focus { border-color: @accent; }
QLabel#stepTitle { color: @text; font-size: 14px; font-weight: 600; }
""")


def _dark_viewport(area: QScrollArea) -> None:
    """Paint a scroll area's viewport without a stylesheet.

    A stylesheet on a viewport drags every descendant through the stylesheet
    style, and `QLabel` is a `QFrame`, so each one starts painting a frame it
    never asked for - here that would be a box around every paragraph of every
    article. Same rule as the control panel and the Discover list.
    """
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.viewport().setAutoFillBackground(True)
    palette = area.viewport().palette()
    palette.setColor(area.viewport().backgroundRole(), QColor(BACKGROUND))
    area.viewport().setPalette(palette)


def _clear(layout) -> None:
    """Take every widget out of `layout` and let it go."""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()


def back_words(from_app: bool, came_from: str) -> str:
    """What the button above an article says: where it goes, by name."""
    if not from_app:
        return "All topics"
    return f"Back to {came_from}" if came_from else "Back"


def section_counts() -> tuple[tuple[str, int], ...]:
    """Each chip's heading and how many articles are under it, All first."""
    categories = learn.load()
    total = sum(len(category.articles) for category in categories)
    return ((EVERYTHING, total),) + tuple(
        (category.name, len(category.articles)) for category in categories
    )


class _Clickable(QFrame):
    """A frame that is pressed as a whole: by the mouse, or Enter and Space.

    Focusable, so the keyboard can walk a list of them with Tab, and the
    focus is drawn the way the hover is.
    """

    chosen = QtSignal(str)

    def __init__(self, slug: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._slug = slug
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @property
    def slug(self) -> str:
        return self._slug

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.chosen.emit(self._slug)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.chosen.emit(self._slug)
            return
        super().keyPressEvent(event)


class Entry(_Clickable):
    """One article in a list: its title, what else it is called, its summary.

    The summary is on the card rather than behind it because the browse list
    has to be readable *as a list*. In a search the card also says which
    heading it is under, because the results come from all of them.
    """

    def __init__(
        self, article: Article, show_section: bool = False, parent: QWidget | None = None
    ) -> None:
        super().__init__(article.slug, parent)
        self.setObjectName("entry")
        set_role(self, "card")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(8)
        title = QLabel(article.title)
        title.setObjectName("entryTitle")
        top.addWidget(title)
        if article.also:
            # Two at most. The point is recognition - "oh, that is the thing
            # I saw called SNR" - and a full list of synonyms competes with
            # the summary underneath for the same glance.
            also = ElidedLabel(", ".join(article.also[:2]))
            also.setObjectName("entryAlso")
            top.addWidget(also, 1)
        else:
            top.addStretch(1)
        if show_section:
            section = QLabel(article.category)
            section.setObjectName("entrySection")
            top.addWidget(section)
        layout.addLayout(top)

        summary = QLabel(learn.plain(article.summary))
        summary.setObjectName("entrySummary")
        summary.setWordWrap(True)
        layout.addWidget(summary)
        layout.addStretch(1)


class StepCard(_Clickable):
    """The article before or after this one, at the foot of an article."""

    def __init__(
        self, article: Article, forward: bool, parent: QWidget | None = None
    ) -> None:
        super().__init__(article.slug, parent)
        self.setObjectName("step")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 9, 14, 11)
        layout.setSpacing(2)
        align = Qt.AlignmentFlag.AlignRight if forward else Qt.AlignmentFlag.AlignLeft
        caption = QLabel(
            f"NEXT  {glyph('right')}" if forward else f"{glyph('left')}  PREVIOUS"
        )
        set_role(caption, "eyebrow")
        caption.setAlignment(align)
        title = QLabel(article.title)
        title.setObjectName("stepTitle")
        title.setAlignment(align)
        title.setWordWrap(True)
        layout.addWidget(caption)
        layout.addWidget(title)
        self.setToolTip(hover_text(learn.plain(article.summary)))


class LearnView(QWidget):
    """Browse and search what the app can explain, and read one entry."""

    # Emitted when the reader presses Back on an article they arrived at from
    # a control. The window decides where that goes, because this screen has
    # no business knowing which page was showing before it.
    backRequested = QtSignal()
    # The page an article's control is on, by the rail's name for it, when
    # its *Go to* button is pressed. The window decides what that means too.
    pageRequested = QtSignal(str)

    HOME = 0
    ARTICLE = 1

    def __init__(self, level: Level = Level.STANDARD, parent: QWidget | None = None):
        super().__init__(parent)
        self.level = level
        self.entries: list[Entry] = []
        self.see_buttons: list[QPushButton] = []
        self.aside_buttons: list[QPushButton] = []
        self.steps: list[StepCard] = []
        self.chips: dict[str, QPushButton] = {}
        # Where Back goes. A reader who arrived from a control wants the
        # control back; one who walked here from the home page wants the home
        # page. Same button, and the difference is which of the two journeys
        # in the module docstring they are on.
        self._return_to_app = False
        self._came_from = ""
        self._slug = ""
        self._section = EVERYTHING
        self._results: tuple[Article, ...] = ()
        # The pages *Go to* may offer. None until the window says, and none
        # when there is no radio: an article must not offer a page that is
        # not there.
        self._pages: frozenset[str] = frozenset()
        self.go_button: QPushButton | None = None

        self._build()
        self.show_home()

    # -- construction ------------------------------------------------------

    def _build(self) -> None:
        self.setObjectName("learn")
        self.setStyleSheet(VIEW_STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._home())
        self._stack.addWidget(self._article())
        outer.addWidget(self._stack, 1)

        back = QShortcut(QKeySequence(QKeySequence.StandardKey.Back), self)
        back.activated.connect(self._back_key)

    def _home(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 12)
        layout.setSpacing(0)

        row = QHBoxLayout()
        row.setSpacing(12)
        heading = QLabel("Learn")
        set_role(heading, "title")
        row.addWidget(heading)
        row.addStretch(1)
        self.search = QLineEdit()
        set_role(self.search, "search")
        self.search.setFixedWidth(SEARCH_PX)
        self.clear_button = QToolButton(self.search)
        self.clear_button.setObjectName("searchClear")
        self.clear_button.setText(glyph("close"))
        self.clear_button.setToolTip("Clear the search (Esc)")
        self.clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clear_button.clicked.connect(self.search.clear)
        self.clear_button.hide()
        inside = QHBoxLayout(self.search)
        inside.setContentsMargins(0, 0, 10, 0)
        inside.addStretch(1)
        inside.addWidget(self.clear_button)
        self.search.setTextMargins(0, 0, 22, 0)
        self.search.setPlaceholderText(
            f"{glyph('search')}  Search - squelch, hiss, why so noisy"
        )
        self.search.textChanged.connect(self._search_changed)
        # Enter opens the best answer: somebody who typed a word and pressed
        # Enter wants the article, not to reach for the mouse.
        self.search.returnPressed.connect(self._open_first)
        self.search.installEventFilter(self)
        row.addWidget(self.search, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(row)

        self.subheading = QLabel(SUBTITLE)
        set_role(self.subheading, "subtitle")
        self.subheading.setWordWrap(True)
        layout.addSpacing(2)
        layout.addWidget(self.subheading)

        # The headings as chips, each with how many are under it. One is
        # always chosen; a search reads every heading whichever it is, and
        # pressing a chip leaves the search for that heading.
        holder = QWidget()
        chips = FlowLayout(holder, spacing=6)
        self._chip_group = QButtonGroup(self)
        self._chip_group.setExclusive(True)
        for name, count in section_counts():
            chip = QPushButton(f"{name or 'All topics'}  {count}")
            set_role(chip, "chip")
            chip.setCheckable(True)
            chip.setAutoDefault(False)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(lambda _=False, n=name: self.show_section(n))
            self._chip_group.addButton(chip)
            chips.addWidget(chip)
            self.chips[name] = chip
        self.chips[EVERYTHING].setChecked(True)
        layout.addSpacing(12)
        layout.addWidget(holder)

        self.status = QLabel("")
        self.status.setObjectName("status")
        layout.addSpacing(8)
        layout.addWidget(self.status)
        layout.addSpacing(12)

        self._list_area = QScrollArea()
        _dark_viewport(self._list_area)
        self._list_holder = QWidget()
        self._list_holder.setObjectName("learnList")
        self._list = QVBoxLayout(self._list_holder)
        self._list.setContentsMargins(0, 0, 8, 8)
        self._list.setSpacing(0)
        self._list_area.setWidget(self._list_holder)
        layout.addWidget(self._list_area, 1)
        return page

    def _article(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 0)
        layout.setSpacing(0)

        # The Back row and the reading column are centred alike and held to
        # the same width, so Back sits over the title's left edge however
        # wide the window is.
        top = QHBoxLayout()
        top.addStretch(1)
        self._top_frame = QWidget()
        frame_row = QHBoxLayout(self._top_frame)
        frame_row.setContentsMargins(0, 0, 0, 0)
        self.back = QPushButton(f"{glyph('left')}  All topics")
        self.back.setObjectName("back")
        self.back.setAutoDefault(False)
        self.back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back.clicked.connect(self._back)
        frame_row.addWidget(self.back)
        frame_row.addStretch(1)
        top.addWidget(self._top_frame, 100)
        top.addStretch(1)
        layout.addLayout(top)
        layout.addSpacing(14)

        self._article_area = QScrollArea()
        _dark_viewport(self._article_area)
        holder = QWidget()
        holder.setObjectName("articleBody")
        centre = QHBoxLayout(holder)
        centre.setContentsMargins(0, 0, 0, 0)
        centre.addStretch(1)
        self._body_frame = QWidget()
        frame = QHBoxLayout(self._body_frame)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(ASIDE_GAP_PX)

        column = QWidget()
        column.setMaximumWidth(READING_PX)
        column.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self._body = QVBoxLayout(column)
        self._body.setContentsMargins(0, 0, 0, 24)
        self._body.setSpacing(0)
        frame.addWidget(column, 1, Qt.AlignmentFlag.AlignTop)

        self._aside = QWidget()
        self._aside.setFixedWidth(ASIDE_PX)
        self._aside_layout = QVBoxLayout(self._aside)
        self._aside_layout.setContentsMargins(0, 0, 0, 24)
        self._aside_layout.setSpacing(1)
        frame.addWidget(self._aside, 0, Qt.AlignmentFlag.AlignTop)

        centre.addWidget(self._body_frame, 100)
        centre.addStretch(1)
        self._article_area.setWidget(holder)
        layout.addWidget(self._article_area, 1)
        return page

    # -- the home page -----------------------------------------------------

    def show_home(self) -> None:
        """Everything there is, grouped, with the search box cleared.

        Cleared rather than left as it was: pressing Learn is arriving, not
        returning, and meeting a filtered list from twenty minutes ago reads
        as a glossary that has lost most of its entries. The heading chosen
        is kept, because that is where the reader was browsing.
        """
        if self.search.text():
            # `textChanged` redraws the browse list.
            self.search.clear()
        else:
            self._browse()
        self._stack.setCurrentIndex(self.HOME)

    def show_section(self, name: str) -> None:
        """Browse one heading, or every heading for `EVERYTHING`."""
        if name not in self.chips:
            name = EVERYTHING
        self._section = name
        self.chips[name].setChecked(True)
        if self.search.text():
            self.search.clear()
        else:
            self._browse()
        self._list_area.verticalScrollBar().setValue(0)

    @property
    def section(self) -> str:
        return self._section

    def _search_changed(self, text: str) -> None:
        self.clear_button.setVisible(bool(text))
        query = text.strip()
        if not query:
            self._browse()
            return
        found = learn.search(query)
        self._results = found
        self._fill([("", found[:MAX_RESULTS])], show_section=True)
        if not found:
            self.status.setText(
                f'Nothing here matches "{query}". Try another word, or clear the '
                f"box to browse."
            )
        elif len(found) > MAX_RESULTS:
            self.status.setText(
                f"The best {MAX_RESULTS} of {len(found)} topics, from every heading "
                f"- a more particular word narrows it. Enter opens the first."
            )
        else:
            word = "topic matches" if len(found) == 1 else "topics match"
            self.status.setText(
                f"{len(found)} {word}, from every heading. Enter opens the first."
            )

    def _browse(self) -> None:
        """The glossary under its headings, in the order it is meant.

        Grouped rather than alphabetical, because the ordering *is* content:
        "Start here" before "The receiver" is a claim about what to read
        first, and an A-Z would throw that away in exchange for an index
        nobody needs in a list this size.
        """
        self._results = ()
        categories = learn.load()
        if self._section:
            chosen = [c for c in categories if c.name == self._section]
            groups = [("", chosen[0].articles)] if chosen else []
            count = len(chosen[0].articles) if chosen else 0
            self.status.setText(
                f"{count} topics under {self._section}, in the order they are "
                f"best read."
            )
        else:
            groups = [(c.name, c.articles) for c in categories]
            total = sum(len(c.articles) for c in categories)
            self.status.setText(
                f"{total} topics, in the order a beginner meets them. "
                f"Start at the top, or pick a heading."
            )
        self._fill(groups, show_section=False)

    def _fill(
        self, groups: Iterable[tuple[str, Iterable[Article]]], show_section: bool
    ) -> None:
        _clear(self._list)
        self.entries.clear()
        first = True
        for name, articles in groups:
            if name:
                heading = QLabel(name.upper())
                set_role(heading, "eyebrow")
                if not first:
                    self._list.addSpacing(18)
                self._list.addWidget(heading)
                self._list.addSpacing(8)
            # Each row as tall as its tallest card, so a row reads as a row.
            grid = CardGrid(card_min=ENTRY_MIN_PX, fill_rows=True)
            cards = []
            for article in articles:
                entry = Entry(article, show_section=show_section)
                entry.chosen.connect(self.show_topic)
                cards.append(entry)
                self.entries.append(entry)
            grid.set_cards(cards)
            self._list.addWidget(grid)
            first = False
        self._list.addStretch(1)

    def _open_first(self) -> None:
        if self._results:
            self.show_topic(self._results[0].slug)

    # -- one article -------------------------------------------------------

    def show_topic(self, slug: str, from_app: bool = False, came_from: str = "") -> bool:
        """Open an article. Returns whether there was one to open.

        `from_app` says the reader arrived by clicking a control rather than
        by browsing, which is the only thing that decides where Back goes;
        `came_from` is the name of the page Back returns to, for its words.

        An unknown slug lands on the home page rather than on an error. It is
        a mistake - `tests/test_learn.py` walks every topic the views name -
        but the reader did not make it, and a glossary is a poor place to
        display a stack trace.
        """
        article = learn.get(slug)
        if article is None:
            self.show_home()
            return False
        self._slug = slug
        self._return_to_app = from_app
        self._came_from = came_from if from_app else ""
        self.back.setText(f"{glyph('left')}  {back_words(from_app, self._came_from)}")
        self._render(article)
        self._stack.setCurrentIndex(self.ARTICLE)
        self._article_area.verticalScrollBar().setValue(0)
        return True

    @property
    def topic(self) -> str:
        """The article on screen, or "" on the home page."""
        return self._slug if self._stack.currentIndex() == self.ARTICLE else ""

    def set_pages(self, names: Iterable[str]) -> None:
        """The pages *Go to* may offer: every page there is, or none without
        a radio."""
        self._pages = frozenset(names)

    def go_page(self, article: Article) -> str:
        """The page an article offers to go to, or "" for none.

        None where the page is not there, and none where Back already goes
        there: two buttons to the same place is one too many.
        """
        page = article.page
        if not page or page not in self._pages:
            return ""
        if self._return_to_app and page == self._came_from:
            return ""
        return page

    def _render(self, article: Article) -> None:
        _clear(self._body)
        self.see_buttons.clear()
        self.steps.clear()
        self.go_button = None

        eyebrow = QLabel(article.category.upper())
        set_role(eyebrow, "eyebrow")
        self._body.addWidget(eyebrow)
        self._add_body(self._plain(article.title, "articleTitle"), top=4)
        if article.also:
            self._add_body(
                self._plain("Also called " + ", ".join(article.also), "articleAlso"),
                top=2,
            )
        self._add_body(self._rich(article.summary, "articleSummary"), top=10)

        rule = QFrame()
        set_role(rule, "rule")
        rule.setFixedHeight(1)
        self._add_body(rule, top=14)

        for paragraph in article.body:
            self._add_body(self._rich(paragraph, "articleBodyText"), top=12)

        if article.where:
            title = QLabel("WHERE TO FIND IT")
            set_role(title, "eyebrow")
            self._add_body(title, top=22)
            self._add_body(self._rich(article.where, "articleWhere"), top=4)
            page = self.go_page(article)
            if page:
                self.go_button = QPushButton(f"Go to {page}  {glyph('right')}")
                self.go_button.setAutoDefault(False)
                self.go_button.setCursor(Qt.CursorShape.PointingHandCursor)
                self.go_button.clicked.connect(
                    lambda _=False, name=page: self.pageRequested.emit(name)
                )
                self._add_body(self.go_button, top=8, align=Qt.AlignmentFlag.AlignLeft)

        if any(learn.has(slug) for slug in article.see):
            title = QLabel("SEE ALSO")
            set_role(title, "eyebrow")
            self._add_body(title, top=22)
            self._add_body(self._see_also(article), top=6)

        before, after = learn.neighbours(article.slug)
        if before or after:
            rule = QFrame()
            set_role(rule, "rule")
            rule.setFixedHeight(1)
            self._add_body(rule, top=26)
            self._add_body(self._steps(before, after), top=14)
        self._body.addStretch(1)
        self._render_aside(article)
        self._fit_frames()

    def _render_aside(self, article: Article) -> None:
        """The other articles under the same heading, this one marked."""
        _clear(self._aside_layout)
        self.aside_buttons.clear()
        heading = QLabel(f"MORE IN {article.category.upper()}")
        set_role(heading, "eyebrow")
        heading.setWordWrap(True)
        # In line with the titles under it, which their buttons pad.
        heading.setContentsMargins(10, 0, 0, 0)
        self._aside_layout.addWidget(heading)
        self._aside_layout.addSpacing(8)
        for category in learn.load():
            if category.name != article.category:
                continue
            for other in category.articles:
                button = QPushButton(other.title)
                button.setObjectName("asideTopic")
                button.setCheckable(True)
                button.setChecked(other.slug == article.slug)
                button.setAutoDefault(False)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setToolTip(hover_text(learn.plain(other.summary)))
                button.clicked.connect(
                    lambda _=False, target=other.slug: self._follow(target)
                )
                self._aside_layout.addWidget(button)
                self.aside_buttons.append(button)
        self._aside_layout.addStretch(1)

    def _see_also(self, article: Article) -> QWidget:
        holder = QWidget()
        # Wrapping, never squeezed: six chips in one row of a reading column
        # were each cut at both ends.
        row = FlowLayout(holder, spacing=6)
        for slug in article.see:
            other = learn.get(slug)
            if other is None:
                # Never rendered as a dead chip. Same rule as an inline link
                # to a missing article: nothing may look clickable and then
                # do nothing.
                continue
            button = QPushButton(other.title)
            set_role(button, "chip")
            button.setAutoDefault(False)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(hover_text(learn.plain(other.summary)))
            button.clicked.connect(
                lambda _checked=False, target=slug: self._follow(target)
            )
            row.addWidget(button)
            self.see_buttons.append(button)
        return holder

    def _steps(self, before: Article | None, after: Article | None) -> QWidget:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        for article, forward in ((before, False), (after, True)):
            if article is None:
                row.addStretch(1)
                continue
            card = StepCard(article, forward)
            card.chosen.connect(self._follow)
            row.addWidget(card, 1)
            self.steps.append(card)
        return holder

    def _plain(self, text: str, name: str) -> QLabel:
        label = QLabel(learn.plain(text))
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def _rich(self, paragraph: str, name: str) -> QLabel:
        """A paragraph, with its cross-references live.

        Following a link inside the prose is the difference between a glossary
        and a set of index cards - the whole reason the content carries
        `[[slug]]` markup rather than naming other articles in plain words.
        """
        label = QLabel(learn.to_html(paragraph))
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        label.linkActivated.connect(self._follow)
        return label

    def _follow(self, slug: str) -> None:
        """Step to another article from inside this one.

        Keeps whichever journey the reader was on: somebody who came from a
        control and read two links deep still wants Back to return them to the
        control, not to a glossary they never opened.
        """
        self.show_topic(slug, from_app=self._return_to_app, came_from=self._came_from)

    def _add_body(
        self, widget: QWidget, top: int = 0, align: Qt.AlignmentFlag | None = None
    ) -> None:
        if top:
            self._body.addSpacing(top)
        if align is None:
            self._body.addWidget(widget)
        else:
            self._body.addWidget(widget, 0, align)

    def _fit_frames(self) -> None:
        """The reading column alone, or with the heading's articles beside it.

        Beside it only where both fit at their own widths; under that the
        article has the page, because a reading column squeezed to make room
        for a list of titles is the worse trade.
        """
        # The page's own width less the article's margins, never the scroll
        # area's: an article opened from the home page is measured before
        # its own page has been laid out.
        room = self.width() - 40
        wide = room >= ASIDE_FROM_PX
        self._aside.setVisible(wide)
        width = READING_PX + (ASIDE_GAP_PX + ASIDE_PX if wide else 0)
        self._top_frame.setMaximumWidth(width)
        self._body_frame.setMaximumWidth(width)

    @property
    def aside_shown(self) -> bool:
        return not self._aside.isHidden()

    def _back(self) -> None:
        if self._return_to_app:
            self.backRequested.emit()
            return
        self.show_home()

    def _back_key(self) -> None:
        """Alt+Left, or a mouse's back button: Back, where there is one."""
        if self.isVisible() and self._stack.currentIndex() == self.ARTICLE:
            self._back()

    # -- events ------------------------------------------------------------

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt's name
        # Escape in the search box empties it, back to browsing.
        if (
            watched is self.search
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Escape
            and self.search.text()
        ):
            self.search.clear()
            return True
        return super().eventFilter(watched, event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() == Qt.MouseButton.BackButton:
            self._back_key()
            return
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self.subheading.setVisible(self.height() >= SHORT_PAGE_PX)
        self._fit_frames()

    # -- the page protocol -------------------------------------------------

    def set_level(self, level: Level) -> None:
        """Accepted and remembered; nothing here is gated on it.

        See the module docstring: levels decide what you may change, never
        what you may understand. The method exists because the window calls it
        on every page, and a Learn tab that quietly went missing at Simple
        would be the exact opposite of the point.
        """
        self.level = level

    def start(self) -> None:
        """Nothing to start. This is the one screen with nothing live on it."""

    def stop(self) -> None:
        """Nothing to stop, for the same reason."""


__all__ = [
    "MAX_RESULTS",
    "Entry",
    "LearnView",
    "StepCard",
    "back_words",
    "section_counts",
]
