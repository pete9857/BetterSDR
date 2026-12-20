"""One aircraft, as a row in the list of what is overhead.

The formatting is the point of this module, and it is deliberately separate
from the widget: a beginner reads "31,000 ft, climbing" and "451 kt heading
west" far faster than they read a bare number, and none of that arithmetic
needs a window to be tested.

Unlike a `SignalCard`, these are *updated* rather than rebuilt. An aircraft
reports twice a second and its altitude and position change continuously, so a
card that was thrown away and recreated on every snapshot would flicker, lose
the user's scroll position, and slam shut anything they were reading.
"""

from __future__ import annotations

import math
from html import escape
from urllib.parse import quote

from PySide6.QtCore import Qt, QUrl
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...decode.adsb import Aircraft
from ...decode.airlines import flight_name
from ...scan.classifier import Strength
from ..basemap import Basemap, City, load
from ..levels import Level
from ..theme import hover_text, qss
from .elided import ElidedLabel, PhraseLabel
from .icons import glyph
from .planemap import altitude_colour, distance_nm
from .signalcard import StrengthBars

CARD_STYLE = qss("""
QFrame#planeCard {
    background: @surface; border: 1px solid @line; border-radius: 10px;
}
QFrame#planeCard:hover { border-color: @border; }
/* The one the user picked out on the map. A dynamic property rather than a
   second object name, so the rest of the rules keep applying to it. */
QFrame#planeCard[picked="true"] { background: @accent-soft; border-color: @accent; }
QLabel#planeIcon {
    background: @field; color: @accent-text; border-radius: 10px;
    min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px;
    font-size: 20px; qproperty-alignment: AlignCenter;
}
QLabel#planeTitle { color: @text; font-size: 15px; font-weight: 600; }
QLabel#planeCallsign { color: @text-3; font-size: 12px; }
QLabel#planeDetail { color: @text-2; font-size: 12px; }
QLabel#planeWhere { color: @text-3; font-size: 12px; }
QLabel#planeGround {
    color: @text-2; background: @field; border: 1px solid @border;
    border-radius: 4px; padding: 0px 6px; font-size: 10px; font-weight: 700;
}
QPushButton#planeLookup {
    background: transparent; color: @text-2; padding: 3px 10px;
    font-size: 12px; font-weight: 600; min-height: 0px;
}
QPushButton#planeLookup:hover { color: @text; }
""")

# Where the Lookup button goes. FlightAware takes the ICAO address straight
# off the air and redirects to whatever it knows about that airframe, which
# is what makes it the right target: every aircraft on this screen has an
# address, and only some of them have said a callsign. It is free to read
# without an account, and the redirect endpoint is the one dump1090's own
# web interface has pointed at for years, so it is the least likely of the
# candidates to move. Flightradar24 was the alternative and wants a session
# and a good deal more JavaScript for the same answer.
#
# This does not break the rule that nothing is fetched while the app is
# running: the app fetches nothing, it hands a URL to the browser the user
# already has and the request is theirs, made deliberately, one aircraft at
# a time.
LOOKUP_BASE = "https://flightaware.com/live/modes"

# Statute miles to the nautical mile. A town is so many *miles* away in
# anybody's mouth; the nautical mile stays on the map's scale bar, which is
# measuring the sky.
MILES_PER_NM = 1.150779
# Closer than this to a town's centre, an aircraft is over it.
OVER_MILES = 1.0
# Further than this from every town, a town is no help in saying where.
PLACE_REACH_MILES = 60.0
# One separator for every line of a card, which used to mix three spaces
# with a dot.
SEPARATOR = "   ·   "
# The same, in a tooltip, where three spaces either side is wasted width.
TIP_SEPARATOR = " · "

# Eight points is as fine as a heading is worth putting in words. The number
# is there too, for anyone who wants it.
_COMPASS = ("north", "north-east", "east", "south-east",
            "south", "south-west", "west", "north-west")


def compass(track_deg: float) -> str:
    """The eight-point compass name for a track over the ground."""
    index = int((track_deg % 360.0) / 45.0 + 0.5) % 8
    return _COMPASS[index]


def altitude_text(
    altitude_ft: int | None,
    on_ground: bool = False,
    vertical_rate_fpm: int | None = None,
) -> str:
    """Height, and whether it is changing, in words.

    An aircraft that has not sent an altitude yet is not at zero feet, so it
    gets no altitude line at all - the same rule the classifier follows when
    it says "Unknown signal" rather than guessing.
    """
    if on_ground:
        return "On the ground"
    if altitude_ft is None:
        return ""
    text = f"{altitude_ft:,} ft"
    # 200 ft/min is inside the noise of a level cruise; calling that a climb
    # would have every aircraft on the screen permanently changing altitude.
    if vertical_rate_fpm is not None and abs(vertical_rate_fpm) >= 200:
        text += ", climbing" if vertical_rate_fpm > 0 else ", descending"
    return text


