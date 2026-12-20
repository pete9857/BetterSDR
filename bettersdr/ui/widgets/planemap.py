"""The aircraft screen's map: where the sky above you actually is.

Nothing under this is downloaded. A tiled map means a network request per
tile, an attribution obligation and a service that can go away, in an
application whose whole claim is that it works off a dongle and a laptop with
nothing else plugged in - so the land behind the aircraft is 300 KB of
public-domain vectors compiled into the package, and the rule that survives
is the one that mattered: nothing is fetched while the app is running. See
`ui/basemap/`.

The receiver still does not know where it *is* - nothing in ADS-B tells it,
and asking a beginner for their latitude before they can see anything would
be the configuration screen this app exists to avoid. So the map frames
itself around what it has heard. The land is what makes that frame legible:
it is the difference between six dots in a rectangle and six aircraft over a
city you recognise. Water and land are two shades of the same dark rather
than a picture, and the places are named down to the size of a suburb,
because "somewhere over Puget Sound" is a worse answer than "over Bothell"
to somebody who lives there.

Everything that decides *where a thing goes* is a plain function at the top of
this file, tested without a window - the same split as `colormaps.py` and the
waterfall's ring buffer. What is left in the widget is paint calls.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from time import monotonic

import numpy as np
from pyqtgraph.functions import arrayToQPath
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QPushButton, QToolTip, QWidget

from ...decode.adsb import Aircraft
from ..basemap import Basemap, load
from ..theme import C, hover_text

# One nautical mile in degrees of latitude. A minute of arc, by definition,
# which is why aviation uses it and why no conversion constant is needed in
# the north-south direction.
NM_PER_DEGREE = 60.0
# How much room to leave around the outermost aircraft, as a fraction of the
# window. Without it an aircraft on the edge is half a triangle and its label
# is off the screen entirely.
MARGIN = 0.12
# The tightest the map will zoom, in nautical miles across. One aircraft on
# its own has no extent at all, and a map scaled to that would put it in the
# middle of a graticule ten metres wide.
MIN_SPAN_NM = 6.0
# How many positions of trail to keep behind each aircraft. A position
# arrives every second or two, so this is a couple of minutes of flight -
# long enough to see a turn, short enough not to become the whole picture.
TRAIL_POINTS = 90
# Round numbers, for the scale bar and the graticule. 1-2-5 is what a ruler
# does and what an eye reads without doing arithmetic.
_STEPS = (1.0, 2.0, 5.0)
# How far apart drawn points of the coastline may be, in pixels. Below about
# a pixel there is nothing to see for the work; above two or three the coast
# starts to look like a polygon.
LAND_DETAIL_PX = 1.5
# Water is the ground the whole map is painted on and land is a step up from
# it. Still quieter than the aircraft, because anything competing with them
# for attention is a worse map - but a step that can be seen: one shade apart
# (#0a121a against #18222c) was reported on hardware as land that could not
# be told from water anywhere but along the coast (2026-12-18).
WATER_COLOUR = "#060b11"
LAND_COLOUR = "#1d2935"
COAST_COLOUR = "#536f88"
LAKE_EDGE_COLOUR = "#40596f"
BORDER_COLOUR = "#3a4958"
CITY_COLOUR = "#61768a"
CITY_LABEL_COLOUR = "#8a9db0"
# The dark outline that keeps an aircraft symbol legible against either.
SYMBOL_EDGE_COLOUR = "#080d13"
# The ring drawn round the aircraft the user has picked out, and the same
# blue the rest of the app uses for the thing it is currently talking about.
SELECTED_COLOUR = C.ACCENT
# How near a click has to land to count as being on an aircraft. The symbol
# is about 16 px across and a finger-sized target is bigger than the thing
# it is pointing at, so this is deliberately generous - but not so generous
# that two aircraft in formation become one target.
HIT_RADIUS_PX = 18.0

# What the pointer resting on open map says. One line: an aircraft says far
# more, and the rest of the map's story is in Learn.
MAP_HINT = "Scroll to zoom, drag to move the map"
# The graticule is drawn as a wash rather than a colour, so that one number
# reads the same over water and over land.
GRATICULE_COLOUR = QColor(255, 255, 255, 13)
GRATICULE_LABEL_COLOUR = "#55677a"
# At most this many places on screen at once, and at most this many of them
# named. A city name drawn over another city name is worse than no name.
CITY_LIMIT = 40
CITY_LABELS = 16
# Where a place stops being a dot and becomes a slightly bigger dot. The list
# runs from New York to a town of five thousand, and drawing them all the
# same size says they are all the same kind of thing.
BIG_CITY_POPULATION = 100_000
# Low and high ends of the altitude colour ramp. Ground to the top of the
# airway structure: everything a receiver on a rooftop actually sees.
LOW_FT = 0.0
HIGH_FT = 40_000.0
# The key to those colours, top left: how wide, and what it says where.
KEY_WIDTH_PX = 190.0
KEY_LABELS = (("Ground", 0.0), ("20,000", 0.5), ("40,000 ft", 1.0))
# The height of the row the longitude labels run along. Nothing else writes
# there: a town's name over a longitude is two labels and neither readable.
LABEL_STRIP_PX = 18.0
# What the map says before it has anywhere to put an aircraft.
NO_POSITIONS = (
    "No positions yet. An aircraft has to send two halves of a position "
    "before it can be placed, which takes a few seconds after it is first "
    "heard."
)


def nice_number(value: float) -> float:
    """The nearest round 1, 2 or 5 at or below `value`."""
    if value <= 0.0:
        return 1.0
    power = 10.0 ** math.floor(math.log10(value))
    for step in reversed(_STEPS):
        if step * power <= value:
            return step * power
    return power / 10.0


def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in nautical miles.

    Haversine rather than the flat approximation the projection uses: the
    projection only has to be right across one window, but a distance is a
    number somebody may check against something else.
    """
    radius = 60.0 * 180.0 / math.pi  # nautical miles per radian of arc
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)
    inner = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * radius * math.asin(min(1.0, math.sqrt(inner)))


