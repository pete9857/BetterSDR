"""The Aircraft page as redesigned (Amendment 27, step 4).

Three things the user asked for and two they reported. Asked for: the list
beside the map on a wide window, an airline's name instead of its code, and
a town instead of coordinates. Reported on hardware: land that could not be
told from water, and a map that zoomed in and out on every refresh.

The last is the one this file is mostly about, because it is a fault of
time and looks fine in any single picture. `AutoFrame` is pure logic against
a clock it is handed, so the tests below drive it through minutes of flight
in a few microseconds.
"""

from __future__ import annotations

import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bettersdr.decode.adsb import AdsbState, Aircraft
from bettersdr.decode.airlines import flight_name
from bettersdr.ui import theme
from bettersdr.ui.aircraft_view import (
    LIST_COLUMN_PX,
    SIDE_BY_SIDE_PX,
    AircraftView,
    list_column_px,
)
from bettersdr.ui.basemap import City, load
from bettersdr.ui.levels import Level
from bettersdr.ui.widgets import planemap
from bettersdr.ui.widgets.aircraftcard import (
    SEPARATOR,
    AircraftCard,
    heard_phrases,
    map_tip,
    place_text,
    title_text,
    where_phrases,
)
from bettersdr.ui.widgets.elided import pack_phrases
from bettersdr.ui.widgets.planemap import (
    EDGE_SHARE,
    GLIDE_S,
    MAP_HINT,
    MAX_ZOOM_NM,
    MIN_FRAME_NM,
    MIN_ZOOM_NM,
    SHRINK_AFTER_S,
    AutoFrame,
    PlaneMap,
    clamp_zoom,
    frame_around,
    glide,
)

SEATTLE = (47.6062, -122.3321)


def plane(
    lat: float | None = None,
    lon: float | None = None,
    icao: int = 0xA1B2C3,
    callsign: str | None = None,
    messages: int = 10,
) -> Aircraft:
    return Aircraft(
        icao=icao,
        messages=messages,
        age_s=0.5,
        callsign=callsign,
        altitude_ft=5_000,
        latitude=lat,
        longitude=lon,
        ground_speed_kt=200.0,
        track_deg=180.0,
        vertical_rate_fpm=None,
        on_ground=False,
        rssi_dbfs=-20.0,
    )


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


# -- airline names ---------------------------------------------------------


def test_a_callsign_is_an_airline_and_a_flight():
    assert flight_name("ASA379") == "Alaska Airlines 379"
    assert flight_name("SKW3887") == "SkyWest Airlines 3887"
    assert flight_name("DAL1A") == "Delta Air Lines 1A"


def test_leading_zeros_are_not_said():
    assert flight_name("SWA0123") == "Southwest Airlines 123"
    assert flight_name("UAL0") == "United Airlines 0"


def test_a_callsign_is_read_as_sent_whatever_its_case_and_spaces():
    assert flight_name(" asa379 ") == "Alaska Airlines 379"


def test_what_is_not_an_airline_keeps_its_callsign():
    """A registration, a military callsign, an airline not on the list: the
    card says what was sent, which is never wrong."""
    for callsign in ("N12345", "RCH123", "ZZZ123", "ASA", "ASAXYZ", "", None):
        assert flight_name(callsign) is None


def test_a_card_is_titled_by_the_airline_with_the_callsign_beside_it():
    assert title_text(plane(callsign="ASA379")) == ("Alaska Airlines 379", "ASA379")
    # Nothing to put beside a callsign that is already the title.
    assert title_text(plane(callsign="N12345")) == ("N12345", "")
    assert title_text(plane()) == ("A1B2C3", "")


# -- towns -----------------------------------------------------------------

BELLEVUE = City("Bellevue", -122.2015, 47.6101, 150_000)


def test_an_aircraft_close_to_a_town_is_over_it():
    assert place_text(47.612, -122.20, BELLEVUE) == "Over Bellevue"


def test_further_out_it_is_so_many_miles_one_way_of_it():
    # 0.0579 degrees of latitude is four statute miles.
    assert place_text(47.6101 + 0.0579, -122.2015, BELLEVUE) == (
        "4 miles north of Bellevue"
    )
    assert place_text(47.6101, -122.2015 - 0.064, BELLEVUE) == (
        "3 miles west of Bellevue"
    )


