"""Tests for the band sweep.

These run a whole scan against synthetic air that answers retuning, which is
the only way to put the parts that go wrong under test: step planning, tile
ownership at the overlaps, the deliberate tuner offset that keeps the dead DC
bin off real channels, and the persistence gate that decides what the user is
actually shown.

The acceptance criterion for this phase is "a cold scan of the FM band lists
real stations at correct frequencies with no phantom entries", so that is
tested here directly rather than only in pieces.
"""

from __future__ import annotations

import numpy as np
import pytest

from bettersdr.decode.dmr import DmrSniff, Look
from bettersdr.decode.p25 import P25Sniff
from bettersdr.scan.classifier import CONTROL_CHANNEL, DIGITAL_CONTROL, DIGITAL_RADIO
from bettersdr.scan.sweeper import (
    DEFAULT_OVERLAP,
    EDGE_GUARD,
    TUNE_OFFSET_HZ,
    Sweeper,
    SweepRange,
    plan_steps,
    run_sweep,
    usable_span,
)

from . import synth, synth_dmr, synth_p25

RATE = 2_400_000
FM_LOW, FM_HIGH = 88_000_000, 108_000_000

# Real local frequencies, all on the US odd-tenths raster.
STATIONS = {
    94_900_000: synth.wfm_station(0.50),
    97_300_000: synth.wfm_station(0.35),
    101_100_000: synth.wfm_station(0.25),
    106_500_000: synth.wfm_station(0.18),
}


def sweep(air: synth.Air, **kwargs):
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE, **kwargs)
    return sweeper, run_sweep(sweeper, air, settle_s=0.0, sleep=lambda _: None)


# -- Step planning ---------------------------------------------------------


def test_steps_cover_the_whole_range():
    steps = plan_steps(FM_LOW, FM_HIGH, RATE)
    tile = RATE * (1 - 0.25)

    assert steps[0] - tile / 2 <= FM_LOW
    assert steps[-1] + tile / 2 >= FM_HIGH


def test_steps_overlap_so_nothing_falls_between_them():
    steps = plan_steps(FM_LOW, FM_HIGH, RATE)
    gaps = np.diff(steps)

    assert np.all(gaps < RATE), "consecutive windows must overlap"
    assert np.all(gaps == gaps[0]), "and be evenly spaced"


def test_a_range_narrower_than_one_window_is_a_single_step():
    assert len(plan_steps(162_400_000, 162_550_000, RATE)) == 1


def test_the_fm_band_is_a_dozen_steps():
    """Which at 50 ms each is a pass in well under a second."""
    assert len(plan_steps(FM_LOW, FM_HIGH, RATE)) == 12


def test_a_descending_range_is_rejected():
    with pytest.raises(ValueError, match="ascend"):
        plan_steps(108_000_000, 88_000_000, RATE)


def test_an_impossible_overlap_is_rejected():
    with pytest.raises(ValueError, match="overlap"):
        plan_steps(FM_LOW, FM_HIGH, RATE, overlap=1.0)


# -- Driving the sweeper ---------------------------------------------------


def test_the_tuner_sits_off_the_tile_centre():
    """So the dead DC bin never lands on a channel of any standard raster."""
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE)
    assert sweeper.current_hz - sweeper.current_tile_hz == TUNE_OFFSET_HZ


def test_the_tuner_never_lands_on_a_channel_raster():
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE)
    for tile in sweeper.steps:
        tuned = tile + sweeper.tune_offset_hz
        for raster in (5_000, 10_000, 12_500, 25_000, 200_000):
            assert tuned % raster != 0, f"{tuned} sits on a {raster} Hz channel"


def test_a_dwell_is_a_whole_number_of_fft_frames():
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE, fft_size=4096)
    assert sweeper.dwell_samples % 4096 == 0
    assert sweeper.dwell_samples > 0


def test_progress_runs_from_nothing_to_everything():
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE, passes=2)
    assert sweeper.progress.fraction == 0.0

    run_sweep(sweeper, synth.Air(STATIONS), settle_s=0.0, sleep=lambda _: None)

    assert sweeper.complete
    assert sweeper.progress.fraction == 1.0


