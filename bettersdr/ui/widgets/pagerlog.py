"""The pager messages heard on the channel being listened to.

This is the bottom of the right-hand column, under the controls, rather than a
strip across the foot of the display. A pager message is a line of somebody's
writing and writing is read down a column: across the full width of the screen
each message was one short sentence marooned in six inches of empty space, and
the panel coming and going pushed the waterfall around every time a pager
turned up. Under the controls it is a pane of a splitter, so it scrolls on its
own and the reader decides how much of the column it deserves.

It stays out of the way until a pager transmission has actually been seen. A
panel that appears on every narrow FM channel and never says anything teaches
a beginner to ignore that part of the screen; and the moment it does appear is
itself the finding - "there is pager traffic here" - which is the same
argument the Discover list makes.

What it holds outlives the channel it was heard on. The receiver is reset
every time the radio moves - a new frequency is a different transmitter - but
the log is not, because somebody stepping through six pager channels wants to
read what came off all six. That is only honest if every row says where and
when it was heard, so each one carries both, and the only thing that empties
the list is the button that says it does.

Two protocols arrive here and the list does not separate them. A POCSAG page
and a FLEX page are the same thing to the person reading them - somebody's
message, to some pager, at some time - so they share the rows, and which
protocol carried one is an Expert detail on the line under it, beside the bit
rate. The status line names the protocol, because it is the one thing about
the *channel* worth knowing.

The formatting lives in plain functions at the top so it can be tested without
a window, the same as the aircraft card's.
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QSizeF, Qt
from PySide6.QtGui import QColor, QTextOption
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...decode.flex import FlexPage
from ...decode.pager import FLEX, POCSAG, AnyPage, PagerState, is_flex
from ..levels import Level

# How tall the pane opens when it first appears, in a column whose other pane
# is the controls. Stated rather than left to the size hint, because a pane
# whose contents arrive later cannot be sized by one.
PANEL_HEIGHT = 260
# The narrowest it may be squeezed to. Well under what the control column
# above it already measures for itself, so this never widens the column - it
# is here so that a message is never cut in half if that ever changes.
MIN_WIDTH = 200
# How many messages are kept. The receiver holds two hundred of its own and
# throws them away on every retune, so this is the number that matters: it is
# the whole log the user can scroll back through, across channels.
MAX_ROWS = 250

LOG_STYLE = """
QWidget#pagerLog { background: #0d1219; border-top: 1px solid #1d232b; }
QLabel#pagerTitle { color: #e6edf3; font-size: 13px; font-weight: 600; }
QLabel#pagerStatus { color: #6d7b89; font-size: 11px; }
QLabel#pagerEmpty { color: #6d7b89; font-size: 12px; }
QPushButton#pagerClear {
    color: #b6c2ce; background: #161c25; border: 1px solid #26303b;
    border-radius: 3px; padding: 2px 8px; font-size: 11px;
}
QPushButton#pagerClear:hover { background: #1d2530; color: #e6edf3; }
QPushButton#pagerClear:disabled { color: #4a545f; border-color: #1d232b; }
/* Both the scroll area and its viewport have to be named - see
   `discover_view.py` for what happens when only one of them is. */