def test_one_mile_is_one_mile():
    assert place_text(47.6101 - 0.0145, -122.2015, BELLEVUE) == (
        "1 mile south of Bellevue"
    )


def test_a_town_too_far_away_is_no_help():
    assert place_text(48.8, -122.2015, BELLEVUE) == ""
    assert place_text(None, None, BELLEVUE) == ""
    assert place_text(47.6, -122.2, None) == ""


# Where the map has Bellevue: the Census's own point for the city, which is
# a mile or two east of its downtown.
MAP_BELLEVUE = (47.5978, -122.1564)


def test_the_nearest_town_is_the_maps_own():
    """So "over Bellevue" on the card is the Bellevue drawn on the map."""
    city = load().nearest_city(*MAP_BELLEVUE)
    assert city is not None and city.name == "Bellevue"


def test_coordinates_join_the_town_from_standard_up():
    over = plane(*MAP_BELLEVUE)
    basemap = load()
    assert where_phrases(over, Level.SIMPLE, basemap) == ["Over Bellevue"]
    standard = where_phrases(over, Level.STANDARD, basemap)
    assert standard[0] == "Over Bellevue"
    assert standard[1].endswith("° W")
    assert where_phrases(plane(), Level.EXPERT, basemap) == []


def test_one_message_is_one_message():
    assert "1 message" in heard_phrases(plane(messages=1), Level.STANDARD)
    assert "2 messages" in heard_phrases(plane(messages=2), Level.STANDARD)


# -- lines that wrap between facts -----------------------------------------


def test_facts_share_a_line_where_they_fit(app):
    font = QFont("Segoe UI")
    font.setPixelSize(12)
    phrases = ["4,450 ft, descending", "187 kt", "heading south-west (205°)"]
    assert pack_phrases(phrases, font, 2000, SEPARATOR) == [SEPARATOR.join(phrases)]


def test_a_line_breaks_between_facts_and_never_leaves_a_separator(app):
    font = QFont("Segoe UI")
    font.setPixelSize(12)
    phrases = ["4,450 ft, descending", "187 kt", "heading south-west (205°)"]
    lines = pack_phrases(phrases, font, 220, SEPARATOR)
    assert len(lines) == 2
    assert all(not line.strip().endswith("·") for line in lines)
    assert all(not line.strip().startswith("·") for line in lines)
    assert lines[1] == "heading south-west (205°)"


def test_a_fact_too_wide_for_any_line_is_given_one_of_its_own(app):
    font = QFont("Segoe UI")
    font.setPixelSize(12)
    assert pack_phrases(["a", "a very long fact indeed", "b"], font, 30, " · ") == [
        "a",
        "a very long fact indeed",
        "b",
    ]


# -- the frame: where the map looks ----------------------------------------


def test_one_aircraft_is_framed_with_a_town_round_it():
    frame = frame_around([SEATTLE])
    assert frame.contains(*SEATTLE)
    assert frame.span_nm == pytest.approx(MIN_FRAME_NM)


def test_a_frame_widened_to_the_window_keeps_everything_it_had():
    frame = frame_around([SEATTLE, (47.8, -122.1)])
    for width, height in ((1600, 400), (400, 1600), (800, 800)):
        shown = frame.fitted(width, height)
        assert shown.south <= frame.south and shown.north >= frame.north
        assert shown.west <= frame.west and shown.east >= frame.east
        assert shown.wide / shown.tall == pytest.approx(width / height)


def test_every_point_of_the_frame_lands_on_the_window():
    frame = frame_around([SEATTLE, (47.8, -122.1)])
    projection = frame.projection(800.0, 500.0)
    for lat, lon in ((frame.south, frame.west), (frame.north, frame.east)):
        x, y = projection.to_pixel(lat, lon)
        assert -0.5 <= x <= 800.5
        assert -0.5 <= y <= 500.5


def _flight(start: tuple[float, float], step: tuple[float, float], count: int):
    """Positions a twentieth of a nautical mile apart, as a refresh sees them."""
    return [
        (start[0] + step[0] * index, start[1] + step[1] * index)
        for index in range(count)
    ]