def test_feeding_a_finished_sweep_does_nothing():
    sweeper, _ = sweep(synth.Air(STATIONS), passes=1)
    before = len(sweeper.signals())
    sweeper.feed(synth.noise(4096))

    assert len(sweeper.signals()) == before


# -- The acceptance criterion ----------------------------------------------


def test_a_cold_scan_of_the_fm_band_finds_the_stations():
    _, result = sweep(synth.Air(STATIONS))
    found = {signal.frequency_hz for signal in result.signals}

    assert found == set(STATIONS), "every planted station, and nothing else"


def test_every_station_is_labelled_as_fm_radio():
    _, result = sweep(synth.Air(STATIONS))

    for signal in result.signals:
        assert signal.label == "FM Radio"
        assert signal.mode == "wfm"
        assert signal.certain


def test_a_quiet_band_reports_no_signals_at_all():
    """A list of phantoms is worse than an empty list, and less honest."""
    _, result = sweep(synth.Air({}))
    assert result.signals == ()


def test_signals_come_back_in_frequency_order():
    _, result = sweep(synth.Air(STATIONS))
    frequencies = [signal.frequency_hz for signal in result.signals]

    assert frequencies == sorted(frequencies)


def test_the_strongest_station_is_reported_strongest():
    _, result = sweep(synth.Air(STATIONS))
    assert result.strongest[0].frequency_hz == 94_900_000


def test_a_station_outside_the_scanned_range_is_not_reported():
    air = synth.Air({**STATIONS, 87_500_000: synth.wfm_station(0.5)})
    _, result = sweep(air)

    assert all(FM_LOW <= s.frequency_hz <= FM_HIGH for s in result.signals)


def test_a_narrow_station_on_a_tile_centre_is_still_found():
    """The DC blind spot: without the tuner offset this station vanishes."""
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE, passes=2)
    tile = sweeper.steps[3]
    air = synth.Air({tile: synth.nfm_station(0.4)})
    result = run_sweep(sweeper, air, settle_s=0.0, sleep=lambda _: None)

    assert [s.measured_hz for s in result.signals] == [pytest.approx(tile, abs=2_000)]


def test_a_station_on_a_tile_boundary_is_reported_once():
    """Both neighbouring steps see it; only one of them owns it."""
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE, passes=2)
    boundary = (sweeper.steps[2] + sweeper.steps[3]) / 2
    air = synth.Air({boundary: synth.wfm_station(0.5)})
    result = run_sweep(sweeper, air, settle_s=0.0, sleep=lambda _: None)

    assert len(result.signals) == 1


# -- Persistence across passes ---------------------------------------------


class Flicker(synth.Air):
    """Air where one station transmits during the first pass only."""

    def __init__(self, steady, fleeting_hz, steps):
        super().__init__(steady)
        self.fleeting_hz = fleeting_hz
        self.reads = 0
        self.steps = steps

    def read(self, samples):
        first_pass = self.reads < self.steps
        self.reads += 1
        if first_pass and abs(self.fleeting_hz - self.center) < self.rate / 2:
            saved = dict(self.stations)
            self.stations[self.fleeting_hz] = synth.wfm_station(0.5)
            try:
                return super().read(samples)
            finally:
                self.stations = saved
        return super().read(samples)


def test_a_signal_that_appears_once_never_reaches_the_list():
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE, passes=3)
    air = Flicker(STATIONS, 99_500_000, len(sweeper.steps))
    result = run_sweep(sweeper, air, settle_s=0.0, sleep=lambda _: None)

    assert 99_500_000 not in {s.frequency_hz for s in result.signals}
    assert set(STATIONS) <= {s.frequency_hz for s in result.signals}


def test_a_single_pass_scan_still_reports_something():
    """Persistence must not mean nothing is ever shown on a one-pass scan."""
    _, result = sweep(synth.Air(STATIONS), passes=1)
    assert len(result.signals) == len(STATIONS)


# -- The stitched picture --------------------------------------------------


