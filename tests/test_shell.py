"""Tests for the window's frame: what the now-playing bar says, and the theme.

No window is built. The bar's words and its speaker button are decided by
plain functions in `ui/shell.py`, and the theme's token resolver is a plain
function too, so all of it is tested as data.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from bettersdr.ui import theme
from bettersdr.ui.shell import describe, sound_state
from bettersdr.ui.widgets import icons

UI_DIR = Path(theme.__file__).parent


# -- the bar's words --------------------------------------------------------


def test_the_bar_names_the_frequency_and_the_station():
    now = describe(center_hz=94_900_000, band_name="FM Radio", station="KUOW")
    assert now.title == "94.9 MHz"
    assert now.subtitle == "KUOW  ·  FM Radio"
    assert now.own


def test_what_is_playing_replaces_the_band_once_the_station_says_it():
    now = describe(
        center_hz=94_900_000,
        band_name="FM Radio",
        station="KUOW",
        programme="All Things Considered",
    )
    assert now.subtitle == "KUOW  ·  All Things Considered"


def test_a_frequency_with_nothing_named_says_which_band_it_is_in():
    now = describe(center_hz=162_550_000, band_name="Weather Radio", band_icon="cloud")
    assert now.subtitle == "Weather Radio"
    assert now.icon == "cloud"


def test_a_frequency_outside_every_band_still_has_an_icon():
    now = describe(center_hz=300_000_000)
    assert now.subtitle == ""
    assert now.icon in icons.GLYPHS


@pytest.mark.parametrize(
    ("flag", "title"),
    [
        ("receiving_adsb", "Listening for aircraft"),
        ("receiving_trunk", "Following a trunked system"),
        ("monitoring", "Monitoring"),
        ("scanning", "Scanning"),
    ],
)
def test_a_page_that_has_borrowed_the_radio_is_named_instead_of_the_station(
    flag, title
):
    """The station is not what is coming out of the speakers just then."""
    now = describe(center_hz=94_900_000, station="KUOW", **{flag: True})
    assert now.title == title
    assert not now.own
    assert "KUOW" not in now.subtitle


def test_monitor_wins_over_the_sweep_it_is_made_of():
    now = describe(center_hz=94_900_000, scanning=True, monitoring=True)
    assert now.title == "Monitoring"


# -- the speaker button ------------------------------------------------------


def test_the_launch_silence_is_a_play_button_not_a_mute():
    """Not started is not the same as asked to be quiet."""
    sound = sound_state(silent=True, muted=False, held=False)
    assert sound.glyph == "play"
    assert sound.action == "start"


def test_a_muted_radio_offers_to_unmute():
    sound = sound_state(silent=False, muted=True, held=False)
    assert (sound.glyph, sound.action) == ("mute", "unmute")


def test_a_playing_radio_offers_to_mute():
    sound = sound_state(silent=False, muted=False, held=False)
    assert (sound.glyph, sound.action) == ("volume", "mute")


def test_the_recordings_hold_cannot_be_pressed_through():
    for silent in (True, False):
        for muted in (True, False):
            sound = sound_state(silent=silent, muted=muted, held=True)
            assert sound.action == ""
            assert "Recordings" in sound.tooltip


def test_every_glyph_the_bar_can_show_exists():
    for silent in (True, False):
        for muted in (True, False):
            for held in (True, False):
                name = sound_state(silent=silent, muted=muted, held=held).glyph
                assert name in icons.GLYPHS
    for flag in ("receiving_adsb", "receiving_trunk", "monitoring", "scanning"):
        assert describe(center_hz=1e8, **{flag: True}).icon in icons.GLYPHS


# -- the theme ---------------------------------------------------------------


def test_tokens_are_filled_in():
    assert theme.qss("QLabel { color: @text-2; }") == (
        f"QLabel {{ color: {theme.C.TEXT_2}; }}"
    )


def test_an_unknown_token_is_an_error_not_a_silent_blank():
    """Qt drops a property it cannot parse without a word."""
    with pytest.raises(KeyError):
        theme.qss("QLabel { color: @txet; }")


def test_assets_are_found_beside_the_package():
    sheet = theme.qss("QCheckBox::indicator { image: asset(check.svg); }")
    path = re.search(r"url\((.+)\)", sheet).group(1)
    assert Path(path).is_file()


def test_a_missing_asset_is_an_error():
    with pytest.raises(FileNotFoundError):
        theme.qss("QCheckBox::indicator { image: asset(nothing.svg); }")


def test_every_token_is_a_colour():
    for name, value in theme.TOKENS.items():
        assert re.fullmatch(r"#[0-9a-f]{6}", value), name


def test_the_svg_assets_are_drawn_in_token_colours():
    """The pictures a stylesheet cannot draw are named for the tokens they
    are drawn in, and a token changed without them would leave a chevron
    one shade off every field it sits in."""
    expected = {
        "check.svg": theme.C.ON_ACCENT,
        "chevron-down.svg": theme.C.TEXT_2,
        "chevron-up.svg": theme.C.TEXT_2,
        "chevron-down-off.svg": theme.C.TEXT_OFF,
        "chevron-up-off.svg": theme.C.TEXT_OFF,
    }
    for name, colour in expected.items():
        text = (UI_DIR / "assets" / name).read_text(encoding="utf-8")
        assert colour in text, name


def test_no_page_spells_the_old_palette():
    """The colours that used to be typed into every file, one per file.

    Domain palettes - the map's land and water, the verdict strip, the
    level meter's gradient - are their own business; these are the ones
    the theme now owns.
    """
    retired = {
        "#0b0e13", "#10151c", "#161b22", "#2b323b", "#1d232b",
        "#e6edf3", "#8b98a5", "#6d7b89", "#5ad1ff", "#7cdcff",
    }  # fmt: skip
    for path in UI_DIR.rglob("*.py"):
        text = path.read_text(encoding="utf-8").lower()
        for colour in retired:
            assert colour not in text, f"{path.name} still has {colour}"