@dataclass(frozen=True)
class Projection:
    """Latitude and longitude onto pixels, for one particular window.

    Equirectangular about the centre of the view: longitude is squeezed by
    the cosine of the centre latitude and everything else is linear. Over the
    tens of miles a dongle on a windowsill can hear, that is accurate to
    within the width of the aircraft symbol, and it keeps the arithmetic
    invertible - a click on the map is a place, not a search.
    """

    centre_lat: float
    centre_lon: float
    # Pixels per degree of latitude. Longitude gets the same number scaled by
    # the cosine, which is what stops the map being stretched east-west.
    scale: float
    width: float
    height: float

    @property
    def squeeze(self) -> float:
        return max(math.cos(math.radians(self.centre_lat)), 1e-6)

    def to_pixel(self, lat: float, lon: float) -> tuple[float, float]:
        x = self.width / 2.0 + (lon - self.centre_lon) * self.squeeze * self.scale
        # Screen y grows downwards and latitude grows northwards.
        y = self.height / 2.0 - (lat - self.centre_lat) * self.scale
        return x, y

    def to_pixels(
        self, lats: np.ndarray, lons: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """The same arithmetic for whole arrays at once.

        The coastline is thousands of points and Python cannot afford to
        visit them one at a time five times a second - measured at 11.6 ms a
        frame doing exactly that, against 0.6 ms here.
        """
        x = self.width / 2.0 + (lons - self.centre_lon) * self.squeeze * self.scale
        y = self.height / 2.0 - (lats - self.centre_lat) * self.scale
        return x, y

    def to_position(self, x: float, y: float) -> tuple[float, float]:
        lat = self.centre_lat + (self.height / 2.0 - y) / self.scale
        lon = self.centre_lon + (x - self.width / 2.0) / (self.squeeze * self.scale)
        return lat, lon

    @property
    def span_nm(self) -> float:
        """How wide the window is, in nautical miles."""
        return self.width / self.scale * NM_PER_DEGREE


def fit(
    points: Sequence[tuple[float, float]],
    width: float,
    height: float,
    margin: float = MARGIN,
    min_span_nm: float = MIN_SPAN_NM,
) -> Projection | None:
    """A projection that puts every point on the window with room to spare.

    `None` when there is nothing to frame, which is the map's empty state and
    not an error: an aircraft is heard several times before it has sent the
    two halves of a position.
    """
    if not points or width <= 0.0 or height <= 0.0:
        return None
    lats = [lat for lat, _ in points]
    lons = [lon for _, lon in points]
    centre_lat = (min(lats) + max(lats)) / 2.0
    centre_lon = (min(lons) + max(lons)) / 2.0
    squeeze = max(math.cos(math.radians(centre_lat)), 1e-6)

    usable_w = max(width * (1.0 - 2.0 * margin), 1.0)
    usable_h = max(height * (1.0 - 2.0 * margin), 1.0)
    # The smallest scale that still fits both axes, then capped so a single
    # aircraft - or two flying in formation - does not zoom to absurdity.
    span_lat = max(max(lats) - min(lats), 1e-9)
    span_lon = max((max(lons) - min(lons)) * squeeze, 1e-9)
    scale = min(usable_h / span_lat, usable_w / span_lon)
    largest = width / (min_span_nm / NM_PER_DEGREE)
    return Projection(centre_lat, centre_lon, min(scale, largest), width, height)


# -- where the map looks ----------------------------------------------------
#
# The map used to be fitted to the aircraft afresh on every refresh, five
# times a second, so every new position nudged the zoom and the centre and
# the whole picture breathed. Reported on hardware as jarring (2026-12-18).
# The frame is a standing decision now: it moves when an aircraft reaches
# its edge, draws in only once everything has stayed well inside it for a
# while, and glides when it does either. A person can also take it over,
# with the wheel and a drag, and hand it back.

# The least the map shows across when it chooses for itself, so one
# aircraft is seen over a stretch of land somebody can recognise. 16 nautical
# miles is a city and its suburbs: Seattle with Bellevue and Bainbridge.
MIN_FRAME_NM = 16.0
# Room left round the aircraft when a frame is chosen, as a share of their
# spread on each side. It is what lets them fly on for a minute or two before
# the frame has to move again.
HEADROOM = 0.25
# An aircraft this close to the edge of what is shown, as a share of it,
# moves the frame. A little inside the edge, so its label still fits.
EDGE_SHARE = 0.06
# The frame draws in when the one it would choose is under this share of the
# one it has...
SHRINK_SHARE = 0.5
# ...and has been for this long. At the edge of range aircraft come and go
# in seconds, and a map that zoomed in each time one went would breathe again.
SHRINK_AFTER_S = 30.0
# How long a move takes on screen. Long enough to follow, short enough that
# nobody waits for it.
GLIDE_S = 0.6
# One notch of the wheel.
WHEEL_ZOOM = 1.25
# How far a person can zoom, across the narrower side of the map.
MIN_ZOOM_NM = 2.0
MAX_ZOOM_NM = 900.0
# How far the pointer moves before a press is a drag rather than a click.
DRAG_PX = 4.0


@dataclass(frozen=True)
class Frame:
    """A stretch of the world the map has to show, as latitude and longitude.

    In degrees rather than in pixels, so it means the same thing after the
    window is resized: the map widens it to the window's shape (`fitted`) and
    never shows less of it.
    """

    south: float
    west: float
    north: float
    east: float

    @property
    def centre(self) -> tuple[float, float]:
        return (self.south + self.north) / 2.0, (self.west + self.east) / 2.0

    @property
    def squeeze(self) -> float:
        return max(math.cos(math.radians(self.centre[0])), 1e-6)

    @property
    def tall(self) -> float:
        """Degrees of latitude from bottom to top."""
        return self.north - self.south

    @property
    def wide(self) -> float:
        """Side to side, in degrees of latitude - the same units as `tall`."""
        return (self.east - self.west) * self.squeeze

    @property
    def span_nm(self) -> float:
        """The narrower side, in nautical miles."""
        return min(self.tall, self.wide) * NM_PER_DEGREE

    def fitted(self, width: float, height: float) -> Frame:
        """The same frame widened to the window's shape: what is on screen."""
        if width <= 0.0 or height <= 0.0:
            return self
        aspect = width / height
        tall, wide = max(self.tall, 1e-9), max(self.wide, 1e-9)
        if wide / tall < aspect:
            wide = tall * aspect
        else:
            tall = wide / aspect
        lat, lon = self.centre
        half_lon = wide / self.squeeze / 2.0
        return Frame(lat - tall / 2.0, lon - half_lon, lat + tall / 2.0, lon + half_lon)

    def inset(self, share: float) -> Frame:
        """Smaller by `share` of its size on every side."""
        dlat = self.tall * share
        dlon = (self.east - self.west) * share
        return Frame(
            self.south + dlat, self.west + dlon, self.north - dlat, self.east - dlon
        )

    def contains(self, lat: float, lon: float) -> bool:
        return self.south <= lat <= self.north and self.west <= lon <= self.east

    def toward(self, other: Frame, share: float) -> Frame:
        """Part of the way to `other`: 0 is this frame and 1 is that one."""
        return Frame(
            self.south + (other.south - self.south) * share,
            self.west + (other.west - self.west) * share,
            self.north + (other.north - self.north) * share,
            self.east + (other.east - self.east) * share,
        )

    def zoomed(self, factor: float, lat: float, lon: float) -> Frame:
        """Larger by `factor` (smaller under 1), keeping `lat, lon` in place.

        Keeping the point under the pointer where it is, which is how every
        map zooms: whatever was being looked at stays under the pointer.
        """
        return Frame(
            lat + (self.south - lat) * factor,
            lon + (self.west - lon) * factor,
            lat + (self.north - lat) * factor,
            lon + (self.east - lon) * factor,
        )

    def moved(self, dlat: float, dlon: float) -> Frame:
        return Frame(
            self.south + dlat, self.west + dlon, self.north + dlat, self.east + dlon
        )

    def projection(self, width: float, height: float) -> Projection:
        """Where every point of this frame lands on a window of that size."""
        shown = self.fitted(width, height)
        lat, lon = shown.centre
        return Projection(lat, lon, height / max(shown.tall, 1e-12), width, height)


def frame_around(
    points: Sequence[tuple[float, float]],
    min_span_nm: float = MIN_FRAME_NM,
    headroom: float = HEADROOM,
) -> Frame | None:
    """The frame the map would choose for these aircraft, or `None`."""
    if not points:
        return None
    lats = [lat for lat, _ in points]
    lons = [lon for _, lon in points]
    lat = (min(lats) + max(lats)) / 2.0
    lon = (min(lons) + max(lons)) / 2.0
    squeeze = max(math.cos(math.radians(lat)), 1e-6)
    least = min_span_nm / NM_PER_DEGREE
    tall = max((max(lats) - min(lats)) * (1.0 + 2.0 * headroom), least)
    wide = max((max(lons) - min(lons)) * squeeze * (1.0 + 2.0 * headroom), least)
    half_lon = wide / squeeze / 2.0
    return Frame(lat - tall / 2.0, lon - half_lon, lat + tall / 2.0, lon + half_lon)


def clamp_zoom(frame: Frame) -> Frame:
    """The same frame, held between the closest and the widest a person may go."""
    span = frame.span_nm
    if span < MIN_ZOOM_NM:
        lat, lon = frame.centre
        return frame.zoomed(MIN_ZOOM_NM / max(span, 1e-9), lat, lon)
    if span > MAX_ZOOM_NM:
        lat, lon = frame.centre
        return frame.zoomed(MAX_ZOOM_NM / span, lat, lon)
    return frame


def glide(share: float) -> float:
    """Eased progress through a move: quick to start, gentle to land."""
    share = min(1.0, max(0.0, share))
    return 1.0 - (1.0 - share) ** 3


class AutoFrame:
    """Where the map looks, and when it is allowed to move.

    Pure logic against a clock it is handed, like `scan/monitor.py`, because
    both of its failures are about time and look fine in a single picture: a
    frame that moves on every refresh, and one that never comes back in once
    an aircraft has gone.

    `following` is whether the map is choosing for itself. Once somebody has
    zoomed or dragged it, it is theirs (`hold`) until they hand it back
    (`follow`), and no aircraft moves it.
    """

    def __init__(
        self,
        min_span_nm: float = MIN_FRAME_NM,
        shrink_after_s: float = SHRINK_AFTER_S,
    ) -> None:
        self.min_span_nm = min_span_nm
        self.shrink_after_s = shrink_after_s
        self.frame: Frame | None = None
        self.following = True
        self._tight_since: float | None = None

    def update(
        self,
        points: Sequence[tuple[float, float]],
        width: float,
        height: float,
        now: float,
    ) -> bool:
        """Look at where the aircraft are now. True when the frame moved."""
        if not self.following or not points or width <= 0.0 or height <= 0.0:
            self._tight_since = None
            return False
        wanted = frame_around(points, self.min_span_nm)
        if self.frame is None:
            self.frame = wanted
            return True
        shown = self.frame.fitted(width, height)
        inner = shown.inset(EDGE_SHARE)
        if not all(inner.contains(lat, lon) for lat, lon in points):
            self.frame = wanted
            self._tight_since = None
            return True
        # Both widened to the same window, so one side is the comparison.
        if wanted.fitted(width, height).tall < shown.tall * SHRINK_SHARE:
            if self._tight_since is None:
                self._tight_since = now
            elif now - self._tight_since >= self.shrink_after_s:
                self.frame = wanted
                self._tight_since = None
                return True
        else:
            self._tight_since = None
        return False

    def hold(self, frame: Frame) -> None:
        """Somebody has moved the map. It stays where they put it."""
        self.frame = frame
        self.following = False
        self._tight_since = None

    def follow(self, points: Sequence[tuple[float, float]]) -> bool:
        """Hand the map back. True when that moved it."""
        self.following = True
        self._tight_since = None
        wanted = frame_around(points, self.min_span_nm)
        if wanted is None or wanted == self.frame:
            return False
        self.frame = wanted
        return True

    def reset(self) -> None:
        self.frame = None
        self.following = True
        self._tight_since = None


def altitude_colour(altitude_ft: float | None, on_ground: bool = False) -> QColor:
    """Low and warm to high and cool, with the ground its own colour.

    Colour carries altitude because it is the one field that reads better as
    a picture than as a number: a stack of aircraft on the approach is
    obvious as a gradient and invisible as a column of digits.
    """
    if on_ground:
        return QColor(C.TEXT_2)
    if altitude_ft is None:
        return QColor(C.TEXT_3)
    fraction = min(1.0, max(0.0, (altitude_ft - LOW_FT) / (HIGH_FT - LOW_FT)))
    # Amber through green to the same blue the rest of the app uses for
    # things it is confident about.
    hue = 40.0 + fraction * 160.0
    return QColor.fromHsvF(hue / 360.0, 0.62, 1.0)


def scale_bar(projection: Projection) -> tuple[float, float]:
    """A round distance to draw, and how many pixels long it is."""
    quarter = projection.span_nm / 4.0
    distance = nice_number(quarter)
    pixels = distance / NM_PER_DEGREE * projection.scale
    return distance, pixels


def graticule_step(projection: Projection, lines: int = 4) -> float:
    """Spacing in degrees for the latitude and longitude lines."""
    span_deg = projection.height / projection.scale
    return max(nice_number(span_deg / lines), 0.001)


def update_trails(
    trails: dict[int, list[tuple[float, float]]],
    aircraft: Sequence[Aircraft],
    limit: int = TRAIL_POINTS,
) -> dict[int, list[tuple[float, float]]]:
    """Extend each aircraft's trail, and forget the ones that have gone.

    Pure enough to test without a window, which is the point: a trail that
    grew on every frame rather than on every move, or one that outlived the
    aircraft it belonged to, would look perfectly normal on screen for the
    first minute and wrong after ten.
    """
    seen = set()
    for plane in aircraft:
        if not plane.has_position:
            continue
        seen.add(plane.icao)
        trail = trails.setdefault(plane.icao, [])
        point = (float(plane.latitude), float(plane.longitude))
        # Only when it has actually moved: an aircraft reports its position
        # twice a second and a trail of identical points is a list that
        # grows for ever and draws nothing.
        if not trail or trail[-1] != point:
            trail.append(point)
            del trail[:-limit]
    for icao in [key for key in trails if key not in seen]:
        del trails[icao]
    return trails


def nearest_aircraft(
    projection: Projection,
    aircraft: Sequence[Aircraft],
    x: float,
    y: float,
    radius: float = HIT_RADIUS_PX,
) -> int | None:
    """Which aircraft a click at `x, y` landed on, or `None` for empty map.

    Pure, and tested without a window, because the two things it can get
    wrong both look ordinary on screen: picking the aircraft *underneath* the
    one the user aimed at, and picking one that is nowhere near the pointer
    because nothing else was closer. The radius is what stops the second -
    a click on open water is a click on nothing, not on whichever aircraft
    happens to be least far away.
    """
    best: int | None = None
    nearest = radius * radius
    for plane in aircraft:
        if not plane.has_position:
            continue
        px, py = projection.to_pixel(float(plane.latitude), float(plane.longitude))
        distance = (px - x) ** 2 + (py - y) ** 2
        # `<=` so that where two symbols overlap exactly the later one wins,
        # which is the one drawn on top and therefore the one aimed at.
        if distance <= nearest:
            nearest = distance
            best = plane.icao
    return best


def _plane_tip(plane: Aircraft) -> str:
    """What the pointer resting on an aircraft says, before anybody has said
    otherwise: its label. The aircraft page gives the map a fuller one."""
    detail = _plane_detail(plane)
    return f"{plane.label}\n{detail}" if detail else plane.label


def _plane_detail(plane: Aircraft) -> str:
    """The second line of an aircraft's label on the map."""
    if plane.on_ground:
        return "on the ground"
    if plane.altitude_ft is not None:
        return f"{plane.altitude_ft:,} ft"
    return ""


def city_dot(population: int) -> float:
    """How wide to draw a place, in pixels.

    Two sizes rather than a scale: the list now runs from New York to a town
    of five thousand, and a continuous ramp over that range is either
    invisible at one end or a blob at the other. Two says only "this one is
    a city and that one is a suburb", which is all the eye needs to pick a
    landmark out of the dots.
    """
    return 4.0 if population >= BIG_CITY_POPULATION else 2.5


def format_degrees(value: float, axis: str) -> str:
    """A graticule label: `47.50 N`, not `47.500000`."""
    positive = "N" if axis == "lat" else "E"
    negative = "S" if axis == "lat" else "W"
    hand = positive if value >= 0 else negative
    return f"{abs(value):.2f}°{hand}"


def _joined(
    lines: Sequence[np.ndarray], shore: Sequence[np.ndarray | None] | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
    """Every line's longitudes and latitudes, and two ways of joining them.

    The first `connect` array traces each line whole, which is what a fill
    needs. The second traces only the steps the basemap marked as real
    shoreline, which is what the stroke needs: a ring cut out of a continent
    by the build's clipping box is part coast and part straight line along
    the box, and drawing the second would put a shoreline through Manitoba.
    `None` where the layer has no such marks and every step is real.
    """
    points = np.concatenate(lines)
    ends = np.cumsum([len(line) for line in lines]) - 1
    connect = np.ones(len(points), dtype=np.uint8)
    # A zero says "do not join this point to the next one", so the last point
    # of every line ends it. Without this the map is one continuous stroke
    # from Puget Sound to the Florida Keys.
    connect[ends] = 0
    edges = None
    if shore is not None and all(flags is not None for flags in shore):
        edges = np.concatenate(shore).astype(np.uint8)
        edges[ends] = 0
    return points[:, 0], points[:, 1], connect, edges


def polyline_path(projection: Projection, lines: Sequence[np.ndarray]) -> QPainterPath:
    """One painter path holding every line, projected into pixels.

    `lines` are (n, 2) arrays of longitude and latitude. `arrayToQPath`
    builds the path in C++ straight from the arrays: visiting a coastline
    point at a time in Python measured 11.6 ms a frame against 0.6 ms here.
    """
    lons, lats, connect, _ = _joined(lines)
    x, y = projection.to_pixels(lats, lons)
    return arrayToQPath(x, y, connect=connect)


# How coarse a version of each layer to draw, as the distance between points
# in degrees. Four levels cover every frame this map reaches, from a single
# aircraft six miles across to a whole coastline.
DETAIL_LEVELS = (0.0, 0.002, 0.008, 0.03)
# How far the window is rounded outwards before it is used as a cache key.
# The frame moves a little whenever an aircraft does, but which lines are on
# screen almost never changes, so rounding turns a per-frame search of every
# coastline into a dictionary lookup. Rounding *outwards* is what keeps it
# correct: the answer covers more than the window, never less.
WINDOW_BUCKET_DEG = 0.05
# Enough for a screen's worth of layers at a few zoom levels. Beyond that
# something is wrong and holding more of it will not help.
_CACHE_LIMIT = 48
_LAND_CACHE: dict[
    tuple, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]
] = {}


def detail_level(step_deg: float) -> int:
    """The coarsest stored detail that is still finer than `step_deg`."""
    level = 0
    for index, step in enumerate(DETAIL_LEVELS):
        if step <= step_deg:
            level = index
    return level


def land_arrays(
    basemap: Basemap, name: str, window: tuple[float, float, float, float], level: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None] | None:
    """The visible part of a layer, flattened once and kept.

    Returns longitudes, latitudes, the connect flags that trace every line
    whole, and the ones that trace only real shoreline. Held rather than
    recomputed because the expensive half is the search and the
    concatenation, neither of which the frame moving actually changes: with
    this the land costs the projection and nothing else.
    """
    west, south, east, north = window
    key = (
        name,
        level,
        math.floor(west / WINDOW_BUCKET_DEG),
        math.floor(south / WINDOW_BUCKET_DEG),
        math.ceil(east / WINDOW_BUCKET_DEG),
        math.ceil(north / WINDOW_BUCKET_DEG),
    )
    found = _LAND_CACHE.get(key)
    if found is not None:
        return found
    layer = basemap.layer(name)
    if layer is None:
        return None
    rounded = (
        key[2] * WINDOW_BUCKET_DEG,
        key[3] * WINDOW_BUCKET_DEG,
        key[4] * WINDOW_BUCKET_DEG,
        key[5] * WINDOW_BUCKET_DEG,
    )
    if layer.closed:
        rings = layer.visible_rings(*rounded, step_deg=DETAIL_LEVELS[level])
        lines = [ring for ring, _ in rings]
        shore: list[np.ndarray | None] | None = [flags for _, flags in rings]
    else:
        lines = layer.visible(*rounded, step_deg=DETAIL_LEVELS[level])
        shore = None
    if not lines:
        return None
    if len(_LAND_CACHE) >= _CACHE_LIMIT:
        _LAND_CACHE.clear()
    _LAND_CACHE[key] = _joined(lines, shore)
    return _LAND_CACHE[key]


class PlaneMap(QWidget):
    """A plan view of the aircraft that have reported where they are."""

    # The ICAO address of the aircraft the user picked out, or `None` where
    # they clicked empty sky. Emitted rather than acted on, the same shape as
    # every other crossing in `ui/`: the map does not know a list exists, and
    # the list does not know it is being scrolled by a map.
    selectionChanged = QtSignal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(220)
        self.setAutoFillBackground(False)
        # So the pointer can change over an aircraft. A symbol that responds
        # to a click has to look as though it will, or nobody clicks it.
        self.setMouseTracking(True)
        self._aircraft: tuple[Aircraft, ...] = ()
        self._selected: int | None = None
        # Where each aircraft has been, oldest first, keyed by ICAO address.
        # Held here rather than in the decoder because it is a display
        # memory: what the map has drawn, not what the receiver knows.
        self._trails: dict[int, list[tuple[float, float]]] = {}
        self._projection: Projection | None = None
        # Where the map means to look, and where it is looking on the way
        # there: the two differ only while it glides.
        self._auto = AutoFrame()
        self._shown: Frame | None = None
        self._glide_from: Frame | None = None
        self._glide_started = 0.0
        self._glide_timer = QTimer(self)
        self._glide_timer.setInterval(16)
        self._glide_timer.timeout.connect(self._glide_step)
        # A press is a click until the pointer moves; then it is a drag.
        self._press_at: QPointF | None = None
        self._press_frame: Frame | None = None
        self._dragging = False
        self._empty_text = NO_POSITIONS
        self._describe: Callable[[Aircraft], str] = _plane_tip
        # Loaded once and shared: the loader is cached, and a missing data
        # file gives an empty basemap rather than an error, so the map is
        # drawn either way.
        self.basemap: Basemap = load()

        # Shown only once somebody has moved the map themselves, because
        # until then it is already doing what this button asks.
        self.follow_button = QPushButton("Show all aircraft", self)
        self.follow_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.follow_button.setToolTip(hover_text(
            "Go back to fitting the map round every aircraft heard, and "
            "following them as they fly."
        ))
        self.follow_button.clicked.connect(self.follow)
        self.follow_button.setVisible(False)

    # -- data --------------------------------------------------------------

    def show_aircraft(self, aircraft: Sequence[Aircraft]) -> None:
        """Take a new sky. Cheap enough to call at the screen's refresh rate."""
        self._aircraft = tuple(aircraft)
        update_trails(self._trails, self._aircraft)
        # An aircraft that has flown out of range takes the selection with
        # it, and says so, rather than leaving a highlight pointing at a row
        # that is about to be removed from underneath it.
        if self._selected is not None and not any(
            plane.icao == self._selected for plane in self._aircraft
        ):
            self._selected = None
            self.selectionChanged.emit(None)
        if self._auto.update(
            self._points(), float(self.width()), float(self.height()), monotonic()
        ):
            self._glide_to(self._auto.frame)
        self.update()

    def clear(self) -> None:
        self._aircraft = ()
        self._trails.clear()
        self._projection = None
        self._auto.reset()
        self._shown = None
        self._glide_timer.stop()
        self.follow_button.setVisible(False)
        if self._selected is not None:
            self._selected = None
            self.selectionChanged.emit(None)
        self.update()

    def set_empty_text(self, text: str) -> None:
        """What the map says while it has nothing to draw."""
        if text != self._empty_text:
            self._empty_text = text
            self.update()

    def _points(self) -> list[tuple[float, float]]:
        return [
            (float(plane.latitude), float(plane.longitude))
            for plane in self._aircraft
            if plane.has_position
        ]

    # -- where it looks ----------------------------------------------------

    @property
    def following(self) -> bool:
        """Whether the map is choosing where to look, rather than the user."""
        return self._auto.following

    @property
    def frame(self) -> Frame | None:
        """Where the map is looking now, mid-glide included."""
        return self._shown

    def follow(self) -> None:
        """Hand the map back to the aircraft, after a zoom or a drag."""
        if self._auto.follow(self._points()):
            self._glide_to(self._auto.frame)
        self.follow_button.setVisible(False)

    def _hold(self, frame: Frame) -> None:
        """Somebody moved the map: show this, at once, and keep it."""
        frame = clamp_zoom(frame)
        self._auto.hold(frame)
        self._glide_timer.stop()
        self._shown = frame
        self._place_follow_button()
        self.follow_button.setVisible(True)
        self.update()

    def _glide_to(self, frame: Frame | None) -> None:
        if frame is None:
            return
        if self._shown is None or not self.isVisible():
            # Nothing to glide from, or nobody to watch it: arrive.
            self._shown = frame
            self._glide_timer.stop()
            return
        self._glide_from = self._shown
        self._glide_started = monotonic()
        self._glide_timer.start()

    def _glide_step(self) -> None:
        target = self._auto.frame
        if target is None or self._glide_from is None:
            self._glide_timer.stop()
            return
        share = (monotonic() - self._glide_started) / GLIDE_S
        if share >= 1.0:
            self._shown = target
            self._glide_timer.stop()
        else:
            self._shown = self._glide_from.toward(target, glide(share))
        self.update()

    # -- selection ---------------------------------------------------------

    @property
    def selected(self) -> int | None:
        """The ICAO address that is highlighted, or `None`."""
        return self._selected

    def set_selected(self, icao: int | None) -> None:
        """Highlight one aircraft, without saying so.

        Silent by design: this is how the *list* tells the map what has been
        picked, and a map that echoed it straight back would be the two panes
        selecting each other for ever.
        """
        if icao == self._selected:
            return
        self._selected = icao
        self.update()

    def _hit(self, x: float, y: float) -> int | None:
        if self._projection is None:
            return None
        return nearest_aircraft(self._projection, self._aircraft, x, y)

    # -- what the pointer is resting on -------------------------------------

    def set_describer(self, describe: Callable[[Aircraft], str]) -> None:
        """How to describe an aircraft the pointer rests on.

        Handed in rather than written here, because what a person wants to
        know about an aircraft - its airline, the nearest town - is the card's
        business, and the card's module already draws on this one.
        """
        self._describe = describe

    def tip_at(self, x: float, y: float) -> tuple[str, QRect | None]:
        """What to say with the pointer resting at `x, y`, and the area it
        stays true over.

        The aircraft under it, described; over open map, how to move the map,
        in one line; nothing before there is a map, or in the middle of a
        drag. The area is a small square round the aircraft or the pointer,
        so the tip goes as soon as the pointer moves on.
        """
        if self._shown is None or self._projection is None or self._dragging:
            return "", None
        reach = int(HIT_RADIUS_PX)
        icao = self._hit(x, y)
        for plane in self._aircraft:
            if plane.icao == icao and plane.has_position:
                px, py = self._projection.to_pixel(
                    float(plane.latitude), float(plane.longitude)
                )
                area = QRect(int(px) - reach, int(py) - reach, 2 * reach, 2 * reach)
                return self._describe(plane), area
        area = QRect(int(x) - reach, int(y) - reach, 2 * reach, 2 * reach)
        return MAP_HINT, area

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            text, area = self.tip_at(float(event.pos().x()), float(event.pos().y()))
            if text:
                QToolTip.showText(event.globalPos(), hover_text(text), self, area)
            else:
                # Taken, not ignored: an ignored tip goes to the page behind.
                QToolTip.hideText()
            return True
        return super().event(event)

    # -- input -------------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self._press_at = event.position()
        self._press_frame = (
            None
            if self._shown is None
            else self._shown.fitted(float(self.width()), float(self.height()))
        )
        self._dragging = False
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt's name
        position = event.position()
        if self._press_at is not None and self._press_frame is not None:
            dx = position.x() - self._press_at.x()
            dy = position.y() - self._press_at.y()
            if self._dragging or math.hypot(dx, dy) > DRAG_PX:
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                scale = self.height() / max(self._press_frame.tall, 1e-12)
                # Dragged the way the hand moves: the land follows the pointer.
                self._hold(
                    self._press_frame.moved(
                        dy / scale, -dx / (scale * self._press_frame.squeeze)
                    )
                )
                return
        over = self._hit(position.x(), position.y()) is not None
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if over
            else Qt.CursorShape.ArrowCursor
        )
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() != Qt.MouseButton.LeftButton or self._press_at is None:
            super().mouseReleaseEvent(event)
            return
        clicked = not self._dragging
        at = self._press_at
        self._press_at = None
        self._press_frame = None
        self._dragging = False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if clicked:
            icao = self._hit(at.x(), at.y())
            # A click on empty sky clears the selection. Somewhere to put a
            # highlight down matters as much as somewhere to pick one up.
            if icao != self._selected:
                self._selected = icao
                self.update()
                self.selectionChanged.emit(icao)
        event.accept()

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if self._projection is None or self._shown is None:
            super().wheelEvent(event)
            return
        notches = event.angleDelta().y() / 120.0
        if notches == 0.0:
            event.ignore()
            return
        position = event.position()
        lat, lon = self._projection.to_position(position.x(), position.y())
        shown = self._shown.fitted(float(self.width()), float(self.height()))
        self._hold(shown.zoomed(WHEEL_ZOOM ** -notches, lat, lon))
        event.accept()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self._place_follow_button()

    def _place_follow_button(self) -> None:
        # Under the scale bar, at the right: the corner nothing else wants.
        hint = self.follow_button.sizeHint()
        self.follow_button.setGeometry(
            self.width() - hint.width() - 12, 40, hint.width(), hint.height()
        )

    @property
    def plotted(self) -> int:
        """How many of the aircraft heard have said where they are."""
        return sum(1 for plane in self._aircraft if plane.has_position)

    # -- painting ----------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(WATER_COLOUR))

        if self._shown is None:
            self._projection = None
            self._paint_empty(painter)
            painter.end()
            return
        projection = self._shown.projection(float(self.width()), float(self.height()))
        self._projection = projection

        self._paint_land(painter, projection)
        key = self._key_rect()
        # Where nothing else may write: the key, the scale bar and its
        # button, and the row of longitude labels along the bottom.
        reserved = [
            key,
            QRectF(projection.width - 260.0, 0.0, 260.0, 34.0),
            QRectF(0.0, projection.height - LABEL_STRIP_PX, projection.width, 99.0),
        ]
        if self.follow_button.isVisible():
            reserved.append(QRectF(self.follow_button.geometry()).adjusted(-4, -4, 4, 4))
        self._paint_graticule(painter, projection, reserved)
        # The aircraft and their labels are drawn last, over everything, so a
        # town's name under one is two labels on top of each other: the town
        # gives way.
        metrics = QFontMetricsF(self._label_font())
        planes: list[QRectF] = []
        for plane in self._aircraft:
            if plane.has_position:
                x, y = projection.to_pixel(float(plane.latitude), float(plane.longitude))
                planes.append(QRectF(x - 9.0, y - 9.0, 18.0, 18.0))
                planes.append(self._label_box(projection, plane, metrics))
        self._paint_cities(painter, projection, [*reserved, *planes])
        # Under the aircraft rather than over them: one flying through the
        # corner is still one somebody wants to see.
        self._paint_key(painter, key)
        for plane in self._aircraft:
            if plane.has_position:
                self._paint_trail(painter, projection, plane)
        for plane in self._aircraft:
            if plane.has_position:
                self._paint_plane(painter, projection, plane)
        self._paint_scale(painter, projection)
        painter.end()

    def _paint_empty(self, painter: QPainter) -> None:
        painter.setPen(QPen(QColor(C.TEXT_3)))
        font = QFont(self.font())
        font.setPointSizeF(max(9.0, font.pointSizeF()))
        painter.setFont(font)
        painter.drawText(
            self.rect().adjusted(24, 24, -24, -24),
            int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
            self._empty_text,
        )

    def _key_rect(self) -> QRectF:
        return QRectF(10.0, 10.0, KEY_WIDTH_PX, 40.0)

    def _paint_key(self, painter: QPainter, rect: QRectF) -> None:
        """What the colours mean, in the top left corner.

        The aircraft are coloured by height, and a colour that has to be
        guessed at is a colour that says nothing.
        """
        backing = QColor(WATER_COLOUR)
        backing.setAlpha(200)
        painter.setPen(QPen(QColor(BORDER_COLOUR), 1.0))
        painter.setBrush(backing)
        painter.drawRoundedRect(rect, 6.0, 6.0)

        font = QFont(self.font())
        font.setPointSizeF(8.0)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        left = rect.left() + 10.0
        right = rect.right() - 10.0
        bar = QRectF(left, rect.top() + 9.0, right - left, 6.0)
        gradient = QLinearGradient(bar.topLeft(), bar.topRight())
        for stop in range(0, 11):
            share = stop / 10.0
            height_ft = LOW_FT + share * (HIGH_FT - LOW_FT)
            gradient.setColorAt(share, altitude_colour(height_ft))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(bar, 3.0, 3.0)

        painter.setPen(QPen(QColor(C.TEXT_2)))
        baseline = bar.bottom() + 4.0 + metrics.ascent()
        for text, share in KEY_LABELS:
            width = metrics.horizontalAdvance(text)
            x = left + share * (right - left) - width * share
            painter.drawText(QPointF(x, baseline), text)

    def _window(self, projection: Projection) -> tuple[float, float, float, float]:
        """West, south, east, north of what is on screen."""
        north, west = projection.to_position(0.0, 0.0)
        south, east = projection.to_position(projection.width, projection.height)
        return west, south, east, north

    def _paint_land(self, painter: QPainter, projection: Projection) -> None:
        if self.basemap.empty:
            return
        # A pixel and a half, in degrees. Thinning by distance rather than by
        # a zoom level means one number covers every scale, and the whole
        # coastline of the United States costs a few thousand points at the
        # widest view instead of forty-five thousand.
        step_deg = LAND_DETAIL_PX / max(projection.scale, 1e-9)
        level = detail_level(step_deg)
        window = self._window(projection)
        # Land, then the lakes painted back out of it in the water colour, so
        # the Great Lakes are water rather than holes; then the shoreline
        # along the edge of each, then the state borders on top of both.
        # `more_lakes` is Natural Earth's supplement for North America - Lake
        # Washington and its like, which the world layer leaves out - and a
        # layer of its own, because two copies of one lake in a single
        # odd-even fill would cancel and leave it land.
        for name, fill, stroke, width in (
            ("land", LAND_COLOUR, COAST_COLOUR, 1.1),
            ("lakes", WATER_COLOUR, LAKE_EDGE_COLOUR, 0.9),
            ("more_lakes", WATER_COLOUR, LAKE_EDGE_COLOUR, 0.9),
            ("states", None, BORDER_COLOUR, 1.0),
        ):
            arrays = land_arrays(self.basemap, name, window, level)
            if arrays is None:
                continue
            lons, lats, connect, shore = arrays
            x, y = projection.to_pixels(lats, lons)
            if fill is not None:
                whole = arrayToQPath(x, y, connect=connect)
                # Odd-even, so a ring inside another ring is a hole: an
                # island in a lake is land again, and the arithmetic says so
                # without anybody having to sort rings by containment.
                whole.setFillRule(Qt.FillRule.OddEvenFill)
                # Without antialiasing, because the land arrives as a grid of
                # tiles and two antialiased fills that abut leave a hairline
                # of what is behind them showing along every join. A hard
                # edge has no seam, and the shoreline stroke below is drawn
                # antialiased directly over it wherever it is visible at all.
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                painter.fillPath(whole, QColor(fill))
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(stroke), width))
            painter.drawPath(
                arrayToQPath(x, y, connect=connect if shore is None else shore)
            )

    def _paint_cities(
        self,
        painter: QPainter,
        projection: Projection,
        reserved: Sequence[QRectF] = (),
    ) -> None:
        cities = self.basemap.visible_cities(
            *self._window(projection), limit=CITY_LIMIT
        )
        if not cities:
            return
        font = QFont(self.font())
        font.setPointSizeF(8.0)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        # Largest first, so where two names collide the one that survives is
        # the one more likely to mean something to somebody. The key, the
        # scale and the longitude row are already taken.
        drawn: list[QRectF] = list(reserved)
        named = 0
        for city in cities:
            x, y = projection.to_pixel(city.latitude, city.longitude)
            size = city_dot(city.population)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(CITY_COLOUR))
            painter.drawRect(QRectF(x - size / 2.0, y - size / 2.0, size, size))
            if named >= CITY_LABELS:
                continue
            width = metrics.horizontalAdvance(city.name)
            box = QRectF(x + 5.0, y - 8.0, width, 11.0)
            # Not cut off by an edge either: "Du" is not a town, and nor is
            # the bottom half of "Everett".
            cut = box.right() > projection.width - 2.0 or box.top() < 2.0
            if cut or any(box.intersects(other) for other in drawn):
                continue
            drawn.append(box)
            named += 1
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(CITY_LABEL_COLOUR)))
            painter.drawText(QPointF(x + 5.0, y + 3.0), city.name)

    def _paint_graticule(
        self,
        painter: QPainter,
        projection: Projection,
        reserved: Sequence[QRectF] = (),
    ) -> None:
        step = graticule_step(projection)
        label_pen = QPen(QColor(GRATICULE_LABEL_COLOUR))
        line_pen = QPen(GRATICULE_COLOUR, 1)
        font = QFont(self.font())
        font.setPointSizeF(8.0)
        painter.setFont(font)
        metrics = QFontMetricsF(font)

        top_lat, left_lon = projection.to_position(0.0, 0.0)
        bottom_lat, _ = projection.to_position(0.0, projection.height)
        _, right_lon = projection.to_position(projection.width, 0.0)

        line = math.ceil(bottom_lat / step) * step
        while line <= top_lat:
            _, y = projection.to_pixel(line, projection.centre_lon)
            painter.setPen(line_pen)
            painter.drawLine(QPointF(0.0, y), QPointF(projection.width, y))
            # Not where it would sit on the longitude row, nor under the key:
            # 47.60 N written across 122.56 W is neither.
            text = format_degrees(line, "lat")
            box = QRectF(6.0, y - 15.0, metrics.horizontalAdvance(text), 12.0)
            if not any(box.intersects(other) for other in reserved):
                painter.setPen(label_pen)
                painter.drawText(QPointF(6.0, y - 4.0), text)
            line += step

        line = math.ceil(left_lon / step) * step
        # Longitude lines are closer together in pixels than latitude ones by
        # the cosine, so a spacing that reads comfortably down the side can
        # be a solid row of overlapping text along the bottom. The lines all
        # get drawn; only the labels are thinned.
        labelled_to = -1e9
        while line <= right_lon:
            x, _ = projection.to_pixel(projection.centre_lat, line)
            painter.setPen(line_pen)
            painter.drawLine(QPointF(x, 0.0), QPointF(x, projection.height))
            text = format_degrees(line, "lon")
            width = metrics.horizontalAdvance(text) + 12.0
            # The last one on the right is dropped rather than drawn off the
            # edge: half a longitude is not a smaller label, it is a wrong
            # one, and the line itself still says where the meridian is.
            fits = x + 4.0 + width - 12.0 <= projection.width
            if x >= labelled_to + width and fits:
                painter.setPen(label_pen)
                painter.drawText(QPointF(x + 4.0, projection.height - 6.0), text)
                labelled_to = x
            line += step

    def _paint_trail(
        self, painter: QPainter, projection: Projection, plane: Aircraft
    ) -> None:
        trail = self._trails.get(plane.icao, [])
        if len(trail) < 2:
            return
        faded = QColor(altitude_colour(plane.altitude_ft, plane.on_ground))
        faded.setAlpha(90)
        painter.setPen(QPen(faded, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Trails are stored latitude first and the basemap longitude first,
        # because each follows the source it came from. Flipped here, once.
        track = np.asarray(trail, dtype=np.float64)[:, ::-1]
        painter.drawPath(polyline_path(projection, [track]))

    def _paint_plane(
        self, painter: QPainter, projection: Projection, plane: Aircraft
    ) -> None:
        x, y = projection.to_pixel(float(plane.latitude), float(plane.longitude))
        colour = altitude_colour(plane.altitude_ft, plane.on_ground)
        picked = plane.icao == self._selected

        if picked:
            # A ring rather than a different symbol colour: colour already
            # means altitude here, and a highlight that overrode it would
            # take a field away to add one.
            halo = QColor(SELECTED_COLOUR)
            halo.setAlpha(38)
            painter.setBrush(halo)
            painter.setPen(QPen(QColor(SELECTED_COLOUR), 1.6))
            painter.drawEllipse(QPointF(x, y), 13.0, 13.0)

        painter.save()
        painter.translate(x, y)
        # An aircraft that has not said which way it is going is drawn as a
        # dot rather than as an arrow pointing north, which would be a
        # heading the receiver never heard.
        if plane.track_deg is None:
            painter.setBrush(colour)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRectF(-3.5, -3.5, 7.0, 7.0))
        else:
            painter.rotate(float(plane.track_deg))
            arrow = QPolygonF(
                [
                    QPointF(0.0, -8.0),
                    QPointF(5.5, 7.0),
                    QPointF(0.0, 4.0),
                    QPointF(-5.5, 7.0),
                ]
            )
            painter.setBrush(colour)
            painter.setPen(QPen(QColor(SYMBOL_EDGE_COLOUR), 1))
            painter.drawPolygon(arrow)
        painter.restore()

        font = self._label_font()
        painter.setFont(font)
        detail = _plane_detail(plane)
        left = self._label_box(projection, plane, QFontMetricsF(font)).left()
        painter.setPen(
            QPen(QColor(SELECTED_COLOUR) if picked else QColor(C.TEXT))
        )
        painter.drawText(QPointF(left, y + 1.0), plane.label)
        if detail:
            painter.setPen(QPen(QColor(C.TEXT_2)))
            painter.drawText(QPointF(left, y + 12.0), detail)

    def _label_font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        return font

    def _label_box(
        self, projection: Projection, plane: Aircraft, metrics: QFontMetricsF
    ) -> QRectF:
        """Where an aircraft's two lines of label go.

        An aircraft near the right-hand edge gets its label on the other
        side of it. The room the frame leaves is for the symbol, not for
        however long a callsign happens to be.
        """
        x, y = projection.to_pixel(float(plane.latitude), float(plane.longitude))
        widest = max(
            metrics.horizontalAdvance(plane.label),
            metrics.horizontalAdvance(_plane_detail(plane)),
        )
        left = x + 9.0
        if left + widest > projection.width - 4.0:
            left = x - 9.0 - widest
        return QRectF(left, y - 10.0, widest, 26.0)

    def _paint_scale(self, painter: QPainter, projection: Projection) -> None:
        distance, pixels = scale_bar(projection)
        if pixels < 8.0:
            return
        # Top right: the latitude labels run down the left and the longitude
        # labels along the bottom, and this is the corner nothing else wants.
        y = 26.0
        left = projection.width - pixels - 16.0
        painter.setPen(QPen(QColor(C.TEXT_2), 1.5))
        painter.drawLine(QPointF(left, y), QPointF(left + pixels, y))
        painter.drawLine(QPointF(left, y - 4.0), QPointF(left, y + 4.0))
        painter.drawLine(
            QPointF(left + pixels, y - 4.0), QPointF(left + pixels, y + 4.0)
        )
        font = QFont(self.font())
        font.setPointSizeF(8.0)
        painter.setFont(font)
        miles = (
            "1 nautical mile" if distance == 1.0 else f"{distance:g} nautical miles"
        )
        width = QFontMetricsF(font).horizontalAdvance(miles)
        painter.drawText(QPointF(left + pixels - width, y - 8.0), miles)


__all__ = [
    "HIT_RADIUS_PX",
    "MAP_HINT",
    "MIN_FRAME_NM",
    "MIN_SPAN_NM",
    "TRAIL_POINTS",
    "NM_PER_DEGREE",
    "AutoFrame",
    "Frame",
    "PlaneMap",
    "Projection",
    "altitude_colour",
    "clamp_zoom",
    "frame_around",
    "glide",
    "city_dot",
    "distance_nm",
    "fit",
    "format_degrees",
    "graticule_step",
    "detail_level",
    "land_arrays",
    "nearest_aircraft",
    "nice_number",
    "polyline_path",
    "scale_bar",
    "update_trails",
]