QScrollArea { border: none; background: #0d1219; }
QWidget#pagerRows { background: #0d1219; }
QFrame#pagerRow { background: transparent; border-bottom: 1px solid #161c25; }
QLabel#pagerTime { color: #6d7b89; font-size: 11px; }
QLabel#pagerWhere { color: #6d7b89; font-size: 11px; }
QLabel#pagerWho { color: #5ad1ff; font-size: 11px; font-weight: 600; }
/* The message is a text edit rather than a label - see `_Message` - so it
   has a background and a border of its own to take away. */
QTextEdit#pagerText, QTextEdit#pagerBeep {
    background: transparent; border: none; padding: 0; font-size: 12px;
}
QTextEdit#pagerText { color: #e6edf3; }
QTextEdit#pagerBeep { color: #8b98a5; font-style: italic; }
QLabel#pagerNote { color: #6d7b89; font-size: 11px; }
"""

WAITING = (
    "Pager traffic on this channel. Messages appear here as they are sent - "
    "they arrive in bursts, so there may be nothing for a minute at a time."
)
# What the heading says when the list is being kept but nothing is being read:
# the radio has moved somewhere with no pager decoder running, and every row
# on screen was heard somewhere else.
HELD = "Not reading pagers here - these were heard earlier"


def moment(received: float) -> str:
    """The wall-clock time a message arrived, to the second."""
    return time.strftime("%H:%M:%S", time.localtime(received))


def frequency_text(hz: float) -> str:
    """The dial position a message was heard on.

    Four decimals of a megahertz is 100 Hz, finer than any pager channel
    raster - and the trailing zeros come off, so it reads "929.6625 MHz" and
    "152.48 MHz" rather than padding both out to the same false precision.
    """
    if hz <= 0:
        return ""
    text = f"{hz / 1e6:.4f}".rstrip("0").rstrip(".")
    return f"{text} MHz"


def unseen(
    seen: dict[int, AnyPage], pages: tuple[AnyPage, ...]
) -> tuple[list[AnyPage], dict[int, AnyPage]]:
    """Which of these pages have not been dealt with, and what to remember.

    The receiver hands over its whole list every frame, thirty times a second,
    appending to the end and dropping the oldest off the front - so counting
    cannot say what is new and the pages themselves have to be recognised.
    They are the same objects from snapshot to snapshot, so identity is the
    cheapest answer, and what is remembered is the objects rather than bare
    ids: holding one is what stops its id being handed to something else.

    Two things follow, and both were faults on air. *Dealt with* is not *on
    screen* - a page the user cleared away has been dealt with, and forgetting
    it emptied the log for a thirtieth of a second before the next snapshot
    filled it straight back up. And nothing outside the snapshot can ever be
    offered again, so the rest is forgotten here and this stays the size of
    the receiver's own list rather than growing all afternoon.
    """
    fresh = [page for page in pages if id(page) not in seen]
    return fresh, {id(page): page for page in pages}


def capcode_text(capcode: int) -> str:
    """The pager's own number, padded the way pager operators write it."""
    return f"{capcode:07d}"


def message_text(page: AnyPage) -> str:
    """What the page actually says, or a plain sentence when it says nothing.

    A page with no message is not a fault and not an empty string: it is a
    real thing pagers do, and the honest answer is to say which it was - so a
    page whose message did not survive says that, rather than claiming to be
    a beep somebody meant to send. Neither sentence guesses at *why* the
    message was lost, because the receiver does not know.

    A FLEX message can arrive in pieces across frames, and one whose rest
    never came is shown with an ellipsis rather than held back - half of
    somebody's message with an honest mark on the end is worth more than
    nothing, and `FlexPage.label` is where that mark is put.
    """
    if page.kind in ("tone", "lost"):
        return page.label
    if is_flex(page) and not page.complete and page.text:
        return page.label
    return page.text or "Empty message"


def detail_text(page: AnyPage) -> str:
    """The engineering behind one row, for Expert.

    It opens with the protocol, because the list mixes the two and nothing
    else on the row says which this was. A POCSAG page read as text against
    its own function bits says so. The decoder is right to overrule them -
    see `decode/pocsag.py` - but an Expert reading a message that looks
    nothing like the numeric page the transmitter announced deserves to be
    told which of the two won. A FLEX page says where in the network's own
    clock it was sent, and whether all of it arrived.
    """
    if is_flex(page):
        return _flex_detail(page)
    parts = [f"{POCSAG} {page.baud} bps", page.kind]
    if page.kind == "alphanumeric" and page.function != 3:
        parts.append("read as text, function bits said numeric")
    parts.extend(_errors_text(page.errors))
    return "   ".join(parts)


def _flex_detail(page: FlexPage) -> str:
    mode = page.mode or f"{page.baud} bps"
    parts = [f"{FLEX} {mode}", page.kind]
    if page.frame >= 0:
        parts.append(f"frame {page.frame} of cycle {page.cycle}")
    if not page.complete and page.kind not in ("tone", "lost"):
        parts.append("the rest of this message never arrived")
    parts.extend(_errors_text(page.errors))
    return "   ".join(parts)


def _errors_text(errors: int) -> list[str]:
    if not errors:
        return []
    return [f"{errors} lost codeword{'s' if errors > 1 else ''}"]


def status_text(state: PagerState | None) -> str:
    """The line under the heading: what is being read, and how well.

    The protocol leads, because it is the one thing about the channel that
    is not on any row: a reader who wants to know whether this is POCSAG or
    FLEX is asking about the transmitter, not about a message.
    """
    if state is None:
        return ""
    if not state.heard:
        return "Listening"
    protocol = state.protocol or ""
    rate = "" if state.baud is None else f" {state.baud} bps"
    return (
        f"{protocol}{rate}   "
        f"{len(state.pages)} message{'' if len(state.pages) == 1 else 's'}   "
        f"{state.quality * 100:.0f}% of codewords intact"
    )


