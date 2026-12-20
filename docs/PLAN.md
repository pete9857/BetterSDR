# BetterSDR — Beginner-Friendly SDR for the RTL-SDR Blog V4

## Context

The RTL-SDR Blog V4 is a capable receiver, but every mainstream app for it (SDR#, SDR++, HDSDR) is built for people who already know RF. They open on a blank spectrum at some arbitrary frequency and expect you to already know what modulation to pick, what bandwidth to set, what gain means, and which frequencies are worth visiting. Auto-scanning — arguably the most obvious thing a newcomer wants — requires third-party plugins.

BetterSDR inverts the default. It opens, sweeps the air around you, and shows a **list of what it found in plain English**, the way a Wi-Fi picker shows networks. The mental model is "scan and browse", not "tune and configure".

Critically, **beginner-friendly must not mean capability-capped**. If a user outgrows BetterSDR they'll leave for SDR#, and the project fails at its real goal — bringing people *into* the hobby. So the app ships full SDR#-class capability, revealed progressively rather than removed. Nothing is missing; things are just quiet until you ask for them.

**Target outcome:** someone who has never heard the word "demodulator" plugs in the dongle, clicks Scan, sees `🎵 FM Radio — 98.5 MHz — Strong`, clicks Listen, and hears music. Under two minutes, no manual. Six months later, the same person is dragging filter edges and tweaking noise reduction in the same app.

## Decisions locked

| | |
|---|---|
| **Stack** | Python 3.14 + PySide6 6.11.2 + NumPy 2.5 / SciPy 1.18 + pyqtgraph 0.14 + sounddevice |
| **Region** | United States band plan (data-driven, so other regions are a data file later) |
| **Distribution** | PyInstaller one-folder portable build with the RTL-SDR Blog driver bundled |
| **Device access** | Our own thin `ctypes` wrapper — **not** `pyrtlsdr` |

**Why our own ctypes wrapper.** The single most common V4 failure is loading the wrong `rtlsdr.dll` — the stock Osmocom build mis-detects the R828D tuner and produces garbage. `pyrtlsdr` finds the DLL via the system search path, so we can't guarantee which one it loads. We bundle the RTL-SDR Blog fork's x64 DLL (release V1.4.0) and load it by **absolute path**, eliminating that entire class of bug. It also gets us `rtlsdr_set_bias_tee` and `rtlsdr_set_dithering`, which are blog-fork-only and not exposed by `pyrtlsdr`. The librtlsdr C API is ~25 functions; the wrapper is ~250 lines.

## Progressive disclosure — the organising principle

One app, three levels. The level control is a single segmented button in the toolbar; the DSP engine is identical at every level, only the visible controls change.

| Level | Who it's for | Shows |
|---|---|---|
| **Simple** *(default)* | Never used an SDR | Scan button, signal cards, Listen, volume. Mode/bandwidth/gain fully automatic. |
| **Standard** | Comfortable after a few sessions | Spectrum + waterfall, click-to-tune, mode selector, bandwidth, squelch, gain, step size, bookmarks, recording. |
| **Expert** | SDR# refugee | Everything below — FFT internals, filter design, NR/NB, AGC parameters, IQ correction, offset tuning, raw IQ capture. |

Level is remembered per user. Promoting a control from hidden to visible is a data change in the view definition, not a rewrite.

## Hardware facts this design depends on

- **HF is free.** The V4 has a built-in SA612 upconverter, not a direct-sampling hack. Tune anywhere from 500 kHz–28.8 MHz and the blog driver handles the offset transparently — no mode switch, no Nyquist folding, full gain control. AM broadcast and shortwave are just bands in the scan list.
- **Coverage:** 500 kHz – 1.766 GHz continuous. 8-bit ADC. 2.4 MS/s is the reliable ceiling (3.2 drops samples).
- **Tuner is R828D** — that's how we positively identify a V4 vs a V3 (R820T2) at runtime.
- **Dongle is currently unconfigured on this machine.** It should be plugged in but left on the stock Windows DVB-T driver: that "wrong driver" state is the Driver Doctor's most important code path and is awkward to recreate once Zadig has been run.

## Architecture

```
BetterSDR/
├── pyproject.toml
├── run.bat                       # venv bootstrap + launch
├── drivers/win-x64/              # bundled blog-fork rtlsdr.dll, libusb-1.0.dll, pthreadVC2.dll
├── bettersdr/
│   ├── app.py                    # entry point
│   ├── core/
│   │   ├── native.py             # ctypes librtlsdr bindings, absolute-path DLL load
│   │   ├── device.py             # Device: open/tune/gain/bias-tee, tuner identification
│   │   ├── reader.py             # reader thread -> RingBuffer (rtlsdr_read_sync)
│   │   ├── ringbuffer.py         # preallocated lock-free-ish IQ ring
│   │   └── settings.py           # persisted config, UI level, bookmarks
│   ├── dsp/
│   │   ├── convert.py            # uint8 -> complex64 via 256-entry LUT
│   │   ├── psd.py                # Welch PSD, DC-spike removal, sweep stitching
│   │   ├── demod.py              # WFM / NFM / AM / USB / LSB / CW / DSB / RAW
│   │   ├── filters.py            # decimation chains, de-emphasis, squelch, channel filters
│   │   ├── agc.py                # audio AGC: threshold, decay, slope, hang
│   │   ├── denoise.py            # noise blanker + IF/audio noise reduction
│   │   ├── correct.py            # DC removal, IQ imbalance, offset tuning
│   │   └── features.py           # envelope variance, spectral flatness, carrier ratio
│   ├── scan/
│   │   ├── sweeper.py            # band stepping state machine
│   │   ├── detector.py           # noise floor + thresholding + peak grouping
│   │   ├── classifier.py         # band plan + feature fusion -> labelled Signal
│   │   └── bandplan/us.yaml      # allocations, plain-English descriptions, icons
│   ├── decode/
│   │   ├── rds.py                # FM station names
│   │   ├── adsb.py               # 1090 MHz aircraft
│   │   ├── pocsag.py             # pager text, the older protocol
│   │   ├── flex.py               # pager text, the one 929 MHz runs
│   │   └── pager.py              # both of them on the one tap
│   ├── audio/
│   │   ├── output.py             # sounddevice callback + jitter buffer
│   │   └── record.py             # WAV audio + raw IQ capture
│   └── ui/
│       ├── main_window.py        # shell, view switching, level selector
│       ├── discover_view.py      # signal card list  <- the landing screen
│       ├── listen_view.py        # tuned playback + spectrum/waterfall
│       ├── explore_view.py       # wideband spectrum with band-plan overlay
│       ├── setup_wizard.py       # Driver Doctor + first-run
│       ├── freq_manager.py       # bookmarks / memory channels (now bookmarks_view.py, Amendment 28)
│       └── widgets/              # signal card, spectrum, waterfall, digit tuner, meters
└── tests/
    ├── synth.py                  # synthetic IQ generator (no hardware needed)
    └── test_*.py
```

### Threading model

Three threads, one direction of data flow, no locks on the hot path:

1. **Reader thread** — `rtlsdr_read_sync()` in a loop, writing `uint8` IQ into a preallocated ring buffer. `read_sync` releases the GIL inside the C call and, unlike `read_async`, lets the sweeper retune synchronously between reads. One mechanism serves both listening and scanning.
2. **DSP thread** — consumes blocks; produces audio frames into the sounddevice ring and display frames (PSD row, level, demod state) into a single-slot mailbox.
3. **Qt GUI thread** — a 30 Hz timer reads the latest mailbox value. Never blocks, never touches the device. Drops frames rather than queueing them.

Device control calls are serialised through a command queue consumed by the reader thread between reads — never called from the GUI thread.

## Spectrum and waterfall

The centrepiece of Standard mode, and where SDR# parity matters most.

**Spectrum analyser**
- FFT size 512–32768 (Expert), default 4096. Window selectable: Hann, Blackman-Harris, Hamming, flat-top.
- Display smoothing (exponential averaging), adjustable.
- **Peak hold** trace with decay, and a max-hold reset.
- Draggable **passband overlay** — a shaded region showing the current filter bandwidth. Dragging its edges changes bandwidth directly, the iconic SDR# interaction.
- Frequency markers and a **band-plan ribbon** above the axis: coloured, labelled allocation blocks. This is simultaneously SDR# parity and the single best passive teaching device in the app.

**Waterfall**
- pyqtgraph `ImageItem` over a preallocated `(rows × bins) float32` ring. Scroll via a rolling write index, not `np.roll` — no per-frame copy of the whole history.
- Colour maps: SDR#-style classic, viridis, turbo, grayscale, inferno.
- Contrast and brightness as an explicit dB display range (min/max), plus a one-click **auto-range** that fits to the current noise floor and peak.
- Waterfall speed decoupled from FFT rate by row averaging, so a slow scroll doesn't mean a slow display.
- Adjustable spectrum/waterfall split ratio.

**Shared interactions:** click-to-tune, drag-to-pan, wheel-to-zoom, centre lock, snap-to-step. Zoom and pan stay linked between the two panes.

## SDR# feature parity checklist

Everything here ships. The Level column is where each control becomes visible.

| Area | Features | Level |
|---|---|---|
| **Demodulators** | WFM (+ stereo), NFM, AM, USB, LSB, CW, DSB, RAW | Standard |
| **Tuning** | Digit-wise scroll frequency display, click-to-tune, snap-to-step, configurable step size, VFO offset | Standard |
| **Filtering** | Adjustable bandwidth, draggable passband edges, filter type and order, filter audio | Standard / Expert |
| **Squelch** | Threshold with hysteresis and attack/release ramps | Standard |
| **Audio** | Output device select, volume, mute, sample rate, unity gain | Standard |
| **AGC** | Audio AGC with threshold, decay, slope, use-hang | Expert |
| **De-emphasis** | 50 µs / 75 µs / off | Expert |
| **Noise handling** | Noise blanker, IF noise reduction, audio noise reduction | Expert |
| **Radio front end** | RF gain (manual + auto), tuner AGC, sample rate select, PPM correction, bias tee, dithering | Standard / Expert |
| **IQ correction** | DC removal, IQ imbalance correction, swap I&Q, offset tuning | Expert |
| **Recording** | Audio WAV, baseband IQ WAV, with size/duration limits | Standard |
| **Frequency manager** | Named bookmarks, groups, import/export, auto-populated from scan results | Standard |
| **Display** | FFT size, window function, smoothing, peak hold, colour maps, contrast/range, split ratio | Standard / Expert |
| **Scanning** | Band sweep, signal detection, classification, auto-demod — **built in, not a plugin** | Simple |

The last row is the differentiator: in SDR# that capability requires assembling plugins. Here it's the default screen.

## Build phases

### Phase 0 — Device layer and Driver Doctor *(riskiest work first)*

Everything else is worthless if we can't reliably get samples, so this ships first and standalone.

- `core/native.py`: ctypes signatures for open/close, `set_center_freq`, `set_sample_rate`, `set_tuner_gain_mode`, `set_tuner_gain`, `get_tuner_gains`, `set_agc_mode`, `reset_buffer`, `read_sync`, `set_bias_tee`, `set_dithering`, `set_freq_correction`, `get_tuner_type`. Load the bundled DLL by absolute path via `ctypes.WinDLL` with the driver dir added to the DLL search path.
- **Driver Doctor** (`ui/setup_wizard.py`) — the piece that makes or breaks first-run:
  1. Enumerate USB for `VID_0BDA` / `PID_2838|2832`. Not found → "Is it plugged in?" with a re-check button.
  2. Found but device won't open → it's still bound to the Windows DVB-T driver. Show a **step-by-step Zadig walkthrough** naming the exact entry to select (`Bulk-In, Interface (Interface 0)`) and warning against Interface 1, with a link to Zadig (linked, not bundled — AV false positives) and a Re-check button.
  3. Opens → read tuner type. `R828D` ⇒ V4 confirmed. Verify the loaded DLL exports `rtlsdr_set_dithering`; if it doesn't, we've picked up a non-blog DLL — warn loudly with the fix.
  4. **Smoke test:** sweep 88–108, tune the strongest station, play two seconds. *"You should hear music."* Yes/No buttons. This converts "did I set it up right?" from a mystery into an answer.
- CLI harness `python -m bettersdr.core.device --info` for debugging without the GUI.

**Done when:** starting from the stock DVB-T driver state, the wizard walks through Zadig, identifies the dongle as a V4, and a scripted 2-second FM capture demodulates to audible audio.

### Phase 1 — Listen

- `dsp/convert.py`: LUT-based `uint8 → complex64` (256-entry table, fancy-index, `.view(complex64)`).
- `dsp/demod.py`:
  - **WFM** — polar discriminator `np.angle(x[1:] * np.conj(x[:-1]))`, decimate 2.4M→240k, 75 µs de-emphasis (one-pole IIR), →48k via `resample_poly`.
  - **NFM** — same discriminator, 12.5 kHz channel filter, no de-emphasis.
  - **AM** — `np.abs(x)` with a DC blocker.
  - **USB/LSB/CW/DSB** — frequency shift + Hilbert, sideband select; CW adds a BFO tone offset.
- Power squelch with hysteresis and attack/release ramps (a hard gate sounds broken; ramps sound intentional).
- `audio/output.py`: sounddevice callback pulling from a jitter buffer; underruns emit silence, never garbage.
- `ui/listen_view.py` with the spectrum + waterfall described above, large digit-wise frequency readout, and a signal-strength meter.

**Done when:** you can tune an FM station by hand and it sounds clean for 10 minutes with no dropouts.

### Phase 2 — Discovery *(the headline feature)*

- **`scan/sweeper.py`** — step the tuner in `0.75 × sample_rate` increments (25% overlap discarded to dodge filter roll-off and the RTL2832U DC spike). ~5 ms settling after each retune, discard the first block, then ~50 ms dwell. FM band = ~11 steps ≈ 0.6 s. Full 24–1766 MHz ≈ 970 steps ≈ 50 s.
- **`scan/detector.py`**
  - Noise floor via a wide-kernel median/percentile filter across frequency — it tracks the band's shape instead of assuming flat.
  - Threshold = floor + K dB. K is exposed as a three-position **Sensitivity** control in Simple mode, as dB in Expert.
  - Group contiguous over-threshold bins, merge sub-bin gaps, require ≥2 bins wide. Emit `Detection(center_hz, bw_hz, peak_dbfs, snr_db)`.
  - **Persistence gate:** a signal must appear in 2 of 3 consecutive sweeps before it's shown. Without this the list flickers with noise and the app feels untrustworthy.
- **`scan/bandplan/us.yaml`** — allocations as *data*: frequency range, friendly name, plain-English description, expected modulation, expected channel bandwidth, channel raster, icon. Ships with FM broadcast, AM broadcast, shortwave, airband, marine VHF, NOAA weather radio, 2 m / 70 cm ham, FRS/GMRS, ISM 433/915, POCSAG pagers, ADS-B 1090, NOAA APT 137. Also feeds the spectrum band ribbon.
- **`scan/classifier.py`** — rules, not ML. Four cheap features from `dsp/features.py`:
  - carrier ratio (peak bin / mean) → AM and CW have a strong carrier
  - envelope variance of `|x|` → FM is constant-envelope, so low
  - spectral flatness → digital modes look noise-like
  - 99% occupied bandwidth
  Fused with the band-plan match into a confidence score. **Rules are chosen deliberately over ML so the app can explain itself:** the UI shows *"Constant power, 150 kHz wide, sits in the 88–108 MHz broadcast band → FM radio station."* Explainability is the product here, not a debugging aid.
- **`ui/discover_view.py`** — the landing screen. Signal cards with icon, friendly name, frequency, strength bars, and a Listen button. Band filter chips across the top. A "What is this?" expander on each card with a plain-English paragraph from the band plan.
- Classification drives demod automatically: mode, bandwidth, and squelch come from the matched allocation, so Listen just works. Scan hits can be saved to the frequency manager in one click.

**Done when:** a cold scan of the FM band lists real stations at correct frequencies with no phantom entries, and clicking any card produces audio.

### Phase 3 — Full radio (SDR# parity)

Implements the rest of the parity checklist and wires up the Standard/Expert levels.

- `dsp/agc.py` — audio AGC with threshold, decay, slope, hang.
- `dsp/denoise.py` — noise blanker (impulse clipping on the IF) and spectral-subtraction noise reduction for IF and audio.
- `dsp/correct.py` — DC removal, IQ imbalance estimation, swap I&Q, offset tuning to move the DC spike out of the passband.
- `audio/record.py` — audio WAV and baseband IQ capture with size caps and a disk-space guard.
- `ui/freq_manager.py` — named bookmarks with groups, import/export, and one-click population from scan results. *Since Amendment 28, the Bookmarks page (`ui/bookmarks_view.py`).*
- Full display controls: FFT size, window, smoothing, peak hold, colour maps, dB range, split ratio.
- Bias-tee toggle, guarded behind a confirmation (it puts 4.5 V on the antenna port and can damage equipment that isn't expecting it).
- PPM calibration assistant using a known-strong broadcast carrier.

**Done when:** an SDR# user can do everything they normally do without reaching for another app.

**Status: complete and verified on hardware, 2026-08-28.** Everything above
ships, plus `core/settings.py` and `core/bookmarks.py`, which the original
architecture listed but no earlier phase had needed. Two additions to the
plan as written: `dsp/chain.py` holds the optional stages either side of the
demodulator rather than leaving a dozen switches loose in the engine, and
`ui/widgets/panel.py` holds the control column, which went from eight controls
to about seventy-five at Expert.

Findings worth carrying forward are in **Amendment 6**.

#### Still open at the end of Phase 3

Small gaps against the parity checklist, none of them blocking:

| Item | State |
|---|---|
| **Dithering** | **Cannot ship.** `rtlsdr_set_dithering` is not exported by the RTL-SDR Blog Windows release — known since Phase 0. |
| **FM stereo** | Shipped in Phase 4. See the Phase 4 status block and Amendment 8. |
| **VFO / transverter offset** | Not done. This is the *display* offset for a transverter — show 144 MHz while tuned to 28 MHz — and is a different feature from the offset tuning that ships. A few lines in `FrequencyDisplay` plus one setting. |
| **Filter type** | Only windowed-sinc FIR. Filter *order* ships as "filter edge"; the type does not. Low value on 8-bit data. |
| **Squelch shape** | Hysteresis and the attack/release ramps are implemented but not exposed as controls, only the threshold. |
| **Audio sample rate** | Deliberately fixed at 48 kHz. `dsp/demod.py` requires the SDR rate to be a whole multiple of it, and making it adjustable would put a resampler in every chain to no audible benefit. Not a gap to close. |

#### Built but not exercised on hardware

Everything in the list below is covered by synthetic tests and was not
verifiable against real air in this session. Worth putting on the hardware
checklist rather than assuming.

- **The bias tee.** Deliberately not switched on: it puts 4.5 V down the
  antenna cable, and the user has equipment connected. The confirmation dialog
  and the `Device.set_bias_tee` path are both untested end to end.
- **Swap I/Q**, which needs a source with the opposite convention to show
  anything.
- **Choosing a different sound card** at run time.
- **The noise blanker against real impulse noise.** On the FM band it correctly
  blanked nothing, because there were no impulses to find.
- **The recording size and duration caps, and the disk-space guard**, on a
  recording long enough to reach them.
- **Import and export in the frequency manager**, which go through file
  dialogs.

### Phase 4 — Decoders and polish

- **RDS decoding** — 57 kHz subcarrier, BPSK 1187.5 bps, differential decode, block sync on offset words, group 0A/0B for the station name. This is the single biggest "wow": the discovery list stops saying `FM Radio — 98.5 MHz` and starts saying `KQED 88.5`. Worth the effort.

  **Status: complete and verified on hardware, 2026-08-28.** `decode/rds.py`
  ships the whole chain — subcarrier, symbol timing, carrier tracking, block
  sync, and groups 0A/0B and 2A/2B — feeding a station name, radio text, PTY,
  traffic flags, the PI code and the US callsign it encodes. It hangs off
  `_FmBase.mpx_sink`, is on by default, costs 2.4% of a core, and detaches
  itself on any mode or bandwidth that cannot carry the subcarrier. Measured
  block quality on three local stations: **0.97, 0.94, 0.71**. Findings are in
  **Amendment 7**.

  Two things it deliberately does not do. It does not use the checkword's
  error-correcting capability, because a mis-corrected block puts plausible
  wrong text on screen. And it does not run during a sweep — a 50 ms dwell is
  a twentieth of one group — so the Discover list still names stations from
  the band plan, and only the listen screen reads them off the air.
- **FM stereo** — 38 kHz pilot-locked L−R subcarrier.

  **Status: complete and verified on hardware, 2026-08-28.** `dsp/stereo.py`
  recovers the subcarrier by squaring an analytic 19 kHz pilot, holds the
  multiplex back by the pilot filter's own group delay so the reference and
  the signal refer to the same instant, and hands `_FmBase` a matched sum and
  difference to matrix into L and R. Detection is a pilot-to-guard-band ratio
  rather than a level, so a mono station is not mistaken for a weak stereo
  one. It costs 2.0% of a core, is on by default, and detaches on any mode or
  bandwidth that cannot carry the difference channel. Measured **61 dB** of
  separation on a synthetic broadcast and locked on every local station
  tried, at 14–27 dB of pilot margin. Findings are in **Amendment 8**.

  A weak station is now faded towards mono rather than left in noisy stereo:
  the difference channel is weighted between full and nothing across 20 dB
  to 11 dB of pilot margin, and a station blended all the way down is
  reported as mono rather than as stereo with nothing in it. Added
  2026-08-29; **Amendment 13** has the measurements and the one bug worth
  knowing about.

  The audio path became mono-or-stereo to carry it: `AudioSink` now opens two
  channels and conforms whatever it is handed, `ClockSync` stretches both
  channels onto one grid, `Squelch`, `BiquadState` and `Agc` take a frame axis
  and share one control signal across channels, and `AudioRecorder` writes
  either. Audio noise reduction is the one stage that mixes down, and it says
  so — see the amendment.
- **ADS-B (1090 MHz)** → aircraft callsign list.

  **Status: complete and verified on hardware, 2026-08-28.**
  `decode/adsb.py` takes complex IQ at 2.4 MS/s and produces a list of
  aircraft with callsign, altitude, position, ground speed, track and climb
  rate: preamble search on a half-microsecond energy grid, pulse-position
  slicing from a running sum, CRC-24, DF17/18 extended squitters and DF11
  all-call replies, and global plus local CPR position decoding. It costs
  5.6% of a core.

  `Engine.start_adsb` takes the radio to 1090 MHz at the full window, probes
  the gain there, parks the audio and feeds the receiver from the same DSP
  block the demodulator would have had - a second consumer of the block, not
  a second owner of the device - and gives everything back when it stops.
  `ui/aircraft_view.py` is the third screen, a list that fills itself in with
  no tuning, no mode and no bandwidth to get wrong - and, since 2026-08-29, a
  map above it, framed on whatever has been heard, with trails, a graticule,
  a scale bar and the coastline of the United States behind it.
  **Amendment 14** has that.

  Off air, indoors, on the stock aerial: **six aircraft in 70 seconds at
  ~800 messages a minute**, 248 positions, callsigns and altitudes and tracks
  all plausible for the Seattle approach, and **0 audio underruns and 0 ring
  overruns** across the excursion and back to a stereo FM station with its
  RDS name intact. Findings are in the ADS-B facts section of CLAUDE.md and
  in **Amendment 9**.

  Two things it deliberately does not do, both for the same reason as RDS. It
  does not use the checkword's error-correcting capability, and it does not
  decode altitudes above 50,000 ft, where the encoding changes to one there is
  no way to check against real air.
- **HD Radio (NRSC-5)** → the digital programme, and the extra stations
  beside it.

  **Status: complete and verified on hardware, 2026-08-28.**
  `decode/hdradio.py` runs the bundled `vendor/nrsc5/win-x64/nrsc5.exe` as a
  child process - `cu8` down its stdin untouched, 44.1 kHz audio up its
  stdout resampled to 48, station metadata off its stderr - and
  `Engine.set_hd` is a standing wish that starts a session on every station
  that carries one and hands the station back to the analog receiver after 12
  seconds on every station that does not. The switch and the subchannel list
  live in the Audio section at Simple.

  It cost two things the plan did not anticipate. A session runs at a window
  **no demodulator can be built for**, so the analog path is not merely
  bypassed but absent. And `rtlsdr_read_sync` cannot carry OFDM at all: the
  gap between one read and the next took MER from +10 dB to -13 and left the
  decoder with no audio, so `Reader` grew a gapless mode used only while HD
  holds the radio. Both are in **Amendment 10**, with the measurements.

  Off air: **MER +8 to +12.5 dB and 92 kbps** on local stations, seven of
  eight carrying HD and five of them carrying an HD2, and **0 audio underruns
  and 0 ring overruns** across a sweep, an aircraft excursion and a programme
  change.

  One thing it deliberately does not do: change programme without restarting
  the decoder. nrsc5 takes that only as a console keypress, which a pipe
  cannot deliver, so HD1 to HD2 costs the acquisition again.
- **POCSAG** → pager text. A strong "look what's out there" demo.

  **Status: complete, tested against synthetic transmissions; not yet heard
  off air.** `decode/pocsag.py` takes the FM discriminator output and produces
  pages with a capcode and their text: a DC-tracked slicer with an
  interpolating bit clock running at all three baud rates at once, stateless
  frame sync on the 32-bit sync codeword, BCH(31,21) with one bit of
  correction, and both the numeric and the 7-bit alphanumeric readings of the
  message. It costs **1.3% of a core**, hangs off a tap of its own on
  `_FmBase` beside the RDS one, and attaches only on a narrow FM channel —
  which is what keeps it off broadcast FM, where it would find nothing.

  `ui/widgets/pagerlog.py` is a panel under the waterfall that stays hidden
  until a sync codeword has actually been seen, so the moment it appears is
  itself the finding. `scan/bandplan/us.yaml` gains the 929–932 MHz paging
  band as a scan target.

  Two things it deliberately does not do, both the RDS rule again. It corrects
  one bit rather than the two BCH(31,21) can manage, because a mis-corrected
  address codeword is somebody's message shown against somebody else's pager
  number. And it reports a page with no message as a beep rather than as an
  empty string, because that is a real thing pagers do.

  **Heard off air on 2026-09-10, on 152.007394 MHz.** The 929–932 MHz band
  it was written for turned out to be FLEX; see the next entry and
  **Amendment 23**.
- **FLEX** → the pager protocol the 929–932 MHz networks actually run.

  **Status: complete; 6400/4 verified on air, the other three modes against
  synthetic frames only.** `decode/flex.py` hunts for the four sync words at
  1600 bps, refines the anchor by correlating the known sync bits, slices a
  whole 1.76 s frame at two or four levels with the inner/outer line taken
  from the sync word, de-interleaves by a reshape, checks every codeword
  with the BCH(31,21) it shares with POCSAG, and walks each phase's block
  information word, address field and vector field to the messages —
  which it reassembles across frames and reports with an honest ellipsis
  when the rest never comes.

  `decode/pager.py` is how it reaches the app: one object on the
  demodulator's data slot that runs POCSAG and FLEX together and reports
  whichever found its sync word. `ui/widgets/pagerlog.py` shows both kinds
  of page in one list, names the protocol on the status line, and at Expert
  says on each row which protocol carried it and — for FLEX — which frame of
  which cycle. The Learn tab gains articles for FLEX and for pager messages
  as a whole.

  It needs the gapless stream HD Radio needs, for the same reason, and it
  earns it by reading a frame rather than being handed it on attach - see
  **Amendment 23** for the measurement either way.

  **What has not been tested: the window on a live FLEX channel.** The
  engine's own path has read real frames live; the panel has shown a FLEX
  page only offscreen. See **Amendment 23**.
- Favourites, recently played, session history.

  **Status: complete, 2026-08-29.** `core/history.py` records where the radio
  has been — a dwell gate so that tuning across a band is not mistaken for
  listening to it, a recent list persisted to `history.json`, and this
  session's trail behind a Back button. `Bookmark` gains a `favourite` flag,
  so a favourite is the saved entry marked rather than a second record of the
  same station. The listening screen gains a Recently played section at
  **Simple**, where nothing else is: a beginner who tunes away from something
  they were enjoying previously had no way back to it. Findings are in
  **Amendment 12**.

  This first shipped with a strip of favourite and recently-played chips above
  the band buttons on Discover as well (`ui/widgets/quicktune.py`). It was
  removed on 2026-08-29: Discover had grown band chips, a scan row, type chips
  and a status line above the list it exists to show, and the one thing on that
  screen a beginner does not need is a second route to a station they have
  already found. The route that stays is the one on the screen where somebody
  is actually listening.
- Stepping through what was found, from the listening screen.

  **Status: complete, 2026-08-29.** Buttons either side of the frequency
  readout walk the Discover list without going back to it — `results.neighbour`
  against the list *as displayed*, so the order the user chose is the order
  they step in and a kind they have hidden is a kind they skip. It wraps, the
  way a car radio's seek does, and a dial that is nowhere in the list enters it
  from whichever end was pressed. Available at **Simple**, the same argument as
  Recently played: Simple has no mode control and no bandwidth, so a beginner
  handed a list of eleven stations should not have to visit the other screen
  eleven times to hear them.

  Two things it deliberately does not do. It does not record a frequency the
  dial merely passed through, and it does not count time spent on another
  screen — a station left playing behind Discover accrues nothing, because
  "played" means somebody was listening.

### Phase 5 — Packaging

> **Amendment 17 replaces the third bullet and demotes the first.** The
> SmartScreen prompt this was written for has been superseded by Smart App
> Control, which blocks an unsigned build outright with no way past the
> dialog. The supported route is now to clone the repository and run
> `py tools/setup.py`. The PyInstaller build is built, checked as far as it
> can be without starting it, and unverified.

- PyInstaller **one-folder** (`--onedir`, not `--onefile`: faster startup, far fewer AV false positives).
- Bundle blog-fork V1.4.0 x64 `rtlsdr.dll`, `libusb-1.0.dll`, `pthreadVC2.dll`, `msvcr100.dll` into `_internal/drivers/`.
- Ship a README noting the unsigned-binary SmartScreen warning and the "More info → Run anyway" path.
- The README credits Natural Earth for the map data (public domain, so this
  is courtesy rather than obligation) and states nrsc5's GPL-3 licence and
  the process boundary that keeps it off the rest of the application.

## Verification

**Without hardware** — `tests/synth.py` generates known IQ, which makes almost the whole DSP and scan stack testable:
- Synthesise WFM/NFM/AM/SSB at a known offset with a known audio tone → assert the demodulator recovers the tone frequency within 1 Hz and hits a target SNR.
- Plant N signals at known frequencies in synthetic wideband noise → assert the detector finds exactly N at the right centres and bandwidths, and that a pure-noise input yields zero detections.
- Feed synthetic signals with known characteristics through the classifier → assert correct labels.
- AGC, squelch, and noise blanker: assert bounded output level and no ringing on step inputs.
- Ring buffer: assert no data loss and correct wraparound under simulated overrun.

**With hardware** — a manual checklist script:
1. `python -m bettersdr.core.device --info` prints `Tuner: R828D`.
2. Scan 88–108; compare the result list against a known local station list.
3. Listen to the strongest station for 10 minutes; assert zero audio underruns logged.
4. Scan 118–137 with an antenna outdoors; confirm airband detections appear only when aircraft are transmitting.
5. Tune 1.0 MHz (HF, exercises the upconverter path) and confirm AM broadcast audio.
6. Full 24–1766 MHz sweep completes without a device timeout.
7. Waterfall runs at 30 fps at 4096-point FFT with no GUI stutter while audio plays.
8. Open the Aircraft screen, press Listen for aircraft, and confirm the list
   fills in with callsigns and altitudes; then leave the screen and confirm
   the station that was playing comes back at its own gain, in stereo, with
   its RDS name - the hand-back is the half that breaks.

## Risks

| Risk | Mitigation |
|---|---|
| Wrong `rtlsdr.dll` gets loaded | Bundle the blog fork, load by absolute path, verify `set_dithering` exists at startup |
| Audio dropouts from GIL contention | Reader thread does only `read_sync` + memcpy; jitter buffer absorbs scheduling jitter; all DSP vectorised, no Python loops per sample |
| Waterfall rendering cost at high FFT sizes | Rolling-index ring instead of array shifts; row averaging decouples display rate from FFT rate; drop frames rather than queue |
| Classifier mislabels and erodes trust | Persistence gate, confidence shown honestly, `Unknown signal` is a valid and non-embarrassing answer |
| Full-spectrum sweep feels slow (~50 s) | Band-targeted scans are sub-second and are the default; full sweep is opt-in with a progress bar |
| Feature parity balloons scope | Parity is Phase 3, after the differentiator ships; the checklist above is the fixed definition of done |
| Python 3.14 wheel gaps | Verified available: PySide6 6.11.2, NumPy 2.5.2, SciPy 1.18.1, pyqtgraph 0.14.0, sounddevice 0.5.6 |

## First steps on approval

1. Plug in the dongle, leave it on the stock Windows driver, and confirm what Windows binds it to — that's the Driver Doctor's starting-state fixture.
2. `git init`, scaffold the tree, `pyproject.toml`, venv + deps.
3. Download blog driver release V1.4.0 x64 into `drivers/win-x64/`.
4. Build `core/native.py` + `core/device.py` and get `--info` reporting `R828D`.

---

# Amendment 1 — Built-in driver installation (2026-08-27)

## Why

The original plan sent the user to Zadig with a step-by-step walkthrough. That
is still a big improvement on the status quo, but it leaves a third-party tool,
a dropdown with a wrong option that silently fails (Interface 1), and a manual
step between "plugged in" and "working". For an app whose entire premise is
removing setup friction, that is the wrong place to stop.

## Decision

Bundle **`wdi-simple.exe`** from libwdi and drive the driver installation from
inside BetterSDR. libwdi is the library Zadig itself is built on, and
`wdi-simple` is its reference command-line front end, explicitly intended for
embedding in application installers.

The invocation we need:

```
wdi-simple.exe --vid 0x0bda --pid 0x2838 --iid 0 --type 0 \
               --name "RTL-SDR (BetterSDR)" --progressbar
```

- `--type 0` selects WinUSB, the in-box Microsoft driver.
- `--iid 0` targets interface 0 of the composite device. This is the option
  users get wrong by hand, and hard-coding it removes that failure entirely.
- libwdi generates the INF, builds and self-signs a catalog, installs the
  certificate, and calls the driver-install API — the same work Zadig does.

## What this actually achieves

**The UAC prompt cannot be removed.** Installing a device driver is a
privileged operation on Windows; any approach that claims otherwise is either
wrong or doing something we should not ship. So the honest target is:

> plug in → app detects "no driver" → one button → UAC prompt → ~10 seconds → done

That is not literally zero-click, but it removes: finding and downloading
Zadig, knowing to enable *List All Devices*, choosing between two
identical-looking interfaces, and knowing which target driver to pick. In
practice it turns the single largest source of beginner failure into one
consent dialog.

## Design

New module `bettersdr/core/installer.py`, pure logic like `doctor.py`:

- `is_available()` — is the bundled helper present in this build?
- `install(interface=0)` — launch elevated via `ShellExecuteExW` with the
  `runas` verb, wait for exit, map the exit code to a result enum.
- Result states: `SUCCESS`, `DECLINED` (user dismissed UAC), `FAILED`,
  `UNAVAILABLE`.
- Never runs implicitly. The wizard asks first and explains what will happen.

Wizard flow becomes:

1. `doctor.diagnose()` reports `NO_DRIVER` / `DVB_T_DRIVER`.
2. Offer **"Set up my dongle"**, with a plain-English note that Windows will
   ask for permission and that this stops the dongle working as a TV tuner.
3. Run the installer, show progress, re-run `diagnose()` to confirm.
4. On `DECLINED` or `FAILED`, fall back to the existing manual Zadig
   walkthrough in `doctor.py`. **That walkthrough is not wasted work — it
   becomes the escape hatch**, and it is what a user with locked-down
   machine policy will need.

`drivers/win-x64/` gains `wdi-simple.exe` alongside the three DLLs.

## Risks

| Risk | Assessment |
|---|---|
| **Antivirus false positives** | An unsigned executable that installs a self-signed certificate and rebinds a USB driver matches malware heuristics closely. This is the most serious risk and it applies to the whole portable-exe distribution, not just this feature. It strengthens the case for eventually buying a code-signing certificate. |
| **Build dependency** | No reliably maintained prebuilt x64 `wdi-simple.exe` was found; we likely have to compile libwdi once (MSVC). Mitigate by committing the built binary to `drivers/win-x64/` exactly as we did with `rtlsdr.dll`, so the toolchain is not a per-developer requirement. |
| **Composite-device quirks** | libwdi issue #206 reports `wdi-simple` failing to bind WinUSB on composite devices in some configurations. Our dongle *is* composite. Needs real-hardware verification before it can be relied on, with the Zadig path staying available. |
| **Licensing** | libwdi is LGPL v3. We invoke it as a separate process, so there is no linking obligation. Ship the license text and a source offer. |
| **Corporate/locked-down machines** | Driver installation may be blocked by policy regardless. The manual fallback and a clear error message cover this. |

## Sequencing

This lands in **Phase 0**, since it is part of first-run and the diagnosis code
it builds on already exists. The manual Zadig walkthrough stays in place
throughout as the fallback path.

---

# Amendment 2 — Phase 1 audio findings (2026-08-27)

Phase 0 is complete: WinUSB is bound to interface 0, the tuner reports `R828D`,
and FM demodulates to clean audio. The audio half of Phase 1 is built and
verified on air. Three findings changed the design and are worth recording,
because none of them are visible in a test that only checks DSP correctness.

## Reading and demodulating on one thread loses 11% of the samples

Measured on a V4: a bare read loop sustains 99.5% of real time, and
interleaving WFM demodulation into that same loop drops it to 89%. While DSP
runs there is no USB transfer in flight, and the dongle's output is simply
lost — there is no back-pressure on a radio.

This validates the planned three-thread split, but it also means the split is
not an optimisation to defer. `core/reader.py` and `core/ringbuffer.py` were
built as part of the audio work rather than alongside the GUI.

## Read block size matters far more than expected

Capture percentage against block size, 10 s each:

| Block | Captured |
|---|---|
| 16 KB | 99.49% |
| 64 KB | 99.72% |
| 256 KB | 100% |

The original note that "16384 is the practical block size" holds for latency,
not for throughput. `Reader` now defaults to **128 KB**. The failure mode is
nasty: a 99.8% capture rate reports zero ring overruns and zero device errors,
and shows up only as audio underruns accumulating over minutes.

## Buffering cannot fix a clock mismatch

The dongle and the sound card are timed by separate crystals, so any residual
rate difference empties the jitter buffer eventually — a 0.2% shortfall drains
150 ms in about 75 seconds. `audio/output.py` therefore uses buffer depth as a
control signal and resamples each block by at most 0.5%, which is under a tenth
of a semitone and inaudible.

This is worth keeping in mind for Phase 3 recording: a WAV written from this
stream is very slightly rate-corrected. Raw IQ capture must be taken from the
ring buffer, ahead of the audio path, not from it.

## Consequence for Phase 2

`dsp/psd.py` was written to serve both the display and the scanner, in
calibrated dBFS that does not move with FFT size or window. The detector and
the waterfall must keep sharing it, so that a detection threshold always means
the same thing as the picture the user is looking at.

---

# Amendment 3 — HD Radio (NRSC-5) (2026-08-27)

## Why this is in scope

Standalone HD Radio receivers are scarce and expensive outside of cars, which
makes a $30 dongle plus software a genuine replacement for a $200 box. More
importantly it fits the product thesis exactly: HD stations carry **HD2/HD3/HD4
subchannels**, entire programs that exist only digitally. "There is a whole
second station hiding inside the one you are listening to" is the discovery
pitch delivered literally.

The metadata is also richer than RDS — station name, song title, artist, and
album art via the Station Information Service.

## What the air actually looks like here

Measured on this machine, 88–108 MHz, the eight strongest stations. Six show
unambiguous hybrid IBOC; two (93.3, 106.1) show one clear sideband and one
marginal, so the real count is probably seven or eight.

Spectrum of 94.9 MHz relative to its own peak:

```
     -180 kHz   -19.1 dB   <- IBOC        +140 kHz   -17.2 dB   <- IBOC
     -160 kHz   -19.4 dB   <- IBOC        +160 kHz   -16.8 dB   <- IBOC
     -140 kHz   -20.4 dB   <- IBOC        +180 kHz   -16.9 dB   <- IBOC
     -120 kHz   -31.7 dB                  +200 kHz   -21.2 dB
     -220 kHz   -39.0 dB  (noise floor)   +220 kHz   -38.3 dB  (noise floor)
```

Flat plateaus roughly 130–200 kHz either side of the analog carrier, about
14 dB below it, standing **20 dB clear of the noise floor**, dropping back to
noise beyond 220 kHz. Flatness across the plateau measured 0.7 dB standard
deviation — that is OFDM, not an FM skirt. There is ample signal margin here;
this is not a fringe-reception proposition on this antenna.

## The job splits in two, and the halves are not comparable

### Detection — cheap, ships in Phase 2

Measuring the shoulders needs nothing that `dsp/psd.py` does not already
provide: mean power in the 129–198 kHz sidebands, compared against the noise
floor beyond 240 kHz, requiring both sides present and flat. It lands in
`dsp/features.py` as one more classifier feature.

It is also *explainable*, which is the whole reason the classifier is
rule-based: "flat digital shoulders 130–200 kHz out, 14 dB below the analog
carrier → this station also broadcasts HD Radio."

**Detection is implemented.** See `dsp/features.py:detect_hd_radio`.

### Decoding — Phase 4, and one piece cannot be written from spec

| Stage | Difficulty |
|---|---|
| Retune to 1,488,375 S/s | Trivial |
| OFDM sync + FFT (4096-point, 363.4 Hz spacing) | Moderate |
| Differential QPSK demod | Moderate |
| Deinterleave (long block — why HD takes seconds to lock) | Moderate |
| Viterbi FEC decode | Moderate, and slow in NumPy |
| Layer 2 framing / PDU extraction | Tedious |
| **HDC audio codec** | **Not writable from spec** |

HDC is Xperi's proprietary codec. It is HE-AAC-derived but has no public
specification, so there is no clean-room path to it. The open-source answer is
**nrsc5**, which carries a decoder built on a modified faad2.

## Decision: wrap nrsc5 as a separate process

Do not reimplement NRSC-5. Pipe IQ to `nrsc5` running as a child process.

That one choice buys three things: it sidesteps the codec problem entirely, it
keeps a C decoder crash out of the Python process, and it keeps a clean
licensing boundary — nrsc5 inherits faad2's GPL lineage, which would otherwise
dictate terms for the whole bundled app. **Verify the licence before
committing to any tighter coupling.**

It fits the existing architecture well. The reader thread already owns the
device and writes `uint8` IQ into a ring buffer; HD mode adds a second consumer
of that ring alongside the demodulator, rather than a second device owner.

> **Amendment 10 corrects the last clause.** It is not a second consumer
> alongside the demodulator: at 1,488,375 S/s there *is* no demodulator, so an
> HD session replaces the analog path rather than running beside it. The
> reader also turned out to need a second reading mode - `read_sync` does not
> deliver a stream an OFDM receiver can decode.

## Two constraints to design around

- **1,488,375 S/s is mandatory**, and `1488375 / 48000 = 31.0078` — not a whole
  multiple, so HD cannot go through the `demod.py` skeleton, which requires an
  integer ratio by design. It needs its own path. Not a problem, but not a
  reuse either.
- HD mode therefore **retunes the device**, so sweeping and decoding HD cannot
  happen at once. Listening still gets ±744 kHz of spectrum, which is plenty to
  show the station and both its sidebands.

## Sequencing

- **Phase 2** — detection and labelling in the discovery list. Done.
- **Phase 4** — decoding, next to RDS. Note that HD supersedes RDS *for HD
  stations only*; RDS still matters for the majority that do not carry it.

---

# Amendment 4 — Phase 1 UI findings (2026-08-27)

## The GUI needed a third component the plan did not name

The plan describes three threads but gives the DSP thread no home. It ended up
in **`core/engine.py`**, deliberately outside `ui/`, so that `listen.py` still
proves the audio path with no Qt loaded at all. `ui/listen_view.py` is a view
onto the engine: it owns no threads, touches no device, and reads a single-slot
mailbox on a timer.

`choose_gain` also moved out of `listen.py` into **`core/frontend.py`**. Three
callers now need the same answer, and a scanner measuring the band at a
different gain from the display would make "the app found a signal I cannot
see" possible - the exact failure `dsp/psd.py` is shared to prevent.

## Stacked panes must share an axis width

The spectrum reserves ~52 px on the left for its dBFS labels; the waterfall and
ribbon originally did not, so all three were misaligned by that much - every
frequency read a few hundred kHz wrong. Fixed with a shared `AXIS_WIDTH` and a
`BlankAxis` that reserves the space without drawing. Worth stating plainly
because it is invisible in code review and obvious in a screenshot.

## The band plan had to arrive early

The plan puts `scan/bandplan/us.yaml` in Phase 2, but Phase 1's spectrum
specifies a band-plan ribbon, so the data file came forward. It immediately
earned a second job: **tuning into a new band now adopts that band's mode and
bandwidth**.

That is not a nicety. Tuned to the airband, the app was demodulating an AM
transmission as wideband FM - silence - and in Simple mode there is no mode
control to fix it with. The plan's line "classification drives demod
automatically" turns out to be load-bearing well before the classifier exists.
Applied only on a *change* of band, so a deliberate choice survives retuning.

## HD Radio detection is visible in the ordinary display

No extra work was needed to make the Amendment 3 detector user-facing: an "HD"
badge next to the band name, checked once a second. The sidebands are also
plainly visible in the waterfall as flat bars flanking each analog carrier, so
the picture and the label agree - which is the whole reason the detector reads
the same PSD the display draws.

## Verified on hardware

FM broadcast, NOAA weather radio and airband, at all three levels: zero audio
underruns, zero ring overruns, 4096-bin spectrum at 30 Hz with the waterfall
scrolling, auto gain, auto mode, and the HD badge correctly lit on 94.9 and
dark on 162.55.


---

# Amendment 5 — Phase 2 findings (2026-08-27)

Phase 2 is built and verified against live air. The shape the plan described —
sweep, detect, classify, list — survived contact with a real band unchanged.
What did not survive was several of the *numbers*, and one of the features.
Every correction below came from pointing the finished scanner at the sky and
disbelieving the answer.

The antenna for all of this was **indoors, about three feet from an exterior
wall**. That is worth stating because two findings only make sense in that
light, and because it is closer to what a beginner's first setup will look
like than a roof-mounted dipole would be.

## The detector found a bug in Phase 1's spectrum

The first synthetic sweep reported a signal at exactly the tuned frequency of
every step. It was not a detector fault: `psd.Spectrum` removed DC by
subtracting each frame's plain mean, which nulls the *unwindowed* sum rather
than bin 0. A strong signal off centre leaks into that mean, so subtracting it
writes the leakage back as a genuine three-bin spike at DC — measured 25 dB
above the noise floor with one FM station 37 kHz away.

Subtracting the window-weighted mean instead nulls the bin exactly and leaves
its neighbours alone. This had been shipping in the spectrum display since
Phase 1 and was invisible there: on real hardware the dongle's own DC offset is
larger than the artefact, so removal still looked like a clear improvement.

**It took something that reads the spectrum numerically to notice.** A display
is judged by eye, and the eye forgives a small spike in the middle where
everyone knows there is a DC spike anyway.

## The overlap does not cover the DC blind spot

Removing DC blanks the centre bin, which means every step is blind at its own
centre. The 25% overlap does not rescue it: with 1.8 MHz of usable tile per
step, a signal at one step's centre is 1.8 MHz from its neighbours, outside
their 2.4 MHz windows entirely. Only one step ever sees it, and that step
deletes it.

The fix is to keep the tile boundaries where they are and park the *tuner* 37
kHz away from each tile centre. The dead bin then lands on a frequency that is
not a channel on any raster in the band plan — 5, 10, 12.5, 25 or 200 kHz —
while the tile stays comfortably inside the window. A transmitter on a
non-standard frequency can still fall in the notch, which is why the offset is
a named constant with an argument attached rather than an accident.

## Rule-based classification works, but two of the rules were wrong

The plan's four features were carrier ratio, envelope variance, spectral
flatness and occupied bandwidth. Three survive. Envelope variance was dropped
before it was written: it needs time-domain IQ per detection, and the sweep has
only a PSD per step. The band plan turned out to carry enough prior knowledge
that it was not missed.

**Spectral flatness cannot separate analog FM from digital.** Synthetic
tone-modulated FM measures about 0.45 and OFDM about 0.94, which made a
threshold of 0.6 look generous. Real FM carrying music measures 0.7 to 0.9 —
programme material spreads energy as smoothly as noise does — so the app
confidently labelled most of the local dial digital. The synthetic signal was
misleading precisely because a single tone gives FM a line spectrum that real
audio never has.

Flatness now only decides where nothing is allocated, and the shape clause says
only what a power spectrum can support: whether there is a carrier, and whether
the power is spread out. What actually identifies a digital signal in a known
band is *where* the flat energy sits, which is what the HD sideband test
already does properly.

**This is the general lesson of the phase.** A synthetic signal tests the
arithmetic. It does not test the assumption, because it was built from the same
assumption.

## Occupied bandwidth is not measurable in one dwell

A 50 ms dwell measures a signal's *instantaneous* width. For anything carrying
speech or music that is not its bandwidth: an FM station caught between phrases
collapses to a bare carrier, and 98.1 MHz measured 11 kHz wide at 51 dB SNR —
strong, narrow, and duly reported as an anomaly rather than as the local
station it is.

Occupied bandwidth is bounded from below by modulation but not from above, so
the sweeper keeps the *widest* view of each channel across the passes it is
already making. That fixes the reporting and, as a side effect, supplies the
one thing that distinguishes a real station from a spur on a single spectrum:
**a station widens when somebody talks, and a spur never does.**

## The airband is full of things that are not aircraft

With the aerial indoors, a scan of 118–137 MHz found 83 signals: stable, 2 kHz
wide, 18–31 dB above the floor, surviving every persistence pass. They are real
RF — switching supplies, LED drivers, the dongle's own clock — and they sit on
25 kHz channels because the raster covers the whole band.

Tightening the persistence gate barely touched them, which was the useful
result: it falsified the assumption that they were noise. A gate that requires
two sightings in three passes rejects things that move, and these do not move.

So the classifier no longer lets a band match override an obvious shape. A bare
carrier a fraction of its channel wide, with all its power in one bin, is
labelled **"Unmodulated carrier"** and described as probable interference,
whatever is allocated there. The band still supplies the mode and bandwidth, so
Listen does something sensible. Reporting 83 aeroplanes over an empty sky would
have been the single most trust-destroying thing the app could do.

The persistence tolerance was wrong too, separately: at 586 Hz per bin, 25 kHz
is an 85-bin window, wide enough that noise peaks pair up with *each other*
across passes. Four kilohertz is the right number for matching a signal to
itself; 25 kHz remains right for merging one signal seen by two overlapping
steps. They had been the same constant, and were two different questions.

## Channel rasters are per-band data

`Band.snap` derived the first channel as half a raster in from the band edge.
That is right for US FM broadcast and wrong for most of the rest, and it put
the NOAA weather station on 162.550 MHz on screen as 162.537 MHz — a wrong
number in the one place the app is meant to be authoritative. NOAA channels
start at the band edge, US AM starts at 540 kHz with the band edge 10 kHz
below, marine VHF counts from 156.025.

`raster_base_hz` is now explicit data, and every raster in the plan is tested
against a frequency that genuinely exists.

## What the scanner ended up needing from the UI

Two things the plan did not name.

**One channel is one entry, decided after snapping.** Two detections either
side of a station's dip are 40 kHz apart — outside the merge tolerance — and
both are 100.1 MHz. Deduplicating on the snapped frequency is what makes them
one line. Keying on the frequency *and* the label is a trap: one transmitter
classifies differently from pass to pass, so 90.3 MHz appeared twice, once
correctly and once as interference.

**Strongest first, like a Wi-Fi picker.** Frequency order reads naturally on a
clean band and buries the real stations in a dirty one.

## Verified on hardware

Antenna indoors, three feet from an exterior wall.

- **FM broadcast 88–108 MHz** — 12 steps, three passes, **5.1 s**. 38–42
  stations, every one of them on a real odd-tenth channel, measured centres
  within a few kHz of the snapped frequency. HD correctly flagged on 94.9,
  88.5, 96.5, 90.3 and 101.5.
- **Weather Radio 162.4–162.55 MHz** — one step, 0.7 s. Both nearby NOAA
  transmitters found on 162.550 and 162.475; the third, audible only as a
  carrier, honestly reported as one.
- **Airband 118–137 MHz** — 83 carriers, none claiming to be aircraft.
- **A quiet synthetic band produces zero entries**, which is the other half of
  the acceptance criterion and the easier half to lose.
- **Scan, then Listen** — clicking a card switches to the listening view tuned
  to 94.9 MHz in WFM at 200 kHz, HD badge lit, **zero audio underruns and zero
  ring overruns**.

Phase 2's stated done-when was "a cold scan of the FM band lists real stations
at correct frequencies with no phantom entries, and clicking any card produces
audio". That is met.

---

# Amendment 6 — Phase 3 findings (2026-08-28)

Four decisions changed shape once the parity work met real hardware. None of
them are visible in a test that only checks that a control does something.

## The demodulator had to give up the end of the audio path

An AGC placed behind a fixed attenuator spends its range undoing it, and one
placed behind a limiter cannot recover anything the limiter has already
flattened. Both were true of `Demodulator.process`, which applied volume and
then clipped.

So the engine now builds every demodulator at unity with the limiter off, and
`dsp/chain.AudioChain` owns the tail: noise reduction, the audio band-pass,
the AGC, then volume, then the clip. Verified off air - at volume 0.5 the
audio measured -6.8 dBFS and at 0.1 it measured -21.9, exactly the 14 dB
apart the setting implies, with the AGC in circuit.

`listen.py` still uses the demodulator's own volume, which is why this is a
flag rather than a removal: the Phase 1 acceptance test has to keep working
with no engine at all.

## IF noise reduction belongs at the IF, and that has a price

Spectral subtraction on the raw 2.4 MS/s stream costs **33% of one core**.
After the channel filter, at a 240 kHz IF, the same stage costs about **3%**.
The cost barely moves with FFT size, because it is per-sample work rather than
per-transform, so there is no way to buy it back by making the transform
bigger.

That forced a hook inside the demodulator - `Demodulator._front` - and the
hook has to carry a remainder, because an overlap-add stage returns whole hops
and the audio decimator after it insists on a multiple of its own factor. It
also turned out to be the acoustically correct place: noise outside the
channel is about to be thrown away regardless.

The general lesson is the one from Phase 2 in a new place: **a time constant
stated per frame means something different at every rate**. 187 frames a
second at 48 kHz against 9,375 at 2.4 MS/s, so a noise tracker allowed to
climb "0.4 dB per frame" climbs fifty times faster on the wide window and
simply follows the signal.

## The calibration assistant had to learn to refuse

The obvious design - tune to a strong broadcast station, measure where its
carrier lands - produces a confident number from noise. A wideband FM station
has no carrier to speak of: its energy is spread over 150 kHz and the
strongest bin wanders with the programme. Six consecutive readings at
94.9 MHz had a standard deviation of **1814 Hz**, which is 19 ppm.

The same six readings against NOAA weather radio at 162.55 MHz spread by
**11.5 Hz**, or 0.07 ppm. So the assistant measures the capture in four
segments, reports the median, and refuses to answer when the segments disagree
by more than 1 ppm of the carrier — and the dialog asks for a weather-radio or
AM carrier and says in as many words that an FM music station will not work.

The sign was settled by experiment rather than by argument, because it depends
on librtlsdr's internals: forcing +50 ppm moved the measured offset by
+8246 Hz at 162.55 MHz, against the +8128 Hz that +50 ppm of that frequency
comes to. Planting +20 ppm and −15 ppm and running the assistant recovered to
within 35 Hz in one step from both directions.

Worth knowing for expectations: **this dongle is already accurate to
0.24 ppm**, because the V4 has a TCXO. The assistant correctly reports 0 ppm
on it. The feature earns its place on V3s and clones.

## The control column outgrew a form layout

Phase 3 takes the listening screen from eight controls to about seventy-five
at Expert, which is more than fits on a laptop. `ui/widgets/panel.py` groups
them under headings in a scroll area, and a section hides itself when every
row under it belongs to a higher level — otherwise Simple mode is a screen of
headings with nothing beneath them, which reads as an app that has broken
rather than one being quiet. Measured at 3 rows under 1 heading in Simple, 27
under 5 in Standard, 75 under 8 in Expert.

The `QScrollArea` viewport rule from Phase 2 applies here too and is repeated
in that module: a stylesheet on the viewport drags every descendant through
the stylesheet style, and `QLabel` is a `QFrame`, so every label starts
painting a border it never asked for.

## Verified on hardware, 2026-08-28

One session, FM broadcast to the AM band and back, then a full band scan:

| | |
|---|---|
| Volume 0.5 → 0.1 | −6.8 → −21.9 dBFS (14 dB, as asked) |
| Mute | exact silence, not a small number |
| FFT size changed live | 4096 → 1024 bins, no gap in the audio |
| Hop to 710 kHz | gain re-measured 3.7 → 29.7 dB, window 2.4 MS/s → 240 kS/s |
| Back to 94.9 MHz | gain 29.7 → 3.7 dB |
| Scan of 88–108 MHz | 39 signals in 5.0 s |
| Recording | 3.0 s audio and IQ, 4.8 MB/s for IQ exactly as documented |
| **Underruns and ring overruns, whole session** | **0 and 0** |

---

# Amendment 7 — RDS, and a clock that was not where it said it was (2026-08-28)

## The premise the design started from was wrong

The plan for the subcarrier was to lock 57 kHz to the third harmonic of the
19 kHz stereo pilot, the way the standard says a transmitter builds it. That
was dropped early for a good reason — it would tie RDS to stereo and lose it
on mono stations that carry it perfectly well — and replaced with a
free-running oscillator, on the argument that the multiplex comes out of an FM
discriminator and so is timed by the dongle's TCXO, which is good to 0.24 ppm.
0.24 ppm of 57 kHz is 0.014 Hz. Nothing to track.

That argument is wrong, and the measurement says so: the ratio between the
station's baseband and ours is **98 ppm**. Not the dongle's crystal — the
whole path, sample rate included. On the subcarrier that is 5.6 Hz, which
rotates the constellation 28 degrees across a single DSP block, and on the
symbol clock it is a whole symbol every eight seconds.

The symptom was diagnostic in hindsight. Block quality sat at 0.78 and got
*worse* as the DSP block grew — 0.59 at 16 KB — which is the signature of a
per-block estimate being asked to stand in for something that moves within the
block. Tracking a rate alongside the phase, in both the timing loop and the
carrier loop, took the same recording from 0.78 to 0.97 and made block size
stop mattering at all. This is the "anything sized for 2.4 MS/s is a latent
bug" rule wearing a different hat: a constant that is only right at one block
size is the same defect whichever end of the chain it sits at.

## An early-late timing detector cannot lock biphase

It was the first thing tried and it produced 19% bit errors while the same
signal decoded perfectly at a fixed sampling phase — which is how the timing
loop, rather than the demodulator, was identified as the fault. The reason is
structural: a biphase symbol correlates almost as strongly against its own
inverse half a symbol away, so the detector has two stable points and only one
of them is the symbol.

What replaced it measures the criterion directly — the matched filter read at
sixteen positions across the symbol, take the largest, refine with a parabola
through its neighbours. One maximum by construction, and the peak stands out
by four to seven times over the sixteen symbols one block holds.

## What a station calls itself is not what it sends

Two separate lessons, both from the same field:

- 94.9 MHz alternates `" on KUOW"` and `"NPR's He"` — it scrolls a programme
  title through the eight characters meant for a name. Confirming each
  character position separately, which sounds equivalent to confirming the
  frame, mixes neighbouring frames and yields `"ren KUow"`. Frames are
  accepted whole and in order; a name is only treated as a name once two
  identical ones arrive, and otherwise the callsign wins. That also decides
  what a saved bookmark is called — `KUOW`, not `BBC News`.
- One corrupt block in a thousand passes its checkword, which over a minute of
  a weak station is a certainty. One of them put a Los Angeles callsign on
  102.5 MHz. The identifier now has to arrive twice running.

## The callsign is arithmetic, and stations disagree with it anyway

RBDS encodes most American callsigns as a base-26 number. KUOW (0x4652) and
KING (0x2678) both come out right. 102.5 MHz sends 0x137A, which decodes to
KBIG — exactly 0x4000 from the code its own callsign implies. That is the
station's data and not our arithmetic, and it is worth knowing that a small
minority of stations will be labelled with somebody else's call. Codes outside
the two arithmetic ranges get no callsign rather than a guess.

## Verified on hardware, 2026-08-28

Three local stations, indoor aerial, 12 s each:

| Station | PI | Callsign | Radio text | Block quality |
|---|---|---|---|---|
| 94.9 | 0x4652 | KUOW | "NPR's Here & Now on KUOW" | 0.97 |
| 98.1 | 0x2678 | KING | "Edward German, Theme and Six Diversions…" | 0.94 |
| 102.5 | 0x137A | KBIG | "Seattle's Rock" | 0.71 |

0 audio underruns and 0 ring overruns throughout. The offscreen GUI showed
`KUOW   News` in the header, `BBC Newshour on KUOW` beneath it, and saved a
bookmark named `KUOW`.

## Still open in Phase 4

- ~~**Stereo blend on a weak signal.**~~ Shipped on 2026-08-29. The penalty
  measured 15.4 dB rather than the 20 estimated here, and is the same at
  every signal level that decodes at all. `StereoDecoder` now fades the
  difference channel out between 20 dB and 11 dB of smoothed pilot margin and
  reports mono when it reaches the bottom. See **Amendment 13**.
- **Group 4A clock time, and alternate frequencies (0A blocks C/D).** Both are
  small additions to `RdsDecoder.update`.
- ~~**POCSAG off air.**~~ Heard on 152.007394 MHz on 2026-09-10. What
  replaced it: **FLEX through the app on a live channel** — the decoder has
  read real frames, the pager log has not yet shown one with a dongle
  attached. See **Amendment 23**.
  Favourites, recently played and session history shipped on 2026-08-29;
  what is left of them is listed in **Amendment 12**.
- ~~**A map for the aircraft screen.**~~ Shipped on 2026-08-29.
  `ui/widgets/planemap.py` draws the aircraft, their trails, a graticule, a
  scale bar and - since later the same day - the coastlines, lakes, state
  borders and cities of the United States, from 234 KB of public-domain
  Natural Earth vectors compiled into the package. Verified with real
  aircraft. What is left is a home position: the receiver does not know
  where it is, so there are no range rings and no bearings, and
  `_cpr_local` has no reference of its own either. See **Amendment 14**.
- **Aircraft heard while doing something else.** Tracking takes the radio
  over completely, which is honest but exclusive - a second dongle, or
  time-slicing against listening, is the only way round it and neither is
  worth doing yet.
- **RDS in the Discover list.** Not possible from a sweep — one group takes
  87.6 ms and a dwell is 50 ms — so it would need a second pass that parks on
  each candidate for a second or two. Worth doing, and a different feature
  from the sweep.

---

## Amendment 14 — A map with nothing under it (2026-08-29)

Positions were being decoded from the first day ADS-B shipped and shown as
two numbers on a card. Numbers are the wrong shape for a position: the whole
point of hearing six aircraft at once is the *arrangement* of them, which no
column of decimals will ever show.

### The thing this map does not have

Every map anybody has seen has a basemap under it, and the first version of
this one did not. A tile is a network request; a tile service is a dependency
that can go away, change its terms or want attribution, in an application
whose entire claim is that it works off a dongle and a laptop with nothing
else plugged in.

That argument turned out to be an argument against *tiles*, not against a
basemap - see the section at the end of this amendment, written the same day
after the size was actually measured. What it correctly rules out remains
ruled out: nothing is fetched while the app is running.

### The consequence, which is that there is no centre

The receiver does not know where it is. Nothing in ADS-B tells it, and asking
a beginner for their latitude before they can see anything is the
configuration screen this app exists to avoid. So the map has no fixed frame
of reference and frames itself on whatever it has heard.

That is honest and it works immediately, and it has two edges worth writing
down. A **single** aircraft has no extent at all, so fitting to the bounding
box divides by approximately nothing — hence `MIN_SPAN_NM`, a floor of six
miles across, which is about what a receiver hears when only one aircraft is
in range. And the fit has to stay **invertible**, so that a place on the
screen is a place on the earth: equirectangular about the centre of the view,
longitude squeezed by the cosine of the centre latitude. At Seattle's 47.6
degrees that squeeze is 0.674, and leaving it out draws a north-south airway
as a diagonal.

### Two smaller things, both the same shape

**A trail grows on a move, not on a frame.** An aircraft reports twice a
second and the screen refreshes five times a second, so appending on every
update is a list that grows without bound and draws a single point.
`update_trails` is a plain function tested without a window for the same
reason the colour maps are: what it gets wrong looks entirely normal for the
first minute and is wrong after ten.

**Longitude labels collide where latitude labels do not.** The graticule is
square in degrees, so its vertical lines are 1/cos(lat) closer together in
pixels than its horizontal ones — half as far again at this latitude — and a
spacing that reads comfortably down the side is a solid row of overlapping
text along the bottom. The lines are all drawn; only the labels are thinned.

### The basemap, added the same day

The objection above was to tiles. Asked what a *bundled* vector map would
cost, the honest answer needed a measurement rather than an intuition, so
the data was downloaded and encoded before anything was decided.

**The whole United States is 75,000 points.** Natural Earth at 1:10m,
clipped to the country, is 45,870 coastline points, 19,659 of lakes and
12,825 of state boundaries. Delta-encoded along each line as int16 steps on
an 11 metre grid and zlib'd, that is **234 KB including 482 cities with
their names and populations** - a fifth of the driver DLLs this repository
already commits on purpose, and 3.5% of the bundled nrsc5 binary. Against a
frozen build carrying PySide6, numpy and scipy it does not register. Size
was never the reason.

**Natural Earth rather than OpenStreetMap, and the reason is licensing.**
OSM data is ODbL: attribution on the map, and share-alike obligations on
anything derived from the database. Natural Earth is public domain, no
permission needed and no credit required - it is credited anyway. This
project already has one licensing boundary it has to be careful about, and
this is the version of that question that can simply be avoided.

**Steps rather than positions.** A coastline moves a few units at a time, so
storing steps makes the high byte of every int16 zero and that is what
compresses. Varints are 11 KB smaller (215 KB against 226) and were not
worth it: int16 decodes as `frombuffer` plus one `cumsum` per line, which is
**24 ms for the whole file**, once, at startup. The one thing it costs is
that a simplified border can be a single segment several degrees long, which
overflows an int16 - so the build puts points back into those.

**The obvious optimisation was the slow one.** The projection is affine, so
the tempting design is one path per layer built in degrees and a
`QTransform` per frame: build once, draw many. It measured **26 ms a frame
against 8**, because Qt then walks and clips the whole country's path every
time. Culling by bounding box in Python and rebuilding the path each frame
wins - and caching the *flattened* result against a window rounded outwards
to 0.05 degrees means the frame moving, which happens whenever an aircraft
does, costs nothing at all.

What is left of the cost is drawing: **4.3 ms at the widest view, 3 ms of it
antialiasing**, which at 5 Hz is 2% of a core and is worth paying. Building
the path from arrays is 0.17 ms; visiting the points from Python instead was
11.6 ms, which is what `pyqtgraph.functions.arrayToQPath` is there to avoid.

**A missing data file gives a plainer map, not an error.** The land is
decoration and must not be able to stop the aircraft being drawn - the same
rule as a corrupt settings file being replaced by defaults.

### What is left

**A home position.** It would buy range rings, a bearing to each aircraft, a
distance in the list, and a fixed frame that does not move when an aircraft
leaves — and it would give `_cpr_local` a reference of its own, which is
currently the aircraft's own last position and nothing else. It is a setting
and a marker, not a redesign. The basemap makes it less urgent than it was,
because a coastline answers "where am I" on its own.

**The map is only the United States.** A second region is a second `.bsm`
and a rebuild, exactly as a second band plan is a second YAML - but nothing
selects one yet, and an aircraft heard in Europe would be drawn over empty
space with a correct graticule around it.

**Panning and zooming.** The projection is invertible and the fit is one
function, so both are small; what stops it being obvious is that an
auto-framing map and a hand-driven one need different rules about when to
re-fit, and getting that wrong is a map that fights the mouse.

**Nothing is clickable.** Selecting an aircraft on the map and having its
card scroll into view is the natural next join between the two halves of the
screen.

---

## Amendment 13 — Blending to mono, and an asymmetry borrowed from the wrong place (2026-08-29)

FM stereo shipped in Phase 4 working and unqualified: lock on every local
station, 61 dB of separation on a synthetic broadcast. What it did not do was
notice that stereo is not always worth having. The difference channel sits at
23–53 kHz, where FM noise rises as the square of the frequency, so a fringe
station is *noisier* in stereo than in mono — and the receiver was choosing
stereo whenever a pilot was present, which on a distant station is exactly
when it should not.

### What the penalty actually is

Estimated at 20 dB in the Phase 4 plan; **measured at 15.4 dB**, by sweeping a
synthetic stereo broadcast through the real WFM demodulator with complex noise
added at the antenna. The number barely moves: 15.2 dB on a clean carrier,
15.5 dB at the FM threshold. It is a property of where the difference channel
sits, not of the station.

That has a consequence for how the blend can be decided. Comparing the noise
in the two channels always returns the same 15 dB, so it says nothing about
whether this particular station needs blending. What matters is the *absolute*
noise in the difference channel, and the pilot is the reference that measures
it: a 10% pilot is fixed by the standard, and the guard band immediately below
it is the same noise the difference channel is about to be built from. Over a
27 dB sweep the pilot-to-guard margin tracked the carrier-to-noise ratio to
within a couple of dB.

So the two thresholds are measured rather than chosen. At **20 dB** of margin
the difference channel is carrying about 12 dB of signal-to-noise and is
still worth its cost; by **11 dB** it is carrying none at all, the carrier
being at the FM threshold. Between them the weight is a straight line.

### The bug, which is the interesting part

The first version rode the margin down quickly and back slowly — the audio
AGC's attack and release, which is right there and wrong here. A single
block's margin swings several dB whatever the signal is doing, for the same
reason a single periodogram bin does, and an asymmetric smoother on a noisy
estimate does not average it: it parks at whichever extreme it reaches
faster. A **clean, noiseless** synthetic broadcast came out at **blend 0.70
and 12 dB of separation**, where it should have been 1.00 and 33.

The fix is to average the two powers symmetrically over half a second first,
and read the blend straight off the smoothed margin — 1.00 and 33.7 dB. The
fast path is not needed for the case it was there for: a signal that
genuinely collapses trips the lock's own hysteresis, which drops the
difference channel outright and is the honest answer to a station that has
gone away.

### Two smaller things

**The weight is a ramp across the block, not a number for it.** A gain that
steps between blocks is a click once per block — the same class of fault as a
filter that forgets its history — so each block ramps from the previous
weight to the new one. It short-circuits to a scalar 1.0 when both ends are
1.0, which is every block of a strong station, so blending costs nothing on
the signals that do not need it: 1.5 ms per second of radio when it is
working, none when it is not.

**Fully blended has to be reported as mono.** At weight 0 the two channels are
identical, and a lit STEREO badge over them is the receiver claiming something
it is not doing. The difference comes back as `None` — the same answer as no
pilot at all — and the audio returns to a single channel. The station is
still *locked*, which is a different question, and `pilot_db` still answers
it honestly.

### What is left

The blend is a whole-band weight. Real tuners also roll the *top* off the
difference channel first, because that is where its noise is worst, which
keeps some separation on a station this fades to mono. And it is a switch at
Expert rather than a slider: somebody who wants stereo on a fringe station can
have it, but cannot yet say where the fade should start.

---

## Amendment 8 — FM stereo, and three ways to get a suppressed carrier wrong (2026-08-28)

Stereo is the oldest subcarrier on the FM dial and by far the easiest to
believe you have working when you have not. Every failure below produces
audio. Most of them produce *good* audio.

### The three that matter

**A suppressed carrier has to be inferred, and the error is multiplicative.**
The transmitter sends L−R on a 38 kHz subcarrier it then removes, leaving only
a 19 kHz pilot to say where it was. Recover that phase 90° out and the
difference channel is multiplied by cos(90°) — it does not distort, it
vanishes, and what comes out is a clean mono broadcast. There is no artefact
to notice. `StereoDecoder` gets the phase by squaring an *analytic* pilot:
a complex bandpass keeps only positive frequencies, so squaring doubles the
frequency and carries the phase with it, with no oscillator to lock and no
loop to tune.

The sign of that square is not a detail. A sine's analytic form is −j·e^{jωt},
so squaring gives −e^{2jωt} and the imaginary part comes back as −sin(2ωt).
Left alone, every broadcast plays with its channels swapped — which measures
as *perfect* separation on any test that only asks how different the two
channels are. `test_the_channels_are_not_swapped` exists because the headline
test cannot see this at all.

**A filter's group delay on the pilot is a phase error, not a delay.** The
bandpass isolating the pilot has to reject audio at 15 kHz and the difference
channel at 23 kHz, which at a 240 kHz multiplex rate is 289 taps and 144
samples of delay. That is 0.6 ms — eleven cycles at 19 kHz, so the reference
would be at an essentially random phase, and the separation would wander with
the tuning. The fix is to hold the multiplex back by exactly the same 144
samples, which is why `process` returns the **sum as well as the difference**:
a caller that took only the difference and used its own undelayed sum would
put the two ears 0.6 ms apart. Making that impossible is worth more than the
convenience of a passive tap like the RDS receiver, and it is the one
structural difference between the two.

**A mono station is not silent at 19 kHz, it is noisy there.** Detecting a
pilot by asking whether anything is present sets a threshold against the noise
floor, which moves with the signal, the gain and the band. So the decision is
a *ratio*: pilot power against a guard band at 16.8 kHz, which is above the
audio and below the pilot and allocated to nothing on any station. Measured on
air, the gap is not delicate — five local stations read 13.8 to 27.6 dB and
the same measurement on a mono broadcast reads about 0.

### Measured

Synthetic broadcast, one channel carrying a 1 kHz tone and the other silent,
through the whole demodulator at 2.4 MS/s: **61 dB of separation**, and 25 dB
still under noise at 0.02 amplitude. Off air, indoors:

| Station | Signal | Pilot vs guard | L−R vs L+R | L/R correlation |
|---|---|---|---|---|
| 94.9 (KUOW, talk) | −1.4 dBFS | 27.6 dB | −27.9 dB | 0.997 |
| 98.1 (KING, classical) | −16.8 dBFS | 26.4 dB | −4.7 dB | 0.495 |
| 102.5 | — | 18.5 dB | −13.1 dB | 0.907 |
| 88.5 | −15.4 dBFS | 26.8 dB | −0.2 dB | 0.021 |
| 96.5 | −18.7 dBFS | 21.2 dB | −7.6 dB | 0.706 |

The correlation column is the interesting one, and it needed a second
measurement to interpret. 88.5 reads 0.021 — two channels sharing almost
nothing — which is either an unusually wide broadcast or the difference
channel being noise, and those look identical in a level measurement. The
separator is *shape*: programme material rolls off towards 15 kHz and noise
does not. Measured as the fall between the 0.3–3 kHz and 8–15 kHz bands, the
difference channel tilts 27.5 dB against the sum's 24.8 dB on 88.5 — steeper,
so it is programme. On 96.5, the weakest of the five, it is 18.6 against 24.3:
5.7 dB shallower, which is noise starting to show. That is the station a
stereo blend would eventually be for.

### What the audio path had to become

Stereo is the first thing in this app that is not one number per instant, and
the path from the demodulator to the sound card assumed it was throughout.
Rather than a parallel stereo path, every stage now takes a **frame axis**:

- `AudioSink` opens **two** channels whatever the radio is doing, and conforms
  each block on the way in — mono duplicated, stereo averaged if the device
  will only take one. The alternative, reopening the stream when the pilot
  comes and goes, would put a gap in the audio several times a minute on a
  marginal station. A device that refuses two channels falls back to one
  rather than failing to play at all.
- `ClockSync` stretches every channel onto the *same* grid. Resampling them
  independently — even to a length that rounds differently — is an image that
  wanders.
- `Squelch`, `BiquadState` and `Agc` count frames rather than samples and
  share one control signal across channels. `lfilter` defaults to the trailing
  axis, which on a `(frames, 2)` block filters the left channel against the
  right; and two independent gain riders are a stereo image that moves about,
  which is a far stranger fault than either channel being a decibel off.
- `AudioRecorder` takes a channel count, fixed when the header is written, and
  conforms every block to it. A station that drops its pilot mid-recording
  keeps the file it started rather than producing a WAV that changes channel
  count halfway — which is not a recoverable file, it is a burst of noise at
  double speed.

**Spectral noise reduction is the exception, and it says so.** It builds one
noise estimate and one gain mask per channel; run twice, the two estimates
diverge and pull the image apart. It is a tool for a weak, hissy, mono signal,
so `AudioChain` mixes down when it is on and `keeps_stereo` reports it. The
badge is lit from what actually reached the sound card rather than from the
pilot, so switching noise reduction on visibly turns stereo off instead of
leaving a badge that quietly stopped being true.

### Cost and verification

**20 ms per second of radio — 2.0% of a core** at 2.4 MS/s, on top of the
demodulator's 6.3%. On by default for the same reason as RDS: the difference
channel is right there in the multiplex, and a broadcast has been in stereo
since 1961.

Verified through the GUI against live air: the badge lights on 98.1 (with RDS
reading `KING` in the same header), goes out when the decoder is switched off
and comes back, stays out on NFM at 162.55 MHz, and lights again on 94.9. A
two-second recording wrote a genuine two-channel WAV. **1 audio underrun and
0 ring overruns** across the whole sequence, which included two mode changes,
a sample-rate change and a recording. The headless CLI still runs mono at
100.7% capture with 0 underruns.

---

## Amendment 9 — ADS-B in the app, and what "borrowing the radio" costs (2026-08-28)

The decoder was finished and tested against synthetic bursts a day before any
of this; wiring it in was expected to be plumbing. It was not, and the reason
is worth stating in one line: **aircraft tracking is the first feature in the
app that borrows the radio**, and the app had one existing borrower - the
sweeper - whose rules had never been written down.

### The shape of it

1090 MHz has nothing to listen to. Mode S is a 1 Mbit/s data burst, so there
is no demodulator, no audio, and no reason to keep the audio path running -
`_run` parks the sink for the whole session through the same expression that
parks it for a gain probe, so parking can never be started by one mechanism
and ended by the other. The receiver is fed the same block the demodulator
would have had, which is what the DSP thread already exists to hand out; the
spectrum keeps updating from it, so the screen shows the band being watched
rather than freezing.

That leaves the borrowing. `_begin_adsb` remembers the window, widens it,
parks the tuner at 1090 MHz and measures the gain there; `_end_adsb` puts the
window back, retunes, and measures again at the frequency being returned to.
Both are modelled on `_begin_scan` and `_end_scan`, deliberately, down to the
order of the steps.

### Three ways to get the giving back wrong

All three were found in one offscreen GUI session against real hardware, and
all three produced an app that looked like it was working.

**`center_hz` is not where the tuner is. It is where the user is.** Every view
reads it to configure itself, and `_begin_adsb` originally moved it with
`tune()`. Leaving the aircraft screen then took the listening screen through
the band plan's *aircraft* entry - `raw` mode, a 2 MHz channel - and asked for
a gain measurement, which arrived from a 1090 MHz probe at **49.6 dB**. That
was applied to 94.9 MHz: 50 dB into overload, audio pinned at 0.9 dBFS, no
RDS, no stereo. The sweeper never had this bug because it borrows the tuner
without touching `center_hz`, and the display frame carries the *borrowed*
frequency so the spectrum still says where its samples came from. That is now
a rule in CLAUDE.md rather than a property of one function.

**The page arriving configures itself from a radio the page leaving has not
handed back yet.** `_show_page` started the incoming view before stopping the
outgoing one, so the listening screen read the radio's state mid-excursion.
Stopping first is not tidiness; it is the ordering the whole hand-back depends
on.

**A de-duplicated gain probe can be the wrong probe.** `auto_gain` suppresses a
measurement while one is already queued, which is right when two callers ask
about the same band and wrong when the queued one was measured 995 MHz away.
The listening screen asks for one the instant it is shown, so `_end_adsb`
submits its own directly, behind the retune, and is the last word.
`_probe_scan_gain` exists for precisely the mirror image of this, and the
comment there says so - which is not the same as the code having been reused.

### Measured, first sky

Indoors, stock aerial, 70 seconds: six aircraft, ~800 messages a minute, 248
positions, 0 audio underruns, 0 ring overruns. Callsigns (SKW3857, ASA503,
ASA1897, N68767, RFS703), altitudes from 1,350 to 6,800 ft and positions
within a few tenths of a degree of the Seattle approach - all consistent with
each other frame to frame, which is the check that matters when there is no
reference to compare against.

Two numbers surprised. **Bad frames outnumber good ones two to one** (2,013
against 913), which is the candidate gate working as designed - it passes
anything vaguely preamble-shaped and lets the checkword reject it - and not
aircraft being missed. It is shown only at Expert, next to the message rate,
because next to a healthy list it reads as a fault to anyone else. And
**messages arrive between -3 and -24 dBFS**, so the four strength bars had to
be respread: the first thresholds, set from first principles against full
scale, gave every aircraft in view four bars.

### The one decoder bug a real sky found

Nothing synthetic had produced it, and it is the kind that does not announce
itself: an aircraft near Boeing Field appeared at **57 degrees east**, with a
latitude still correct to four decimal places, sitting in a list where every
other row was right.

CPR sends position in two halves, and a *surface* half divides the globe into
90 degrees of latitude where an *airborne* half uses 360. `_position` passed
the arriving frame's kind into the decode and applied it to both halves, so an
aircraft that sent one of each - which is precisely what an aircraft on final
approach does, within a second or two - had the wrong span applied to half the
arithmetic. Reproduced synthetically at 11.9 N, 59.6 E from a Seattle
position: not off the globe, not impossible, just wrong, and there is nothing
downstream that could ever have noticed. Each stored half now carries the kind
of frame it came from, and only matching halves pair.

The general lesson is the one the checkword rule already states: this decoder
would rather report nothing than report something plausible and wrong. The
guard costs a landing aircraft one pairing cycle, which `_cpr_local` covers
from the position it already had.

### The screen

The card is *updated*, never rebuilt - an aircraft reports twice a second and
a rebuilt widget would flicker, fight the scrollbar and slam shut anything
being read - and the list is only reordered when the set of aircraft changes,
so rows do not swap places under the cursor. Everything the card says in words
(`31,000 ft, climbing`, `heading west (272°)`, `Heard 3 s ago`) is a pure
function tested without a window, and an aircraft that has not said something
gets no line for it rather than a zero. A vertical rate under 200 ft/min is
not called a climb, because otherwise every aircraft on the screen is
permanently climbing and the word stops meaning anything.

## Amendment 10 — HD Radio in the app, and the one thing `read_sync` cannot carry (2026-08-28)

`decode/hdradio.py` was finished and passing its tests against nrsc5's own
sample recording before any of this. Wiring it in was expected to be a third
copy of the ADS-B excursion. It was not, and the reason is a single sentence
that invalidates a line in Amendment 3: **reading the dongle one block at a
time does not deliver a signal an OFDM receiver can decode.**

### The switch is a standing wish, not a command

"Play the digital version" is not a per-station decision the way a mode is.
Somebody who wants HD wants it on every station that has one, so
`Engine.hd_enabled` is a wish and the engine starts and stops sessions to
match it: on a retune, on a mode change, on the way back from a sweep or the
aircraft screen. `_apply_hd` recomputes whether a session is possible rather
than remembering, because every input to that question can change underneath
it.

The corollary is the part that makes it usable. A station that turns out not
to carry HD, or carries it too weakly to decode indoors, gets **12 seconds**
and is then handed back to the analog receiver with a line saying so — the
switch stays on for the next station. Acquisition measured 3–5 seconds on a
strong local signal and 5.5 on the recording, so 12 is comfortably clear of a
station that is going to work. Without this, leaving the switch on and tuning
to 100.7 would be a radio that is simply silent, which is exactly the kind of
dead end this app exists to not have.

### The third borrower, and the first that does not go anywhere

A sweep and the aircraft screen both take the tuner somewhere else. HD rides
on the same carrier as the analog broadcast, so it borrows the **window** and
nothing else: `center_hz` never moves, and the display frame is labelled with
the frequency the listener is actually on. What it borrows is stranger than a
frequency, though. 1,488,375 S/s is fixed by the standard and is not a whole
multiple of 48 kHz, so for the length of a session **there is no demodulator
at all** — `demod.create` refuses that rate by design, and rightly, so
`_rebuild` has to not ask. A mode or bandwidth chosen during a session is
remembered on `_wanted_mode` and `_wanted_bandwidth_hz` and applied when the
window comes back, which is also the moment the analog path exists again.

Amendment 3 said HD mode "adds a second consumer of that ring alongside the
demodulator". It does not. It **replaces** the demodulator, because at that
window there is nothing to run.

Two smaller things had to be put away for the duration. Offset tuning, because
the decoder is fed the raw bytes ahead of the front-end chain and a shift
applied in software never reaches it — nrsc5 would be handed a station a few
hundred kHz off the middle of its window. And the window control itself: there
is exactly one rate nrsc5 accepts, so a request during a session is read as a
statement of what to come back to. That last one is not hypothetical —
`_guard_window` re-asserts the current rate on every retune, and taken
literally it would have narrowed a listener's 2.4 MS/s to 1.44 the moment they
moved the dial.

### The finding: `rtlsdr_read_sync` leaves a gap, and OFDM cannot cross it

The first session on air synchronised, read the station name off the air, and
produced **no audio at all**, at a modulation error ratio of −13 to −17 dB.
nrsc5 driving the same dongle itself, minutes apart, gave **+10.8 dB and
91.8 kbps**.

Gain was the obvious suspect and was wrong. A sweep of the whole tuner table
against a real decode — eight settings from 2.7 to 40.2 dB — never produced a
usable MER at any of them. Neither did capturing to a file and decoding it
offline, which is what located the fault: the capture itself was bad, at
99.84% of real time with **zero ring overruns**. Nothing was being dropped by
us. The samples were missing at the source.

Between two `rtlsdr_read_sync` calls there is no USB transfer in flight. That
gap is the reason `Reader` uses a large read size at all, and until now the
whole cost of it was a fraction of a percent of samples — inaudible on any
analog mode, invisible to the scanner, irrelevant to ADS-B, all of which work
a block at a time and start each one fresh. An OFDM receiver tracks a frame
*across* blocks, so what matters is not the fraction lost but **how often the
stream is discontinuous**. Raising the read size to 1 MB (352 ms) took MER
from −17 dB to +6.3 and still lost sync five times in fifteen seconds; the
capture percentage was 100.06% at both sizes and said nothing about either.

`rtlsdr_read_async` keeps several transfers queued, so there is never a moment
with nothing in flight. Same station, same gain, same rate, nothing else
changed: **+9 to +10 dB, 91.8 kbps, no loss of sync in fifteen seconds.**

So `Reader` grew a second mode. It is used only while HD Radio holds the
radio, because the block-at-a-time loop is what gives the scanner a
synchronous point to retune at and that is worth keeping. The callback
librtlsdr delivers transfers to runs on the reader thread, so `Device` still
has exactly one owner and `tests/test_reader.py` still holds.

### The trap inside that: libusb is not reentrant

The first version drained the command queue from inside the read callback,
which looks like the natural place — it is the reader thread, and it is
between transfers. It is not. A control transfer issued from within libusb's
own event handling comes back `LIBUSB_ERROR_BUSY`, which librtlsdr reports as
`r82xx_set_freq: failed=-6` and then carries on regardless. The result is a
radio that **did not retune** and a decoder cheerfully reporting the station
it was already on. Found by surveying eight local frequencies and reading the
same call letters off all eight.

A pending command therefore ends the stream, `run` handles it the ordinary way
outside `read_async`, and streaming is entered again afterwards. That costs a
discontinuity per command, which is affordable because nothing queues commands
during a settled session — and the one thing that does, a retune, restarts the
decoder anyway.

### The acquisition gap, and one underrun count that lied

There is nothing to play for the first few seconds. A real HD receiver covers
it by playing the analog signal and blending, and we cannot: at 1,488,375 S/s
there is no analog path to blend from. So the sink is parked until the first
digital audio arrives, once, in one direction. Parking it again on every
drop-out was rejected — reopening the sound card at every flutter puts a gap
in the audio in exactly the conditions that least need one, and a mid-session
drop-out is the signal genuinely going away, which is worth seeing.

Wiring that up exposed an older fault with a wider blast radius than HD.
`_apply_sample_rate` stops and restarts the sink, and said nothing about it to
the parking bookkeeping — so a rate change *inside* a parked stretch left
`_run` believing the audio was still parked, and it therefore never parked it
again. Coming back from the aircraft screen into an HD session does exactly
that, and the sink played into the gain probe and the whole acquisition:
**162 underruns**, against 0 with the flag corrected at its source. The same
latent bug was reachable without HD at all, on the way back from aircraft
tracking to an AM station, where the two windows also differ.

### The screen

The switch lives in **Audio**, not in Radio, and at Simple. From where the
listener sits that is what it is — a choice about what comes out of the
speakers — and everything it does to the receiver is the engine's business.
It is offered only where it could work: a build with the decoder bundled, on a
band the plan says is broadcast FM, in `wfm`. A control that can only ever
fail is worse than no control.

Underneath it, the subchannel list, which is most of the reason to want the
feature: `HD2 — Jazz`, `HD3 — Talk`. It appears only when a station announces
more than one, it is rebuilt only when the labels actually change rather than
thirty times a second under the cursor, and the last list is kept across a
restart because changing subchannel empties it for a few seconds — precisely
when somebody is reaching for it. A restricted programme is labelled
`subscription only` rather than hidden. The subchannel does not survive a
retune: HD2 on one station has nothing to do with HD2 on the next, and asking
for one that is not there costs twelve seconds of silence to discover.

The digital signal wins over RDS while a session runs — it is the same station
saying the same things over a channel with a checkword on it, and the analog
receiver is not running to contradict it. The badge names the programme
(`HD2`) instead of just lighting, which is the only place on screen that says
which of a station's broadcasts is playing, and the passband marker widens to
the full 396 kHz of the hybrid signal, which is the clearest explanation the
display can give of where the extra sound is coming from.

### Verified on hardware, 2026-08-28

Through the app, on KUOW 94.9: first digital audio at **5.0 s**, MER **+8.0
dB**, **92.1 kbps** against the analog-equivalent 64, title `BBC World
Service`, artist `Seattle's NPR News Station`, no loss of sync in 21 seconds,
**0 dropped IQ blocks, 0 audio underruns, 0 ring overruns** including both
transitions.

Eight local FM stations surveyed at 15 s each, all decoding: **KNKX 88.5**
(HD1 Public, HD2 Jazz), **JACK 96.5** (HD1 Adult Hits, HD2 Rock, HD3 Talk),
**KING-FM 98.1** (HD1, HD2 and HD3 Classical), **KZOK 102.5** (HD1 Classic
Rock, HD2 Top 40), **KNDD 107.7** (HD1, HD2), **KHTP 103.7** and **KUOW 94.9**
(HD1 only). 100.7 carries no HD and fell back to the analog broadcast on its
own, which is the intended answer rather than a failure.

Switching programmes on KNKX 88.5 at MER +12.5 dB: HD1 playing `E.S.T. — Did
They Ever Tell Cousteau`, HD2 playing `Bill Evans — Waltz For Debby`, and back
again, at 3.0–4.0 s of acquisition each way and **0 underruns**.

And against the other two borrowers, from an HD session: a full 88–108 MHz
sweep (45 signals) and an aircraft excursion, both returning to HD playing at
MER +12.2, then off to a stereo FM station with its RDS name intact — **0
underruns and 0 ring overruns end to end**.

---

---

## Amendment 11 — POCSAG, and three ways a bit clock can be right for the wrong reason (2026-08-29)

POCSAG is the simplest signal in the app — two frequencies, no carrier to
recover, no constellation to rotate — and that is exactly what makes it easy
to build something that decodes the test and nothing else. Every finding below
is about the gap between "the bits come out" and "the bits come out whatever
the air does".

### The design

The chain is short. The FM discriminator already produces the frequency
deviation; POCSAG *is* that deviation, so there is no subcarrier to mix down
and no filter in front of the slicer. What there is instead is a bit clock, a
frame finder and a checkword, and each of the three has a decision in it.

**The bit clock is the RDS timing loop again, and for the same reason.** There
is no whole number of samples per bit at any rate the radio produces — 512 bps
at a 96 kHz IF is 187.5 — so the bit instants are a floating-point ramp and
the value of each bit is the *integral across it*, read as the difference of a
running sum at two fractional positions with `np.interp`. That integral is the
matched filter for a rectangular symbol, which is why nothing filters ahead of
it; and the half-sample correction is the one ADS-B needed, for the same
reason. Timing is steered the way RDS steers its symbol clock: read the same
block at sixteen positions across the bit, take the one where the readings are
largest, and move a third of the way towards it. A clock half a bit out
averages every transition away, so that metric has one maximum by
construction.

**All three baud rates run at once.** The alternative is detecting the rate
from the preamble, which throws away every transmission whose preamble was
missed — and a transmission whose preamble was missed is exactly the one a
user tuning across the band arrives in the middle of. Three vectorised passes
cost 1.3% of a core between them, which is less than deciding cleverly would
be worth.

**Frame sync is stateless.** Every batch opens with the same 32-bit sync
codeword and a batch is 544 bits, so rather than acquire and hold a lock the
receiver looks for that codeword everywhere and decodes the 544 bits behind
each hit. Allowing two bit errors in the match, a false hit turns up once in
eight million bit positions — an hour of a 2400 bps channel — and the sixteen
codewords behind it still have to pass their own checkwords. Holding a lock
would buy nothing and would need a recovery path of its own.

### The three that matter

**A message that fills its last batch exactly has nothing to end it.** A page
is terminated by an idle codeword or by the next address codeword, and a
transmitter that stops on a batch boundary sends neither — so the message sits
half-assembled and never reaches the screen. Two of the first synthetic
transmissions written hit this, which is a fair sign of how common it is. The
fix is a staleness rule expressed in *bits*: a message is over once a whole
batch's worth of the stream has gone by with no batch in it. It cannot be
shorter than that, because a batch's worth of bits is exactly how long it
takes to know that a batch which *would* have been adjacent is not there. On
air that is half a second at 1200 bps, which is about as fast as a message
could honestly be declared over.

**One bit of correction, not two.** BCH(31,21) has a minimum distance of six
and can correct two errors, which is what most pager decoders do. It also
means three errors can land within two of the *wrong* codeword, and a
mis-corrected address codeword is somebody's message shown against somebody
else's pager number. Correcting one error needs five to go wrong the same way.
This is the RDS rule — "a mis-corrected block puts plausible wrong text on the
screen" — applied at the one setting where refusing to correct at all would
cost most of the traffic rather than a little of it.

**Two decoders, two taps.** RDS and POCSAG both want the same point in the FM
path: after the discriminator, before de-emphasis and before the audio filter.
It is tempting to give them one slot, because their attach conditions are
mutually exclusive — RDS needs a 200 kHz broadcast channel and POCSAG a
12.5 kHz two-way one, so the two are never wanted at once. But one slot means
whichever attached last silently detaches the other, and the failure that
produces is a feature that simply stopped working with nothing on screen to
say why. `_FmBase.data_sink` is separate from `mpx_sink` for that reason and
no other.

### Which way round the bits are

Three orderings in this protocol run against the obvious reading, and each of
them produces output rather than an error.

- **The deviation's polarity is not fixed.** Which way a transmitter deviates
  for a binary one, and which side of the tuner the channel landed on, both
  flip it. So the sync codeword is matched against *and* against its inverse,
  and the batch behind an inverted match is inverted before it is read.
- **Alphanumeric characters arrive least significant bit first**, seven bits
  at a time, packed across codeword boundaries with no alignment to them.
- **Numeric digits arrive least significant bit first too**, four bits at a
  time — so the character table is indexed by the nibble as transmitted and
  the reversal is baked into the table rather than done at every lookup.

And one that is not about bit order at all: **the bottom three bits of a
capcode are never transmitted.** They are which of the eight frames of the
batch the address codeword was placed in, which is how a pager can listen to
one eighth of the traffic and sleep through the rest. A decoder that ignores
that gets every capcode wrong by up to seven and looks almost right.

### Cost

Measured over three seconds of signal, per second of radio:

| IF rate | Traffic | Noise only |
|---|---|---|
| 96 kHz (2.4 MS/s window, NFM at 20 kHz) | 12.0 ms | 13.6 ms |
| 240 kHz (240 kS/s window) | 12.9 ms | 13.6 ms |

1.2–1.4% of one core either way, against the NFM demodulator feeding it and
RDS's 2.4%. It costs slightly *more* on noise than on traffic, which is the
right way round: the expensive part is the three timing loops, which run
whatever is there, and the cheap part is checking codewords, which only
happens behind a sync word.

### On screen

The panel lives under the waterfall rather than beside it, and it stays hidden
until a sync codeword has actually been seen. Two reasons. A panel that
appears on every narrow FM channel and never says anything teaches a beginner
to ignore that part of the screen; and the moment it does appear is itself the
finding — "there is pager traffic here" — which is the same argument the
Discover list makes. Rows are appended rather than rebuilt, because a message
does not change once it is decoded and rebuilding the list thirty times a
second would throw away the reader's scroll position before they finished a
sentence. `_forget_station` clears it: pager traffic belongs to a channel, and
carrying it to the next frequency would put somebody else's messages under a
heading that says they were heard here.

`scan/bandplan/us.yaml` gains **Pagers, 929–932 MHz**, as a scan target with a
25 kHz raster and a 20 kHz channel filter — wider than the 12.5 kHz two-way
default, because a pager deviates ±4.5 kHz and a filter sized for speech takes
the corners off the bits.

### What has been tested, and what has not

Twenty-eight tests against a synthetic transmitter written independently of
the decoder — its checkword is long division against the polynomial, not a
call to the receiver's own routine. They cover all three baud rates, six
arrival phases across a bit, inverted deviation, a quarter of full deviation
of tuning error, a transmitter clock 100 ppm out, noise, four DSP block sizes
from 256 to 32,768 samples, a message spanning three batches, eight capcodes
landing in all eight frames, and the whole path through the NFM demodulator at
2.4 MS/s. Noise alone and silence both decode to nothing.

**None of it has met a real transmitter.** That is the position ADS-B was in
before 2026-08-28, and the ADS-B experience is why it is worth saying plainly:
the surface-versus-airborne CPR fault was invisible to every synthetic test
and turned up in the first ninety seconds of real sky. The hardware check here
is one line — tune to a busy channel in 929–932 MHz and watch the panel — and
until it has been done, this feature is built rather than verified.

---

## Amendment 12 — Favourites, recently played, and what counts as listening (2026-08-29)

This is the smallest feature in Phase 4 and the one with the most ways to be
quietly wrong, because nothing about it fails loudly. A history that records
the wrong things still shows a list; a list of the wrong things is just a
worse app that nobody can point at.

### The one decision everything else follows from

**Tuning across a band is not listening to it.** The digit tuner emits a
frequency per keystroke and click-to-tune emits one per click, so a history
fed from "where is the radio" records the journey rather than the
destinations — walking up the FM dial would leave eleven entries and no
station. So a visit becomes an entry only after it has lasted, which is the
scanner's persistence gate in another costume: seen once is not seen.

That threshold is not a taste setting, because it has a floor and the floor
is a measurement from elsewhere in this document. RDS needs a few seconds to
confirm a name and HD Radio needs 5.5 to produce its first audio, so a dwell
shorter than either would promote every entry *before anything could name
it*, and the recent list would be a column of bare frequencies — which is
precisely the screen this project exists to replace. Ten seconds clears both
with room. It is also why a name arrives through `History.name()` afterwards
rather than as an argument to `tune()`: at the moment the radio moves, nothing
on air has said anything yet.

### Time is accrued, not read off the clock

`update()` is called from a view's own refresh timer, and `main_window`
stops a page when it stops showing. So a station left playing behind the
Discover screen accrues nothing while a sweep runs. That is deliberate and it
is the honest reading of "played": it counts the time somebody was actually
listening, not the time the tuner sat there. `MAX_TICK_SECONDS` covers the
other half — a window minimised for an hour must not come back and claim the
hour — and it is the same shape of guard as the one on a rate change.

Two consequences worth naming. Leaving the listening screen calls `update()`
and not `leave()`, so coming back two seconds later continues the visit
instead of starting a second one and demanding another ten seconds. And
retuning *inside* the bookmark match tolerance continues the visit too:
without that, a station corrected by 100 Hz every few minutes could be
listened to all evening and never recorded at all.

### A favourite is a bookmark marked, not a second list

`Bookmark` gained a `favourite` flag rather than there being a favourites
collection. A separate collection is two records of one station, and the
moment they disagree — a different mode, a frequency edited in one place —
the favourite recalls something the saved entry says is wrong. This is the
same argument `bookmarks.py` already makes for keeping the mode and bandwidth
on the bookmark. The flag round-trips through CSV as `yes`, because the column
is meant to be readable in a spreadsheet and typeable by hand.

The strip on Discover takes favourites before it applies its limit, so
somebody who stars nine stations gets nine chips. Quietly dropping the ninth
in favour of something they heard once would be the app overruling the only
explicit statement of preference it has. A station that is both a favourite
and recently played appears once, as the favourite.

### Where it is, and why there

The strip sits **above the band chips** on Discover, because on the second run
of the app it is a shorter route to hearing something than any sweep is — and
it hides itself entirely until there is something in it, so a first run sees
exactly the screen it saw before this existed. Same argument as the pager log:
the moment it appears is itself worth something.

The Recently played section on the listening screen is at **Simple**, which is
the level with no mode control, no bandwidth and no gain. A beginner who tunes
away from something they were enjoying previously had no way back to it at
all. It is the one panel section that is more use the less of the app somebody
understands.

### What is left

- **The trail is not persisted, only the recent list is.** Back is a
  within-session idea, and a Back button that jumped to where the radio was
  last Tuesday would be a different feature wearing the same label.
- **Nothing prunes by age.** The list is capped at sixty by last-heard, so a
  station heard once a year ago survives until sixty others displace it.
  Whether that is a fault depends on how the list reads after a few months of
  use, which is not knowable yet.
- **`most_played` is computed and not shown anywhere.** It is a different and
  probably better ordering for the strip than "most recent", and which one is
  right is a question about how somebody actually uses the app rather than one
  to be settled here.

---

## Amendment 14 — Channel names, and what to say where there is nothing to hear (2026-08-29)

Two complaints about the same screen. The listening header read **"Marine
VHF — Boats talking to each other, to harbours, and to the coastguard"** at
156.800 MHz, which is where everybody on the water says **Channel 16**; and
across roughly half of the tunable dial it read **"Nothing is normally
broadcast here"**, which for the 700 MHz mobile phone band is not modesty but
a false statement.

Both are answered with data rather than code: a `channels` list inside a band,
and a second top-level `allocations` list for the space between the bands.
159 channels and 41 allocations, about 1,300 lines of YAML, and no per-band
code path anywhere.

### A channel has two names, and which one is shown is a level decision

`Channel(name, frequency_hz, use, official)`. `name` is what somebody would
say out loud — "Channel 16", "WX1", "Guard". `official` is the designation in
the rule book — "International Distress, Safety and Calling" — which is the
phrase to search for and the one printed on a chart. `use` is the plain
English, held to the same standard as `Band.description`.

The friendly name is drawn on the ribbon at **every** level, because a
channel number is not an expert feature; a beginner tuning across the marine
band is exactly who needs it. The regulator's phrase is appended to the
header's prose from **Standard** upwards, and so is the licensed use of a
stretch of dial no band covers. This is the progressive-disclosure rule that
already governs the control panel, applied to words instead of widgets:
nothing is removed at a lower level, it is only quiet until asked for.

`band_headline(hz, level)` is a plain function in `ui/listen_view.py` and
returns the two strings the header needs. The interesting part is the wording
and the gating, not the labels it ends up in, so it is tested without a
window — same argument as the colour maps and the digit arithmetic.

### A channel claims half a raster, and no more

Marine channels sit shoulder to shoulder on a 25 kHz raster, so every dial
position inside the band belongs to one of them and the name has to change the
moment the dial crosses the halfway point. The airband is the opposite: eight
frequencies everybody knows out of a thousand ordinary tower and approach
channels, so 118.300 MHz has to come back with **nothing** rather than
borrowing the name of the nearest one. Half the raster where a band has one,
half the channel width where it does not, serves both.

### The lists are listed, not counted

Every one of these would be wrong if the channel numbers were derived from the
raster:

- **CB channel 23 sits above 24 and 25**, at 27.255 MHz, and has since 1977.
- **Marine channels carry an A** where the US uses the ship half of an
  international duplex pair as a simplex channel — 18A, 22A, 79A — and the
  shore halves are 4.6 MHz up, in the same band, under the same numbers.
- **NOAA numbers its seven weather channels** WX1 at 162.550 down to WX7 at
  162.525, which is neither frequency order nor anything else.
- **FRS and GMRS interleave**: channels 1–7 shared, 8–14 low power on the
  467 MHz interstitials, 15–22 on the 25 kHz grid, and eight repeater inputs
  5 MHz above the last of them.

A test asserts that **every channel lands on its own band's raster**, because
`snap` and `channel` are two answers to the same question. A channel half a
step off would be clickable and then unnameable — the NOAA-at-162.537 fault
from "Channel rasters are per-band data", in a new place.

### Why the allocations are not bands

A `Band` is a promise: the app has something to offer here, so it carries a
mode, a bandwidth, a raster, a colour on the ribbon and possibly a scan chip.
None of that is true of the 600 MHz mobile phone band. Making these `Band`s
would have put twenty new stripes on the ribbon, offered the classifier
priors it cannot use, and — worst — handed `_apply_band_defaults` a mode to
switch the demodulator to on the way past. So they are a separate list with
prose and nothing else, read by one function, only where `find` came back
empty, and only from Standard up. At Simple, a stretch of dial with nothing to
listen to is better left quiet than explained.

### The coverage test found two gaps nobody would have thought of

A test merges the bands into intervals, walks the gaps between them across the
whole 500 kHz – 1.766 GHz tuning range, and demands an entry for each. Two of
them were invisible by eye:

- **117.975–118.000 MHz**, the 25 kHz guard band between the navigation
  beacons and the air traffic channels. It is 25 kHz wide and the app can tune
  into it.
- **162.025–162.400 MHz**, between the top of the marine band and the bottom
  of the weather channels — federal government, and the pool the weather
  channels themselves come out of.

The same test is what will catch a future band being added with an allocation
left overlapping it, and a second test asserts the two lists never both answer
for the same frequency.

### Also

The bookmark a channel is saved from is now named **"Channel 16"** rather than
"Marine VHF", where the station has not named itself — the band is already the
group it is filed under, so repeating it would have been the only thing on the
row that said nothing.

### The names belong on the spectrum, not above it

The first version put all of this in the header: a chip reading **Channel 16**
next to the band name, and the licensed use as prose underneath. It was
correct and it was in the wrong place. A frequency is a position, and the
ribbon is the only part of the screen that draws positions - a name up in the
header says what you are on, and a name on the ribbon says that *and* how wide
the channel is, where its edges are, and what is either side of it.

So the ribbon grew a second lane. The top one is the band plan it always drew,
and from Standard up it now also blocks in and names the stretches no band
covers, so it stops going blank over half the dial. The bottom lane appears
only when the band under the cursor has named channels, and it is a real grid
of them once a channel is at least 1.2% of the window - 96 marine channels in
a 2.4 MHz window is a texture, not a ruler. Below that the grid stays away and
**the channel being listened to is drawn anyway**, which is exactly the
window where somebody most needs telling they are on Channel 16.

`channel_cells` is a plain function, tested without a window, for the same
reason the colour maps and the digit arithmetic are.

### Whether a name fits is a question about a font, so it is asked of the font

The labels were first placed with a fraction-of-the-window rule - draw the
name if its block is more than some percentage of the span. Rendering seven
situations to a PNG and reading them back showed what that cannot see: at
162.550 MHz the ribbon read **"Federal governmentWeather Radio"**, two names
260 kHz apart in a 2.4 MHz window, because a fraction rule never compares two
labels with each other. It also has no idea that "Federal government" and
"2 m" are different lengths, so elsewhere it was hiding short names that
fitted perfectly well.

Names are now measured with `QFontMetrics`, in the font they will actually be
drawn in, against the view box's real width. They are collected first and
drawn last, because whether one can be drawn depends on the others, and
`without_collisions` - pure, and tested - decides by **rank**: the band, the
allocation or the channel the receiver is on outranks a neighbour, always.
The one the fraction rule dropped at 162.550 was the band being listened to,
which is the priority exactly backwards.

Two consequences fall out of that rule and both are deliberate:

- **The tuned name is not measured against its own block.** Weather Radio is
  150 kHz of a 2.4 MHz window and its name is half as wide again as its
  stripe. Every other name that overhangs its block is a name for its
  neighbour and is dropped; that one is the name the user is looking for.
- **It is therefore the only name drawn on a backing.** A label allowed to
  overhang has the block's own edges drawn through the middle of its letters,
  which is what a 25 kHz cell in a 2.4 MHz window does to "Channel 16".

The two lanes are resolved separately, since names on different rows are not a
collision, and the widget's width is part of the redraw cache key - what fits
depends on it, so a resize that did not redraw would leave labels touching.

### What is left

- **Discover cards do not name the channel either.** A card reading "Marine
  radio - 156.800 MHz" could say "Channel 16", and the classifier already has
  the band in its hand when it writes that line.
- **The two halves of a duplex channel are listed but not paired.** The shore
  side of channel 24 is in the list as "Channel 24 (shore)" and the app has no
  idea it is the other end of the same conversation.
- **The channel lists are as US-specific as the bands are.** A European file
  would have marine channels without the A suffixes, no FRS or GMRS at all,
  and PMR446 instead — which is what `region` is for, and it stays a second
  file rather than a second code path.

## Amendment 15 — Zoom, pan and click-to-tune on the spectrum (2026-08-29)

Three requests about the same picture: a **width zoom** on the waterfall and
the spectrum, **horizontal panning** for scanning across a band by eye, and
**click-to-tune on the spectrum** the way the waterfall already does it. All
three are SDR# parity and none of them needs anything from the radio.

### The window and the view are now two different things

Until now the display *was* the window: `sample_rate` hertz, centred on the
tuned frequency, drawn edge to edge. That made "what is sitting next to this
signal?" a question the app could only answer by narrowing the window, which
changes what the receiver is doing rather than what the screen is showing —
and at 2.4 MS/s a 12.5 kHz marine channel is a fifth of one pixel on a
thousand-pixel pane, so it was a question worth being able to ask.

`ui/widgets/viewspan.py` holds the whole of it, and it is two numbers:

    zoom    how many times narrower than the window the view is, never < 1
    offset  where the middle of the view sits, as a fraction of the whole
            window away from its middle

Fractions of the window rather than hertz, so a retune or a change of window
width leaves them meaning the same thing afterwards. Nothing else changes: the
same transform, the same rows of waterfall history, the same one device call
per tune. The arithmetic is pure and tested, and it lives in one place because
**three stacked panes have to agree on it exactly** — a waterfall showing a
slightly different span from the spectrum above it puts every frequency wrong,
which is the fault `AXIS_WIDTH` exists to prevent one layer further down.

### The middle of the picture stopped being the tuned frequency

The band ribbon derived the tuned frequency from the span it was handed, on
the reasoning that the window is always drawn centred on where the radio is
pointed. Panning ends that: the middle of a panned view is wherever the user
dragged to, and the ribbon would have highlighted whichever channel happened
to be in the centre of the screen rather than the one being listened to —
which is the single piece of information that lane exists to carry.
`set_span` takes the tuned frequency explicitly now.

### A pan is about the window it was made in, so a retune discards it

Zoom is a standing preference and survives everything. The offset does not:
it is a fraction, so it survives a retune *arithmetically* and would then be
pointing a zoomed pane several channels away from the station the user had
just asked to hear, because the window moved underneath it. `_sync_view`
re-centres on any change of `center_hz`, which covers click-to-tune, the digit
readout, bookmarks, the Discover step buttons and the way back from an
aircraft excursion, in one place rather than in seven.

### "Fit to what is on screen" had to start meaning it

The automatic fit and the button are the same measurement, and both took the
whole transform. Zoomed into a quiet stretch beside a broadcast station, that
sets the ceiling from a signal the user cannot see and flattens everything
they can. Both take the visible slice now.

### The passband gave up its body and kept its edges

A single click on the spectrum used to be reserved for dragging the passband,
which is why tuning there needed a double click. Clicking says where to listen
far more directly than dragging a block does, so the body of the passband is
no longer movable — and it could not have stayed, because at 8x zoom a
broadcast passband fills the pane and would have swallowed every press meant
for the spectrum behind it.

The edges are still handles, and the hit test for them is in **pixels, not
hertz**: a passband is 200 kHz wide on a broadcast station and 500 Hz on a CW
signal, and a handle has to be the same size under the pointer either way.
Dragging one now changes the bandwidth and *only* the bandwidth — it is
measured from the frequency being listened to rather than from the other edge,
so the passband stays centred where the radio is. Before, an edge drag moved
the centre as well and retuned, which dragged the passband out from under the
pointer halfway through setting a filter width.

### Not calling `super()` is the mechanism, not an omission

pyqtgraph's scene turns a press it has seen into click and drag events for the
items under it. A pan that let the scene see its own press would drag the
passband along with the view. So the press is consumed outright unless it
lands on a passband edge, in which case it is passed straight through and
pyqtgraph handles the whole gesture as it always did. Moves with nothing held
down are always forwarded, or the edges stop lighting up under the pointer.

### A click is a drag that did not go anywhere

Four pixels of slop. Not zero: a mouse moves a pixel or two under a real
finger, and a click that silently became a one-pixel pan would read as
click-to-tune being broken. The pan itself is measured against the frequency
the drag *started* on rather than accumulated from the last move, so what the
clamp discards at the edge of the window is discarded rather than stored —
dragging back off the edge moves the view on the first pixel instead of after
undoing however far the pointer travelled past the end.

### The zoom slider is the one Display row that appears at Simple

Everything else in that section is a Standard control and stays one. The wheel
is the reason: somebody who scrolls over the spectrum by accident has zoomed
in, and at Simple there would otherwise be nothing on screen to say what
happened or how to undo it. It is plain English, it cannot affect what the
radio is doing, and it doubles as where the two gestures are explained.

Its travel is logarithmic. A linear slider spends its first half between 1x
and 32x and its second half between 32x and 64x, which is one useful step and
a hundred useless ones.

**Zoom is deliberately not remembered between sittings.** Opening on a 37 kHz
sliver of the FM band looks like a broken radio, and the display settings that
are restored are restored precisely because none of them can look like a
fault.

### Where the limits come from

`MAX_ZOOM` is 64, which fills the pane with one 12.5 kHz channel out of a
2.4 MHz window — the narrowest thing the app has to show against the widest
window it opens. Past that the transform runs out of bins before the eye runs
out of detail: 4096 bins across 2.4 MHz is 586 Hz each, so a 37 kHz view is
already only 64 of them, and zooming further magnifies the FFT rather than the
radio. A wheel notch is 1.2, which is 23 notches end to end.

### What is left

- **Not yet seen on hardware.** The arithmetic is covered by tests and the
  gestures were driven through the real widgets offscreen at all three levels,
  but nobody has yet dragged across the FM band with a dongle plugged in.
- **The waterfall magnifies its own pixels.** At 64x the history is 64 bins
  across the pane, so the rows go blocky. That is honest about the resolution
  of the transform and the answer is the FFT size control, but a receiver that
  raised the resolution itself as the view narrowed would be better.
- **Discover has no spectrum to zoom.** The panes belong to the listening
  screen; a zoomed sweep view is a different feature.

## Amendment 16 — The Learn tab, and a control that explains itself (2026-08-29)

A fourth screen beside Discover, Listen and Aircraft, and one new gesture that
matters more than the screen does: **clicking the name of a control takes you
to what it means.**

### Why this is the second half of a principle already stated

The project runs on two principles, and until now the second one — *the app
explains itself* — was spent entirely on the classifier. Every `Signal`
carries `reasons`; every card can say "constant power, 150 kHz wide, sits in
the 88–108 MHz broadcast band". That is genuinely the product, and it explains
exactly one thing: what the app just found.

It does not explain the app. Phase 3 took the listening screen from eight
controls to about forty, and forty controls called Squelch, De-emphasis,
Filter edge, Offset tuning and IQ imbalance are friendly only to somebody who
already knows what those words mean — which is precisely the person who did
not need this application. A beginner-facing radio with forty undefined terms
on one screen has quietly capped itself at the users it was built to replace.

So the same argument that produced `reasons` produces this. The difference is
only what is being explained.

### The route that matters is not the tab

A Learn tab reached only by pressing Learn is a manual, and nobody opens a
manual. The moment an explanation is wanted is the moment somebody is looking
at a row called "Threshold", does not know what a threshold is, and wonders.
That is the only moment the app can be certain of, and the only sane thing to
do with it is make the word itself the way in.

Hence `topic=` at the row's own call site, one word beside `level`:

    section.add("RF gain", self.gain, topic="rf-gain")
    section.add_wide(self.squelch_on, topic="squelch")

It has to live there and not in a lookup table keyed on the caption, because
**two rows are called "Threshold" and they are not the same threshold** — one
is the squelch, one is the audio gain rider. Two more are called "Depth", and
two are called "Window", one of which is the FFT taper and the other the width
of dial the dongle captures. A table keyed on what the label says would have
been right about most of them and confidently wrong about six.

Fifty-six rows on the listening screen carry a topic; two on Discover do.

### Two shapes, because a check box carries its own text

A labelled row's caption becomes the link — the caption is what the reader is
looking at and puzzled by. A check box already carries its text and clicking
that text has to keep toggling it, so those rows get a small question mark
beside them instead. `widgets/help.py` holds both, and the panel gathers every
one of them onto a single `helpRequested` so the view above connects once
rather than fifty-six times.

The resting colour is exactly the ordinary caption colour, and only hover
lights up. Fifty-six bright links down a control column would compete with the
controls. The dotted underline is always drawn and always the caption's own
colour, so nothing moves between resting and hovered — a label that *grew* an
underline on hover would nudge the field beside it by a pixel, on every row of
a scrolling column.

### Nothing may look clickable and then do nothing

This is the one failure the feature can have that nobody would ever report. A
caption pointing at a topic with no article falls back to a plain `QLabel`:
the control looks completely normal and simply never offers an explanation
again. Rename a slug and forty captions go quiet at once, with no error, no
crash and nothing on screen to notice.

So the guard is in three places and a test:

- `label_for` asks `learn.has()` before making anything a link;
- an inline `[[slug]]` with nothing behind it renders as **plain prose**, not
  as a dead anchor — a dead anchor survives review because the sentence still
  reads correctly and fails only under a cursor;
- a see-also chip for a missing article is not drawn at all;
- `tests/test_learn.py` reads every `topic="..."` in `ui/` out of the source
  and asserts each one has an article. Reading the source rather than building
  a `ControlPanel` is deliberate: the string in the source is the thing that
  has to be right, and checking it needs neither a Qt application nor an
  `Engine`.

### The content is data, and its order is content

`ui/learn/glossary.yaml` is 72 articles under eight headings, and the headings
are in the order a beginner meets them — Start here, Listening, Seeing the
signal, The receiver, Cleaning up the sound, Finding things, Decoding,
Recording and saving. That ordering is a claim about what to read first, so
the home page **browses by category rather than offering an A-Z**: an
alphabetical index only helps somebody who already knows the vocabulary, which
is the exact thing the reader does not have.

Each article carries a one-sentence summary that has to stand alone (it is all
the browse list shows), the other names the thing goes by, where in the app
the control actually is, and cross-references. Same bargain as the band plan
and the basemap: a rewrite for a different audience, or a second language, is
a second file and not a second code path.

### Two decisions inside the search box

**Aliases are the whole reason it is not a title match.** Nobody looking up
"capcode" knows the article is called POCSAG, and nobody who read "SNR" on a
forum knows this app spells it out. Every article carries the other names it
goes by, and they are searched and shown.

**The exact-match bonus is judged against the whole query, never one word of
it**, and that was a bug found by a test rather than by reasoning. Awarding it
per term let the article whose *slug* is "stereo" beat the one actually called
"Stereo blend" on the query `stereo blend` — the first collected a
whole-article bonus for half of what was typed plus a passing mention of the
other half. An exact match is a claim about what somebody asked for, so it has
to be measured against all of it.

There is also a fallback: every word must match, *unless that finds nothing*,
in which case any word will do. People type questions into search boxes — "why
is my audio quiet" — and requiring "why", "is" and "my" all to appear answers
a perfectly reasonable question with a blank page, which reads as a glossary
that does not cover it.

### Back means two different things, and both are right

An article opened by clicking a control gets a **Back** button that returns to
the screen the control was on; one reached by browsing gets **All topics** and
returns to the home page. Following a link inside an article keeps whichever
journey the reader was on, so somebody who arrived from a control and read two
cross-references deep still gets their control back.

Pressing the Learn tab itself always lands on the home page, even from an open
article. Somebody reaching for the tab has a browsing question rather than the
one specific question that brought them here from a control, and an article
left over from twenty minutes ago is a Learn tab that appears to contain one
entry.

### Nothing here is level-gated, which is an exception on purpose

Every other part of the UI hides what belongs to a higher level. This part
must not. **Levels decide what you may change, never what you may
understand.** Somebody in Simple mode who has read the words "RF gain"
somewhere and wants to know what they mean is exactly the reader this exists
for, and the fact that they cannot yet *see* that control is not a reason to
withhold the explanation of it. `set_level` is accepted and stored and gates
nothing.

### What it cost

Nothing measurable. The screen has no timer, touches no device and does not
poll — it is the only page in the app with nothing live on it, so `start` and
`stop` exist purely to satisfy the protocol the window expects. The content
file is 55 KB of YAML parsed once and cached. A `HelpLabel` is a `QLabel` with
two extra event handlers.

### Verified, 2026-08-29

Driven through the real widgets offscreen, with a stub engine:

- the panel raises `helpRequested` from both shapes of row, and reports only
  the topics that have articles behind them;
- all 72 articles render, every see-also chip resolves, and every inline link
  in the file points at something that exists;
- clicking **RF gain** on the listening screen and **Sensitivity** on Discover
  both open the right article and both come back to the right screen;
- pressing the Learn tab from an open article shows the home page with the
  search box cleared;
- level changes reach the page and hide nothing.

824 tests pass and `ruff check .` is clean.

### What is left

- **Nobody has read it yet.** Seventy-two articles written in one sitting are
  seventy-two chances to have explained something in terms of something else
  the reader also does not know. This is the ADS-B situation again: every
  synthetic test passed and the real sky found the fault. The check is one
  beginner and twenty minutes.
- **The Aircraft screen names no topics.** Its controls are a filter and a
  map, and `adsb` is written and browsable, but nothing on that screen links
  to it.
- **The no-radio screen has no Learn tab.** When the dongle is missing the
  nav is disabled wholesale, which is defensible — that screen is about
  fixing the driver — but Learn is the one page that needs no hardware at
  all, and a first-time user staring at a driver problem is not the worst
  audience for it.
- **The band plan and the glossary do not know about each other.** A band's
  description and an article about that band are written twice, in two files,
  in the same voice. Nothing is wrong yet; they will drift.
- **No article explains the Learn tab.** That is probably correct.

---

## Amendment 17 — Packaging, and a program Windows will not start (2026-08-30)

### What the plan said, and what happened

Phase 5 was three bullet points: a PyInstaller one-folder build, the driver
DLLs bundled into `_internal/drivers/`, and a README noting the SmartScreen
warning and the *More info → Run anyway* path a user clicks to get past it.

The build works. The bundle is complete. The warning it was written for no
longer exists, and what replaced it cannot be clicked past.

**Smart App Control blocks the executable outright.** It is on by default on
clean Windows 11 installs — this machine reports
`VerifiedAndReputablePolicyState: 1` and user-mode code integrity enforced —
and it refuses any binary that is neither signed by a publisher it recognises
nor already vouched for by Microsoft's reputation service. A freshly built,
unsigned PyInstaller executable is neither. The process never starts. What the
user gets is a dialog with no way forward; what the developer gets, if they
know to look, is this:

```
Microsoft-Windows-CodeIntegrity/Operational, event 3077
  ...attempted to load ...\dist\BetterSDR\BetterSDR-Tools.exe that did not
  meet the Enterprise signing level requirements or violated code integrity
  policy (Policy ID:{0283ac0f-fff1-49ae-ada1-8a933130cad6})
```

This is not the SmartScreen reputation prompt the plan anticipated, and no
amount of waiting fixes it. A widely distributed file can earn reputation; a
build somebody made this morning cannot, and never will unless it is signed.

### The decision

**The supported way to get BetterSDR is to clone the repository and run one
command.** `py tools/setup.py` builds the virtual environment, installs the
dependencies, runs the driver check and opens the app; running it again later
is how the app is started, and the second run takes 1.7 seconds.
`BetterSDR.cmd` at the root is the same thing for somebody who would rather
double-click than type.

This works because a Python interpreter is signed and recognised, and
everything it installs arrives as an ordinary package from PyPI — files
Microsoft's reputation service has seen millions of times. Nothing new and
unsigned is ever executed. The cost is a stated prerequisite: Python 3.12 or
newer, which the setup script checks for first and explains rather than
assumes.

**The PyInstaller build stays, unverified.** `BetterSDR.spec` and
`tools/build_app.py` are complete and produce a correct bundle; what cannot be
established on this machine is that the bundle *starts*. It is kept because
the work is done, because the blocking condition is a Windows policy rather
than a defect, and because signing would clear it — an EV code-signing
certificate, roughly $300–400 a year on a hardware token, is the only thing
that satisfies Smart App Control from day one. That is a decision about money
and identity, and it is the user's to make, not a packaging problem to solve.

### The three ways a frozen build failed silently

Every one of these produced a bundle that looked complete.

- **A frozen entry script has no package around it.** `bettersdr/app.py`
  imports its siblings relatively, and as a frozen `__main__` those resolve to
  nothing. PyInstaller's analysis followed them without a single warning and
  produced a 134 MB application containing **no part of BetterSDR at all** —
  which raised `ModuleNotFoundError: No module named 'bettersdr.core'` on the
  first line the user would have seen. The manifest check written to catch
  exactly this class of fault passed the broken bundle, because every file it
  knew to look for was present. Hence `packaging/bettersdr_app.py` and
  `packaging/bettersdr_tools.py`: two-line shims that import the package
  properly, and a build-time check that compares the modules in the bundle's
  archive against the modules on disk.
- **A lazily imported module is invisible to static analysis.** The console
  tools import their command at the moment one is asked for, which keeps Qt
  out of a driver check — and put `bettersdr.listen` beyond anything
  PyInstaller could follow. It shipped missing from a build in which all the
  other 70 modules were present. The spec now reads `diagnose.COMMANDS` for
  its hidden imports rather than restating the list, so a new command cannot
  ship as an executable that cannot find it.
- **`sys._MEIPASS` is where a frozen build's data is, and the executable's own
  folder is not.** `native.driver_dir()` already knew this; `hdradio` reached
  for `Path(sys.argv[0]).parent`, which in a one-folder build is a level above
  everything that was collected. It is now `_roots()`, a helper that exists so
  the answer can be tested rather than inferred.

### Verifying a program that cannot be run

`tools/check_bundle.py` is the answer to "the executable is blocked, so how do
we know any of this works". It unpacks the bundle's module archive over a copy
of its data folder, recreating on disk the tree a frozen process sees, and
then runs the application out of *that* with a bare interpreter and `-S -E`,
so the site directory is off and nothing can quietly come from the developer's
virtual environment instead.

What it establishes, on the bundle as built:

```
ok  the whole application imports: 71 modules
ok  dependencies load from the bundle: numpy 2.5.2, scipy 1.18.1, Qt 6.11.2
ok  the RTL-SDR driver is found: drivers\win-x64\rtlsdr.dll
ok  the HD Radio decoder is found: vendor\nrsc5\win-x64\nrsc5.exe
ok  the band plan loads: 21 bands, 42 allocations
ok  the basemap loads: 3 layers, 2403 lines, 4967 places
ok  the glossary loads: 8 categories, 76 articles
ok  the application icon is found: 69,716 bytes
ok  the sound card is reachable: 37 audio devices
ok  the window opens: 1180 x 760, with its icon
```

It does not cover the PyInstaller bootloader, and it cannot cover whether
Windows will let the thing start. Those need a machine where the build can
run.

### Two measurements worth keeping

- **The bundle is 267 MB in 428 files, and Qt is 101 MB of it.** SciPy is 48,
  NumPy's libraries 21, SciPy's another 20, nrsc5 7, the basemap and the driver
  under 2 between them. Qt's Mesa software OpenGL fallback alone is 20 MB and
  is kept: a radio that shows a black window on a machine with poor graphics
  drivers is a worse failure than a larger download. Excluding the Qt
  subsystems the app never imports is worth having and does not move the
  headline number, because most of what remains arrives as a dependency of
  something that *is* used — Qt6Quick and Qt6Qml are there because the virtual
  keyboard input plugin needs them.
- **Smart App Control's verdict on a new file is not always immediate.** A
  freshly written copy of `scipy/stats/_rcont/rcont.pyd` — byte-identical to
  one that had loaded a minute earlier — was blocked on first import and
  loaded normally on the next attempt. So a build can fail once and pass
  afterwards for reasons that have nothing to do with the build. Worth knowing
  before spending an afternoon on a heisenbug: it is the reputation lookup
  catching up, and it applies to *any* binary the build has just written.

### What is left

- **Nobody has run the packaged executable.** Not on this machine, and not on
  any other. The bundle is verified as far as it can be verified without
  starting it. Anyone with a Windows machine where Smart App Control is off —
  an in-place upgrade to Windows 11 rather than a clean install has it off —
  can settle it by double-clicking `dist/BetterSDR/BetterSDR.exe`.
- **The setup path has been run on one machine.** From a clean copy of the
  checkout with the system Python 3.14.2, it built the environment, installed
  thirteen packages, found the dongle and opened the window — but that machine
  already had a working driver, a good network and no proxy. The failure paths
  it writes messages for have not each been provoked.
- **`core/installer.py` is still not written.** Amendment 1's bundled
  `wdi-simple.exe`, which would bind WinUSB from inside the app, remains the
  gap between "cloned the repository" and "hearing something" for a
  first-time user. The setup script makes that gap visible rather than
  closing it: it runs the driver check and prints the remedy.
- **The `drivers/win-x64/` licence texts are still not in the repository.**
  The RTL-SDR Blog release ships them and this copy does not. That is an
  obligation on the repository as it stands, not only on a packaged build,
  and it is the one open box in THIRD-PARTY.md.


## Amendment 18 — Zadig first, and one name to remember (2026-08-31)

### What prompted it

A second machine, and one sentence: *"I did the zadig steps and it solved all
my issues right away."*

Amendment 17 left the install as a clone and one command, with the driver
treated as a problem to be *diagnosed* — `tools/setup.py` builds an
environment, installs thirteen packages, runs the driver check, and only then,
if the check fails, does the user meet Zadig at all. That ordering is defensible
as engineering and indefensible as a first experience. It arranges for a
beginner's first two minutes with the project to end in a failure, and then
offers the actual instructions as the remedy for it.

The dongle needs WinUSB on interface 0. That is true before any of the software
exists, it takes three minutes with a tool that needs no installing, and once it
is done everything downstream simply works. It is a step, not a fault.

### The new shape

Four steps, written out in **`Getting Started.txt`** at the root of the
checkout:

1. Plug the dongle in.
2. Clone the repository (Python 3.12+ installed).
3. Run Zadig — Options → List All Devices, **Bulk-In, Interface (Interface 0)**,
   WinUSB, Replace Driver.
4. Double-click **`BetterSDR.cmd`**.

Three things follow from that, and each of them is a decision rather than a
detail.

**The instructions are a plain `.txt` in the checkout.** Step 3 happens before
anything is installed, possibly before the user has looked at GitHub's rendering
of anything, and certainly before the app can tell them anything. The only
document that can be read at the moment it is needed is one that opens by being
double-clicked in Explorer. Hence a text file, CRLF, with a `.gitattributes`
that keeps it that way — and hence the README carrying the same four steps
rather than replacing them with a link.

**`BetterSDR.cmd` is the only name.** It installs the first time and starts the
app every time after. Two names — one to install, one to run — is one more
thing to remember than a beginner has spare, and it is the kind of distinction
that is obvious to the person who built it and to nobody else.

**The second run has to feel like a launcher.** That is the warm path in
`setup.py`'s `main`: if the environment is there and the package imports, print
one line and start the app. No banner, no four numbered steps, no driver check.
An installer that reprints its progress on every launch is a launcher nobody
believes, and the user stops reading it — which matters on the day it has
something real to say.

`installed_and_ready()` is the gate, and it is a single subprocess import. It
answers all three questions `build_environment` asks separately — a missing
interpreter, an environment built by a Python since upgraded away, an install
interrupted halfway — because none of those can import the package. Anything it
cannot answer falls through to the long path, which is the one that explains
itself. Measured at **0.3 seconds** before the app itself starts. (`--check`
on a warm environment takes 1.8 s, and every bit of that is the driver check
and its capture test.)

### What setup no longer claims to be

It is not part of the driver story. It runs the check and reports the result,
and when the result is bad it points at step 3 of `Getting Started.txt` rather
than reciting a remedy of its own. `doctor.py` still carries the full Zadig
walkthrough, because the case it exists for — skipped, or done on interface 1 —
is still real. It is the second line of defence now instead of the first.

`core/installer.py` (Amendment 1) is correspondingly less urgent. It would
*remove* step 3, which is worth having, but it is no longer closing a gap
between "cloned the repository" and "hearing something": step 3 closes that,
and it closes it with a tool the user can see working. It also brings a
signed-binary problem of its own to a project that has just spent a phase on
exactly that.

### One small thing that had nowhere else to go

`Exact sample rate is: 1488375.071248 Hz`, on the console, once per HD Radio
session.

librtlsdr prints it from C whenever the RTL2832U's divider cannot hit the
requested rate exactly. Every rate the radio normally uses is exact, so in
practice it is the HD Radio rate and nothing else, and it says only what
`decode/hdradio.py` already knows. It is also unreachable from Python:
the DLL writes to file descriptor 2 directly, so `sys.stderr` never sees it and
`contextlib.redirect_stderr` does nothing at all.

`native.quiet_driver` borrows descriptor 2 for the length of the call, and
**filters rather than mutes**. That is the whole point of it: the DLL's other
messages are `usb_claim_interface error %d`, `No supported tuner found`,
`Failed to submit transfer %i` — every one of them a fault worth seeing. A mute
would have taken those with the noise, and the failure it produced would be
silence at exactly the moment somebody needed a message. So the captured output
is written back minus the one known-noise line, and the known-noise list is one
line long and should stay that way.

The two lines the driver prints when it opens — `Found Rafael Micro R828D
tuner` and `RTL-SDR Blog V4 Detected` — are deliberately left alone. They are
the driver confirming the fork detection that `native.py` exists to get right.

### What is left

- **Nobody has walked the four steps on a clean machine.** They were assembled
  from a machine where step 3 was done in August and a second machine where
  doing it fixed everything. The claim that a beginner can follow
  `Getting Started.txt` unaided is the one that matters and the one not yet
  tested.
- **What Windows would have said about `--recreate` from inside the
  environment is still unknown.** The guard was driven for real against a
  clean copy of the checkout - it refuses, names the fix, and leaves the
  environment where it is - but the failure it prevents was never provoked.
- **Everything Amendment 17 left open is still open** — the packaged executable
  is still unstarted, the setup script's failure paths are still not each
  provoked, and `drivers/win-x64/` still lacks its licence texts.

## Amendment 19 — Repro-Radio, and what a title is not enough to prove (2026-08-31)

### What was asked for

> When enabled, automatically record strong signals while tuned into a
> specific frequency. Store them in a modern, lossy, highly compatible
> compression audio file format. Use the naming convention
> `RR-[Frequency]-[startTime]-[endTime]`. Show a "Maximum recording time"
> feature in hours/minutes.
>
> When on an AM/FM frequency, have an option to record the music, and just the
> music. Save individual songs as audio files, tagged with RDS data (excluding
> advertisements). If duplicate songs are recorded append a number to the end
> of the file name so the user can pick the best one to keep, since the DJ
> might be talking over one or the other. Keep up to five copies of the same
> song, if the song is played an additional time, don't save it.

Four things were settled with the user before any of it was written: **MP3**
rather than Opus or AAC; the **squelch with a hang time** as the gate rather
than a threshold of its own; **two** time caps rather than one; and, on a
station with no usable RDS, *"capture the audio, and treat it like any other
frequency"* — which is to say song capture is an FM-with-RadioText feature and
everything else simply gets recorded normally.

### Why MP3, when Opus is better

Because the question is not about the codec. Every recorder in the app until
now has written WAV, which is what a *measurement* wants: no decisions, byte
exact where it matters. Repro-Radio is the first thing here that is not a
measurement — it runs unattended for hours and it fills somebody's music
folder — so the two things that matter are that it is small enough to leave
running overnight and that every device they own will play it without being
told how.

Opus is better per bit and AAC is better per bit. Neither shows a title in
Windows Explorer, and one of them will not play in a car. At 128 kbps the
encoder is nowhere near the limiting factor anyway: an FM broadcast arrives
with 15 kHz of audio bandwidth and its own noise floor, both coarser than
anything the codec is doing.

Three properties of MP3 turned out to be load-bearing rather than incidental:

- **There is no header to fix at the end.** A file is a run of frames, so a
  recording cut short by a crash or a pulled dongle is a playable file that is
  merely shorter than intended. That is what makes the in-progress name a
  *rename* rather than a rewrite — and it is exactly what the WAV recorders
  cannot do, which is why `Engine.stop` has always had to close them before
  joining the thread.
- **The encoder is cheap.** 6.8 ms per second of 48 kHz stereo on *noise*,
  which is the worst case a lossy encoder can be handed. 0.7% of a core,
  against the WFM demodulator's 6.3%, so it runs inline on the DSP thread like
  the WAV writers with no queue and no thread of its own to get wrong.
- **`lameenc` and `mutagen` are ordinary PyPI wheels** — a 157 KB statically
  built LAME and a pure-Python tag library. That matters more than it sounds:
  Amendment 17's whole conclusion was that nothing on the install path may be
  a new unsigned binary, and a bundled `ffmpeg.exe` would have put the project
  straight back into the Smart App Control problem it had just escaped.

### The clips are the easy half

While the squelch is open, write. When it closes, keep writing for a hang time
— the gap between two overs is silence on the same channel, and a file per
sentence is not what anybody meant. Same reasoning as the monitor's release
timer, and the same failure if it is too short.

`squelch_open` of `None` means no squelch is set, which is the normal state on
a broadcast band. That is treated as **permanently open**: the user asked to
record this frequency, and the honest reading of "nothing is gating this" is
not "record nothing".

Two findings from building it:

**The minimum-clip guard has to measure signal, not file length.** The first
version discarded a recording shorter than 1.5 s, which with a 3 s hang time
could never discard anything at all — every file is at least the hang long. It
counts how long the *gate* was open instead, at half a second, which is
shorter than the shortest thing anybody says and longer than a click.
`test_a_noise_burst_that_opened_the_squelch_is_thrown_away` and
`test_a_short_transmission_is_still_a_transmission` are the two sides of it.

**The per-recording cap is enforced by Repro-Radio, not by
`RecordingLimits`.** Handing `max_seconds` to the recorder would have it stop
itself, and then the only way to tell "roll over to the next file" from "the
disk is filling" is to compare the message string. So the recorder's own stop
now means exactly one thing — the size cap or the disk — and it is always
worth reporting.

`audio/record.py` grew a `_Recorder` base for the limits and the disk guard,
because a recorder that runs unattended for hours is precisely what those were
written for and a second copy would be a second copy to get wrong. Duration is
counted in *frames* there rather than derived from bytes: that is the one
assumption a WAV writer may make and an MP3 writer may not.

### The songs are the hard half, and four things were wrong first

A song is the stretch of broadcast between two changes of RadioText, saved
separately and tagged. That sentence is almost entirely wrong, and each way it
is wrong took a scenario to find.

**RadioText is late, at both ends.** The station's playout updates it some
seconds after the song starts, so a recording that began at the text change
misses the intro of every song. The audio is therefore held in a rolling
buffer and the boundary placed *backwards*: at the last moment the sound
changed between speech and music if there was one, and at a fixed lag if there
was not. The same instant ends the previous segment and begins the next, so a
segue is cut once rather than twice and neither side is counted in both files.

That is also why the song file is **not written as the audio arrives**. It is
written from the buffer, deliberately running 25 seconds behind, so that when
the boundary turns out to have been twenty seconds ago something can still be
done about it. Writing in real time and trimming afterwards is not available:
an MP3 is a stream of frames and there is no going back into one.

**A change of text is not a change of song, and this was the failure that
would have shipped silently.** A great many stations alternate their slogan
with the title every few seconds. Treating each flip as a boundary produces
nothing but eight-second fragments, every one below the minimum song length —
so the feature runs, the button lights up, and nothing is ever saved. Nobody
would report that; it looks like a station that plays no music. A song is
therefore identified by its *tag*: the segment stays open while that same tag
keeps coming back, and closes only when a different one is announced or the
title has been absent for 20 seconds.

**Telling the slogan from the title cannot be done one string at a time.**
`The Best Music Variety` and `Rush - Tom Sawyer` are equally well-formed, and
some stations' slogans parse as an artist and a title outright. Three rules
were tried:

1. *Seen three times before ⇒ the station.* Works all afternoon and then
   quietly refuses to record the third play of somebody's favourite song —
   which is exactly the copy the five-copies rule promised them.
2. *Came back quickly, and its last stretch was short.* This brands the **song
   title** on an alternating station, because there the title's stretches are
   eight seconds too. Found by scenario, not by reading.
3. *Has gone on turning up for longer than a song could last, and has never
   once been left up for as long as it takes to announce one.* This is the
   one. A slogan does both; a title can do neither. Fifteen minutes and
   forty-five seconds, with a ten-minute absence starting the clock again so a
   track replayed in the evening is a fresh occasion.

**A title is not enough to prove a song, and this is what keeps
advertisements out.** An advertisement break is a stretch of RadioText too,
and `Bobs Motors - Best Deals In Town` parses perfectly. So the audio has to
agree: `scan/voice.py` — built for the monitor, and reused here unchanged —
reads a verdict off 0.8 s of audio once a second, and a segment is kept only
if most of it measured as music. The two checks are independent, which is the
whole point: an advertisement has to pass both, and it fails both. The status
line says so in words — *"Bobs Motors - Best Deals In Town did not sound like
music (5% of it did), so it was not kept."*

### Five copies, and counting them from the folder

Up to five, numbered, then nothing. The count is taken from the **filesystem**
rather than from the index, because pruning a folder down to the best take is
exactly what this feature expects somebody to do — and a count that did not
notice would mean that song was never recorded again, which looks like the
station simply not playing it.

The index lives in the songs folder rather than in `%APPDATA%`, so moving the
music folder takes its memory with it and deleting the folder resets the
feature. A corrupt one is an empty one, same rule as `core/settings.py`: this
is called on the DSP thread, and raising there would end an unattended session
over a metadata problem.

`key_for` folds case, accents and punctuation, and a test caught it folding
`Guns N' Roses` to two spaces where `Guns n Roses` folds to one — which would
have given each spelling five copies of its own. What it deliberately does not
fold is anything in brackets: a radio edit and a live version are different
recordings, and somebody choosing between five copies wants to be able to
tell.

### Two smaller decisions

**The volume knob must not reach the file.** `dsp/chain.py` applied volume,
mute and the limiter in one expression at the end of `process`. It is now
`body` then `output`, and Repro-Radio taps `body` — after the AGC, before the
volume — so an unattended session recorded at a whisper is not a folder of
whispered files, and muting the speakers does not silently produce hours of
zeros. The Record audio button still records `process`, because a manual
recording is a record of a listening session and that *is* what was heard.

**A borrowed radio is noticed by its silence, not by a call.** A sweep, the
aircraft screen and a monitor session all `continue` past the audio path
entirely, so they simply stop feeding Repro-Radio. Rather than add a line to
each of them — and one more to remember for whatever borrows the radio next —
`feed` treats more than two seconds without a block as an interruption and
closes what was open, the same as a retune. The rolling buffer is why it
matters rather than merely being tidy: it finds positions by elapsed time, so
one left spanning an excursion would place a song boundary in audio captured
at 1090 MHz.

**The file is opened lazily**, once a segment has lasted 20 seconds. Nothing
is lost by waiting because the audio is in the buffer either way, and it means
a station whose text fragments writes no files at all rather than creating and
deleting one every eight seconds — and a song refused by the five-copies rule
never touches the disk.

### What is left

- **Not yet run against a real station.** Everything above was found against
  synthetic air: four station behaviours driven end to end through the real
  encoder, the real `voice.py` and the real state machine, plus 75 tests. None
  of that is a broadcaster. POCSAG was in exactly this position on 2026-08-29,
  and ADS-B's surface-versus-airborne CPR fault was invisible to every
  synthetic test. **The check is: leave it on 94.9 for an hour with songs on,
  and see whether the files in `Songs` are songs, whether their boundaries are
  where the music starts, and whether any advertisement got through.**
- **The known limitation is written down rather than hidden.** On a station
  whose slogan *also* parses as an artist and a title, the first quarter of an
  hour produces fragments and may keep one wrongly-named file, because until
  the slogan has outlived a song there is no evidence separating them.
  `test_the_station_is_only_learnt_after_a_song_has_gone_by` asserts it, so
  changing it is a decision rather than a surprise.
- **HD Radio carries better metadata than RDS and is not used.** `HdState`
  already has the title and artist, from a decoder that is never wrong about
  them. Song capture is deliberately RDS-only for now; extending it is a small
  change to `_service_repro` and a question about what an HD session's five
  seconds of acquisition does to a boundary.
- **A long article can hijack the Learn search.** Adding `repro-radio` made it
  the first result for *"what does squelch mean"*, because `search()` requires
  every word to match and only falls back when the strict pass finds nothing —
  so the first article long enough to contain "what", "does" and "mean"
  monopolises every question-shaped query. Worked around by rewording the
  article; the underlying behaviour deserves its own fix, and stopwords are
  probably the answer.
- **The frozen build has not been rebuilt.** `lameenc` and `mutagen` are
  ordinary imports so PyInstaller's analysis should find them without hidden
  imports, but that is a prediction and not a measurement, and the packaged
  executable still cannot be started on this machine anyway.

## Amendment 20 — Repro-Radio meets a real station (2026-08-31)

### What was reported

> The radio repo feature doesn't seem to be separating songs. It also needs to
> not record commercials. Also the timestamps on files should be a bit cleaned
> up, maybe more like `[month][day][hour][minute][seconds]` (all just two
> digits).

...and, once it was saving files, two more:

> you've been getting the title and artist switched in the mp3 metadata
>
> also the mp3 files sound terrible / probably too much compression / digital
> radio is already very compressed, i'd say look up what the broadcast
> standard is and keep that

Amendment 19 shipped this feature against synthetic stations and said so
plainly: *"Not yet left running on a real station."* Eight minutes on 96.5 MHz
produced one clip and no songs at all. Everything below is what a real
broadcaster does that a synthetic one did not, and it is the same lesson
ADS-B's surface-versus-airborne CPR fault taught on 2026-08-28.

### The bug, and why every test passed

`RdsState.text` is the RadioText buffer *as it stands*. RDS fills it four
characters at a time, sixteen segments to a message, and the decoder published
whatever was in it. Watching 96.5 for two minutes:

```
[   1.5] '96.5    k FM - The R'
[   1.8] '96.5    k FM - The Real Slim'
[   2.3] '96.5    k FM - The Real Slim Sha        nem'
[   8.3] '96.5 Jack FM - The Real Slim Sha     Eminem'
[  16.3] '96.5 Jack FM - The Real Slim Shady - Eminem'
```

Every one of those parses. Each is a different "song", so the segmenter closed
whatever it had open and started again — several times a second, never once
reaching `MIN_SONG_S`. The feature ran, reported nothing wrong, and saved
nothing.

The synthetic station in `tests/test_repro.py` hands over whole strings,
because that is what a caller *thinks* RadioText is. Nothing in 75 tests could
have caught this, and no amount of testing the segmenter would have: the fault
is one layer down, in what the decoder claims to be offering.

`RdsState.text_steady` is the fix. A display is welcome to watch a message
fill in; anything reading it as data waits. Two things make it hard:

- **A great many stations never toggle the A/B flag**, so nothing clears the
  buffer and a shorter message leaves the tail of a longer one behind. What
  stands in for the flag is noticing that a segment carries something
  different from what is already stored — but only for a segment already had
  in this pass, because on the first assembly every segment differs from the
  spaces underneath it.
- **Covering the last character written is not covering the message.** The
  buffer is spaces underneath, so four segments cover everything there is. A
  carriage return, a full sixteen-segment pass, or a segment arriving again
  unchanged — one of the three has to say there is no more coming.

### Three fields, not two

96.5 transmits `96.5 Jack FM - The Real Slim Shady - Eminem`. Splitting on the
first separator gives an artist called `96.5 Jack FM`. So the message is cut
on *every* occurrence, the fields that are the station naming itself are
dropped, and exactly two have to be left. Three unrecognisable fields are
refused rather than guessed at: `A - B - C` is `Station - Title - Artist` on
one station and `Artist - Title - Part 2` on another.

Recognising the station's own field has an immediate rule and a learnt one.
The immediate one is the dial position — the frequency the receiver is tuned
to, which is how most US stations identify themselves, and which needs no
history. The learnt one is a value that keeps company with too many different
songs, and it needs a *share* as well as a count: after a second Eminem song,
`Eminem` has two sets of companions exactly as the slogan does. What separates
them is that the slogan is in nearly every message.

### Which half is the artist

The one question the string cannot answer, and the user found it before the
learner did. Two message shapes, two conventions:

- `A - B` with nothing set aside is `Artist - Title`. Near-universal.
- `Slogan - A - B` is a station *announcing what is on* rather than labelling
  a file, and reads the other way round — "on 96.5 Jack FM: Seven Nation Army,
  by the White Stripes".

Every message measured on the one station available puts the title first, and
treating both shapes alike named every file on it backwards. That is a prior
rather than a fact, so the learner can still overturn it, from the only
evidence in the stream: an artist comes round again with a different song, and
a title does not.

### A song ends when the music stops

The second live session saved `Teenage Dirtbag` twice — copy 1 and copy 2 of a
record played once. The station had dropped its own title for 32 seconds in
the middle of it, and `TAG_GAP_S` closed the segment on the gap alone. So the
rule is now the title being gone **and** the music having stopped, with
`TAG_LOST_S` as the backstop for a station that stops naming anything and
never stops playing.

Two smaller things fell out of the same session:

- **A boundary must never be further back than the file already reaches.** The
  writer runs `WRITE_LAG_S` behind and an MP3 cannot be rewound, so an older
  boundary silently *appends* whatever came next instead of trimming it.
- **`_sound_changed` fired on every one-second flicker.** Real music does not
  read as music every second — twenty-seven blips of `tone` or `data` inside
  one song — so the last change of reading is a boundary placed at random. The
  questions are "when did this music start" and "when did it stop".

### The advertisement test was measuring the wrong thing

Amendment 19 kept a segment only if most of it measured as music. Raising that
to catch advertisements was the first thing tried and it was wrong. Measured
over a quarter of an hour, five real songs and two real breaks:

| | music | speech |
|---|---|---|
| Notorious B.I.G. — Juicy | 0.30 | 0.05 |
| Teenage Dirtbag | 0.53 | 0.00 |
| Teenage Dirtbag | 0.67 | 0.03 |
| Beck — Loser | 0.53 | 0.00 |
| Beck — Loser | 0.46 | 0.04 |
| advertisement break | **0.14** | **0.18** |
| news and advertisements | **0.37** | **0.25** |

The music shares overlap outright — a rap record read as music less often than
a news bulletin did, because `scan/voice.py` calls a drum machine `data` — so
`MIN_MUSIC_SHARE` at 0.6 refused four of the five songs. The speech shares do
not overlap at all. `MAX_SPEECH_SHARE` is 0.10, between them with a factor of
two either side; `MIN_MUSIC_SHARE` drops to 0.25 and stays a floor rather than
a test. `test_the_thresholds_sit_between_what_was_measured_off_air` keeps the
readings, so anybody raising the music threshold to catch a break finds out
here rather than from an empty folder a week later.

The real first line of defence is the text. 96.5 sends `Accident? Boohoff Law.
Better Off With Boohoff! - 96.5 Jack FM` during a break: the station field is
dropped, one field is left, and no song is claimed at all.

### Why the files sounded bad, and what "keep the broadcast standard" means

Not the bitrate on its own. **Analog FM stereo is band-limited to 15 kHz** —
the 19 kHz pilot has to sit above the audio and the standard leaves it nowhere
else — so everything a demodulator produces above that is hiss the transmitter
never sent. Hiss is the single most expensive thing a lossy encoder can be
handed: it looks like signal at every frequency and there is nothing to mask
it behind, so the bits go there instead of on the record. At 128 kbps that was
audible as cymbals and reverb tails turning to a warble.

So the input is cut at 15 kHz first — `filters.LowPass`, flat to 14 kHz,
−19 dB at 16–18 kHz, −50 dB above 19 kHz, because `lameenc` exposes no lowpass
setter and LAME's own sits above the broadcast limit at every rate this uses.
The rate then only has to carry what the broadcast contains: an HD Radio
hybrid simulcast carries its whole digital payload in about 100 kbps of HDC
and the local HD1 measured 92, so **160 kbps** of MP3 over a 15 kHz source is
well clear of the thing being recorded. 20 kB a second, against the mono WAV
recorder's 96.

### Names

`RR-96.500MHz-0831143012-0831143145.mp3` — month, day, hour, minute, second,
two digits each, in **local** time. Every other timestamp the app writes is
UTC and should stay that way; these are the one set of files a person reads a
time off directly, and a recording made at eight in the evening that calls
itself the next day cannot be matched to what they remember hearing. The year
is in the file's own date. Two files landing on one name across a
daylight-saving change are numbered by `_free_path`, which already existed for
exactly that class of collision.

### What is still not known

- **A station that writes `Artist - Title` after its own slogan.** That is the
  case the order learner exists for, and no local station does it, so the
  learner has been driven only by tests.
- **A station whose slogan carries no dial position.** Recognising it costs
  two songs, and 96.5 puts its frequency in every message.
- **Whether `text_steady` ever refuses a station outright.** A broadcaster
  that sends neither a terminator, nor sixteen segments, nor a repeat would
  never settle — none was found, but none was looked for beyond one station.

## Amendment 21 — A window that fits, and tuning without a wheel (2026-09-02)

### What was reported

> Please touch up the ui to allow for all elements to be easily seeable and
> adjustable. For example, right now on the listen screen, the right hand side
> widgets currently go off the edge of the screen. Also on the aircraft view,
> when an airplane is clicked on, make the list view at least 1/3rd of the
> screen. Also please add buttons to either side of the frequency to allow for
> manual tuning via buttons, if the user doesn't have a scroll wheel (like on a
> laptop touchpad) it makes it hard to manually tune.

Three faults, and the third is the serious one: the app's primary tuning
control could not be operated by a large fraction of the machines it runs on.

### The control column was 33 px too narrow, and had been since Phase 3

`widgets/panel.py` already carried a note about a combo box that demanded
278 px of a 250 px column, and the cure — `fit_to_column`, which stops any one
field asking for more than the column has. That was the right fix for the
wrong half of the problem. What sets the width is not the widest *field*, it
is the widest *row*: a caption, the spacing between the columns, and a field.
Measured at Expert on this machine that is **293 px**, and the vertical
scrollbar the column always has takes **12** more. `PANEL_WIDTH` was 272.

The 33 px went off the right-hand edge, because horizontal scrolling is off
and a `QScrollArea` cannot shrink a child below its minimum. What it cost was
every spin box's arrows, the right edge of every combo box, and — invisibly,
because nobody knew they were there — **the question mark beside every row
that offers an explanation**. The Learn tab's own way in was off the edge of
the screen it was built for.

So the width is measured rather than declared. `ControlPanel.fit_to_contents`
asks the built layout what it needs and adopts that as the minimum. Three
things about that measurement are not obvious, and all three were found by
getting them wrong first:

- **Measure at Expert, not with every row visible.** A hidden row is not in a
  layout's minimum, so measuring after `set_level(SIMPLE)` sizes the column
  for three controls and cuts Expert off — the original fault, arriving by a
  new route. But measuring with *everything* visible is worse, not better: it
  includes rows no level ever shows at once, and gave **381 px** for a column
  that can never display more than 293.
- **A scrollbar that has not been shown is 100 px wide.** `QWidget.width()`
  before the first show is the default, whatever the widget is. Asking the
  scrollbar how wide it *was*, rather than how wide it wants to be, made the
  column **88 px** too wide and nothing on the screen said why.
- **A `QScrollArea` is horizontally Expanding by default**, so in a splitter
  it takes its share of every pixel the window grows by. At Simple, where
  three controls are showing, that had the column half as wide again as it
  needed to be. `Preferred` keeps it at the width it asked for; dragging the
  handle still overrides it, which is what a splitter is for.

The column is a splitter pane now rather than a fixed one — "easily
**adjustable**" was half the request — with its measured minimum as the floor
and 520 px as the ceiling, because nothing in it gets better with more room
and a control column half the window wide is a worse screen than a spectrum.
The width is remembered in `panel_width`, clamped on the way back in by that
same measured minimum: a width saved by an older build, or on a machine with
a different font, must never be able to cut a row off again.

### A control hidden alone leaves half a row behind

`Section.add_wide` wraps a control in a row of its own when it carries a
question mark. `setVisible(False)` on the control then hides the control and
leaves the question mark floating in the column with nothing to its left,
which is what the HD Radio subchannel row did on every station that does not
carry HD — visible in the first screenshot taken of this work and, once seen,
obviously wrong. `panel.set_row_visible` is the way to hide a row, and the row
is remembered on the widget as a Qt property rather than a Python attribute,
because the C++ object's Python wrapper is not guaranteed to be the same one
twice.

### Tuning without a wheel

The digit-wise readout is the fastest tuning control in any SDR application
and `widgets/frequency.py` says so. It was also, until now, the *only* way to
tune by hand at a granularity of the user's choosing, and it was operated
exclusively by the mouse wheel — which on a laptop is a two-finger trackpad
gesture a beginner may never have used deliberately. An application whose
whole argument is that a beginner should not have to know things had put its
primary control behind one.

Three ways in now, and the readout keeps its wheel:

- **Each digit is two buttons.** Clicking its upper half winds it up and its
  lower half down, by the decade the wheel would have moved. The highlight
  follows the half under the pointer rather than the whole digit, so what a
  click is about to do is visible before it happens.
- **A step button either side of the readout**, inside the Discover-list
  buttons that were already there. They are captioned with the size of the
  step — "− 200 kHz" — because that is the only thing about them worth
  knowing, and they auto-repeat, which is what makes them a substitute for a
  wheel rather than a token gesture towards one: the FM band is a hundred
  channels, or about four seconds of holding one down.
- **The step is the band's own channel raster** where it has one, so a press
  is one station on FM broadcast and one channel on Marine VHF. Where a band
  states no raster the step is the largest on a fixed ladder that still fits
  inside the channel being listened through — a step narrower than the filter
  moves the readout without moving the station out of it, and one much wider
  walks past things without ever hearing them.

`step_frequency` snaps before it steps, for the same reason click-to-tune
snaps at all: arriving on 98.437 MHz from a click on the spectrum and pressing
up should give 98.5, which is a station, rather than 98.637, which is nothing.

The readout also has a minimum width now, taken from its own font metrics.
Without one it is Expanding with no floor, and a narrow window squeezed the
digits until they were painted over the buttons either side — which reads as a
rendering fault rather than as a window that is too small. The window itself
has a minimum of 900 × 600 for the same reason.

### The aircraft list

A `QSplitter` opens at the size hints of its panes, and a list of cards hints
at almost nothing until there are cards in it — so the aircraft screen opened
with the map at 87% and the list as a 60 px strip showing the top of one row.
The stretch factors that were meant to make it 3:2 never applied, because
stretch decides how *extra* room is shared out rather than what the opening
sizes are. Stated outright now: 60/40 on arrival.

`_reveal` used to give the list a share only when it had been dragged fully
shut. Now it does so whenever the list has less than a third of the **screen**
— a third of the splitter is a quarter of the window, because the heading and
the button above it are a fifth of it, and this is a promise about what
somebody sees. It is never taken back down: a list dragged larger stays
larger. The map keeps at least 40% of the splitter whatever happens, because
the click that asked for this landed on it.

The map's own right-hand longitude label is dropped rather than drawn off the
edge, which is the same rule as the ribbon's: half a longitude is not a
smaller label, it is a wrong one, and the meridian line still says where it
is.

### What is not covered

Every layout above was driven through the real widgets on the real Windows
font stack and photographed, at 900 × 600, 1000 × 640 and 1180 × 760, at all
three levels. None of it has been seen on a high-DPI display at 150% or 200%
scaling, where the fonts are larger and the measurement — taken from the font
metrics at run time, and so it should follow — has not been checked. The
offscreen Qt platform is no use for this: it ships no fonts and overstates
every string's width by a factor of two, which is worth knowing before
anybody tries to screenshot this app in a test.

Nor has any of it been used with a dongle attached. Nothing here touches the
engine, the reader or a device call — the tuning buttons go through the same
`FrequencyDisplay.set_value` the wheel does — so the risk is that a button
does nothing rather than that the radio does something unexpected.

## Amendment 22 — A control column that folds, and one recorder instead of two (2026-09-09)

### What was reported

> Let's update the listen mode UI a bit. First, let's make all of the right
> hand widgets a bit more modular, so each section/widget can be collapsed if
> the user doesn't want to see them. Let's also combine and re-organize the
> "audio" and "radio" sections. Also let's remove the regular "recording"
> section, since repro-radio already covers that.

Three changes to the same screen, and the first two are the same observation
arriving twice: at Expert the listening screen is nine headings and about
eighty rows, and the headings were not the ones a listener would have chosen.

### A fold is not a level, and no level could have done this

Levels answer *how much of the radio do I want to be shown*. That is a
standing statement about expertise, and it is deliberately coarse — Simple,
Standard, Expert, and nothing between them. What was being asked for is a
different question with a different answer every afternoon: **which of it am
I using right now**. Somebody at Expert listening to one FM station wants the
whole dial available and none of it on screen, and there is no level that
means that. Dropping them to Standard to get a shorter column would take away
controls they want, which is the failure mode the whole level scheme exists
to avoid.

So each heading now folds the rows under it away. The heading never goes,
because it is the only way to get them back; the triangle beside it says
which way the next click will go. Folds are remembered by a key derived from
the heading — `section_key`, so a section cannot be added without one — and an
unknown key in the settings file is simply a section this build no longer
has.

**Three things can now hide a row, and they arrive at different moments from
different code.** Its level, set when the view is built and when the level
changes. Its section being folded, set by a click. And the view's own reason:
HD Radio on a build with no decoder, a status line with nothing to say — and
*those* are re-applied on the 30 Hz timer, `_refresh_hd` and `_refresh_recording`
running five times a second. Whoever ran last would otherwise win, and the
one that runs last is always the timer: fold the broadcast section and it
reopens itself within 33 ms, one row at a time, which reads as a section that
cannot be closed rather than as a race. Each reason is recorded on the row —
`panelAllowed` for what the level and the fold permit, `panelWanted` for what
the view has to put there — and the visibility is derived from all of them.
`set_row_visible` is the only way a view is allowed to say so.

**And the heading rule needed a second half.** A section already dropped its
title when the level took every row under it — otherwise Simple mode is a
column of headings with nothing beneath them. The *view* can empty a section
too, and at Simple the broadcast section is the HD Radio rows and nothing
else: tune to the airband and all three go, leaving a title over a gap. It is
the same fault from the other direction, and it arrives five times a second
rather than on a click. So a heading is drawn when some row is both at this
level and filled, and `set_row_visible` walks up to the panel and re-asks
after every change. Walking up rather than taking the panel as an argument is
deliberate: a call site that had to remember would be a call site that could
forget, and what it would leave behind is a heading over nothing — which
looks like the app rather than like a bug, and so goes unreported.

The measurement has the same shape of trap as the level did, and for the same
reason: **a row inside a folded section is not in the layout's minimum**.
`fit_to_contents` already set Expert before measuring, because measuring at
Simple sized the column for three controls; it now opens every fold too, and
puts back what it found. Otherwise a column measured while a section was shut
would be too narrow the moment it opened, which is Amendment 21's fault
arriving by a new route.

### Audio and Radio were the engine's split, not the listener's

The two headings had been there since Phase 3, and the line between them was
where the code changes hands rather than where the activity does: turning the
volume up and moving the dial are one thing, and nobody doing it thinks of
the mode control as belonging to a different part of the app from the volume
slider. Meanwhile "Radio" had grown to sixteen rows spanning three levels and
four unrelated subjects.

Combined, then re-split by what a row is *for*:

- **Sound and tuning** — volume, mute, output device, mode, bandwidth,
  squelch. Everything somebody touches to hear a particular thing at a
  particular loudness. Seven rows, which is what a section a beginner never
  needs to fold should be.
- **Additional tuning** — RF gain and its measurement, filter edge, window,
  the two receiver AGCs, ppm and the calibration assistant, the bias tee, and
  the DC/IQ/offset switches. Everything here is a property of the hardware
  rather than of the station, which is why the old **Receiver correction**
  heading is gone: it was four Expert-only rows sitting directly under nine
  Expert-only rows, and the reader was left to work out what the distinction
  was meant to be.
- **Additional broadcast options** — HD Radio and its subchannel list, stereo
  and the blend, RDS, POCSAG. Every row asks the same shape of question —
  this broadcast carries something extra, do you want it — and not one of them
  changes what the radio is pointed at or how loud it is. It starts at Simple
  because HD Radio is a switch a beginner will reach for, sitting among six
  they will not.

The order was the user's: additional tuning above additional broadcast
options, so the two tuning sections are adjacent.

Nothing was promoted, demoted or removed. Every widget attribute kept its
name, so `_apply_band_defaults`, `_refresh_hd`, `_restore` and `remember` did
not move.

### Two recorders, and the wrong one had the button

Repro-Radio and the Record audio button did the same job, and the button did
it worse in every respect that matters: it wrote WAV at 96 kB/s against 12,
it recorded through the volume control so a folder taped at a whisper was a
folder of whispers, it had no squelch gate and no caps, and it stopped only
when told or when the disk filled. It shipped first, which is the only reason
it was still there. So it is gone, and **Repro-Radio is how the app records
sound**.

`record.py` keeps its audio recorder — `Engine.start_recording(audio=True)`
still works and is still tested — because the argument against the button is
not an argument against the code. What is gone is the second way to ask.

**Raw IQ is not the same offer and does not go with it.** Repro-Radio writes
MP3; nothing else in the app can produce the byte-exact baseband file SDR#,
HDSDR and GNU Radio read back, so removing it would have been a capability
cap dressed up as a tidy-up, which is the one thing this project has said it
will not do. It moved to the end of **Additional tuning**, where it sits with
the rest of the receiver's own output, and it kept its status line.

### What the Learn tab had to be told

Twenty-four articles named a section that no longer exists — `where:` is data
in `glossary.yaml`, which is what made this a rewrite of one field rather
than a search through the views. Two needed more than that:

`audio-recording` could not simply be deleted; three other articles link to
it, and a dead `[[slug]]` renders as prose, so the sentence survives and the
link silently never appears again. It is now an article about how the app
records audio — which is Repro-Radio — and it keeps the WAV-versus-MP3 and
volume-tap distinctions that are still true. The `repro-radio` article opened
by contrasting itself with the Record audio button and now opens by saying it
is the recorder.

Amendment 19's "the Record audio button still records `process`" and Phase
4's "the switch and the subchannel list live in the Audio section" are both
superseded here.

### What is not covered

The whole of this was driven through the real widgets offscreen — every fold,
every level, the timer refreshes against a folded section, and a
remember/restore round trip — and none of it with a dongle attached or on the
real Windows font stack. Nothing here touches the engine, the reader or a
device call: the only engine change is that one caller of
`start_recording(audio=True)` went away.

The column's measured width is unchanged, which the offscreen measurement
cannot confirm — it ships no fonts and overstates every string by about a
factor of two, as Amendment 21 found. What it can say is that the widest row
is still Repro-Radio's own button and not a heading, so the triangle and the
two spaces in front of "ADDITIONAL BROADCAST OPTIONS" are not what sets the
width. That wants one look on the real font stack.

## Amendment 23 — FLEX, and a pager decoder that does not choose (2026-09-11)

### What was found

POCSAG shipped on 2026-08-29 with one hardware check outstanding: tune to a
busy channel in 929–932 MHz and watch the panel. On 2026-09-10 that check was
run and the panel stayed empty — 0 sync words in four seconds of solid
traffic on 929.6125 MHz. POCSAG itself was fine; it read a hospital's pages
off 152.007394 MHz the same afternoon. The 929 MHz band is FLEX, a different
protocol at different symbol rates, and no amount of POCSAG would ever have
found anything there. `decode/flex.py` was written against that capture and
its reasoning is in its own docstring and in the FLEX section of
docs/FACTS.md; this amendment is about how it reaches the app.

### Two protocols, one tap, and why nothing chooses between them

The obvious wiring is to let the band plan say which decoder a channel gets:
929–932 MHz is FLEX, 152 MHz is POCSAG. It is also wrong, in the way that
only shows up later. Both protocols are licensed to the same carriers on the
same channel plan, a network moves from one to the other without telling
anybody, and a private system on 152 MHz is free to run FLEX. A decoder
chosen from a table would read nothing on the day the table went stale, and
an empty pager panel over a busy channel is indistinguishable from a channel
with nothing on it — which is exactly the fault that took a day to notice the
first time.

So `decode/pager.py` runs both. It is the same bargain POCSAG already makes
with its three baud rates — nothing is detected, every candidate hunts, and
whichever finds its sync word answers — and it was allowed only after the
cost was measured. Against the NFM demodulator's 96 kHz output each receiver
idles at 1% of a core; FLEX runs at 3.5% while it is actually decoding; and
forty seconds of solid FLEX in every mode gave POCSAG no sync word while
POCSAG at every baud gave FLEX no frame. Neither can be fooled by the other,
because a false hit would need one protocol's data to spell the other's sync
pattern to within a couple of bits.

It is one object on the demodulator's data slot rather than two, and that is
not tidiness. Amendment 11 gave RDS and POCSAG separate slots because sharing
one would have made them silently exclusive. POCSAG and FLEX are the opposite
case — they are wanted *together* — and the answer is not a third slot but a
single listener that fans out, so the demodulator goes on having exactly one
occupant per slot and the engine goes on attaching exactly one thing. The
fan-out lives in `decode/` because it is a fact about the two protocols, not
about the engine.

### What the screen says

`PagerState` is the two receivers' states side by side and one merged list
of pages, in arrival order, holding the receivers' own page objects — the
pager log tells a page it has shown from one it has not by identity, and a
copy would have been two hundred new messages a frame. `FlexPage` was shaped
like `pocsag.Page` for this reason, and the log reads the fields they share.

The list does not separate the protocols, because a reader does not care
how a message was sent. Where the difference *is* stated is the two places
it is a fact worth having: the status line names the protocol, because that
is the one thing about the channel that is not on any row; and at Expert
each row's detail line opens with it — `POCSAG 1200 bps` or `FLEX 6400/4`,
the latter with which frame of which cycle it was sent in. A FLEX message
whose rest never arrived is shown with an ellipsis rather than held back,
which is `FlexPage.label`'s doing and the log's only job is not to override
it.

The switch is one switch — "Read pager messages (POCSAG and FLEX)" — and the
setting behind it is renamed from `pocsag` to `pager`. An old settings file
loses one boolean to its default, which is on, and that is the right
direction to fail in. The Learn tab gains a `pager` article, which is where
the switch now links and where `capcode` now lands, and a `flex` article
beside the existing `pocsag` one.

### The stream, and why it is earned

The first live run through the engine's own path read the sync words, the
frame numbers and the frame information checksums — and **2–4% of the
codewords**. The decoder had read 76% from last session's capture on the
same channel. The difference was `rtlsdr_read_sync`: a FLEX frame is 1.76 s
sliced whole from one anchor, so the gap between two block reads shifts every
symbol after it, and the capture percentage cannot see a gap that loses no
samples. Switching the reader to the gapless stream HD Radio uses, on the
same channel at the same gain, read **81–100% and 18 messages in twelve
seconds**. HD Radio's fault, HD Radio's cure; FLEX is the second thing in the
app that follows a signal across block boundaries.

So the pager decoder asks for the stream — and then the question is when.
On attach is the obvious answer and the wrong one: two retunes on the stream
measured four audio underruns against none on block reads, because a stream
restart is longer than the jitter buffer, and the pager decoder is attached
on every walkie-talkie, marine and weather channel there is. None of them
should pay an audible blip per retune for a protocol that is not there. The
sync hunter, it turns out, finds frames *through* the gaps — two in the
first ten seconds of block reads — so the stream is earned: `PagerReceiver.
flex_heard` goes true on the first frame read, `_apply_pager_stream` is
asked on every block and submits only on a change, and the retune that
resets the receiver takes the stream away again. A FLEX channel gets its
stream a frame or two late; every other channel is exactly as it was.
Excursions are fenced the way HD is — `_end_pager_stream` where `_end_hd`
goes, `_apply_pager_stream` queued after `_apply_hd` on the way back — and
the transfer is sized from the rate, because HD's 128 KB is 44 ms at its
rate and 273 ms at a narrow window.

### Frames per second is the network, not the receiver

With the stream in, a thirty-second run read four frames where a continuous
transmitter would have sent sixteen, and four alternating runs read 9, 5, 2
and 6 in twenty-four seconds each. Sixty seconds of the channel were
captured and read by a matched filter for the eighty known sync bits, which
is the ground truth the hunter is not: **10 sync words were on the air**, in
bursts of two or three frames with silences of up to twenty-two seconds
between them, and between bursts the discriminator was reading an empty
channel — 3.3 rms with 15% of samples out beyond twice the sync level,
against 1.8 rms and none while keyed. The hunter found nine of the ten. This
network keys when it has traffic and not otherwise; last session's frame
numbers stepping 51, 52, 53, 55 were it skipping 54. Nothing in `flex.py`
changed as a result, and the FLEX section of docs/FACTS.md now says how to
judge the decoder: by codewords intact inside the frames it reads, and by
whether a burst's frames all arrive.

### What is not covered

The engine's own path has read FLEX live — the `DisplayFrame` the screen
reads carried `FLEX 6400 bps   21 messages   100% of codewords intact` — but
the window has not been opened with the dongle attached, so the pager log
has shown a FLEX page only offscreen, fed through the receiver the engine
built for a 20 kHz NFM channel. One check: open the app, tune to 929.6125 MHz
at Standard, and within a burst or two the panel should appear and say FLEX.
If it appears and says POCSAG, or does not appear at all over a busy
waterfall, that is the finding.

Three of FLEX's four modes remain synthetic only; see docs/FACTS.md for
which and what has been seen of each. And the stream has been measured on
one window width: the transfer sizing at a narrow window is arithmetic, not
a measurement.

## Amendment 24 — Songs read off a recording, not off the air (2026-09-15)

*Written in the shape of Amendment 1: why, what is decided, and what it does
not achieve. **All six steps of the sequencing below are built** - see
"Progress" at the end for what each one turned out to be, and for what has
and has not met air.*

### Why

Repro-Radio decides what a song is while the song is still playing, and
nearly everything difficult about it follows from that one choice rather than
from the problem.

A station's RadioText is late at both ends, so the audio has to be held in a
rolling buffer and the boundary placed backwards into it — `_Preroll` is
`MAX_BACKUP_S + LAZY_OPEN_S`, 110 seconds of stereo float, 42 MB, allocated
for the whole session. The writer deliberately runs `WRITE_LAG_S` behind real
time, and `WRITE_LAG_S` is `MAX_BACKUP_S` is `TAG_GAP_S` is 90 s, all three
pinned together because an MP3 is a stream of frames and there is no going
back into one. `_ended_now`, `_announced_at`, `_stopped_at`,
`_ensure_song_file` and the lazy open are all machinery for writing into the
past.

None of that is the hard part of the problem. It is the cost of answering the
question early.

Two faults are worse than a cost, because no amount of care in the live path
can remove them:

- **The station's field order is learnt too late.** 96.5 writes
  `Slogan - Title - Artist` nine times in twelve and the other way three,
  and nothing in the string says which. `TextTracker._artist_at` settles the
  order the first time an artist turns up with a second song, and until then
  every song is named on a guess. Offline, the template is a fact about the
  whole session, known before anything is named.
- **The slogan/title separator needs a lifetime.** A slogan is told from a
  title by still turning up after longer than a song could last and never
  once staying up as long as it takes to announce one. That is a measurement
  over fifteen minutes, so the first fifteen minutes of every session are
  spent without it — the limitation stated at the end of the Repro-Radio
  section of docs/FACTS.md and asserted by
  `test_the_station_is_only_learnt_after_a_song_has_gone_by`. Offline it does
  not exist.

And the recording already exists. `ReproSettings.songs` is a sub-switch of
`enabled`, and `feed()` calls `_service_clip` before `_service_songs`
unconditionally — so whenever song capture is running, a continuous clip of
the whole session is already being written. Nothing new has to be recorded.
What is missing is a note of what the station was saying at each moment.

### Decision

The recorder stops identifying songs and becomes a recorder that keeps notes.
A separate extractor reads a finished recording and its notes and writes the
songs. The live path is **replaced**, not duplicated.

Four new modules, all of them Qt-free except the last:

```
audio/sessionlog.py   writing and reading the companion file
audio/cut.py          frame-accurate slicing and joining, no decoder
audio/extract.py      the two rules over a timeline: songs, and dead air
ui/recordings.py      the window that picks files and runs them
```

`repro.py` keeps the clip recorder, the caps, the disk guard and the
interruption handling, and gains a log writer. It loses `_Preroll` and the
whole song state machine — roughly half of its 1198 lines. The *rules* are
not deleted; they move to `extract.py`, where they run over a timeline
instead of over a live feed. `songtag.py` is unchanged apart from being given
a pre-pass over the whole session before it names anything.

### The companion file

`RR-98.500MHz-0915143012-0915151012.rrlog` beside the audio, same stem, JSONL,
one object a line, **flushed as it is written**. That is the same property
that makes the MP3 naming work: a session cut short by a crash leaves a log
that is merely shorter than intended, and a log that had to be closed properly
to be readable would be the one thing in the feature that could not survive a
crash.

Times are seconds from the first audio sample written to the clip, counted in
**frames divided by the rate — never from a wall clock**. The extractor seeks
into the file by time, and the file's own time base is frames. `_Preroll`'s
docstring already makes this exact point for the live buffer: `audio/output.py`
resamples by up to 0.5% to track the sound card, so across an hour the wall
clock and the file disagree by seconds.

| event | when | carries |
|---|---|---|
| `meta` | first line | format, rate, channels, centre, mode, bandwidth, PI, station, app version, the settings in force |
| `text` | on change | the settled RadioText — `text_steady` gated exactly as `_service_repro` gates it now |
| `song` | on change | the artist, title and album the station *tagged* — HD Radio's Program Service Data; added 2026-09-16, see Progress |
| `v` | every `VERDICT_EVERY_S` | a `scan/voice.py` verdict: kind and confidence |
| `sq` | on each edge | squelch opened or closed, at the exact transition |
| `gap` | on interrupt | something else had the radio, and for how long |
| `end` | last line | why the clip closed |

The verdict tick is what `_measure` already computes once a second off 0.8 s
of audio; it is written down instead of being accumulated in memory. Squelch
edges are logged as *edges* rather than sampled, because a gate that opened
between two ticks is a transmission the sampler would place up to a second
wrong, and a second is the start of a word.

The log is written whenever a recording is running. There is no switch for it:
it is a few kilobytes an hour, it is what makes a recording worth keeping, and
a switch would mean a folder where some files can be worked on and some
cannot, for a reason the user chose months ago and has forgotten.

### Cutting without a decoder

`lameenc` encodes and `mutagen` tags. **Nothing in the project decodes MP3**,
there is no pure-wheel decoder worth adding, and a bundled `ffmpeg.exe` is
exactly what Amendment 17 forbids. So the extractor never decodes anything.

An MP3 is a run of frames of 1152 samples — 24 ms at 48 kHz — so a song is
extracted by copying frames between two boundaries byte for byte. No
re-encode, no generation loss, no new dependency, and 24 ms of boundary
precision against boundaries currently placed to the nearest second. Joining
is the same operation in reverse, because a run of frames is what an MP3 is.
WAV cuts and joins on a sample.

The bit reservoir is the one artefact: a frame may reference bits carried
over from the frame before it, so the first frame after a cut can decode
slightly wrong. One frame, 24 ms, and it lands in the pre-roll ahead of the
kept audio rather than in the audio itself.

This is also why the verdicts go in the log rather than being computed at
extraction time. With them there, the extractor needs no audio at all to
decide *where* the boundaries are; it touches the file only to slice it. What
is given up is re-running with a changed `voice.py` — the thresholds built on
top of the verdicts (`MIN_MUSIC_SHARE`, `MAX_SPEECH_SHARE`, `TALK_SHARE`,
`TAG_GAP_S`) all stay re-runnable, because they are computed *from* the
verdict stream. Freezing the measurement and not the rules is the right way
round.

### Remove silence and static

The second feature is the same machine with a different rule, which is why it
belongs in this amendment rather than a later one.

`scan/voice.py` already answers with `NOISE` and `SILENCE` beside `VOICE`,
`MUSIC`, `TONE` and `DATA`. So "dead air" is not a new measurement — it is
the verdict stream read for a different purpose. A segment is **kept** where
the squelch was open, or where the verdict is something other than silence or
static; everything else goes.

That is deliberately not just a level gate, and outside the FM band it is the
whole point. A live squelch is a threshold guessed before the session from a
noise floor that had not been measured yet, and static loud enough to hold the
gate open is still static. Offline, the threshold can be chosen with the whole
recording's statistics in hand, and the character of the audio is available as
well as its level.

Three numbers it needs that the song rule does not: a pre-roll and hang either
side of each kept span, so a transmission does not lose the start of its first
word; a minimum kept length, so a click is not promoted to a file; and a
minimum *gap* length, so the pause between two words is not cut out.

Output is the user's choice of two, because the segment finder is identical
and only the writing differs:

- **Compacted** — one file, the dead air removed. What a long broadcast or a
  quiet channel wants.
- **Per transmission** — one timestamped file each, the way a scanner log
  reads. What marine, airband and walkie-talkie traffic wants.

Neither writes over the original. The recording is the measurement; what comes
out of it is derived, and a derived file that destroyed its source would be
the one place in the app where a second opinion becomes impossible.

### The panel goes back to being a recorder

The control panel section is relabelled from **Repro-Radio** to **Recording**,
and the `Save songs separately` checkbox is removed outright.

That is not tidying up after the refactor; it is the refactor showing up on
screen. "Repro-Radio" was a name for the song feature, and with songs pulled
out of a finished file there is nothing live left for the name to describe.
What the section now does is record a frequency unattended — which is what
`Recording` says and what the button beneath it already said.

Concretely, in `listen_view._build_repro_section` (`listen_view.py:997`):

- `panel.section("Repro-Radio", …)` becomes `panel.section("Recording", …)`.
- `self.repro_songs` and its `add_wide(…, topic="repro-songs")` row go.
- `ReproSettings.songs` goes, with it `_service_repro`'s `if repro.settings.songs`
  branch and the `repro_songs` key in `core/settings.py`. Settings files in the
  wild carry that key; the loader already ignores what it does not know, and
  that is the behaviour to check rather than to add.
- `ReproStatus` loses `songs_enabled`, `song_title`, `song_seconds`,
  `songs_saved`, `songs_skipped` and `last_song`. `radio_text` **stays** — the
  station naming itself is worth showing while recording, and it is now also
  the visible sign that the log has something in it.
- `repro_open` ("Open recording folder") stays, and the new window's button
  goes beside it.

One thing this touches that is easy to miss: `topic="repro-songs"` is the
only user of that glossary slug, so removing the row orphans the article —
harmless by itself, but `ui/learn/glossary.yaml`'s `repro-radio` article
describes a feature that has moved, and `tests/test_learn.py` reads every
`topic=` in `ui/`, so the rename has to be made there in the same pass.

### Where the files go

The `Repro-Radio/` subfolder goes with the name. Three folders, one for what
was recorded and one for each thing that can be made from it:

```
~/BetterSDR Recordings/                 the raw tracks, and their .rrlog files
~/BetterSDR Recordings/Songs/           what the song extractor wrote
~/BetterSDR Recordings/Re-Cut audio/    what the silence remover wrote
```

The shape says what the feature is: a recording at the top, and the derived
things one level down, each named for the question it answers. It also means a
user who never runs an extractor sees one folder of recordings and nothing
else.

`engine.py:428` carries a comment justifying the old subfolder — "an
unattended session produces far more files than the two the buttons make, and
mixing them into one folder would bury the recording somebody took
deliberately." That reasoning is now half stale and half still true, and the
difference matters:

- **Stale**, because there is no manual audio recording any more. Amendment 22
  removed the Record audio button, so what the buttons leave at the root is
  **IQ** — `BetterSDR_20260828_143000Z_98500000Hz_IQ.wav` against a clip's
  `RR-162.550MHz-0831143012-0831143145.mp3`. Two prefixes, two obviously
  different kinds of file, sorting into two blocks in a folder window. They can
  share a folder without either being lost in the other.
- **Still true**, because of the squelch. A four-hour session on a broadcast
  station is four files at the hourly cap. A busy marine or walkie-talkie
  channel opens a new clip every time the hang expires, which is hundreds in an
  afternoon, and an IQ capture taken deliberately *would* be buried among them.
  That is exactly the case "remove silence" exists for, and the honest answer is
  that the per-transmission output belongs in `Re-Cut audio/` — where hundreds
  of files are the point — rather than at the root. Whether the *clip recorder*
  should also stop making a file per transmission and instead write one
  continuous track for the extractor to cut up is worth deciding then, not now:
  it would make the root tidy by construction and it is a change to a path that
  currently works.

**There is no migration, and that is a decision rather than an omission.**
Asked directly, the user said the recordings already on disk are not worth
keeping. So the new layout is simply written to, the old `Repro-Radio/` folder
is left where it is for the user to delete, and no code is written to move
files, count what was moved, or recover from a half-finished move.

That is worth stating because the alternative is not free. `SongLibrary`
counts copies from the filesystem deliberately, so that pruning a folder is
noticed — which means a migration that moved `Repro-Radio/Songs/` without its
index, or moved half of it, would silently let every song already saved earn
five more copies. A migration step here would be more code than the feature it
served, written against files nobody wants. If this changes and the old folder
does need to come across, it is a one-off script and not a first-run path.

### The Recordings window

`ui/recordings.py`, a `QDialog` on the model of `ui/freq_manager.py` — a list,
a few buttons, and all the interesting decisions in a Qt-free module
underneath. Opened from the Recording section of the control panel, beside
`repro_open` (`listen_view.py:1071`), which stays: showing somebody the folder
and offering to work on what is in it are different requests.

Not a fifth page. `MainWindow.PAGES` is four screens somebody lives on, and
this is a thing done occasionally and then closed. *(Overtaken: it became
the fifth page on 2026-09-20, once the songs pane had moved in under the
list. See the progress note at the end of the amendment.)*

A row per recording, reading its log rather than its audio, so the list is
instant however many hours are in the folder: frequency, when, how long, what
station named itself, how many songs the log's text events suggest, and how
much of it is dead air. Multi-select, then **Extract songs** or **Remove
silence**. Songs land in `Songs/` through `SongLibrary.plan` exactly as now —
only the folder it is pointed at changes, so the five-copies rule and its
filesystem count are untouched — and re-cut audio in `Re-Cut audio/`.

A recording with no log — written before this existed, or by the IQ recorder —
is listed and disabled, with the reason on the row. Nothing may look
clickable and then do nothing, and the honest answer here is that the app
cannot read that file rather than that the file is uninteresting.

Level gating: the window and both buttons at every level, because they are
file operations rather than radio controls. The thresholds behind them get
rows at Standard and Expert, in the window rather than in the forty-row
column.

### What is given up

**A session no longer produces songs by itself.** You come back to a recording
and a log, and ask for songs. That is a real change to an unattended feature
and the screen has to say so before the session starts, not after — "a feature
that runs unattended states its limits before it starts".

Automatic extraction on clip close was considered and deliberately not taken.
It would preserve the old contract, but it puts a long piece of work on the
end of a recording that may itself have been ended by the session cap at four
in the morning, and it takes back the one thing the move offline is for: that
nothing is decided until somebody asks, with everything known.

**A song across a clip rollover.** `DEFAULT_MAX_CLIP_S` is 3600, so a four-hour
session is four files and a song can straddle a boundary. The extractor
therefore works on a *session* — consecutive clips at the same frequency with
no `gap` between them — rather than on a file, and the window selects and
reports by session while the folder still holds files.

### Sequencing, and the one real risk

This refactors a feature that was measured working on 2026-09-10: fifteen
minutes, five songs announced, four saved, one file each (Amendment 20). The
risk is regressing that and not noticing, because the new path is tested
against synthetic logs which are exactly the thing that agreed with the old
path's bugs.

So the first step is not the refactor:

1. **Add the log to the live path and change nothing else.** Run a session on
   96.5 and keep the clip, the log, and the songs the live path produced. That
   is the ground truth everything after is checked against.
2. `sessionlog.py` and `cut.py`, with the cutter checked byte for byte against
   a known file.
3. `extract.py`, run against the captured log until it reproduces step 1's
   four songs — then with the whole-session pre-pass turned on, where it should
   do *better*, and the difference is the measurement this amendment is for.
4. Delete the live song path from `repro.py`, and relabel the panel.
5. De-silence, which by then is a second rule over machinery that works.
6. `ui/recordings.py`.

A real captured log is also the test fixture the song segmenter has never had.
`tests/synth_audio.py` fabricates what a station plays, and a synthetic
station is what missed ADS-B's surface-versus-airborne fault. Twenty minutes
of 96.5 as a checked-in log is a few kilobytes and a regression test for every
number in the Repro-Radio section of docs/FACTS.md.

### Progress

**Step 1 was built on 2026-09-15** and has not met air. `audio/sessionlog.py`
is the writer and the reader; `audio/repro.py` opens a log with every clip,
closes and renames it with the clip, and deletes it with a clip too short to
keep. The live song path is untouched, and every existing test still passes
against it. What was built differs from the table above in three ways, each
because the table was written before the code was:

- **A `station` event** beside `meta`. The station names itself some seconds
  after the clip opens, so `meta` carries whatever was known at that instant
  and a change afterwards - name, PI code or programme type - is an event.
- **`sq` carries `null` where no squelch is set**, rather than reading as
  open. The de-silence rule wants to know that the gate was never measuring
  anything, not be told it was open for an hour.
- **The empty text is logged.** When the settled RadioText goes away - a new
  message blanking the buffer - a `text` event with an empty string is
  written, because the live tracker bounds a song by the last moment its
  title was *up*, and that instant is otherwise lost between one message and
  the next.

Also: the verdict tick now runs whenever a clip is open, not only when song
capture is on, off a small buffer of its own rather than the 42 MB rolling
one; and `end` says why - `squelch`, `clip limit`, `session limit`, `stopped`,
`retuned`, `interrupted` or `recorder` - with a `gap` event carrying the
length of an interruption ahead of it.

What step 1 still needs is the run on 96.5: a clip, its log, and the songs
the live path produced from the same session, kept as the ground truth for
step 3.

**Step 2 was built the same day.** `audio/cut.py` walks an MP3's frame
headers once, maps the recorder's seconds onto frames, and writes any number
of pieces of any number of recordings into one file by copying bytes between
frame boundaries; WAV is the same on a sample. `tests/test_cut.py` checks the
MP3 half by arithmetic - a frame every 480 bytes in stereo and 288 in mono,
so a cut is right when it equals the source between two multiplications -
and has `mutagen` read what came out. Two things differ from the section
above, both measured against the encoder rather than read:

- **The bit reservoir reaches two frames back, not one**, nearly always, so a
  cut begins two frames (48 ms) early rather than one, and the audio asked
  for decodes intact. The measurement is in docs/FACTS.md and the number is
  tested against the encoder, not stated.
- **The recorder's clock and the file's differ by LAME's delay** - 1105
  samples, a frame's worth - so `t` in the log is mapped onto a frame with
  that offset in. Nothing here can measure it, and being wrong costs one
  frame.

`lameenc` writes no Xing or Info frame, which the section above did not know;
a file from elsewhere that carries one has it dropped from the timeline. A
recording cut short by a crash loses its partial last frame and nothing else.

**Step 3 was built the same day, against synthetic notes.** `audio/extract.py`
reads a folder's `.rrlog` files, groups consecutive clips at one frequency
into sessions on one clock, runs the song rule over each session's events and
cuts what it finds with `audio/cut.py` into a `SongLibrary`, tagged as the
live path tagged them. The rule is the live segmenter's, ticked at every
event in the notes instead of at every block, and its numbers moved with it:
`TAG_GAP_S`, `TALK_GAP_S`, `TALK_SHARE`, `MAX_SONG_S`, `MIN_MUSIC_SHARE`,
`MAX_SPEECH_SHARE`, `MUSIC_WINDOW_S`, `MUSIC_HANG_S`, `MIN_SONG_S` and
`DEFAULT_LAG_S` are defined in `extract.py` and imported back into `repro.py`
until step 4 deletes the live path. Checked two ways: every script
`tests/test_repro.py` plays at the live segmenter is replayed as notes over a
WAV of a sample ramp, so a cut is checked to the sample; and the live path is
run on the three-song alternating-slogan programme and the extractor is
pointed at the clip and notes it left - both modes find the same three songs
at the same boundaries, the files a second shorter live because the writer
ran at block resolution. Three things differ from the live rule, each on
purpose:

- **The whole session is read before anything is named.** `find_songs` feeds
  every text event through `TextTracker` first, so the field order and the
  slogans are known at the first song. Measured on synthetic notes: a station
  writing `Slogan - Artist - Title` with a slogan carrying no dial position
  names all three of its songs where the live rule lost the first two and
  named the third backwards, and a slogan shaped like a song is idle from the
  first minute where the live rule needed a quarter of an hour.
  `whole_session=False` is the live behaviour, kept so the two can be
  compared on the real recording.
- **A boundary is no longer clamped to `MAX_BACKUP_S`.** There is no writer
  to rewind, so a song ends exactly where its title was last up.
- **The oldest music reading in the window is a start**, where what came
  before it inside the window was longer than `MUSIC_HANG_S`. The live rule
  returned "no gap found" there and fell back to the fixed lag, which lost
  the intro the amendment says it wants: thirty seconds of talk then ten of
  music before the title arrives now starts the song at the music.

A song across a clip rollover is one file cut from two, and the notes alone
decide everything - a four-hour session in a folder is listed without
touching its audio, and sixteen hours of notes segment in under half a
second. What step 3 still has not had is the run on 96.5: the comparison
above is against the live path on a synthetic station, which is exactly the
thing the sequencing says agreed with the old path's bugs.

**Step 4 was built on 2026-09-16, and step 1's ground-truth run happened at
the same time.** The live song path is gone from `audio/repro.py`: `_Preroll`,
`_service_songs`, `_write_song`, `_open_song`, `_close_song`, the tag tracker,
the lazy opener and the whole write-into-the-past machine, ~640 lines, are
deleted. What is left is the clip recorder, the caps, the disk guard, the
interruption handling and the log writer, plus the verdict tick moved onto a
2 s buffer of its own - `_Recent`, a couple of seconds rather than the 42 MB
rolling one. `ReproSettings.songs` and `ReproStatus`'s six song fields go with
it; `radio_text` stays, because the station naming what it plays is worth
showing while it records and is the visible sign the notes have something in
them. The rules were not deleted - they have lived in `audio/extract.py` since
step 3, and `repro.py` no longer imports them back. On screen the control
panel section is relabelled `Repro-Radio` -> `Recording`, the
`Save songs separately` checkbox is removed, the `repro-radio` glossary article
becomes `recording` and `repro-songs` is dropped (its window is step 6), and
the recordings move out of the `Repro-Radio/` subfolder to the root of
`~/BetterSDR Recordings/`, beside the IQ captures - the two prefixes sort
apart, and what is *derived* from a recording gets a folder each instead.
`tests/test_repro.py` keeps the clip, cap, format and notes tests and loses
the song ones; the song scripts it used to play at the live segmenter live in
`tests/test_extract.py` now, where the last one runs the real recorder and the
real encoder end to end and cuts three songs back out. No migration: the old
`Repro-Radio/` folder is left for the user to delete, as decided in the
amendment.

The one thing step 4 could not do without air is retire the *live path* as the
thing step 3 is checked against. So the ground-truth run was taken first, on
the pre-edit code: twenty minutes of 96.5 with `songs=True`, kept as a clip,
its `.rrlog` and the songs the live path saved. That is the fixture the
sequencing has been asking for since step 1, and the measurement step 3 was
always meant to end on.

**Steps 5 and 6 were built on 2026-09-16, against synthetic notes and a
synthetic station.** The dead-air rule is the section above run over the
same timeline the song rule runs over, in `audio/extract.py` beside it:
`find_dead_air` reads the squelch edges and the verdicts for which stretches
had anything in them and `remove_dead_air` writes them out, compacted or one
file per transmission, into `Re-Cut audio/`. Three things were decided in
the building that the section above left open:

- **The squelch's word is kept, and the verdicts add to it rather than
  overrule it.** A stretch is kept where the gate was open *or* the sound
  read as anything but silence or static - `unclear` included, because a
  reading the classifier would not stand behind is not grounds for throwing
  a transmission away. The section's remark that "static loud enough to
  hold the gate open is still static" was read the other way round: a gate
  somebody set is a decision, and what the verdicts are for is the
  recording the gate could not see - an hour of a marine channel taken with
  no squelch set, where the verdicts do the whole job.
- **The three numbers are reasoned, not measured.** `MIN_KEEP_S` is the
  recorder's own half second (`MIN_SIGNAL_S`, same argument: shorter than
  the shortest thing anybody says, longer than a click); `MIN_GAP_S` is the
  recorder's default hang of three seconds, which answers the same question
  about when a pause is a pause; the margins are half a second ahead and one
  behind, because a squelch edge is written at the block and a verdict
  covers the second ending at it, so both bounds are already close. Every
  one of them is a `DeadAirRule` field, and the window offers the gap from
  Standard and the margins at Expert. A fourth came on 2026-09-20: `GAP_S`,
  the pause a compacted file leaves between transmissions, two seconds by
  default and offered from Standard as *Leave between transmissions*. The
  margins alone put a second and a half between them, which is two people
  talking over each other's tails; the pause is widened out of the
  recording's own dead air (`extract.spaced`), after each transmission and
  as far as the recording holds it, never synthesised - the channel's noise
  floor is what a pause on that channel sounds like, a spliced-in stretch
  of digital zero is more jarring than the gap it replaced, and `cut.py`
  has no encoder to make one with. It can be no shorter than the margins
  (`DeadAirRule.pause_s`), and per-transmission output ignores it. **None
  of these has met air**, and the
  verdict stream they read has only ever been checked on a broadcast
  station: whether `scan/voice.py` calls the hang tail of a real NFM
  transmission `silence`, and what it calls the open-squelch hiss of a
  marine channel, is the measurement the numbers are waiting for.
- **A selection is what compacts, not a session.** The recorder already
  splits a squelched channel into a clip per transmission, and each is its
  own session because a clip that ended on the squelch does not `follow`
  the next - so "compacted" over one session of a two-way channel would be
  that clip again. `remove_dead_air` takes the *selection* and writes one
  compacted file per run of sessions at one frequency in one format, in the
  order they were recorded; an afternoon of two hundred clips becomes one
  file. A single recording with nothing to take out is refused with a
  reason rather than copied, but a run of several is joined even where
  nothing inside any of them was removed, because the joining is the point.

`ui/recordings.py` is the window: a `QDialog` on the `freq_manager.py`
model, opened by a new *Extract songs or remove silence...* button beside
*Open recording folder*, at every level. One row per session off
`extract.listing` - frequency, when, length, station, how many songs the
notes name, how much is dead air - read from the notes alone, with what
cannot be worked on listed greyed and the reason on its row: no notes, a
raw IQ capture, or a recording still running. That last one is told from a
crash's leftovers by the clock and not the name, because both carry
`-recording` in place of an end time: a log that is still being written
grows every second, so one that has not been touched for `RUNNING_S` is a
recording like any other. Multi-select, *Extract songs* into `Songs/`
through `SongLibrary` exactly as before, *Remove silence* into `Re-Cut
audio/` in either shape, and a status line that says what was written and
what was refused and why. The work runs on the GUI thread under a wait
cursor, deliberately: cutting is a byte copy and finding is a read of the
notes, so a four-hour session is a few seconds and a thread would be more
machinery than the wait. `recordings` is a new glossary article and the
window's captions and the button both point at it.

Checked offscreen through the real widgets over a folder the real recorder
wrote: two songs cut out of a synthetic broadcast, a two-way session with
no squelch compacted from 49 s to 16 s and then written as two
transmissions, the broadcast refused as having nothing to take out, the
option rows hidden at Simple. `tests/test_extract.py` checks the rule to
the sample and `tests/test_widgets.py` the window's pure parts. **Nothing
in steps 5 or 6 has been run over a real recording**, and the ground-truth
folder from step 1 has since been deleted, so the next recording taken on
any band is the first measurement for all of it.

**The first real recording found the first hole, on 2026-09-16.** A half
hour of 96.5 MHz went into its notes with 1755 verdicts and no `text`, no
`station` and nothing to name a song with, and *Extract songs* correctly
found none. It was not the recorder and not RDS: the settings file had the
HD Radio switch on, the station carries HD, and a 19-second clip taken just
before showed the switch happening - RadioText, name, PI and genre all blank
in one instant at t=12.37 while the audio level stepped from -8.8 dB to
-13.9 dB, which is nrsc5's output replacing the analog path. During an HD
session there is no analog demodulator and so no RDS, which
`_service_repro` knew - it skipped the RDS snapshot deliberately - but
nothing handed it the digital signal's own metadata instead, so the notes
went blank for the whole half hour.

What was built: `_service_repro` asks the HD snapshot during an HD session
and RDS otherwise, and the notes gained a **`song` event** - `artist`,
`title`, `album`, on change, the blank one logged like the blank text - and a
**`source`** field on `meta` and on every `station` line, `rds` or `hd`.
`songtag.tagged` reads the labelled fields: both have to look like a half,
neither may be the station naming itself or a promotion, and there is
nothing to learn about field order or slogans because the fields arrive
already apart. `extract._Segmenter` takes a tagged song straight to a claim
by the same rule as a parsed one - the audio still has to have been music,
`MIN_SONG_S` and `MAX_SONG_S` still apply - and a saved MP3 carries the
album the station named where it named one, with the comment saying which
signal named the song. One new number: **`SETTLE_S`**, three seconds,
because nrsc5 prints the title and the artist on separate lines and the
notes therefore hold the new title beside the previous artist for a
fraction of a second; a claim corrected within that window is replaced
rather than closed, keeping the boundary the first line placed and keeping
a song that never existed out of the refused list. All of this is
synthetic: the next HD recording is the first measurement of what a real
station puts in its title field between records, and of whether the two
lines are ever further apart than that.

**The songs got a person's last word in the days after that recording, and
the windows were folded into one on 2026-09-18.** The first real half hour named eight songs
and the rule kept three, for reasons no threshold separates - two full
records refused for a verdict stream that called a third of every record
`data`, and an advertisement break that read as *more* musical than a
record it refused. So the rule lost its veto: `ui/songreview.py` lists
every song the notes name, ticked as the rule left them and with its reason
beside each, over the recording drawn as a strip of verdicts with a player
under it, and the two boundaries are set from where you are listening.
`extract.moved`, `renamed`, `hand_made` and `judge` re-measure a segment
somebody has changed, so a row that says 46% music still means 46% of the
stretch it now covers. Playback is QtMultimedia, the one place the app
decodes audio; the songs are still cut byte for byte.

That was a third window - the Recordings window opened over the app, and a
*Songs...* button opened this over that - and, run on the real recording, it
worked and was too much screen. Three things changed:

- **One window, two halves.** `SongReview(QDialog)` became `SongPane(QWidget)`,
  the Songs tab under the recordings list, beside a Remove silence tab that
  holds what used to be the options rows and the button. Selecting
  recordings lists their songs at once; there is nothing to press in
  between. The pane keeps what was decided about each recording - ticks,
  moved boundaries, songs added by hand - keyed on its notes files
  (`session_key`), so the selection can move away and back, and a Refresh
  of the list, which builds new `Session` objects, costs nothing. The
  window has one status line, and the pane reports into it (`reported`)
  rather than keeping a second; what the Save button *will* do sits beside
  the button instead.
- **The radio is muted while the window is open.** A recording played to
  find a boundary and the air playing under it are two things at once. The
  listening screen does it through its own Mute box - ticked on open,
  unticked on close only if it was unticked before - because an unticked
  box over silence is the app lying about its own state, and the window's
  bottom row says so. Recording is unaffected: the recorder writes from
  before the mute.
- **The list sorts.** Newest first by default, any column on a click, and
  on the measurement rather than the words (`sort_keys`, one key per
  column): `1:02:03` is longer than `4:05` and 162.55 MHz is above
  94.9 MHz, which a text sort gets wrong both times. The list is filled
  with sorting off and sorted once, because a list that sorts on every
  insertion re-sorts a row at a time.

Driven offscreen through the real widgets over a folder the real log writer
produced: three recordings and an orphan listed newest first, re-sorted by
frequency and by length, a broadcast's two songs listed on selection, one
unticked and one renamed, both surviving a move to another recording and
back and a Refresh, two files written to `Songs/` with the edit in the name,
a two-way channel compacted from the other tab, the option rows gated by
level, and `finished` firing on Close. `tests/test_widgets.py` checks the
sort keys. The Space-to-tick key moved from the dialog's `keyPressEvent` to
an event filter on the list, because the view took the key first whenever
the current cell was not the tick box. **None of the reshaping has been run
with a window on screen**, and the mute has not been heard.

**Progress, 2026-09-20 — the window became the fifth page.** With the songs
pane under the list, the dialog held a list, two tabs, a strip, a player and
an editor, and that was too much for one pop-up: it wanted the room the
window has, and it wanted to be somewhere rather than over something.
`RecordingsWindow(QDialog)` became `RecordingsView(QWidget)`, a page on the
`aircraft_view.py` model with the same `start`/`stop`/`set_level` protocol
as the other four, and *Recordings* is a nav button between Aircraft and
Learn. `start` re-reads the folder, because a recording may have ended
since; `stop` shuts the player down, because the radio is coming back. The
mute moved with it: the two views still do not know each other exist, so
`MainWindow._show_page` calls `ListenView.hold_mute(index == RECORDINGS)`
on every page change, and `hold_mute` keeps the old rule - ticked through
the Mute box on the way in, unticked on the way out only if it was this
that ticked it, a Mute the user unticked meanwhile left alone, and holding
twice is once. The Recording section keeps its *Extract songs or remove
silence...* button, emitting `recordingsRequested` for the window to route,
because that section is where recordings are made and the way to what can
be made from them belongs beside the folder as well as on the nav bar.
Driven offscreen through the real main window over `Engine()` with a fake
reader: five nav buttons in order, the mute taken on arrival and returned
on leaving to Listen, Learn and Discover, a Mute ticked beforehand kept, a
Mute unticked while held kept unticked, the section button landing on the
page, levels reaching the option rows, and a help click from the page
returning to it through Back; and the page itself over a folder the real
log writer produced, re-reading a new recording on `start`, listing a
selection's songs at once, and keeping the selection and the songs across
a `stop`/`start`. Not yet seen on screen or heard on air.

**Progress, 2026-09-20 — two kinds of recording.** The screen was framed
for a broadcast station: the Songs tab first and default, the subheading
leading with songs, the status line reading "The notes name no songs" for
an hour of a marine channel. But most of what the recorder will be pointed
at names nothing - marine, walkie-talkie, the airband - and a recording of
one of those is not empty; it is a run of transmissions with dead air
between them, which is half of what Remove silence is for. So `Row` now
carries `transmissions` (off the same dead-air rule that measures the
share) and the list has a Transmissions column; `describe_selection` says
what a selection holds - songs where a station named some, otherwise the
transmissions and how much sound is in them - and never leads with what it
lacks; the Songs pane's empty line no longer calls the recording empty;
and the tab under the list follows the selection (`tab_for`: Songs where
any song was named, Remove silence otherwise) until a tab is clicked,
after which the choice is the user's. With that came the pause between
transmissions (`GAP_S`, above), because compacting a channel with nothing
between the calls was going to be jarring. Driven offscreen: a marine
recording beside a broadcast one lists with its three transmissions and
95% dead air and no songs, selecting it lands on Remove silence and the
broadcast one on Songs, a click on a tab stops the following, the gap box
refuses to go under the margins and follows them when they move, and a
four-second gap compacts three eight-second calls into 33.5 s to the
sample. Not yet seen on screen or heard on air.

**Progress, 2026-09-20 — the first airband recording had no notes.** Ninety
seconds of chatter on 133.650 MHz, recorded on 2026-09-18 through AM with
squelch set, listed as "This recording is empty". Its `.rrlog` was one line
long: the header, and nothing after it. The recorder had written the gate
down as the first event, as designed — and the gate was a `numpy.bool_`,
not a `bool`, because `power_dbfs` returns `np.float64` and a comparison
against one is numpy's. `json.dumps` refuses that, `SessionLog.write`
caught the `TypeError` as designed and closed the file, and every squelch
edge, verdict and the end line went nowhere. The broadcast recordings never
met it because a band with no squelch has a gate of `None`. Two fixes,
because the fault has two layers: `Squelch.update` now returns a plain
`bool`, and `SessionLog.write` hands `json.dumps` a `default` that turns any
numpy scalar into the value it stands for, so the notes can never again be
silenced by a measurement's *type*. Still true, and worth keeping in mind:
the Recordings screen takes a recording's length from its notes and not
from the file, so a recording whose notes are lost for any other reason
will list as empty while its audio plays fine. The recording that found
this cannot be repaired — its notes were never written — so the check is
to record the airband again and see the `squelch` and `v` lines land.

### What is not covered

- The shape of the log is designed against one station. A second station that
  uses RadioText differently may want fields that are not in it, and the
  format should be read forgivingly from the start for that reason.
- HD Radio also carries album art alongside the title and artist, and nrsc5
  will write it out (`--dump-aas-files`). A saved song could carry it in its
  ID3 tag. Not done; the pipe from nrsc5 carries audio and text only.
- Frame-accurate MP3 cutting is arithmetic here and has not been run against a
  file `lameenc` wrote. Free-format and VBR frames are not produced by the CBR
  settings the recorder uses, but the parser should refuse rather than guess if
  it meets one.
- Whether the clip recorder should stop making a file per transmission and
  write one continuous track for the extractor to cut up instead. It would
  make the recordings folder tidy by construction, and it is a change to a
  path that currently works — so it is a decision for after the extractor
  exists, not before.
- Nothing here has met air. The whole amendment is a rearrangement of work
  that was measured live, and the rearrangement itself is untested.

## Amendment 25 — Trunked radio, starting with the channel that never goes quiet (2026-12-16)

*Written in the shape of Amendment 1: why, what was found, what is decided,
and the steps. Steps 1-3 are built, and so is voice (step 7) - against a
stand-in for its decoder only; the rest is the plan.*

### Why

Police, fire and ambulance are what most people mean by "a scanner", and
until now the app's whole answer was Monitor mode: sweep a band over and
over, count what keys up, and stop on a voice. That is right for the
conventional analog channels - a county fire dispatch on VHF, a town's
public works on UHF - and it stays. It is close to useless for a trunked
system, which is what the 700 and 800 MHz allocations carry. A trunked
system has no "the fire department's channel": a computer at the site hands
a free frequency to each transmission as it starts and takes it back when
it ends, so Monitor finds a cluster of channels coming and going with
unrelated conversations on each, and the Learn article on trunking has said
"BetterSDR does not do that yet" since Amendment 16.

The way in is the control channel: the one frequency of the system that
transmits all the time, saying who the system is and - every time anybody
keys up - which talkgroup has just been given which frequency, by which
radio, and whether the call is encrypted. Reading it answers the question a
scanner listener is actually asking, *who is talking right now*, even before
any voice is played - and the grant's service options make the honest
answer about encryption available for free. Explainability again: "talkgroup
3101 is on 853.475 MHz, in the clear, from radio 1010166" is the trunked
equivalent of a Discover card.

### What the air here looks like

The survey that started this - four passes of every public-safety and
trunked allocation in 56 s, then a capture of each always-on channel - found
two P25 systems and nothing else trunked: a simulcast L3Harris system with
its control channel on 769.35625 MHz, and a Motorola system on 854.4875 MHz
whose voice is **Phase II** TDMA, two calls to a carrier, read off a
6000 symbols/s line on 853.875 MHz. The detail is in the P25 section of
docs/FACTS.md. Two things from it shape the plan:

- **Phase II is the local voice.** Following a call means a TDMA demodulator
  (H-DQPSK at 6000 symbols/s, with a scrambling sequence seeded from the
  system's own identity) and an AMBE+2 vocoder. Phase I's IMBE would be the
  easier vocoder and no local call uses it.
- **The voice channels are spread across 851-860 MHz**, much wider than any
  window the dongle can take. With one dongle, following a call means
  leaving the control channel for the length of it - which is what every
  one-dongle trunk tracker does, and is why the list of who is talking is
  worth having on its own.

### Decided

**Decode the control channel natively, in `decode/p25.py`, the way FLEX and
POCSAG are decoded** - not by bundling OP25 (GNU Radio, Linux-first), SDRTrunk
(a Java application with its own window) or DSD (a C program with no
supported Windows build). The control channel is a documented, open
protocol, the decoder is about a thousand lines of vectorised NumPy, and the
packaging facts make every new unsigned executable a liability. HD Radio
went to a child process because its codec has no public specification; P25's
control channel has one.

**The receiver reads phase steps, not FM deviation**, because the simulcast
system cannot be read any other way - 8 control messages whole against 53
frames of 53, on the same two seconds. One path reads both forms.

**A trunked session borrows the radio, like the aircraft screen.** It parks
the tuner beside the control channel, narrows the window (2.9% of a core at
240 kS/s against 14.7% at 2.4 MS/s), holds `Reader.set_gapless` for its whole
length - the control channel cannot be read through `read_sync`'s gaps at
all, 0 messages from 101 frames - and gives everything back in the order it
took it, through the same `_begin_*`/`_end_*` shape `_begin_adsb` has.

**Voice is a separate decision**, taken afterwards: a bundled external
decoder, the way nrsc5 is bundled. See the last step.

### The steps

1. **`decode/p25.py`, `tests/synth_p25.py`, `tests/test_p25.py`** - built
   2026-12-16. The receiver (window IQ in, control messages out) and the
   decoder (messages in, the system out - identity, site, channel plans,
   neighbouring sites, secondary control channels, the calls in progress,
   every talkgroup heard, Motorola patches) are split the way `adsb.py`
   splits them. 28 tests; the transmitter shares no arithmetic with the
   receiver. Verified off air on both local systems, live at 960 kS/s and
   from captures: 98-99% of control messages whole.

2. **The engine** - built 2026-12-16. `Engine.start_trunk(control_hz)` /
   `stop_trunk()` and a `TrunkUpdate` mailbox - the `P25State`, the frequency
   asked for and the one being read, and the last 200 raw control messages -
   republished at 5 Hz. Built on `_begin_adsb`'s shape: end HD Radio and the
   pager stream first, put offset tuning away, narrow the window to
   240 kS/s, park the tuner `TUNE_OFFSET_HZ` off the channel, probe the gain
   there, go gapless, and give all of it back in order. `center_hz` does not
   move, and a tune or a window asked for during a session is the one that
   comes back. Asking again while a session runs moves it without handing
   the radio back - decided on the DSP thread, so Stop then Listen pressed
   quickly still listens. `ControlHunt` (in `decode/p25.py`, pure logic on
   the receiver's sample clock) follows the system to the standby control
   channels it named itself when its own has been quiet for 3 s - 5 s on
   arrival, which is acquisition - and never to anything it did not name.
   14 engine tests.

   *Progress (2026-12-16):* run live through the real engine and dongle on
   both systems for 25 s each, the second reached by asking again rather
   than stopping: 978 and 652 control messages whole, none unreadable, the
   gain probed at 49.6 dB on both, and afterwards the radio back on
   94.9 MHz at 2.4 MS/s with the gapless stream off. 15.3% of one core for
   the whole process - reader, DSP and spectrum - and no ring overruns. That
   run found two faults no synthetic test had. **A retune leaves the old
   frequency in the ring:** moved from 854 to 769 MHz, the new receiver read
   one frame of the old system out of samples already captured, adopted its
   NAC, and rejected every frame of the new system as somebody else's. Every
   retune in a session is now fenced (`Engine._park_trunk`): a reader
   command empties the ring after the tune, and the DSP drops any block read
   before it ran. And **the two secondary-control-channel messages were the
   wrong way round:** 0x39 names two control channels, while 0x29 names one
   and the channel radios transmit *to* it on, which the hunt would have
   gone and listened to. The numbering is OP25's. The L3Harris system read
   whole and showed no calls in its 25 s; whether it had none or carries
   them in its own messages is not known.

3. **The page.** `ui/trunk_view.py`, a sixth page between Aircraft and
   Recordings, with the same `start`/`stop`/`set_level` protocol as the
   others. A header naming the system and site and how well the channel is
   being read; *Talking now*, one row per call - talkgroup, the user's name
   for it, the radio, the frequency, and badges for clear or encrypted,
   Phase I or II, and emergency; *Heard*, the session's ledger of talkgroups
   with counts and last heard, in the shape of Monitor's activity list; and
   the neighbouring sites, each with a button to go there. Simple shows
   *Talking now* in plain words; Standard adds the IDs, radios, frequencies
   and neighbours; Expert adds the channel plans, the TDMA slots, and a log
   of raw control messages. A call row that cannot be played says why -
   "Encrypted: nobody without the key can hear this" or "Digital voice this
   app cannot play yet" - rather than offering a button that does nothing.

   Built 2026-12-16 as described, in `ui/trunk_view.py` with its wording in
   `ui/widgets/trunkcard.py`. The user's names for talkgroups wait for
   step 4; the formatters already take a table of them. Leaving the page
   ends the session, as leaving the aircraft screen does, and the control
   channel typed in is remembered (`trunk_control_hz`). A neighbouring site
   has a *Go there* button only where the system has named its control
   channel, and the standby list leaves out the channel being read. 43
   tests of the wording, none of them needing a window.

   *Progress (2026-12-16):* driven offscreen at all three levels against a
   synthetic system, then live through the real window at Standard on the
   Motorola system: the header named the system and site within 5 s, 100%
   of messages whole, up to 10 calls at once, 13 talkgroups in 30 s, 9
   neighbours with buttons, three standby channels and a patch; and going
   back to Listen handed the radio back where it was. Simple and Expert
   have been seen on synthetic data only, and *Go there* pressed only
   offscreen.

4. **Talkgroup names.** Systems never transmit them. `core/talkgroups.py`,
   shaped like `core/bookmarks.py`: names and groups keyed by the system's
   identity, edited in place on the page, with CSV import so a list copied
   from a public database arrives in one go. A talkgroup with no name shows
   its number, which is honest.

   **Built 2026-12-17.** `core/talkgroups.py` is a `TalkgroupBook`, one
   JSON file in the settings folder (`talkgroups.json`), written atomically
   and read forgivingly like the bookmarks.
   - **Keyed by the system, not the site.** The key is the WACN and system
     ID (`P25 A1B2C-1F4`), because a talkgroup's number belongs to the
     system and every site of it carries the same one. Until the control
     channel has said both, there is no key, and nothing can be named: a
     name filed under a guess would turn up on somebody else's system.
   - **Three ways to name one:**
     - *Name...* on a call's card, beside Hold and Skip, at every level;
     - a double-click on a row of *Heard*, or its right-click menu, which
       also offers *Forget the name*;
     - *Import names...* under Heard, from Standard: a CSV or tab-separated
       file. Columns are matched by their headings (RadioReference's
       *Decimal*, *Alpha Tag*, *Description*, *Tag*, *Category*; and plain
       *talkgroup*, *name*, *group*, *notes*), and a file with no heading
       row is read in trunk-recorder's column order when it has five or
       more columns. A file in the Windows code page is read too. A name
       typed already is overwritten only by one in the file.
     - *Export names...* writes the system's names back out in the plain
       four-column form, which the import reads.
   - **Where a name shows:** a card's title, Heard, the voice line, the
     skipped list, the hold's tooltip and a patch's line. From Standard a
     named talkgroup keeps its number beside it, *Fire Dispatch (3101)*,
     because somebody comparing the screen with a published list is
     comparing numbers. A recording's notes write the name beside the
     number, and the recording is filed under the name.
   - A name cleared to nothing is the number again, which is how one is
     removed.
   - 26 tests of the book and the reader, and 6 of the words. Driven
     offscreen against a stub engine; never on air with a real list.

5. **Finding a control channel from Discover and Listen.** The monitor
   already parks on busy channels and demodulates them; its audition also
   looks for the P25 frame sync in the same data, and a channel that has it
   becomes a card reading *Trunked radio control channel* with its reasons -
   4800 symbols/s, P25 frame sync, up in every pass - and an *Open system*
   button. Tuning to one by hand on the listening screen shows a compact
   version of the page's header in the pager log's slot, with a link to the
   page. "Data", which is what the voice detector calls it today, is true
   and not the interesting answer.

   *Asked for again 2026-12-16:* a trunked system found anywhere on
   Discover, by Scan as well as by Monitor, is a card that can be selected.
   Selecting it opens the Trunked page on that control channel rather than
   the listening screen. The page already has the hook
   (`TrunkView.open_system`). What is missing is recognising the channel,
   and the main window switching to the page.

   **Built 2026-12-17, and swept on air the same day: Discover's half.**
   The listening screen's half followed the same day; see below.
   - **The sweep reads the frame headers of every narrow channel it finds**
     (`p25.Sniffer`, over `P25Receiver.headers`). That is the sync and the
     network ID, 57 symbols, about 12 ms. It is not the whole frame. The
     session receiver waits for 75 ms after a sync before reading, so it
     could never finish a frame inside a 50 ms look. The headers alone say
     enough:
     - frames that are control messages make a control channel;
     - voice frames make a P25 channel that is not one;
     - nothing read makes no claim either way.
   - **Only a channel that could be one is looked at.** That means 3-25 kHz
     wide, and in no band or in a narrow-FM one. A broadcast station is never
     asked. A look costs about 6.5 ms at 2.4 MS/s.
   - **The trunked bands look for 100 ms, not 50.** A Motorola frame is
     three messages, 75 ms, and a 50 ms look holds a whole header only about
     half the time. It is data in the band plan, `dwell_ms: 100`, read into
     `Band.dwell_s`, and it applies only to a step whose own tile reaches the
     band. It adds half a second to a pass of the chip. The same two bands
     now carry a 6.25 kHz raster, so a channel the sweep names is the
     frequency the system itself names.
   - **A channel read once stays read.** The sweeper keeps the most telling
     look per channel across passes: control beats voice, and voice beats
     anything else. So a header missed on a later pass does not take the
     name away.
   - **The card reads *Trunked radio control channel*,** certain, with the
     reason in its own words ("carrying P25 digital radio frames that read
     as control messages..."). Its button is **Open system** in place of
     Listen, on a Scan card and on a Monitor card alike. The button keeps
     one width either way, so the strength bars down the list stay lined
     up.
     - A voice channel keeps the band's name and gains the reason "carrying
       P25 digital voice".
     - On a Monitor card the guess from the sound ("Static?") is dropped
       once the frames are read. The frames are the direct measurement.
     - A scan that found one says so in its closing line.
   - **Open system stops a running scan and shows the Trunked page.**
     Leaving Discover is what stops a monitor. The engine refuses a trunked
     session until the sweep has actually let go of the radio, so the page
     holds the request. It says *Waiting for the scan on the Discover screen
     to finish, then reading 854.48750 MHz...*, with Stop beside it to call
     it off, and it starts the session itself the moment the radio is free.
   - **Frequencies on the cards were rounded to six figures.** That turned
     854.4875 into 854.487, which is not a channel and not what the Trunked
     page then showed. `format_frequency` now gives eight.

   **On air, 2026-12-17** (headless and through the real window offscreen;
   not yet by the user):
   - **A single look at each control channel.**
     - At 50 ms: the 800 MHz system was read in 19 of 40 looks and the
       700 MHz system in 39 of 40. The difference is the 800 MHz system's
       75 ms frame.
     - At 100 ms: 39 of 40 and 40 of 40, with the channel at two places in
       the window.
   - **The whole Trunked Radio chip, twice through the engine.** Each scan
     took 8-9 s and found 45-50 channels. Both local control channels were
     named in both scans, with 15 and 16 others.
   - **Checking the 17 channels named across the two scans.** Each was read
     as a control channel by the Trunked page's receiver.
     - 15 are control channels: the two local ones, 7 that the two systems
       name as their own neighbours or standbys, and 6 more that read a
       system and site whole.
     - 2 are unconfirmed. One read 20 frames in 7 s, almost none of them
       whole, which looks like a distant site. The other read 2 frames,
       and was named in one scan of the two.
     - So a city's worth of sites is what the chip finds. The card's
       description says so, and that the strongest is usually the nearest.
   - **Open system through the real window, at Standard.**
     - Pressed mid-scan, the page showed the waiting line, then read
       854.4875 MHz at 100% of messages whole 1.9 s later.
     - Pressed from a Monitor card, the same happened in 1.6 s.

   **Built 2026-12-17, and run on air the same day: the listening screen's
   half.** Somebody who tunes to a control channel by hand hears a harsh,
   steady buzz. Now the screen says what it is.
   - **`p25.ControlWatch` looks at the channel being listened to.** The
     engine feeds it the window after the front end, so the channel is at
     its centre. It takes a 100 ms look every 2 s with the same `Sniffer` a
     sweep uses. Once a look reads control messages, it reads the channel
     with a `P25Receiver` and republishes the system every 0.2 s. After
     10 s with no frame it lets go and goes back to looking.
   - **Attached on narrow FM only**: 6-25 kHz wide, on any window the
     channel rate divides. That is what tuning into either trunked band
     chooses by itself. A broadcast station is never looked at.
   - **It earns the gapless stream the way FLEX does**, by reading what it
     is for. `_pager_stream_wanted` is now "FLEX heard *or* a control
     channel recognised". The same sweep, monitor, aircraft and trunked
     session take it back. A retune resets the watch with the pager.
   - **What the screen shows** (`ui/widgets/trunknotice.py`) sits under
     the pager log, at the foot of the control column, and appears only
     once the channel has been recognised:
     - *Trunked radio control channel*, with a question mark to the new
       *control-channel* article;
     - the system as the Trunked page's header names it;
     - how many calls are in progress, and from Standard the share of
       messages read whole;
     - a sentence saying that what can be heard is data, not anybody
       talking;
     - *Open on the Trunked screen*, which goes to the page on that
       frequency through the same `_open_system` as Discover's button.
   - **On air** (headless and through the real window offscreen, at
     2.4 MS/s, with the channel at the centre of the window):
     - 854.4875 MHz was recognised on the first look, in 0.5 s, and named
       in 1.0 s: 261 frames in 20 s, none bad.
     - 769.35625 MHz, the simulcast one, was recognised in 0.25 s and
       named in 0.5 s: 528 frames, 1 bad.
     - Through the real window, the notice appeared 2.0 s after tuning,
       naming the system, 9 calls and 100%. *Open on the Trunked screen*
       had the page reading at 100% 1.0 s later. Back on Listen, the radio
       was where it had been, and the notice came back in 1.8 s.
     - With offset tuning at 200 kHz: the same, on the first look.
     - Cost, the whole process: 25-30% of one core while reading a control
       channel at 2.4 MS/s. On weather radio, where the watch only looks,
       17-19% with it and 16-18% without, which is noise.

6. **Learn, and the conventional half.** The *trunked* article is rewritten,
   and articles added for the control channel, talkgroups, encrypted calls,
   and Phase I against Phase II. Monitor gets a *Public safety* range preset
   covering the conventional VHF and UHF allocations, because that is where
   the analog fire and EMS channels still are.

   **Built 2026-12-17.**
   - **Learn**: *trunked* is rewritten. It says where the control channel
     is met (Discover, the listening screen, typed in), what a talkgroup
     is, and that a system does not carry everything. Three articles are
     new: *control-channel*, *encrypted-calls* and *p25-phases*.
     *talkgroups* gained the naming paragraph, *recording* the Trunked
     screen's recorder, and *monitor-mode* the Public Safety chip. 87
     articles.
   - **Every new idea is one click away**:
     - the page's heading has a question mark to *trunked*;
     - the Control channel box's goes to *control-channel* now;
     - a call's badges are links: ENCRYPTED and CLEAR to
       *encrypted-calls*, PHASE I and II to *p25-phases*, EMERGENCY to
       *talkgroups*. Each has a pointing cursor and a tooltip, and only
       where the article exists.
   - **The preset is a chip, not a Monitor range.** Discover has no
     presets. What it has is chips, and a chip can be scanned as well as
     monitored. *Public Safety* is two bands with one name, like Trunked
     Radio:
     - 150.8-156 MHz, the VHF high band below the marine channels;
     - 450-462.5 MHz, the UHF band below the walkie-talkie channels, on a
       6.25 kHz raster.
     Both are narrow FM, and both were allocations before ("Business and
     public safety", "Business radio"). The band says what is honest:
     police, fire and ambulance share them with businesses and councils,
     and the busy channels are dispatch. It is offered at every level,
     because it is analog speech, which needs nothing installed.
   - **On air**: one scan of the chip took 6 s and found 42 channels, 27
     with modulation and 15 bare carriers.
   - **Monitor no longer auditions a control channel.** Nobody ever talks
     on one, so `Monitor.choose_target` skips any channel read as one. The
     0.8 s each would take goes to the channels people talk on. A test
     says so.

7. **Voice - decided 2026-12-16: a bundled external decoder over pipes,
   the nrsc5 bargain.** Not built. The other options were Phase I's IMBE in
   NumPy (documented, patents expired, and no local call uses it), Phase
   II's TDMA layer and AMBE+2 in NumPy (a second receiver and a vocoder), or
   none. The engine keeps the radio and the control channel; the decoder is
   a child process handed samples down one pipe and handing audio back up
   another, spoken to and never linked, exactly as `decode/hdradio.py`
   speaks to nrsc5. What choosing it has to settle before anything is built:
   - **Which program.** It has to decode Phase II TDMA and AMBE+2 at the
     least, build or ship for Windows x64 - an MSVC build from source is
     possible on this machine, as Amendment 1 found for libwdi - and take its
     input on a pipe.
   - **What it is fed.** Channel IQ cut out of the window by the engine, or
     the discriminator, whichever the program takes. The window, the offset
     and the timing stay the engine's.
   - **The vocoder's patent position** is not settled by putting the code
     in another process: the app would still be shipping it. It is checked
     first, as before.
   - **Smart App Control.** It is one more unsigned executable to be
     judged, like `nrsc5.exe`, and a blocked one is reported in the words
     setup already uses for a blocked file - never with advice to switch the
     protection off.
   - **One dongle.** Following a call means leaving the control channel for
     the length of it and coming back, so the hunt's patience and the
     call's hang time become one state machine on the receiver's sample
     clock - pure logic, like `ControlHunt`.

   *Candidates (looked at 2026-12-16, none tried):* **dsd-neo**
   (github.com/arancormonk/dsd-neo) is the front runner. It reads P25 Phase I
   and II, simulcast sites included; it is GPL-3, like nrsc5; it ships a
   native MSVC x64 build, builds from source with vcpkg, and has released
   every week or two (v2.14.1, 2026-12-06). Its stdin takes audio only (PCM16
   mono at the `-s` rate), so channel IQ would go over a loopback socket
   rather than a pipe (`-i iqudp:BIND:PORT:RATE:cs16`). Decoded audio comes
   back on stdout (`-o -`), and `-z` picks the TDMA slot, so the engine can
   keep the trunking and hand it one channel at a time. Its own trunking
   (`-T`, rigctl) is not wanted. The rest were ruled out:
   - DSD-FME, its ancestor, is a Cygwin build.
   - SDRtrunk is a whole Java application that wants the dongle to itself.
   - OP25 is GNU Radio on Linux.
   - DSDPlus is closed source and cannot be redistributed.

   **The patents:** IMBE's have expired, and AMBE+2 is reported to be under
   US patent until about 2028. That rests on forum posts and a personal
   patent page, not a lawyer.

   **Decided 2026-12-16: a plugin, not part of the repo.** dsd-neo is
   released every week or two, so a committed copy would always be stale.
   Instead the Trunked page offers *Install voice decoder* when it is not
   set up. The button confirms first and says what will happen: the
   version, the download size, the room it takes and where it goes. Only
   a stable release is installed, never the rolling `nightly` pre-release.
   The user's own machine then fetches it from upstream's GitHub release.
   That is an exception to "nothing is fetched while the app is running",
   and CLAUDE.md has to say so when it is built.

   What a first look at v2.14.1 found:
   - The download is 9,058,618 bytes, and the API gives each asset a
     sha256.
   - It unpacks to 131 files, 20,778,005 bytes, with the program at
     `bin/dsd-neo.exe`. The unpacked size can be read before downloading,
     by fetching the end of the zip with an explicit byte range. An
     open-ended range is refused with a 501.
   - The zip carries its own `rtlsdr.dll` and `libusb-1.0.dll`, in the
     plugin's own folder.

   **Built 2026-12-17, and never run against dsd-neo itself.** Starting the
   downloaded program was not permitted in the session that built this, so
   every fact below about how dsd-neo behaves is read from its v2.14.1
   documentation and source, not seen. What was built:

   - **`core/plugins.py`, the installer.** Standard library only, like
     `tools/setup.py`, and nothing in it runs until a button is pressed. It
     asks for `releases/latest`, which is never a pre-release or a draft -
     and `nightly` is a pre-release - and refuses one that is anyway. It
     takes the MSVC build by name and requires the sha256 digest the API
     gives each asset. It reads the unpacked size from the zip's central
     directory with byte ranges before anything is downloaded, streams and
     hashes the download, and refuses an archive member that would land
     outside its folder. It unpacks to a staging folder and swaps that in,
     then writes `installed.json`, into
     `%LOCALAPPDATA%\BetterSDR\plugins\dsd-neo\v2.14.1`. An older version
     is removed after the swap. It then starts the program once with `-h`,
     so that a refusal by Smart App Control is reported on the page that
     installed it, in setup's words. The User-Agent is `BetterSDR` and
     nothing else.
   - **`decode/p25voice.py`, the child process.** dsd-neo connects to the
     engine as a TCP client (`-i iqtcp:127.0.0.1:PORT:48000:cs16`) and is
     handed the call's channel IQ at 48 kHz.
     - **TCP rather than the `iqudp` the candidates note named**, because
       closing the connection is the documented way to make it start its
       front end over and end the call it was on, and that is exactly what
       jumping to another call is.
     - **Audio comes up stdout** (`-o -`) at 8 kHz. The presets say mono
       for Phase I and two channels for Phase II. That is also checked on
       the audio itself, because getting it wrong would play every call at
       twice or half speed. The audio is mixed to mono and resampled to
       48 kHz.
     - **A control link** (`--api`, newline JSON behind a token in a temp
       file) switches the TDMA slot without a restart (`slots_onoff_set`).
       Its `call` telemetry says whether a slot is active, which talkgroup
       it is carrying and whether that is encrypted. Everything also works
       without it, on the audio alone.
     - **Phase II is handed the system's own WACN, system ID and NAC** with
       `-X`, all three read off the control channel.
     - **Phase I goes through `-mq`, the CQPSK chain.** That is an
       assumption from what `decode/p25.py` found about simulcast, and has
       not been checked.
   - **`decode/p25follow.py`, the follower.** It is pure logic on the
     receiver's sample clock, like `ControlHunt`.
     - **Which calls:** talkgroup calls only. Never one that is encrypted,
       skipped, or on a channel whose plan is not known. A Phase II call
       waits until the system's identity has been heard.
     - **In what order:** an emergency first. Then the same talkgroup within
       5 s of its last call ending, because that is the reply. Then the
       newest.
     - **When to come back:** at once on the decoder's own word that the
       slot ended or was encrypted; otherwise after 1.5 s of silence after
       the voice, or 3 s without any voice at all.
     - **A followed call is never followed again**, because its grant goes
       on repeating while it lasts.
     - **Every call on the list has one reason** for not being the one
       playing, and the page says it.
   - **The engine.** `Engine.set_trunk_follow(FollowPrefs)` lifts the
     launch silence, as Monitor does.
     - **A call is parked like the control channel**, `TUNE_OFFSET_HZ` to
       one side and behind a fence. It takes the control channel's gain,
       because a probe would cost the first 340 ms of every call.
     - **The clock keeps running while the radio is away.** The receiver
       advances it without decoding (`P25Receiver.idle`). On return it
       resumes with its carrier estimate kept (`resume`), and the hunt
       counts its patience from the return (`ControlHunt.returned`). Time
       away is not the control channel going quiet.
     - **The call being played stays on the list by its voice**
       (`P25Decoder.listen`/`heard`), since its grant cannot be heard
       repeating from the voice channel.
     - **The sound card opens on the first audio** of a call and closes
       again after it.
     - **A decoder that will not start is said once.** It is not retried
       until the user asks for calls again.
     - **One process serves a whole session** and is restarted only when the
       system or the phase changes.
   - **The page.** A Voice row under the control channel:
     - *Set up voice...* until the decoder is installed. It asks GitHub
       first, then shows one confirmation with the version, the download,
       the room, the folder, the source and the licence, and progress after
       that.
     - Then *Play calls*. From Standard, *Check for update* and *Remove*.
       Remove is refused while a session runs, because Windows will not
       delete a running program.
     - The decoder's own state at Expert.
     - *Hold* and *Skip* on every talkgroup call, for this sitting only. The
       remembered kind waits for step 4's names.
     - Each card's reason line now says *Playing now*, *Waiting: the radio
       is playing another call*, *Skipped*, and so on.
     - The voice line says which talkgroup is playing, how the last call
       ended, and that the radio is muted on the Listen screen if it is.

   101 new tests, none of them needing dsd-neo or a window:
   - 33 of the installer, against a fake GitHub serving a zip built in the
     test;
   - 20 of the child process, against `tests/fake_dsdneo.py`, a stand-in
     that speaks the interface as read;
   - 23 of the follower;
   - 15 of the engine;
   - 12 of the page's words.

   The page was driven offscreen through an install from the fake GitHub to
   a call playing and Hold and Skip pressed.

   *Not yet seen, and what to check first:*
   - **That Windows will start `dsd-neo.exe` at all.** It is unsigned, as
     `nrsc5.exe` is.
     - **Check:** *Set up voice...* on the Trunked page.
     - **Expect:** the voice line says *Press Play calls*, not a Smart App
       Control remedy.
   - **That a Phase II call on 854.4875 MHz plays.**
     - **Check:** with Play calls on, wait for a clear call.
     - **Expect:** the card says *Playing now* and the voice is intelligible.
       If it plays at twice or half speed, the channel layout is wrong. If
       it is silent with the card still playing, look at the Expert line:
       *no control link* means the API never answered, and *waiting for it
       to connect* means the IQ never arrived. If it is the voice line that
       says nothing could be heard, the `-X` seed and `-f2` are the
       suspects.
   - **The hang time and the reply rule.**
     - **Check:** listen to a busy dispatch talkgroup.
     - **Expect:** an answer within 5 s is played next. If the radio
       returns mid-sentence, `HANG_S` is too short for this system's gaps.
   - **The L3Harris system, which is Phase I.** It tests the `-mq`
     assumption, if a call ever appears there. (It is not Phase I: see the
     second report below.)

   **First on air, 2026-12-17: it plays.** Reported the same day: *Set up
   voice...* fetched dsd-neo, Windows ran it, and with Play calls on, people
   could be heard talking. So the first two checks above have passed. Which
   system the calls were on, and whether the reply rule did its job, were
   not reported, so the last two checks are still open.

   Three things came back from that first session, and all three are fixed:
   - **The frequency box's up arrow did not work.** The page styled its own
     spin box, and Qt then lays the arrows out itself. The Windows 11 style
     puts them side by side, up to the left of down, so a click in the top
     right corner did nothing and one just inside it stepped *down*. That
     is the fault the control column fixed long ago. Its rules are now
     `panel.SPIN_ARROWS`, which the Trunked page carries too.
     - **Windows 11 does the same to a spin box with no stylesheet at
       all.** So the Recordings page's four Remove silence boxes had the
       same fault unreported. They carry the rules now as well.
     - `tests/test_spin_arrows.py` builds a box inside each page's
       stylesheet and clicks where a person aims, under Windows 11 and
       Fusion. It is the suite's first widget test, because only Qt can say
       where it put the buttons.
   - **A hold could not be let go.** *Hold* and *Skip* were only on the
     call's card, and the card goes when the call ends. So a hold outlived
     the only button that could release it, and every other talkgroup sat
     silent with no way back.
     - A line under Voice now says what is held and skipped for as long as
       it stands (`trunkcard.choices_text`), with *Stop holding* and *Stop
       skipping* beside it.
     - A call silenced by a hold names the talkgroup being held and says
       where to let it go.
     - The waiting line says *Waiting for Talkgroup N to talk*.
   - **A newcomer had nowhere to learn what a talkgroup is.** There is now a
     Learn article, *Talkgroups*, reached from a question mark beside
     *Talking now* and *Heard*. It covers:
     - what a talkgroup is, and why one conversation shows up as a string
       of short calls;
     - the numbers, and where names come from;
     - private calls, patches and emergencies;
     - why neighbouring sites carry the same talkgroups;
     - what Hold and Skip do.

   **Second report, the same day: both systems play.** The Motorola system
   was *"working pretty well"*, and voices were heard on the L3Harris one
   too, which is used much less. Its header read *P25 Phase II*, so it
   announces a TDMA channel plan. Every earlier note calls it Phase I, which
   was an assumption. **Answered the same day, from a screenshot:** a call
   heard playing there was badged *PHASE II*, on a voice channel inside
   the 769-775 MHz band. So Phase II has played on both systems, and the
   `-mq` guess is still unchecked, because no Phase I call has been heard
   anywhere here.

   Three more things came back, all from a screenshot of the page:
   - **The top of the page was words floating across a 1900-pixel
     screen.** There was a paragraph of introduction, a frequency box, a
     status line, the voice buttons with *Check for update* and *Remove*
     pushed to the far edge, another status line and the system's name.
     None of it was grouped, and every line was as wide as the window. Now:
     - the introduction is shorter and stops at 760 pixels;
     - everything else is in two boxes, drawn like the call cards. The
       *Control channel* box holds the frequency, Listen, the system's name
       and how well it reads. The *Voice* box holds Play calls, what is
       playing, the hold and the skips each beside its own Stop button,
       and at its foot the decoder and its upkeep;
     - the boxes head the left column, over *Talking now*, so they line up
       with the lists under them. The column on the right gets the full
       height its thirteen neighbours needed.
   - **Nobody could say what the neighbouring sites were.** The list was a
     column of numbers like *Site 12-12*, each with a button at the far edge
     of the column. Now:
     - a sentence above the list says which site is being read and what a
       site is (`trunkcard.sites_intro`);
     - a site is numbered once where the system's two numbers agree. Every
       site the 700 MHz system names is *N-N*, so `site_number` writes
       *Site 12*, and *2-12* only where they differ;
     - a neighbour on another system reads *Site 12 on system 1A2*. (The
       real numbers are left out of these notes, as FACTS.md leaves out
       the systems' identities: together they name the place.)
     - the buttons sit in a grid just after the names;
     - a new Learn article, *Sites and neighbouring sites*
       (`trunked-sites`), is behind a question mark on the heading and on
       *Standby control channels*;
     - **Go there had no way back.** It moved the session to a site that
       may be too far away to hear, and the frequency box then no longer
       said where the working one was. *Back to site 12* now appears beside
       Stop after Go there, until it is pressed or another frequency is
       chosen.
   - **Discover had nowhere to look for a trunked system.** It now has a
     *Trunked Radio* chip, from Standard. It sweeps 769-775 and 851-861
     MHz, the stretches where the two local systems' towers transmit, and
     not the 75 MHz of phones and handset transmitters between them. It is
     two bands with one name (`bandplan.scan_choices`), nested inside Public
     Safety the way Remote Controls sits inside 70 cm, so the ribbon names
     them too. `scan: standard` is the first chip kept off Simple. A card
     found there reads *Trunked Radio*, and its description says a channel
     busy in every sweep is a control channel to type into the Trunked
     page. Recognising one, and an *Open system* button, came next: see
     step 5.
   - Driven offscreen at 1900, 1280 and 1100 pixels wide at all three
     levels, with real fonts (`QT_QPA_FONTDIR`); never on the real window.

   **Asked for the same day: calls that linger, and a hold by number.**
   - **Talking now was too quick.** A call leaves the decoder's list 2 s
     after the last grant that mentioned it (`CALL_HOLD_S`), and its card
     went with it at the next update. Most calls are a few seconds long, so
     a card was often gone before anybody had read whose it was. Now a card
     stays `LINGER_S`, 2 s, longer (`trunkcard.CallLinger`). While it does:
     - it is greyed, its talk time is in the past tense (*talked for 4 s*),
       and it says *Ended a moment ago*;
     - a call the radio went to says how that went instead, in the words
       it used a moment earlier, so the sentence does not change as the
       call leaves;
     - Hold and Skip stay on it, which is when somebody reaches for them.
   - **The decoder's hold was not the lever.** It answers whether a call is
     still going, and the follower depends on that answer. A longer hold
     would merge two calls on one talkgroup into one call with one start,
     and the reply would then be passed over as already tried.
   - **A talkgroup that talks again inside the linger is the same card
     lighting up again**, in the place it first took. One conversation
     reads as one card rather than a card going and another arriving.
   - **The linger runs on the page's own clock, not the receiver's**,
     because a stopped session stops the receiver's. With no session
     running, nothing is drawn at all. Before this, the calls in the last
     update stayed on the page after Stop, still saying *talking for* and
     *Playing now*.
   - **A talkgroup can be held by its number.** *Hold a talkgroup*, in the
     Voice box, takes the decimal number a published list of the system
     gives (the DEC column on RadioReference). It is offered wherever Hold
     on a card is: at every level, once the decoder is installed. The
     follower needed no change, because it already held any number.
     - Unlike Hold on a card, it sets the hold rather than toggling it, and
       it switches Play calls on. A hold is a choice about what plays, and
       with nothing playing it would be a button that did nothing.
     - The button is greyed until the digits make a talkgroup, 1-65535.
     - Until the held talkgroup has been heard on the site being read, the
       voice line says so, and that a site only carries a talkgroup while
       one of its radios is nearby. That is the usual reason a number
       looked up in a list stays silent.
   - **Then the hold moved into that field** (asked for the same day, from
     a screenshot). A line under it had said *Holding Talkgroup 205: only
     its calls are played*, beside its own Stop holding button, which made
     two rows saying one thing. Now the field is where a hold is shown as
     well as typed (`trunkcard.hold_state`):
     - a hold set from a card puts its number in the field. The number is
       lit, the caption reads *Holding talkgroup:*, and the button becomes
       *Stop holding*. The sentence went to the field's tooltip;
     - after Stop holding, the number stays, unlit, beside *Hold*, so
       holding it again is one press;
     - a different number typed over a hold turns the button back into
       *Hold*, and pressing it moves the hold. Leaving the field without
       pressing it puts the held number back, so the row says what is held
       whenever nobody is typing in it. Moving to the row's own button does
       not count as leaving, or a click would undo the typing before it
       landed;
     - Return in the field only ever holds. The button lets go only when it
       says Stop holding.
   - The *talkgroups* and *trunked-voice* Learn articles say all of this.
   - 12 tests of the linger, the field and the words. Driven offscreen at
     all three levels against a stub engine, including a card's Hold, Stop
     holding, and typing over a hold then leaving or clicking; none of it
     has met real air.

### Built before it was written down: Record calls

A *Recording* box on the Trunked page, at Standard, was built on
2026-12-17 and not recorded here until later the same day. It has never met
air: no recording of a call exists yet.
- **What it does:**
  - *Record calls* records each call as it plays, through the same
    `ReproRadio` as the listening screen's Recording section, with the
    follower as the squelch. So what is recorded is what was played, and
    only that.
  - The audio is the call after the AGC and before the volume, as for any
    unattended recording.
  - It turns Play calls on, as Hold a talkgroup does, because a call is
    recorded as it plays.
- **One file is one conversation.** A call on another talkgroup ends the
  open file even inside the hang. The hang is the follower's reply window,
  so a reply lands in the file of the call it answers.
- **The notes:** each file's `.rrlog` carries a `call` event per call. It
  holds the talkgroup, its name if it has one, the radio, the frequency,
  the phase and slot, and emergency. The system's identity goes in the
  first line. Between calls the recorder is handed silence for as long as
  the block lasted, so a pause is not mistaken for the radio being
  borrowed.
- **The controls:**
  - the format and *Stop after*, both remembered;
  - *Open recording folder*.
  - Left out on purpose: a per-file cap (a conversation is over long before
    one) and a hang setting (the follower's).
- **Tests:** `tests/test_repro.py` (one conversation per file, another
  talkgroup splits it, notes) and `tests/test_engine.py` (needs a session;
  a call recorded as it plays; named and unnamed talkgroups; waiting for
  the next call).
- **Check on air:**
  1. Record calls for ten minutes on the Motorola system.
  2. There should be one file per conversation in `~/BetterSDR Recordings`,
     each playable.
  3. Each file's notes should carry a `call` line per call, naming the
     talkgroup.
  4. The Recordings screen should list each file with its transmissions.

### What is not covered

- Voice has played real calls on both systems (2026-12-17), all of them
  Phase II. It has not been checked against the reply rule, and with no
  Phase I call heard, `-mq` has not been tested. Talkgroup names, the
  listening screen's notice and the Public Safety chip have been run on air
  by me and not by the user. A real RadioReference export has not been
  imported, and Record calls has never met air.
- A hold matches a call's own talkgroup number and nothing else. If a held
  talkgroup is patched into another and the system grants the patch's
  calls under the other number, they will not play while the patch lasts.
  Whether the local systems do that has not been looked at.
- Recognising a control channel has been tested on synthetic air in the
  CQPSK and simulcast forms only. Synthetic C4FM matches the frame sync at
  0.74-0.85 against a threshold of 0.8, so a single look reads it about
  half the time; real air matches at 0.92-0.94 (docs/FACTS.md). Both local
  systems were read on air in a single look. A plain C4FM system has never
  been met.
- A talkgroup's name belongs to one system. The same agency on a
  neighbouring system, or a patch carrying another system's talkgroup, has
  to be named again there.
- The listening screen's notice is read from the channel at the centre of
  the window after the front end. Offset tuning moves the tuner and the
  front end mixes the channel back, so it reads the same either way: at a
  200 kHz offset, the first look recognised 854.4875 MHz and 196 frames
  read with none bad. A control channel tuned as any mode other than
  narrow FM is not looked at, and one tuned a few kHz off its frequency
  has not been tried.
- The 700 and 800 MHz *Public Safety* band runs 764-869 MHz and so takes in
  the phones' uplinks and the 824-849 MHz cellular band, which are not
  public safety. Only the Trunked Radio bands inside it are drawn from what
  is actually transmitted there.
- The hunt for a standby control channel has never met one going away on
  air; it is tested on synthetic noise only.
- The soft Viterbi takes the phase step as a straight line, and the phase is
  a circle: +3 and -3 are neighbours across 180 degrees, so an outer symbol
  pushed over the edge arrives as its own negative - the one error the
  trellis cannot reliably undo, at 39 of 98 positions on synthetic blocks.
  Nothing on air has shown a cost (98-100% whole); a circular metric is the
  first thing to try if a weak system reads badly.
- Only P25. DMR, NXDN, Motorola Type II (SmartNet) and EDACS control
  channels are not read; none was found here. One steady channel at
  935.3246 MHz was not examined. (Amendment 26's survey read it on
  2026-12-18: a P25 control channel of a third system. A fourth is at
  167-173 MHz.)
- Extended messages sent as multi-block PDUs (DUID 0xC) are not read; the
  Motorola system's grants all arrived as single control messages, so
  nothing is known to be missing yet.
- L3Harris's own messages (MFID 0xA4, about half of everything the 700 MHz
  system sends) are counted and ignored.
- 851.4125 MHz on the Motorola system transmits link-control terminators
  continuously. Why is not known.

## Amendment 26 — Digital voice on the listening screen, starting with DMR (2026-12-18)

*Written in the shape of Amendment 25: why, what is known about the air,
what the decoder says it does, what is decided, and the steps. Nothing is
built.*

### Why

The Public Safety band's own description already says it: much of it "is
now digital and sounds like a harsh buzz". The same is true on 70 cm, where
radio amateurs run DMR, D-STAR and Fusion repeaters, and on the business
channels that schools, hotels, warehouses and security firms use. Today the
buzz is all the app gives:
- the listening screen plays the discriminator;
- Discover lists the channel under its band's name;
- Monitor's voice detector calls it data, which is true and not the
  interesting answer (Amendment 25 used the same words about a control
  channel).

Amendment 25 has already put a decoder for all of these on the user's
machine. dsd-neo, fetched from the Trunked page, decodes DMR, NXDN, D-STAR,
Yaesu System Fusion and dPMR as well as P25, and it has played real calls
here. What is missing is the app knowing that a channel carries one of them,
and handing the channel over.

This is the easier half of digital voice. A conventional channel has no
control channel and no list of calls to follow. A DMR repeater is a
frequency, like an analog one: somebody tunes to it and hears it. That is
the listening screen's job, so this goes there, not on a new page.

### What the air here looks like

Not known.
- Amendment 25's survey swept 150.8-174, 450-470, 769-775, 851-869 and
  935-941 MHz, but it looked only for P25's frame sync. "Nothing else
  trunked" says nothing about DMR.
- The Public Safety chip's one scan on air found 42 channels, 27 of them
  modulated. None was examined.
- A steady channel at 935.3246 MHz, in the 900 MHz business band, was never
  examined. Steady is what a repeater's rest channel or a trunked DMR or
  NXDN control channel looks like, among other things.

So step 1 is a survey, and what it finds may reorder everything after it.

### What the decoder says it does

Read on 2026-12-18 from dsd-neo v2.14.1's `docs/cli.md`, `docs/api.md` and
`docs/network-audio.md`, and not seen. That is the footing FACTS.md's
dsd-neo section was on before Amendment 25 ran the program. Items marked
*(summary)* came from a summary of the page rather than its text, so they
are the first to check.
- **Modes:**
  - `-fs` is DMR with both slots, and `-fr` is DMR single-slot mono;
  - `-fi` is NXDN48 (6.25 kHz) and `-fn` NXDN96 (12.5 kHz);
  - `-fd` is D-STAR, `-fy` Fusion and `-fm` dPMR;
  - `-fa`, the default, is auto: "every digital mode except TETRA".
    Whether auto searches on an I/Q stream is not said. The one line that
    comes close, in the P25 hunt section, is "An I/Q replay never
    searches".
- **Rate:** the `iqtcp` rate may be 8 kHz to 3.2 MHz. Below 16 kHz for
  most digital modes, or 12 kHz for NXDN48 or dPMR alone, it warns. The
  48 kHz stream `decode/p25voice.py` already sends covers every mode.
- **Audio:** `-o -` writes 16-bit audio at 8 kHz, "often stereo (2
  channels, interleaved) by default".
  - For DMR, `-z` names a preferred slot, which "plays alone, in both
    ears"; auto plays both.
  - One-channel output sums the slots.
  - `-V` is the slot mask the Trunked page already uses.
  - Which ear carries which slot is not documented.
- **Modulation:** `-mc` is C4FM, `-mg` GFSK and `-mq` CQPSK *(summary)*.
  The trunk-scan table gives DMR and NXDN "auto or gfsk". The defaults are
  not documented, so nothing is locked for these modes. `-xr` marks a DMR
  transmitter as inverted and `-xd` a dPMR one *(summary)*.
- **The API:**
  - a `call` slot carries `slot`, `state`, `tg_id`, `src_id`, `enc`,
    `emergency` and `protocol_label`, among others;
  - `event` rows carry the colour code (`access_code_kind` 1, DMR 0-15),
    NXDN's RAN (kind 3), a talker `alias` and `gps`;
  - the Trunked page subscribes to `call` only.
- **Trunking:** dsd-neo can follow DMR Tier III, Capacity Plus, Connect
  Plus and NXDN trunking itself, with `-T`. It refuses `-T` on an I/Q
  stream.
- **Keys:** there are a dozen flags for them (`-b`, `-H`, `-k`,
  `--dmr-tg-key-csv` and more).

### Decided

**The same decoder, and the same install.** No second download. The
Trunked page's *Set up voice...* is the one install, and the listening
screen offers the same button, through the same `core/plugins.py`, where it
finds a digital channel and no decoder. The patent position does not
change. DMR, NXDN and Fusion's ordinary voice use the AMBE+2 vocoder that
P25 Phase II already plays here; D-STAR uses the older AMBE. dsd-neo's own
patent record ships inside the plugin
(`share/doc/dsd-neo/licenses/mbelib-neo/legal/patents.md`, reviewed by its
authors 2026-10-17). It lists US 8,359,197 as active, projected to
2028-05-20, which is the patent Amendment 25 found. As before, the app
ships none of it: the user's press fetches it.

**The app names the mode; the decoder does not hunt.** The channel is
recognised from its frame headers, the way a P25 channel already is
(Amendment 25, step 5). So the card and the screen can say why: *4800
symbols/s, DMR repeater frames, colour code 1*. The decoder is then started
in that one mode, never `-fa`. The reason on screen stays the app's own
measurement, and a decoder hunting across modes is one more thing that can
lock onto the wrong answer. Where the decoder's own `protocol_label`
disagrees, the decoder wins and the screen says so, because a later and
more direct measurement beats an earlier inference.

**Conventional only.** A trunked DMR or NXDN system is named as one, if its
headers can tell, and not followed. dsd-neo will not trunk an I/Q stream, so
following one would be the engine's job, as it is for P25. That is a later
amendment.

**No keys.** dsd-neo takes a dozen kinds of key. The app passes none and
offers no field for one. An encrypted call is said to be encrypted and not
played, in the Trunked page's words. A key belongs to whoever encrypted the
channel.

**Two slots, one voice.** A DMR repeater carries two conversations at once.
Summing them, which is dsd-neo's one-channel output, plays two people
talking over each other. So the slot that started first plays, and the
screen says the other is busy too. From Standard it can be switched,
through `slots_onoff_set`, the way the Trunked page switches a Phase II
slot, without a restart.

**It earns the gapless stream, like FLEX and a control channel.** A DMR
burst is 30 ms and a block read 27 ms. If P25's control channel is any
guide, voice will not survive `read_sync`'s gaps. Step 1 measures that
rather than assuming it. The watch that recognises the channel is what
earns the stream: a third term in `_pager_stream_wanted`.

### The steps

1. **A survey, with the decoder's own word as the reference.** No app
   code; a scratch run, as Amendment 25's was.
   - **Sweep** four passes each of the chips that carry two-way radio
     (both halves of Public Safety, 2 m and 70 cm Amateur, Walkie-Talkies)
     and of the stretches with no chip: 162.55-174 MHz (Public Service),
     467.725-470 MHz (business radio) and 896-901 and 935-940 MHz (the
     900 MHz business band).
   - **Capture** 20 s of every channel that was up in at least two passes,
     at 240 kS/s, through the gapless stream.
   - **Ask the decoder.** Feed each capture to dsd-neo in auto, through the
     `VoiceDecoder` plumbing that exists (the IQ socket and the control
     link). Keep its `protocol_label`, the colour code or RAN, whether any
     voice came out, and whether it was encrypted. That is the ground truth
     step 3 is checked against, and it comes off the air rather than off a
     synthetic transmitter. FACTS.md has the reason: synthetic C4FM matched
     P25's sync worse than any real transmitter. If auto does not search on
     an I/Q stream, run each capture once per mode instead.
   - **Measure** on one busy DMR channel: how many voice frames survive
     block reads against the gapless stream, and what dsd-neo costs at
     48 kHz.
   - **Listen** to a sample of each kind.

   It writes a FACTS.md section, *Conventional digital voice*, in the shape
   of the P25 one: what is here and in which bands, how many channels, the
   share encrypted, and whether the stream is needed. The order of steps 3
   and 6 follows from it. A mode nobody transmits here goes to *What is not
   covered*.

2. **The decoder, for every mode.** `decode/dsdneo.py` (new),
   `decode/p25voice.py`, `tests/fake_dsdneo.py`.
   - **A move first.** The child process, the sockets, the control link and
     `_Layout` move out of `p25voice.py` into `decode/dsdneo.py`
     unchanged. `p25voice.py` keeps only what is P25's: the `-X` seed and
     Phase I's `-mq`. Every existing voice, follower and engine test passes
     unchanged, which is what proves a move. The Trunked page then plays a
     call on air again before anything is built on top.
   - **`VoiceSetup` takes a mode instead of a phase.** The arguments and the
     expected channel count are one table:

     | Mode | Arguments | Channels |
     |---|---|---|
     | P25 Phase I | `-f1 -mq` | 1 |
     | P25 Phase II | `-f2`, `-X` | 2 |
     | DMR | `-fs` | 2 |
     | NXDN48 / NXDN96 | `-fi` / `-fn` | step 1 |
     | Fusion | `-fy` | step 1 |
     | D-STAR | `-fd` | step 1 |
     | dPMR | `-fm` | step 1 |

     For the modes after DMR the documentation says only "often stereo", so
     `_Layout`'s check on the audio decides, and the table records what
     step 1 saw.
   - **DMR's single-slot `-fr` is not used** unless step 1 finds a direct
     (radio-to-radio) channel that `-fs` cannot play.
   - **The control link also subscribes to `event`**, for the colour code,
     NXDN's RAN and a talker alias where a radio sends one.
   - **The fake learns the new modes** as documented.

3. **Recognising DMR.** `decode/dmr.py`, `tests/synth_dmr.py`,
   `tests/test_dmr.py`.
   - **The front end is shared, not copied.** DMR is four-level FSK at
     4800 symbols/s with P25's dibit mapping. So the phase-step front end,
     the sync hunt and the timing refinement in `decode/p25.py` serve both.
     DMR brings its own sync words and what follows them.
   - **A header is a sync and, behind a data sync, the slot type.** That is
     20 bits under Golay(20,8), holding the colour code and the data type.
     A slot type that decodes is the confirmation that P25's NID is, so one
     look is enough, and it gives the colour code too.
     - A voice sync carries no slot type. Alone it makes the channel *BEST
       GUESS*, not certain.
     - A repeater fills an idle slot with idle bursts, which carry data
       syncs, so most looks at one get the certain answer.
     - The hard case is both slots carrying voice at once: one voice sync
       per slot every 360 ms, which a 100 ms look will often miss. A
       channel read once stays read, across passes and across the watch's
       looks.
   - **Which sync was seen says who is transmitting.** Base-station syncs
     mean a repeater; mobile and direct-mode syncs mean radios talking to
     each other. Both are worth saying.
   - **An inverted transmitter** correlates with the sign reversed. The
     reader reads it either way and records which, so the decoder can be
     told (`-xr`, *(summary)*) rather than left to find out.
   - **The tables** come from ETSI TS 102 361-1 and are checked against a
     second, independent source before any test is written against them.
     Two of P25's tables were wrong one way round and only the CRC could
     tell (FACTS.md). Here the Golay check is the CRC.
   - **`synth_dmr.py`** builds repeater and direct bursts, with idle and
     voice slots, and shares no arithmetic with the receiver. The
     thresholds are set from step 1's captures and from measured noise,
     never from the synthetic signal alone.
   - **Wired in where P25's look already runs.** `Sniffer` answers with the
     mode beside P25's headers, the sweep keeps the most telling look per
     channel, and the listening path's watch (`ControlWatch`, or a watch
     beside it on the same look) recognises the channel. A look's cost is
     measured at 2.4 MS/s and at 240 kS/s.
   - **Check on air:** a sweep names every DMR channel step 1 found, most
     of them in one look, and names nothing the decoder called something
     else.

4. **Playing it.** The engine, `ui/listen_view.py`,
   `ui/widgets/stationpanel.py`.
   - **The audio.** When the watch recognises a DMR channel and the decoder
     is installed, the engine starts dsd-neo in that mode and feeds it the
     channel cut out of the window at 48 kHz (`VoiceChannel`, as for a
     trunked call).
     - Its audio takes the demodulator's place in front of `AudioChain`,
       where HD Radio's does (`Engine._run`, beside `_feed_hd`). Volume,
       mute, the AGC and the recorder follow with no new code.
     - The demodulator keeps running for the meter, the squelch and the
       pager tap. Only its audio is set aside.
     - Between transmissions the decoder is silent, which is the honest
       sound of a digital channel with nobody on it.
   - **Giving it back.** When the watch stops recognising the channel (no
     frame for `WATCH_LOST_S`), the decoder stops and the analog audio
     returns.
     - One process at a time, for the listening path or for a trunked
       session, never both. Anything that borrows the radio stops it where
       `_end_hd` is called.
     - A retune or a change of mode means a new process, behind the fence
       a retune already needs.
   - **The slot and encryption rules** from *Decided*.
   - **The screen.** The station panel is the place for it: it is "what
     the station says about itself", and a DMR channel says a lot.
     - The first line is who: *DMR repeater, colour code 1*.
     - The second is what is being said: the talkgroup, the radio, the
       talker alias if one was sent, the slot, and the other slot if it is
       busy.
     - Its badge follows the HD badge's rule: hollow while the channel is
       recognised and not being played (no decoder, or encrypted), filled
       while it is.
   - **No decoder yet:** the panel says what the channel is and offers *Set
     up voice...*, with the Trunked page's confirmation.
   - **A tick box from Standard, *Play digital voice***, on by default and
     remembered, for anybody who wants to hear the signal itself.
   - **Recording.** Repro-Radio records what is played. Each file's notes
     get a `call` event per transmission (talkgroup, radio, slot, colour
     code), the shape Record calls already writes.
   - **Check on air:**
     1. Tune to a DMR repeater from step 1.
     2. Within a few seconds of the first transmission, the panel should
        name it and the voice should be heard: intelligible, at the right
        speed.
     3. Mute and volume should work on it.
     4. When the repeater goes quiet, the panel should say nobody is
        talking and nothing should play.
     5. Tune away and back; it should be recognised again.

5. **The words.** The classifier, Discover, Learn.
   - **The card** reads *Digital two-way radio* at Simple. From Standard it
     gives the kind and the colour code, *DMR repeater, colour code 1*:
     the same progressive disclosure the channel names use, and no
     acronyms at Simple.
     - Its reasons are in the app's own words, such as "carrying DMR
       frames from a repeater" and "two conversations can share it".
     - Listen goes to the listening screen, which plays it.
   - **Monitor's card drops "Data?"** once the frames are read, as it does
     for P25.
   - **The results filter gets the kind for free**, because the kind is the
     classifier's label.
   - **Public Safety's band description** stops calling digital "a harsh
     buzz" once the buzz can be heard.
   - **Learn:**
     - *digital-voice*: what DMR, NXDN, D-STAR and Fusion are, who uses
       each, why each sounds like a buzz on FM, and why some never plays;
     - *dmr-slots*: two conversations on one channel, and what the colour
       code is;
     - *trunked-voice* points at the first;
     - the panel's caption and badge link to both.

6. **The other modes, in the order step 1 puts them.** Each is a header
   reader beside DMR's and a row in step 2's table. Nothing on the screen
   changes shape.
   - **Fusion:** 4800 symbols/s like DMR, a 40-bit sync, and a FICH under
     Golay(24,12). The same front end and the same kind of confirmation.
   - **NXDN96:** 4800 symbols/s, a 20-bit sync once per 80 ms frame, and a
     LICH guarded by one parity bit. One hit proves little, so the
     confirmation is the sync again at its 80 ms period. A 100 ms look can
     hold it once and a 200 ms look twice; the look's length is measured,
     as P25's was.
   - **NXDN48 and dPMR:** 2400 symbols/s, so a second front end at half the
     rate. Only if step 1 finds either.
   - **D-STAR:** two-level GMSK, with a voice sync every 420 ms, longer
     than any look. It is not recognised from its headers. If step 1 shows
     that auto does search on an I/Q stream, a channel that looks digital
     and that no reader names can be offered to the decoder in auto, and
     its `protocol_label` believed, with the reason saying whose word it
     is.

7. **Monitor - decided after step 4 has met air.** Monitor already stops
   on channels and listens through the voice detector, which hears DMR as
   data. Playing digital voice there means starting the decoder for every
   audition and holding the gapless stream through a session that retunes
   constantly, which `_pager_stream_wanted` keeps out of a monitor today.
   It is worth doing only if step 4 shows the decoder locks fast enough to
   be worth stopping for.

### What is not covered

- **Trunked DMR and NXDN** (Capacity Plus, Connect Plus, Tier III, NXDN
  trunking): named at most, never followed.
- **Talkgroup names on a conventional channel.** `core/talkgroups.py` keys
  a name by a P25 system's identity, which a DMR repeater does not have;
  the key would be the frequency and the colour code. Not planned until
  asked for.
- **Who a radio ID belongs to.** Amateur radio IDs map to callsigns in a
  public database, which is a download the app does not make. The talker
  alias some radios send is shown instead.
- **Positions** some radios send (`gps`, the API's `positions` topic). They
  could go on the aircraft map one day.
- **A repeater carrying both analog and digital**, such as Fusion's
  automatic mode select. It is handled only by step 4's lost-channel rule.
- **Encrypted calls**, by decision.
- **Everything about dsd-neo's behaviour** in this amendment is read from
  its documentation and not seen, as Amendment 25's was before the program
  ran.

### Progress

**Step 1 is done** (2026-12-18), except the listening. The numbers are in
FACTS.md, *Conventional digital voice facts*. It was a scratch run, as
planned: no app code changed.
- **What it found.** Of 51 recorded channels:
  - 14 carry DMR, and all but one are trunked:
    - nine are Capacity Plus channels;
    - three are Capacity Max or Connect Plus control channels;
    - one is too weak to say.
  - **The one conventional repeater, 452.275 MHz, sent idle bursts for
    about 4 s in three minutes and no voice.**
  - NXDN is one trunked system's two control channels.
  - P25 adds seven more control channels.
  - **No Fusion, D-STAR, dPMR or NXDN96.**
- **What it confirmed.**
  - The decoder plays DMR from the 48 kHz stream that exists, unencrypted
    here, at 2-3% of a core.
  - It writes nothing between calls.
  - DMR's audio is two channels, one slot to an ear when both are busy.
  - Block reads lose 3.5-7.4% of bursts at their best, so the stream is
    earned, as decided.
  - Every transmitter is normal polarity.
- **What it settled about *Decided*.** Auto does hunt
  on an I/Q stream, so step 6's D-STAR fallback is possible. But it reports
  invented NXDN, IDAS and dPMR syncs on every analog channel, at a rate a
  reader of its `status` would believe. "The decoder does not hunt" stands
  on a measurement now.
- **What follows by the amendment's own rule.** Fusion, D-STAR, dPMR and
  NXDN96 go to *What is not covered* until somebody here transmits them.
  So step 6 is empty, and NXDN48 waits on trunking.
- **Open, and the user's to decide: "Conventional only" leaves almost
  nothing to hear here.** Its one channel was on air for 4 s in three
  minutes. A Capacity Plus channel, though, *is* a repeater, and dsd-neo
  plays it in `-fs` exactly as it would a conventional one: 464.875 MHz
  gave 95 s of voice in three minutes.
  - The proposal is to treat one Capacity Plus channel the way a
    conventional channel is treated, and to say what that misses: *one
    channel of a trunked system; calls on its other channels are not
    heard*. Steps 2-5 then stand as written.
  - Telling the two apart needs more than the slot type step 3 planned on.
    The conventional repeater's idle bursts were IDLE, and the Capacity
    Plus channels sent CSBKs whose content names the system. So the CSBK
    itself has to be read: BPTC(196,96) and its CRC.
  - Following a Capacity Plus system from channel to channel is a later
    amendment. Each channel announces the rest channel by logical number,
    never by frequency, so the map would have to be learned off the air or
    imported.
- **Found on the way, for step 5.**
  - The classifier called two continuous digital channels *Unmodulated
    carrier*.
  - Business DMR at 463-465 MHz is named *Walkie-Talkies*.
- **Not done: listening.** A sample is 134 s of 464.875 MHz decoded, both
  slots, in the scratch folder of the session that ran the survey. It is
  temporary. The app's voice detector heard speech in it; nobody has.

**Steps 2-5 are built** (2026-12-18), on the user's decision that a
Capacity Plus channel is played like a conventional one, with the screen
saying what that misses: *one channel of a trunked system; calls on its
other channels are not heard*.
- **Step 2:** `decode/dsdneo.py` holds the child process for every mode;
  `p25voice.py` keeps what is P25's. DMR is `-fs`, with `-xr` for an
  inverted transmitter. The control link reads the colour code from `call`
  and a talker alias from `event`.
- **Step 3:** `decode/dmr.py` reads the bursts. The front end is not
  P25's phase step after all, and the control block has to be read whole
  to name the system (FACTS.md). `Sniffer` gives the sweep both answers in
  one look, the classifier names *Digital two-way radio* and *Digital radio
  control channel*, Monitor never auditions either, and the two-way bands
  ask for a 100 ms look.
- **Step 4:** `dmr.DmrWatch` recognises the channel on the listening path,
  beside `ControlWatch`, and waits out a retune before its first look. The
  engine starts dsd-neo for a channel worth playing, and its audio takes
  the demodulator's place in front of the audio chain. The sound card is
  parked between transmissions, and the decoder earns the stream. A retune,
  a new window or anything that borrows the radio lets the decoder go, off
  the DSP thread. `decode/dmrvoice.py` picks the slot: the first to talk,
  never an encrypted one, or the one chosen under *Slot to hear*.
  Repro-Radio records it a transmission at a time, gated by the voice, with
  a `call` line carrying the colour code. The station panel names the
  channel and who is talking, with a DMR badge, and a box under the
  controls (`widgets/digitalnotice.py`) offers *Set up voice...* with the
  Trunked page's confirmation. *Play digital voice* is remembered.
- **Step 5:** the card words, the Public Safety description, and two Learn
  articles, *digital-voice* and *dmr-slots*.
- **On air:** headless and silent, seven channels, recognised and decoded;
  the conventional repeater played a transmission (FACTS.md). The screen
  was driven offscreen only, and nobody has listened.
- **Check on air** (step 4's list, unchanged): tune to 452.275 MHz and
  wait for a transmission; the panel should name it and the voice play.
  Tune to a Capacity Plus channel at a busy hour (464.875 MHz gave 95 s of
  voice in three minutes during the survey) and listen to a call or two.
  Untick *Play digital voice* and the buzz should come back.


---

## Amendment 27 — The redesign: one look, a rail, and the radio on every page (2026-12-18)

*Why, what is decided, and what is built so far.*

### Why

By December the app did everything it set out to and looked like six
applications sharing a window. Every page carried its own stylesheet with its
own copy of the palette - about four hundred hex literals across twenty-five
files - so the same button was a different shape on the next page. The page
buttons and the level buttons shared one strip and one drawing, so the
control that changes how much of the whole app is shown looked like a seventh
page. Discover put a bright Listen button on every one of fifty cards. The
radio kept playing behind every page (deliberately, `Engine.start_audio`),
but its volume and mute were only on the listening screen. And four pages
opened with a permanent paragraph explaining themselves.

### What is decided

The user chose, on 2026-12-18:

1. **Foundation first, then a page at a time,** with screenshots after each
   so the direction can be steered.
2. **Dark only, done well.** The spectrum and waterfall read best on dark,
   and one theme can be finished.
3. **Explanations where they are needed.** A page gets a one-line subtitle;
   the full explanation is its empty state, before the first scan or
   session, and stays one click away through Learn. Nothing is lost.

4. **Every page reads at the common screen sizes, not one monitor's**
   (2026-12-18, during step 2). Windows' display scaling is the reason it
   matters: a 1920 x 1080 laptop at 125% gives the app 1536 x 864 logical
   pixels, and at 150% only 1280 x 720. A layout scales with the room it
   is given - more columns, a row that wraps - rather than assuming one.

And from the brief: **every back-end function stays reachable**, and the
technology stays Qt. A web front end would be a new unsigned program, which
Smart App Control blocks outright (Amendment 17); QML would mean rewriting
the spectrum, the waterfall and the map for nothing the widgets cannot do.

### Step 1 - the foundation (built 2026-12-18, checked on hardware the same day)

- **`ui/theme.py`** is the one place the look is decided. `C` names every
  colour by its job (`BG`, `SURFACE`, `FIELD`, `LINE`, `TEXT_2`, `ACCENT`,
  `ACCENT_SOFT`...); stylesheets spell them `@text-2` and pass through
  `qss()`, which raises on an unknown token. A widget says what it is with
  `set_role` - `primary`, `subtle`, `chip`, `card`, `title` - and the one
  application stylesheet draws every role the same way. `apply()` sets
  Fusion, a dark palette, Segoe UI at 13 px with Segoe Fluent Icons as the
  fallback family, and the sheet. **Fusion, not the Windows 11 style**: the
  latter draws parts of itself from the system's own light or dark setting,
  so a dark app on light-mode Windows grew white drop-downs, and offscreen
  screenshots did not match the window.
- **Icons are Segoe Fluent Icons code points** in ordinary strings
  (`widgets/icons.py`), not emoji. Qt falls back to the icon font for any
  private-use character, so every `glyph()` call site is unchanged. The
  shield and the pager, which were empty boxes as emoji, now draw.
- **Check marks and chevrons are SVGs** in `ui/assets/`, drawn in token
  colours (a test holds them to it), listed in the spec like the icon, and
  `tools/build_app.py` checks for Qt's SVG plugin, without which every check
  box is an empty square.
- **`ui/shell.py`** is the frame. A **rail** of the six pages down the left,
  icon over name, with the level at its foot opening a picker that says what
  each level means. A **now-playing bar** along the bottom of every page:
  what is playing (station, programme, band) or which page has borrowed the
  radio, a recording or overload pill, the window and gain at Expert, and a
  speaker button and volume. The bar's volume and mute are *bound to* the
  listening screen's own slider and Mute box, which are no longer in the
  column but remain the one record of both. The launch silence is a Play
  button, not a crossed-out speaker - not started is not muted. The status
  bar is gone; what it said is in the bar.
- **Every page's stylesheet is pruned** to what is particular to it, with
  colours as tokens. Cards are 10 px radius with their icon in a tile;
  badges are tinted rather than solid where the meaning allows (a filled HD
  badge still means decoding and a hollow one means carrying it).
- The spin-arrow test now runs every page under the application sheet as
  well as alone, under both styles. `tests/test_shell.py` covers the bar's
  words, the speaker button and the token resolver, and fails if a retired
  palette colour reappears in `ui/`.

**Check on hardware:** open the app. The rail should be down the left and
the bar along the bottom with ▶ on it; Discover should be silent. Press ▶:
the radio should play. Go to Listen and back; the volume should follow the
bar. Open Recordings: the speaker should show muted and be greyed, and the
sound return on leaving. Start Aircraft; the bar should say *Listening for
aircraft*. Pick the level from the foot of the rail.

**The user's verdict on step 1 (2026-12-18): "a big improvement overall"**,
given on before-and-after screenshots of Discover, Listen, Trunked and
Recordings at Standard. **The hardware check above passed** the same day:
the user ran the app on the radio and reported it fine.

### What step 1 taught

The things below took a wrong picture each to find. Don't re-derive them.

- **Offscreen Qt finds no fonts without `QT_QPA_FONTDIR`.** Every glyph comes
  out a box, and that looks like a broken icon font. `tools/screenshots.py`
  sets it to `C:/Windows/Fonts`.
- **Qt's stylesheets have no `text-transform`.** An eyebrow heading in capitals
  has to be written in capitals.
- **A wrapping `QLabel` in a centred card needs the card at a fixed width.**
  With only a maximum width, height-for-width never settles: a title is cut in
  half and the second line of a list goes missing (`ProblemView`, 600 px).
- **A painted button draws its focus ring only after the keyboard gave it
  focus.** A ring left behind by a click looks like a second selection on
  the rail (`RailButton._keyboard_focus`).
- **The application sheet styles every spin box**, so its arrows are stacked
  everywhere (`theme.SPIN_ARROWS`). A page sheet that styles a spin box again
  must append them, and `test_spin_arrows.py` reads the source for that.
- **A heading over the first visible section must not draw its rule.**
  `ControlPanel._mark_first` moves the `firstSection` flag whenever the level
  or a fold changes which heading is first.
- **`Engine.latest()` is a peek**, so the bar and the page can both read the
  same frame.

### How each page is done

1. Rework the page. Its stylesheet keeps only what is particular to it.
   Anything shared becomes a role in `theme.APP_STYLE`.
2. Keep every function the page had. Move a control, fold it or put it
   behind a menu, but never drop one. Its Learn `where:` line moves with it,
   and `test_learn.py` keeps every `topic=` honest.
3. Move the page's paragraph into its empty state (before the first scan or
   session) and give it a one-line subtitle in its place.
4. `pytest` and `ruff check .` clean. Then, with BetterSDR closed, because it
   holds the dongle, run:
   `.venv/Scripts/python.exe tools/screenshots.py <folder> --pages <page> --sizes common`
   It photographs all three levels by default, and `--sizes common` does it
   at the window's 900 x 600 minimum and maximised on 1280 x 720, 1366 x 768,
   1536 x 864, 1920 x 1080 and 2560 x 1440 (decision 4). Look at every
   picture before showing any, because a clipped label or a stray rule is
   easy to miss. `--scan 0` shows a page before its first use; `--pick`
   marks Discover's first card as picked.
5. Show the user the pictures and wait for their steer before starting the
   next page. That was decision 1. **Changed on 2026-12-19**, during step
   6: "no need to provide before and after pics. I'll take a look at the
   program myself and provide feedback if needed." The pictures are still
   taken, to check our own work; what the user is given is what changed
   and what to check by hand, and the next page waits for their word.

### Left for the page passes

What step 1's pictures showed and deliberately left to each page's own
pass:

- **Discover:** done in step 2, below.
- **Listen:** the header row is crowded. At Expert the *Output* drop-down is
  cut to "System defa", because `fit_to_column` caps its width.
- **Trunked:** done in step 5, below.
- **Recordings:** done in step 6, below.
- **Aircraft:** done in step 4, below.
- **Learn:** done in step 7, below.
- **Domain palettes stay as they are:** the map, the song strip's verdict
  colours, the meter's gradient, and the spectrum's peak, allocation and
  marker colours. They are data about the picture, not the theme.

### Step 2 - Discover (built 2026-12-18, approved and checked on hardware the same day)

The plan was confirmed on 2026-12-18 with two choices. **Every card keeps a
dim ▶**, lit into Listen on the card under the pointer, the one with the
keyboard's focus, or the one last picked, so the cards still show that
they do something. **A card's title is a name where one is known,
otherwise the frequency.** The name comes from the saved list, then the
listening history (what RDS or HD Radio called the station last time), then
the band plan's channel name. Then, mid-build, decision 4 above.

- **The card** (`widgets/signalcard.py`). `PickCard` is the frame both lists
  share. Clicking anywhere on it listens, or opens the system on a control
  channel. Clicks on *What is this?* and on the explanation it opens do
  not. Enter and Space do the same from the keyboard. `card_text` gives
  the two lines: the name or frequency, then the kind, the frequency where
  the title is a name, and the strength. *What is this?* ends the kind
  line rather than taking a line of its own, so a card is about 66 px
  tall. The title and the kind line are `ElidedLabel`s
  (`widgets/elided.py`), which end in "…" rather than widening the card.
- **The name** is `results.known_name`. A saved name that is only a
  classification is not a name (`classifier.is_classification`: every
  band's name and `FIXED_LABELS`), because *Save these to my list* files
  each result under its label. Without that check, a saved scan would
  title fifty cards "FM Radio" again.
- **Columns** (`widgets/cardgrid.py`): as many as fit cards at least
  520 px wide, up to four. A monitor's card needs 700 px, because of Hold,
  Skip and a third line. Maximised, that is one column at 900 px, two at
  1280-1536, three at 1920 and four at 2560; the monitor gets one, two and
  three. Cards are read left to right, then down.
- **The monitor's card** is a `PickCard` too, with Hold and Skip always
  shown as outlined buttons. A held channel's Hold is lit.
- **The top.** The title is *What's on the air*, with one line under it.
  Scan is the page's one `primary`. The options (Sensitivity, Order and a
  *My list* menu holding *Save these to my list* and *Open my list...*)
  sit at the right of the same row. That row is a `FlowLayout` with
  `push_last`, so on a small window the options wrap under the buttons. The
  type chips wrap the same way, instead of being crushed. The whole-dial
  picker at Expert takes a fifth of the page's height, between 104 and
  190 px (`rangepicker.picker_height`), so a 720-line screen still shows
  three rows of results.
- **Before the first scan** the list is the page explaining itself
  (`_intro`): what the old heading said, then *Scan takes a snapshot* and
  *Monitor keeps watching* side by side, with a Learn link each, at most
  960 px wide. An empty list afterwards says why it is empty. At Simple
  it no longer suggests a Sensitivity control the level does not show.

`tests/test_discover.py` covers the words, the names, the columns, the
clicks, the eliding, the grid, the flow and the page's states.

**What step 2 taught:**

- **A box that centres an item by alignment measures its wrapped text at
  the whole row's width.** The intro's paragraphs were cut through their
  second line at 1920 px. Centre it between two stretches instead: a row
  asks each item at the width it is actually given. This is step 1's
  fixed-width lesson, from the other side.
- **Size a fixed-width child from the scroll area's viewport**, never from
  the list it sits in. A fixed-width child stops the list from ever
  getting narrower, so a width read off the list can only grow.
- **A card shown on its own takes the keyboard focus**, and focus lights
  it. A test that wants a resting card has to give the focus to something
  else first.
- **Quiet buttons with no outline read as labels** in a dense list (Hold
  and Skip did).

**Check on hardware:** open Discover. Before scanning, the explanation
should fill the list. Scan FM. Stations you have listened to should carry
their names, and the others their frequencies. Pointing at a card should
light its Listen. Clicking anywhere on it except *What is this?* should go
to Listen on that station. Back on Discover, that card should still be
lit. Then make the window as small as it goes: the options should drop
under Scan, and the cards fall to one column.

**The user's verdict on step 2 (2026-12-18): "looks fine"**, given on the
pictures at every level and six sizes. **The hardware check above passed**
the same day: the user ran it on the radio and reported it fine.

**Seen in the pictures and left for the Listen pass:** the now-playing bar
and the station panel show RadioText as it arrives, gaps and all
("KEXP · Ma   ne Barn"), and a scrolling station name a word at a time
("The"). Both read `station_info`.

### Step 3 - Listen (built 2026-12-18, approved the same day)

The plan was confirmed on 2026-12-18 with three choices. **The broadcast
switches show only where they can work.** **The sound-card picker stays on
Listen**, wide enough to read. **A star beside the readout** replaces *Add to
my favourites*.

- **The frequency row.** The dial buttons sit against the digits, at a fixed
  90 px so a change of step does not move them. The Discover pair are out at
  the two edges and say what they walk: *Previous found*, *Next found*. Side
  by side the four were one box four times, and nothing said which pair did
  what. As the row narrows they give up "found", then the word, keeping the
  arrow (`walk_texts`, `_WalkButton`), and they are always the same width as
  each other. At the 900 px minimum they read *Previous* and *Next*. The
  star is beside "+ step", from Standard, the level of the button it
  replaced. One press saves and stars, as before; it is re-read every
  second, because the list can change behind the page.
- **The row under it.** The meter is 260 px at every size; given a share of
  the row it was a thousand pixels of bar at 2560. The band's description is
  a `ClampedLabel` (`widgets/elided.py`): two lines at most, ending in "…",
  with the whole text in the tooltip, and always two lines tall, so the
  spectrum stays put. On a small window it wrapped to three. The station
  panel is at most 760 px wide, so its badges stay near the name.
- **The column.** It has one caption width for every row, set by its longest
  caption, and *Maximum recording time* was what cut *Output* to "System
  defa". It is *New file every* now. *Whichever talks first* is *First to
  talk*, the de-emphasis entries say µs, and a drop-down is at least 14
  characters (`panel.MIN_FIELD_CHARS`). *Additional broadcast options*
  follows the mode (`_refresh_broadcast_rows`): HD Radio, Stereo, Fade to
  mono and RDS on wide FM; pager messages, digital voice and *Slot to hear*
  on narrow FM; nothing elsewhere, and its heading goes. A setting is kept
  while its row is out of sight. `panel.set_row_visible` now takes a
  labelled row's caption with its field (`CAPTION_PROPERTY`); it used to
  leave "Slot to hear" over nothing. Learn's `where:` lines say all of it.
- **What the station says.** RadioText on screen is `RdsState.whole_text`:
  the last message that arrived whole, kept until the next one has. The
  panel and the bar no longer show one filling in. A name is believed after
  four whole frames saying the same thing with nothing else in the last eight
  (`NAME_REPEATS`, `NAME_WINDOW` in `decode/rds.py`). Before that, and on a
  station that scrolls, the name is the callsign, or nothing. KEXP's "The"
  was two identical frames under the old rule. The numbers are reasoned
  from that one station, not measured across many. The recorder's notes
  read `text` and `text_steady` as before; their station name follows the
  new rule.
- **Two faults found on the way.** At launch on AM, the *Window* drop-down
  said 2.40 MS/s over a radio running at 240 kS/s: the band defaults changed
  the window behind it. It is synced at start and once a second. And a
  column heading that had been first at Simple kept its first-heading size
  after a level change, so *Recently played*'s text sat on its own rule at
  Standard. Step 1's pictures show it too. `ControlPanel._mark_first` now
  makes a heading measure itself again.
- `tools/screenshots.py --freq MHz` tunes Listen first and waits `--settle`
  seconds for the station to name itself. `tests/conftest.py` gives every
  test offscreen Qt with the system's fonts, as the screenshot tool has.
  `tests/test_listen.py` covers the row, the star, the column, the
  description and the heading.

**What step 3 taught:**

- **A repolish keeps a `QLabel`'s measured size.** Unpolish and polish
  restyle it for a changed dynamic property, but a size the new rule changes
  (padding, margin) is not measured again until the label gets a
  `QEvent.StyleChange`. Setting the word wrap, the text, or sending a font
  or contents-rect change did not do it.
- **Offscreen Qt without its fonts measures boxes.** The new row fits 900 px
  under Segoe UI and measured 74 px too wide without `QT_QPA_FONTDIR`. A
  test that measures text needs the fonts; `tests/conftest.py` sets them.
- **A button can be measured for words it is not showing**, through
  `style().sizeFromContents(CT_PushButton, ...)`, which is how
  `QPushButton.sizeHint` does it (`button_width`). Fusion sets no 80 px
  floor here: the arrow alone measures 39.
- **The settings file decides what Listen's pictures show.** Taken on the
  AM band, there is no station panel at all. Use `--freq`.

**Check on hardware:**

1. Open Listen on an FM station with RDS, such as 90.3 or 94.9. Within a few
   seconds the panel should name it, by its callsign first if its name
   scrolls. The second line should only ever be a whole message, never one
   filling in, and the bar should say the same.
2. Press the star. It should fill, and the station should be among the
   favourites on Discover. Press it again and it should empty.
3. Make the window as small as it goes. The outer buttons should read
   *Previous* and *Next*, and the description two lines ending in "…", with
   the whole of it on hover.
4. At Expert, tune to 710 kHz. *Window* should read 240 kS/s and
   *Additional broadcast options* should be gone. Tune to 162.55: pager
   messages, digital voice and *Slot to hear* should appear, and stereo and
   RDS should not.
5. *Output* should read *System default* in full.

**Found on air the same evening, and fixed:** after AM 1150 kHz and a scan
of 2 m, a repeater's card (146.959581 MHz) opened Listen on a picture that
was very zoomed in and would not zoom out. The zoom was not the fault. The
window was 240 kHz, the AM band's, so the whole window was already on
screen. The card had been pressed before the sweep let go of the radio. Its
request for 2.4 MS/s was compared with the sweep's own 2.4 MS/s and did
nothing. The sweep's end then put back the window from before it, and the
frequency too. Reproduced against the engine with the test reader, it put
the radio back on 1150 kHz under a readout saying 146.96. *Next found*
cleared it, because it asks for the band's window again once the sweep has
gone. Monitor and the aircraft screen had the same hole for the window.

Now a window asked for while a sweep, a monitor session or the aircraft
screen holds the radio is what it hands back, as it already was for HD Radio
and a trunked session. A lock (`_loan_lock`) keeps that request and the hand-back
in order. A sweep returns to `center_hz` rather than the frequency it
started from. The listening screen's guard is `Engine.guard_window`, which
does nothing while the window is out, because re-asserting the borrowed rate
would read as asking for it. The window handed back is checked against the
frequency instead (`_hand_back_window`). Tests in `test_engine.py` and
`test_listen.py`; never run on air. Check: listen to an AM station, scan
2 m, and press a card *while the scan is still running*. The axis should
span 2.4 MHz around the card's frequency, and the wheel should zoom out to
it. Then the same from Monitor.

**The user's verdict on step 3 (2026-12-18): "the listen view looks
good"**, after using it on the radio. Of the fix above they said "I think
that fixed it, but I'll keep an eye out", so it is believed fixed and not
yet proven: watch for a picture that will not zoom out after a card. The
five-point check above has not been reported as run on its own.

**Four usability notes on the page (2026-12-19), built and tested by the
user the same day** ("Good stuff. It's all been tested"). After the
redesign was done the user asked for:

1. *"Make the record button more noticeable and red."* Both record buttons
   (*Record everything on this frequency*, and *Record raw IQ* at Expert)
   are `_RecordButton`: a new `record` role in the theme, soft red with a
   red outline and a record mark at rest, solid red reading *Stop
   recording* (with a solid stop mark) while it runs. The words follow the
   check state however it was set, including the view taking the button
   back up with its signals blocked (`checkStateSet`).
2. *"Mouse-hover text is often way too long, and goes across the entire
   screen."* Qt draws a plain tooltip on one line and wraps only one wider
   than the whole screen, so the column's explanations ran 1,000 to 1,400
   px. Every tooltip in `ui/` now goes through `theme.hover_text`, which
   breaks it into lines of 360 px (`TIP_WIDTH_PX`); `tests/test_tooltips.py`
   reads every source file and fails one that sets a tooltip any other way,
   short literals excepted. Not an application-wide event filter, which
   would be a Python call and a grab of the interpreter lock for every one
   of the window's ~3,000 events a second (measured). The Listen page's
   wordiest tooltips were also cut to a sentence; the full explanation is
   still the Learn article behind each control's name.
3. *"The button to bookmark stations should have the star and 'Bookmark
   Frequency' on it."* It reads *☆ Bookmark frequency*, and *★ Bookmarked*
   once saved. Sentence case, as every other button. It gives up
   "frequency", then its words, before *Previous found* / *Next found*
   give up theirs (`_FitButton`, the walk buttons' class made general,
   with a `floor`), so at the 900 px minimum it is the star alone, as
   before, and from about 1000 px it has all its words. It is measured on
   both wordings, so saving does not move the digits.
4. *"Saving a frequency should give the chance to name it while saving
   it."* The button opens a pop-up under itself (`widgets/bookmarkpopup.py`)
   with the name the star used to save already typed and selected, and the
   group from Standard. Nothing is saved until Save or Enter; Cancel,
   Escape or a click elsewhere leaves the list alone. On a saved frequency
   it opens as *Edit bookmark* with Remove, which is how a bookmark leaves
   from this page now: two clicks rather than one stray one. Pins and notes
   stay on the Bookmarks page, and the pop-up says so.

Driven offscreen and photographed at every level and common size, then
used by the user in the app, who found one more thing:

5. *"When bookmarking a station on FM, it should also bookmark if it is HD
   (HD1, HD2, etc.)."* A bookmark carries `hd_program` - None for one
   saved as the analog broadcast or from before, 0 for HD1, 1 for HD2 -
   and is found by `Bookmark.key`, the frequency and the programme. **HD2
   and HD3 are bookmarks of their own** beside the station, because they
   are separate stations on one carrier; **HD1 is one entry with the
   analog broadcast** (`Bookmark.program` is 0 for both), because it is
   the same programme, and saving HD1 over a station saved without HD
   teaches it HD rather than adding a second card. What is saved is
   `ListenView._hd_heard`: HD on, and the station having listed its
   programmes - so a station still being looked for, which may have no HD
   at all, saves as analog. The pop-up's line says *94.9 MHz HD2*, and an
   HD2's suggested name carries the number ("KUOW HD2"). Recalling one
   (`tune_to(..., hd_program=)`, from the Bookmarks page or a pin) asks
   the engine for the programme straight after the tune and before the
   switch, so the session starts on HD2 rather than starting on HD1 and
   restarting; then it turns the switch on, which stays on as the standing
   wish it always was. A bookmark with no programme leaves the switch
   alone. The cards and the editor say *94.9 MHz HD2* at every level, and
   the CSV has an `hd` column reading as a car radio does ("HD2", or a
   bare 2). Not editable on the Bookmarks page: which programme it is is
   what the entry is found by, as its frequency is.

   Driven offscreen only. Check: on 94.9 (or any station with an HD2),
   turn HD Radio on, wait for the subchannel list and pick HD2; press
   *Bookmark frequency* - the pop-up should say *94.9 MHz HD2* and suggest
   a name ending HD2. Save. Pick HD1: the button should read *Bookmark
   frequency* again, and saving it should make a second card. Turn HD
   Radio off, tune away, and click the HD2 card on the Bookmarks page: the
   switch should come on and HD2 play after the usual few seconds, without
   HD1 playing first.

### Step 4 - Aircraft (built 2026-12-18, approved and checked on hardware the same day)

**The user approved it and tried it on the radio the same day** ("Looks
good. I've tested it with real radio"), after the map's hover text was cut
down. They did not report the check item by item.

Taken ahead of Trunked at the user's suggestion; nothing depended on the
order. The plan was confirmed on 2026-12-18 with two choices. **The list
goes beside the map** on a wide window. **The cards get airline names and
town names**. While it was being planned, the user reported two faults with
the map from using it: land was hard to tell from water anywhere but along
the coast, and the map zoomed in and out on every refresh, which was
jarring. Both are fixed here.

- **The frame** (`planemap.AutoFrame`, `Frame`). The map used to be fitted
  to the aircraft afresh five times a second. Now the frame stays put until
  an aircraft comes within 6% of its edge (`EDGE_SHARE`). It then moves to
  take them all in, with a quarter of their spread to spare
  (`HEADROOM`). It draws in only after the aircraft have stayed within half
  of it for 30 s (`SHRINK_AFTER_S`), because aircraft at the edge of range
  come and go in seconds. Every move glides, over 0.6 s (`GLIDE_S`). On its
  own it shows at least 16 nm across (`MIN_FRAME_NM`), which takes in
  Seattle with Bellevue and Bainbridge. A frame is latitude and longitude,
  so it survives a resize. Pure logic against a clock it is handed, like
  `scan/monitor.py`.
- **The map can be taken over.** The wheel zooms about the pointer, between
  2 and 900 nm (`MIN_ZOOM_NM`, `MAX_ZOOM_NM`). A drag moves the land with
  the pointer. A press becomes a click again only if the pointer stays
  within 4 px, so a drag never picks an aircraft. Either way the map is the
  user's until they press *Show all aircraft*, which appears under the
  scale bar and glides back.
- **The land.** The water is darker and the land lighter, still quieter
  than the aircraft. The basemap has a fourth layer, `more_lakes`: Natural
  Earth's North American lakes supplement, with Lake Washington. It is a
  layer of its own because the same lake twice in one odd-even fill would
  cancel to land. `us.bsm` is 409 KB, up from 361 KB.
- **What the map says.** A height key sits top left, drawn under the
  aircraft. A latitude label no longer sits on the longitude row, and a
  town's name gives way to the key, the scale bar, the longitude row and
  every aircraft's label. A name the edge would cut is not drawn.
- **What the pointer says.** The map's tooltip was one paragraph for the
  whole map, shown wherever the pointer rested and so over every aircraft.
  The user found it far too long (2026-12-18, on seeing the pictures). Now
  an aircraft under the pointer is described in three short lines
  (`aircraftcard.map_tip`): the airline in bold with the callsign, height,
  speed and heading, and the nearest town. The page hands the map that
  describer (`PlaneMap.set_describer`), because the card's module already
  draws on the map's. Open map says only `MAP_HINT`, "Scroll to zoom, drag
  to move the map", and an empty map says nothing. Each tip goes once the
  pointer leaves the aircraft (`PlaneMap.tip_at`).
- **The page.** A title and one line. The paragraph is the empty state
  (`_intro`): what the aircraft send, that the station goes quiet while the
  page listens, where the aerial wants to be, and a link to Learn. It shows
  until something has been heard. The button is the page's `primary`, with
  the status beside it. From 1100 px wide (`SIDE_BY_SIDE_PX`) the list is a
  column beside the map, 380-480 px (`list_column_px`). Below that it is
  under the map as before. A refused start now says that another page has
  the radio.
- **The cards.** Titled by the airline, from `decode/airlines.py`: about a
  hundred ICAO designators, data and no Qt. The callsign sits beside the
  name at every level, because it is what the map writes. A registration
  or a military callsign keeps its own name. Where the aircraft is reads
  "3 miles north-east of Seattle" or "Over Kirkland", from the map's own
  towns (`Basemap.nearest_city`), with coordinates added from Standard. The
  icon is in the aircraft's map colour. Each line is a `PhraseLabel`, so it
  wraps between facts. *Lookup* is *Look up*, and "1 messages" is
  "1 message".
- `tools/screenshots.py --adsb SECONDS` listens before the pictures, so they
  show real aircraft. `tests/test_aircraft.py` covers the names, the towns,
  the wrapping, the frame through minutes of simulated flight, the wheel,
  the drag, the click, the glide and the page's layouts and states.

**What step 4 taught:**

- **`QFontMetrics.horizontalAdvance` rounds to the nearest pixel, and
  `elidedText` measures the fraction.** "United Airlines 360" is 129.4 px.
  `ElidedLabel` asked for 129 and cut it to "United Airlines 3…" with room
  beside it. Every width is now measured with `QFontMetricsF` and rounded
  up, which fixes Discover's cards too.
- **Word wrap breaks after a separator.** "4,425 ft, descending · 186 kt ·"
  left a dot hanging at the end of the line. `PhraseLabel` packs whole facts.
- **The Census's 1:500k shoreline is no sharper than Natural Earth's here**:
  524 points in a box round Seattle against 995. The lakes supplement was
  what was missing.
- **A Census place's point is its middle, not its downtown.** An aircraft
  over downtown Bellevue is "2 miles west of Bellevue".

**Check on hardware:**

1. Open Aircraft. Before Listen, the explanation should fill the page, and
   its link should open Learn's ADS-B article.
2. Press *Listen for aircraft*. On a wide window the list should be beside
   the map, the land plainly lighter than the water, and Lake Washington
   water.
3. Watch for two minutes. The map should not move while the aircraft stay
   inside it. When one nears an edge it should glide out to take it in, and
   draw back in about 30 s after the far one has gone.
4. Scroll on the map: it should zoom about the pointer, and *Show all
   aircraft* should appear. Drag: the land should follow the pointer and
   nothing be picked. Press *Show all aircraft*: it should glide back and
   go on following.
5. Rest the pointer on an aircraft: a short tip should name its airline,
   height, speed and nearest town, and go once the pointer moves off it.
   On open map it should say only how to zoom and move the map. Click the
   aircraft: its card should light and scroll into view.
6. A card should read the airline's name with its callsign beside it, and
   say where it is against a town. Coordinates should join at Standard.
7. Make the window narrow: the list should drop under the map.

### Step 5 - Trunked (built 2026-12-19)

The user asked for this page to be reviewed critically and made easy to
use, every feature kept: "although it is the newest page, it is currently
fairly clunky to use". A critical review was put to them first, with the
pictures of the page as it was, live on 854.4875 with calls playing. It
found:

- The page's calls got the least of it. The title, a paragraph and three
  boxes took 330 of 630 px at 1366 x 768; at 900 x 600 one card and one row
  of Heard showed, and the Recording box was cut off.
- The status line said "Lost the control channel... Trying the standby
  channels" while a call played. With the radio away on a call nothing is
  read, so two seconds in the receiver stops calling itself locked. Nothing
  had been lost: the hunt waits for the call too.
- Stop, Play calls and Record calls were all accent buttons, meaning "press
  this", "this is on" and "this is on" at once.
- Cards ran the full width: at 2560 their buttons were 2,200 px from the
  name. Each carried three buttons, and the same long "Waiting..." sentence.
- Heard scrolled sideways at Standard even at 1920, and could name a
  talkgroup but not hold or skip one, though it is the one list of
  talkgroups that are not talking.
- The third column, 40% of the width, was a long scroll of things read
  once; the decoder's upkeep (update, remove) sat beside the call controls.
- Play calls was forgotten every sitting, so a returning user pressed it
  every time. Nothing remembered which systems had been read.
- The empty page was two paragraphs over empty furniture, and Simple's
  placeholder sent people to a Discover chip Simple does not have. The muted
  advice said "untick Mute on the Listen screen", which is no longer there.
  The now-playing bar said "Following a trunked system" while a named
  talkgroup played.

**The plan was confirmed on 2026-12-19 with three choices:** the side panel
as tabs (Heard, System, Messages); Play calls remembered where the decoder
is installed and the user left it on ("if the user has it installed already
and left it on, keep it on"); and the systems read before offered back
("Sure, let's try it").

- **The top** is a title, one line (`SUBTITLE`), and the system bar: the
  frequency with its question mark, *Recent*, Listen as the page's one
  `primary`, Back after Go there, and the system's name, elided. The status
  is a line of its own under it. A page shorter than 560 px
  (`SHORT_PAGE_PX`), which is a 900 x 600 window, drops the subtitle; there
  it was a row of Heard.
- **The calls bar** (a `panel`) is everything about what plays, in one
  wrapping row: *Set up voice...* or *Play calls*, *Record calls* and its
  menu, a question mark, and the hold at the right; then one line saying
  what the voice is doing; then, only while there is something to undo,
  *Stop skipping* and the recorder's line. Play calls and Record calls are
  checkable buttons in the default style, lit when on, Play calls' speaker
  crossed out when off. The format, when to stop and the folder are a menu
  (`_build_record_options`), each list headed with its choice ("Save as:
  Compressed (.mp3)"). Hold and Record calls wait for the first session:
  before it there is nothing to hold or record.
- **The body** is the explanation until the first Listen of the sitting
  (`intro_paragraphs`, by level: what trunking is, where a control channel
  is found - the Trunked Radio chip only from Standard, where it is - and
  that the station goes quiet), with *Read again* buttons for remembered
  systems and a Learn link. It scrolls on a short window. After the first
  Listen it is the calls beside a tab panel, from 1100 px
  (`SIDE_BY_SIDE_PX`), and over it below that. Stopped, the lists stay.
- **The side panel** is 36% of the page, held between 520 and 720 px
  (`side_panel_px`). It follows the window's width until its handle is
  dragged. *Heard* is at every level, *System* from Standard (the sites with
  Go there, the standby channels, the patches, the channel plans at Expert,
  and the voice decoder's version, Check for update and Remove), *Messages*
  at Expert. The Names menu (Import, Export) is in the tab bar's corner,
  shown only beside Heard, and how many names are kept is a line under the
  list.
- **Heard** no longer scrolls sideways. Its headings are shorter (*When*,
  *Radio*; a tooltip each says what they mean in full), the name column
  takes what the numbers leave, an unnamed talkgroup is its number under
  the column headed Talkgroup, and "Clear and encrypted" is "Both". Its
  right-click menu holds and skips as well as naming, a held row is in the
  accent and a skipped one dimmed.
- **The cards** are a `CardGrid`, at least 460 px (`CALL_CARD_MIN_PX`) and
  never narrower than the widest card can be drawn (`_fit_cards`, rounded
  up to 40 px so a ticking duration does not flip the columns). The title
  elides; the facts under it are a `PhraseLabel` (`call_facts`). Naming is a
  pencil beside the title, so a card has two buttons, Hold and Skip.
  "Waiting: the radio plays one call at a time."
- **What it says.** While a call plays the status line reads *Away on a
  call. Calls that start meanwhile are listed when it ends.* (`AWAY`) and the
  calls bar says which talkgroup. The moment after, before the frame sync is
  found again, reads *Back from the call. Finding the control channel on
  ... again...*: `ControlHunt.regaining`, published as
  `TrunkUpdate.regaining`, so the page never calls that a loss. The
  now-playing bar names the talkgroup playing
  (`shell.describe(trunk_call=)`, from `TrunkView.playing_name`). The muted
  advice points at the bar's speaker.
- **Remembered.** `trunk_play_calls` is kept whenever the user changes Play
  calls, and taken up at the next sitting only if the decoder is installed.
  It is handed to the engine at Listen, not at launch, because that is what
  lifts the launch silence. The engine giving up on the decoder unticks the
  button without remembering that as the user's choice. `trunk_recent`
  keeps eight control channels, newest first, once each has said which
  system it is (`recent_entry`): by frequency, maker, system and site,
  read forgivingly (`recent_from_setting`).
- `tools/screenshots.py --trunk MHZ [--trunk-seconds N] [--play-calls]`
  reads a system before the pictures. `tests/test_trunked.py` builds the
  page against a stub engine and a stub installer.

**What step 5 taught:**

- **A side panel's width has to follow the window, not just its
  orientation.** Sized only when it turned from under to beside, it kept
  the 1280 width all the way to 2560.
- **A card grid's minimum is a guess until the cards are measured.** 460 px
  was right for a Standard card, and Expert's channel and priority ran the
  second card under the side panel with Hold and Skip out of sight. The
  test that catches it checks every card's right edge against the
  viewport's.
- **`FlowLayout` keeps its last shown item at the right**, so hiding the
  hold left the question mark at the far edge. The hold sits in a slot that
  is always shown.
- **A widget behind the explanation is not visible**, so a test of what a
  stopped page offers asks `isHidden`, not `isVisible`.

**Check on hardware:**

1. Open Trunked with the decoder installed. Before Listen the explanation
   should fill the page, with Play calls above it and no Hold.
2. Type 854.4875 and press Listen. The system should be named beside the
   box within a few seconds, and *Talking now* fill with cards side by side
   on a wide window.
3. Press Play calls. While a call plays the status line should say *Away on
   a call*, never *Lost*, and the bar at the bottom should name the
   talkgroup. Between calls it may say *Back from the call* for a moment.
4. Right-click a talkgroup in Heard and hold it. Its row should turn the
   accent colour, its number appear lit beside *Hold a talkgroup*, and only
   its calls play. *Stop holding* should put every talkgroup back.
5. At Standard open the System tab: the neighbours with Go there, the
   standby channels, and the voice decoder's version with *Check for
   update*. At Expert, Messages should scroll.
6. Press the arrow beside Record calls: the format and the time limit
   should each say what is chosen.
7. Close BetterSDR and open it again. Play calls should still be on, and
   the speakers should stay silent until Listen. The explanation should
   offer the Motorola system under *Read again*, and *Recent* list it.
8. Make the window narrow: the tabs should drop under the calls, and Heard
   should still not scroll sideways.

### Step 6 - Recordings (built 2026-12-19)

The user asked: "The functionality is good, but the overall experience
could certainly use some refinement. One thing which really needs to be
added is simple playback controls available to all recordings, regardless
of which band they came from." A critical review was put to them first,
with the page as it was on their own folder of recordings. It found:

- **The only player was in the Songs tab**, four buttons under the song
  list. A recording the page sent to Remove silence - marine, airband,
  public safety - could not be heard on the page at all.
- **Eight of them could not be played.** Four airband sessions on
  133.650 MHz had notes that stopped at their first line, so their length
  read 0 and they were listed as "This recording is empty" over one to
  three minutes of audio each. Four August recordings from the first
  recorder had no notes, and were greyed with no frequency and no date,
  though the file name carries both.
- **The list was a nine-column table** a row and a half tall at 1366 x 768
  and one row at 900 x 600, under a song editor drawn with nothing
  selected, crushed at 900 x 600.
- **What the page made could not be found from it**: the saved songs and
  the re-cuts were only in Explorer, and nothing could be deleted.
- The page opened on a paragraph.

**The plan was confirmed on 2026-12-19 with three choices:** the list
beside the recording as cards, over it on a narrow window, with a Sort
drop-down as Discover has; the player on the page, with its own volume,
the now-playing bar staying the radio's, muted; and both extras - the
saved songs and re-cuts listed so they can be played, and Delete to the
Recycle Bin.

- **What is listed** (`audio/catalog.py`, no Qt). An `Item` is a
  recording, a saved song or a re-cut: its files, their lengths, its
  frequency, when, who, the `extract.Row` behind a recording, and whether
  it can be played (`unplayable` says why not), worked on and deleted.
  A recording's length comes from its notes where they can say and is
  measured from the audio where they cannot (`cut.seconds_of`, remembered
  by size and time: 10 ms for a 5 MB song, 95 ms for a 48-minute MP3, so
  the user's folder reads in 214 ms cold and 95 ms warm). Notes with no
  verdict and no squelch edge are `extract.NO_READINGS` - played, not cut,
  and counted as nothing rather than as all dead air. A file with no notes
  is named by its name (`extract.name_facts`): the first recorder wrote
  UTC and hertz into it, the unattended one local time with no year, which
  is the file's own year, or the one before where that would put the
  recording after the file. A saved song is named by its ID3 tags, then
  the song library's index, then "Artist - Title" in its name with a
  copy's " (2)" taken off, and its station's frequency is read from the
  comment the extractor wrote.
- **The list** is a `QListWidget` painted by `recordingcard.CardDelegate`
  - a list widget for its multi-select, keyboard and scrolling, painted
  because sixty card widgets were not wanted. Chips over it choose
  Recordings, Saved songs or Re-cuts, each with its count; Sort offers
  Newest, Oldest, Longest, By frequency and By name, on the measurement and
  never the words. A card is an icon by band, its title (the song, the
  station's name, else the frequency), its length, and one line of facts:
  frequency, band, when, and what is in it - songs, or transmissions with
  the quiet share from Standard, or why it cannot be cut. A broadcast that
  named no song counts no transmissions, on the card or the status line.
  Space plays and pauses, Delete deletes, a double-click plays from the
  start. What was picked is kept per chip, by key, across a Refresh.
- **The player** (`widgets/player.py`) is the foot of the page, under the
  tabs - it was built above them and moved at the user's word (below): the
  strip moved out of the Songs tab (`Strip`, coloured by the readings, the
  songs along its foot, clicked or dragged to seek, and zoomed), back 10 s,
  a round play, forward 30 s, the clock, the zoom, a mute and a volume. A
  session the cap split into several files is one `Track` and plays
  straight through. It says the radio is muted, or why the card picked
  cannot play. Arriving picks the newest card, so there is always
  something to play.
- **Over it** are the two tabs where the recording can be worked on, or a
  note where it cannot: a saved song, a re-cut, a recording with no
  readings or no notes, a raw IQ capture. The heading above them carries
  the title, the facts, the file name from Standard, *Show in folder* and
  *Delete*.
- **The Songs tab** lost its transport and strip to the player. Its editor
  is shown only once a song is picked, and picking one puts the player at
  its start. Its two play buttons are *Play from its start* and *Play its
  end*. Its columns stop at 240 px and the table never scrolls sideways;
  the artist and title boxes stop at 820 px.
- **Delete** asks once, naming what and when, and moves the audio and its
  notes to the Recycle Bin (`QFile.moveToTrash`, which tests replace). It
  lets go of the player's file first, because Windows will not move a file
  that is open, leaves alone a recording still being written, and drops
  deleted songs from the library's index (`SongLibrary.forget_missing`).
- **The shape.** From 1100 px the list is beside, 32% of the page held
  between 360 and 470 px, following the window until its handle is
  dragged; below that it is over the recording at 42 to 58, both halves
  giving way to a shorter window. The detail scrolls. The subtitle goes
  below 560 px, the status line is at the page's foot, and an empty folder
  is the explanation with a Learn link (`intro_paragraphs`, by level).
- The Listen page's button is *Play or edit recordings...*. The Learn
  articles *recordings* and *song-review* are rewritten for the page.
  `tests/test_recordings.py` covers the catalog, the card words, the
  order, the track, and the page built offscreen on a folder written by
  the test.

**What step 6 taught:**

- **A length read from the notes is only as good as the notes.** Four
  recordings with three minutes of audio each read as empty because the
  notes stopped early. Measure the audio where the notes cannot say.
- **A pane that cannot scroll sets the page's minimum.** The player, the
  songs and the editor asked for 779 px, more than a 900 x 600 window
  gives the page, so the detail scrolls.
- **Stretch factors of 0 and 1 give one pane all the loss.** At 900 x 600
  the stacked list kept its share and the player went out of sight. Both
  stretch now.
- **`QListWidget` has no selection flags of its own**; they are
  `QItemSelectionModel`'s.
- **Python 3.14 warns on a day and month parsed without a year**, because
  29 February only parses in a leap year. The year goes in before the
  parse.

**Check on hardware** - files only, the radio is only muted:

1. Press *Recordings* on the rail. The newest recording should be picked,
   ready to play, and the bar's speaker muted.
2. Press play. The head should move along the strip; back 10 and forward
   30 should jump, a click on the strip go there, and the page's volume
   change it without touching the radio's.
3. Pick a 133.65 MHz airband recording. It should play its full length
   (3:19 for the longest) and say it cannot be cut. Pick an August
   recording with no notes: 98.1 MHz, the date, and it plays.
4. Pick the 47-minute KEXP recording. The Songs tab should list fourteen,
   six ticked. Click one: the player goes to its start and its boxes open.
   *Play its end* should play its last seconds.
5. Press *Saved songs*: fourteen, by artist and title, each playing.
6. Pick a public-safety recording and press Space in the list: it should
   play. The tab should be Remove silence.
7. Delete a recording you do not want. It should ask once, vanish from the
   list, and be in the Recycle Bin with its `.rrlog`. Restore both and
   press Refresh: it should come back.
8. *Show in folder* should open Explorer with the file picked.
9. Go back to Listen: the playback stops and the radio's sound returns.
10. Make the window small: the list should go above the recording, and the
    recording scroll - all but the player, which stays at the foot.
11. On KEXP, pick a song and press the zoom-in magnifier a few times. The
    strip should close in on the yellow line with the song's start in the
    middle, the ruler counting down to single seconds, and *Showing ...*
    saying how much is in view. Click just before the music starts, play,
    and *Set from where I am listening*. Then play on: when the line runs
    off the right-hand end, the strip should turn the page after it.
12. Zoomed in, drag the bar under the strip away from the line while it
    plays: the strip should stay where it was put. *Showing* puts it all
    back. The wheel over the strip should zoom about the pointer, and
    Shift with the wheel move along.

**The user's first word on it, the same day:** "Looking much better", and
two asks - "some sort of zoom in/out feature on the currently playing track
to more precisely catch the start/end of songs", and the player box "on the
bottom of the page, right below the 'save ticked songs' button". Both were
done that day:

- **The strip zooms** (`player.fit_view`, `zoom_view`, `follow_view`, pure).
  Magnifiers beside the clock halve and double what is shown, centred on
  the head, down to ten seconds across; the label beside them says how much
  is in view and puts it all back when pressed; + and - in the list do the
  same. The wheel zooms about the pointer, as over the spectrum - safe
  here, since the player is inside nothing that scrolls - and Shift with
  it, or a sideways swipe, moves along, as does a scrollbar under the strip
  whose room is kept while it is hidden, so zooming in moves nothing. A
  ruler along the top marks round times at least 72 px apart, and the time
  under the pointer, to a tenth below two minutes across. The readings are
  smoothed in proportion to what is shown, so zooming in brings out the
  seconds a whole view summarises. Playing pages the view when the head
  runs off its end, unless the view had been moved off the head; a skip, a
  seek or a song picked brings it back, and a head out of sight is an
  arrow at the edge it is off.
- **The player is the foot of the page**, under *Save ticked songs*, outside
  the scrolled part: at 900 x 600 the tabs scroll and the player stays.
  Where there are no tabs - a saved song, a re-cut - it is still at the
  foot, so it never moves from one card to the next.

### Step 7 - Learn (built 2026-12-19)

The user asked for Learn next without a word on step 6's zoom and player,
as they had gone on from Trunked. A critical look first, with the page
photographed at the common sizes and three articles opened:

- **The home page was one column of 89 full-width cards.** Six showed at
  1366 x 768; at 2560 each was 2,400 px wide around one short line. The
  eight headings were reached only by scrolling past the ones before.
- **Articles printed their markup.** Eleven - talkgroups, recording,
  recordings, song-review and the trunked ones - showed `**Naming a
  talkgroup.**` and `*Hold a talkgroup*` with the stars.
- **A link read as its article's title**, a heading set into a sentence:
  "the The spectrum", "has a Channels", "A Trunked radio systems system".
  About eighty links to twenty-eight articles, in most of the file.
- **See-also chips were cut at both ends** ("unked radio systen") when six
  shared one row of the 720 px column.
- **"Also called" was the search's list.** Talkgroups showed sixteen
  names, ending "import names, radioreference".
- **The article sat at the left** of the page, three quarters of a large
  screen empty beside it. Back did not say where it went, an article did
  not say what heading it was under, and nothing led on to the next one.
- **With no radio, Learn was disabled with the rest of the rail**
  (Amendment 16's open item), though it needs no hardware.

**The plan was confirmed on 2026-12-19 with three choices:** cards in
columns under chips for the headings, with the heading's other articles
beside a wide article; a *Go to* button to the page an article's control is
on, rather than one that finds the control on it or none; and Learn usable
on the no-radio screen.

- **The home page** has the shape of the others: "Learn" as its title, a
  one-line subtitle that goes below 560 px, and the search box beside the
  title. Under them a chip per heading with its count, *All topics* first,
  wrapping on a narrow window. A chip shows that heading; a search reads
  every heading, its cards each naming theirs, and pressing a chip leaves
  the search. Enter opens the best answer and Escape empties the box,
  whose clear button is the app's own (Qt's sat low and over the rounded
  border). Pressing Learn on the rail clears the search and keeps the
  heading. The cards are `Entry` in a `CardGrid` of at least 340 px - two
  columns at 900 x 600, three on a laptop, four from 1536 - opened by a
  click, Enter or Space, and each row as tall as its tallest card
  (`CardGrid(fill_rows=True)`; Discover keeps its cards top-aligned,
  because one opens its explanation).
- **An article** is a reading column of 720 px centred on the page, with
  Back over its left edge. Above the title, its heading; under the summary
  and body, *Where to find it* with **Go to Listen** (or the page it names),
  *See also* as chips in a `FlowLayout`, and **Previous** and **Next** in
  reading order, which runs on from one heading to the next
  (`learn.neighbours`). Beside it, from 1050 px of page, the other articles
  under its heading with this one lit. Back reads **Back to Listen** -
  the page the control was on - or *All topics*; Alt+Left and a mouse's
  back button press it.
- **Go to** comes from a new `page:` in the content file, on 65 articles:
  50 on Listen, 6 on Discover, 6 on Trunked, Aircraft's ADS-B and
  Recordings' two. Read off each `where`, because eleven of those articles
  have no control carrying their topic to find the page by - badges,
  Monitor's cards, the pager switch, the star. *Volume* has none, being on
  every page. The window says which pages there are (`set_pages`), so with
  no radio no article offers one, and an article opened from a control
  offers no Go to where Back already goes.
- **The content's rules** (`ui/learn/__init__.py`): `**bold**` and
  `*italic*` are drawn; a bare `[[slug]]` reads as `link_words` - the title
  without its leading article, lowered unless its first word is an acronym
  ("RF gain"), capitalised to start a sentence - and the eleven links where
  that still read wrongly carry their own words (`[[channel|channel]]`,
  `[[trunked|trunked]] system`). `plain` is the same for labels that are not
  rich text. A new `keywords:` beside `also:` is searched alike and never
  shown, so fifteen articles' "Also called" is back to a few names.
  `check()` refuses an unknown page, a page with no `where`, and a word in
  both lists.
- **With no radio** the problem stands in Discover's place in the page
  stack, and the rail keeps Discover - which comes back to it - and Learn.
  Under the problem a link reads *While you sort this out, Learn explains
  the radio*. Its card was cut - the title's second line half gone and the
  third step lost - and is now measured at the width inside its border.
- `tools/screenshots.py` takes `--topic` (articles after the home page, a
  picture each, opened as from Listen) and `--search`.
  `tests/test_learn_view.py` builds the page and the no-radio window.

**What step 7 taught:**

- **A link's words are the sentence's, not the heading's.** Every link in
  the file had been written as if the slug were the word, and rendered as
  the title. A test now renders every paragraph and fails on a star or a
  bracket left in what is shown.
- **A label in a framed card wraps at the width inside the frame.** A
  layout's `heightForWidth` asked at the card's outside width measures the
  words 2 px wider than they wrap at.
- **A page measured while hidden is measured wrong.** The side list was
  judged against the article page before it had been laid out, and never
  appeared when an article was opened from the home page; it is judged
  against the Learn page's own width.

**Check on hardware** - no radio needed for most of it:

1. Press *Learn*. Chips across the top with counts; the cards in columns,
   each row even. *Decoding* should show its eight alone.
2. Type *hiss*: twelve cards, each naming its heading. Enter opens
   *Squelch*. Back on Learn, Escape empties the box.
3. On Listen, click the caption *Squelch*. The article should say
   *Back to Listen* and offer no Go to. Follow *Narrow FM* under See also
   and press Back: Listen again.
4. Open *Talkgroups* from the cards: **Naming a talkgroup.** in bold, no
   stars, "a channel" and "A trunked system" in the first paragraph, six
   see-also chips whole on two rows, *Go to Trunked* under Where to find
   it, and Next *Sites and neighbouring sites* at the foot.
5. On a wide window the other *Finding things* articles stand beside it;
   narrow the window and they go.
6. Unplug the dongle and start BetterSDR. The problem card should read
   whole, with the link under it to Learn; Learn and Discover on the rail
   work, the others are greyed, and no article offers Go to.

### Still to do

**Step 7, Learn, is built** and waits for the user's word, which they give
from the app itself. Step 6's zoom and player at the foot of the page, and
step 5, Trunked, had none before the user went on. That is the last of the
six pages.

## Amendment 28 — Bookmarks: a page on the rail, pins on Discover, and Monitor for saved channels (2026-12-19)

*Why, what is decided, what is built, and what to check.*

### Why

With the six pages redesigned, the saved list was the one thing still in a
pop-up: *My list* on Discover, a menu of *Save these to my list* and *Open
my list...*, and *Open my list...* again in Listen's column, both opening a
grey table with four buttons under it. The user asked for it as a page,
with a star on the rail, and for a *pin to start* that puts a saved
frequency on the Discover screen the app opens on, under the *Find out
what's on the air around you* box - and invited anything else that belonged
there.

One fault came out of reading the code first. **The favourite star had
been promising something the app stopped doing in August.** Its tooltip on
Listen said favourites "appear on the Discover screen without scanning",
and step 3's check above repeats it; the strip that did that was removed on
2026-08-29 (Phase 4's notes), and nothing replaced it. Pinning is that
promise kept.

### What is decided

The plan was put to the user on 2026-12-19, and they chose:

1. **The star means saved, and pins replace favourites.** The star beside
   Listen's readout saves a frequency to Bookmarks or takes it out, as the
   rail's star says; *pin to Discover* is the one mark a saved frequency
   can carry. Two ideas, not three. `Bookmark.favourite` is
   `Bookmark.pinned` now, and a `bookmarks.json` or a CSV written before
   reads its favourites as pins (`bookmarks.OLD_PIN_COLUMN`): the user's
   two favourites are their first two pins.
2. **Everything at every level.** Saving was Standard and up; the star,
   the page and the pins are at Simple too, because saving a station you
   like is the most beginner thing there is. Simple hides how a frequency
   is heard (mode, bandwidth), the groups, and Import and Export.
3. **Two extras**: an **edit panel** in place of the rename pop-up, and
   **Monitor my bookmarks** - the saved channels handed to the monitor as
   its list, the memory bank every scanner has. Recently played on the
   page, and group chips with a search, were offered and left for later.

And, unasked, decided in the build: pins show **only while Discover's
explanation does** - before the first scan or Monitor - as the request
described; once there is a list, the list takes the room, the same
argument that took the August strip away. And the watch **runs on
Discover**, with its Hold, Skip and voice chip, rather than on a second
copy of that machinery on the Bookmarks page.

### What is built (2026-12-19)

- **`ui/bookmarks_view.py`, the seventh page**, third on the rail after
  Listen, wearing the star. A title with a Learn link, *Monitor*, and from
  Standard *Import...* and *Export...*; the subtitle; then the cards
  (`widgets/bookmarkcard.py`) in a `CardGrid` of at least 460 px, under a
  heading per group from Standard (`GENERAL · 5`), one list by frequency at
  Simple. A card is clicked anywhere to listen, the way it was saved; its
  pin pins it, its pencil opens the editor. Nothing saved is an explanation
  of how to save, worded for the level. One status line at the foot.
- **The editor** (`BookmarkEditor`): the name, the group (an editable
  drop-down, from Standard), mode and bandwidth (from Standard), notes,
  *Pin to Discover*, Listen and Delete. Saved field by field as each is
  left - notes 600 ms after the last key, and on leaving the page - so
  there is no Save to forget. Delete asks once. Beside the cards from
  1100 px, 380 px wide; under that it takes their place, at most 640 px,
  until its cross. The frequency is not a field: it is what a bookmark is
  found by (`BookmarkStore.update` refuses it).
- **Pinned on Discover**: a *PINNED* heading with *Edit in Bookmarks*, and
  the pinned cards two across under the explanation, as wide as it, saying
  where and what band and nothing about modes. Drawn again on every
  arrival at the page, since the pins are made elsewhere.
- **Monitor my bookmarks.** At Simple a button; from Standard a menu of
  *All saved channels (n)* and each group, a group with nothing to watch
  greyed. Broadcast stations - AM, FM and Weather Radio, the bands
  `Band.continuous` marks - are left out, because Monitor would stop on one
  and never leave, and the button's tooltip says which before it is pressed
  and the status line while it runs. `ui/watch.py` decides that and plans
  the sweep, with no Qt, so the page offering a watch and the page running
  it cannot disagree. The window shows Discover and hands it the entries
  (`DiscoverView.watch_bookmarks`), which ends a sweep or monitor of its
  own and waits up to 3 s for the engine to let go of the radio.
- **The monitor held to channels** (`scan/monitor.py`): `Watched` is a
  saved channel, its mode and bandwidth; `on_channels` keeps what a pass
  found on one of them, moved onto it and given its saved mode and width,
  so it is auditioned and played the way its card would play it, and one
  sighting per channel per pass. `watch_ranges` plans one look per cluster
  of channels that fits a tile of the window it will get, and never mixes
  windows. `Engine.start_monitor(channels=...)` is the only engine change.
  The status reads *2 of 7 heard*; stopped, it says Monitor on the
  Bookmarks page starts it again, since Discover's own Monitor watches a
  band.
- **Listen**: the star saves and removes at every level; the *Saved
  frequencies* section left the column, its *Save this frequency* now the
  star and *Open my list...* the rail. **Discover**: *My list* is a
  *Save these to Bookmarks* button, Standard as before. `freq_manager.py`
  is gone; everything it did is on the page.
- **Learn**: *Saved frequencies* is *Bookmarks* (`page: Bookmarks`),
  *Favourites* is *Pinned to Discover* (`pinned`, still found by
  "favourites"), and Monitor's article says it can watch bookmarks.
- `CardGrid` puts a zero-height stand-in in each empty column, because a
  column with nothing in it took its share of the width without the
  spacing, and a card alone in its group came out 6 px wider than one in a
  full row. `tools/screenshots.py --edit` photographs the page with the
  editor open. `tests/test_bookmarks.py` covers the page, the cards, the
  watch and the rail; `test_monitor.py` the channel list.

**Seen in the pictures and fixed before showing:** three pinned cards
across Discover's 960 px cut "155.6853 MHz" to "155.6853 M..." (two now);
the cards on the page gave their words 140 px of 465, because the ▶ kept
room for "▶ Listen" beside the pin and pencil (it stays a glyph there now),
and named the band's own mode beside the band ("Public Safety · Two-way
radio" - the mode is named only where it differs).

**Seen and left:** at 900 x 600 and 1280 x 720 the pins are below the fold
under Discover's explanation, a scroll away; from 1366 x 768 they are in
view. Moving them above the explanation would put them where the user did
not ask.

**Run on air, headless and silent (2026-12-19)**, on a copy of the user's
eight bookmarks: KEXP left out; the other seven watched in five looks,
about 0.7 passes a second. Both pager channels were found and read as
data, an airband transmission on 133.65 MHz was held, and stopping gave the
radio back on 94.9. The page and the pins have been driven offscreen only.

### Check on hardware

1. Open the app. Your two old favourites should be on Discover under the
   explanation, as *PINNED*. Click one: Listen, on that channel.
2. On Listen, tune to 94.9 and press *Bookmark frequency* (the star
   until 2026-12-19; see step 3 of Amendment 27), and Save in the pop-up.
   It reads *Bookmarked*, at Simple too. Press *Bookmarks* on the rail: it
   is there, in *FM Radio* at Standard.
3. Press its pin; go to Discover; it is pinned there. Press the pencil on
   another card, rename it, type a note, and go to Discover and back: both
   kept. Narrow the window under 1100 px: the editor takes the cards'
   place, and its cross brings them back.
4. Press *Monitor* (from Standard, *All saved channels*). Discover should
   open, the status line saying *Watching your 7 saved channels* and that
   KEXP is left out. Leave it ten minutes: the cards should carry your
   names, and when a saved channel talks it should play, with Hold and
   Skip working as they do on a band.
5. Export, delete a bookmark, Import the file: it comes back, pins and all.

### Left for later

Recently played on the page, and group chips with a search - offered,
not chosen this pass. Watching a trunked talkgroup from a bookmark is not
here; a control channel saved and watched is recognised by the sweep and
never auditioned, as on a band.
