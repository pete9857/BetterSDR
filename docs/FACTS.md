# Measured facts

Everything in this file was measured on this machine, off air or against
synthetic signals, while building the feature it describes. **Do not
re-derive any of it**; several of these contradict what the documentation
and the forums say.

`CLAUDE.md` carries a one-line digest of each of these sections. This file
is the reasoning behind them, and it is the one to read before working on
the subsystem in question. Fuller narrative still lives in the numbered
Amendments of `docs/PLAN.md`.

---

## Hardware and driver facts

These were established by inspecting the actual DLL and the live device. **Do not re-derive them; several contradict what the documentation and forums say.**

- **`rtlsdr_set_dithering` is NOT exported** by the RTL-SDR Blog Windows release V1.4.0, despite existing in the fork's source. It cannot be used to detect the Blog fork. Use **`rtlsdr_check_dongle_model`** instead — that is the marker `native.py` relies on.
- **The bundled DLL set is only three files.** `rtlsdr.dll`, `pthreadVC2.dll`, `msvcr100.dll`. There is no `libusb-1.0.dll` — libusb is statically linked into this build.
- **Load the DLL by absolute path.** The single most common V4 failure is picking up the stock Osmocom `rtlsdr.dll` from somewhere else on the system: it mis-detects the R828D tuner and produces garbage that looks like a hardware fault. `native.load()` preloads the two dependencies by absolute path first, so the loader never searches. This is also why we do **not** use `pyrtlsdr` — it resolves the DLL through the system search path.
- **The dongle is a composite USB device**: a `usbccgp` parent plus `&MI_00` and `&MI_01` interfaces. The SDR driver must bind to **interface 0**. Interface 1 will not work and is a classic user error worth guarding against explicitly.
- **V4 identification is the tuner type**: `R828D` (enum 6) means V4. `R820T` (enum 5) means V3 or a clone.
- **HF needs no special handling.** The V4 has a built-in SA612 upconverter, not a direct-sampling hack. Tune anywhere in 500 kHz–28.8 MHz and the Blog driver handles the offset transparently — no mode switch, no Nyquist folding, full gain control. `Device.uses_upconverter` is informational only.
- **`rtlsdr_read_sync` requires a multiple of 512 bytes.** 16384 is the practical block size; smaller costs throughput.
- **`rtlsdr_set_freq_correction` returns -2 when set to the value already in effect.** `Device.freq_correction_ppm` guards against this — it is not an error.
- Usable range is 500 kHz – 1.766 GHz. 8-bit ADC. **2.4 MS/s** is the highest rate the RTL2832U sustains without dropping samples.

## DSP facts

Measured on this machine, not estimated. Same rule as the hardware section: don't
re-derive them.

- **Demodulating on the reader thread costs ~11% of the sample stream.** Read-only
  sustains 99.5% of real time; interleaving WFM demodulation into the same loop
  drops it to 89%, because while DSP runs no USB transfer is in flight and the
  dongle's data is simply lost. This is *the* reason `core/reader.py` exists, and it
  is invisible in any test that does not compare captured seconds to wall seconds.
  The symptom is a steady trickle of audio underruns, not distortion.
- **USB read size drives capture percentage.** Measured over 10 s each: 16 KB →
  99.49%, 64 KB → 99.72%, 256 KB → 100%. Every call has a fixed cost with no
  transfer in flight. `Reader` therefore defaults to **128 KB**, not the 16 KB that
  `rtlsdr_read_sync` nominally prefers. Anything under 100% silently drains the
  audio buffer while reporting zero ring overruns — a 4-minute soak at 99.8% gave
  305 audio underruns with no other symptom.
- **The GIL switch interval decides whether the analog path works at all.**
  `rtlsdr_read_sync` releases the GIL inside the C call, so the read is free — but
  the instant it returns, the reader thread needs the GIL back to store the block
  and start the next read, and until it gets it no transfer is in flight. CPython's
  default lets another thread hold on for 5 ms; a read is 27 ms. Measured on air at
  94.9 MHz against two spinning Python threads, standing in for a busier GUI thread
  on a slower machine:

  | switch interval | capture | audio underruns |
  |---|---|---|
  | 5.00 ms (default) | 36.3% | 495 |
  | 2.00 ms | 27.3% | 308 |
  | 1.00 ms | 30.1% | 331 |
  | 0.50 ms | 99.97% | 0 |
  | 0.30 ms | 100.06% | 0 |
  | 0.20 ms | 100.02% | 0 |

  It is a cliff, not a slope, and it sits between 1 ms and 0.5 ms — the Windows
  timer granularity rounding the GIL's own timed wait up to the next tick. A value
  *on* the knee is one that works here and fails on the next machine, so
  `reader.GIL_SWITCH_INTERVAL_S` is 0.2 ms, well below it. It costs nothing when
  nothing is competing: 99.94% idle, against 99.91% at the default.
  **This is why HD Radio was fine while analog was choppy on the same machine and
  the same station.** Gapless mode keeps sixteen transfers queued in the kernel and
  rides out a reader that is late by most of a second; a `read_sync` loop loses
  every sample it is late by. Reproducing it needs load, not a dongle — steady-state
  capture with the whole GUI running measured 99.95% on a 20-core machine, which is
  why the fault showed up on one machine and not another.
- **Capture below 100% must be compensated, not just minimised.** The dongle and
  the sound card run off different crystals, so buffering alone only postpones
  starvation. `audio.output.ClockSync` uses buffer depth as a control signal and
  resamples each block by at most 0.5% (under a tenth of a semitone, inaudible).
  Without it, a 0.2% shortfall empties a 150 ms buffer in about 75 seconds.
- **Every demodulator runs at under 10% of one core** at 2.4 MS/s (WFM/NFM/AM ~7%,
  USB/CW ~9%), leaving ample headroom for FFT and waterfall work.
- **Long FIR filters need FFT convolution.** `FirDecimator` switches to
  `oaconvolve` above 64 taps per output sample. The narrow SSB and CW filters run
  hundreds of taps at a decimation factor of 1, where it is worth ~6.5x — CW went
  from 603 ms to 93 ms per second of radio. The wideband decimating stages stay on
  the direct polyphase path, which is faster for them.
- **Every streaming stage must be tested block-by-block against one-shot.** A stage
  that forgets its history at a block boundary ticks once per block, which is
  inaudible in a single-buffer test and obvious on air.
- **The FM band overloads the front end at max gain.** A test capture at 100 MHz
  showed 1.64% of samples clipping. `listen.choose_gain()` steps down from maximum
  and takes the first setting below -12 dBFS with essentially no clipping; this
  belongs in a shared front-end module once the scanner needs it too.
- **Sample-rate constraint:** `dsp/demod.py` requires the sample rate to be a whole
  multiple of the 48 kHz audio rate. 2.4 MS/s gives exactly 50. Other rates raise
  rather than silently resampling.

## HD Radio facts

Measured off air on this machine on 2026-08-27, same rule as the other fact
sections: don't re-derive them. Full reasoning in **Amendment 3** of docs/PLAN.md.

- **Seven of the eight strongest local FM stations carry hybrid IBOC.** This is
  not a fringe feature locally; there is 20 dB of sideband margin on 94.9.
- **The signature is a flat plateau 129-198 kHz either side of the analog
  carrier**, 12-18 dB below it, dropping to the noise floor past 220 kHz.
  Flatness measured 0.4-1.3 dB of sub-band spread. That flatness is what
  separates OFDM from the sloping skirt of an over-deviating analog station.
- **Measure flatness on sub-bands, never on raw bins.** A single periodogram
  bin fluctuates ~5.6 dB whatever the signal, so a per-bin standard deviation
  mostly reports how many frames the caller averaged.
- **Symmetry is the guard that matters.** A neighbour on the adjacent channel
  lands exactly where a sideband would; requiring both sides within 10 dB of
  each other is what rejects it. 106.1 MHz is the local example.
- **`occupied_bandwidth_hz` will not find HD.** The digital part is ~15 dB
  down, so 99%-of-power sees only the analog core and still reports ~160 kHz.
  HD detection has to look at the shoulders specifically.
- **Decoding needs 1,488,375 S/s**, which is not a whole multiple of 48 kHz
  (31.0078), so it cannot use the `demod.py` skeleton. The decision is to pipe
  IQ to **nrsc5 as a child process** rather than reimplement NRSC-5 - the HDC
  codec is proprietary with no public spec, and the subprocess boundary keeps
  its GPL lineage from dictating terms for the whole app.

Measured on 2026-08-28 while building `decode/hdradio.py`, against nrsc5's own
sample recording of KUT Austin. Same rule. (It is wired into the engine and
the UI now; the block after this one is what that cost.)

- **The bundled binary is one self-contained file.** Built with
  `USE_STATIC=ON`, it imports nothing but Windows system DLLs - verified with
  `ldd` and by running it with only `C:\WINDOWS\system32` on PATH. No mingw
  runtime, no `libnrsc5.dll`. MSVC **cannot** build it; the toolchain is
  MSYS2, and it must build from a short path or faad2's nested try-compile
  directories overflow `MAX_PATH` and report a missing object file instead.
- **The process boundary is no longer a licensing requirement, and the two
  reasons that remain are the ones that came first.** BetterSDR is
  **GPL-3.0-or-later** as of 2026-08-30, so linking `libnrsc5` would now be
  permitted - what keeps the subprocess is Amendment 3's original pair: the
  HDC codec is proprietary with no public spec, and a decoder that can crash
  must not be able to take the radio down with it. Distributing
  `nrsc5.exe` in a build still carries GPL-3 section 6: ship its `COPYING`
  (vendored) and name the revision it was built from. `LICENSE` and
  `THIRD-PARTY.md` are the record; the latter also lists what a packaged
  build owes Qt (LGPL-3) and librtlsdr (GPL-2-or-later).
- **The IQ needs no conversion whatsoever.** `cu8` on nrsc5's stdin is byte
  for byte what the reader thread already puts in the ring buffer, so `feed`
  passes the block straight through.
- **The pipe cannot be written from the DSP thread.** A write to a full pipe
  waits for the far end, and that is the radio stopping. A writer thread does
  the blocking behind a bounded queue that drops the *oldest* IQ, same policy
  as the ring buffer. Measured: `feed` returns in **0.87 ms** worst case for
  a 64 KB block, and `stop` completes in **2-4 ms** with every thread joined
  and no process left behind, even mid-audio.
- **Audio comes back at 44,100 Hz**, signed 16-bit stereo interleaved, so it
  needs a real resampler - `ClockSync`'s ±0.5% drift correction is a
  different job. `filters.RationalResampler` does 160/147 for **0.8 ms per
  second of stereo audio**, flat to 19 kHz with everything it invents more
  than 60 dB down and above hearing.
- **A rational resampler must carry the remainder as well as the filter
  history.** Only whole groups of `down` input samples can be converted, and
  an early version kept the overlap and dropped the rest - a fraction of a
  block every block. There is no gap to hear; the audio just runs slowly out
  of time with the radio.
- **Acquisition takes 5.5 seconds before the first audio sample**, measured
  repeatedly on a strong signal. That is nrsc5 finding the OFDM frame, not
  our plumbing, and it is why a real HD receiver plays the analog signal and
  blends. We cannot do that at 1,488,375 S/s - the analog path needs a whole
  multiple of 48 kHz - so whatever the engine does with those five seconds is
  a design decision, not an implementation detail.
- **The station tells you which programmes it carries.** `Audio service N`
  lines enumerate them with an access flag; KUT announces HD1 and HD2. nrsc5
  prints `type: None` for a programme that declared no type, which is a name
  for the absence of one and not a genre.
- **The programme cannot be changed without restarting the decoder.** nrsc5
  only takes that as a console keypress, which a pipe cannot deliver, so
  switching HD1 to HD2 costs the 5.5 s acquisition again.
- **Title, artist and bit rate are filtered to the selected programme by
  nrsc5 itself**, but MER, BER and sync are for the carrier as a whole.

Measured on 2026-08-28 wiring `decode/hdradio.py` into the engine and the
listening screen. Same rule; the feature ships and is verified on air. Full
reasoning in **Amendment 10** of docs/PLAN.md.

- **`rtlsdr_read_sync` cannot carry OFDM, and this is the finding the whole
  feature turned on.** The first session on air synchronised, read the
  station name off the air and produced **no audio**, at MER **-13 to
  -17 dB**; nrsc5 driving the same dongle itself gave **+10.8 dB and
  91.8 kbps** minutes apart. Gain was not it - a sweep of all 29 tuner
  settings against a real decode failed at every one of them. Capturing to a
  file and decoding it offline is what located the fault: the capture was bad
  at **99.84% of real time with zero ring overruns**, so nothing was being
  dropped by us. Between two reads no USB transfer is in flight. Switching to
  `rtlsdr_read_async`, nothing else changed, gave **+9 to +10 dB, 91.8 kbps
  and no loss of sync in fifteen seconds**.
- **The capture percentage cannot see this.** 256 KB reads and 1 MB reads both
  measured **100.06%**, and decoded at **-17 dB** and **+6.3 dB** respectively.
  What matters to a frame-tracking receiver is how often the stream is
  discontinuous, not what fraction of it is missing.
- **No device call may be made from inside the read callback.** libusb is not
  reentrant: a control transfer issued from within its own event handling
  returns `LIBUSB_ERROR_BUSY`, which librtlsdr prints as `r82xx_set_freq:
  failed=-6` and then carries on. The radio does not retune and the decoder
  reports the station it was already on - found by surveying eight local
  frequencies and reading the same call letters off all eight. A pending
  command ends the stream instead, and `Reader.run` handles it outside
  `read_async`.
- **An HD session has no demodulator, not merely an unused one.**
  `demod.create` refuses 1,488,375 S/s by design, so `_rebuild` must not ask.
  A mode or bandwidth chosen during a session lives on `_wanted_mode` and
  `_wanted_bandwidth_hz` until the window comes back.
- **Offset tuning has to be put away for the session.** The decoder is fed the
  raw ring bytes ahead of the front-end chain, so a shift applied in software
  never reaches it - nrsc5 would be handed a station a few hundred kHz off the
  middle of its own window.
- **`_guard_window` would have stolen the listener's window.** It re-asserts
  the current rate on every retune, and during a session that is the HD rate,
  which `safe_sample_rate` narrows to 1.44 MS/s. A window request during a
  session is a statement of what to come back to, not a request to change
  anything.
- **`_apply_sample_rate` restarting the sink without saying so cost 162
  underruns.** A rate change inside a parked stretch left `_run` believing the
  audio was still parked, so it never parked it again and the sink played
  through the gain probe and the whole acquisition. Reachable without HD too,
  coming back from aircraft tracking to an AM station. The flag is now set
  where the sink is actually started.
- **Acquisition is 3-5 seconds on a strong live signal**, against the 5.5 s
  measured on the recording. The sink is parked until the first digital audio
  and then left open: a mid-session drop-out is the signal going away, and
  reopening the sound card at every flutter would put a gap in the audio in
  exactly the conditions that least need one.
- **A station that has no HD must hand itself back.** 12 seconds, then the
  analog broadcast returns and the switch stays on for the next station.
  Without it, leaving the switch on and tuning to a station with no HD is a
  radio that is simply silent.
- **nrsc5's audio arrives in lumps, and the lump size is the jitter buffer's
  problem.** At 93 ms a chunk the buffer ran **168-273 ms** against a 150 ms
  target; at 46 ms it runs **174-210 ms**.
- **Seven of eight local FM stations decode, and five carry an HD2.** KNKX
  88.5 (HD1 Public, HD2 Jazz), JACK 96.5 (HD1, HD2 Rock, HD3 Talk), KING-FM
  98.1 (HD1, HD2 and HD3 Classical), KZOK 102.5 (HD1 Classic Rock, HD2 Top
  40), KNDD 107.7, KHTP 103.7 and KUOW 94.9. **92 kbps** where the analog
  equivalent is 64. Programme names come from the per-programme *type*, not
  from SIG - `SIG Service` lines carry a station-assigned service number that
  does not map to the programme index, and none arrived in 33 seconds anyway.
- **Measured end to end:** first audio 5.0 s, MER +8.0 dB, 92.1 kbps, 0
  dropped IQ blocks, **0 audio underruns and 0 ring overruns** across an FM
  sweep, an aircraft excursion, an HD1/HD2/HD1 switch and the way back to a
  stereo station with its RDS intact.

Checked on 2026-08-28, prompted by "some stations that I know have
substations don't show them, like 103.7". Not acted on beyond the note.

- **103.7 KHTP carries HD and announces only one programme, so the app is
  right about it.** The digital sidebands in the waterfall are real and it
  decodes well - MER +7.7 dB, 96.2 kbps, HD1 playing. But its SIS emits only
  `Audio program 0` / `Audio service 0`, its SIG lists a single audio service
  whose name is literally `HD-1`, its Slogan is also `HD-1`, and asking nrsc5
  for program 1 directly produced **zero bytes of audio in 60 seconds**.
  Confirmed twice over: nrsc5 driving the dongle itself and the same
  frequency through the app agree line for line. Contrast KNKX 88.5, which
  announces `Audio service 0: public, type: Public` and `Audio service 1:
  public, type: Jazz` within seconds.
- **This nrsc5 build prints two enumerations and they are not the same
  thing.** `Audio program N:` is the SIS list; `Audio service N:` carries the
  per-service codec, blend, gain and latency. Both enumerate every programme,
  and `decode/hdradio.py` parses the second - which is fine, but it is one
  source, not two.
- **A `SIG Service` line's *number* does not map to the programme index, but
  its nested `Audio component: port` does.** KNKX's two services carry
  `port=0000` and `port=0001`. This corrects the note above that SIG is
  unusable for this - it is a viable second source of the programme list, and
  its `name` field is a real name where the type is `None`. Untested as a
  fallback because no local station was found where SIS and SIG disagree; SIG
  also arrives once and late (45-75 s) against SIS's few seconds.