def test_the_map_does_not_move_while_the_aircraft_stay_inside_it():
    """The fault reported on hardware: every refresh re-fitted the map.

    Five aircraft creeping as aircraft do between refreshes, for a minute
    at five refreshes a second: the frame must not move once.
    """
    auto = AutoFrame()
    spread = [(47.55, -122.40), (47.70, -122.15), (47.62, -122.30)]
    assert auto.update(spread, 800, 500, now=0.0)
    first = auto.frame
    for tick in range(1, 300):
        drift = tick * 0.00005
        moved = [(lat + drift, lon - drift) for lat, lon in spread]
        assert not auto.update(moved, 800, 500, now=tick * 0.2)
    assert auto.frame == first


def test_an_aircraft_reaching_the_edge_moves_the_frame_to_take_it_in():
    auto = AutoFrame()
    auto.update([SEATTLE], 800, 500, now=0.0)
    shown = auto.frame.fitted(800, 500)
    edge = (shown.north - shown.tall * EDGE_SHARE / 2.0, SEATTLE[1])
    assert auto.update([SEATTLE, edge], 800, 500, now=1.0)
    inner = auto.frame.fitted(800, 500).inset(EDGE_SHARE)
    assert inner.contains(*SEATTLE) and inner.contains(*edge)


def test_the_frame_draws_in_only_after_the_aircraft_have_stayed_close():
    """An aircraft leaving does not zoom the map in at once - at the edge of
    range they come and go in seconds - but the map does not stay out for
    ever either."""
    auto = AutoFrame()
    far = (SEATTLE[0] + 0.8, SEATTLE[1] + 0.8)
    auto.update([SEATTLE, far], 800, 500, now=0.0)
    wide = auto.frame
    assert not auto.update([SEATTLE], 800, 500, now=1.0)
    assert not auto.update([SEATTLE], 800, 500, now=SHRINK_AFTER_S - 1.0)
    assert auto.frame == wide
    assert auto.update([SEATTLE], 800, 500, now=SHRINK_AFTER_S + 1.5)
    assert auto.frame.span_nm < wide.span_nm


def test_a_second_aircraft_coming_back_resets_the_wait():
    auto = AutoFrame()
    far = (SEATTLE[0] + 0.8, SEATTLE[1] + 0.8)
    auto.update([SEATTLE, far], 800, 500, now=0.0)
    auto.update([SEATTLE], 800, 500, now=1.0)
    auto.update([SEATTLE, far], 800, 500, now=20.0)
    assert not auto.update([SEATTLE], 800, 500, now=SHRINK_AFTER_S + 2.0)


def test_a_map_somebody_has_moved_stays_where_they_put_it():
    auto = AutoFrame()
    auto.update([SEATTLE], 800, 500, now=0.0)
    mine = auto.frame.moved(0.5, 0.5)
    auto.hold(mine)
    far = (SEATTLE[0] - 2.0, SEATTLE[1])
    assert not auto.update([SEATTLE, far], 800, 500, now=1.0)
    assert auto.frame == mine
    assert auto.follow([SEATTLE, far])
    assert auto.following
    assert auto.frame.contains(*far)


def test_a_zoom_keeps_the_point_under_the_pointer_where_it_was():
    frame = frame_around([SEATTLE])
    lat, lon = 47.65, -122.25
    zoomed = frame.zoomed(0.5, lat, lon)
    before = frame.projection(800, 500).to_pixel(lat, lon)
    after = zoomed.projection(800, 500).to_pixel(lat, lon)
    # Within a tenth of a pixel: the centre's latitude moves, and with it
    # the squeeze, by a hair.
    assert after == pytest.approx(before, abs=0.1)
    assert zoomed.span_nm == pytest.approx(frame.span_nm / 2.0, rel=1e-3)


def test_a_zoom_stops_at_either_end():
    frame = frame_around([SEATTLE])
    assert clamp_zoom(frame.zoomed(0.001, *SEATTLE)).span_nm == pytest.approx(
        MIN_ZOOM_NM
    )
    assert clamp_zoom(frame.zoomed(1000.0, *SEATTLE)).span_nm == pytest.approx(
        MAX_ZOOM_NM
    )


def test_a_glide_starts_quickly_and_lands_exactly():
    assert glide(0.0) == 0.0
    assert glide(1.0) == 1.0
    assert glide(2.0) == 1.0
    assert glide(0.25) > 0.25


