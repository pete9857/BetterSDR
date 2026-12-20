"""A row of buttons that wraps onto another line rather than widening the window.

The Discover screen's band chips were a horizontal box, and a horizontal box
cannot be narrower than everything in it laid side by side. Measured with the
real Windows fonts, the ten chips at Simple asked for 1178 px and the eleven
at Standard 1312 px, in a window that declares a 900 px minimum - so the chip
row, not the window, decided how narrow the app could go, and a laptop at
150% scaling (1280 px across) could not show the Standard screen whole. Every
chip added made it worse.

`wrap_rows` is the arithmetic, a plain function tested without a window, and
`FlowLayout` is the shape of Qt's own flow-layout example around it. The
narrowest it can go is its widest item, and its height follows from the width
it is given. A hidden item takes no room, so a chip levelled out of sight
leaves no gap behind it.

The same layout carries a row of controls that would not fit across a
small window, the Discover screen's Scan, Monitor and list options, and
there `push_last` keeps the last item (the options) at the right-hand edge
while it shares a row, so the row reads as actions on the left and settings
on the right until the window is too narrow for both. Items in a row are
centred on one line, so a tall button and a short drop-down sit level.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QWidget, QWidgetItem


def wrap_rows(widths: Sequence[int], available: int, spacing: int) -> list[list[int]]:
    """The indices of `widths`, left to right, broken into rows that fit `available`.

    Order is kept: an item never moves up to fill a gap an earlier row left,
    because the chips are in frequency order and that order is the point. An
    item wider than the space on its own still gets a row to itself rather
    than being dropped - a clipped chip can still be read and pressed.
    """
    rows: list[list[int]] = []
    used = 0
    for index, width in enumerate(widths):
        if rows and used + spacing + width <= available:
            rows[-1].append(index)
            used += spacing + width
        else:
            rows.append([index])
            used = width
    return rows


class FlowLayout(QLayout):
    """Items left to right at their own size, onto a new row when one is full."""

    def __init__(
        self, parent: QWidget | None = None, spacing: int = 6, push_last: bool = False
    ) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._push_last = push_last
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    # -- QLayout's bookkeeping ---------------------------------------------

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802 - Qt's name
        self._items.append(item)

    def insertWidget(self, index: int, widget: QWidget) -> None:  # noqa: N802
        """Put `widget` at `index` in the order, as a box layout would."""
        self.addChildWidget(widget)
        index = len(self._items) if index < 0 else min(index, len(self._items))
        self._items.insert(index, QWidgetItem(widget))
        self.invalidate()

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    # -- size --------------------------------------------------------------

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def minimumSize(self) -> QSize:  # noqa: N802
        """The widest item and the tallest, which is one item to a row."""
        size = QSize(0, 0)
        for item in self._shown():
            size = size.expandedTo(item.sizeHint())
        margins = self.contentsMargins()
        return size + QSize(
            margins.left() + margins.right(), margins.top() + margins.bottom()
        )

    def sizeHint(self) -> QSize:  # noqa: N802
        # Not the one-row width. A hint that wide is the minimum this layout
        # exists to get rid of, arriving by the side door: a window opened at
        # its hint would come up as wide as the old row.
        return self.minimumSize()

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    # -- placing -----------------------------------------------------------

    def _shown(self) -> list[QLayoutItem]:
        # `isEmpty` is true for a hidden widget, which is what lets a chip
        # levelled away take its room with it.
        return [item for item in self._items if not item.isEmpty()]

    def _arrange(self, rect: QRect, apply: bool) -> int:
        """Place the items inside `rect`, or only measure; the height either way."""
        margins = self.contentsMargins()
        area = rect.adjusted(
            margins.left(), margins.top(), -margins.right(), -margins.bottom()
        )
        items = self._shown()
        if not items:
            return margins.top() + margins.bottom()
        hints = [item.sizeHint() for item in items]
        gap = max(0, self.spacing())
        last = len(items) - 1
        y = area.y()
        for row in wrap_rows([hint.width() for hint in hints], area.width(), gap):
            height = max(hints[index].height() for index in row)
            x = area.x()
            for index in row:
                at = x
                if self._push_last and index == last and len(row) > 1:
                    at = max(x, area.x() + area.width() - hints[index].width())
                if apply:
                    top = y + (height - hints[index].height()) // 2
                    items[index].setGeometry(QRect(QPoint(at, top), hints[index]))
                x += hints[index].width() + gap
            y += height + gap
        return y - gap - rect.y() + margins.bottom()