def test_the_stitched_spectrum_ascends_and_covers_the_range():
    _, result = sweep(synth.Air(STATIONS), passes=1)

    assert np.all(np.diff(result.frequencies) >= 0)
    assert result.frequencies[0] == pytest.approx(FM_LOW, abs=1_000)
    assert result.frequencies[-1] == pytest.approx(FM_HIGH, abs=1_000)


def test_the_stitched_spectrum_shows_the_stations_it_reported():
    """The detector and the picture must never disagree about what is there."""
    _, result = sweep(synth.Air(STATIONS), passes=1)

    for hz in STATIONS:
        near = np.abs(result.frequencies - hz) < 50_000
        far = np.abs(result.frequencies - (hz + 700_000)) < 50_000
        assert result.spectrum_db[near].max() > result.spectrum_db[far].max() + 20


def test_a_sweep_that_was_stopped_early_still_returns_a_result():
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE, passes=3)
    result = run_sweep(
        sweeper,
        synth.Air(STATIONS),
        settle_s=0.0,
        sleep=lambda _: None,
        should_stop=lambda: True,
    )

    assert result.signals == ()
    assert result.duration_s >= 0.0


# -- HD Radio in a scan ----------------------------------------------------


def test_an_hd_station_is_flagged_during_the_sweep():
    """The scan is where the user first learns a station carries HD."""
    hd_air = synth.Air(
        {
            94_500_000: lambda n, off, rate: synth.hd_radio_fm(
                n, off, amplitude=0.5, digital_dbc=-14.0, rate=rate
            )
        }
    )
    _, result = sweep(hd_air, passes=2)

    assert len(result.signals) == 1
    signal = result.signals[0]
    assert signal.hd is not None and signal.hd.present
    assert "digital sidebands" in signal.explanation


def test_an_ordinary_station_is_not_flagged_as_hd():
    _, result = sweep(synth.Air({94_500_000: synth.wfm_station(0.5)}), passes=2)

    signal = result.signals[0]
    assert signal.hd is None or not signal.hd.present
    assert "digital sidebands" not in signal.explanation


# -- the tile has to fit inside the part of the window we trust -------------


@pytest.mark.parametrize("rate", [240_000, 288_000, 960_000, 1_200_000, 2_400_000])
def test_a_tile_never_extends_past_the_guard(rate):
    """The tuner sits off-centre, so the tile's far edge is further out than
    its width suggests. Where that overshoots the guard, the bottom of every
    tile is measured and then silently thrown away."""
    span = usable_span(rate)
    furthest = span / 2.0 + TUNE_OFFSET_HZ
    assert furthest <= rate * EDGE_GUARD + 1e-6, rate


def test_the_full_rate_plan_is_unchanged():
    """The FM band's 12 steps are a measured figure; this must not move it."""
    assert usable_span(2_400_000) == 2_400_000 * (1.0 - DEFAULT_OVERLAP)
    assert len(plan_steps(88_000_000, 108_000_000, 2_400_000)) == 12


def test_no_frequency_in_a_range_falls_between_two_tiles():
    """KIRO on 710 kHz vanished from a scan of its own band this way."""
    rate = 240_000
    steps = plan_steps(530_000, 1_700_000, rate)
    span = usable_span(rate)
    for hz in range(530_000, 1_700_001, 1_000):
        owned = [
            c for c in steps if c - span / 2.0 <= hz < c + span / 2.0
        ]
        assert owned, f"{hz} Hz is in no tile"
        # And whichever step owns it can actually see it.
        tuned = owned[0] + TUNE_OFFSET_HZ
        assert abs(hz - tuned) <= rate * EDGE_GUARD, f"{hz} Hz is owned but discarded"


# -- sweeping several stretches of dial at once ------------------------------
# The Expert discovery screen lets several ranges be selected together, and
# they do not share a window: the AM band has to be measured through 240 kHz
# and FM through 2.4 MHz. So the rate travels with the range, and the caller
# is obliged to put it in effect before each step is read.

AM_LOW, AM_HIGH = 530_000, 1_700_000
AM_RATE = 240_000


