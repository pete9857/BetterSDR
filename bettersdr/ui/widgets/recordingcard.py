"""One recording, saved song or re-cut as a card in the Recordings list.

Every word a card says is a plain function here, tested without a window,
as `trunkcard.py` does for the Trunked page: the title, the line of facts
under it, the icon, and the order the list is sorted in. Then the delegate
that draws a card - a delegate and not a widget per card, because the list
is walked with the keyboard, selected several at a time with Ctrl and
Shift, and may run to hundreds, which is what a list view already does.

**A card is titled by who, else where.** The station's name where the notes
have one, the artist and title for a saved song, and otherwise the
frequency - never the file name, which is what the old table led with and
nobody reads. The line under it is the band, when, and what is in it,
said in terms of what it holds: songs for a station that named some,
transmissions for a two-way channel, and for a file that can only be
played, that.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ...audio import extract
from ...audio.catalog import RECORDING, RECUT, SONG, Item
from ...core.bookmarks import format_hz
from ...scan import bandplan
from ..levels import Level
from ..theme import C
from .icons import glyph

SEP = "  ·  "
ITEM_ROLE = Qt.ItemDataRole.UserRole
PLAYING_ROLE = Qt.ItemDataRole.UserRole + 1

# The orders the list can be put in, by what the Sort drop-down says.
NEWEST, OLDEST, LONGEST, FREQUENCY, NAME = (
    "newest",
    "oldest",
    "longest",
    "frequency",
    "name",
)
ORDERS = (
    ("Newest first", NEWEST),
    ("Oldest first", OLDEST),
    ("Longest first", LONGEST),
    ("By frequency", FREQUENCY),
    ("By name", NAME),
)

# A card: how tall, how far in, and the icon's tile.
CARD_PX = 64
GAP_PX = 6
PAD_PX = 12
TILE_PX = 38
# A quiet share of dead air is not worth a word on the card.
QUIET_WORTH = 0.05

# What a recording that cannot be cut says on its card, shortly; the whole
# reason is on the page beside it.
SHORT_PROBLEMS = {
    extract.RAW_IQ: "Raw IQ capture",
    extract.RUNNING: "Recording now",
    extract.MISSING: "Audio missing",
    extract.EMPTY: "Empty",
    extract.NO_NOTES: "No notes",
    extract.NO_READINGS: "No readings in its notes",
}


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' if count != 1 else ''}"


def format_length(seconds: float) -> str:
    """`1:02:03` for an hour, `4:05` under one - the way a player writes it."""
    whole = int(round(max(0.0, seconds)))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_when(started: datetime | None, now: datetime | None = None) -> str:
    """`Sun 14 Dec 11:09` in local time, with the year where it is not
    this one, or nothing."""
    if started is None:
        return ""
    local = started.astimezone()
    now = (now or datetime.now()).astimezone()
    if local.year != now.year:
        return local.strftime("%a %d %b %Y %H:%M")
    return local.strftime("%a %d %b %H:%M")


def band_of(item: Item) -> bandplan.Band | None:
    if item.center_hz <= 0:
        return None
    return bandplan.find(item.center_hz)


def title_text(item: Item) -> str:
    """Who, else where: the station or the song, else the frequency."""
    if item.kind == SONG:
        if item.artist and item.title:
            return f"{item.artist} - {item.title}"
        return item.title or item.name
    if item.station:
        return item.station
    if item.center_hz > 0:
        return format_hz(item.center_hz)
    return item.name


def contents_text(item: Item, level: Level = Level.STANDARD) -> str:
    """What is in it, in a few words - or why it can only be played."""
    if item.kind == SONG:
        return "Saved song"
    if item.kind == RECUT:
        return "Silence removed"
    row = item.row
    if row is None:
        return ""
    if row.problem:
        return SHORT_PROBLEMS.get(row.problem, "Cannot be cut")
    if row.songs:
        return _plural(row.songs, "song")
    band = band_of(item)
    if band is not None and band.continuous:
        # A broadcast is one long transmission; counting it says nothing.
        return ""
    if row.transmissions:
        words = _plural(row.transmissions, "transmission")
        if level >= Level.STANDARD and row.dead_share >= QUIET_WORTH:
            words += f", {row.dead_share * 100:.0f}% quiet"
        return words
    return ""


def fact_phrases(item: Item, level: Level = Level.STANDARD) -> list[str]:
    """The line under the title: where, which band, when, what is in it.

    The frequency where the title is a name rather than the frequency, the
    band where the plan has one, then when and what - in that order, so the
    words that give way to a narrow card are the last ones.
    """
    phrases: list[str] = []
    title = title_text(item)
    if item.center_hz > 0:
        where = format_hz(item.center_hz)
        if where != title:
            phrases.append(where)
        band = band_of(item)
        if band is not None and item.kind != SONG:
            phrases.append(band.name)
    when = format_when(item.started)
    if when:
        phrases.append(when)
    contents = contents_text(item, level)
    if contents:
        phrases.append(contents)
    return phrases


def facts_text(item: Item, level: Level = Level.STANDARD) -> str:
    return SEP.join(fact_phrases(item, level))


def icon_name(item: Item) -> str:
    if item.kind == SONG:
        return "music"
    if item.kind == RECUT:
        return "cut"
    if item.row is not None and item.row.problem == extract.RAW_IQ:
        return "waves"
    band = band_of(item)
    return band.icon if band is not None and band.icon else "record"


def _when_key(item: Item) -> float:
    return item.started.timestamp() if item.started is not None else float("-inf")


SORT_KEYS: dict[str, tuple[Callable[[Item], object], bool]] = {
    NEWEST: (_when_key, True),
    OLDEST: (_when_key, False),
    LONGEST: (lambda item: item.seconds, True),
    FREQUENCY: (lambda item: (item.center_hz, _when_key(item)), False),
    NAME: (lambda item: (title_text(item).lower(), -_when_key(item)), False),
}


def ordered(items: list[Item] | tuple[Item, ...], order: str) -> list[Item]:
    """The items in a Sort order: the measurement, never the words - 1:02:03
    is longer than 4:05 and 162.55 MHz is above 94.9 MHz. A recording with
    no time sorts as the oldest."""
    key, reverse = SORT_KEYS.get(order, SORT_KEYS[NEWEST])
    return sorted(items, key=key, reverse=reverse)


def count_text(kind: str, count: int) -> str:
    noun = {RECORDING: "recording", SONG: "saved song", RECUT: "re-cut"}[kind]
    return _plural(count, noun)


def selection_title(items: list[Item]) -> str:
    """The heading over several picked at once."""
    if len(items) == 1:
        return title_text(items[0])
    kinds = {item.kind for item in items}
    kind = kinds.pop() if len(kinds) == 1 else RECORDING
    return f"{count_text(kind, len(items))} picked"


# -- drawing --------------------------------------------------------------------


def _font(base: QFont, pixels: int, weight: QFont.Weight) -> QFont:
    font = QFont(base)
    font.setPixelSize(pixels)
    font.setWeight(weight)
    return font


class CardDelegate(QStyledItemDelegate):
    """Draws a list row as a card: the icon in its tile, the title and the
    length on one line, the facts under them. Lit while it is the one
    being heard, outlined in the accent while picked."""

    def __init__(self, parent=None, level: Level = Level.SIMPLE) -> None:
        super().__init__(parent)
        self.level = level

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt's name
        return QSize(max(200, option.rect.width()), CARD_PX + GAP_PX)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        item: Item | None = index.data(ITEM_ROLE)
        if item is None:
            return
        playing = bool(index.data(PLAYING_ROLE))
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focused = bool(option.state & QStyle.StateFlag.State_HasFocus)
        quiet = not item.playable

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(option.rect).adjusted(0.5, 0.5, -0.5, -GAP_PX - 0.5)
        path = QPainterPath()
        path.addRoundedRect(card, 10, 10)
        if selected:
            fill, edge = C.ACCENT_SOFT, C.ACCENT if focused else C.ACCENT_LINE
        else:
            fill, edge = C.SURFACE, C.BORDER_STRONG if hovered else C.LINE
        painter.fillPath(path, QColor(fill))
        painter.setPen(QPen(QColor(edge), 1))
        painter.drawPath(path)

        tile = QRectF(
            card.left() + PAD_PX,
            card.center().y() - TILE_PX / 2,
            TILE_PX,
            TILE_PX,
        )
        tile_path = QPainterPath()
        tile_path.addRoundedRect(tile, 9, 9)
        painter.fillPath(tile_path, QColor(C.GOOD_SOFT if playing else C.FIELD))
        if playing:
            painter.setPen(QColor(C.GOOD))
        else:
            painter.setPen(QColor(C.TEXT_3 if quiet else C.ACCENT_TEXT))
        painter.setFont(_font(option.font, 18, QFont.Weight.Normal))
        painter.drawText(
            tile,
            Qt.AlignmentFlag.AlignCenter,
            glyph("volume" if playing else icon_name(item)),
        )

        left = tile.right() + 12
        right = card.right() - PAD_PX
        length = format_length(item.seconds) if item.seconds > 0 else ""
        small = _font(option.font, 12, QFont.Weight.Normal)
        small_metrics = QFontMetrics(small)
        length_w = small_metrics.horizontalAdvance(length) if length else 0

        title_font = _font(option.font, 14, QFont.Weight.DemiBold)
        title_metrics = QFontMetrics(title_font)
        top = card.top() + 12
        title_rect = QRectF(left, top, right - left - length_w - 10, 20)
        painter.setFont(title_font)
        painter.setPen(QColor(C.TEXT_2 if quiet else C.TEXT))
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title_metrics.elidedText(
                title_text(item), Qt.TextElideMode.ElideRight, int(title_rect.width())
            ),
        )
        painter.setFont(small)
        if length:
            painter.setPen(QColor(C.TEXT_2))
            painter.drawText(
                QRectF(right - length_w, top, length_w, 20),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                length,
            )
        facts_rect = QRectF(left, top + 22, right - left, 18)
        painter.setPen(QColor(C.TEXT_3 if quiet else C.TEXT_2))
        painter.drawText(
            facts_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            small_metrics.elidedText(
                facts_text(item, self.level),
                Qt.TextElideMode.ElideRight,
                int(facts_rect.width()),
            ),
        )
        painter.restore()


__all__ = [
    "CARD_PX",
    "ITEM_ROLE",
    "ORDERS",
    "PLAYING_ROLE",
    "CardDelegate",
    "band_of",
    "contents_text",
    "count_text",
    "fact_phrases",
    "facts_text",
    "format_length",
    "format_when",
    "icon_name",
    "ordered",
    "selection_title",
    "title_text",
]
