"""Tests for the band plan.

The band plan drives what the app tells the user a signal is, and - since
tuning into a new band switches the demodulator - what it sounds like. A wrong
entry here is a wrong answer everywhere, so these check the data itself as
well as the lookup logic.
"""

from __future__ import annotations

import pytest

from bettersdr.core.device import DEFAULT_SAMPLE_RATE
from bettersdr.core.frontend import (
    SUPPORTED_SAMPLE_RATES,
    safe_sample_rate,
)
from bettersdr.dsp import demod
from bettersdr.scan import bandplan


def test_every_band_is_well_formed():
    for band in bandplan.load():
        assert band.start_hz < band.end_hz, band.name
        assert band.mode in demod.MODES, f"{band.name} has unknown mode {band.mode}"
        assert band.bandwidth_hz > 0, band.name
        assert band.description, band.name
        assert band.colour.startswith("#"), band.name


def test_bands_are_within_what_the_dongle_can_tune():
    from bettersdr.core.device import MAX_TUNE_HZ, MIN_TUNE_HZ

    for band in bandplan.load():
        assert band.start_hz >= MIN_TUNE_HZ, band.name
        assert band.end_hz <= MAX_TUNE_HZ, band.name


def test_bands_come_back_in_frequency_order():
    bands = bandplan.load()
    assert [b.start_hz for b in bands] == sorted(b.start_hz for b in bands)


@pytest.mark.parametrize(
    ("hz", "expected"),
    [
        (1_000_000, "AM Radio"),
        (98_500_000, "FM Radio"),
        (118_300_000, "Aircraft"),
        (146_520_000, "2 m Amateur"),
        (1_090_000_000, "Aircraft Tracking"),
        # The two local trunked systems' control channels, inside the wider
        # public safety band that the narrower band wins over.
        (769_356_250, "Trunked Radio"),
        (854_487_500, "Trunked Radio"),
    ],
)
def test_find_identifies_the_obvious_bands(hz: int, expected: str):
    band = bandplan.find(hz)
    assert band is not None
    assert band.name == expected


def test_the_narrower_allocation_wins_when_they_overlap():
    """Weather Radio sits inside the wider public service range.

    "Weather Radio" is a useful answer; "Public Service" is technically true
    and useless, so the more specific band has to win.
    """
    band = bandplan.find(162_475_000)
    assert band is not None
    assert band.name == "Weather Radio"


def test_unallocated_frequency_returns_nothing():
    # Between the top of the 23 cm amateur band and the tuning ceiling.
    assert bandplan.find(1_400_000_000) is None


def test_snap_lands_on_the_us_fm_raster():
    """US FM sits on odd tenths, so a rough click must land on a station."""
    fm = bandplan.find(94_900_000)
    assert fm is not None
    assert fm.snap(94_873_000) == pytest.approx(94_900_000)
    assert fm.snap(94_960_000) == pytest.approx(94_900_000)
    assert fm.snap(95_020_000) == pytest.approx(95_100_000)


@pytest.mark.parametrize(
    ("band_name", "channel_hz"),
    [
        ("AM Radio", 1_010_000),  # a US AM channel; the band starts at 530
        ("FM Radio", 94_900_000),  # odd tenths, starting at 88.1
        ("CB Radio", 27_185_000),  # channel 19, at the band edge
        ("Aircraft", 118_300_000),  # 25 kHz from 118.000
        ("Marine VHF", 156_800_000),  # channel 16, counted from 156.025
        ("Weather Radio", 162_550_000),  # the channels start at the band edge
        ("Walkie-Talkies", 462_562_500),  # FRS channel 1
    ],
)
def test_a_real_channel_snaps_to_itself(band_name: str, channel_hz: int):
    """Where a band's channels start is per-band data, not a formula.

    Deriving it as "half a raster in from the band edge" is right for FM
    broadcast and wrong for most of the rest: it put the NOAA weather station
    on 162.550 MHz on screen as 162.537 MHz. Each raster is checked here
    against a frequency that genuinely exists.
    """
    band = next(b for b in bandplan.load() if b.name == band_name)
    assert band.raster_hz, f"{band_name} has no raster to check"
    assert band.snap(channel_hz) == pytest.approx(channel_hz)
    # And a measurement a little off it lands back on the channel.
    assert band.snap(channel_hz + band.raster_hz * 0.2) == pytest.approx(channel_hz)
    assert band.snap(channel_hz - band.raster_hz * 0.2) == pytest.approx(channel_hz)