## POCSAG facts

Measured on this machine on 2026-08-29, against synthetic pager
transmissions. Same rule as the other fact sections: don't re-derive them.
The decoder ships but has **not yet been run against a real transmitter** —
see the note at the end. Full reasoning in **Amendment 11** of docs/PLAN.md.

- **POCSAG *is* the deviation, so the tap is the discriminator output and
  there is no filter in front of the slicer.** The running sum across one
  bit period is the matched filter for a rectangular symbol, and the bit
  value is the difference of that sum at two fractional positions — the
  same `np.interp` trick as RDS and ADS-B, including the `+ 0.5` that
  corrects the running sum's half-sample bias. There is no whole number of
  samples per bit at any rate the radio produces: 512 bps at a 96 kHz IF is
  187.5.
- **All three baud rates run at once rather than one being detected.**
  Detecting from the preamble throws away every transmission whose preamble
  was missed, which is precisely the one a user tuning across the band
  arrives in the middle of. Three vectorised passes cost 1.3% of a core
  between them.
- **Frame sync is stateless: the sync codeword is searched for everywhere.**
  A batch is 544 bits and every one opens with the same 32-bit codeword, so
  a lock buys nothing and would need a recovery path of its own. Allowing
  two bit errors in the match, a false hit turns up once in eight million
  bit positions — an hour of a 2400 bps channel — and the sixteen codewords
  behind it still have to pass their own checkwords.
- **A message that fills its last batch exactly has nothing to end it.** A
  page is terminated by an idle codeword or by the next address codeword,
  and a transmitter stopping on a batch boundary sends neither. The
  staleness rule is expressed in *bits* and cannot be shorter than one
  batch, because a batch's worth of bits is exactly how long it takes to
  know that a batch which would have been adjacent is not there.
- **One bit of error correction, not two.** BCH(31,21) can correct two, and
  most pager decoders do — but three errors can then land within two of the
  *wrong* codeword, and a mis-corrected address codeword is somebody's
  message shown against somebody else's pager number. Correcting one needs
  five to go wrong the same way.
- **The bottom three bits of a capcode are never transmitted.** They are
  which of the eight frames of the batch the address codeword sat in, which
  is how a pager sleeps through seven eighths of the traffic. Ignore it and
  every capcode is wrong by up to seven and looks almost right.
- **Three orderings run against the obvious reading, and all three produce
  output rather than an error.** The deviation's polarity is not fixed, so
  the sync codeword is matched against its inverse as well and the batch
  behind an inverted match is inverted before being read. Alphanumeric
  characters arrive seven bits at a time, least significant bit first,
  packed across codeword boundaries. Numeric digits arrive four bits at a
  time, least significant bit first — so the character table is indexed by
  the nibble as transmitted, with the reversal baked in.
- **RDS and POCSAG want the same tap and must not share one slot.** Their
  attach conditions are mutually exclusive — 200 kHz broadcast against a
  12.5 kHz two-way channel — so one slot would work until the day it
  didn't, and the failure it produces is a feature that silently stopped
  working. `_FmBase.data_sink` is separate from `mpx_sink` for that reason
  and no other.
- **Cost, per second of radio:** 12.0 ms with traffic and 13.6 ms on noise
  at a 96 kHz IF, 12.9 / 13.6 ms at 240 kHz. 1.2–1.4% of a core either way,
  against RDS's 2.4%. It is dearer on noise than on traffic because the
  expensive part is the three timing loops, which run whatever is there.
- **Heard off air on 2026-09-10, on 152.007394 MHz — and not on 929–932
  MHz, which was the wrong place to look.** Twenty-eight tests cover all
  three rates, six arrival phases, inverted deviation, a quarter of full
  deviation of tuning error, 100 ppm of clock error, noise, four block
  sizes and the whole path through the NFM demodulator at 2.4 MS/s, and
  the first real transmitter read cleanly. But the band this document
  originally pointed at is not POCSAG: every busy channel between 929 and
  932 MHz on this machine is FLEX, and the slicer found 0 sync words in
  four seconds of solid traffic there because there were none to find.
  That is what `decode/flex.py` is for — see the next section.

## FLEX facts

Measured on this machine on 2026-09-10 and 2026-09-11, off air on 929.6125
MHz and 931.8625 MHz and against `tests/synth_flex.py`. The reasoning is in
the module docstring of `decode/flex.py` and in **Amendment 23** of
docs/PLAN.md. Same rule: don't re-derive them.

- **The 929–932 MHz band is FLEX.** 929.6125, 929.6625 and 931.8625 MHz all
  carry it; none carries POCSAG. FLEX is a different protocol at different
  symbol rates, and a POCSAG decoder pointed at it reads nothing at all.
- **FLEX is synchronous, and that shapes everything.** A frame is 1.875 s,
  128 of them to a four-minute cycle, and once one sync word is found the
  position of every bit in the next 1.76 s is arithmetic. So the receiver
  buffers a whole frame — 1.4 MB at a 96 kHz IF — and slices it in eleven
  vectorised passes rather than running a symbol clock across it.
- **The mode is read from the sync word, not detected.** Four modes — 1600,
  3200/2, 3200/4 and 6400/4, bits per second over levels — and the value of
  the A word says which. The *symbol* rate never exceeds 3200; 6400 is two
  bits a symbol.
- **The anchor has to be refined, and a whole-symbol error is invisible to
  the block search.** The hunt runs at 1600 bps because Sync1 does, so it
  is only good to a fraction of one of *its* bits — up to two whole symbols
  at 3200 — and every whole-symbol offset opens the eye exactly as wide as
  the right one. `_refine` correlates the eighty known bits of Sync1 against
  the signal and takes the peak. On 929.6125 MHz that moved the anchor a
  consistent 0.58 of a symbol, which is why the first draft read one phase
  in four.
- **The inner/outer level of a four-level frame is measured on the sync
  word, never on the data.** Idle filler is nearly all outer levels, so a
  threshold taken from the block being sliced rides up until nothing is
  inner: 37% of codewords read where 76% were there. Sync1 is two-level at
  full deviation whatever the frame carries. The line sits at 0.56 of that
  deviation — theory says two thirds, and the curve is flat from 0.55 to
  0.58 — because a data symbol does not reach as far as a run of dotting.
- **Fields are numbered from the first bit transmitted, the opposite end
  from POCSAG.** `_fields` reverses the 21 information bits once and every
  documented offset becomes a plain shift. Getting this backwards does not
  fail loudly; it produces plausible-looking capcodes.
- **De-interleaving is a reshape.** Eight codewords a block, sent a column
  at a time, with the phases interleaved into the same columns: `(32, 8,
  phases)`. That interleaving is why one bit of BCH correction is enough —
  a 10 ms fade puts two errors in each of eight words instead of sixteen in
  one.
- **A message is found by being pointed at, twice.** Block information word
  → address field → vector word → message codewords. Nothing is scanned
  for, so a lost block information word costs the whole phase and there is
  no repair: a guessed vector points at somebody else's message.
- **A four-level frame whose other phase is all-ones filler has no inner
  symbols at all.** Its deviation histogram is a clean two-level one and
  every measurement says two-level. The frame before it had all four. Two
  hours went into that. Do not conclude a mode from one frame.
- **What has met real air: 6400/4 only.** On 929.6125 MHz the sync word
  matches at zero bit errors, the frame numbers step 51, 52, 53, 55 exactly
  1.875 s apart, the frame information checksum passes on all four, 76% of
  the codewords that were not filler pass their checkwords, and the messages
  are real — a plant alarm read whole and a 480-character mail reassembled
  from four frames with one three-character hole in it. That verifies the
  four-level mapping, the interleaving, the message-field tiling and the
  fragment table, because a wrong answer in any of them does not produce
  English. 3200/4 has been *seen* on 931.8625 MHz — sync at zero errors,
  cycle 14 frame 126 — and 1600 and 3200/2 are synthetic only.
- **Both pager decoders run at once on the one tap, and the cost of that
  was measured before it was allowed.** Against the NFM demodulator's 96 kHz
  output in 27 ms blocks: FLEX idles at **1.0%** of a core on noise and runs
  at **3.3–3.9%** while decoding a continuous frame stream in any mode;
  POCSAG idles at 1.0% either way. Forty seconds of solid FLEX in every mode
  gave POCSAG **0 batches**; POCSAG at 512, 1200 and 2400 bps gave FLEX **0
  frames**. So `decode/pager.py` fans one block out to both and reports
  whichever found its sync word — the same bargain POCSAG makes with its
  three baud rates, for the same reason: the band plan cannot say which
  protocol a channel runs, and a decoder chosen from it would be wrong on
  the day a network moved.
- **FLEX cannot be read through `rtlsdr_read_sync`, and the capture
  percentage cannot see why.** Measured on 929.6125 MHz through the engine's
  own path on 2026-09-11: one block at a time read **2-4%** of the codewords
  in a frame; the gapless stream read **81-100%** and 18 messages in twelve
  seconds, on the same channel at the same gain. A frame is 1.76 s sliced
  whole from one anchor, so the gap between two reads shifts every symbol
  after it. Same fault as HD Radio's, same cure - `Reader.set_gapless` -
  and the sync *hunter* survives the gaps (it found two frames in ten
  seconds of block reads), which is what lets the stream be earned rather
  than assumed.
- **The stream is earned by a frame, not by the channel, because a stream
  restart is longer than the jitter buffer.** Two retunes on the stream
  measured **4 audio underruns**; the same two on block reads measured
  none. Every walkie-talkie, marine and weather channel attaches the pager
  decoder, and none of them should pay an audible blip per retune for a
  protocol that is not there. So `Engine._pager_stream_wanted` asks for the
  stream only once `PagerReceiver.flex_heard` is true, and the retune that
  resets the receiver takes it away again. Steady state on the stream: 36.7
  blocks a second, which is 2.4 MS/s exactly, zero underruns, zero ring
  overruns.
- **The gapless transfer has to be sized from the rate, like a block read.**
  HD Radio's 128 KB was measured at 1,488,375 S/s, where it is 44 ms; at a
  240 kS/s window the same transfer is 273 ms, longer than the audio jitter
  buffer. `set_gapless` therefore takes a transfer size, HD passes the pair
  it was measured with, and the pager stream leaves it to `read_bytes_for`.
- **This network keys for bursts and is silent between them, so frames per
  second is not a measure of the decoder.** Sixty seconds of the channel,
  read by a matched filter for the 80 known sync bits rather than by the
  receiver: **10 sync words on air where a continuous transmitter would
  have sent 32**, in bursts of two or three frames - 6.3, 8.2, 9.8 s; 17.3;
  22.9, 24.8, 26.7; 34.2, 36.1, 37.9 - then twenty-two seconds of nothing.
  Keyed, the discriminator reads 1.8 rms with no sample beyond twice the
  sync level; unkeyed, 3.3 rms with 15% of samples out there, which is an
  empty channel. The hunter found 9 of the 10; the one it missed correlated
  at 0.89 of full scale against 1.14 for the rest. Last session's frame
  numbers stepping 51, 52, 53, 55 was the network skipping 54, not the
  receiver dropping it. Judge the decoder by codewords intact inside the
  frames it reads, and by whether a burst's frames all arrive.
- **Not yet done on air: the window itself.** The engine's own path has
  read real frames live - the `DisplayFrame` the screen reads carried
  `FLEX 6400 bps   21 messages   100% of codewords intact` - and the pager
  log has shown a FLEX page only offscreen. One check: open the app, tune
  to 929.6125 MHz at Standard, and within a burst or two the panel should
  appear and say FLEX.

## P25 trunked-radio facts

Measured on this machine on 2026-12-16, off air on two local P25 systems and
against `tests/synth_p25.py`. The reasoning is in the module docstring of
`decode/p25.py` and in **Amendment 25** of docs/PLAN.md. Same rule: don't
re-derive them. Only the control channel is read here; the calls go to
dsd-neo (below).

- **The public-safety air here is P25, and its control channels are easy to
  find.** Four sweeps of 150.8-174, 450-470, 769-775, 851-869 and 935-941 MHz
  took 56 s, and every channel that was up in all four passes in the 700 and
  800 MHz allocations showed a **4800 symbols/s spectral line 33-35 dB** over
  the floor of the squared discriminator derivative and carried the P25 frame
  sync. A control channel is the thing on a trunked system that never goes
  quiet, which is exactly what the monitor's ledger already measures.
- **There are two systems, and they are not the same kind.**
  769.35625 MHz is a **simulcast L3Harris** system (MFID 0xA4), one control
  message per frame, every 180 symbols. Its header says *Phase II*, and
  the one call seen playing there with its badge showing was PHASE II
  (2026-12-17), so nothing here has yet been Phase I. 854.4875 MHz is a
  **Motorola** system (MFID 0x90), three per frame, every 360. The Motorola system's
  grants put calls on 853.475, 856.0125, 857.3125, 858.3125 and 859.3125 MHz
  with a **TDMA slot** - exactly the on-and-off channels the sweep found -
  and 853.875 MHz showed a **6000 symbols/s line 43 dB** up: **Phase II**
  voice. Its system and site identities are deliberately not recorded here,
  because together they name the place. **Two more systems** turned up in
  Amendment 26's survey (2026-12-18): one at 167-173 MHz and one at
  935.325 MHz, the steady channel Amendment 25 left unexamined. Both are
  recorded at the end of *Conventional digital voice facts*.
- **The FM discriminator cannot read the simulcast system.** On two seconds
  of 769.35625 MHz, 26 dB above the noise, the discriminator read 25 of 46
  frame headers and **8** control messages whole. The phase step across one
  symbol, taken from the complex samples after an RRC matched filter, read
  **53 of 53** frames and every message in them; over 20 s, 520 of 529
  messages (98.3%). The 800 MHz system, not simulcast, read 75 of 78 either
  way. Simulcast transmits the linear form (CQPSK), whose amplitude dips
  between symbols, and in the dips the instantaneous frequency is
  meaningless - but the phase turned through over a whole symbol is the same
  number for both forms. One path, the phase step, reads both.
- **The synthetic two-tower model does not reproduce that failure.** A delayed
  second copy at any ratio up to 0.7 is read by the discriminator perfectly.
  So the real capture is the only evidence that the discriminator is wrong
  here, and a synthetic test passing on it is not a reason to go back.
  `tests/synth_p25.py`'s simulcast is read by the receiver up to a delay of
  about a third of a symbol, and the test sits at a fifth.
- **C4FM is meant to be integrated over a symbol, not low-passed.** A 3 kHz
  low-pass on the discriminator brought the sync correlation from 0.61 to
  0.94 but left the sync's 24 outer symbols reading anywhere from 1.5 to 5
  times the unit level, because the transmitter's inverse-sinc shaping
  overshoots on alternating symbols. The receiver's half of that bargain is
  a sinc - integrate and dump - which is what the phase step across a symbol
  is. `tests/synth_p25.py` has to apply the inverse sinc too, or its C4FM is
  harder to read than any real transmitter's.
- **The sync word sets each frame's scale and offset, and it can set both
  because it is not zero-mean.** 11 of its 24 symbols are +3. Fitting scale
  alone left the inner levels at +0.85 and -1.7 - a carrier error of about
  200 Hz showing up as a DC offset - and half the syncs miscounted. Fitting
  both and refining the timing over 25 half-sample offsets, the same idea as
  FLEX, is what made the headers clean.
- **The carrier follows the frames once there are frames.** The average phase
  step between samples finds the carrier well enough to acquire, but it reads
  the data as well as the error: 83 ms of one repeated symbol is a steady
  1800 Hz tone and it locks to that. After the first good frame, each sync's
  fitted offset is the error in symbol units (one unit is 600 Hz) and steers
  instead. Measured errors: -185 Hz at 769 MHz, -334 to -560 Hz at 854 MHz.
- **Two tables were wrong one way round, and only the CRC can tell.** OP25's
  BCH(63,16) generator array holds the coefficient of x^i at index i; read
  the other way, every NID is nine or more bits from the nearest codeword.
  The block interleave writes codewords across rows of four and reads down
  columns of 13, 12, 12 and 12; the transpose reads plausibly and fails every
  CRC. The table in `decode/p25.py` is the one proven on air, and
  `tests/synth_p25.py` derives it independently from the column structure.
- **The trellis needs a real Viterbi.** OP25's greedy hard-decision walk ties
  on any single bit error, because the rate-1/2 code's codewords are two bits
  apart, and tied in all 19 frames of the first capture. The soft-decision
  Viterbi costs a 49-step loop per block. **It corrects errors to the next
  level, not a symbol read as its own negative.** Noise putting about five
  symbols a block on the wrong level comes back whole 400 times in 400; one
  symbol flipped in sign defeats it at 39 of the 98 positions, depending on
  the data. An earlier claim here that it undid four flipped symbols was one
  lucky seed, and broke when the block's contents changed. It matters
  because the phase step is a circle and the metric a straight line: +3 and
  -3 are neighbours across 180 degrees, so an outer symbol pushed over the
  edge is exactly a sign flip. On air it has cost nothing measurable.
- **The control channel needs the gapless stream, like FLEX.** Reading with
  the DSP between `read_sync` calls found 101 frames and decoded every header
  - and passed **0** messages, because a frame is 37.5 or 75 ms and a read is
  27 ms, so every frame straddled a gap. The same capture taken whole and
  decoded afterwards read 158 of 168. A trunked session has to hold
  `Reader.set_gapless` for its whole length.
- **A call's grant is repeated every 0.3 s while it runs.** Over 30 s and 15
  talkgroups on the Motorola system: median gap between two mentions of one
  call 0.30 s, 90% under 0.46 s, 99% under 1.17 s. `CALL_HOLD_S` is 2 s.