def two_range_sweeper(**kwargs) -> Sweeper:
    ranges = (
        SweepRange(AM_LOW, AM_HIGH, AM_RATE),
        SweepRange(FM_LOW, FM_HIGH, RATE),
    )
    return Sweeper(AM_LOW, AM_HIGH, AM_RATE, ranges=ranges, **kwargs)


def test_a_multi_range_sweep_plans_every_range():
    sweeper = two_range_sweeper()
    expected = len(plan_steps(AM_LOW, AM_HIGH, AM_RATE)) + len(
        plan_steps(FM_LOW, FM_HIGH, RATE)
    )
    assert len(sweeper.steps) == expected
    assert sweeper.low_hz == AM_LOW
    assert sweeper.high_hz == FM_HIGH


def _rates_through(sweeper: Sweeper) -> list[float]:
    rates = []
    while not sweeper.complete:
        rates.append(sweeper.current_rate)
        sweeper.feed(synth.noise(sweeper.dwell_samples))
    return rates


def test_each_step_reports_the_window_it_has_to_be_measured_through():
    rates = _rates_through(two_range_sweeper(passes=1))
    assert set(rates) == {float(AM_RATE), float(RATE)}
    # The narrow window first, because the ranges are swept in frequency
    # order, and every step of it before the wide one begins.
    changes = [b for a, b in zip(rates, rates[1:], strict=False) if a != b]
    assert changes == [float(RATE)]


def test_every_pass_pays_for_the_boundary_again():
    """Worth knowing rather than worth avoiding: a change of window empties
    the ring, so a selection spanning two window widths costs that once per
    range per pass. Sweeping in frequency order is what keeps it to that."""
    rates = _rates_through(two_range_sweeper(passes=3))
    changes = [b for a, b in zip(rates, rates[1:], strict=False) if a != b]
    assert len(changes) == 5  # two per pass, minus the one before the first


def test_the_dwell_is_a_duration_not_a_sample_count():
    """Anything sized for 2.4 MS/s is a latent bug; this is one of the places."""
    sweeper = two_range_sweeper(fft_size=4096)
    narrow = sweeper.dwell_samples
    while sweeper.current_rate == AM_RATE:
        sweeper.feed(synth.noise(sweeper.dwell_samples))
    wide = sweeper.dwell_samples
    assert narrow % 4096 == 0 and wide % 4096 == 0
    assert wide > narrow
    assert narrow / AM_RATE == pytest.approx(wide / RATE, rel=0.35)


def test_a_sweep_of_two_ranges_finds_the_stations_in_both():
    air = synth.Air(
        {
            1_000_000: synth.am_station(0.40),
            94_900_000: synth.wfm_station(0.50),
            101_100_000: synth.wfm_station(0.35),
        },
        rate=AM_RATE,
    )
    sweeper = two_range_sweeper(passes=2)
    run_sweep(sweeper, air, settle_s=0.0, sleep=lambda _: None)
    found = [signal.frequency_hz for signal in sweeper.signals()]
    for wanted in (1_000_000, 94_900_000, 101_100_000):
        assert any(abs(hz - wanted) < 30_000 for hz in found), (
            f"{wanted / 1e6} MHz missing from {[hz / 1e6 for hz in found]}"
        )
    # The window really did change under it, rather than the whole sweep
    # running at whichever rate it started on.
    assert set(air.rates) == {float(AM_RATE), float(RATE)}


def test_nothing_between_two_selected_ranges_is_reported():
    """The gap is not swept, and a station reached into it must not be kept.

    A step at the top of the AM range legitimately sees past 1.7 MHz - the
    last step reaches beyond the range so there is no hole at the top - and
    a signal out there was never asked for.
    """
    air = synth.Air({1_780_000: synth.am_station(0.60)}, rate=AM_RATE)
    sweeper = two_range_sweeper(passes=2)
    run_sweep(sweeper, air, settle_s=0.0, sleep=lambda _: None)
    assert all(
        signal.frequency_hz <= AM_HIGH or signal.frequency_hz >= FM_LOW
        for signal in sweeper.signals()
    )