def speed_text(
    ground_speed_kt: float | None, track_deg: float | None = None
) -> str:
    """Speed over the ground and the direction it is going."""
    return SEPARATOR.join(speed_phrases(ground_speed_kt, track_deg))


def speed_phrases(
    ground_speed_kt: float | None, track_deg: float | None = None
) -> list[str]:
    """The same, as the two facts a card may put on separate lines."""
    parts = []
    if ground_speed_kt is not None:
        parts.append(f"{ground_speed_kt:,.0f} kt")
    if track_deg is not None:
        parts.append(f"heading {compass(track_deg)} ({track_deg:.0f}°)")
    return parts


def position_text(latitude: float | None, longitude: float | None) -> str:
    """Where it is, in the degrees-and-hemisphere form a map site takes."""
    if latitude is None or longitude is None:
        return ""
    ns = "N" if latitude >= 0 else "S"
    ew = "E" if longitude >= 0 else "W"
    return f"{abs(latitude):.4f}° {ns}, {abs(longitude):.4f}° {ew}"


def place_text(latitude: float | None, longitude: float | None, city: City | None) -> str:
    """Where an aircraft is, said against the nearest town.

    "Over Bellevue", "4 miles north of Kirkland": the map's own places, so
    the card and the picture agree. Empty where there is no position, no
    town, or none near enough to be a help.
    """
    if latitude is None or longitude is None or city is None:
        return ""
    miles = (
        distance_nm(city.latitude, city.longitude, latitude, longitude)
        * MILES_PER_NM
    )
    if miles > PLACE_REACH_MILES:
        return ""
    if miles < OVER_MILES:
        return f"Over {city.name}"
    # Which way from the town, on the same flat reckoning the map draws with.
    squeeze = math.cos(math.radians(city.latitude))
    bearing = math.degrees(
        math.atan2(
            (longitude - city.longitude) * squeeze, latitude - city.latitude
        )
    )
    count = round(miles)
    unit = "mile" if count == 1 else "miles"
    return f"{count} {unit} {compass(bearing % 360.0)} of {city.name}"


def where_line(aircraft: Aircraft, level: Level, basemap: Basemap | None) -> str:
    """The place in words, and from Standard the coordinates too."""
    return SEPARATOR.join(where_phrases(aircraft, level, basemap))


def where_phrases(
    aircraft: Aircraft, level: Level, basemap: Basemap | None
) -> list[str]:
    """`where_line` as its separate facts."""
    city = None
    if basemap is not None and aircraft.has_position:
        city = basemap.nearest_city(
            float(aircraft.latitude), float(aircraft.longitude)
        )
    parts = [place_text(aircraft.latitude, aircraft.longitude, city)]
    if level >= Level.STANDARD:
        parts.append(position_text(aircraft.latitude, aircraft.longitude))
    return [part for part in parts if part]


def title_text(aircraft: Aircraft) -> tuple[str, str]:
    """What a card is titled, and the callsign beside it if that differs.

    The airline's name where the callsign gives one, and the callsign beside
    it at every level, because the callsign is what the map writes by the
    aircraft and the two have to be matched up by eye.
    """
    name = flight_name(aircraft.callsign)
    if name is None:
        return aircraft.label, ""
    return name, aircraft.callsign.strip().upper()


def map_tip(aircraft: Aircraft, basemap: Basemap | None) -> str:
    """What the map says about the aircraft the pointer rests on.

    Its label already gives the callsign and the height, so this gives what
    the label has no room for: who is flying it, which way and how fast, and
    over where. Three short lines at most, the name in bold, and rich text
    held to its lines rather than wrapped, because a tooltip is a glance.
    """
    title, callsign = title_text(aircraft)
    head = f"<b>{escape(title)}</b>"
    if callsign:
        head += f"&nbsp;&nbsp;{escape(callsign)}"
    lines = [head]
    summary = summary_phrases(aircraft)
    if summary:
        lines.append(escape(TIP_SEPARATOR.join(summary)))
    place = where_phrases(aircraft, Level.SIMPLE, basemap)
    if place:
        lines.append(escape(place[0]))
    return f'<div style="white-space:pre">{"<br>".join(lines)}</div>'


def age_text(age_s: float) -> str:
    """How long ago it was last heard, rounded the way people say it."""
    if age_s < 2.0:
        return "just now"
    if age_s < 60.0:
        return f"{age_s:.0f} s ago"
    return f"{age_s / 60.0:.0f} min ago"