class _Message(QTextEdit):
    """What the page said, wrapped so that every character of it is on screen.

    A label cannot do this. `QLabel` wraps at spaces and nowhere else, and it
    reports its longest word as the narrowest it can be - so a numeric page,
    which is one unbroken run of digits, and an alphanumeric one with a long
    reference in it made the row wider than the column. The scroll area then
    obliged the row, and having no horizontal bar of its own - deliberately,
    see `_build` - it cut the message off at the right-hand edge with nothing
    to say that it had.

    A read-only text edit wraps at a word boundary where there is one and
    anywhere at all where there is not, which is the only rule that can
    promise the whole message fits whatever the column's width is. It keeps
    the two things the label offered as well - the text can be selected and
    copied, and a right click offers to - and gives up everything else: it
    has no bars, takes no wheel, and is exactly as tall as its own text, so
    from the outside it is a label that wraps properly.
    """

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        # No bars, ever: the height follows the text instead, and the wheel
        # belongs to the list this sits in - see `wheelEvent`.
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # Click to select, never Tab: two hundred and fifty messages are not
        # two hundred and fifty stops on the way through the control column.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.viewport().setAutoFillBackground(False)
        self.document().setDocumentMargin(0)
        # Never wider than it is given, whatever is in it - the whole point -
        # and never taller than it needs, which `_fit` keeps true.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.setPlainText(text)

    def _fit(self, size: QSizeF) -> None:
        """Be as tall as the text is, at whatever width the column has now.

        The document is laid out again after every change of width, so a
        narrower column is more lines and a taller row, never a bar.
        """
        self.setFixedHeight(math.ceil(size.height()))

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt's name
        """Never take the wheel. There is nothing here to scroll, and a
        text edit given a turn with Ctrl held would zoom its own font - one
        message in a different size from the rest, for having been under the
        pointer. Refused, the turn goes to the list behind."""
        event.ignore()


class _Row(QFrame):
    """One message. Built once and never updated - a page does not change.

    Three lines down a narrow column rather than three fields across a wide
    one: when it was heard, where, and whose pager it was, then what it said,
    then the decoding behind it for Expert. The page object itself is kept,
    because it is how the log tells a message it has already shown from one
    it has not.
    """

    def __init__(
        self,
        page: AnyPage,
        center_hz: float,
        level: Level,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("pagerRow")
        self.page = page
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 4)
        layout.setSpacing(1)

        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(8)
        clock = QLabel(moment(page.received))
        clock.setObjectName("pagerTime")
        meta.addWidget(clock)
        where = QLabel(frequency_text(center_hz))
        where.setObjectName("pagerWhere")
        meta.addWidget(where)
        meta.addStretch(1)
        who = QLabel(capcode_text(page.capcode))
        who.setObjectName("pagerWho")
        meta.addWidget(who)
        layout.addLayout(meta)

        text = _Message(message_text(page))
        # Neither a beep nor a lost message is somebody's words, so neither
        # is set in the type the words are set in.
        quiet = page.kind in ("tone", "lost")
        text.setObjectName("pagerBeep" if quiet else "pagerText")
        layout.addWidget(text)

        self.detail = QLabel(detail_text(page))
        self.detail.setObjectName("pagerNote")
        self.detail.setWordWrap(True)
        self.detail.setVisible(level >= Level.EXPERT)
        layout.addWidget(self.detail)

    def set_level(self, level: Level) -> None:
        self.detail.setVisible(level >= Level.EXPERT)