- **In 20 s the Motorola system carried 12 talkgroups**, most of them clear.
  The grant's service options say which are encrypted, so the app can say so
  honestly before any voice decoding exists.
- **Cost** at the reader's block size: **14.7% of a core at 2.4 MS/s** (the
  frequency shift 85 ms per second of radio, the channel filter 58 ms), 7.3%
  at 1.2 MS/s and **2.9% at 240 kS/s**. A session borrows the radio, so it can
  pick a narrow window; one that has to see the voice channels too cannot.
- **Through the engine at 240 kS/s it reads everything.** 25 s on each
  system: 978 and 652 messages whole and none unreadable, the gain probed at
  49.6 dB on both control channels, and 15.3% of one core for the whole
  process - reader, DSP and spectrum - with no ring overruns. Through the
  real window the Trunked page named the Motorola system within 5 s and
  showed up to 10 calls at once and 13 talkgroups in 30 s. The L3Harris
  system read whole and showed no calls in its 25 s.
- **A retune leaves the old frequency in the ring.** Moved from 854 to
  769 MHz mid-session, the new receiver read a frame of the old system out
  of samples captured before the tune, took that system's NAC as its own,
  and rejected every frame of the new one. A session that changes frequency
  has to fence the ring: a reader command after the tune empties it and
  sets a flag, and the DSP drops any block read before the flag was up -
  checking it *before* the read, or a block could be stale and still pass.
  `Engine._park_trunk` does this on every retune.
- **Opcode 0x39 names two control channels; 0x29 names one.** 0x29 is the
  explicit form, and its second channel is the inbound one radios transmit
  on - not a control channel to go and listen to. Numbered as OP25 numbers
  them; the first version had them swapped.

### Recognising a control channel from a sweep

Measured 2026-12-17, off air on both systems and against `tests/synth_p25.py`.

- **A sweep's look can read a frame's header but never the frame.** The
  session receiver waits a whole 75 ms frame after a sync before it reads
  anything, and the sweep's look is 50 ms. The header is the sync and the
  network ID: 57 symbols, about 12 ms. It says whether the frame is a
  control message (DUID 0x7) or voice (HDU, LDU1, LDU2), and that is all
  the card needs. `P25Receiver.headers` reads only that, and costs about
  **6.5 ms per 50 ms look** at 2.4 MS/s.
- **The 800 MHz system needs a 100 ms look; the 700 MHz one does not.**
  One header every 75 ms, against one every 37.5 ms:
  - at 50 ms, the 800 MHz system was read in **19 of 40** looks and the
    700 MHz one in **39 of 40**;
  - at 100 ms, **39 of 40** and **40 of 40**, with the channel at two places
    in the window.

  Hence `dwell_ms: 100` on the two Trunked Radio bands.
- **The headers survive the sweep's `read_sync` reads.** That is the
  opposite of the messages (above). The gapless stream is for reading
  frames whole, not for finding one.
- **The chip finds a city's worth of control channels, not one.** Two scans
  of the Trunked Radio chip took 8-9 s and named 17 channels between them.
  Read afterwards as control channels:
  - **15 were control channels.** That counts the two local ones, 7 the two
    systems name as their own neighbours and standbys, and 6 more that read
    a system and site whole.
  - **2 were unconfirmed.** One read 20 frames in 7 s, almost none of them
    whole. The other read 2.

  Every site of every system has its own control channel, and the strongest
  card is the nearest site.
- **Synthetic C4FM matches the sync worse than any real transmitter.**
  Against `SYNC_THRESHOLD = 0.8`:
  - the receiver's correlation scored synthetic C4FM at **0.74-0.85**, so a
    single look reads it about half the time;
  - the CQPSK form scored 0.96 and the simulcast form 0.92;
  - noise and data stayed under about 0.71.

  Removing the mean did not help, so it is not an offset. A linearly
  interpolated template lifted synthetic C4FM to a median of 0.82 and was
  not adopted: it is the synthetic shaping that is off, and the receiver's
  template is the one proven on air. So the tests that sweep for a control
  channel use the CQPSK form, which reads every time.

- **The listening path reads a control channel as well as a session does**
  (2026-12-17). The listening screen's watch (`p25.ControlWatch`) is fed the
  2.4 MS/s window after the front end, so the channel is at its centre. It
  takes one 100 ms look every 2 s, and reads frames once a look finds
  control messages.
  - 854.4875 MHz: recognised on the first look and named in 1.0 s; 261
    frames in 20 s, none bad.
  - 769.35625 MHz: named in 0.5 s; 528 frames, 1 bad.
  - With offset tuning at 200 kHz, the same on the first look, because the
    front end mixes the channel back to the centre.
  - A session parks the tuner beside the channel. Here, with no offset
    tuning, the channel sat on the tuner's own centre, DC and all, and that
    cost no frames.
  - Cost, the whole process with the audio and the spectrum: 25-30% of one
    core while reading, against 15% for a session at 240 kS/s, because the
    window is ten times wider. Only looking, on a channel that is not one,
    the difference was lost in noise: 17-19% with the watch and 16-18%
    without, over 20 s each, twice.
- **A narrow-FM sweep of the conventional VHF and UHF public-safety bands
  takes 6 s.** The *Public Safety* chip, 150.8-156 and 450-462.5 MHz, found
  42 channels: 27 with modulation, 15 bare carriers.

### The voice decoder (dsd-neo) - read, not measured

**Nothing in this subsection has been seen.** It is what dsd-neo v2.14.1's
documentation and source say. The program has not yet been run on this
machine (see Amendment 25, step 7). It is written down so the first real
run can be checked against it rather than re-derived, and it should be
corrected the day that run disagrees.

**Since then, one thing has been seen** (2026-12-17). Windows ran the
downloaded program, and calls played with people audible - on the Motorola
system and, in a second report the same day, on the L3Harris one. So the
install path, the IQ socket and the audio layout work on both. No line below
has been checked one at a time, so each one still says what it said.

**And on 2026-12-18 it was run directly**, on recordings, for Amendment
26's survey. Two lines below were seen: the `iqtcp` input and the API's
auth and subscribe. The rest of what that run saw is in *Conventional
digital voice facts*: auto mode hunting, its invented syncs, the API's
topics and fields, the DMR audio layout and the cost.

**The L3Harris system announces a TDMA channel plan.** The page's header
read *P25 Phase II* on 769.35625 MHz, which it says only once a plan with
time slots has been heard. Earlier notes call this system Phase I, which
was an assumption, and it may carry both. Which kind the calls heard there
were was not reported, so the `-mq` line below is still unchecked.

- **The release.** `releases/latest` is the newest stable release, and
  `nightly` is tagged as a pre-release, so asking for the latest can never
  return it. The Windows build is
  `dsd-neo-msvc-x86_64-native-vX.Y.Z.zip`:
  - v2.14.1 is 9,058,618 bytes, and the API gives each asset a sha256
    digest (the file downloaded here once matched it);
  - it unpacks to 131 files and 20,778,005 bytes, with the program at
    `bin/dsd-neo.exe` beside its own `rtlsdr.dll` and `libusb-1.0.dll`;
  - `Get-AuthenticodeSignature` calls both executables NotSigned.
- **Reading the size before downloading.** GitHub's storage answers an
  explicit byte range with 206 and refuses an open-ended one with 501. The
  zip's central directory is in its last few kilobytes, so the unpacked size
  can be read with one range request before downloading.
- **IQ in.** `-i iqtcp:HOST:PORT:RATE:FMT`:
  - dsd-neo is the *client*, and FMT is one of
    `cu8`/`cs8`/`cs16`/`cs32`/`cf32`;
  - it waits 10 s for the first connection and exits 1 if none comes;
  - **a closed connection is reconnected at once**, then with back-off,
    0.2 s more per failed try up to 2 s;
  - a reconnect - or samples arriving after a 2 s stall - is a *gap*, and a
    gap restarts the front end and ends the calls in progress;
  - its input buffer holds 2 s.

  There is also `iqudp`, which has no connection to close.
- **Audio out.** `-o -` writes raw 16-bit little-endian audio at 8 kHz to
  stdout. How many channels it writes is set by the decode preset:
  - `decode_mode_apply_p25p1` sets one channel;
  - the P25 Phase II preset sets none, so the default of two stands;
  - one active slot plays in both ears, and a slot switched off with `-V`
    is not played anywhere.

  BetterSDR checks the channel count on the audio as well, since getting
  it wrong would play every call at twice or half speed.
- **Modes and seeds.** `-f1` is Phase I only and `-f2` Phase II only (6000
  symbols/s).
  - `-mq` locks the CQPSK chain.
  - `-V` is a slot mask: bit 0 is slot 1 and bit 1 is slot 2.
  - `-X` takes eleven hex digits, the WACN (5), system ID (3) and NAC (3);
    with all three non-zero they are taken as given, so Phase II does not
    have to recover them from the first scrambled bursts of every call.
  - There is no `--version` flag; `-h` prints the help.
- **No interactive setup.** It runs one unless `DSD_NEO_NO_BOOTSTRAP=1` is
  set. It reads a config file only when given `--config`, a `.ini`
  argument or `DSD_NEO_CONFIG`, and the environment can also set its API
  port and token. BetterSDR strips every `DSD_NEO_*` variable and sets the
  first.
- **The control API.** `--api PORT` listens on 127.0.0.1 and speaks newline
  JSON, guarded by `--api-token-file`.
  - It sends a welcome line on connect, then answers
    `{"id":..,"cmd":"auth","params":{"token":..}}` and
    `{"cmd":"subscribe","params":{"topics":["call"]}}`.
  - `call` telemetry is a list of slots, each with
    `state` (1 idle, 2 active, 3 ended), `tg_id`, `src_id` and `enc`. It is
    published at most every 250 ms.
  - `slots_onoff_set {value: mask}` takes the same mask as `-V`. Commands
    are answered `{"ok": true, "status": "queued"}`.

## Conventional digital voice facts

Measured on this machine on 2026-12-18, off air, for step 1 of **Amendment
26** in docs/PLAN.md. dsd-neo v2.14.1 was run on recordings, and its word is
the reference. The scratch scripts sent the recordings over its `iqtcp`
input, the same path `decode/p25voice.py` uses. Same rule: don't
re-derive them. As in the P25 section, system, site and network
identities, colour codes and talkgroups are deliberately not recorded,
because together they name the place.

- **The survey.**
  - Four sweeps (22 s each) covered 144-148, 150.8-156, 162.55-174,
    420-470, 896-901 and 935-940 MHz. They found 266 channels, 165 of them
    up in two passes or more.
  - 51 of those were 4-40 kHz wide. The rest were the 420-424 MHz comb of
    1-2 kHz carriers about 39 kHz apart, and the like.
  - Each of the 51 was recorded for 20 s at 2.4 MS/s through the gapless
    stream: 20.00 s of radio in 20.26 s of wall time, every window. Each
    was cut to 48 kHz by `VoiceChannel` and handed to dsd-neo in auto.
  - The busiest were then recorded for 180 s.
- **The DMR here is trunked, nearly all of it.** DMR is on 14 of the 51:
  - nine channels of Motorola **Capacity Plus** systems, at 151-153 and
    462-465 MHz;
  - three **control channels**: two Capacity Max and one Connect Plus;
  - one **conventional** repeater, 452.275 MHz. It sent idle bursts only:
    about 3% of 20 s and 4 s of 180 s. No voice was heard on it.
  - one too weak to say which kind (463.45 MHz).
- **Nothing else is conventional either.**
  - NXDN48 is two control channels of one NXDN Type-C trunked system,
    454.25 and 461.125 MHz.
  - **No Fusion, D-STAR, dPMR or NXDN96 was found.** Every amateur repeater
    in the survey was analog.
  - The P25 found is at the end of this section. All of it is control
    channels.
- **A Capacity Plus channel plays like a conventional one.** 180 s of
  464.875 MHz in `-fs`:
  - 95 s of decoded voice in 27 call events, often on both slots at once
    with a different talkgroup on each, and none encrypted;
  - the app's own voice detector called 27 and 23 of 44 three-second
    windows Voice (one ear each), and none data or static.

  New calls land on whichever channel is the rest channel. Every channel's
  status messages say which channel that is, by logical number, never by
  frequency. One channel listened to hears the calls that land on it and
  misses the others.
- **Two systems can share a channel.** 464.575 MHz showed two colour codes
  in one 20 s look. 464.875 MHz showed one colour code and site in its
  20 s look and another in the 180 s recording.
- **Capacity Max and NXDN Type-C grant calls to numbered channels, and the
  numbers' frequencies are not sent.** dsd-neo says so itself: "channel N
  has no frequency; dsd-neo cannot retune to its calls". One 1.2 s Capacity
  Max call played on the control channel's own second slot.