# -- the map widget --------------------------------------------------------


def _shown_map(app, aircraft) -> PlaneMap:
    view = PlaneMap()
    view.resize(800, 500)
    view.show()
    QApplication.processEvents()
    view.show_aircraft(aircraft)
    QApplication.processEvents()
    return view


def test_the_wheel_takes_the_map_over_and_the_button_gives_it_back(app):
    view = _shown_map(app, [plane(*SEATTLE)])
    before = view.frame
    view.wheelEvent(_wheel(view, 120))
    assert not view.following
    assert view.follow_button.isVisibleTo(view)
    assert view.frame.span_nm < before.span_nm
    view.follow_button.click()
    assert view.following
    assert not view.follow_button.isVisibleTo(view)


def _wheel(view: PlaneMap, delta: int):
    from PySide6.QtCore import QPoint as P
    from PySide6.QtGui import QWheelEvent

    centre = QPointF(view.width() / 2.0, view.height() / 2.0)
    return QWheelEvent(
        centre,
        view.mapToGlobal(centre),
        P(0, 0),
        P(0, delta),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )


def test_a_drag_moves_the_map_and_picks_nothing(app):
    target = plane(*SEATTLE)
    view = _shown_map(app, [target])
    x, y = view._projection.to_pixel(*SEATTLE)
    picked = []
    view.selectionChanged.connect(picked.append)
    start = QPoint(int(x), int(y))
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(view, start + QPoint(60, 30))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=start + QPoint(60, 30))
    assert picked == []
    assert not view.following
    view.repaint()
    moved = view._projection.to_pixel(*SEATTLE)
    assert moved[0] == pytest.approx(x + 60, abs=1.0)
    assert moved[1] == pytest.approx(y + 30, abs=1.0)


def test_a_click_on_an_aircraft_still_picks_it(app):
    target = plane(*SEATTLE)
    view = _shown_map(app, [target])
    x, y = view._projection.to_pixel(*SEATTLE)
    picked = []
    view.selectionChanged.connect(picked.append)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(int(x), int(y)))
    assert picked == [target.icao]
    assert view.following


def test_resting_on_an_aircraft_names_it_in_a_few_lines():
    target = replace(plane(*MAP_BELLEVUE, callsign="ASA764"), vertical_rate_fpm=-800)
    tip = map_tip(target, load())
    assert "<b>Alaska Airlines 764</b>" in tip
    assert "ASA764" in tip
    assert "5,000 ft, descending · 200 kt · heading south (180°)" in tip
    assert "Over Bellevue" in tip
    assert tip.count("<br>") == 2
    # The paragraph that used to sit over the whole map is gone.
    assert "said where it is" not in tip


def test_a_tip_says_what_is_known_and_no_more():
    tip = map_tip(plane(), None)
    assert tip.count("<br>") == 1
    assert "A1B2C3" in tip


def test_the_map_describes_the_aircraft_under_the_pointer(app):
    target = plane(*SEATTLE, callsign="UAL360")
    view = _shown_map(app, [target])
    view.set_describer(lambda aircraft: f"about {aircraft.callsign}")
    x, y = view._projection.to_pixel(*SEATTLE)
    text, area = view.tip_at(x + 3, y - 2)
    assert text == "about UAL360"
    # It goes once the pointer leaves the aircraft.
    assert area.contains(int(x), int(y))
    assert not area.contains(int(x) + 40, int(y))


def test_open_map_says_how_to_move_it_in_one_line(app):
    view = _shown_map(app, [plane(*SEATTLE)])
    x, y = view._projection.to_pixel(*SEATTLE)
    text, _ = view.tip_at(x + 120, y + 80)
    assert text == MAP_HINT
    assert "\n" not in MAP_HINT and len(MAP_HINT) < 50
    assert view.toolTip() == ""


def test_an_empty_map_says_nothing_on_hover(app):
    view = PlaneMap()
    view.resize(400, 300)
    assert view.tip_at(200.0, 150.0) == ("", None)


def test_the_page_gives_the_map_its_fuller_description(app):
    view, _ = _page(app, 1400)
    target = plane(*MAP_BELLEVUE, callsign="ASA764")
    assert view.map._describe(target) == map_tip(target, view.map.basemap)
    assert view.map.toolTip() == ""