class PagerLog(QWidget):
    """Pager messages, newest at the top."""

    def __init__(
        self, level: Level = Level.SIMPLE, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.level = level
        self._rows: list[_Row] = []
        # Which pages have already been dealt with, by identity, holding each
        # one so its id cannot be handed to something else. The receiver
        # appends to its list and drops the oldest off the front, so counting
        # is not enough to tell what is new - and *dealt with* is not the same
        # as *on screen*: a page cleared away has been dealt with too, or the
        # next snapshot would put the whole log straight back.
        self._seen: dict[int, AnyPage] = {}
        # Whether pager data is being read on this channel right now, which is
        # a different question from whether the list has anything in it.
        self._reading = False
        self._build()
        self.setMinimumWidth(MIN_WIDTH)
        self.setVisible(False)

    def _build(self) -> None:
        self.setObjectName("pagerLog")
        self.setStyleSheet(LOG_STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 6, 8, 6)
        outer.setSpacing(2)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("Pager messages")
        title.setObjectName("pagerTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.clear_button = QPushButton("Clear log")
        self.clear_button.setObjectName("pagerClear")
        self.clear_button.setToolTip(
            "Forget every message in the list, including any heard on other "
            "frequencies."
        )
        # A button that empties an empty list is a control that cannot do
        # anything, which is the one thing nothing on screen may look like.
        self.clear_button.setEnabled(False)
        self.clear_button.clicked.connect(self.clear_log)
        head.addWidget(self.clear_button)
        outer.addLayout(head)

        self.status = QLabel("")
        self.status.setObjectName("pagerStatus")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)

        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        # Messages wrap; nothing here is ever wider than the column, so a
        # horizontal bar could only ever be a way to lose the right-hand edge.
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area.viewport().setAutoFillBackground(True)
        palette = self.area.viewport().palette()
        palette.setColor(self.area.viewport().backgroundRole(), QColor("#0d1219"))
        self.area.viewport().setPalette(palette)
        holder = QWidget()
        holder.setObjectName("pagerRows")
        self.rows = QVBoxLayout(holder)
        self.rows.setContentsMargins(0, 0, 6, 0)
        self.rows.setSpacing(2)
        self.empty = QLabel(WAITING)
        self.empty.setObjectName("pagerEmpty")
        self.empty.setWordWrap(True)
        self.rows.addWidget(self.empty)
        self.rows.addStretch(1)
        self.area.setWidget(holder)
        outer.addWidget(self.area, 1)

    def set_level(self, level: Level) -> None:
        self.level = level
        for row in self._rows:
            row.set_level(level)

    def reset_channel(self) -> None:
        """The radio has moved: stop reading, but keep what was read.

        Every row says which frequency it was heard on, so none of it becomes
        untrue when the dial moves - and a scanner stepping across a paging
        band would otherwise throw a message away a tenth of a second after
        putting it up.
        """
        self._reading = False
        self.status.setText(HELD if self._rows else "")
        self.setVisible(bool(self._rows))

    def clear_log(self) -> None:
        """Forget every message. The only thing that empties the list."""
        for row in self._rows:
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()
        # `_seen` is deliberately left alone. The receiver still has these
        # pages in its own list and will offer them again on the very next
        # frame, so forgetting them here emptied the log for a thirtieth of a
        # second and then filled it back up.
        self.empty.setVisible(True)
        self.clear_button.setEnabled(False)
        if not self._reading:
            self.status.setText("")
            self.setVisible(False)

    def update_state(self, state: PagerState | None, center_hz: float = 0.0) -> None:
        """Show whatever is new since the last call.

        Rows are appended rather than rebuilt. A message never changes once it
        has been decoded, and rebuilding the list every frame would throw away
        the user's scroll position thirty times a second - which on a busy
        channel means they could never finish reading one.
        """
        if state is None:
            if self._reading or self.isVisible() != bool(self._rows):
                self.reset_channel()
            return
        # The pane earns its place only once the channel has been shown to
        # carry pager data. A sync codeword is proof of that - a POCSAG batch
        # or a FLEX frame, whichever - and a message is not needed, and may
        # be minutes away. Once it is holding messages it stays, because they
        # are the only copy of what was heard.
        self._reading = state.heard > 0
        self.status.setText(status_text(state))
        fresh, self._seen = unseen(self._seen, state.pages)
        for page in fresh:
            self._add(page, center_hz)
        self.setVisible(self._reading or bool(self._rows))

    def _add(self, page: AnyPage, center_hz: float) -> None:
        row = _Row(page, center_hz, self.level)
        self.rows.insertWidget(0, row)
        self._rows.insert(0, row)
        self.empty.setVisible(False)
        self.clear_button.setEnabled(True)
        while len(self._rows) > MAX_ROWS:
            old = self._rows.pop()
            old.setParent(None)
            old.deleteLater()


__all__ = [
    "HELD",
    "MAX_ROWS",
    "MIN_WIDTH",
    "PANEL_HEIGHT",
    "PagerLog",
    "capcode_text",
    "detail_text",
    "frequency_text",
    "message_text",
    "moment",
    "status_text",
    "unseen",
]