- **dsd-neo's auto mode does hunt on an I/Q stream.**
  - It cycles 2400, 4800, 6000 and 9600 symbols/s ("SPS hunt: trying 20
    sps").
  - **It also invents.** Every analog or empty channel gave 1-10 NXDN48,
    IDAS or dPMR syncs per 20 s, most with no error marked on the line, and
    the `status` topic's `protocol` names whatever it last saw.
  - A real digital channel gives 150-450 syncs per 20 s, and a DMR channel
    that never unkeys gives 333 per slot, one each 60 ms. Real NXDN lines
    carry a RAN; the invented ones do not.
  - So a word from dsd-neo about the mode is evidence only in the hundreds.
    That is the measurement behind Amendment 26's "the app names the mode".
- **Fixed mode reads more than auto where the channel comes and goes.** On
  151.918 MHz, `-fs` read 164 DMR syncs and auto 120. On a channel that
  never unkeys, auto locks and reads the same as `-fs`, 331 and 331.
- **Every DMR sync was normal polarity** (`+DMR`). No inverted transmitter
  is here, so `-xr` has not been needed or tried.
- **Block reads lose DMR bursts even at their best.** 454.50625 MHz was
  recorded for 20 s each way, alternately, twice. Clean syncs, of 666
  expected:

  | | Round 1 | Round 2 |
  |---|---|---|
  | Block reads at 128 KB, tight loop, nothing else running | 643 | 617 |
  | Gapless stream | 662 | 664 |

  That is 3.5-7.4% lost against 0.3-0.6%. In the app the reader also
  shares the GIL with the DSP thread, which is what took P25's control
  channel to 0 messages through block reads. So the stream stays required.
- **dsd-neo costs 2-3% of one core at 48 kHz.**
  - 0.53 s of CPU for 20 s of idle DMR fed in real time, or 2.6%;
  - 3.62 s of CPU for 180 s of radio with voice on both slots, or 2.0%.
- **Feeding a recording faster than real time changes nothing.** At four
  times real time the sync counts were identical to real time. That
  matters to surveys and tests only.
- **The audio.**
  - DMR in `-fs`, with `-V` at its default of both slots, is two channels
    at 8 kHz. One busy slot plays in both ears. With both busy, the ears
    differ, one slot in each; which slot is in which ear was not checked.
  - **Nothing is written between calls**: 2.2 s of audio came out of 20 s
    of a control channel that carried one call.
- **The control API says more than the read-not-measured list above.**
  - The welcome line offers eight topics: `call`, `event`, `system`,
    `metrics`, `quality`, `status`, `result` and `positions`.
  - A `call` slot carries:
    - `protocol_label` ("DMR");
    - `receive_kind` and `receive_value`, which are 1 and the colour code
      for DMR;
    - `tg_id`, `src_id`, `enc`, `algid`, `kid` and `kind`.
  - `status` carries `protocol`.
  - `metrics` carries `symbol_rate_hz`, `symbol_levels` and `snr_db`.
- **The classifier calls continuous digital channels unmodulated
  carriers.** 462.375 MHz (Capacity Plus) and 461.125 MHz (NXDN48 control)
  were both an *Unmodulated carrier*. Business DMR at 463.375-464.875 MHz
  is named *Walkie-Talkies*, because the band of that name runs
  462.5-467.725 MHz.

**The P25 found, as an addendum to the P25 section.**
- The sweep's look read **935.325 MHz as a P25 control channel in all four
  passes**. That is the steady channel Amendments 25 and 26 left
  unexamined.
- It read **six more at 167-173 MHz**, one system with a site per
  channel.
- dsd-neo read every one of the seven as Phase I control channels, at
  350-450 control frames per 20 s each.
- A sweep's single look can miss one. 167.6125 and 171.1875 MHz were read
  as control in only one pass of four each. In the other passes they were
  read as some other P25 frame, or not at all.

**Reading DMR's headers, measured off the survey's recordings
(2026-12-18, Amendment 26 steps 2-5).**
- **P25's phase step loses weak DMR.** Read as the phase step over one
  symbol, the survey's channels gave sync scores no better than 0.88 and
  few syncs. What reads them is P25's 6 kHz channel cut, then the look's
  own carrier error removed (the mean phase step), a 5 kHz low-pass, an FM
  discriminator and a root-raised-cosine matched filter (beta 0.2, span 4)
  scaled so 1944 Hz is three levels. Against dsd-neo's word, that reads
  every channel dsd-neo called DMR, one it missed, and nothing on any
  channel it called analog, P25 or NXDN.
- **The carrier error is not optional.** The one conventional repeater sat
  3 kHz below where the sweep put it, which the 5 kHz filter clipped.
  Measured per look, it read 419 bursts in 180 s.
- **The slot type is Golay(20,8), believed with at most one error.** ETSI
  Table B.11's generator matches the receiver's division for all eight
  rows. BPTC(196,96) is the 13 by 15 product code, and Tables B.14 and B.15
  agree with a second, independent source.
- **Capacity Max keys its control blocks.** Every one carries reserved bits
  `100` and fails CRC-CCITT with mask A5A5, which every other system's
  passes. That is Motorola's restricted access, which dsd-neo's source
  treats the same way. A block with the bits set is believed when its
  BPTC is clean and needed at most three corrections.
- **What names the system** is the control block's feature set and opcode:
  Capacity Plus sends a status block that Capacity Max and Connect Plus
  never do, and each control channel sends its own. A distant co-channel
  repeater shows up as a second colour code, so colour codes are counted
  and the most-heard is reported.
- **Look length.** A 50 ms look confirms DMR in nearly every look while the
  channel is on the air, but names the system in only 17-73% of them; a
  100 ms look names it in 47-100%. The two-way bands ask for 100 ms.
- **The conventional repeater was on the air about 20 s in three minutes**,
  not the 4 s step 1's own reading said, once the carrier error was taken
  out. Four channels are Capacity Max or Connect Plus control channels, and
  ten are Capacity Plus.

**Playing it through the engine, on air (2026-12-18).** Headless and
silent, the listening path on seven of the survey's channels:
- Every one was recognised, six of them at the first look, one second in;
  a weak one took 21 s.
- dsd-neo started for each, connected, answered its control link, and read
  every channel's colour code and control blocks. Seven retunes in a row
  each let one decoder go and started the next.
- On the six Capacity Plus channels it played nothing, and dsd-neo's own
  reading of the system's channel status said why: every channel idle, at
  four in the afternoon.
- The conventional repeater played a transmission: 5.3 s of audio,
  unencrypted, with the slot and colour code in the telemetry.
- Underruns and ring overruns stayed at zero.

## Monitor and voice-detection facts

Measured on this machine on 2026-08-30, against synthetic air and synthetic
audio. Same rule as the other fact sections: don't re-derive them. The
feature ships and is **not yet run against a real band** - see the note at
the end.

- **A power spectrum cannot tell a conversation from a pager, and no amount
  of sweeping will fix that.** They occupy the same width, in the same
  allocation, with the same steadiness. This is the same wall the classifier
  already hit with flatness and analog FM. So voice detection does not look
  at the spectrum at all: the monitor parks on a busy channel, demodulates
  it with the mode the classifier already chose, and `scan/voice.py` reads
  the *audio*. Using a different mode here than Listen would offer would
  mean judging a channel through a receiver the app never gives anybody.
- **Speech is the only thing on the air that both pauses and has a pitch.**
  Its loudness swings 9-13 dB against under 2.5 dB for music, data, a tone
  and static, and 35-96% of that movement falls in the 2-8 Hz syllable band.
  The depth alone is what separates it; the rhythm is the confirmation.
- **A random bit stream finds a strong pitch in most of its frames.** Its
  voiced fraction measures 0.24-0.64, which reads exactly like speech, and
  this is the measurement that looks like it works and does not. What a bit
  stream cannot do is find the *same* pitch twice: the spread of the middle
  half of its readings is **114-142 Hz**, against 4-18 Hz for speech and
  0-13 Hz for music. `PITCH_WANDER_HZ` is the threshold that separates a
  pager from a person, and it is the only one that does.
- **Spectral flatness has to be measured across the band the audio actually
  occupies.** Everything reaching the detector has been through an audio
  filter that stops at 4 kHz (NFM) or 15 kHz (WFM), and the empty bins above
  it drive a geometric mean to zero for static and speech alike - the
  feature reads as working and measures nothing. Over its own 99% bandwidth:
  static **0.87-0.97**, a bit stream **0.13-0.25**, speech and music
  **0.01-0.07**, a tone **0.000**.
- **Music is separated by what it does not do.** It is pitched in 99% of its
  frames where speech manages 35-60% - speech can only be pitched between
  the pauses that make it speech - and it does not swing. Reaching further
  up the audio range sounded like the obvious discriminator and is not: the
  95th percentile of a harmonically rich chord sits at **1.5-1.7 kHz**,
  lower than speech's, because the energy is all in the low harmonics.
- **The verdict must be taken before the audio chain and the audio played
  after it.** The AGC's entire job is to flatten the loudness swings that
  are the strongest evidence for speech, so a verdict read off what reaches
  the sound card reports the gain rider's settings rather than what is on
  the air.
- **A short clip is answered and never called certain.** Under 0.35 s the
  2-8 Hz envelope band does not exist to be measured and the answer is
  refused outright; under 0.6 s it is given with confidence capped below the
  trust threshold. Same rule as the calibration assistant refusing a
  wandering reference.
- **An unmodulated carrier at 30 dB SNR demodulates to -36 dBFS of
  discriminator noise, not to silence.** So "Silent" is reached only by a
  genuinely quiet channel, and a dead carrier reads as "Static" - which is
  what it sounds like, and is why the classifier's own shape-based
  "Unmodulated carrier" is still the better answer for that case.
- **Listening outranks the sweep, and the sweep has to be able to lose.** A
  50 ms dwell landing between two words measures a bare carrier and says so,
  which is a fair reading of what it measured. Having then heard somebody
  talking on that channel, "Unmodulated carrier" sitting at the top of a
  card over a badge reading Voice is the app contradicting itself on one
  line. `_rank` demotes a bare-carrier reading once listening has disproved
  it, and `Activity.label` falls back to the band plan's name for the
  allocation until a later pass names it properly. Seen immediately on the
  first synthetic run; it is not a corner case.
- **The ledger *is* the persistence gate, and it is a better one.** Each
  monitor pass is a `Sweeper` with `passes=1`, and how many passes a channel
  has been heard in decides both that it is real and what the user came to
  the screen to see. The sweep's own three-pass gate exists so a list does
  not reshuffle after five seconds, which is not a problem a screen that
  runs for an hour has.
- **Duty is measured from when a channel was first heard, not from the start
  of the session.** A channel found in the twentieth pass and up in every
  pass since is busy; dividing by the whole session reports it at a few
  percent and takes an hour to correct itself.
- **A revisit delay is what stops a scanner locking onto one frequency.**
  Without it the strongest channel in the band is auditioned every cycle and
  nothing else ever is - and the failure is silent, because the list keeps
  updating from the sweep and looks entirely correct. 8 seconds normally,
  3 where a voice was heard last time, because a conversation is short
  transmissions with gaps and the gaps are longer than that.
- **A hold is released on a timer, never on the first quiet window.** The
  gaps between two overs are silence on the same frequency; leaving on the
  first one sends the radio away mid-exchange and brings it back after the
  reply. 3 seconds. A hold the *user* asked for is never released, because
  they can hear things the classifier cannot.
- **Only voice and music stop the sweep.** Knowing a channel carries data is
  worth having and listening to it is not, so `Verdict.carries_audio` is one
  place rather than a condition repeated in the engine and the ledger.
- **The tuner is parked `TUNE_OFFSET_HZ` off the channel and the block
  shifted back in software**, the same 37 kHz the sweep uses and for a
  stronger reason: a sweep only has to measure through the RTL2832U's DC
  notch, and this has to listen through it. The shift keeps its phase across
  blocks, so a hold lasting a minute has no seam in it. A sign error here
  parks the receiver two offsets away and every channel in the band comes
  back as static, which looks exactly like a quiet band -
  `test_the_channel_still_demodulates_from_off_centre` is the only thing
  that says otherwise.
- **Cost:** the verdict is **3.6 ms** per 0.8 s clip (0.45% of a core, and
  only while auditioning). The shifter is the real expense: at 2.4 MS/s
  shift plus NFM demodulation is **114 ms per second of radio** against the
  demodulator's 61 alone, so the shift costs 52 ms/s (5.2% of a core); at
  240 kS/s it is 4 ms/s. Only paid while parked on a channel.
- **Cycle times, sweep pass plus one audition:** FM broadcast 12 steps,
  **1.45 s**; 2 m amateur and the walkie-talkie band 3 steps, **0.96 s**; AM
  broadcast at 240 kS/s 9 steps, **1.31 s**. So a channel that is up gets
  noticed within about two cycles and listened to within three.
- **Not yet heard off air.** Fifty-two tests cover the ledger, the release
  and revisit timers, hold and skip, and the whole engine loop against a
  synthetic 2 m band through the real `Sweeper`, the real demodulator and
  the real `Engine` - and none of that is a real band. POCSAG was in exactly
  this position on 2026-08-29 and ADS-B's surface-versus-airborne CPR fault
  was invisible to every synthetic test. The check is: Monitor the
  walkie-talkie band or Marine VHF for ten minutes and see whether the
  channels it stops on are the ones somebody is actually talking on.

## Whole-dial and multi-range facts

Measured on this machine on 2026-08-30, building the Expert range picker.
Same rule as the other fact sections: don't re-derive them. The feature
ships and has **not yet been swept against a real band** - see the note at
the end.

- **The band plan already tiles the whole tunable dial, with no holes and
  no overlaps between a band and an allocation.** Checked programmatically
  from 500 kHz to 1.766 GHz: 21 bands and 42 allocations, and the only
  nesting anywhere is Remote Controls inside 70 cm Amateur. So `coverage`
  is a join rather than a construction, and the "Unallocated" filler it can
  emit is currently unreachable in the US plan - which is exactly why it
  exists, because a list that claims to be the whole spectrum and silently
  omits 700 MHz of it gives the reader no way to notice.
- **63 stretches, and the whole dial is 991 steps.** At the measured 0.15 s
  a step that is about two and a half minutes *per pass*, and a scan is
  three passes. A progress bar that crawls for two minutes is
  indistinguishable from a hang, so the picker states the step count and
  the time before the button is pressed rather than after.
- **One window for a multi-band selection is wrong whichever one is
  chosen.** 2.4 MHz at 530 kHz puts the V4's upconverter leak inside the
  window at 65 dB above the noise; 240 kHz across FM broadcast is narrower
  than one station, which is 141 steps and every width and shape measured
  wrong. So the rate travels with the range - `SweepRange` - and the engine
  changes it at each boundary, in frequency order, which keeps it to one
  change per boundary per pass.
- **Merging ranges can move a lower edge into territory where the window
  has to narrow, and grouping on the *stated* preference does not see
  it.** How wide a window may be depends on how close its bottom comes to
  0 Hz, so two stretches that both state no preference can still be given
  different windows. Grouping on `safe_sample_rate`'s answer instead is
  safe by construction: the answer only ever narrows going down the dial,
  so every member of a group shares the edge the group is planned from.
  Not reachable in the US plan today - the one place it would bite,
  500-530 kHz against the AM band, is already separated by AM's own
  preference - which is precisely why it is worth a test rather than a
  comment.
- **A gain probe per range per pass would cost more than the sweep.** A
  probe is 340 ms of dead air, and three passes over sixty ranges is
  minutes of it. Measured once per range and cached for the session;
  every later crossing is a single register write. Setting a gain and
  measuring one are not the same operation and only one of them is
  expensive.
- **`Reader.set_gain` takes decibels and `Engine.gain` is a
  `GainChoice`.** Passing the measurement where the number belongs raises
  nothing until it reaches the device, which on the reader thread is
  where there is no user to show it to. Found by a test with a fake reader
  that actually implements the method, not by reading the code.
- **A channel is auditioned through the window of the range it belongs
  to, not the one the sweep stopped on.** A session watching the AM band
  alongside anything else parks on an AM station having just swept
  145 MHz, and demodulating it through the 2.4 MHz window that was right
  for 145 MHz is the upconverter leak drowning it - the fault
  `safe_sample_rate` exists for, arriving by a new route.
- **Not yet swept against a real band.** The tests cover the coverage
  list, the merge, the multi-range sweeper against synthetic air through a
  source that answers a change of window, the engine's per-range window
  and gain, and a two-range monitor session that finds a talker and holds
  it - and none of that is a real aerial. The check is: at Expert, tick
  AM Radio and FM Radio together and scan. Both lists should be as good as
  scanning each alone, which is the whole claim.

## Packaging facts

Measured on this machine on 2026-08-30. Same rule as the other fact
sections: don't re-derive them. The clone-and-run route ships and is
verified end to end; the frozen build ships and **cannot be started on this
machine** - see the first note. Full reasoning in **Amendment 17** of
docs/PLAN.md.

- **Smart App Control blocks an unsigned executable outright, and this is
  the fact the whole phase turns on.** It is on by default on clean Windows
  11 installs - this machine reports `VerifiedAndReputablePolicyState: 1`
  with user-mode code integrity enforced - and it refuses any binary that is
  neither signed by a recognised publisher nor already known to Microsoft's
  reputation service. There is no *More info -> Run anyway*: the process
  never starts, and the only explanation is event **3077** in
  `Microsoft-Windows-CodeIntegrity/Operational`. Waiting does not help. A
  build made this morning cannot earn reputation; only signing clears it,
  and an EV certificate is the only kind that clears it from day one.
- **A Python interpreter is signed and recognised, which is why the
  supported install is a clone and a double-click.** `BetterSDR.cmd` runs
  `tools/setup.py`, which builds the environment, installs, checks the
  dongle and opens the app. Every binary it *runs* is either Python itself
  or a PyPI wheel Microsoft has seen millions of times. Measured: **first
  run about two minutes** (thirteen packages, downloaded; 20 s against a
  warm pip cache), **second run 0.3 seconds** before the app itself starts,
  because `installed_and_ready()` is a real import rather than a marker
  file. `--check` on a warm environment is 1.8 s, and all of that is the
  driver check and its capture test.
- **Smart App Control blocks unsigned DLLs too, and this route is not immune
  after all.** Corrected on 2026-08-30, from a second machine: the claim
  above used to read "nothing new and unsigned is ever executed", which was
  only ever true of *executables*. `rtlsdr.dll` and `pthreadVC2.dll` are
  unsigned (`msvcr100.dll` is Microsoft-signed and fine), and a machine
  enforcing the policy refuses them at `LoadLibrary` with **WinError 4551,
  "An application control policy has blocked this file"** - which reached
  the user as a bare `OSError` out of `ctypes/__init__.py` at steps 3/4 and
  4/4, twice, because `bettersdr.core.device --info` and `bettersdr.app`
  both load the driver as their first act. `native._open` now turns it into
  `DriverBlockedError`, a subclass of `DriverNotFoundError` so that every
  caller already handling an unusable driver gets the remedy for free.
- **It blocks the dependencies too, one file at a time, and then changes its
  mind.** Measured on this machine on 2026-09-15, and this one is not about
  anything BetterSDR ships: every compiled extension in NumPy, SciPy and Qt
  is unsigned as well, and Smart App Control judges each of them separately
  on reputation. `cython_lapack.cp314-win_amd64.pyd` was refused at
  10:00:09 and `scipy/stats/_qmc_cy.cp314-win_amd64.pyd` on the next run at
  10:01:09 - each run reaching one file further into the import chain,
  because the verdict on the previous one had settled in the meantime - and
  by 10:05 the whole of `scipy.signal` imported perfectly. `rcont.pyd` had
  done the same on 2026-08-30. **Nothing was reinstalled, nothing was
  rebooted** (uptime 158 hours) **and nothing is misconfigured**: Defender
  cloud protection is fully on (`MAPSReporting: 2`, block-at-first-seen
  enabled), and none of these files carries a `Zone.Identifier` - pip wrote
  them - so the Mark of the Web remedy above does not apply and there is
  nothing for the user to unblock. It is the reputation cache going cold and
  refilling. Waiting, or simply running it again, is the fix.
- **A blocked dependency arrives as an ordinary `ImportError`, which is what
  makes it dangerous.** There is no `WinError 4551` in it - only the
  sentence *"An Application Control policy has blocked this file"* on the
  end of `ImportError: DLL load failed while importing _qmc_cy` - so the
  warm-path probe read it as "not installed" and would have reinstalled a
  package that was never missing, printing four steps of progress over the
  top of the one line that said what happened. `setup.blocked_file` matches
  the sentence and the WinError spelling both. **The probe is not extended
  to catch it earlier**: `import bettersdr, numpy, scipy, PySide6` never
  reaches `scipy.signal`, which is exactly why it passed while the app
  failed, but adding `scipy.signal` pulls `scipy.stats` in behind it and
  costs **540 ms on every single launch** (162 ms against 700 ms, measured
  three runs each) to catch something rare that clears itself. So
  `blocked_dependency` runs only once something has already failed, and the
  warm path still measures 230 ms.
- **The difference between a machine where it loads and one where it does
  not is usually the Mark of the Web.** This machine enforces the policy
  (`VerifiedAndReputablePolicyState: 1`) and loads the same bytes without
  complaint, because they arrived by `git clone` and carry no
  `Zone.Identifier` stream; every file extracted from a downloaded ZIP does.
  So `native._marked_from_the_web` asks, and the remedy leads with
  `Get-ChildItem -Recurse | Unblock-File` when the answer is yes and with
  waiting and trying again when it is no. **No remedy this app prints
  tells the user to turn Smart App Control off** - two of them did until
  2026-09-15, and the audience is beginners. **Running the terminal as
  administrator does not help** - code integrity is enforced in the kernel
  against every user, elevated or not - and it is worth saying in the
  remedy, because it is the first thing anybody tries.
- **Setup has to be safe to run again, because running it again is what
  everybody does after it fails.** Every state a failed run can leave
  behind is recognised in `build_environment` and repaired rather than
  tripped over: a directory with no interpreter in it, an environment built
  by a Python that has since been upgraded away, one that lost pip to an
  interrupted install, and read-only files pip left behind that make
  `rmtree` fail. `environment_version()` asks all three questions at once
  because none of them says so on its own, and a delete that cannot happen
  is a remedy naming the likely cause - BetterSDR still running out of the
  environment - rather than a traceback.
- **The setup script may import nothing that has to be installed.** It runs
  before pip does. Standard library only, and it checks the interpreter
  version itself because pip's message for a too-old Python is not one a
  beginner can act on.
- **`pip install -e .`, and editable is a requirement rather than a
  convenience.** `drivers/win-x64/` and `vendor/nrsc5/` sit beside the
  package, not inside it, and are found by walking up from the package's own
  file. A non-editable install copies the package into site-packages, where
  there is nothing above it.
- **A frozen entry script has no package around it.** `bettersdr/app.py`
  imports its siblings relatively, so as a frozen `__main__` those resolve
  to nothing - and PyInstaller's analysis follows them **without a single
  warning**, producing a 134 MB application containing no part of BetterSDR
  at all. `packaging/bettersdr_app.py` and `packaging/bettersdr_tools.py`
  exist for that reason and no other.
- **A manifest check passes a bundle that cannot import itself.** Every file
  `tools/build_app.py` knew to look for was present in that broken build.
  What catches it is comparing the modules *in the bundle's archive* against
  the modules on disk, which is now what the build script does.
- **A lazily imported module is invisible to static analysis.**
  `diagnose.COMMANDS` names its modules as strings and imports one when it
  is asked for, which keeps Qt out of a driver check - and shipped
  `bettersdr.listen` missing from a build where the other 70 modules were
  present. The spec reads that same table for its hidden imports rather than
  restating it.
- **`sys._MEIPASS` is where a frozen build's data is; the executable's own
  folder is a level above it.** `native.driver_dir()` already knew;
  `hdradio` reached for `Path(sys.argv[0]).parent` and would have found
  nothing. It is `_roots()` now so the answer can be tested. `sys.argv[0]`
  is also the wrong question - it is whatever the shell passed, which for a
  shortcut can be a bare name; `sys.executable` is always a real path.
- **Package data found with `Path(__file__).parent` needs no frozen-specific
  code at all**, provided the spec collects it into the package's own folder
  in the bundle. That is why the band plan, the basemap, the glossary and
  the icon all resolve identically from a checkout, an editable install and
  a frozen build - and why the destination in the spec is checked by a test
  rather than trusted.
- **The bundle is 267 MB in 428 files.** Qt 101 MB, SciPy 48, NumPy's
  libraries 21, SciPy's 20, nrsc5 7, the basemap and the driver under 2
  between them. Qt's Mesa software OpenGL fallback is 20 MB of that and is
  kept: a black window on a machine with poor graphics drivers is a worse
  failure than a larger download. Excluding the Qt subsystems the app never
  imports does not move the headline number, because most of what is left
  arrives as a dependency of something used - Qt6Quick and Qt6Qml are there
  for the virtual keyboard input plugin.
- **Smart App Control's verdict on a newly written file is not always
  immediate.** A fresh copy of `scipy/stats/_rcont/rcont.pyd`,
  byte-identical to one that had loaded a minute earlier, was blocked on
  first import and loaded normally on the next attempt. So a build can fail
  once and pass afterwards for reasons that have nothing to do with the
  build. It is the reputation lookup catching up, and it applies to any
  binary a build has just written.
- **What `tools/check_bundle.py` establishes, and what it cannot.** It lays
  the bundle's module archive over a copy of its data folder and runs the
  application out of that with `-S -E`, so the site directory is off and
  nothing can come from the developer's environment. All ten checks pass:
  71 modules import, NumPy, SciPy and Qt load from the bundle, the driver
  and nrsc5 are found, the band plan, basemap and glossary load, PortAudio
  reports 37 devices and the window opens at 1180 x 760 wearing its icon.
  It does not cover the PyInstaller bootloader, and it cannot cover whether
  Windows will let it start.
- **An ICO is a header, a directory and a run of images, and Windows wants
  two encodings.** The small sizes go in as DIBs and 128/256 as PNG; an icon
  carrying only one is either enormous or blurry in the places nobody checks
  - Alt-Tab, the taskbar at 200% scaling, the Properties dialog. Nine sizes,
  **69,716 bytes**, written by `tools/make_icon.py` with no image library:
  PySide6 rasterises the SVG and the container is packed directly.
- **A `QGuiApplication` that nothing holds a reference to segfaults the
  renderer.** Rendering an SVG needs one alive, and letting it be collected
  is not an exception - it is exit code 139 with no message.

Reshaped on 2026-08-31, after doing the Zadig steps on a second machine
first and finding that everything else then simply worked. Same rule.

- **Zadig belongs before setup, not after it, and the whole install reads
  differently once it does.** The old order had the user install a Python
  environment, run a driver check, be told the check failed, and only then
  meet Zadig - so the first thing that happens to a beginner is a failure,
  and the fix arrives as a remedy for it. Doing it up front on a second
  machine "solved all my issues right away". `Getting Started.txt` is
  therefore four steps - plug in, clone, Zadig, double-click - and
  `tools/setup.py` no longer pretends to be part of the driver story; it
  reports whether Zadig worked and points at step 3 when it did not.
- **A plain `.txt` in the checkout is the only document that can be read at
  the moment it is needed.** Step 3 happens before anything is installed
  and possibly before the user has looked at GitHub's rendering of the
  README, so the instructions have to survive being double-clicked in
  Explorer. CRLF and a `.gitattributes` that keeps it that way, for the
  same reason.
- **The front door has to be one thing, and it has to be a launcher on the
  second run.** `BetterSDR.cmd` installs the first time and starts the app
  every time after, because two names - one to install, one to run - is
  one more thing to remember than a beginner has spare. What makes it feel
  like a launcher rather than an installer is the warm path in `main`:
  one import probe and then the app, with none of the four-step
  installation news. An installer that reprints its progress every launch
  is one nobody reads.
- **The warm path's gate is a single import, and that is the whole
  economy.** It runs on every launch, so `installed_and_ready()` asks the
  three questions `build_environment` asks separately - an interpreter
  that is missing, an environment built by a Python since upgraded away,
  an install that was interrupted - by the fact that none of them can
  import the package. Anything it cannot answer falls through to the long
  path, which is the one that explains itself.
- **`--recreate` run from inside `.venv` cannot work, and the error says
  nothing.** Windows will not delete the directory the running interpreter
  lives in. Reached by anyone who types
  `.venv/Scripts/python.exe tools/setup.py --recreate`, which is a
  reasonable thing to try; `remove_environment` now recognises it and
  names the fix. `BetterSDR.cmd` uses the system Python for exactly this
  reason.
- **librtlsdr prints one routine line and it had nowhere to go.** `Exact
  sample rate is: 1488375.071248 Hz` is written from C to file descriptor
  2 whenever the RTL2832U's divider cannot hit the requested rate exactly,
  which for this app means the HD Radio rate and nothing else - so it
  appeared on the console once per HD session saying only what
  `decode/hdradio.py` already knew. Replacing `sys.stderr` does nothing:
  the DLL never touches it. `native.quiet_driver` borrows descriptor 2 for
  the length of the call, and **filters rather than mutes** - every other
  line the DLL can print is a genuine fault, so a mute would have swallowed
  `usb_claim_interface error -6` along with the noise. The DLL's two
  open-time lines (`Found Rafael Micro R828D tuner`, `RTL-SDR Blog V4
  Detected`) are left alone deliberately: they are the driver confirming
  the fork detection that this whole module exists to get right.

## Repro-Radio facts

Measured on this machine on 2026-08-31, against synthetic stations. Same rule
as the other fact sections: don't re-derive them. Full reasoning in
**Amendment 19** of docs/PLAN.md.

**Where these facts live now (Amendment 24, 2026-09-16).** The song feature no
longer decides anything while a song is playing. It reads songs out of a
*finished* recording and the notes written beside it (`audio/extract.py`), so
every threshold below still holds as a measurement but the *machine* it
describes has moved: the segmentation rules (`TAG_GAP_S`, the two shares, the
music-window placement) run over a recording's `.rrlog` in `extract.py`, and
the live-writer facts - the rolling buffer, `WRITE_LAG_S`, the backwards clamp
- are historical. There is no 42 MB buffer any more; the number that sized it
is the number that now sizes how far back a boundary may reach in the notes.
`audio/repro.py` keeps only the clip recorder, the caps and the verdict tick
that fills the notes. Read those two sentences before treating anything below
as a description of current code.

- **MP3 has no header to fix at the end, and that is why the naming works.**
  A file is a run of frames, so a recording cut short by a crash is a playable
  file that is merely shorter than intended - which is what lets the
  in-progress name be a *rename* at close rather than a rewrite, and it is
  exactly what the WAV recorders cannot do. `RR-98.500MHz-<start>-recording.mp3`
  becomes `RR-98.500MHz-<start>-<end>.mp3`.
- **The encoder costs 6.8 ms per second of 48 kHz stereo**, on noise, which is
  the worst case a lossy encoder can be handed. 0.7% of a core against the WFM
  demodulator's 6.3%, so it runs inline on the DSP thread like the WAV writers
  - no queue, no thread of its own. 128 kbps stereo, 64 mono, CBR because a
  recording that may run for hours has to be able to say what it will cost
  before it starts.
- **`lameenc` and `mutagen` are ordinary PyPI wheels**, a 157 KB statically
  built LAME and a pure-Python tag library. That is the whole reason they were
  chosen over a bundled `ffmpeg.exe`: Amendment 17's conclusion is that
  nothing on the install path may be a new unsigned binary.
- **A minimum-clip guard has to measure signal, not file length.** With a 3 s
  hang time every file is at least 3 s long, so a file-length test can never
  discard anything. `MIN_SIGNAL_S` counts how long the *gate* was open, at
  half a second - shorter than the shortest thing anybody says, longer than a
  click.
- **The per-recording cap is enforced by `ReproRadio`, not by
  `RecordingLimits`.** Handing `max_seconds` to the recorder means the only
  way to tell "roll over to the next file" from "the disk is filling" is to
  compare message strings. The recorder's own stop now means exactly one thing
  and is always worth reporting.
- **RadioText is late at both ends, so the song file is written from a buffer
  running 25 s behind real time.** The boundary is placed backwards from the
  text change - to the last moment the sound changed between speech and music
  if there was one, and to a fixed 6 s lag if there was not. Writing in real
  time and trimming afterwards is not available: an MP3 is a stream of frames
  and there is no going back into one. The buffer is 45 s of stereo float,
  17 MB, and that is the price of being able to start a recording in the past.
- **A change of RadioText is not a change of song, and getting this wrong
  fails silently.** A great many stations alternate their slogan with the
  title every few seconds; treating each flip as a boundary produces nothing
  but eight-second fragments, all below the minimum song length, so the
  feature runs and never saves anything. A song is identified by its *tag* -
  the segment stays open while the same tag keeps returning, and closes when a
  different one arrives or the title has been gone for `TAG_GAP_S`.
- **Telling a slogan from a title cannot be done one string at a time, and two
  plausible rules are wrong.** "Seen three times before" refuses the third
  play of a real song, which is the copy the five-copies rule promised.
  "Came back quickly and its last stretch was short" brands the *song title*
  on an alternating station, because there its stretches are eight seconds
  too. What works is a **lifetime**: still turning up after longer than a song
  could last (15 min), and never once left up for as long as it takes to
  announce one (45 s). A slogan does both; a title can do neither.
- **A title is not enough to prove a song.** `Bobs Motors - Best Deals In
  Town` parses perfectly. The audio has to agree - `scan/voice.py`, reused
  unchanged from the monitor, reads a verdict off 0.8 s once a second and a
  segment is kept only if most of it measured as music. The two checks are
  independent, which is the point: an advertisement has to pass both and fails
  both.
- **The five-copies count is taken from the filesystem, not from the index.**
  Pruning a folder down to the best take is exactly what this feature expects
  somebody to do, and a count that did not notice would mean that song was
  never recorded again - which looks like the station simply not playing it.
- **`key_for` must collapse whitespace after stripping punctuation.** Dropping
  an apostrophe leaves a space where it was, so `Guns N' Roses` folded to two
  spaces where `Guns n Roses` folded to one - and each spelling would have got
  five copies of its own. Found by a test, not by reading.
- **The volume knob must not reach the file.** `AudioChain` is now `body` then
  `output`, and Repro-Radio taps `body` - after the AGC, before volume and
  mute - so an unattended session recorded at a whisper is not a folder of
  whispered files. The Record audio button still records `process`, because a
  manual recording is a record of a listening session.
- **The song file is opened lazily**, once a segment has lasted 20 s. Nothing
  is lost - the audio is in the buffer either way - and a station whose text
  fragments then writes no files at all rather than creating and deleting one
  every eight seconds. A song refused by the five-copies rule never touches
  the disk.
- **A gap in the audio is how a borrowed radio is noticed, and there is no
  call site for it.** A sweep, the aircraft screen and a monitor session all
  simply stop feeding `ReproRadio.feed`, so it treats more than `FEED_GAP_S`
  (2 s) of silence as an interruption and closes what was open, exactly as a
  retune does. That is not tidiness: the rolling buffer finds positions by
  *elapsed time*, so one left spanning an excursion would place a song
  boundary in audio from 1090 MHz. Two seconds is longer than a gain probe's
  340 ms and shorter than the briefest sweep.
- **The known limitation, stated rather than hidden.** On a station whose
  slogan *also* parses as an artist and a title, the first quarter of an hour
  produces fragments and may keep one wrongly-named file, because until the
  slogan has outlived a song there is no evidence separating them.
  `test_the_station_is_only_learnt_after_a_song_has_gone_by` asserts it.

Measured off 96.5 MHz on 2026-09-10, prompted by "Repro-Radio still doesn't
seem to be detecting songs very well. The RDS data seems to work pretty
well." It did: RDS was not the fault this time and the numbers below are why.
Twenty minutes of the station logged a second at a time - what the audio
sounded like beside what the station said it was playing - plus two runs of
the live feature.

- **A station hides its own title for a minute in the middle of every record,
  and `TAG_GAP_S` has to be set from that.** Every one of the five songs
  logged went title, slogan, *a sponsor's advertisement across the text
  field*, slogan, title again - `Accident? Boohoff Law. Better Off With
  Boohoff!` is not only a break, it runs over the top of a record that is
  still playing. The title was absent for **54, 54, 55, 60 and 54 seconds**
  each time. At 20 s this cut every song in two and saved both halves, so one
  play of `Rihanna - Diamonds` was written as copy 1 and copy 2 of the five
  that song is ever allowed. 90 s is half again the worst measured.
- **That is what the rolling buffer is sized by, and it costs 25 MB.** The
  boundary that ends a song goes where the title was last seen, so the writer
  must not have run past it - `WRITE_LAG_S` is `MAX_BACKUP_S` is `TAG_GAP_S`,
  and the buffer is that plus the lazy-open wait. 110 s of stereo float is
  42 MB against the old 45 s and 17 MB, and it is only allocated while song
  capture is on.
- **"The music has stopped" cannot end a song, and it was the other half of
  the same bug.** The old rule closed after 20 s *if* no music had been heard
  for 8 s. Over the same twenty minutes there were two stretches of **17
  seconds with no music reading at all** in the middle of records that never
  stopped playing, because `scan/voice.py` calls a lot of this station's
  output `data`. Music readings are now used to *place* a boundary and never
  to decide there should be one.
- **What ends a song early is somebody talking, and it needs a run rather
  than a share.** Speech share over a whole segment no longer separates the
  two: measured over whole song spans, `Ginuwine - Pony` read as speech
  **0.13** and a real break read **0.18**. But the gaps where a record was
  still playing measured 0.00, 0.00, 0.00, 0.02 and 0.13, so requiring **half
  the readings in the gap** to be speech puts a factor of three between them
  where the shares alone put 1.4.
- **`MAX_SPEECH_SHARE` at 0.10 was refusing real songs.** The 2026-08-31
  sample said songs read as speech 0.00-0.05 and breaks 0.18-0.25, with no
  overlap. Fresh air disagrees: `Green Day - Brain Stew` was thrown away on
  air at 0.11, and `Ginuwine - Pony` measured 0.13 over its whole span. 0.15
  is where it sits now, between 0.13 and 0.18, and **that is a floor and not
  a separator** - the text is what actually keeps advertisements out.
- **Whole-span shares, measured 2026-09-10:**

      Marcy Playground - Sex And Candy   music 0.78   voice 0.01
      Ginuwine - Pony                    music 0.31   voice 0.13
      West End Girls - Pet Shop Boys     music 0.42   voice 0.00
      Bullet With Butterfly Wings        music 0.71   voice 0.00
      Give Me One Reason                 music 0.53   voice 0.01
      a break, nothing named             music 0.34   voice 0.18

  `MIN_MUSIC_SHARE` at 0.25 clears all five with room; the break clears it
  too, which is the point of calling it a floor.
- **A song ends where its title stopped, not where the session did.** Closing
  a segment with no explicit boundary used to end it at *now*. With a
  ninety-second gap that can be ninety seconds of advertisement appended to
  the file - and it was enough to push a song over the speech threshold and
  have it deleted. `_ended_now` ends it at the last moment the title was up.
- **The result, on air.** Before: nine minutes, two songs saved - and one of
  those two was the *same play* written as copy 1 and copy 2 - with a real
  song refused for sounding 11% like talking. After: **fifteen minutes, five
  songs announced, four saved, one file each**, every one closed at the
  moment the next was announced. The two not kept were the record already
  playing when the probe started and the one still playing when it stopped,
  both correctly short of `MIN_SONG_S`.
- **The station writes about one record in four backwards**, and nothing in
  the string says which. `Slogan - Title - Artist` is the template - `Let Her
  Go - Passenger`, `Ready Or Not - Fugees`, `Eye Of The Tiger - Survivor`,
  `Wrong Way - Sublime` - but `Justin Timberlake / T.I. - My Love`, `Marcy
  Playground - Sex And Candy` and `Ginuwine - Pony` came the other way round
  out of the same playout on the same afternoon. 9 of 12 one way, 3 the
  other. `TextTracker`'s artist learner corrects it once an artist turns up
  with a second song and cannot before. This is a naming fault, not a
  segmentation one, and it is stated rather than guessed at.

Measured off air on 96.5 MHz on 2026-08-31, prompted by "the radio repo
feature doesn't seem to be separating songs". It does now: three songs in
seven minutes, one file each, no advertisement kept, against zero songs in
eight minutes before. Same rule as the other fact sections: don't re-derive
them.

- **RadioText is only worth reading once all of it has arrived, and this was
  the whole of the bug.** `RdsState.text` is the 64-character buffer as it
  stands, which is right for a display and poison for anything reading it as
  data: 96.5 assembles `96.5 Jack FM - The Real Slim Shady - Eminem` four
  characters at a time, and every state on the way - `96.5 k FM - The R`,
  `...The Real Slim`, `...Sha` - is a well-formed artist and title. The
  segmenter started a new song several times a second and finished none of
  them, which is a feature that appears to run and never saves anything.
  `RdsState.text_steady` is the gate and `_service_repro` hands over an empty
  string until it is true; the churn went from dozens of messages in four
  minutes to three.
- **A great many stations never toggle the A/B flag, so nothing clears the
  buffer.** A shorter message arriving over a longer one leaves the tail of
  the old one behind and the two read as one string - `Playing What We Want
  ........ Shady - Eminem` was read off air. Noticing that a segment carries
  something *different from what is already stored* is what stands in for the
  flag. Only a segment already had in this pass counts as news: on the first
  assembly of any message every segment differs from the spaces underneath
  it, and resetting on that clears the tally sixteen times running.
- **Reaching the last character written is not reaching the end of the
  message.** The buffer is spaces underneath, so the first four segments
  cover every character there is and read as a complete `96.5 Jack FM - T`.
  Something has to say there is no more coming: the carriage return, a whole
  pass of sixteen segments, or a segment arriving again with nothing new in
  it. All three are needed - a station that sends no terminator and stops
  short of segment 15 satisfies only the last.
- **The terminator has to be looked for in the bytes.** `_character` turns
  everything outside the printable range into a space, carriage return
  included, so searching the decoded string never matched. It had been dead
  code in `snapshot` since RDS shipped, with `.rstrip()` covering for it.
- **Reaching the last character has to be reaching *past* it, and that is
  what a lost block costs.** Measured off 96.5 MHz on 2026-09-10, where
  **15.2% of blocks arrive corrupt** (4422 ok, 792 bad over two minutes) and
  8% of RadioText groups lose one: `96.5 Jack FM - Brain Stew - Green Day` is
  37 characters, so it ends in segment 9, and the pass that lost segment 9
  left an unbroken run of exactly nine segments covering exactly the 36
  characters that had arrived. Every rule above said the message was whole,
  it was called steady for 2.2 s, and the song was filed under an artist
  called `Green Da`. A station sending no carriage return pads to the end of
  the field, so the segment a message ends in carries a space with it unless
  the message fills all 64 - which `run == 16` has already answered. So the
  run must cover *more* than the last character, not merely reach it.
- **Every occurrence of the separator splits, not just the first.** Splitting
  once gives an artist called `96.5 Jack FM` playing `The Real Slim Shady -
  Eminem` - a well-formed answer that is wrong about every song the station
  plays, and one no amount of confidence in the audio can catch. Fields that
  are the station naming itself are dropped and exactly two have to be left;
  three unrecognisable ones are refused rather than guessed at.
- **The dial position is the rule that pays for itself immediately.** A field
  carrying the frequency the receiver is tuned to is the station, no learning
  required, and it is how most US stations identify themselves. The learnt
  rule behind it - a value that keeps company with too many different songs -
  needs two songs, and needs a *share* as well as a count: after a second
  Eminem song, `Eminem` has two sets of companions exactly as the slogan
  does. What separates them is that the slogan is in nearly every message.
- **The station's own name has to be most of a field, not merely in it.** A
  program service name of JACK, MIX or KISS is a word, and a containment rule
  throws away `Jack Johnson` as the station.
- **Which half is the artist is the one thing the string cannot say, and the
  two message shapes answer it differently.** `A - B` with nothing set aside
  is `Artist - Title`, the near-universal convention. `Slogan - A - B` is a
  station *announcing what is on* rather than labelling a file, and reads the
  other way round - "on 96.5 Jack FM: Seven Nation Army, by the White
  Stripes". Every message measured on the station confirms it, and treating
  both shapes alike named every file on it backwards. It is a prior rather
  than a fact, so the learner can still overturn it: a station writing
  `Slogan - Artist - Title` is corrected the first time an artist comes round
  with a second song.
- **A song ends when the music stops, not when the title blinks.** A play of
  `Teenage Dirtbag` lost its own title for 32 seconds in the middle while the
  record kept playing; closing on `TAG_GAP_S` alone made two files out of one
  play and saved both, as copy 1 and copy 2. `TAG_LOST_S` is the backstop for
  a station that stops naming anything and never stops playing.
- **A boundary must never be further back than the file already reaches.**
  The writer runs `WRITE_LAG_S` behind and an MP3 cannot be rewound, so an
  older boundary silently appends whatever came next instead of trimming it.
- **The old `_sound_changed` fired on every one-second flicker.** Real
  broadcast music does not read as music every second - twenty-seven blips of
  `tone` or `data` inside one song - so "the last time the reading changed"
  places a boundary at random. The questions are "when did this music start"
  and "when did it stop", walked through the music readings alone with an
  eight-second tolerance.
- **Speech is what tells an advertisement from a song, and music share is
  not.** Measured over a quarter of an hour, five real songs and two real
  breaks: songs read as music **0.30-0.67** and as speech **0.00-0.05**; the
  breaks read as music **0.14 and 0.37** and as speech **0.18 and 0.25**. The
  music shares *overlap outright* - a rap record read as music less often
  than a news bulletin did, because `scan/voice.py` calls a drum machine
  `data` - so `MIN_MUSIC_SHARE` at 0.6 refused four of the five songs. The
  speech shares do not overlap at all. `MAX_SPEECH_SHARE` 0.10 sits between
  them with a factor of two either side; `MIN_MUSIC_SHARE` 0.25 stays as a
  floor rather than a test.
- **The first line of defence against an advertisement is the text, not the
  audio.** 96.5 sends `Accident? Boohoff Law. Better Off With Boohoff! -
  96.5 Jack FM` during one: the station field is dropped, one field is left,
  and no song is claimed at all. The audio checks are what catch the
  advertisement whose copy happens to parse.
- **The encoder must never be handed anything above 15 kHz.** Analog FM
  stereo is band-limited to 15 kHz by the standard - the 19 kHz pilot has to
  sit above the audio - so everything a demodulator produces above that is
  hiss the transmitter never sent, and hiss is the single most expensive
  thing a lossy encoder can be given: it looks like signal at every frequency
  and there is nothing to mask it behind. At 128 kbps the audible result was
  cymbals and reverb tails turning to a warble. `filters.LowPass` at 15 kHz
  ahead of the encoder measures flat to 14 kHz, -19 dB at 16-18 kHz and
  -50 dB above 19 kHz; `lameenc` exposes no lowpass setter, and LAME's own
  sits above the broadcast limit at every rate this uses.
- **The rate is then set by what the broadcast contains, not by taste.** An
  HD Radio hybrid simulcast carries its whole digital payload in about
  100 kbps of HDC and the local HD1 measured 92, so **160 kbps** of MP3 over
  a 15 kHz source is well clear of the thing being recorded. 20 kB a second,
  against the mono WAV recorder's 96.
- **Clip names are `RR-96.500MHz-0831143012-0831143145.mp3`** - month, day,
  hour, minute, second, two digits each, in **local** time. These are the one
  set of files a person reads a time off directly, and a recording made at
  eight in the evening that calls itself the next day cannot be matched to
  what they remember hearing. The year is in the file's own date. Two files
  landing on one name across a daylight-saving change are numbered by
  `_free_path`.
- **A recording is cut without a decoder, and the bit reservoir reaches two
  frames back, not one.** Measured 2026-09-15 on what `lameenc` writes at
  these rates: `main_data_begin` averages 475 bytes of a possible 511 against
  a main-data area of 444 bytes a frame in stereo and 267 in mono, so the
  first frame after any cut needs the two before it, and a decoder given
  neither mutes it. One frame in eight hundred reaches nowhere, so waiting for
  one is no use. `audio/cut.py` therefore begins every cut `LEAD_FRAMES` (two,
  48 ms) early, and the audio that was asked for decodes whole. A cut is
  otherwise the source's bytes between two frame boundaries - 480 bytes a
  frame in stereo and 288 in mono at 48 kHz, with no padding, so the tests
  check it by multiplication rather than by trusting the index. Indexing runs
  at about 2 ms per five thousand frames, a four-hour session in a quarter of
  a second.
- **`lameenc` writes no Xing or Info frame**, so a recording is frames from
  its first byte; the `LAME` string found in the first kilobyte is ancillary
  data inside a frame, not a header. The recorder's clock and the file's are
  offset by LAME's stated delay, 576 samples of its own and 529 of the
  decoder's, which nothing here can measure - that would take a decoder - and
  being wrong about it costs one frame.
- **An HD session has no RDS, and the notes were blank for a half hour
  because of it.** Measured 2026-09-16 on the first real recording the
  extractor was given: thirty minutes of 96.5 MHz, 1755 verdict lines, no
  `text`, no `station`, no song found. The HD Radio switch was on in the
  settings file, the station carries HD, and the 19-second clip taken just
  before it shows the moment: RadioText, station name, PI and genre blank
  in one instant at t=12.37 while the level stepped from -8.8 dB to
  -13.9 dB - nrsc5's audio replacing the analog path. There is no
  demodulator during an HD session (see the HD Radio facts), so there is no
  multiplex to read RDS from, and `_service_repro` knew that and skipped
  the RDS snapshot - but nothing gave it the digital signal's own metadata
  instead. **The digital signal's Program Service Data is the better
  source**, and is what the notes now carry (`song` events with `artist`,
  `title`, `album`; `source` on every station line): the fields arrive
  already apart and in order, so none of the field-order learning or the
  slogan lifetime that RadioText needs applies to them. Two things about
  them are reasoned, not measured, and are what the next HD recording
  should check: nrsc5 prints `Title:` and `Artist:` on separate lines, so
  the notes hold a title beside the previous song's artist for a moment
  and `extract.SETTLE_S` (3 s) treats a claim corrected that soon as one
  announcement; and a station with nothing playing may write its slogan
  into the title field, which `songtag.tagged` catches only where the
  station's name or dial position is in it, leaving the rest to the
  music-share test as before. The recording's level through the HD path
  also reads about 4-5 dB below the analog one in the `v` lines (-13 dB
  against -9 dB over a half hour each), which is the step above and not a
  fault.
- **What has not been seen yet.** A station that writes `Artist - Title`
  after its own slogan, which is the case the order learner exists for; a
  station whose slogan carries no dial position, where recognising it costs
  two songs; and any HD station's Program Service Data at all through the
  recorder.

## HF and sample-rate facts

Measured off air on this machine on 2026-08-27, prompted by "no audio on the
AM band". Same rule as the other fact sections: don't re-derive them.

- **A 2.4 MHz window on the AM band is the bug, not the antenna.** The V4's
  SA612 upconverter leaks its local oscillator at 0 Hz on the dial. Tuned to
  710 kHz the window spans -490 to +1910 kHz, so the leak is *inside* it at
  **-15 dBFS, 65 dB above the noise floor**. `choose_gain` correctly drops to
  1.4 dB to keep the 8-bit ADC out of the rails, and the wanted station goes
  down with it. Max gain is worse, not better: the leak clips and KIRO's SNR
  falls from 8.6 to 3.3 dB.
- **The cure is a narrower window, and it is worth ~35 dB of audio.** At
  240 kS/s the leak is outside the window entirely, gain rises to 28-37 dB,
  and demodulated audio went from -64.6 to -28.7 dBFS on 710 kHz and -56.0 to
  -24.1 dBFS on 1000 kHz. `frontend.safe_sample_rate` is the guard; it only
  ever narrows, and the band plan's `sample_rate_hz` is where a band states a
  preference. Only rates that are both legal for the RTL2832U and a whole
  multiple of 48 kHz exist - see `SUPPORTED_SAMPLE_RATES`.
- **Block sizes must be defined in time, not bytes.** 128 KB is 27 ms at
  2.4 MS/s but **273 ms at 240 kS/s**, longer than the whole 150 ms jitter
  buffer, so every read arrived after the sink had run dry. `read_bytes_for`
  and `dsp_block_bytes_for` both derive from a duration and reproduce the
  measured 128 KB / 64 KB exactly at 2.4 MS/s.
- **A block can be smaller than one FFT frame.** At 240 kS/s a DSP block is
  3072 samples against a 4096-point FFT, so `Spectrum.process` returned empty
  and *the spectrum silently stopped updating* while audio carried on
  perfectly. The engine carries the remainder between blocks.
- **A rate change costs the audio buffer.** The ring is emptied, so the sink
  starves for as long as it takes to refill - 25 underruns for one hop from FM
  to AM. The sink is stopped and restarted across the change for the same
  reason `_begin_scan` does it: an underrun count full of expected underruns
  reports nothing.
- **The tune offset eats into the trusted window, and it matters at low
  rates.** The tuner sits 37 kHz off each tile centre, so a tile's lower edge
  is 37 kHz further out than its width suggests. At 2.4 MS/s that is 1.5% of
  the window and never binds; at 240 kS/s it is 15%, and the bottom 19 kHz of
  every tile was measured and then discarded for being outside `EDGE_GUARD`.
  **KIRO on 710 kHz landed exactly in that sliver and was missing from a scan
  of its own band.** `sweeper.usable_span` now takes the smaller of the two
  limits; FM broadcast is still 12 steps.
- **A steady carrier means opposite things in different bands.** An AM
  broadcaster radiates its carrier continuously and only the sidebands follow
  the programme, so a 50 ms dwell between words measures the carrier alone -
  which had the scanner reporting every Seattle AM station as "Unmodulated
  carrier". On the airband a channel is silent unless someone is speaking, so
  a steady carrier there really is interference. Hence `Band.continuous`:
  same measurement, opposite meaning, and only the band can tell them apart.
- **Timings:** AM broadcast 530-1700 kHz at 240 kS/s is **9 steps**, three
  passes in **4.9 s**, and finds ~23 stations indoors.

## Gain and tuning-range facts

Measured off air on this machine on 2026-08-27, prompted by "I cranked the RF
gain way up and now I can hear AM, but it's static-y" and "tuning below
0.5 MHz crashes the whole program". Same rule as the other fact sections:
don't re-derive them.

- **Gain was chosen once, in `Engine.start`, for whichever band the app
  opened on.** That is the FM band, the loudest thing the dongle ever sees,
  so the probe stepped down to **8-12 dB** - and tuning to the AM band kept
  it. Measured at 710 kHz, 240 kS/s: audio came out at **-59.8 dBFS** on the
  FM-band gain, **-48.3 dBFS** at the 20 dB a user reaches for by hand, and
  **-34.9 dBFS** at the 33.8 dB the probe picks for that band. Nothing was
  clipping at any of the three; it was simply 25 dB of signal left on the
  table. `Engine.auto_gain()` now re-measures on a band change, on a window
  change, and on arriving from a scan.
- **A gain probe is the one thing on the reader thread long enough to
  starve the audio.** It reads twice per gain setting, and on a strong band
  it walks most of the R828D's 29-entry table: **~340 ms with no capture, or
  twice the jitter buffer.** `_run` parks the sink whenever `_gain_pending`
  is set, the same reasoning as `_begin_scan` - expected underruns in the
  count are what stop it reporting real faults. With this, a scan, a card
  click, a hop to 710 kHz and a hop back measured **0 underruns end to end**;
  without it, 79.
- **The probe size is the 2.4 MS/s latent bug again.** 32 KB is 6.8 ms at
  2.4 MS/s and 137 ms at 240 kS/s, which across 29 settings is a four-second
  freeze. `frontend.probe_bytes_for` derives it from a duration and
  reproduces the measured 32 KB exactly at the full rate.
- **De-duplicate the probe.** A band change asks for one and the window
  change it triggers asks again; two back-to-back probes cost 23 underruns
  on a single hop to AM. `Engine._gain_pending` collapses them, and must
  clear in a `finally` or one failed probe wedges every later one.
- **Click-to-tune could ask for a frequency the dongle cannot reach.** At the
  bottom of the AM band the window legitimately extends below 500 kHz, so a
  click on the left of the plot sent 400 kHz to the radio. The digit tuner
  clamps; `_tune_from_display` was passing its own unclamped value straight
  past it. `frontend.safe_center_hz` is the guard, applied in `Engine.tune`
  because that is the one choke point every tuning path goes through.
- **A device command that raised anything but `RtlSdrError` killed the reader
  thread, silently.** `Device.center_freq` raises `ValueError` out of range,
  `_drain_commands` did not catch it, and the thread unwound leaving
  `errors` at 0 and `last_error` at None - so the app went deaf with a frozen
  display and nothing upstream could tell why. It now catches every
  exception: a rejected command is a diagnosable condition, never a reason to
  stop pumping samples.

## Scanning facts

Measured off air on this machine on 2026-08-27, with the antenna **indoors,
about three feet from an exterior wall**. That environment matters for
interpreting several of these. Same rule as the other fact sections: don't
re-derive them.

- **Per-frame DC removal must subtract the *window-weighted* mean.** Taking
  the plain mean nulls the unwindowed sum, not bin 0, and a strong signal off
  centre leaks into that mean - so removing it writes the leakage back as a
  real three-bin spike at DC, measured **25 dB above the noise floor** with one
  FM station 37 kHz away. The scanner duly reported it as a signal. This was a
  Phase 1 defect in `dsp/psd.py` that only showed up once something was
  searching the spectrum rather than looking at it.
- **The sweep parks the tuner 37 kHz off each tile centre.** DC removal blanks
  the centre bin, and the 25% step overlap does *not* rescue whatever is there:
  a signal at one step's centre is 1.8 MHz from its neighbours, outside their
  2.4 MHz windows entirely. The offset keeps the dead bin off every raster in
  the band plan (5, 10, 12.5, 25, 200 kHz).
- **The persistence gate's match tolerance has to be a few kHz, not tens.**
  At 586 Hz per bin, 25 kHz is an 85-bin window: in a quiet band most noise
  peaks find a partner near where some other one landed last pass, and the gate
  passes nearly everything. Tightening it to 4 kHz took an FM scan from 43
  entries to 36 with no real station lost. It is a *different* number from the
  merge tolerance used across overlapping steps, which stays at 25 kHz.
- **Spectral flatness cannot tell analog FM from digital.** Real FM carrying
  music measures 0.7-0.9, indistinguishable from OFDM. Only *synthetic*
  tone-modulated FM measures 0.45, which is what made 0.6 look like a safe
  threshold and had the app calling most of the local dial digital. Flatness is
  now used only where nothing is allocated. What actually identifies a digital
  signal in a known band is *where* the flat energy sits - the HD sideband test.
- **A 50 ms dwell measures instantaneous width, not occupied bandwidth.** An FM
  station caught between phrases collapses to a bare carrier: 98.1 MHz measured
  **11 kHz wide at 51 dB SNR**. Occupied bandwidth is bounded from below by
  modulation but not from above, so the sweeper keeps the *widest* view of each
  channel across passes. That also separates a real station from a spur, since
  a station widens when somebody talks and a spur never does.
- **Where a band's channels start is per-band data.** Deriving it as "half a
  raster in from the band edge" is right for FM broadcast and wrong for most of
  the rest: it put the NOAA station on 162.550 MHz on screen as 162.537. NOAA
  starts at the band edge, US FM at 88.1, US AM at 540 kHz with the band edge
  10 kHz below it. Hence `raster_base_hz`.
- **The best-view cache is keyed on the channel alone, never on channel plus
  label.** One transmitter classifies differently from pass to pass, and
  keying on both put 90.3 MHz on screen twice - once correctly, once as
  interference.
- **`Engine.scanning` reports what was *asked for*, not what the DSP thread has
  got round to.** Starting a scan queues a command, and a view polling at 20 Hz
  sees "not scanning" in the gap and concludes the sweep already finished.
- **An indoor aerial fills the airband with stable narrow carriers.** 83 of
  them, 2 kHz wide, 18-31 dB SNR, surviving every persistence pass - switching
  supplies and the dongle's own clock, not aircraft. They are real RF and the
  app reports them, but as "Unmodulated carrier", not as the band's traffic.
  A bare carrier far narrower than its channel is classified by shape even when
  the allocation is known.
- **Timings:** FM broadcast 88-108 MHz is **12 steps**, three passes in
  **5.1 s**. Weather Radio (150 kHz) is one step, 0.7 s. Nothing is reported
  until pass two completes, so a list appears about two thirds of the way in.
- **A sweep must take nothing from the band it was listening to.** Two things
  did. `start_scan` fell back to the *current* window when a band stated no
  preference, so scanning AM (240 kHz) and then listening to a station in it
  left FM broadcast planned at **141 steps instead of 12** - through a window
  narrower than one 200 kHz FM station, so every width and shape it measured
  was wrong as well as twelve times slower. The band's `sample_rate_hz`, or
  the 2.4 MS/s default, is the only input; `safe_sample_rate` still narrows it
  where the window would reach 0 Hz. Reproduced from the GUI in six clicks:
  scan AM, listen, back to Discover, FM Radio, Scan.
- **Gain was the second half of the same leak, and there is no probe anywhere
  in the sweep path.** A scan retunes 20 MHz away and keeps whatever the last
  station needed: arriving from AM that is ~34 dB into a band `choose_gain`
  measures at 8-12 dB, and a clipped 8-bit front end manufactures spurs the
  detector reports as stations. `_probe_scan_gain` measures at the *first
  step's* frequency - not through `auto_gain`, which probes wherever the tuner
  is parked and de-duplicates against `_gain_pending` - and `_end_scan`
  re-measures once for the frequency it returns to. The sizes above are from
  the existing gain measurements in this file; the sweep-time effect has not
  been re-measured off air.

## SDR# parity facts

Measured on this machine on 2026-08-28, while building Phase 3. Same rule as
the other fact sections: don't re-derive them.

- **The volume control and the limiter had to move out of the demodulator.**
  An AGC placed behind a fixed attenuator spends its range undoing it, and one
  behind a limiter cannot recover what the limiter already flattened. So the
  engine builds every demodulator at `volume=1.0` with `clip=False` and
  `dsp/chain.AudioChain` owns the tail of the path: noise reduction, the audio
  band-pass, the AGC, then volume, then the clip. `listen.py` still uses the
  demodulator's own volume, which is why the flag exists rather than the
  behaviour simply being removed.
- **IF noise reduction belongs after the channel filter, not on the raw
  stream.** Measured at **33% of one core** on the full 2.4 MS/s window against
  **~3%** at a 240 kHz IF, and the cost barely moves with FFT size because it
  is per-sample work, not per-transform. It is also the right answer
  acoustically: noise outside the channel is about to be discarded anyway.
  `Demodulator._front` is the hook, and it carries the remainder - an
  overlap-add stage returns whole hops, and the audio decimator after it
  insists on a multiple of its own factor.
- **Every noise-reduction time constant has to be stated in real time.** The
  frame rate is 187 per second at 48 kHz and 9,375 at 2.4 MS/s, so a "per
  frame" rise rate is fifty times faster on the wide window and the noise
  tracker simply follows the signal, reducing nothing. This is the
  2.4 MS/s-sizing bug again in a new place.
- **Spectral subtraction removes a steady tone, because a steady tone is
  indistinguishable from a noise floor.** On gated speech-like audio it cuts
  hiss by 4-6 dB and costs the speech 0.15 dB; on a permanently steady tone it
  removes the tone. That makes it wrong for CW and it is why the calibration
  assistant does not use it.
- **A noise blanker must detect and suppress at different levels.** Clipping to
  the same threshold that detected leaves the impulse at several times the
  signal around it, and makes the blanking window pointless - by definition no
  other sample in it crossed the threshold. Detect above `threshold x average`,
  suppress down to the average.
- **The blanker's running average must be seeded from the first block.**
  Starting it at zero made every sample of the first millisecond look like an
  impulse: **77 samples of real signal blanked** before the filter had climbed
  to the signal.
- **CPU, measured per second of radio:** noise blanker 19 ms (1.9% of a core)
  at 2.4 MS/s, frequency shifter 59 ms, DC removal plus IQ balance 64 ms,
  audio noise reduction 4.7 ms per second of audio. All are opt-in and all
  short-circuit to a single boolean test when off.
- **The V4 barely needs IQ correction.** Measured off air: **+0.07 degrees and
  +0.02 dB** of quadrature imbalance, and a DC offset of 0.004. The correction
  is worth shipping because a recording or another dongle may need it, not
  because this one does.
- **Raw IQ is 4.8 MB per second** at 2.4 MS/s - 17 GB an hour - so a recording
  size cap and a disk-space guard are not theoretical. It is written from the
  ring buffer, ahead of every correction, because a capture is meant to be
  replayable through software that does not exist yet.
- **`rtlsdr_set_dithering` is still not exported**, so the dithering control
  on the SDR# parity list cannot ship on this driver. The rest of that list
  ships; the few small gaps and the paths that could not be tested against
  real air are itemised under Phase 3 in docs/PLAN.md.
- **Parking the audio sink used to cost 150 ms of latency every time.**
  `AudioSink.stop` left the queue in place and `start` primed a fresh target
  buffer on top of it, so one gain probe took the buffer from **190 ms to
  369 ms** and it never came back; a few probes later it sat against the
  400 ms cap discarding blocks. `stop` now flushes, unconditionally - including
  when no stream is open, so a caller cannot end up with a primed buffer it
  believes it discarded. Latency now stays at 190-220 ms across probes, rate
  changes and sweeps, with no dropped blocks.

## PPM calibration facts

Measured off air on 2026-08-28. These decide whether the feature is useful or
actively misleading, and none of them were obvious beforehand.

- **A wideband FM broadcast station is a useless calibration reference.** Its
  energy is spread over 150 kHz by the modulation and the strongest bin wanders
  with the programme: six consecutive readings at 94.9 MHz had a standard
  deviation of **1814 Hz**, which is 19 ppm of random number. The same six on
  NOAA weather radio at 162.55 MHz spread by **11.5 Hz** - 0.07 ppm. So
  `calibrate()` measures the capture in four segments, reports the median, and
  **refuses to answer at all** when they disagree by more than 1 ppm of the
  carrier. The dialog asks for a weather-radio or AM broadcast carrier and
  says explicitly that an FM music station will not work.
- **The sign was checked on hardware, not reasoned about**, because it depends
  on librtlsdr's internals. Forcing +50 ppm at 162.55 MHz moved the measured
  offset by **+8246 Hz** against the +8128 Hz that +50 ppm of that frequency
  comes to, so `offset(ppm) = offset(0) + ppm * carrier * 1e-6`: raising the
  correction moves the carrier *up* the window. Planting +20 ppm and -15 ppm
  and running the assistant recovered to within 35 Hz in one step from both
  directions.
- **The correction only takes effect on the next retune**, so `set_ppm`
  reprograms the centre frequency straight afterwards. Without that the
  calibration appears to do nothing until the user moves the dial.
- **This dongle is already accurate to 0.24 ppm**, which is the V4's TCXO
  doing its job. The assistant correctly reports 0 ppm on it. Expect the
  feature to matter for V3s and clones rather than here.
- **Peak strength is measured in the transform, not the time domain.** There is
  about 39 dB of processing gain in a 16,384-point transform, so a carrier
  30 dB *below* the noise still measures exactly. The trust threshold is
  therefore set against bare noise, which peaks 4.0-4.8 dB above its own
  median, rather than against any signal-to-noise ratio.

## RDS facts

Measured off air on this machine on 2026-08-28, same rule as the other fact
sections: don't re-derive them. Full reasoning in **Amendment 7** of
docs/PLAN.md.

- **The multiplex arrives 98 ppm off nominal, not 0.24 ppm.** The dongle's
  TCXO is that good, but what reaches `decode/rds.py` is the *station's*
  baseband resampled by the *dongle's* clock, and the ratio measured 98 ppm
  on three local stations. That is 5.6 Hz on the 57 kHz subcarrier - 28
  degrees of constellation rotation across one DSP block - and a whole
  symbol of timing slip every eight seconds. Tracking phase alone left 21%
  of blocks failing their checkword and, tellingly, got *worse* the larger
  the DSP block; tracking a rate as well took the same three stations to
  **0.97, 0.94 and 0.71**. Assuming a clock is accurate because the datasheet
  says so is the mistake here.
- **An early-late timing detector does not work on biphase.** A biphase
  symbol correlates almost as strongly against its own inverse half a symbol
  away, so the loop has two places to sit and only one is right. Reading the
  matched filter at sixteen positions across the symbol and taking the
  largest has one maximum by construction; the peak stands out by a factor of
  four to seven even over the sixteen symbols one block holds.
- **A station's eight-character name is not necessarily its name.** American
  stations scroll song titles through it. 94.9 read " on KUOW" and "NPR's He"
  in alternate frames, so confirming each character separately - which sounds
  equivalent - produced "ren KUow". Frames are accepted whole, in order, and
  the name is only trusted as a name when two arrive identical; otherwise the
  callsign is the better answer.
- **The PI code needs confirming too.** A corrupt block passes its checkword
  about once in a thousand, which over a minute of a weak station is a near
  certainty - one of them labelled 102.5 MHz with a Los Angeles callsign.
- **The callsign arithmetic is right, and a station can still contradict it.**
  KUOW (0x4652) and KING (0x2678) both decode correctly. 102.5 MHz transmits
  0x137A, which is KBIG, exactly 0x4000 away from the code its own callsign
  implies. That is the station's data, not our arithmetic; codes outside the
  two arithmetic ranges get no callsign at all rather than a guess.
- **The whole decoder costs 2.4% of a core** and only runs on broadcast FM
  with a channel filter wide enough to still contain the subcarrier, so it is
  on by default.
- **The multiplex only exists between the discriminator and the de-emphasis.**
  `_FmBase.mpx_sink` is the tap. Anywhere later, the audio filter has already
  removed everything above 15 kHz, subcarriers included.
- **RadioText is a 64-character buffer, so a new message has to blank it and
  not only reset the tally.** Found on 2026-09-10 from a report that
  Repro-Radio stopped naming songs after the first one. A station alternating
  a slogan with its titles writes the shorter message over the longer one and
  leaves the old tail behind: `Playing What We Want on 96.5 Jack FM` followed
  by `Beck - Loser` read as `Beck - Loser We Want on 96.5 Jack FM`.
  `_settled` measures the run of segments that has arrived against the last
  character anybody wrote, so that tail makes every shorter message look
  permanently half-built - never steady, never handed to the song segmenter.
  Where the slogan is the longer of the two, which is usual, **no song is ever
  recognised at all**. `RdsDecoder._replacing` blanks everything outside the
  segment that carried the news, which fixes the displayed text as well.
  Nothing caught it because the decoder's own tests fed whole 16-segment
  messages, which pad the tail away, and `audio/repro.py`'s tests were handed
  RadioText as a string - the join between the two was the only place the
  fault could live. `tests/test_repro.py`'s `Transmitter` now covers it.

## FM stereo facts

Measured on this machine on 2026-08-28. Same rule as the other fact sections:
don't re-derive them. Full reasoning in **Amendment 8** of docs/PLAN.md.

- **The 38 kHz subcarrier is suppressed, so a phase error deletes the
  difference channel rather than distorting it.** What comes back is scaled
  by the cosine of the error, so 90 degrees out is a clean mono broadcast
  with nothing to notice. `dsp/stereo.py` squares an *analytic* pilot - a
  complex bandpass keeps only positive frequencies, so squaring doubles the
  frequency and carries the phase with it. No oscillator, no loop to tune.
- **The sign of that square is not a detail.** A sine's analytic form is
  `-j.e^{jwt}`, so squaring gives `-e^{2jwt}` and the imaginary part is
  `-sin(2wt)`. Left in, every broadcast plays with its channels swapped -
  and that measures as *perfect* separation on any test that only asks how
  different the two channels are.
- **The pilot filter's group delay is a phase error, not a delay.** 289 taps
  at 240 kHz is 144 samples, which is eleven cycles at 19 kHz. The multiplex
  is held back by exactly that much, which is why `StereoDecoder.process`
  returns the **sum as well as** the difference: a caller using its own
  undelayed sum would put the two ears 0.6 ms apart. That is the structural
  difference from the RDS receiver, which is a passive tap.
- **A mono station is not silent at 19 kHz, it is noisy there.** Detection is
  the ratio of the pilot band to a guard band at 16.8 kHz - above the audio,
  below the pilot, allocated on no station. Five local stations measured
  13.8-27.6 dB; a mono broadcast measures about 0. The threshold is not
  delicate.
- **Whether the difference channel is programme or noise is a question of
  shape, not level.** 88.5 MHz reads L-R only 0.2 dB below L+R with the
  channels uncorrelated, which is either very wide stereo or noise. The
  difference channel's roll-off between 0.3-3 kHz and 8-15 kHz settles it:
  27.5 dB against the sum's 24.8 dB means programme. The weakest station
  tried, 96.5, reads 18.6 against 24.3 - noise starting to show, and the
  station a stereo blend would eventually be for.
- **Audio is now mono `(frames,)` or stereo `(frames, 2)` everywhere past
  the demodulator.** `lfilter` defaults to the trailing axis, which on a
  stereo block filters the left channel against the right; and two
  independent AGCs are a stereo image that wanders. Every stage takes a
  frame axis and shares one control signal across channels.
- **`AudioSink` opens two channels whatever the radio is doing** and conforms
  each block on the way in. The pilot comes and goes several times a minute
  on a marginal station, and reopening the stream at each transition would
  put a gap in the audio every time.
- **Spectral noise reduction is the one stage that mixes down**, because two
  independent noise estimates pull the image apart. `AudioChain.keeps_stereo`
  reports it, and the badge is lit from what reached the sound card rather
  than from the pilot - so switching it on visibly turns stereo off instead
  of leaving a badge that quietly stopped being true.
- **The whole decoder costs 2.0% of a core** (20 ms per second of radio at
  2.4 MS/s, against the demodulator's 63 ms), and is on by default.

Measured on 2026-08-29, adding the blend. Same rule.

- **The difference channel is 15.4 dB noisier than the sum, at every signal
  level that decodes at all.** FM noise rises as the square of the audio
  frequency and L-R sits at 23-53 kHz, so the penalty is a property of the
  band rather than of the station: measured through the real demodulator it
  was 15.2-15.5 dB from a clean carrier all the way down to the FM
  threshold. That is why a fringe station is *louder* in stereo and why the
  fade is worth having; it is also why the blend cannot be decided by
  comparing the two channels' noise, which always gives the same answer.
- **The pilot margin is a usable proxy for it, and the guard band is what
  makes it one.** Pilot-to-guard tracked the carrier-to-noise ratio within a
  couple of dB over a 27 dB sweep, because a 10% pilot is a fixed reference
  and the guard band immediately below it is the noise the difference
  channel is about to be built from. `BLEND_FULL_DB` 20 and `BLEND_MONO_DB`
  11 come from that sweep: at 20 dB of margin the difference channel carries
  ~12 dB of signal-to-noise, and by 11 dB it carries none.
- **Asymmetric smoothing on a noisy estimate biases the answer, and this was
  the bug.** The first version rode the margin down fast and back slowly -
  the audio AGC's asymmetry, which is right there and wrong here. A per-block
  margin swings several dB whatever the signal, so a fast fall parks the
  blend at the dips: a clean synthetic broadcast measured **blend 0.70 and
  12 dB of separation** when it should have measured 1.00 and 33 dB.
  Averaging the two powers symmetrically over `MARGIN_TAU_S` first, and
  reading the blend straight off the smoothed margin, gives 1.00 and 33.7 dB.
  A real collapse does not need the fast path anyway: the lock's own
  hysteresis drops the difference channel outright.
- **A weight that steps between blocks is a click, once per block.** The
  weight is a ramp across the block from the previous value to the new one,
  and it short-circuits to the scalar 1.0 when both ends are 1.0 - which is
  every block of a strong station, so the blend costs nothing where it is not
  wanted. Blending measured **1.5 ms per second of radio** on top of the
  decoder's 13.5.
- **The guard band was measuring the programme, not the noise.** Measured on
  air at 107.7 MHz on 2026-09-09. "The audio stops at 15 kHz" is true of the
  audio and false of the spectrum: a broadcast processor's lowpass rolls off
  at a measured **10.4 dB/kHz**, so a strong local station puts real energy
  into 15-17 kHz. Decomposing the original 16.8 kHz +/- 1200 guard band
  against a 40 s capture of that station, its power came **72% from the
  station's own audio, 14% from the 19 kHz pilot** leaking through 288 taps'
  worth of skirt (the filter is only -34 dB at 1 kHz outside its band), and
  **14% from noise**. The margin is a signal-to-noise estimate whose noise
  term was mostly programme.
- **What that sounded like was the audio stuttering on music and nowhere
  else.** The contamination moves with the programme, so loud bright music
  pushed the margin down and speech left it alone. On the same station the
  margin read **17.1-21.5 dB against a true 23.8-27.4**, which parks a strong
  local station part-way down the 11-20 dB blend ramp instead of pinned at
  the top of it, and then walks it up and down several times a second: blend
  wandering **0.44 to 1.00**, with the lock itself flipping 6 times in 90 s.
  Centre-panned speech barely changes when L-R is faded, so commercials
  sounded fine and music wobbled. **A synthetic transmitter made of tones has
  no skirt**, which is exactly why every test passed.
- **The guard belongs at 17.6 kHz +/- 600, and it needs 576 taps to get
  there.** Narrower and higher clears the skirt below while staying clear of
  the pilot above: 98% of what it measures on that same capture is noise. The
  tap count is not optional - at 288 taps this band reads **92% pilot
  leakage** and is worse than useless. It is deliberately *not* placed in the
  similar-looking gap at 20-22 kHz above the pilot, because the difference
  channel's own skirt reaches down into it and would make the noise estimate
  fall when there is a lot of stereo content - the same bug facing the other
  way. On air the blend now sits flat at 1.00 with no lock flips.
- **Two bands of different widths compare densities, not powers.** White noise
  puts twice as much through the pilot filter as through a guard half as
  wide, which would read as 3 dB of pilot on a station that has none - a
  third of `LOCK_DB` given away. Scaling the guard by the ratio of the two
  filters' noise bandwidths (the sum of their squared taps) puts a
  pilot-less station back at **0.27 dB**. It also keeps the calibration:
  re-running the sweep below against the moved guard gives **BLEND_FULL_DB
  20.0 and BLEND_MONO_DB 10.8**, against the 20 and 11 already shipped, so
  the thresholds did not move - only the contamination went.
- **That sweep reproduces, and it is how these two constants were set.** A
  synthetic stereo broadcast, L a 700 Hz tone and R silent so the difference
  channel *is* the tone, FM-modulated at 2.4 MS/s, buried in noise at a range
  of levels and put through the real demodulator; the margin is read off
  against the recovered difference channel's own SNR. Against the *old* guard
  it returns **19.7 dB at 12 dB of difference-channel SNR and 11.5 dB at
  0 dB** - the shipped 20 and 11, which is what makes the harness trustworthy
  before it is used to check the new numbers.
- **Fully blended has to be reported as mono.** At blend 0 the two channels
  are identical, and a lit STEREO badge over them is the receiver claiming
  something it is not doing - so the difference is returned as `None`, the
  same answer as no pilot at all, and the audio goes back to one channel.
  The station is still *locked*; that is a different question and it stays
  answered honestly in `pilot_db`.

## ADS-B facts

Measured on this machine on 2026-08-28, against synthetic Mode S bursts. Same
rule as the other fact sections: don't re-derive them. The decoder ships but
has **not yet been run against real aircraft** - see the note at the end.

- **A Mode S pulse is 1.2 samples long at 2.4 MS/s, and that one number
  decides the whole design.** A pulse can contain exactly one sample, so
  reading single samples reads a triangle that interpolation invented: at some
  arrival phases the read for a bit's first half lands on the skirt of a pulse
  belonging to its second, and the bit comes out inverted. Every read is
  therefore the *energy* in a half-microsecond window, taken as the difference
  of a running sum at two fractional positions - which also makes a whole
  112-bit message two strided slices off one `np.interp`.
- **A running sum is biased half a sample late, and half a sample is
  0.21 us - most of a pulse.** `total[i]` is the sum of everything *before*
  sample i, while a sample stands for the interval around its own instant.
  Left uncorrected the bias moved a pulse's whole energy into the wrong half
  of its bit; correcting it is one `+ 0.5` and it is not optional.
- **Alignment cannot be solved by a finer grid; it is solved by the
  checkword.** The preamble search places a burst to within a quarter of a
  microsecond, and at 2.4 MS/s that is not close enough to be sure which half
  of a bit a pulse's single sample belongs to. The marginal arrival phases are
  **a quarter of all of them**, not a rare corner - a fixed test at one phase
  passes and the decoder still fails on air. Slicing at nine sub-step offsets
  and accepting the first that passes CRC took a sweep of 282 arrival phases
  from **139/282 to 282/282**. A wrong offset passes at one in sixteen
  million, so this costs nothing in confidence.
- **`np.interp` beats indexing the running sum directly, by three times.**
  The obvious guess is the other way round - the sample grid is 0, 1, 2, ...
  so a binary search per query looks like waste - but the hand-written gather
  measured 30 ms per second of radio against `np.interp`'s 8.9. Caching the
  two index arrays across blocks matters as much as the interpolation itself.
- **The candidate search is two stages because the second is the expensive
  one.** A threshold against the block's own noise floor leaves a fraction of
  a percent of the steps in a quiet band; the pulse-and-gap pattern then runs
  on those by fancy indexing. A dozen full-length array passes instead was the
  difference between 5% of a core and 20%.
- **Cost: 56 ms per second of radio on a quiet band, 67 ms with 120 messages
  a second in it** - 5.6% of a core at 2.4 MS/s, against the WFM
  demodulator's 63 ms. Decoded 119 of 120 synthetic messages with zero bad
  frames.
- **A mismatched CPR pair can resolve to a place off the globe.** The zone
  arithmetic runs from -90 to 270, so two frames that do not belong together
  produced latitudes of 106 and 233 degrees. Those are rejected. A mismatched
  pair can equally resolve to a perfectly ordinary *wrong* place, which
  nothing in the arithmetic can catch - the ten-second pairing window is the
  real defence, and it is there because a jet moves 4 km between frames.
- **An airborne frame and a surface frame are not a pair, and this is the
  version of the above that actually happened.** A surface frame divides the
  globe into 90 degrees of latitude where an airborne one uses 360, so
  pairing one of each applies the wrong span to half the arithmetic - and
  aircraft on approach send both within seconds. Found off air on 2026-08-28
  on the first real sky: an aircraft near Boeing Field displayed at **57
  degrees east with its latitude still correct**, which is exactly the
  ordinary-looking wrong answer nothing downstream can catch. Each stored
  half now carries the kind of frame it came from and only matching halves
  pair; `_cpr_local` covers the gap while a landing aircraft's two halves
  disagree.
- **Altitude above 50,000 ft is not decoded.** The Q bit selects Gillham
  coding there, and returning nothing is better than returning a number with
  no way to check it against real air. Same rule as the classifier's "Unknown
  signal".
- **Velocity subtypes 3 and 4 are left alone.** They report airspeed and
  heading, not velocity over the ground, and writing one into a field labelled
  "ground speed" would be a quiet lie.
- **Heard off air on 2026-08-28, indoors, on the stock aerial**, which was the
  first time any of the above met a real sky. Six aircraft in 70 seconds at
  **~800 messages a minute**, 248 positions, with callsigns, altitudes, speeds
  and tracks all plausible for the Seattle approach - and **0 audio underruns
  and 0 ring overruns** across the whole excursion and back.
- **Bad frames outnumber good ones about two to one** (2,013 against 913 in
  that session) and that is the design working, not messages being lost. The
  candidate gate deliberately passes anything shaped vaguely like a preamble
  and lets the checkword do the rejecting; the count is noise being tried, not
  aircraft being missed. It is shown only at Expert for that reason.
- **Messages arrive between -3 and -24 dBFS**, which is what the four strength
  bars are spread across. A scale topping out at -20 showed four bars for
  every aircraft in view and said nothing about which was overhead.
- **1090 MHz asks for 49.6 dB of gain against the FM band's 20-33 dB.** Nearly
  30 dB apart, on the same aerial, minutes apart - the clearest measurement yet
  of why gain belongs to the band rather than to the session.

Measured on 2026-08-29, adding the map. Same rule.

- **The receiver does not know where it is, and nothing in ADS-B tells it.**
  So there is no home position to draw range rings from and no natural
  centre. The map frames itself on the aircraft it has heard and states the
  scale in nautical miles - which needs no configuration and is honest,
  where a map centred on a guess would not be. A home position remains the
  obvious next addition, and would improve `_cpr_local` as well as the
  picture. What the coastline does instead is make that self-made frame
  *legible*: the difference between six dots in a rectangle and six aircraft
  over a city you recognise.
- **A single aircraft has no extent, so a map fitted to it has no scale.**
  Fitting to the bounding box works for two or more and divides by
  approximately zero for one; `MIN_SPAN_NM` is the floor, and 6 nm across is
  about what a receiver hears when only one aircraft is in range.
- **The projection has to be invertible, which rules out fitting by pixels
  alone.** Equirectangular about the centre of the view, with longitude
  squeezed by the cosine of the centre latitude: at Seattle's 47.6 degrees
  that squeeze is 0.674, and without it a north-south airway is drawn as a
  diagonal.
- **The trail must grow on a move, not on a frame.** An aircraft reports
  twice a second and the screen refreshes five times a second, so appending
  per frame is a list that grows without bound and draws a single point.
  `update_trails` is a plain function for the same reason the colour maps
  are: what it does wrong looks entirely normal for the first minute.
- **The whole United States is 95,000 points, and that is the surprise.**
  Natural Earth 1:10m clipped to the region is 56,633 points of land,
  27,473 of lakes and 11,029 of state boundary. Delta-encoded along each
  line as int16 steps on an 11 m grid and zlib'd, that is **353 KB
  including 4,967 places** - a third of the driver DLLs already committed,
  and 5% of the bundled nrsc5 binary. Size was never the reason not to have
  a basemap.
- **Steps, not positions, and int16 rather than varints.** Deltas make the
  high bytes almost all zero, which is what compresses; int16 costs 11 KB
  more than varints (226 against 215) and decodes as `frombuffer` plus one
  `cumsum` per line instead of a bit-unpacking loop. **31 ms to load the
  lot.** A simplified border can be a single segment several degrees long,
  which overflows an int16, so the build puts points back into those - one
  check, and without it the decoder cannot stay a `cumsum`.
- **Natural Earth, not OpenStreetMap, and the reason is licensing.** OSM is
  ODbL: attribution on the map and share-alike on a derived database.
  Natural Earth is public domain with no permission needed. This project
  already has one licensing boundary it has to be careful about; this is the
  version of that question that can simply be avoided.
- **Caching the *culled* arrays is what makes the land free, and the obvious
  optimisation is the slow one.** Building one path per layer in degrees and
  handing Qt an affine transform sounds better - build once, transform per
  frame - and measured **26 ms a frame** against 8, because Qt then walks
  and clips the whole country's path every time. Culling by bounding box in
  Python and rebuilding the path each frame wins; caching the flattened
  result against a window rounded *outwards* to 0.05 degrees means the frame
  moving costs nothing at all. Path building is **0.17 ms**.
- **Antialiasing is 3 of the 4.3 ms the land costs**, at the widest view,
  and on the *stroke* it is worth it: 5 Hz makes that 2% of a core, and a
  jagged coastline on a dark background is exactly the kind of cheap-looking
  detail this screen cannot afford. On the **fill** it has to be off - see
  the tiling note below.
- **Visiting points from Python is 11.6 ms a frame against 0.6.**
  `pyqtgraph.functions.arrayToQPath` builds a `QPainterPath` in C++ straight
  from numpy arrays, with a `connect` array of zeros marking where one line
  ends - without which the map is one continuous stroke from Puget Sound to
  the Florida Keys. pyqtgraph is already a dependency for the spectrum.
Measured on 2026-08-29, giving the map land and water instead of an
outline, and places down to the size of a suburb. Same rule.

- **A fill needs closed rings, so the source layer changes and the coastline
  stops being a layer at all.** `ne_10m_land` clipped to a box is part real
  shoreline and part straight lines along the box, and stroking those draws
  a coastline across the middle of Manitoba. One bit per point says which -
  **6 KB for the whole country** - and it is exactly the `connect` array
  `arrayToQPath` already takes, so the same geometry is filled whole and
  stroked in pieces. Keeping `ne_10m_coastline` as a second layer instead
  would have cost 135 KB *and* let the fill edge drift up to 33 m from the
  shoreline drawn on it, because the two would be simplified from
  differently-cut inputs.
- **Simplification has to stop at every run boundary.** Douglas-Peucker over
  a whole ring moves points across the join between real coast and a
  clipper's edge, and the bit that said which is which is then describing a
  different step. Each run is simplified alone, which also preserves the
  closure for free.
- **One ring of 18,283 points is what makes culling useless.** North America
  is a single ring, so every window that touches it draws the whole
  continent to show Puget Sound: **17 ms a frame** at a 69 nm view, against
  8 for the old outline. Clipping to a 5-degree grid instead of to the four
  region boxes makes it 910 rings of a few hundred, the bounding-box test
  starts working again, and the same frame costs **6.7 ms**. The tile edges
  add 1,000 points and 6 KB.
- **Two antialiased fills that abut leave a hairline of the background
  showing.** Each covers about half of the boundary pixel and the two
  half-covers do not add up to one. So the land is filled with antialiasing
  *off* - a hard edge has no seam - and the shoreline is stroked over it
  with antialiasing on, which is the only edge anybody looks at. This is a
  consequence of tiling, not a preference.
- **The north edge of the region is now visible, because it is a fill.** A
  coastline that stopped at 49.6 degrees just went missing; a fill that
  stops there draws southern British Columbia as ocean. The boxes reach 53
  degrees now, and they must not overlap - two clipped copies of one island
  in an odd-even path cancel and leave a hole.
- **Natural Earth has Seattle and does not have Bothell.** Its populated
  places is 482 US entries and stops above the size of a suburb, and
  lowering the population threshold finds nothing because the places are
  not in the file. The Census gazetteer has all 32,329 incorporated places
  and CDPs with positions but no population; `sub-est` has the populations
  keyed by the state and place FIPS codes the gazetteer concatenates into
  GEOID. Joined, above 5,000 people, that is **4,871 places** - Kent,
  Renton, Bothell, Woodinville - for 50 KB. Natural Earth still supplies
  everything outside the country, which is Vancouver and Tijuana.
- **Both Census files are public domain**, as works of the US government, so
  this changes nothing about the licensing argument that chose Natural Earth
  over OSM.
- **Sorting places by population at build time is what makes the query
  cheap**, and the list is now ten times longer: `visible_cities` takes the
  first N of a masked comparison over two parallel arrays - **0.07 ms** -
  rather than walking five thousand dataclasses. Drawn at two sizes rather
  than on a ramp: over a range from New York to a town of five thousand a
  continuous scale is either invisible at one end or a blob at the other.
- **Longitude labels collide where latitude labels do not.** The graticule
  is square in degrees, so its vertical lines are 1/cos(lat) closer together
  in pixels than its horizontal ones - 1.5x at this latitude - and a spacing
  that reads comfortably down the side is a solid row of overlapping text
  along the bottom. The lines are all drawn; only the labels are thinned.

Wiring it into the app produced three findings of its own, all of the same
shape: aircraft tracking is the first feature that *borrows* the radio.

- **`center_hz` means the frequency the user is listening to, and an excursion
  must not move it.** Every view reads it to configure itself. Tuning it to
  1090 MHz meant that leaving the aircraft screen took the listening screen
  through the band plan's aircraft entry, which handed an FM station `raw`
  mode and the 49.6 dB the quiet band had asked for: 50 dB into overload, no
  RDS, no stereo. A sweep borrows the tuner without touching `center_hz`;
  `_begin_adsb` now does the same, and the display frame carries the borrowed
  frequency so the spectrum still says where the samples came from.
- **A view that arrives configures itself from the radio, so the page leaving
  must be stopped before the page arriving is started.** `_show_page` used to
  start the incoming page first, which is the other half of the bug above.
- **The gain probe on the way back cannot go through `auto_gain`.** It
  de-duplicates against `_gain_pending`, and the listening screen asks for a
  probe the instant it is shown - which during an aircraft session is a
  measurement of 1090 MHz standing in for the one that matters.
  `_probe_gain_directly` submits behind the retune so it is the last word,
  which is exactly why `_probe_scan_gain` exists too.
- **Probes in flight must be counted, not flagged.** Two overlap on the way
  back - the arriving screen's and the excursion's own - and a boolean cleared
  by the first unparked the audio while the second was still running, at
  **5-12 underruns** on that path against 0 with no view starting up beside
  it. `Engine.probing` is the count; parking asks it, de-duplication still
  asks `_gain_pending`, and the two questions are not the same one.

