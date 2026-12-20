"""The aircraft screen: what is in the sky above you, as a list.

This is the second screen in the app that reports what a signal *says* rather
than what it looks like, and the first that is a place the radio goes rather
than a decoder hung off the audio path. Every airliner overhead broadcasts its
identity, altitude, position and speed twice a second on 1090 MHz, in the
clear, to nobody in particular - so the screen is a list that fills itself in,
with no tuning, no mode and no bandwidth to get wrong.

Like the other views this owns no threads and never touches the device. It
asks the engine to start receiving, then polls a mailbox on a timer. The
engine takes the radio to 1090 MHz for the duration and puts it back
afterwards, exactly as a scan does, because there is nothing to listen to
there: Mode S is a 1 Mbit/s data burst and audio would only hiss.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.engine import Engine
from ..decode.adsb import AdsbState, Aircraft
from .levels import Level
from .theme import C, set_role
from .widgets.aircraftcard import AircraftCard, map_tip
from .widgets.elided import ElidedLabel
from .widgets.help import HelpLabel, label_for
from .widgets.planemap import NO_POSITIONS, PlaneMap

REFRESH_HZ = 5

# How much of the screen the list gets when an aircraft is picked out on the
# map and the list is under it. A splitter opens at the size hints of its
# panes, and a list of cards hints at almost nothing until there are cards in
# it - so the pane that the click is *about* was a 60 px strip showing the
# top of one row. A third is enough for two aircraft and the beginning of a
# third, which is the answer to "what does this one say" without taking the
# map away from under the dot that was just clicked.
#
# A third of the *screen*, not of the splitter: the heading and the button
# above it are a fifth of the window, so a third of what is left is a quarter
# of what somebody is looking at, and this is a promise about what they see.
LIST_SHARE = 1.0 / 3.0
# ...but never so much of the splitter that the map stops being a map. The
# click that asked for this landed on it.
MAX_LIST_SHARE = 0.6
# What the screen opens at, map over list, before anybody has dragged the
# handle. The map is the better of the two on arrival - it is the one that
# says whether the aerial is working at all - but not by so much that the
# list should be a strip.
OPENING_SHARES = (0.6, 0.4)
# From this width the list is a column beside the map rather than a pane
# under it (the user's choice, 2026-12-18). Under it, a wide window made the
# map a strip and stretched every card across 2,400 px with its button at the
# far end; beside it, the map is nearly square and a card is read in one look.
SIDE_BY_SIDE_PX = 1100
# The column's width beside the map: a share of the page, held between what
# a card needs and what it can use.
LIST_COLUMN_SHARE = 0.3
LIST_COLUMN_PX = (380, 480)
# The explanation before the first listen is at most this wide, as Discover's.
INTRO_MAX_PX = 760

VIEW_STYLE = """
QWidget#aircraft { background: transparent; }
QWidget#planeList { background: transparent; }
"""

WAITING = (
    "Nothing heard yet. Aircraft are heard best with the aerial by a window "
    "or outdoors, with a view of the sky - indoors, in the middle of a "
    "building, there may be nothing to hear at all."
)
LISTENING = "Listening on 1090 MHz. Nothing heard yet."
STOPPED = "Press Listen for aircraft to hear them again."


def list_column_px(page_width: int) -> int:
    """How wide the list is beside the map on a page this wide."""
    low, high = LIST_COLUMN_PX
    return int(min(high, max(low, page_width * LIST_COLUMN_SHARE)))


class AircraftView(QWidget):
    """Receive 1090 MHz and list the aircraft that are talking."""

    # A Learn article asked for from the explanation's link.
    helpRequested = QtSignal(str)

    def __init__(
        self,
        engine: Engine,
        level: Level = Level.SIMPLE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.level = level
        self._cards: dict[int, AircraftCard] = {}
        self._order: tuple[int, ...] = ()
        # The aircraft the user has picked out, on the map or in the list.
        # One selection shared by both panes: two would drift apart within
        # seconds and neither would be wrong on its own.
        self._selected: int | None = None
        # Which way the split was last laid out, so a resize only restates
        # the panes' sizes when it changes that, and a handle somebody
        # dragged stays where they left it.
        self._side_by_side: bool | None = None

        self._build()
        self.set_level(level)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(int(1000 / REFRESH_HZ))

    # -- construction ------------------------------------------------------

    def _build(self) -> None:
        self.setObjectName("aircraft")
        self.setStyleSheet(VIEW_STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(10)

        # A title and one line. The paragraph the page used to open with is
        # its empty state now (`_intro`), read once rather than over the map.
        header = QVBoxLayout()
        header.setSpacing(2)
        heading = QLabel("Aircraft overhead")
        set_role(heading, "title")
        header.addWidget(heading)
        subheading = QLabel(
            "Who is flying over you, where and how high, as the aircraft "
            "themselves report it."
        )
        set_role(subheading, "subtitle")
        subheading.setWordWrap(True)
        header.addWidget(subheading)
        outer.addLayout(header)

        row = QHBoxLayout()
        row.setSpacing(14)
        self.receive_button = QPushButton("Listen for aircraft")
        set_role(self.receive_button, "primary")
        self.receive_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.receive_button.clicked.connect(self._receive_clicked)
        row.addWidget(self.receive_button)
        # Beside the button rather than under it: it is what the button is
        # doing. Cut short with "..." rather than widening the page.
        self.status = ElidedLabel("")
        self.status.setObjectName("status")
        row.addWidget(self.status, 1)
        outer.addLayout(row)

        self.map = PlaneMap()
        # The pointer resting on an aircraft names it, with the facts its
        # label has no room for; on open map it says how to move the map.
        # Once this was one paragraph for the whole map, wherever it rested.
        self.map.set_describer(
            lambda plane: map_tip(plane, self.map.basemap)
        )
        self.map.selectionChanged.connect(self._map_selected)

        self.list_area = QScrollArea()
        self.list_area.setWidgetResizable(True)
        self.list_area.setFrameShape(QFrame.Shape.NoFrame)
        self.list_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.list_area.viewport().setAutoFillBackground(True)
        palette = self.list_area.viewport().palette()
        palette.setColor(self.list_area.viewport().backgroundRole(), QColor(C.BG))
        self.list_area.viewport().setPalette(palette)
        holder = QWidget()
        holder.setObjectName("planeList")
        self.list_layout = QVBoxLayout(holder)
        self.list_layout.setContentsMargins(0, 0, 8, 0)
        self.list_layout.setSpacing(8)
        self.empty = QLabel(WAITING)
        self.empty.setObjectName("empty")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.list_layout.addWidget(self.empty)
        self.list_layout.addStretch(1)
        self.list_area.setWidget(holder)

        # A splitter rather than a fixed share: the map is the better view
        # when several aircraft are moving and the list is the better one
        # when a single distant aircraft is being coaxed in, and which of
        # those is happening is not something this screen can know.
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(self.map)
        self.split.addWidget(self.list_area)
        self.split.setChildrenCollapsible(True)

        # The explanation until the first listen; the map and the list after.
        self.body = QStackedWidget()
        intro_page = QWidget()
        intro_row = QHBoxLayout(intro_page)
        intro_row.setContentsMargins(0, 8, 0, 0)
        # Centred between two stretches rather than by an alignment flag, for
        # the reason Discover found: a box that aligns an item measures its
        # wrapped text at the whole row's width.
        intro_row.addStretch(1)
        self.intro = self._intro()
        intro_row.addWidget(self.intro, 0, Qt.AlignmentFlag.AlignTop)
        intro_row.addStretch(1)
        intro_page.installEventFilter(self)
        self.body.addWidget(intro_page)
        self.body.addWidget(self.split)
        outer.addWidget(self.body, 1)

    def _intro(self) -> QFrame:
        """What the page is for, shown where the map will be.

        What the heading used to say on every visit, said once before the
        first listen: what the aircraft send, that the radio leaves the
        station while this page listens, and where the aerial wants to be.
        """
        panel = QFrame()
        set_role(panel, "panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(24, 20, 24, 22)
        layout.setSpacing(10)
        title = QLabel("See the aircraft flying over you")
        set_role(title, "heading")
        layout.addWidget(title)
        for text in (
            "Airliners and most other aircraft broadcast who they are, where "
            "they are and how high they are, twice a second, on 1090 MHz. "
            "Press Listen for aircraft and each one appears on the map and in "
            "the list as it is heard, coloured by its height.",
            "While this page listens, the radio is tuned to 1090 MHz, so the "
            "station you were playing goes quiet. It comes back when you "
            "press Stop or leave the page.",
            "Aircraft are heard best with the aerial by a window or outdoors, "
            "with a view of the sky. Indoors, in the middle of a building, "
            "there may be nothing to hear at all.",
        ):
            body = QLabel(text)
            set_role(body, "body")
            body.setWordWrap(True)
            layout.addWidget(body)
        link = label_for("More about how aircraft are heard", topic="adsb")
        if isinstance(link, HelpLabel):
            link.helpRequested.connect(self.helpRequested.emit)
        layout.addWidget(link, 0, Qt.AlignmentFlag.AlignLeft)
        return panel

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Resize and watched is self.body.widget(0):
            # A fixed width, never only a maximum: wrapping text in a centred
            # box with just a maximum never settles its height (Amendment 27).
            room = event.size().width()
            self.intro.setFixedWidth(max(240, min(INTRO_MAX_PX, room)))
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """Map beside list on a wide page, map over list on a narrow one."""
        wide = self.width() >= SIDE_BY_SIDE_PX
        if wide == self._side_by_side:
            return
        self._side_by_side = wide
        if wide:
            self.split.setOrientation(Qt.Orientation.Horizontal)
            self.split.setStretchFactor(0, 1)
            self.split.setStretchFactor(1, 0)
            margins = self.layout().contentsMargins()
            room = max(self.width() - margins.left() - margins.right(), 1)
            column = list_column_px(self.width())
            self.split.setSizes([room - column, column])
        else:
            self.split.setOrientation(Qt.Orientation.Vertical)
            self.split.setStretchFactor(0, 3)
            self.split.setStretchFactor(1, 2)
            # Stretch factors decide how *extra* room is shared out; the
            # opening sizes come from the panes' own hints, and an empty list
            # hints at nothing. Stated outright, or the screen opens with the
            # list as a strip and stays that way until somebody finds the
            # handle.
            self.split.setSizes([int(share * 1000) for share in OPENING_SHARES])

    @property
    def side_by_side(self) -> bool:
        """Whether the list is beside the map rather than under it."""
        return bool(self._side_by_side)

    # -- level -------------------------------------------------------------

    def set_level(self, level: Level) -> None:
        self.level = level
        for card in self._cards.values():
            card.set_level(level)

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        self._timer.start()
        self._show_state(self.engine.receiving_adsb)

    def stop(self) -> None:
        """Leaving the screen gives the radio back.

        Not merely a paused display: the tuner is 1090 MHz away from anything
        anybody wanted to hear, and a user who walked back to the listening
        screen to find it silent would have no way of knowing why. Reception
        is what this screen *is*, so it ends with it.
        """
        self._timer.stop()
        if self.engine.receiving_adsb:
            self.engine.stop_adsb()

    # -- receiving ---------------------------------------------------------

    def _receive_clicked(self) -> None:
        if self.engine.receiving_adsb:
            self.engine.stop_adsb()
            return
        self._clear()
        self.engine.start_adsb()
        if self.engine.receiving_adsb:
            self.status.setText("Tuning to 1090 MHz...")
        else:
            # Refused: another page has the radio. Said, rather than a button
            # that was pressed and did nothing.
            self.status.setText(
                "The radio is busy on another page. Stop it there, then try "
                "again."
            )
        self._show_state(self.engine.receiving_adsb)

    def _tick(self) -> None:
        # Driven by what the engine is actually doing rather than by what the
        # button press assumed it would do: reception can refuse to start -
        # a scan is running, the window is too narrow - and the screen has to
        # agree with the radio either way.
        receiving = self.engine.receiving_adsb
        self.receive_button.setText(
            "Stop" if receiving else "Listen for aircraft"
        )
        state = self.engine.adsb_update()
        if state is not None:
            self._show(state.aircraft)
            self.map.show_aircraft(state.aircraft)
            self.status.setText(self._summary(state, receiving))
        self._show_state(receiving)

    def _show_state(self, receiving: bool) -> None:
        """The explanation, or the map and list, and what each says empty.

        The explanation until there is something to show: before the first
        listen, and after one that heard nothing. Once anything has been
        heard it stays on screen after Stop, like a finished scan's list.
        """
        heard = bool(self._cards)
        self.body.setCurrentIndex(1 if receiving or heard else 0)
        if heard and self.map.plotted == 0:
            self.map.set_empty_text(NO_POSITIONS)
        else:
            self.map.set_empty_text(LISTENING if receiving else STOPPED)
        # One message, on the map, until there is a list to read; the list
        # pane's own says only what the map cannot: where the aerial goes.
        self.empty.setText(WAITING)
        self.empty.setVisible(receiving and not heard)

    def _summary(self, state: AdsbState, receiving: bool) -> str:
        """One line of what the receiver is doing, in the user's terms.

        The message rate is worth showing even at Simple: it is the difference
        between "the aerial is in the wrong place" and "the sky is quiet right
        now", and it moves within a second or two of an aerial being moved,
        which makes it the one number that helps somebody get this working.
        """
        if not receiving and not state.aircraft:
            return ""
        count = len(state.aircraft)
        where = "Listening on 1090 MHz" if receiving else "Stopped"
        planes = "1 aircraft" if count == 1 else f"{count} aircraft"
        parts = [where, planes, f"{state.rate_per_minute:.0f} messages a minute"]
        # Which of them are on the map, because the difference is a question
        # the screen will otherwise be asked. An aircraft is heard several
        # times before it has sent both halves of a position, and one that
        # never sends a position at all is a normal thing to hear.
        placed = self.map.plotted
        if placed < count:
            parts.append(f"{placed} on the map")
        if self.level >= Level.EXPERT and state.bad:
            # Bursts that looked like a message and failed their checkword.
            # A high count next to a low message rate is noise being tried
            # rather than aircraft being missed, which is worth telling
            # somebody who knows what to do about it.
            parts.append(f"{state.bad} unreadable")
        return "   ·   ".join(parts)

    # -- selection ---------------------------------------------------------

    def _map_selected(self, icao: object) -> None:
        """A symbol on the map was clicked, or the map was clicked past one."""
        self._apply_selection(icao if icao is None else int(icao), reveal=True)

    def _card_chosen(self, icao: object) -> None:
        """A row was clicked. The other half of the same selection.

        Clicking a row does not scroll it - it is already under the pointer -
        but it does light up the symbol, which is the answer to "which of
        these dots is the one I am reading about".
        """
        self._apply_selection(int(icao), reveal=False)

    def _apply_selection(self, icao: int | None, reveal: bool) -> None:
        self._selected = icao
        for address, card in self._cards.items():
            card.set_picked(address == icao)
        self.map.set_selected(icao)
        if reveal and icao is not None:
            self._reveal(icao)

    def _reveal(self, icao: int) -> None:
        """Bring the selected card into view, giving the list room to show it.

        Not only when the list has been dragged shut: scrolling a pane too
        short to hold a card is the same failure as not scrolling at all, and
        a click on the map is a request to read what that aircraft says. So
        the list is given `LIST_SHARE` of the screen whenever it has less,
        and left alone whenever it has more - somebody who dragged it larger
        does not want it snapped back to a third.
        """
        card = self._cards.get(icao)
        if card is None:
            return
        sizes = self.split.sizes()
        total = sum(sizes)
        if self.side_by_side:
            # Beside the map the list is always in view, unless somebody
            # dragged it shut - in which case the click asks for it back.
            if len(sizes) == 2 and sizes[1] == 0 and total > 0:
                column = list_column_px(self.width())
                self.split.setSizes([total - column, column])
        elif len(sizes) == 2 and total > 0:
            wanted = min(
                int(round(self.height() * LIST_SHARE)),
                int(round(total * MAX_LIST_SHARE)),
            )
            if sizes[1] < wanted:
                self.split.setSizes([total - wanted, wanted])
        # After the event loop has laid the list out: a card created on this
        # same tick has no position yet, and scrolling to it would scroll to
        # wherever the layout last had something.
        QTimer.singleShot(0, lambda: self._scroll_to(icao))

    def _scroll_to(self, icao: int) -> None:
        # Looked up again rather than captured: a deferred call holding a
        # widget the next snapshot has already deleted is an aircraft going
        # out of range taking the app with it.
        card = self._cards.get(icao)
        if card is not None:
            self.list_area.ensureWidgetVisible(card, 0, 40)

    # -- the list ----------------------------------------------------------

    def _show(self, aircraft: tuple[Aircraft, ...]) -> None:
        """Update the list in place, adding and removing only what changed.

        Cards are updated rather than rebuilt: an aircraft reports twice a
        second, and throwing the widget away each time would flicker and fight
        the scrollbar. Only when the *set* of aircraft changes does anything
        move in the layout.
        """
        seen = {plane.icao for plane in aircraft}
        for icao in [key for key in self._cards if key not in seen]:
            card = self._cards.pop(icao)
            self.list_layout.removeWidget(card)
            card.setParent(None)
            card.deleteLater()

        for plane in aircraft:
            card = self._cards.get(plane.icao)
            if card is None:
                card = AircraftCard(plane, level=self.level, basemap=self.map.basemap)
                card.chosen.connect(self._card_chosen)
                card.set_picked(plane.icao == self._selected)
                self._cards[plane.icao] = card
                self.list_layout.insertWidget(self.list_layout.count() - 1, card)
            else:
                card.update_from(plane)

        # The engine hands them back most recently heard first. Following that
        # order exactly would have rows swapping places several times a second
        # as messages arrive, so the list is only reordered when the set of
        # aircraft has actually changed - a new one appears at the position it
        # was reported at, and the rest stay where the eye left them.
        order = tuple(plane.icao for plane in aircraft)
        if set(order) != set(self._order):
            # The placeholder is put back at the top first, so the layout is
            # left in one known arrangement rather than one that depends on
            # how many times the set has changed.
            self.list_layout.insertWidget(0, self.empty)
            for position, icao in enumerate(order):
                self.list_layout.insertWidget(position + 1, self._cards[icao])
        self._order = order

    def _clear(self) -> None:
        for card in self._cards.values():
            self.list_layout.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        self._cards.clear()
        self._order = ()
        self._selected = None
        self.map.clear()


__all__ = ["AircraftView"]