def test_the_map_glides_rather_than_jumps(app, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(planemap, "monotonic", lambda: clock[0])
    view = _shown_map(app, [plane(*SEATTLE)])
    start = view.frame
    far = plane(SEATTLE[0] + 1.0, SEATTLE[1], icao=0x111111)
    view.show_aircraft([plane(*SEATTLE), far])
    target = view._auto.frame
    assert target != start
    assert view.frame == start
    clock[0] += GLIDE_S / 2.0
    view._glide_step()
    assert view.frame not in (start, target)
    clock[0] += GLIDE_S
    view._glide_step()
    assert view.frame == target


# -- the page --------------------------------------------------------------


class FakeEngine:
    """What the page asks of the engine, and nothing else."""

    def __init__(self) -> None:
        self.receiving_adsb = False
        self.state: AdsbState | None = None

    def start_adsb(self) -> None:
        self.receiving_adsb = True

    def stop_adsb(self) -> None:
        self.receiving_adsb = False

    def adsb_update(self) -> AdsbState | None:
        return self.state


def _page(app, width: int, height: int = 700) -> tuple[AircraftView, FakeEngine]:
    engine = FakeEngine()
    page = AircraftView(engine, level=Level.STANDARD)
    page.resize(width, height)
    page.show()
    page.start()
    QApplication.processEvents()
    return page, engine


def test_the_list_goes_beside_the_map_on_a_wide_page(app):
    page, _ = _page(app, SIDE_BY_SIDE_PX + 200)
    assert page.side_by_side
    assert page.split.orientation() == Qt.Orientation.Horizontal
    page.resize(SIDE_BY_SIDE_PX - 100, 700)
    QApplication.processEvents()
    assert not page.side_by_side
    assert page.split.orientation() == Qt.Orientation.Vertical


def test_the_column_beside_the_map_holds_a_card_and_no_more():
    low, high = LIST_COLUMN_PX
    assert list_column_px(SIDE_BY_SIDE_PX) == low
    assert list_column_px(2500) == high


def test_the_page_explains_itself_until_it_listens(app):
    page, engine = _page(app, 1400)
    assert page.body.currentIndex() == 0
    page._receive_clicked()
    assert engine.receiving_adsb
    assert page.body.currentIndex() == 1
    # Stopped having heard nothing: back to the explanation.
    page._receive_clicked()
    engine.state = AdsbState()
    page._tick()
    assert page.body.currentIndex() == 0


def test_what_was_heard_stays_on_screen_after_stop(app):
    page, engine = _page(app, 1400)
    page._receive_clicked()
    engine.state = AdsbState(aircraft=(plane(*SEATTLE, callsign="ASA379"),))
    page._tick()
    engine.receiving_adsb = False
    page._tick()
    assert page.body.currentIndex() == 1
    card = next(iter(page._cards.values()))
    assert card.title.text() == "Alaska Airlines 379"
    assert card.callsign.text() == "ASA379"


def test_the_explanation_links_to_learn(app):
    page, _ = _page(app, 1400)
    asked = []
    page.helpRequested.connect(asked.append)
    from bettersdr.ui.widgets.help import HelpLabel

    link = page.intro.findChild(HelpLabel)
    link.helpRequested.emit(link.topic)
    assert asked == ["adsb"]


def test_a_card_says_where_the_aircraft_is_in_towns(app):
    card = AircraftCard(plane(*MAP_BELLEVUE), level=Level.SIMPLE)
    assert card.position.text() == "Over Bellevue"
    card.set_level(Level.STANDARD)
    assert card.position.text().startswith("Over Bellevue" + SEPARATOR)


def test_a_title_that_fits_is_not_cut(app):
    """United Airlines 360 is 129.4 px at the card's size, and was given
    129 because the width was rounded to the nearest pixel."""
    card = AircraftCard(plane(), level=Level.SIMPLE)
    card.resize(420, 120)
    card.show()
    QApplication.processEvents()
    card.update_from(replace(plane(), callsign="UAL360"))
    for _ in range(3):
        QApplication.processEvents()
    assert card.title.text() == "United Airlines 360"
    assert not card.title.elided
