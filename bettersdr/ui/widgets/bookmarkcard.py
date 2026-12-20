"""One saved frequency, as a card: on the Bookmarks page and pinned on Discover.

The same frame as a found signal's card (`signalcard.CARD_STYLE`), because a
station saved from a scan should look like the card it was saved from, and
the same bargain: **the whole card is the button**. Clicking anywhere on it
listens, with the mode and bandwidth it was saved with; its ▶ is dim at rest
and lit on the card under the pointer, the one with the keyboard's focus or
the one being edited.

On the Bookmarks page the card also carries a pin and a pencil. The pin is
the one mark a saved frequency can have (Amendment 28): pinned is on
Discover, where the app opens, which is what the favourite star used to
promise and stopped doing. The pencil opens the page's editor. Neither
listens - a click on either is a click on that button, not on the card.
There the ▶ stays a glyph when it lights, as the pin and pencil beside it
are: room for "▶ Listen" as well left a 465 px card 140 px for its words.

What a card says is `card_lines`, a plain function, so the two pages that
draw these cannot word one station two ways.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ...core.bookmarks import Bookmark
from ...dsp import demod
from ...scan import bandplan
from ..levels import Level
from ..theme import hover_text, set_role, set_state
from .elided import ElidedLabel
from .icons import glyph
from .signalcard import CARD_STYLE, SEP, action_label, fit_both_labels

PIN_TIP = "Pin to Discover, so it is there when BetterSDR opens."
UNPIN_TIP = "Pinned to Discover. Click to unpin it."
EDIT_TIP = "Rename it, move it to a group, add notes, or delete it."
LISTEN_TIP = "Tune here, the way it was saved, and go to the listening screen."


def mode_label(mode: str) -> str:
    """The friendly name, so a card does not read as a table of acronyms."""
    cls = demod.MODES.get(mode)
    return cls.label if cls is not None else mode.upper()


def card_lines(entry: Bookmark, level: Level = Level.SIMPLE) -> tuple[str, str]:
    """A saved frequency's two lines: what to call it, and what it is.

    The name where there is one, and the frequency under it; otherwise the
    frequency is the title and is not said twice. Then the band it sits in,
    unless that is the name already ("Aircraft" over "Aircraft"). From
    Standard, how it is heard - but only where that is not simply the band's
    own mode, which the band's name has already said: "Public Safety ·
    Two-way radio" is one fact twice, and the line is read in a narrow card.
    Simple has no mode control, so naming one there would be a word with
    nothing behind it. An HD Radio programme is part of where it is, as a
    car radio writes it - "94.9 MHz HD2" - at every level, because HD2 is a
    different station from the one on 94.9 without it.
    """
    frequency = entry.frequency_text
    band = bandplan.find(entry.frequency_hz)
    parts: list[str] = []
    if entry.name:
        parts.append(frequency)
    if band is not None and band.name != entry.name:
        parts.append(band.name)
    if level >= Level.STANDARD and (band is None or band.mode != entry.mode):
        parts.append(mode_label(entry.mode))
    title = entry.name or frequency
    return title, SEP.join(parts)


def card_icon(entry: Bookmark) -> str:
    """The band's own glyph, as a found signal's card would show it."""
    band = bandplan.find(entry.frequency_hz)
    return band.icon if band is not None and band.icon else "star"


class BookmarkCard(QFrame):
    """A saved frequency: clicked anywhere to listen, pinned, or edited.

    Rebuilt rather than updated when the entry changes. `Bookmark` is frozen
    and replaced on every edit, and nothing on this card ticks the way a
    monitor's numbers do, so a card holding the old entry is simply thrown
    away with it.
    """

    listenRequested = QtSignal(object)
    pinRequested = QtSignal(object, bool)
    editRequested = QtSignal(object)

    def __init__(
        self,
        entry: Bookmark,
        level: Level = Level.SIMPLE,
        editable: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("card")
        self.setStyleSheet(CARD_STYLE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._hovered = False
        self._focused = False
        self._selected = False
        self._pressed = False
        self._active: bool | None = None

        grid = QGridLayout(self)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(12)

        self.icon = QLabel(glyph(card_icon(entry)))
        self.icon.setObjectName("cardIcon")
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(self.icon, 0, 0, Qt.AlignmentFlag.AlignVCenter)

        title, line = card_lines(entry, level)
        column = QVBoxLayout()
        column.setSpacing(2)
        self.title = ElidedLabel(title)
        self.title.setObjectName("cardTitle")
        column.addWidget(self.title)
        self.kind = ElidedLabel(line)
        self.kind.setObjectName("cardKind")
        column.addWidget(self.kind)
        grid.addLayout(column, 0, 1)
        grid.setColumnStretch(1, 1)

        self.pin: QPushButton | None = None
        self.edit: QPushButton | None = None
        self._words = not editable
        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        if editable:
            self.pin = QPushButton(glyph("pin-filled" if entry.pinned else "pin"))
            self.pin.setObjectName("pin")
            set_role(self.pin, "subtle")
            self.pin.setCheckable(True)
            self.pin.setChecked(entry.pinned)
            self.pin.setToolTip(hover_text(UNPIN_TIP if entry.pinned else PIN_TIP))
            self.pin.setCursor(Qt.CursorShape.PointingHandCursor)
            self.pin.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.pin.clicked.connect(
                lambda on: self.pinRequested.emit(self.entry, bool(on))
            )
            buttons.addWidget(self.pin)
            self.edit = QPushButton(glyph("edit"))
            self.edit.setObjectName("edit")
            set_role(self.edit, "subtle")
            self.edit.setToolTip(hover_text(EDIT_TIP))
            self.edit.setCursor(Qt.CursorShape.PointingHandCursor)
            self.edit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.edit.clicked.connect(lambda: self.editRequested.emit(self.entry))
            buttons.addWidget(self.edit)

        self.act = QPushButton()
        self.act.setObjectName("act")
        self.act.setCursor(Qt.CursorShape.PointingHandCursor)
        self.act.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.act.setToolTip(hover_text(LISTEN_TIP))
        if self._words:
            fit_both_labels(self.act)
        self.act.clicked.connect(self.activate)
        buttons.addWidget(self.act)
        grid.addLayout(buttons, 0, 2, Qt.AlignmentFlag.AlignVCenter)
        self._refresh()

    # -- state -------------------------------------------------------------

    def set_selected(self, selected: bool) -> None:
        """Mark this as the card the editor is open on."""
        self._selected = bool(selected)
        set_state(self, "selected", "true" if self._selected else "false")
        self._refresh()

    @property
    def selected(self) -> bool:
        return self._selected

    @property
    def lit(self) -> bool:
        return bool(self._active)

    # -- picking -----------------------------------------------------------

    def activate(self) -> None:
        self.listenRequested.emit(self.entry)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        pressed, self._pressed = self._pressed, False
        if (
            pressed
            and event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            event.accept()
            self.activate()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self.activate()
            event.accept()
            return
        super().keyPressEvent(event)

    # -- lighting up -------------------------------------------------------

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self._refresh()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self._refresh()
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focused = True
        self._refresh()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._focused = False
        self._refresh()
        super().focusOutEvent(event)

    def _refresh(self) -> None:
        active = self._hovered or self._focused or self._selected
        if active == self._active:
            return
        self._active = active
        self.act.setText(action_label(False, active and self._words))
        set_role(self.act, "primary" if active else "subtle")


__all__ = [
    "BookmarkCard",
    "card_icon",
    "card_lines",
    "mode_label",
]