def test_every_snapped_channel_stays_inside_its_band():
    for band in bandplan.load():
        if not band.raster_hz:
            continue
        for hz in (band.start_hz, band.center_hz, band.end_hz):
            snapped = band.snap(hz)
            assert band.start_hz - band.raster_hz <= snapped <= (
                band.end_hz + band.raster_hz
            ), band.name


def test_snap_is_a_no_op_without_a_raster():
    shortwave = bandplan.find(9_500_000)
    assert shortwave is not None
    assert shortwave.raster_hz is None
    assert shortwave.snap(9_512_345) == 9_512_345


def test_overlapping_covers_a_span_for_the_ribbon():
    names = [band.name for band in bandplan.overlapping(156_000_000, 163_000_000)]
    assert "Marine VHF" in names
    assert "Weather Radio" in names
    assert "FM Radio" not in names


def test_unknown_region_says_so():
    with pytest.raises(FileNotFoundError, match="no band plan"):
        bandplan.load("atlantis")


# -- window width ----------------------------------------------------------


def test_am_broadcast_asks_for_a_narrow_window():
    """The band that forced `sample_rate_hz` to exist in the first place."""
    band = bandplan.find(710_000)
    assert band is not None and band.name == "AM Radio"
    assert band.sample_rate_hz is not None
    assert band.sample_rate_hz < 2_400_000


def test_declared_rates_are_ones_the_hardware_and_the_demodulators_accept():
    for band in bandplan.load():
        if band.sample_rate_hz is None:
            continue
        assert band.sample_rate_hz in SUPPORTED_SAMPLE_RATES, band.name


def test_no_band_would_be_swept_through_zero_hz():
    """Every band, at its lowest edge, gets a window clear of the dial's end.

    A sweep that reaches 0 Hz reports the upconverter's own oscillator as the
    strongest signal in the band, which is the most confidently wrong thing
    the scanner could say.
    """
    for band in bandplan.load():
        preferred = band.sample_rate_hz or DEFAULT_SAMPLE_RATE
        rate = safe_sample_rate(band.start_hz, preferred_hz=preferred)
        assert band.start_hz - rate / 2 > 0, band.name


# -- named channels --------------------------------------------------------


def test_every_channel_is_well_formed():
    for band in bandplan.load():
        for channel in band.channels:
            where = f"{band.name} {channel.name}"
            assert channel.name, where
            assert channel.use, where
            assert channel.official, where
            assert band.contains(channel.frequency_hz), where


def test_every_channel_sits_on_its_own_band_raster():
    """The two ways of saying where a channel is must agree.

    `snap` moves a click onto a legal channel centre and `channels` names the
    one it landed on. If a channel were half a raster step off, clicking it
    would tune somewhere the app then refused to name - the same class of
    fault as the NOAA station that came out as 162.537 MHz.
    """
    for band in bandplan.load():
        if not band.raster_hz:
            continue
        for channel in band.channels:
            assert band.snap(channel.frequency_hz) == pytest.approx(
                channel.frequency_hz
            ), f"{band.name} {channel.name}"


def test_no_band_lists_one_frequency_twice():
    for band in bandplan.load():
        seen = [channel.frequency_hz for channel in band.channels]
        assert len(seen) == len(set(seen)), band.name


def test_channels_come_back_in_frequency_order():
    for band in bandplan.load():
        listed = [channel.frequency_hz for channel in band.channels]
        assert listed == sorted(listed), band.name