def test_a_source_that_cannot_change_window_is_refused_rather_than_misread():
    class OneWidth:
        def tune(self, hz: int) -> None: ...

        def read(self, samples: int):
            return synth.noise(samples)

    with pytest.raises(ValueError, match="window"):
        run_sweep(two_range_sweeper(), OneWidth(), settle_s=0.0)


# -- Trunked radio control channels ----------------------------------------

TRUNKED_LOW, TRUNKED_HIGH = 851_000_000, 861_000_000
CONTROL_HZ = 854_487_500
VOICE_HZ = 856_012_500


def _control_on_air(seconds: float = 4.0):
    """A control channel sending three messages to a frame, as the 800 MHz
    system here does: a header every 75 ms."""
    messages = [synth_p25.network_status(0xBEE00, 0x1A2, 5)] * 300
    dibits = synth_p25.control_channel(0x1A2, messages, per_frame=3)
    return synth_p25.cqpsk(dibits[: int(seconds * 4800)])


def _voice_on_air(seconds: float = 4.0):
    dibits: list[int] = []
    while len(dibits) < seconds * 4800:
        dibits += synth_p25.voice_frame(0x1A2, seed=len(dibits))
    return synth_p25.cqpsk(dibits[: int(seconds * 4800)])


def _trunked_air(seed: int = 0) -> synth.Air:
    return synth.Air(
        {
            CONTROL_HZ: synth_p25.on_air(_control_on_air(), seed=seed),
            VOICE_HZ: synth_p25.on_air(_voice_on_air(), seed=seed + 100),
        },
        seed=seed,
    )


def test_the_trunked_bands_are_looked_at_for_longer():
    """Their band plan entries ask for 100 ms; everywhere else keeps 50."""
    trunked = Sweeper(TRUNKED_LOW, TRUNKED_HIGH, RATE, fft_size=4096)
    broadcast = Sweeper(FM_LOW, FM_HIGH, RATE, fft_size=4096)
    assert trunked.dwell_samples == pytest.approx(0.1 * RATE, abs=4096)
    assert broadcast.dwell_samples == pytest.approx(0.05 * RATE, abs=4096)


def test_a_step_only_looks_longer_where_its_own_tile_reaches_a_band_that_asks():
    sweeper = Sweeper(845_000_000, 855_000_000, RATE, fft_size=4096)
    looks = []
    while not sweeper.complete:
        looks.append((sweeper.current_tile_hz, sweeper.dwell_samples))
        sweeper.feed(synth.noise(sweeper.dwell_samples))
        if sweeper.progress.pass_index:
            break
    long_look = 0.1 * RATE - 4096
    for tile, samples in looks:
        reaches = tile + sweeper.tile_hz / 2 > TRUNKED_LOW
        assert (samples > long_look) == reaches, tile


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_a_scan_of_the_trunked_band_names_its_control_channel(seed):
    sweeper = Sweeper(TRUNKED_LOW, TRUNKED_HIGH, RATE)
    result = run_sweep(sweeper, _trunked_air(seed), settle_s=0.0, sleep=lambda _: None)
    found = {round(signal.frequency_hz): signal for signal in result.signals}

    control = found[CONTROL_HZ]
    assert control.label == CONTROL_CHANNEL
    assert control.trunk_control
    assert control.p25 is not None and control.p25.nac == 0x1A2
    # A voice channel is P25 but announces nothing; it keeps the band's name.
    assert not found[VOICE_HZ].trunk_control
    assert found[VOICE_HZ].label == "Trunked Radio"


class _Sniffs:
    """Stands in for the sniffer: hands back a script of answers in turn."""

    def __init__(self, *answers: P25Sniff | DmrSniff) -> None:
        self.answers = list(answers)
        self.asked = 0

    def look(self, iq, sample_rate, offset_hz) -> Look:
        self.asked += 1
        answer = self.answers.pop(0) if self.answers else P25Sniff()
        if isinstance(answer, DmrSniff):
            return Look(P25Sniff(), answer)
        return Look(answer, DmrSniff())