def strength_from_rssi(rssi_dbfs: float) -> Strength:
    """Four bars from the level a message arrived at.

    This is a level, not a signal-to-noise ratio, and the two are not
    interchangeable - which is why it does not go through `Strength.from_snr`.
    Every message on the screen has already passed its checkword, so even one
    bar is a real aircraft and not a maybe.

    The thresholds are spread across what a real sky actually produced: six
    aircraft heard indoors on 2026-08-28 arrived between -3 and -24 dBFS, so
    a scale topping out at -20 would have shown four bars for all of them and
    said nothing about which was overhead and which was leaving.
    """
    if rssi_dbfs >= -12.0:
        return Strength.STRONG
    if rssi_dbfs >= -20.0:
        return Strength.GOOD
    if rssi_dbfs >= -28.0:
        return Strength.FAIR
    return Strength.WEAK


def lookup_url(address: str, callsign: str | None = None) -> str:
    """Where to send the browser to read about this aircraft.

    The address is the query and the callsign is a hint: an airframe is
    identified by its ICAO address whatever flight it is operating, and the
    callsign narrows the answer to today's flight when the aircraft has said
    one. Every aircraft on the screen has an address, so the button is never
    offered against nothing.

    Pure, so that the one thing that can go quietly wrong here - a URL that
    is subtly malformed and lands on a search page instead of an aircraft -
    is checked without opening a browser.
    """
    code = quote(address.strip().upper(), safe="")
    ident = (callsign or "").strip().upper()
    if ident:
        return f"{LOOKUP_BASE}/{code}/ident/{quote(ident, safe='')}/redirect"
    return f"{LOOKUP_BASE}/{code}/redirect"


def summary_line(aircraft: Aircraft) -> str:
    """Altitude and speed on one line, with whichever half is known."""
    return SEPARATOR.join(summary_phrases(aircraft))


def summary_phrases(aircraft: Aircraft) -> list[str]:
    """`summary_line` as its separate facts."""
    parts = [
        altitude_text(
            aircraft.altitude_ft, aircraft.on_ground, aircraft.vertical_rate_fpm
        ),
        *speed_phrases(aircraft.ground_speed_kt, aircraft.track_deg),
    ]
    return [part for part in parts if part]


def heard_line(aircraft: Aircraft, level: Level) -> str:
    """The provenance line: how long ago, how much of it, and how loud.

    Everything past the first clause is for somebody who wants to know how
    much to trust the row, so it appears from Standard upwards. The ICAO
    address is the aircraft's permanent identity and the only thing on the
    card that will still be true tomorrow, so it comes first once it is
    shown at all.
    """
    return SEPARATOR.join(heard_phrases(aircraft, level))


def heard_phrases(aircraft: Aircraft, level: Level) -> list[str]:
    """`heard_line` as its separate facts."""
    parts = [f"Heard {age_text(aircraft.age_s)}"]
    if level >= Level.STANDARD:
        count = aircraft.messages
        parts.append(f"{count} message" if count == 1 else f"{count} messages")
    if level >= Level.EXPERT:
        parts.append(f"ICAO {aircraft.address}")
        parts.append(f"{aircraft.rssi_dbfs:.0f} dBFS")
    return parts