@pytest.mark.parametrize(
    ("hz", "expected"),
    [
        (156_800_000, "Channel 16"),  # the one everybody knows
        (156_650_000, "Channel 13"),  # bridge to bridge
        (157_100_000, "Channel 22A"),  # the Coast Guard's working channel
        (161_975_000, "AIS 1"),  # ship positions, as data
        (162_550_000, "WX1"),  # weather radio numbering is not in order
        (162_400_000, "WX2"),
        (27_185_000, "Channel 19"),  # the truckers' channel
        (462_675_000, "Channel 20"),  # GMRS travel and emergency
        (467_712_500, "Channel 14"),  # the low-power family radio channels
        (121_500_000, "Guard"),  # not everything is called a channel
        (146_520_000, "National calling"),
    ],
)
def test_the_channel_at_a_known_frequency(hz: int, expected: str):
    band = bandplan.find(hz)
    assert band is not None
    channel = band.channel(hz)
    assert channel is not None
    assert channel.name == expected


def test_a_channel_is_named_from_anywhere_inside_it():
    """A dial a few kilohertz off is still that channel."""
    marine = bandplan.find(156_800_000)
    assert marine is not None
    for offset in (-12_000, -3_000, 0, 3_000, 12_000):
        channel = marine.channel(156_800_000 + offset)
        assert channel is not None and channel.name == "Channel 16"


def test_a_channel_claims_half_a_raster_and_no_more():
    """Marine channels are shoulder to shoulder, so every dial position is on
    one of them - but it must be the nearer one, and the moment the dial
    crosses the halfway point the name has to change with it."""
    marine = bandplan.find(156_800_000)
    assert marine is not None
    assert marine.channel(156_812_000).name == "Channel 16"
    assert marine.channel(156_813_000).name == "Channel 76"


def test_a_frequency_with_no_named_channel_near_it_is_not_named():
    """Most of the airband is ordinary tower and approach frequencies.

    Only the handful everybody knows are named, so the rest must come back
    with nothing rather than borrowing the name of the nearest one.
    """
    airband = bandplan.find(118_300_000)
    assert airband is not None
    assert airband.channels
    assert airband.channel(118_300_000) is None
    assert airband.channel(121_500_000).name == "Guard"


def test_the_cb_channels_that_are_out_of_order_stay_out_of_order():
    """Channel 23 sits above 24 and 25, and has since 1977.

    It is exactly the kind of thing a formula gets wrong, which is why the
    forty channels are listed rather than counted off the raster.
    """
    cb = bandplan.find(27_185_000)
    assert cb is not None
    assert cb.channel(27_235_000).name == "Channel 24"
    assert cb.channel(27_245_000).name == "Channel 25"
    assert cb.channel(27_255_000).name == "Channel 23"


def test_a_band_whose_frequencies_are_their_own_names_has_no_channels():
    """"94.9" is what anybody would say about an FM station."""
    fm = bandplan.find(94_900_000)
    assert fm is not None
    assert fm.channels == ()
    assert fm.channel(94_900_000) is None


# -- what the rest of the dial is licensed for -----------------------------


def test_every_allocation_is_well_formed():
    for allocation in bandplan.allocations():
        assert allocation.start_hz < allocation.end_hz, allocation.name
        assert allocation.name, allocation.start_hz
        assert allocation.use, allocation.name


def test_allocations_do_not_overlap_each_other():
    listed = bandplan.allocations()
    for earlier, later in zip(listed, listed[1:], strict=False):
        assert earlier.end_hz <= later.start_hz, f"{earlier.name} / {later.name}"


def test_no_allocation_covers_ground_a_band_already_covers():
    """The two lists answer the same question and must not both answer it."""
    for allocation in bandplan.allocations():
        for band in bandplan.load():
            assert not (
                allocation.start_hz < band.end_hz
                and band.start_hz < allocation.end_hz
            ), f"{allocation.name} overlaps {band.name}"


