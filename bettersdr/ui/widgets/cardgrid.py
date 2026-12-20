"""The Discover list's cards, in as many columns as the window has room for.

One column of cards on a wide window is a long thin list with the name at
the far left and the button at the far right, a whole screen apart, and a
screenful of it holds a dozen signals. So the cards go side by side: one
column on a small window, two on a laptop, three or four on a large
monitor - and
never so many that a card is narrower than it can draw itself in. Read left
to right, then down, so the order the list is sorted in is the order it is
read in.

The window decides the count, not a guess about the user's screen: Windows'
display scaling means a 1920 x 1080 laptop at 150% gives the app the room a
1280 x 720 screen would, so the same machine can want one answer at one
setting and another at the next. `columns_for` is the arithmetic, a plain
function, and `CardGrid` re-lays its cards only when the answer changes.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QWidget

# The narrowest a found signal's card is allowed to be drawn: its icon, a
# name, a line under it, the strength bars and the Listen button with room
# for the words between them. A monitor's card carries Hold and Skip as well,
# and a third line - "heard 17 times, up 100% of the time - last heard just
# now" - that was cut to half its length at 600.
CARD_MIN_PX = 520
ACTIVITY_MIN_PX = 700
# Four is a 2560 px screen: three there made every card 800 px wide with its
# name and its button a long way apart, which is the one-column fault again.
# More than four and the eye has too many places to start a row.
MAX_COLUMNS = 4
SPACING = 8


def columns_for(
    width: int,
    card_min: int = CARD_MIN_PX,
    spacing: int = SPACING,
    most: int = MAX_COLUMNS,
) -> int:
    """How many columns of cards at least `card_min` wide fit across `width`."""
    if card_min <= 0:
        return 1
    fits = (width + spacing) // (card_min + spacing)
    return int(max(1, min(most, fits)))


class CardGrid(QWidget):
    """Cards in reading order, in as many columns as `columns_for` allows.

    Owns their placing and nothing else: a card given to it is shown, a card
    left out of the next `set_cards` is taken out of the layout, and deleting
    it remains the caller's business, because the monitor keeps its cards
    and moves them while the sweep's list rebuilds them.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        card_min: int = CARD_MIN_PX,
        fill_rows: bool = False,
    ):
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(SPACING)
        self._cards: list[QWidget] = []
        # Empty stand-ins for the columns a short list leaves empty; see
        # `_place`.
        self._fillers: list[QWidget] = []
        self._card_min = card_min
        self._columns = 1
        # Whether a card fills its row's height. Not for the Discover lists,
        # where a card opens its explanation and the one beside it must not
        # grow to match; for cards that never change size, like Learn's,
        # so the rows read as rows rather than as a ragged hem.
        self._fill_rows = fill_rows

    @property
    def columns(self) -> int:
        return self._columns

    @property
    def cards(self) -> tuple[QWidget, ...]:
        return tuple(self._cards)

    def set_card_min(self, card_min: int) -> None:
        """The narrowest card the list now holds, which differs by mode."""
        if card_min == self._card_min:
            return
        self._card_min = card_min
        self._reflow(self.width(), force=True)

    def set_cards(self, cards: Sequence[QWidget]) -> None:
        """Show exactly these, in this order."""
        wanted = list(cards)
        if wanted == self._cards:
            return
        # Hidden as well as unplaced: a widget taken out of a layout stays a
        # child where it was last drawn, over whichever card moves there.
        for card in self._cards:
            if card not in wanted:
                card.hide()
        self._cards = wanted
        self._place()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self._reflow(event.size().width())

    def _reflow(self, width: int, force: bool = False) -> None:
        columns = columns_for(width, self._card_min, self._grid.spacing())
        if force or columns != self._columns:
            self._columns = columns
            self._place()

    def _place(self) -> None:
        while self._grid.count():
            self._grid.takeAt(0)
        columns = self._columns
        for index, card in enumerate(self._cards):
            row, column = index // columns, index % columns
            if self._fill_rows:
                self._grid.addWidget(card, row, column)
            else:
                # Top-aligned, so a card with its explanation open grows on
                # its own and does not stretch the one beside it to match.
                self._grid.addWidget(card, row, column, Qt.AlignmentFlag.AlignTop)
            card.show()
        # A column with nothing in it gets its share of the stretch but no
        # spacing beside it, so one card alone in four columns came out 6 px
        # wider than a card in a full row - and on the Bookmarks page, where
        # each group is a grid of its own, the right-hand edges did not line
        # up. A zero-height stand-in makes the column count as used.
        for filler in self._fillers:
            filler.hide()
        for column in range(len(self._cards), columns):
            index = column - len(self._cards)
            if index >= len(self._fillers):
                filler = QWidget(self)
                filler.setFixedHeight(0)
                self._fillers.append(filler)
            filler = self._fillers[index]
            self._grid.addWidget(filler, 0, column)
            filler.show()
        for column in range(MAX_COLUMNS):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)


__all__ = [
    "ACTIVITY_MIN_PX",
    "CARD_MIN_PX",
    "MAX_COLUMNS",
    "CardGrid",
    "columns_for",
]