def test_a_control_channel_read_on_one_pass_stays_read():
    """The first pass reads it and the persistence gate confirms nothing; the
    next two passes miss the header. It is still a control channel."""
    sweeper = Sweeper(854_000_000, 855_000_000, RATE)
    sweeper._sniffer = _Sniffs(P25Sniff(control=1, nac=0x1A2))
    air = synth.Air({CONTROL_HZ: synth.nfm_station(0.4)})
    result = run_sweep(sweeper, air, settle_s=0.0, sleep=lambda _: None)

    (signal,) = [s for s in result.signals if abs(s.frequency_hz - CONTROL_HZ) < 5_000]
    assert sweeper._sniffer.asked == 3
    assert signal.trunk_control


def test_a_broadcast_station_is_never_asked_whether_it_is_p25():
    """Each look costs a few milliseconds; a 200 kHz station cannot be one."""
    sweeper = Sweeper(FM_LOW, FM_HIGH, RATE, passes=1)
    sweeper._sniffer = _Sniffs()
    run_sweep(sweeper, synth.Air(STATIONS), settle_s=0.0, sleep=lambda _: None)
    assert sweeper._sniffer.asked == 0


def test_a_sweep_can_be_told_not_to_look():
    sweeper = Sweeper(854_000_000, 855_000_000, RATE, detect_p25=False)
    sweeper._sniffer = _Sniffs(P25Sniff(control=1))
    air = synth.Air({CONTROL_HZ: synth.nfm_station(0.4)})
    run_sweep(sweeper, air, settle_s=0.0, sleep=lambda _: None)
    assert sweeper._sniffer.asked == 0


# -- DMR ---------------------------------------------------------------------

DMR_LOW, DMR_HIGH = 452_000_000, 455_000_000
DMR_REPEATER_HZ = 452_275_000
DMR_CONTROL_HZ = 454_206_250
ANALOG_HZ = 453_500_000


def _dmr_air(seed: int = 0) -> synth.Air:
    repeater = synth_dmr.conventional(4.0, colour_code=13, seed=seed)
    control = synth_dmr.control_channel(4.0, synth_dmr.aloha())
    return synth.Air(
        {
            DMR_REPEATER_HZ: synth_dmr.on_air(repeater, seed=seed),
            DMR_CONTROL_HZ: synth_dmr.on_air(control, seed=seed + 100),
            ANALOG_HZ: synth.nfm_station(0.3),
        },
        seed=seed,
    )


@pytest.mark.parametrize("seed", [0, 1])
def test_a_scan_names_a_dmr_repeater_and_a_dmr_control_channel(seed):
    sweeper = Sweeper(DMR_LOW, DMR_HIGH, RATE)
    result = run_sweep(sweeper, _dmr_air(seed), settle_s=0.0, sleep=lambda _: None)
    found = {round(signal.frequency_hz): signal for signal in result.signals}

    repeater = found[DMR_REPEATER_HZ]
    assert repeater.label == DIGITAL_RADIO and repeater.certain
    assert repeater.digital_voice
    assert repeater.dmr is not None and repeater.dmr.colour_code == 13

    control = found[DMR_CONTROL_HZ]
    assert control.label == DIGITAL_CONTROL
    assert control.data_only and not control.trunk_control

    analog = found[ANALOG_HZ]
    assert analog.dmr is None and analog.label == "Public Safety"


def test_a_dmr_reading_adds_up_across_passes():
    """Each pass's look is a few bursts; the sweep keeps all of them."""
    sweeper = Sweeper(452_000_000, 453_000_000, RATE)
    one = DmrSniff(data=2, colour_codes=(0,) * 13 + (2, 0, 0), source="repeater")
    named = DmrSniff(data=1, csbks=1, colour_codes=(0,) * 13 + (1, 0, 0),
                     source="repeater", systems=(1, 0, 0))
    sweeper._sniffer = _Sniffs(one, named, DmrSniff())
    air = synth.Air({DMR_REPEATER_HZ: synth.nfm_station(0.4)})
    result = run_sweep(sweeper, air, settle_s=0.0, sleep=lambda _: None)

    (signal,) = [s for s in result.signals if abs(s.frequency_hz - DMR_REPEATER_HZ) < 5e3]
    assert signal.dmr is not None
    assert signal.dmr.data == 3
    assert signal.dmr.system == "capacity-plus"