def test_every_gap_between_the_bands_says_who_owns_it():
    """The whole dial answers "what is this?", not only the listenable part.

    Anywhere the receiver can tune and the band plan has nothing to offer,
    Standard level is meant to say what the space is licensed for. A gap
    nobody wrote an entry for is the one place that silently falls back to
    "nothing is normally broadcast here", which for the 700 MHz mobile phone
    band would simply be untrue.
    """
    from bettersdr.core.device import MAX_TUNE_HZ, MIN_TUNE_HZ

    covered: list[tuple[int, int]] = []
    for band in sorted(bandplan.load(), key=lambda b: b.start_hz):
        if covered and band.start_hz <= covered[-1][1]:
            covered[-1] = (covered[-1][0], max(covered[-1][1], band.end_hz))
        else:
            covered.append((band.start_hz, band.end_hz))

    edge = MIN_TUNE_HZ
    gaps: list[tuple[int, int]] = []
    for start, end in covered:
        if start > edge:
            gaps.append((edge, start))
        edge = max(edge, end)
    if edge < MAX_TUNE_HZ:
        gaps.append((edge, MAX_TUNE_HZ))

    for start, end in gaps:
        for hz in (start + 1, (start + end) // 2, end - 1):
            assert bandplan.official(hz) is not None, (
                f"{hz / 1e6:.3f} MHz is in no band and no allocation"
            )


def test_a_frequency_inside_a_band_is_not_answered_twice():
    """A band describes itself; the allocation list speaks only for the gaps."""
    assert bandplan.official(94_900_000) is None
    assert bandplan.official(162_550_000) is None


def test_the_allocation_list_reaches_the_ends_of_the_dial():
    from bettersdr.core.device import MAX_TUNE_HZ, MIN_TUNE_HZ

    assert bandplan.official(MIN_TUNE_HZ) is not None
    assert bandplan.official(MAX_TUNE_HZ) is not None


# -- the whole dial, as things to point the receiver at ----------------------
# The Expert discovery screen replaces the handful of beginner-friendly band
# chips with every stretch of dial the dongle can reach. The failure that
# matters is a hole: a list that claims to be the whole spectrum and quietly
# leaves out 700 MHz of it gives the reader no way to notice.


def _coverage():
    from bettersdr.core.device import MAX_TUNE_HZ, MIN_TUNE_HZ

    return bandplan.coverage(MIN_TUNE_HZ, MAX_TUNE_HZ), MIN_TUNE_HZ, MAX_TUNE_HZ


def test_coverage_leaves_no_stretch_of_the_dial_unlisted():
    segments, low, high = _coverage()
    edge = low
    for segment in segments:
        assert segment.start_hz <= edge, (
            f"{segment.name} starts at {segment.start_hz} past a gap ending {edge}"
        )
        edge = max(edge, segment.end_hz)
    assert edge == high


def test_coverage_stays_inside_what_the_dongle_can_tune():
    segments, low, high = _coverage()
    for segment in segments:
        assert low <= segment.start_hz < segment.end_hz <= high, segment.name


def test_coverage_offers_the_bands_and_the_space_between_them():
    segments, _, _ = _coverage()
    named = {segment.name for segment in segments}
    assert "FM Radio" in named
    assert "VHF low band" in named
    assert "Federal government" in named
    # A band brings its window preference with it; an allocation has none to
    # bring, and the default plus `safe_sample_rate` is the answer there.
    by_name = {segment.name: segment for segment in segments}
    assert by_name["AM Radio"].sample_rate_hz == 240_000
    assert by_name["VHF low band"].sample_rate_hz is None
    assert by_name["VHF low band"].band is None
    assert by_name["FM Radio"].band is not None
    assert by_name["Federal government"].band is None


def test_a_segment_is_identified_by_its_span_not_its_name():
    """Two stretches are both called Federal government and they are not one."""
    segments, _, _ = _coverage()
    federal = [s for s in segments if s.name == "Federal government"]
    assert len(federal) > 1
    assert len({segment.key for segment in federal}) == len(federal)
    assert len({segment.key for segment in segments}) == len(segments)


def test_a_band_becomes_the_same_segment_the_coverage_list_holds():
    segments, _, _ = _coverage()
    fm = next(band for band in bandplan.load() if band.name == "FM Radio")
    assert bandplan.Segment.of(fm).key in {segment.key for segment in segments}


# -- turning a selection into something a sweep can be planned from ----------


def test_touching_ranges_are_swept_as_one():
    segments, _, _ = _coverage()
    by_start = {segment.start_hz: segment for segment in segments}
    chosen = [
        by_start[150_800_000],  # Public Safety, 150.8 - 156 MHz
        by_start[156_000_000],  # Marine VHF, 156 - 162.025 MHz, and it abuts
    ]
    planned = bandplan.sweep_ranges(chosen)
    assert planned == ((150_800_000, 162_025_000, None),)


def test_ranges_wanting_different_windows_are_never_merged():
    """AM broadcast ends exactly where the fixed links above it begin."""
    segments, _, _ = _coverage()
    by_name = {segment.name: segment for segment in segments}
    planned = bandplan.sweep_ranges(
        [by_name["AM Radio"], by_name["Long-distance fixed links"]]
    )
    assert planned == (
        (530_000, 1_700_000, 240_000),
        (1_700_000, 1_800_000, None),
    )


def test_a_selection_is_planned_through_the_window_it_will_really_get():
    """Grouping on the stated preference alone is not enough; see `rate_for`.

    A merge moves a range's lower edge down, and how wide a window may be
    depends on how close that edge comes to 0 Hz - so two stretches that
    state no preference can still be given different windows, and joining
    them would sweep one of them through the wrong one.
    """
    segments, _, _ = _coverage()
    by_name = {segment.name: segment for segment in segments}
    rate_for = lambda s: safe_sample_rate(  # noqa: E731
        s.start_hz, preferred_hz=int(s.sample_rate_hz or DEFAULT_SAMPLE_RATE)
    )
    beacons = by_name["Beacons and travellers' information"]  # 500 - 530 kHz
    links = by_name["Long-distance fixed links"]  # 1.7 - 1.8 MHz
    assert rate_for(beacons) < rate_for(links)
    planned = bandplan.sweep_ranges([beacons, links], rate_for=rate_for)
    assert [rate for _, _, rate in planned] == [rate_for(beacons), rate_for(links)]


def test_every_scan_chip_names_a_level_it_can_be_offered_from():
    for band in bandplan.load():
        assert band.scan_level in bandplan.SCAN_LEVELS, band.name
    # `scan: true` is every level, which is what every band but one says.
    assert bandplan.find(98_500_000).scan_level == "simple"


def test_one_name_is_one_chip_however_many_bands_carry_it():
    """Trunked Radio is two stretches with mobile phones between them."""
    choices = bandplan.scan_choices()
    names = [bands[0].name for bands in choices]
    assert len(names) == len(set(names))
    assert sum(len(bands) for bands in choices) == len(bandplan.scannable())
    for bands in choices:
        # One chip is shown at one level, so its bands cannot disagree.
        assert len({band.scan_level for band in bands}) == 1, bands[0].name
    starts = [bands[0].start_hz for bands in choices]
    assert starts == sorted(starts)


def test_the_public_safety_chip_is_the_conventional_half_and_not_the_trunked():
    """Dispatch that is still analog: VHF high band and UHF, at every level."""
    (chip,) = [b for b in bandplan.scan_choices() if b[0].name == "Public Safety"]
    spans = [(band.start_hz, band.end_hz) for band in chip]
    assert spans == [(150_800_000, 156_000_000), (450_000_000, 462_500_000)]
    assert {band.scan_level for band in chip} == {"simple"}
    # The 700 and 800 MHz band of the same name is the trunked systems', which
    # have a chip of their own; sweeping 105 MHz of it is not what this is.
    assert not any(low <= 854_487_500 < high for low, high in spans)
    # Nor the walkie-talkies' own band, nor marine VHF beside it.
    for hz in (156_800_000, 462_562_500, 467_562_500):
        assert not any(low <= hz < high for low, high in spans), hz
    # A UHF channel is the frequency a published list gives.
    uhf = bandplan.find(453_012_500)
    assert uhf.name == "Public Safety"
    assert uhf.snap(453_014_000) == pytest.approx(453_012_500)
    # A walkie-talkie channel inside the same stretch of dial keeps its band.
    assert bandplan.find(462_562_500).name == "Walkie-Talkies"


def test_cb_is_a_chip_at_every_level_swept_in_one_window():
    """Trucker CB, asked for by name: forty AM channels in 440 kHz."""
    (chip,) = [b for b in bandplan.scan_choices() if b[0].name == "CB Radio"]
    (band,) = chip
    assert band.scan_level == "simple"
    assert band.mode == "am"
    assert band.channel(27_185_000).name == "Channel 19"
    # 27 MHz is HF, but nowhere near the 0 Hz the upconverter leaks at, so
    # nothing narrows the window and the whole band is one look.
    assert safe_sample_rate(27_185_000) == DEFAULT_SAMPLE_RATE
    planned = bandplan.sweep_ranges([bandplan.Segment.of(band)])
    assert planned == ((26_965_000, 27_405_000, None),)
    assert band.dwell_s is None


def test_the_trunked_chip_sweeps_where_the_towers_are_and_not_between():
    (trunked,) = [b for b in bandplan.scan_choices() if b[0].name == "Trunked Radio"]
    spans = [(band.start_hz, band.end_hz) for band in trunked]
    assert spans == [(769_000_000, 775_000_000), (851_000_000, 861_000_000)]
    # Both local systems' control channels, and the 800 MHz one's voice
    # channels from the lowest to the highest seen (docs/FACTS.md).
    for hz in (769_356_250, 854_487_500, 853_475_000, 859_312_500):
        assert any(low <= hz < high for low, high in spans), hz
    # Not the radios' own transmitters, nor the mobile phones around them.
    for hz in (800_000_000, 830_000_000, 865_000_000):
        assert not any(low <= hz < high for low, high in spans), hz
    # Standard's: the listening screen gives a buzz, and the page it leads
    # to is past a beginner's first afternoon.
    assert {band.scan_level for band in trunked} == {"standard"}
    planned = bandplan.sweep_ranges(bandplan.Segment.of(band) for band in trunked)
    assert planned == ((769_000_000, 775_000_000, None), (851_000_000, 861_000_000, None))


def test_the_trunked_bands_ask_for_a_look_long_enough_for_a_header():
    """A frame of three control messages is 75 ms. Off air, a 50 ms look read
    the 800 MHz system's header 19 times in 40 and a 100 ms look 39 in 40."""
    trunked = [b for b in bandplan.load() if b.name == "Trunked Radio"]
    assert {band.dwell_s for band in trunked} == {0.1}


# The bands that carry DMR, and so ask for the longer look too.
TWO_WAY = {"Public Safety", "Walkie-Talkies", "70 cm Amateur"}


def test_the_two_way_bands_ask_for_a_look_long_enough_to_name_a_system():
    """A DMR burst is 30 ms, so 50 ms confirms a channel; naming its system
    takes a control block whole, which off air 50 ms looks managed 17-73% of
    the time and 100 ms looks 47-100%."""
    # The chips, not every band of the name: 764-869 MHz is Public Safety
    # too, and its conventional channels here are P25.
    two_way = [b for b in bandplan.load() if b.name in TWO_WAY and b.scan]
    assert len(two_way) == 4
    assert {band.dwell_s for band in two_way} == {0.1}
    # Nothing else asks: every other band keeps the sweep's own default.
    longer = [*two_way, *(b for b in bandplan.load() if b.name == "Trunked Radio")]
    rest = [b for b in bandplan.load() if b not in longer]
    assert {b.dwell_s for b in rest} == {None}


def test_both_local_control_channels_sit_on_the_trunked_raster():
    """So a control channel the sweep names is the frequency the system names."""
    for hz in (769_356_250, 854_487_500):
        band = bandplan.find(hz)
        assert band is not None and band.name == "Trunked Radio"
        assert band.snap(hz + 2_000) == hz


def test_overlapping_ranges_are_swept_once():
    """A nested band and its parent are one stretch of dial, not two."""
    segments, _, _ = _coverage()
    by_name = {segment.name: segment for segment in segments}
    planned = bandplan.sweep_ranges(
        [by_name["70 cm Amateur"], by_name["Remote Controls"]]
    )
    assert planned == ((420_000_000, 450_000_000, None),)


def test_the_whole_dial_is_a_handful_of_ranges():
    segments, low, high = _coverage()
    rate_for = lambda s: safe_sample_rate(  # noqa: E731
        s.start_hz, preferred_hz=int(s.sample_rate_hz or DEFAULT_SAMPLE_RATE)
    )
    planned = bandplan.sweep_ranges(segments, rate_for=rate_for)
    assert sum(end - start for start, end, _ in planned) == high - low
    assert len(planned) < len(segments)