class AircraftCard(QFrame):
    """One aircraft: who it is, where it is, and how well it is being heard."""

    # Clicked anywhere that is not the Look up button. The map and the list
    # are two views of one selection, so picking a row highlights the symbol
    # for the same reason picking a symbol scrolls to the row.
    chosen = QtSignal(object)

    def __init__(
        self,
        aircraft: Aircraft,
        level: Level = Level.SIMPLE,
        parent: QWidget | None = None,
        basemap: Basemap | None = None,
    ) -> None:
        super().__init__(parent)
        self.icao = aircraft.icao
        self.level = level
        # The map's own places, so "over Bellevue" here is the Bellevue drawn
        # there. The loader is cached; this costs nothing per card.
        self.basemap = basemap if basemap is not None else load()
        self.setObjectName("planeCard")
        self.setStyleSheet(CARD_STYLE)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(12)

        self.icon = QLabel(glyph("plane"))
        self.icon.setObjectName("planeIcon")
        self.icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._icon_colour = ""
        outer.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)

        column = QVBoxLayout()
        column.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        # Ends in "..." rather than widening the card: the list is a column
        # beside the map on a wide window, and "Air Canada Express 8123" is
        # the longest title it has to hold.
        self.title = ElidedLabel()
        self.title.setObjectName("planeTitle")
        title_row.addWidget(self.title)
        self.callsign = QLabel()
        self.callsign.setObjectName("planeCallsign")
        title_row.addWidget(self.callsign)
        self.ground = QLabel("ON GROUND")
        self.ground.setObjectName("planeGround")
        title_row.addWidget(self.ground)
        title_row.addStretch(1)
        column.addLayout(title_row)

        # Wrapped between facts rather than cut: in a narrow column these
        # are the lines that say where it is and what it is doing, and half
        # of one is worse than two lines of it.
        self.summary = PhraseLabel(SEPARATOR)
        self.summary.setObjectName("planeDetail")
        column.addWidget(self.summary)
        self.position = PhraseLabel(SEPARATOR)
        self.position.setObjectName("planeDetail")
        column.addWidget(self.position)
        self.heard = PhraseLabel(SEPARATOR)
        self.heard.setObjectName("planeWhere")
        column.addWidget(self.heard)
        outer.addLayout(column, 1)

        side = QVBoxLayout()
        side.setSpacing(8)
        side.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.bars = StrengthBars(strength_from_rssi(aircraft.rssi_dbfs))
        side.addWidget(self.bars, 0, Qt.AlignmentFlag.AlignRight)
        self.lookup = QPushButton("Look up")
        self.lookup.setObjectName("planeLookup")
        self.lookup.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lookup.clicked.connect(self._lookup_clicked)
        side.addWidget(self.lookup)
        side.addStretch(1)
        outer.addLayout(side)

        self._latest = aircraft
        self._picked = False
        self.update_from(aircraft)

    def update_from(self, aircraft: Aircraft) -> None:
        """Repaint this card from a newer snapshot of the same aircraft."""
        if aircraft.icao != self.icao:
            return
        self._latest = aircraft
        # A station that has said its callsign names the row better than its
        # address can - "UAL245" against "A1B2C3" - but the callsign arrives
        # in its own message type, so a new aircraft is the address until one
        # does. Same reasoning as the RDS bookmark name. And an airline's
        # name better still, with the callsign kept beside it for the map.
        title, callsign = title_text(aircraft)
        self.title.setText(title)
        self.callsign.setText(callsign)
        self.callsign.setVisible(bool(callsign))
        self.ground.setVisible(aircraft.on_ground)
        # The icon in the colour the map draws this aircraft in, which is
        # what ties a card to its arrow at a glance.
        colour = altitude_colour(aircraft.altitude_ft, aircraft.on_ground).name()
        if colour != self._icon_colour:
            self._icon_colour = colour
            self.icon.setStyleSheet(f"color: {colour};")
        summary = summary_phrases(aircraft)
        self.summary.set_phrases(summary)
        self.summary.setVisible(bool(summary))
        position = where_phrases(aircraft, self.level, self.basemap)
        self.position.set_phrases(position)
        self.position.setVisible(bool(position))
        self.heard.set_phrases(heard_phrases(aircraft, self.level))
        self.bars.set_strength(strength_from_rssi(aircraft.rssi_dbfs))
        self.lookup.setToolTip(hover_text(
            f"Open {aircraft.label} on FlightAware in your web browser. "
            "This is the one thing in the app that uses the internet, and it "
            "only happens when you press it."
        ))

    # -- selection ---------------------------------------------------------

    def set_picked(self, picked: bool) -> None:
        """Highlight this row, or stop highlighting it."""
        if picked == self._picked:
            return
        self._picked = picked
        # Qt only re-reads a property selector when told to. Without this the
        # stylesheet is correct and the card never changes colour.
        self.setProperty("picked", "true" if picked else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    @property
    def picked(self) -> bool:
        return self._picked

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() == Qt.MouseButton.LeftButton:
            self.chosen.emit(self.icao)
        super().mousePressEvent(event)

    def _lookup_clicked(self) -> None:
        QDesktopServices.openUrl(
            QUrl(lookup_url(self._latest.address, self._latest.callsign))
        )

    def set_level(self, level: Level) -> None:
        # Re-rendered here rather than left to the next snapshot: reception
        # may well be stopped, and a control that appears to do nothing until
        # something else happens reads as a broken one.
        self.level = level
        self.update_from(self._latest)


__all__ = [
    "LOOKUP_BASE",
    "SEPARATOR",
    "TIP_SEPARATOR",
    "AircraftCard",
    "age_text",
    "altitude_text",
    "compass",
    "heard_line",
    "heard_phrases",
    "lookup_url",
    "map_tip",
    "place_text",
    "position_text",
    "speed_phrases",
    "speed_text",
    "strength_from_rssi",
    "summary_line",
    "summary_phrases",
    "title_text",
    "where_line",
    "where_phrases",
]
