# BetterSDR

A beginner-friendly SDR receiver for the **RTL-SDR Blog V4** on Windows.

## The product idea, in one paragraph

Every mainstream SDR app (SDR#, SDR++, HDSDR) opens on a blank spectrum and expects you to already know what modulation to pick, what bandwidth to set, and which frequencies are worth visiting. BetterSDR inverts that: it sweeps the air around you and shows **a list of what it found in plain English**, the way a Wi-Fi picker shows networks. The mental model is *scan and browse*, not *tune and configure*.

Two principles drive most design decisions here:

1. **Beginner-friendly must not mean capability-capped.** If a user outgrows BetterSDR they leave for SDR#, which defeats the point. Everything SDR# does ships — revealed progressively through Simple / Standard / Expert levels, never removed. The DSP engine is identical at every level; only visible controls change.
2. **The app explains itself.** Signal classification is rule-based rather than ML *specifically so* the UI can say "constant power, 150 kHz wide, sits in the 88–108 MHz broadcast band → FM radio station." Explainability is the product, not a debugging aid.

Full roadmap and phase breakdown: **[docs/PLAN.md](docs/PLAN.md)**.
The measurements behind every design decision: **[docs/FACTS.md](docs/FACTS.md)**.

## Current status

Phases 0–6 are all complete. Phase-by-phase detail, the remaining gaps and the
manual hardware checklist are in docs/PLAN.md.

**In progress: the redesign**, Amendment 27 in docs/PLAN.md (2026-12-18).
**Step 1, the foundation, is built and the user approved it** ("a big
improvement overall"), and the user ran its hardware check on the radio and
reported it fine (2026-12-18). `ui/theme.py`
holds every colour as a token and draws every widget by role, on Fusion with
a dark palette, Segoe UI and Segoe Fluent Icons. `ui/shell.py` replaced the
top strip with a rail of pages (level picker at its foot) and the status bar
with a now-playing bar on every page that carries the volume and mute.
**Step 2, the Discover page, is built, approved and checked on
hardware** (2026-12-18). Its cards are titled by name or frequency and
clicked anywhere to listen, in one to four columns by width. **Step 3,
the Listen page, is built and approved** ("the listen view looks good",
2026-12-18; plan confirmed first). The Discover pair at the
edges read *Previous found* and *Next found*, with the dial buttons against
the digits and *Bookmark frequency* beside them (the star alone until
2026-12-19, below). The meter is a fixed width, and
the band's description is held to two lines. The column's broadcast
switches follow the mode, and its drop-downs read whole. RadioText shows
only whole messages, and a scrolling station name is never shown as a
fragment (`RdsState.whole_text`, `NAME_REPEATS`). Its check on hardware is
in the amendment. **Step 4, the Aircraft page, is built, approved and
tried on the radio** ("Looks good. I've tested it with real radio",
2026-12-18; plan confirmed first, and taken ahead of Trunked at the user's
suggestion). The list is beside the map on a wide
window. Cards carry airline names (`decode/airlines.py`) and towns ("3
miles north-east of Seattle"). Two faults the user reported are fixed: the
map no longer re-fits every refresh (`planemap.AutoFrame`, which moves only
when an aircraft nears the edge and glides when it does; the wheel and a
drag take it over), and land reads against water, with Lake Washington
added (`more_lakes`). The map's hover text is three short lines about
the aircraft under the pointer (`aircraftcard.map_tip`), not a paragraph.
**Step 5, the Trunked page, is built and waits for the user's steer on
its pictures** (2026-12-19; plan confirmed first, with three choices: the
side panel as tabs, Play calls remembered, and the systems read before
offered back). A system bar (frequency, *Recent*, Listen, the system's
name) and a calls bar (Play calls, Record calls and its menu, the hold)
over the calls as cards beside a tab panel - Heard, System from Standard,
Messages at Expert. The paragraph is the empty state, with *Read again*
buttons. The status line no longer says the channel was lost while a call
plays or just after (`ControlHunt.regaining`). The user went on to
Recordings without a word on it.
**Step 6, the Recordings page, is built and waits for the user's
feedback** (2026-12-19; plan confirmed first, with three choices: the list
beside as cards, the player on the page, and the saved songs and re-cuts
listed with Delete to the Recycle Bin). The user asked for "simple playback
controls available to all recordings, regardless of which band they came
from". Every recording that is sound now plays - eight of the user's own
could not, four airband sessions listed as empty over minutes of audio -
in a player at the foot of the page (`widgets/player.py`): a strip to seek
on, back 10 s, forward 30 s, a clock and its own volume. The list is cards
(`widgets/recordingcard.py`) under chips for Recordings, Saved songs and
Re-cuts, read by `audio/catalog.py`. The user's first word, the same day,
was "Looking much better" and two asks, both done: a zoom on the strip,
"to more precisely catch the start/end of songs", and the player moved
from above the tabs to under *Save ticked songs*. The user went on to
Learn without a word on those.
**Step 7, the Learn page, is built and waits for the user's feedback**
(2026-12-19; plan confirmed first, with three choices: cards in columns
under heading chips, *Go to* the page a control is on, and Learn usable
with no radio). The home page is titled like the others, with the search
beside the title and a chip per heading; the cards stand in one to four
columns. An article is a centred reading column with its heading's other
articles beside it on a wide window, *Back to Listen* (the page the
control was on), *Go to <page>* under *Where to find it* (`page:` in the
glossary), and *Previous* / *Next* in reading order. Articles no longer
print `**stars**`, and a bare `[[slug]]` reads as words in its sentence
(`learn.link_words`): "the The spectrum" was in most articles. Search-only
words moved to `keywords:`. With no radio, the problem screen links to
Learn and the rail keeps it, and that card no longer cuts its title. That
is the last of the six pages.
**Then a seventh: Bookmarks, Amendment 28, is built and waits for the
user's feedback** (2026-12-19; plan confirmed first, with three choices:
the star means saved and pins replace favourites, everything at every
level, and two extras - an edit panel and Monitor my bookmarks). *My list*
and its pop-up (`freq_manager.py`, deleted) became a page third on the rail
with a star (`ui/bookmarks_view.py`): cards by group from Standard, a pin
and a pencil on each, an editor beside them that saves as each field is
left. Pinned cards stand on Discover under the explanation until there is
a list. *Monitor* hands the saved channels to Discover's monitor as its
list (`ui/watch.py`, `monitor.on_channels`), leaving broadcast stations
out and saying so. The old favourites load as pins. The watch ran on air
headless; the page has been driven offscreen only.
**Then four usability notes on Listen, built 2026-12-19 and tested by the
user the same day** ("Good stuff. It's all been tested"; in step 3 of
Amendment 27): the record buttons are red (`_RecordButton`, the theme's
`record` role) and read *Stop recording* while they run; every tooltip in
`ui/` is wrapped at 360 px by `theme.hover_text` and the Listen page's
wordiest were cut to a sentence; the star is a button reading *Bookmark
frequency* / *Bookmarked*; and it opens a pop-up that names the bookmark
as it is saved, or renames or removes a saved one
(`widgets/bookmarkpopup.py`). **Their one further note, built the same
day and driven offscreen only: a bookmark keeps its HD Radio programme**
(`Bookmark.hd_program`). HD2 and HD3 are bookmarks of their own, found by
`Bookmark.key`; HD1 is one entry with the analog broadcast. Recalling one
turns HD Radio on at that programme. The fifth item of the step 3 notes
has the rules and the check.
**The loop for each
page**: rework it, then photograph it at all three levels *and at the
common screen sizes* with `tools/screenshots.py --sizes common` (BetterSDR
itself closed, since it holds the dongle). The user asked that the app
look right at common resolutions, not only on their monitor (decision 4).
**The pictures are for checking our own work now, not for showing**: since
2026-12-19 the user looks at each page in the app and gives feedback from
there. Say what changed and what to check by hand, and wait for that
feedback before starting the next page. The amendment lists the faults
step 1 left for each page, and what step 2 taught. Read the amendment
before touching a stylesheet.

**Just built, decoded on air headless, never heard: DMR voice on the
listening screen**, steps 1-5 of Amendment 26 in docs/PLAN.md (2026-12-18).
The survey found local DMR nearly all trunked, mostly Capacity Plus, and
the user decided a Capacity Plus channel plays like a conventional one, the
screen saying calls on its other channels are not heard. `decode/dmr.py`
reads the bursts, for the sweep (a *Digital two-way radio* card) and for
the listening path (`DmrWatch`). The engine then plays the channel through
dsd-neo (`decode/dsdneo.py`, `decode/dmrvoice.py`) in place of the buzz.
The station panel names it, and a box under the controls offers *Set up
voice...*. Headless on air, seven channels were recognised and decoded, and
the conventional repeater played a transmission; the screen was driven
offscreen only. Fusion, D-STAR, dPMR and NXDN96 are not here and not built.
Read the amendment before touching `decode/dsdneo.py` or `decode/dmr.py`.

**Just built, and heard on air on both systems: trunked voice**, step 7 of Amendment 25
(2026-12-17). The Trunked page can fetch dsd-neo on request
(`core/plugins.py`). With *Play calls* on, the engine leaves the control
channel for each call (`decode/p25follow.py`), hands dsd-neo the channel's
IQ over a loopback socket, and plays what comes back (`decode/p25voice.py`).
Everything was built against `tests/fake_dsdneo.py`, a stand-in written from
dsd-neo's documentation and source. **The same day it was reported working
on air**: Windows ran the downloaded program, and people could be heard
talking. Which system that was, and whether the reply rule held, were not
reported. That first session also found the frequency box's up arrow dead
and a Hold with no way to release it; both are fixed, and a *Talkgroups*
Learn article was added. **A second report the same day** had the Motorola
system working well and voices on the L3Harris one too, and came with a
screenshot. From it, the top of the Trunked page was regrouped into a
*Control channel* box and a *Voice* box heading the left column. The
neighbouring sites now say what a site is, have a Learn article and a *Back*
after *Go there*. Discover gained a *Trunked Radio* chip at Standard. Read
the step 7 progress notes before touching any of the three modules.
**A third report the same day** answered the Phase question: the L3Harris
calls were badged PHASE II too, so no Phase I call has played here and the
`-mq` guess is still untested. **And Discover now recognises a control
channel** (step 5's Discover half). The sweep reads the frame headers of
every narrow channel (`p25.Sniffer`), so a control channel's card reads
*Trunked radio control channel*. *Open system* replaces Listen on it and
opens the Trunked page on that channel. The page waits for the sweep to
let go of the radio. This was swept on air headless and through the real
window offscreen; the user has not tried it yet. **Then two refinements,
asked for the same day and driven offscreen only:** a call's card now
lingers 2 s after the call leaves the list, greyed and in the past tense
(`trunkcard.CallLinger`), and the Voice box can hold a talkgroup typed in
by number, for one looked up on RadioReference. A hold from a card shows
in that same field, lit, with *Stop holding* beside it, in place of the
line that used to say what was held.
**Then steps 4-6 of Amendment 25 were finished, the same day.** Talkgroups
can be named (`core/talkgroups.py`): on a card, in Heard, or by importing a
RadioReference CSV. Names are kept per system. The listening screen
recognises a control channel tuned by hand (`p25.ControlWatch`) and says
so under the pager log, with *Open on the Trunked screen*. Discover has a
*Public Safety* chip for the conventional VHF and UHF channels. Monitor no
longer auditions control channels. Learn has three new trunked articles,
and the call badges link to them. The watch and the chip were run on air
headless and through the real window offscreen; names were driven
offscreen only. **Record calls** on the Trunked page was built earlier
that day without being written down; it is in the amendment now and has
never met air.

**Just built, untested on air: Amendment 24** in docs/PLAN.md — songs stopped
being identified live and are extracted from a finished recording and a
companion log instead, a "remove silence/static" feature comes off the same
machine, both are driven from a new Recordings screen, and the control panel's
Repro-Radio section went back to being called Recording. Read the amendment
before touching `audio/repro.py` or `audio/extract.py`. **All six steps are
built** (2026-09-15/16): every clip has a `.rrlog` beside it
(`audio/sessionlog.py`), `audio/cut.py` slices and joins recordings byte for
byte without a decoder, `audio/extract.py` reads the notes back and cuts songs
*and* dead air out of a finished session, the live song path is gone from
`audio/repro.py`, and `ui/recordings.py` is the screen that drives both.
**The extractor was reported working on a real recording** (2026-09-18) and
the window was reshaped the same day: the songs are a tab of the Recordings
window rather than a third window, the radio is muted while the window is
open, and the list sorts by column. **Then the window became the fifth page**
(2026-09-20): a list, two tabs, a strip, a player and an editor was too much
for one pop-up, so *Recordings* is a nav button between Aircraft and Learn,
`RecordingsView` has the same `start`/`stop`/`set_level` protocol as the
other pages, and the mute is done by `MainWindow._show_page` through
`ListenView.hold_mute`. The Recording section's button now goes to the page.
Both reshapings have been driven offscreen only.
**The first real recording (2026-09-16, a half hour of 96.5 through HD Radio)
found the first hole**: an HD session has no RDS, and nothing handed the
recorder the digital signal's own metadata, so the notes named nothing and
the extractor found nothing. Fixed the same day — the notes now carry a
`song` event with the artist, title and album HD Radio tags, and a `source`
saying which signal named the station — but the fix has only been run on
synthetic notes; see the Progress note at the end of the amendment. The
dead-air numbers (`DeadAirRule`) are reasoned from the recorder's own, not
measured — see the step 5 progress note.

| Phase | State |
|---|---|
| **0** Device layer + Driver Doctor | Verified on hardware |
| **1** Listen (demod, audio, spectrum/waterfall) | Verified on hardware |
| **2** Discovery (sweep, detect, classify) | Verified on hardware |
| **3** SDR# parity | Verified on hardware; small gaps listed in docs/PLAN.md |
| **4** Decoders and UI | RDS, FM stereo, ADS-B with map, HD Radio, POCSAG and FLEX pagers, bookmarks (a page, pinned to Discover) and history, stereo blend, channel names, zoom/pan/click-to-tune, the Learn tab (89 articles), Monitor mode and voice detection, the whole dial at Expert |
| **5** Packaging | Clone-and-run via `BetterSDR.cmd`, reshaped around Zadig; the frozen build ships but is unverified |
| **6** Recording | Squelch-gated MP3/WAV recording with notes beside every file (verified on air), songs or dead air cut out of a finished recording from the Recordings screen (Amendment 24), and every recording, saved song and re-cut played back there (Amendment 27, step 6; driven offscreen only) |
| **7** Trunked radio | P25 control channel read off air on both local systems (`decode/p25.py`), a trunked session in the engine and the Trunked page - steps 1-3 of Amendment 25, the page live at Standard on one system. Voice (step 7) is built: dsd-neo is fetched on request and fed over loopback sockets, and it has played real calls on both systems. Discover has a Trunked Radio chip at Standard, and recognises a control channel there with *Open system* to the page; the listening screen recognises one too. Talkgroup names, a Public Safety chip and the Learn articles finish steps 4-6. Calls can be recorded, never on air |

**What has shipped but has never met real air.** Say so rather than implying these
are proven:

- **FLEX in three of its four modes** — 6400/4 is verified on 929.6125 MHz, a
  plant alarm and a 480-character mail read whole; 1600, 3200/2 and 3200/4 are
  synthetic only, though 3200/4 has been *seen* on 931.8625 MHz. POCSAG has met
  real air too, on 152.007394 MHz. The engine's own path has read FLEX live —
  21 messages at 100% in twelve seconds through the frame the screen reads —
  but the pager log has shown a FLEX page only offscreen. Check: open the app,
  tune to 929.6125 MHz, and within a burst or two the panel should say FLEX.
- **Monitor mode and voice detection** — synthetic air only. Check: monitor the
  walkie-talkie band or Marine VHF for ten minutes and see whether the channels it
  stops on are the ones somebody is actually talking on.
- **Whole-dial multi-range scanning** — synthetic air only. Check: at Expert, tick
  AM Radio and FM Radio together and scan; both lists should be as good as scanning
  each alone.
- **Stereo blend** — never heard on a fringe station.
- **The recording notes** (`.rrlog`) — real runs on 96.5 through the analog
  path show `text` and `station` lines as designed; the HD path has only
  ever written blank ones, before the fix. Check: with HD Radio *on*, record
  96.5 MHz for twenty minutes, then open the `.rrlog` beside the clip; it
  should show `song` lines with the artist and title the station panel
  showed, at the right seconds into the file, `"source": "hd"` on the first
  line, and about one `v` line a second.
- **The song extractor and the Recordings screen** — the extractor has met
  air and was reported working; the screen as redesigned on 2026-12-19
  (Amendment 27, step 6: cards beside a player, saved songs and re-cuts
  listed, Delete to the Recycle Bin, the strip zoomed) has only been
  driven offscreen, on the user's own folder. Check: on that same
  recording, press *Recordings* on the rail, or *Play or edit
  recordings...* in the Recording section; the speaker on the now-playing
  bar should show muted and the speakers go quiet. Pick the recording and
  its songs should list in the Songs tab at once; zoom in on a song's
  start, set it from where you are listening, tick, play, *Save ticked
  songs*, and every song should land in
  `Songs/`, one file each, playable, tagged with the album the station
  named - and listed under *Saved songs*, where each should play. *Oldest
  first* under Sort should turn the list round. Go back to Listen and the
  speaker should come back and the playback stop; come back and the
  selection and the ticks should still be there. Then the same with HD
  off, on the analog path. The rest of the page's checks are in the
  amendment.
- **Remove silence** — never met air in any form, and its numbers are
  reasoned rather than measured. Check: record a marine or walkie-talkie
  channel for ten minutes with *no* squelch set; on the Recordings screen it
  should list with a transmission count and a dead-air share and no songs,
  and selecting it should land on the Remove silence tab. Compact it; the
  file should be the transmissions with the first syllables intact and two
  seconds of the channel's own quiet between them, not a hard splice - and
  *Leave between transmissions* at 5 s should make that five. Then the same
  with squelch set, per transmission.
- **The Trunked page** — read the Motorola system live through the real
  window at Standard; Simple and Expert only on synthetic data, the L3Harris
  system read whole but showed no calls, and following the system to a
  standby control channel has never met a channel going away. Check: open
  Trunked, type 854.4875 and press Listen; within a few seconds the header
  should name the system and *Talking now* fill. Switch to Expert and the
  Messages tab should scroll. Press *Go there* on a neighbour, in the
  System tab, and the status
  line should name its frequency within five seconds; *Back to site N*
  beside Stop should then return to the first. The page as redesigned on
  2026-12-19 (Amendment 27, step 5) was read live on 854.4875 with calls
  playing, through the real window offscreen at every level and common
  size; the user has not used it. Its checks are in the amendment: Play
  calls remembered and silent until Listen, *Recent*, the tabs, holding
  from Heard's right-click menu.
- **The Trunked Radio chip and Open system on Discover** — swept on air
  (2026-12-17), headless and through the real window offscreen, but never
  by the user. Check:
  1. At Standard, pick Trunked Radio and Scan.
  2. About fifteen cards should read *Trunked radio control channel*, with
     *Open system* in place of Listen. 854.4875 and 769.35625 should be
     among them, and near the top.
  3. Press *Open system* on 854.4875 while the scan is still running. The
     Trunked page should say it is waiting for the scan, then name the
     system within a few seconds.
  4. Do the same from Monitor. Its control-channel cards should carry no
     Static badge.
  5. The chip should vanish at Simple.
- **Trunked voice** — built against a stand-in for dsd-neo
  (`tests/fake_dsdneo.py`) that speaks its interface as read from its
  source. **The install and calls on both systems have met real air**
  (2026-12-17): Windows ran the program, and people could be heard talking
  on the Motorola system and the L3Harris one. Still open:
  - **Check the reply rule:** an answer on the same talkgroup within 5 s
    should be the next call played.
  - **Check the Phase I guess:** the L3Harris calls heard were badged
    PHASE II (2026-12-17), like the Motorola ones, so no Phase I call has
    played anywhere here. A PHASE I call that plays, at Standard, is still
    what would test the `-mq` guess.
  - **Check Hold's release:** hold a talkgroup and let its call end. The
    calls bar should keep its number lit beside *Holding talkgroup:*, and
    *Stop holding* beside it should put every talkgroup back.
  - **Check the linger:** a card should stay about two seconds after its
    call ends, greyed, saying *Ended a moment ago* (or *Just finished* if
    it played), and light up again in place if the talkgroup answers.
    After Stop, Talking now should empty.
  - **Check the typed hold:** type a busy talkgroup's number beside *Hold
    a talkgroup* and press Hold with Play calls off. Play calls should
    turn on, and only that talkgroup's calls should play. Hold on a card
    should put its number in the same field, lit.
- **Talkgroup names** — driven offscreen against a stub engine; never with
  a real system or a real downloaded list. Check:
  1. On the Motorola system, press the pencil beside a call's name and
     type a name. The card should read *Name (number)* at Standard, and
     Heard the same.
  2. Download the system's talkgroups from RadioReference as CSV and choose
     *Import names...* from *Names* above Heard. The line under the list
     should say how many it took, and most calls should then carry names.
  3. Go to the L3Harris system. None of those names should appear there.
- **The listening screen's control-channel notice** — run on air headless
  and through the real window offscreen (2026-12-17), never by the user.
  Check: on Listen, type 854.4875. Within a few seconds a box under the
  controls should read *Trunked radio control channel* and name the system.
  *Open on the Trunked screen* should open that page reading it. Then tune
  to 94.9; the box should go.
- **The Bookmarks page, the pins and Monitor my bookmarks** (Amendment
  28, 2026-12-19) — the watch ran on air headless and silent on the
  user's eight bookmarks (KEXP left out, seven channels in five looks,
  both pager channels read as data, an airband call held); the page, the
  editor and the pins were driven offscreen only. Check:
  1. Open the app: the two old favourites should stand on Discover under
     the explanation, as *PINNED*, and one click should listen.
  2. *Bookmark frequency* on Listen opens a pop-up with a name already
     typed; Save, and the button reads *Bookmarked*, at Simple too, and the
     frequency is on the Bookmarks page under that name; its pin puts it on
     Discover. Pressed again, the pop-up renames it or removes it. (Tested
     by the user, 2026-12-19.) On HD2 the pop-up says *94.9 MHz HD2* and
     saves a second card beside HD1's; clicking it with HD Radio off turns
     the switch on and plays HD2 without HD1 first. That part is offscreen
     only.
  3. *Monitor* on the page opens Discover watching the saved channels,
     saying KEXP is left out. In ten minutes a saved channel that talks
     should play under its own name, Hold and Skip working.
  The rest is in the amendment.
- **The CB Radio chip** (2026-12-18) — swept on air headless the same day,
  never through the window. Five sweeps each found one AM signal, on
  channel 27 (once 28). Check: at Simple, pick CB Radio and Monitor it
  for ten minutes near a highway. Channel 19 should be among the channels it
  stops on, as voice. The chips should wrap onto a second row on a narrow
  window rather than widening it (`widgets/flow.py`).
- **DMR voice on the listening screen** (2026-12-18) — the engine path
  ran on air headless and silent: seven channels recognised and decoded,
  one transmission played. The screen was driven offscreen only, and nobody
  has listened. Check:
  1. Tune to 452.275 MHz and wait for a transmission. The panel should
     read *DMR · Repeater · Colour code ...*, the badge fill, and the voice
     play, intelligible and at the right speed.
  2. Mute and volume should work on it; between transmissions it is silent.
  3. On a Capacity Plus channel at a busy hour (464.875 MHz), the panel
     should say it is one channel of a trunked system.
  4. Untick *Play digital voice*; the buzz should come back.
  5. At Simple it should read *Digital two-way radio*, with no acronyms.
- **The Public Safety chip** — one scan on air, headless. Check: scan it,
  then Monitor it for ten minutes; the channels Monitor stops on should be
  dispatch, in plain speech.
- **Record calls** on the Trunked page — never met air; no recording of a
  call exists. Check:
  1. With voice set up, press *Record calls* and leave it ten minutes.
  2. `~/BetterSDR Recordings` should hold one playable file per
     conversation, named for the talkgroup.
  3. Each file's `.rrlog` should have a `call` line per call.
- **Zoom, panning, click-to-tune and the Learn tab** — driven through the real
  widgets offscreen; never with a dongle attached, never read by a beginner.
- **The PyInstaller build** — Smart App Control blocks the unsigned executable
  outright on Windows 11, so it cannot be started on this machine.
  `tools/check_bundle.py` proves everything except the bootloader.

ADS-B was in exactly this position on 2026-08-27, and its surface-versus-airborne
CPR fault was invisible to every synthetic test. Treat the list above the same way.

### Driver state on this machine

WinUSB is bound to **interface 0** (done manually with Zadig on 2026-08-27), and the
full path is verified: tuner reads `R828D`, capture runs at 2.4 MS/s, FM demodulates
to clean audio. Interface 1 correctly remains driverless — that is the expected and
desired state, not a fault.

Check current state any time with:

```
.venv/Scripts/python.exe -m bettersdr.core.device --info
```

Exit code 0 means ready; 1 means it prints the specific remedy.

**Zadig is the documented first step, not a fallback.** Step 3 of
`Getting Started.txt` is the user running Zadig before they install anything,
because on a second machine doing it up front made every other problem go away.
Nothing in the app installs a driver; `doctor.py` carries the same steps for the
case where it was skipped or done on interface 1.

**Still possible, and no longer urgent: `core/installer.py`** — drives a bundled
`wdi-simple.exe` (from libwdi, the library Zadig is built on) to bind WinUSB from
inside the app, so a first-time user never has to find Zadig. See **Amendment 1** in
docs/PLAN.md. It would remove step 3 rather than fix a broken path, and it brings a
signed-binary problem of its own to a project that has just spent a phase on that.
Two things to know before working on it: **`wdi-simple.exe` must be compiled from
libwdi source** — the third-party prebuilt on GitHub installs a self-signed
certificate, and MSVC 14.51 on this machine can build it — and **testing it requires
reverting the driver**, which the user has asked us not to do. Device Manager alone
is not enough either: the package stays in the DriverStore and rebinds on replug, so
a real revert needs `pnputil /delete-driver oemNN.inf /uninstall /force`.

## Running things

```bash
# What a user runs, by double-click or by name. The first run builds .venv,
# installs, checks the dongle and opens the app; every run after that takes the
# warm path and just opens the app, in about a second. Everything it does is
# tools/setup.py, which uses the system Python and only the standard library,
# because it is what runs before anything is installed.
BetterSDR.cmd                   # or `py tools/setup.py`, the long way
BetterSDR.cmd --check           # stop after the driver check
BetterSDR.cmd --update          # reinstall the dependencies
BetterSDR.cmd --recreate        # throw .venv away and build it again
```

Driver installation is not in there. Assigning WinUSB with Zadig is step 3 of
`Getting Started.txt` and the user does it before any of this runs; all setup does
is report whether it worked.

```bash
.venv/Scripts/python.exe -m bettersdr.core.device --info          # driver + hardware check
.venv/Scripts/python.exe -m bettersdr.core.device --info --freq 98.5
.venv/Scripts/python.exe -m pytest -q                             # no hardware needed
.venv/Scripts/python.exe -m ruff check .

# Tune and play. Auto-picks gain; --mode is any of wfm/nfm/am/usb/lsb/cw/dsb/raw.
.venv/Scripts/python.exe -m bettersdr.listen --freq 94.9
.venv/Scripts/python.exe -m bettersdr.listen --freq 162.55 --mode nfm --squelch -35
.venv/Scripts/python.exe -m bettersdr.listen --list-audio

# The GUI. --level is simple/standard/expert; the DSP engine is the same in all
# three. Every flag defaults to what was remembered last time, so the app opens
# where it was left; --no-settings ignores and does not write that file.
.venv/Scripts/python.exe -m bettersdr.app
.venv/Scripts/python.exe -m bettersdr.app --freq 162.55 --level expert
.venv/Scripts/python.exe -m bettersdr.app --no-settings
```

Settings and bookmarks live in `%APPDATA%/BetterSDR/`; recordings go to
`~/BetterSDR Recordings` — the recorder's `RR-*.mp3`/`.wav` clips with their
`.rrlog` notes beside the IQ captures — with what is *derived* from them one
level down: `Songs/` for what the song extractor wrote and `Re-Cut audio/` for
what the silence remover wrote. Audio is 16-bit at 48 kHz and IQ the two-channel
8-bit file SDR#, HDSDR and GNU Radio all read back.

`listen.py` is the Phase 1 acceptance test in runnable form and has no Qt in it, so
audio faults and UI faults stay distinguishable. Its closing summary reports capture
percentage, audio underruns and ring overruns — if any of those are non-zero, the
threading is wrong, not the DSP.

Environment is a plain venv at `.venv`, installed with `pip install -e ".[dev]"`. Verified working on **Python 3.14.5** with numpy 2.5.2, scipy 1.18.1, PySide6 6.11.2, pyqtgraph 0.14.0, sounddevice 0.5.6.

## Hardware and driver facts

Established by inspecting the actual DLL and the live device. **Do not re-derive
them; several contradict what the documentation and forums say.**

- **`rtlsdr_set_dithering` is NOT exported** by the RTL-SDR Blog Windows release
  V1.4.0, despite existing in the fork's source. It cannot be used to detect the
  Blog fork, and the dithering control on the SDR# parity list cannot ship on this
  driver. Use **`rtlsdr_check_dongle_model`** instead — that is the marker
  `native.py` relies on.
- **The bundled DLL set is only three files.** `rtlsdr.dll`, `pthreadVC2.dll`,
  `msvcr100.dll`. There is no `libusb-1.0.dll` — libusb is statically linked into
  this build.
- **Load the DLL by absolute path.** The single most common V4 failure is picking up
  the stock Osmocom `rtlsdr.dll` from somewhere else on the system: it mis-detects
  the R828D tuner and produces garbage that looks like a hardware fault.
  `native.load()` preloads the two dependencies by absolute path first, so the
  loader never searches. This is also why we do **not** use `pyrtlsdr`.
- **The dongle is a composite USB device**: a `usbccgp` parent plus `&MI_00` and
  `&MI_01` interfaces. The SDR driver must bind to **interface 0**. Interface 1 will
  not work and is a classic user error worth guarding against explicitly.
- **V4 identification is the tuner type**: `R828D` (enum 6) means V4. `R820T`
  (enum 5) means V3 or a clone.
- **HF needs no special handling.** The V4 has a built-in SA612 upconverter, not a
  direct-sampling hack. Tune anywhere in 500 kHz–28.8 MHz and the Blog driver
  handles the offset transparently — no mode switch, no Nyquist folding, full gain
  control. `Device.uses_upconverter` is informational only.
- **`rtlsdr_read_sync` requires a multiple of 512 bytes.** 16384 is the nominal
  block size; see the DSP facts for why `Reader` uses eight times that.
- **`rtlsdr_set_freq_correction` returns -2 when set to the value already in
  effect.** `Device.freq_correction_ppm` guards against this — it is not an error.
- **librtlsdr writes from C to file descriptor 2**, so `sys.stderr` cannot see it
  and `contextlib.redirect_stderr` does nothing. `native.quiet_driver` borrows the
  descriptor and **filters rather than mutes**: the one routine line is `Exact
  sample rate is: 1488375.071248 Hz` (the HD Radio rate, and nothing else), and
  every other line the DLL can print is a genuine fault. Its two open-time lines are
  left alone deliberately — they are the driver confirming the fork detection.
- Usable range is 500 kHz – 1.766 GHz. 8-bit ADC. **2.4 MS/s** is the highest rate
  the RTL2832U sustains without dropping samples.

## DSP facts

Measured on this machine, not estimated. Same rule; the reasoning is in
docs/FACTS.md.

- **Demodulating on the reader thread costs ~11% of the sample stream.** Read-only
  sustains 99.5% of real time; interleaving WFM demodulation drops it to 89%,
  because while DSP runs no USB transfer is in flight. This is *the* reason
  `core/reader.py` exists, and it is invisible in any test that does not compare
  captured seconds to wall seconds. The symptom is a steady trickle of audio
  underruns, not distortion.
- **USB read size drives capture percentage**: 16 KB → 99.49%, 64 KB → 99.72%,
  256 KB → 100%. `Reader` therefore defaults to **128 KB**, not the 16 KB
  `rtlsdr_read_sync` nominally prefers. Anything under 100% silently drains the
  audio buffer while reporting zero ring overruns — a 4-minute soak at 99.8% gave
  305 audio underruns with no other symptom.
- **The GIL switch interval decides whether the analog path works at all.**
  `read_sync` releases the GIL, but the reader needs it back the instant the read
  returns, and until then no transfer is in flight. At CPython's default 5 ms,
  two competing Python threads took capture from 99.9% to **36%** and produced 495
  underruns; at 0.2 ms the same load captures 100% with none. The knee is a cliff
  between 1 ms and 0.5 ms — Windows timer granularity — so `Reader.start` calls
  `reader.ensure_gil_responsiveness()` and sets 0.2 ms, well below it. **This is
  why HD Radio can sound fine while analog is choppy on the same station**: gapless
  mode keeps sixteen transfers queued in the kernel, so it rides out a late reader
  that a `read_sync` loop loses every sample to.
- **Capture below 100% must be compensated, not just minimised.** The dongle and the
  sound card run off different crystals, so buffering alone only postpones
  starvation. `audio.output.ClockSync` uses buffer depth as a control signal and
  resamples each block by at most 0.5% (inaudible). Without it, a 0.2% shortfall
  empties a 150 ms buffer in about 75 seconds.
- **Every demodulator runs at under 10% of one core** at 2.4 MS/s, leaving ample
  headroom for FFT and waterfall work.
- **Long FIR filters need FFT convolution.** `FirDecimator` switches to `oaconvolve`
  above 64 taps per output sample — worth ~6.5x on the narrow SSB and CW filters
  (CW went from 603 ms to 93 ms per second of radio). The wideband decimating stages
  stay on the direct polyphase path, which is faster for them.
- **Every streaming stage must be tested block-by-block against one-shot.** A stage
  that forgets its history at a block boundary ticks once per block, which is
  inaudible in a single-buffer test and obvious on air.
- **The FM band overloads the front end at max gain** — 1.64% of samples clipping at
  100 MHz. `listen.choose_gain()` steps down from maximum and takes the first
  setting below -12 dBFS with essentially no clipping.
- **`dsp/demod.py` requires the sample rate to be a whole multiple of the 48 kHz
  audio rate.** 2.4 MS/s gives exactly 50. Other rates raise rather than silently
  resampling.

## The rest of the measured facts

Each of these is a section of **[docs/FACTS.md](docs/FACTS.md)**. Read the relevant
one before working on that subsystem — every line of it was expensive, and the same
rule applies: don't re-derive it. The headlines, so you know when to go and look:

- **HD Radio** — `rtlsdr_read_sync` cannot carry OFDM (MER -17 dB, against +10 dB on
  `read_async`), and the capture percentage cannot see the difference. No device
  call may be made from inside the read callback. nrsc5 runs as a child process fed
  raw ring bytes; the rate is 1,488,375 S/s, so an HD session has no demodulator at
  all and offset tuning must be put away. Acquisition is 3–5 s. Seven of eight local
  stations decode and five carry an HD2; a station with no HD hands itself back
  after 12 s.
- **POCSAG** — the tap is the discriminator output, with no filter in front of the
  slicer; all three baud rates run at once rather than one being detected; frame
  sync is stateless; one bit of error correction, not two; the bottom three bits of
  a capcode are never transmitted.
- **FLEX** — the 929–932 MHz band is FLEX, not POCSAG, and POCSAG's slicer finds
  nothing there. FLEX is synchronous, so a frame is decoded whole from one anchor
  and the anchor is *refined* by correlating the known sync bits, because the
  hunt clock is only good to a 1600 bps bit and that is two symbols at 3200. The
  inner/outer level of a four-level frame is measured on the sync word, never on
  the data. Fields are numbered from the first bit transmitted — the opposite end
  from POCSAG. De-interleaving is a reshape. Do not conclude a mode from one
  frame. Both pager decoders run at once on the one tap (`decode/pager.py`),
  because neither finds anything in the other's traffic and each idles at 1%.
  FLEX needs the gapless stream — 2–4% of codewords through `read_sync` against
  81–100% streaming — and the stream is earned by the first frame heard, not
  granted on attach. This network keys in bursts of two or three frames and is
  silent between them: judge the decoder by codewords inside the frames it reads,
  never by frames per second.
- **P25 trunked radio** — the local public-safety air is P25: a simulcast
  L3Harris system on 769.35625 MHz and a Motorola one on 854.4875 MHz whose
  voice is Phase II TDMA. Only the control channel is read. **Read the
  symbols as the phase step across one symbol, never as FM deviation** — the
  simulcast system gave the discriminator 8 messages whole and the phase step
  53 frames of 53, and the synthetic two-tower model cannot show the
  difference. The sync sets each frame's scale *and* offset; the carrier
  follows the decoded frames once there are any. OP25's BCH generator is
  x^i at index i, and the block interleave writes across rows and reads
  down columns — both fail every check the other way round. The trellis
  needs a soft Viterbi, and it corrects a symbol on the next level, not
  one flipped in sign - which is what a phase wrap past 180 degrees is. The
  control channel needs the gapless stream: 0 messages from 101 frames
  through `read_sync`. **A retune leaves the old frequency in the ring**: a
  session that changes channel fences it, or the new receiver takes the old
  system's NAC from stale samples and rejects every frame of the new one.
  A call's grant repeats every 0.3 s. 2.9% of a core at 240 kS/s, 14.7% at
  2.4 MS/s. **A sweep's look reads a frame's header, never the frame**, and
  the 800 MHz system's 75 ms frame wants a 100 ms look where the 700 MHz
  one is read in 50 ms; synthetic C4FM matches the sync worse than real
  air, so tests that sweep for a control channel use CQPSK. The voice
  decoder's interface - dsd-neo's IQ socket, its audio
  layout per mode, its `-X` seed and its control API - is written down there
  too, **read from its source and not measured** at the time. It has since
  played calls on both systems, and Amendment 26's survey ran it directly on
  recordings (below).
- **Conventional digital voice** — the DMR here is trunked, nearly all of
  it, mostly Capacity Plus. One conventional repeater was found, and no
  Fusion, D-STAR, dPMR or NXDN96. **dsd-neo's auto mode invents** NXDN,
  IDAS and dPMR syncs on every analog channel, so a mode is believed only
  in the hundreds of syncs. DMR plays from the existing 48 kHz stream at
  2-3% of a core. Nothing comes out between calls. Block reads lose 3.5-7%
  of bursts even unloaded. The survey also found two more P25 systems, at
  167-173 and 935.325 MHz.
- **Monitor and voice detection** — a power spectrum cannot tell a conversation from
  a pager, so `scan/voice.py` reads the *audio*, through the mode the classifier
  already chose. Pitch **wander** is the one measurement that separates a bit stream
  from a person. The verdict must be taken before the AGC. Holds are released on a
  timer, never on the first quiet window, and a revisit delay is what stops a
  scanner locking onto one frequency.
- **Whole-dial and multi-range** — the band plan already tiles the dial with no holes
  or overlaps. The sample rate travels with the range (`SweepRange`); ranges are
  grouped on `safe_sample_rate`'s answer, never on the stated preference; gain is
  probed once per range and cached; a channel is auditioned through the window of
  the range it belongs to. 63 stretches, 991 steps, ~2.5 minutes per pass.
- **Packaging** — Smart App Control blocks unsigned executables outright, with no
  "run anyway", and blocks unsigned **DLLs** too (WinError 4551, surfaced as
  `DriverBlockedError`). The Mark of the Web is usually the difference between a
  machine where the driver loads and one where it does not; running as administrator
  does not help. Hence clone-and-run. Setup must be safe to run again, may import
  only the standard library, and the install must be editable. It blocks the
  **dependencies** too — NumPy, SciPy and Qt are full of unsigned extensions — one
  file at a time, transiently, as a plain `ImportError` carrying no WinError; that
  is not a broken install and reinstalling cannot fix it, so `setup.blocked_file`
  recognises it on the failure path rather than slowing every launch to catch it.
- **Repro-Radio** — RadioText is only worth reading once all of it has arrived
  (`RdsState.text_steady`); a change of text is not a change of song, and neither
  is the *absence* of one: 96.5 MHz hides its own title for a minute in the middle
  of every record while a sponsor's advertisement runs over the text field, so
  `TAG_GAP_S` is set from that and not from patience. A slogan is told from a title
  by its *lifetime*, not by any rule about the string; the dial position in a field
  identifies the station for free. **An HD session has no RDS at all** — no
  demodulator runs — so the recorder is handed the digital signal's own tagged
  artist, title and album instead, which want none of that learning; the one
  thing they want is a settle window, because nrsc5 prints the two fields on
  separate lines. **Music readings place a boundary and never
  decide there should be one** — this station's music goes unread for seventeen
  seconds at a time. What ends a song early is somebody *talking*, as a run and not
  a share, because the shares overlap. The encoder must never be handed anything
  above 15 kHz. What it writes is the user's choice — MP3 or WAV — and the format is
  fixed when a file is opened, never read back when it closes. A recording is cut
  without a decoder, on frame boundaries, and **the bit reservoir reaches two
  frames back, not one** — so every cut begins two frames early.
- **HF and sample rate** — a 2.4 MHz window on the AM band is the bug, not the
  antenna: the SA612 leaks its oscillator at 0 Hz on the dial, 65 dB above the noise
  floor. The cure is a narrower window (`frontend.safe_sample_rate`) and it is worth
  ~35 dB of audio. Block sizes must be defined in time, not bytes. A block can be
  smaller than one FFT frame. A steady carrier means opposite things in different
  bands, which is what `Band.continuous` is for.
- **Gain and tuning range** — gain belongs to the band, not the session: 30 dB
  between FM broadcast and AM, and 49.6 dB at 1090 MHz. A probe is ~340 ms of dead
  air on the reader thread, so park the sink around it, de-duplicate probes, and
  count those in flight rather than flagging them.
- **Scanning** — per-frame DC removal must subtract the *window-weighted* mean; the
  sweep parks the tuner 37 kHz off each tile centre; the persistence gate's
  tolerance is a few kHz, not tens; spectral flatness cannot tell analog FM from
  digital; a 50 ms dwell measures instantaneous width, so keep the widest view of
  each channel across passes. Where a band's channels start is per-band data.
- **SDR# parity** — volume and the limiter live in `dsp/chain.AudioChain`, not in
  the demodulator; IF noise reduction belongs after the channel filter (33% of a
  core against ~3%); every noise-reduction time constant must be stated in real
  time; a noise blanker detects and suppresses at different levels and must be
  seeded from the first block; `AudioSink.stop` must flush unconditionally.
- **PPM calibration** — a wideband FM station is a useless reference (19 ppm of
  random number against 0.07 ppm for weather radio), so `calibrate()` refuses when
  its four segments disagree. The sign was checked on hardware, not reasoned about.
  The correction only takes effect on the next retune. This dongle is already
  accurate to 0.24 ppm.
- **RDS** — the multiplex arrives 98 ppm off nominal, so a *rate* must be tracked
  and not just a phase; an early-late timing detector does not work on biphase; a
  station's eight-character name is not necessarily its name, so frames are accepted
  whole; the PI code needs confirming too. `_FmBase.mpx_sink` is the tap, and it is
  the only place the multiplex exists. A name is believed only after four
  whole frames say the same thing with nothing else in the last eight
  (`NAME_REPEATS`), because stations scroll titles through the field a word
  at a time and send each word more than once - reasoned from one station,
  not measured. A screen shows `whole_text`, the last message that arrived
  whole, never `text` filling in. RadioText is a 64-character *buffer*, so a
  new message blanks it rather than only resetting the tally — a shorter message
  over a longer one otherwise wears the old tail and is never called steady, which
  is how a slogan-alternating station stopped Repro-Radio naming any song at all.
  The run of segments must reach *past* the last character and not merely to it:
  15% of blocks arrive corrupt, and a pass that loses the segment a message ends in
  otherwise reads as whole — `Green Da` is what that filed Green Day under.
- **FM stereo** — the 38 kHz subcarrier is suppressed, so a phase error deletes the
  difference channel silently rather than distorting it; the sign of the squared
  analytic pilot decides whether every broadcast plays with its channels swapped;
  the pilot filter's group delay is a phase error, which is why `process` returns
  the sum as well as the difference. The blend reads a symmetrically smoothed pilot
  margin, and fully blended must be reported as mono. That margin is only as good
  as the guard band it is measured against: at 15.6-18 kHz it was 72% the station's
  own treble, which faded the difference channel in and out with the music and was
  invisible to a synthetic transmitter made of tones.
- **ADS-B** — a Mode S pulse is 1.2 samples long at 2.4 MS/s, so every read is the
  *energy* in a window taken as the difference of a running sum at two fractional
  positions, with a `+ 0.5` bias correction that is not optional. Alignment is
  solved by the checkword at nine sub-step offsets, not by a finer grid. An airborne
  frame and a surface frame are not a pair. The map is a compiled public-domain
  basemap — filled areas, not an outline, culled per 5-degree tile.

## Architecture

```
bettersdr/
  app.py          GUI entry point
  listen.py       headless tune-and-play CLI; Phase 1 acceptance test
  diagnose.py     the console front end a packaged build needs: `check`,
                  `listen` and `app`, each one an existing entry point. A
                  windowed build has no stdout, so a failure before the
                  first window has nowhere to print itself
  core/
    native.py     ctypes bindings; absolute-path DLL load; fork detection
    device.py     Device class + `--info` CLI
    doctor.py     driver diagnosis via cfgmgr32 (no UI, no PowerShell)
    ringbuffer.py preallocated SPSC byte ring; drops oldest, never blocks
    reader.py     the reader thread + its device-command queue; the
                  gapless streaming mode HD Radio needs
    frontend.py   gain selection, safe_sample_rate, safe_center_hz
    engine.py     the DSP thread, device ownership, single-slot mailbox
    settings.py   persisted preferences, atomic JSON, defaults on any fault
    bookmarks.py  named frequencies with groups, pins and CSV exchange
                  (no Qt). A pin puts one on Discover; it was a favourite
                  until Amendment 28, and old files read their favourites
                  as pins. An entry keeps the HD Radio programme it was
                  saved on and is found by `key` - frequency and programme,
                  HD1 and the analog broadcast being one
    talkgroups.py the user's names for a trunked system's talkgroups, kept
                  per system (WACN and system ID), because nothing on the
                  air names one. Same shape as bookmarks, and its CSV reader
                  takes RadioReference's columns by their headings
    history.py    what was actually listened to: a dwell gate, the recent
                  list, and this session's trail behind the Back button
    calibrate.py  ppm measurement against a known carrier
    plugins.py    programs BetterSDR does not ship, fetched only when a
                  button is pressed: the trunked voice decoder. The newest
                  stable release, its published checksum, the size before
                  the download, an unpack that cannot escape its folder, a
                  swap, and whether Windows will run the result. Standard
                  library only, and the one module that connects to
                  anything beyond this computer
  dsp/
    convert.py    uint8 -> complex64 LUT
    filters.py    streaming FIR decimation, rational resampling,
                  de-emphasis, discriminator, squelch, audio band-pass
    demod.py      wfm/nfm/am/usb/lsb/cw/dsb/raw, one shared 3-stage skeleton
    psd.py        Welch PSD in dBFS, peak hold, noise floor, occupied bandwidth
    features.py   classifier features; HD Radio sideband detection
    agc.py        audio AGC: threshold, slope, hang, separate ramps
    denoise.py    noise blanker (impulses) + spectral subtraction (hiss)
    correct.py    DC removal, IQ imbalance, swap I/Q, offset tuning
    stereo.py     the 19 kHz pilot, the 38 kHz L-R subcarrier, and the
                  fade to mono when the station cannot carry it
    chain.py      FrontEnd and AudioChain: the optional stages either side
                  of the demodulator
  scan/
    bandplan/     us.yaml + loader; feeds the ribbon, the classifier and the
                  Discover band chips (`scan: true`, or `scan: standard` to
                  keep one off Simple; bands sharing a name are one chip,
                  `scan_choices`). Also the named channels
                  inside a band - "Channel 16", "WX1" - and a second list
                  saying what the space between the bands is licensed for.
                  `coverage` joins the two into the whole tunable dial as a
                  list of `Segment`s with no holes in it, and `sweep_ranges`
                  turns a selection of them back into ranges to sweep
    detector.py   shaped noise floor, thresholding, grouping, persistence gate
    classifier.py band plan + shape features -> a labelled, explained Signal
    sweeper.py    step planning, the scan state machine, stitching. A
                  sweep is a list of `SweepRange`s, each with its own window,
                  because a selection spanning AM and FM cannot share one.
                  A band may ask for a longer look (`dwell_ms`), and every
                  narrow channel is asked whether it is P25, with the most
                  telling answer kept across passes
    voice.py      what a demodulated channel sounded like: voice, music, a
                  tone, data or static, and why. Audio in, a verdict out; no
                  Qt, no device, no spectrum
    monitor.py    the activity ledger and the scanner state machine - how
                  often each channel has been up, where the radio goes next,
                  and when to stop on a channel and when to let it go. Pure
                  logic against an injectable clock. Held to a list of saved
                  channels (`Watched`) it keeps only what lands on one, in
                  that channel's saved mode and width (`on_channels`), and
                  `watch_ranges` plans one look per cluster that fits a tile
  decode/
    rds.py        the 57 kHz subcarrier: BPSK, block sync, station name,
                  radio text, PI code and the US callsign it encodes
    adsb.py       1090 MHz Mode S: preamble, PPM slicing, CRC-24, CPR
                  positions and the aircraft list
    airlines.py   an airliner's callsign read as its airline and flight -
                  ASA379 is Alaska Airlines 379 - from a list of ICAO
                  designators. Data and a regular expression; anything not
                  on the list keeps the callsign it sent
    hdradio.py    the bundled nrsc5 child process: cu8 down its stdin,
                  44.1 kHz audio up its stdout, station metadata off its
                  stderr. Engine.set_hd borrows the window for it;
                  core/reader.py streams gaplessly while it holds the radio
    pocsag.py     pager text off a two-way FM channel: an interpolating bit
                  clock at 512/1200/2400 bps at once, stateless frame sync,
                  BCH(31,21), capcodes and both readings of the message
    flex.py       the other pager protocol, and the one the 929 MHz band
                  actually runs: a synchronous frame found by its sync word,
                  anchored by correlation, sliced whole at two or four
                  levels, de-interleaved by a reshape, then addressed and
                  vectored to its messages, which may span frames
    pager.py      both of them on the demodulator's one data slot. Neither
                  is chosen; each hunts for its own sync word and whichever
                  finds it answers. One merged list of pages out
    songtag.py    reading a song out of RadioText, and knowing when it is the
                  station talking instead. Two questions, kept apart because
                  they fail differently: one is a pure function over a string
                  and the other can only be answered from elapsed time. Also
                  the smaller question HD Radio's labelled fields leave -
                  whether they hold a song at all
    p25.py        a P25 trunked system's control channel: the channel cut out
                  of the window, phase steps at 4800 symbols/s, frame sync,
                  BCH(63,16) by nearest codeword, soft Viterbi, CRC - then
                  the decoder, which is pure logic: the system and site, its
                  channel plans, neighbouring sites, the calls in progress
                  and every talkgroup heard - and `ControlHunt`, which
                  standby control channel to try when the one being read
                  goes quiet. And `Sniffer`: a sweep's short look read for
                  frame headers only, which is enough to call a channel a
                  control channel and too short for any message. And
                  `ControlWatch`: the listening path's narrow FM channel,
                  looked at every 2 s and read once it is one, which earns
                  the gapless stream as FLEX does. The voice is the next two
    dmr.py        DMR's frame headers: the channel cut as P25's is, but read
                  through a discriminator and a matched filter with the
                  look's carrier error removed; syncs found loosely and
                  believed on a Golay slot type or a control block whole
                  (BPTC and CRC), which also names the system - Capacity
                  Plus, Capacity Max or Connect Plus. `Sniffer` is the
                  sweep's look at P25 and DMR at once, `DmrWatch` the
                  listening path's
    dmrvoice.py   a DMR channel made audible: which slot is heard (the first
                  to talk, never an encrypted one, or the user's), and the
                  `DmrStatus` the screen is told
    dsdneo.py     dsd-neo as a child process for every mode it plays: the
                  IQ socket, the audio, the control link and its telemetry
    p25voice.py   the calls made audible: dsd-neo as a child process, the
                  call's channel IQ handed to it over a loopback socket, the
                  audio back up its stdout, and a control link for the slot
                  and the call's own state. Never blocks the DSP thread
    p25follow.py  which call to follow and when to come back, with one
                  dongle: pure logic on the receiver's sample clock, like
                  `ControlHunt` - and every call's reason for not being the
                  one playing, which the page says
vendor/nrsc5/     the NRSC-5 decoder itself - a separate GPL-3 program,
                  bundled and spoken to over pipes, never linked
  audio/
    output.py     jitter buffer + clock drift sync
    record.py     audio WAV and byte-exact baseband IQ WAV, with limits.
                  `_Recorder` is the limits and the disk guard on their own,
                  because `encode.py` needs the same ones
    encode.py     MP3, and the ID3 tags that make a folder of files a
                  collection. The one place in the app that is not writing a
                  measurement, which is the whole argument for a lossy codec
    library.py    the saved songs: what to call a file, and when to stop
                  making more. Five copies, counted from the folder rather
                  than from the index, because pruning it is the point
    repro.py      the unattended recorder: the squelch gate and its hang, the
                  two time caps, the disk guard, and what goes in the notes
                  beside each recording - the settled RadioText or the song
                  HD Radio tagged, the station naming itself, the squelch
                  edges, and a verdict a second off a two-second buffer. It
                  decides nothing about songs
    sessionlog.py the notes: one JSON line per event beside every clip, same
                  stem, `.rrlog` - what the station said, in RadioText or in
                  the tagged fields HD Radio sends, which signal said it,
                  what the audio sounded like, when the squelch moved, why it
                  ended. Times are frames into the file, never the wall
                  clock; every line is flushed; read forgivingly. Amendment
                  24's foundation
    cut.py        cutting and joining recordings without decoding them: an
                  MP3 is a run of frames, so a cut is the bytes between two
                  frame boundaries, begun two frames early because that is
                  how far the bit reservoir reaches. WAV is the same on a
                  sample. What the extractors write with, and
                  `seconds_of`, a file's length measured once and
                  remembered by its size and time
    extract.py    what a finished recording and its notes yield: the
                  folder's clips grouped into sessions on one clock, the
                  song rule run over each session's events with the whole
                  of it known first and what it finds cut into the song
                  library, the dead-air rule (squelch open, or the sound not
                  silence or static) run over the same events and written
                  out compacted - with a chosen pause of the recording's
                  own dead air between transmissions, never synthesised -
                  or per transmission, and the folder listing the
                  Recordings screen draws, which counts transmissions as
                  well as songs because most recordings name none. A
                  recording whose notes say nothing of what was heard is
                  `NO_READINGS` - played, never cut, never "empty" - and one
                  with no notes is named by its file name (`name_facts`).
                  Where every threshold lives
    catalog.py    what the Recordings screen lists: the recordings (off
                  `extract.listing`), the saved songs in `Songs/` (named by
                  their tags, then the library's index, then the file name)
                  and the re-cuts in `Re-Cut audio/`, each an `Item` that
                  says whether it can be played and why not, whether it can
                  be worked on, and which files Delete takes with it. No Qt
  ui/
    app shell     main_window.py, levels.py, listen_view.py, discover_view.py,
                  bookmarks_view.py, aircraft_view.py, trunk_view.py,
                  recordings.py, learn_view.py
    theme.py      the one place the look is decided: `C`, every colour named
                  for its job; `qss()`, which fills in a stylesheet's `@tokens`
                  and `asset(name)`s and raises on an unknown one; the
                  application stylesheet, which draws every widget by its
                  `role` (primary, subtle, chip, card, record, title...);
                  `hover_text`, which every tooltip goes through, broken
                  into lines of 360 px; and `apply()` - Fusion, a dark
                  palette, Segoe UI with Segoe Fluent Icons as its fallback
                  family
    shell.py      the frame around the pages: the rail (pages down the left,
                  the level picker at its foot) and the now-playing bar on
                  every page - what is playing or which page has borrowed
                  the radio, recording and overload, and the volume and
                  speaker button, bound to the listening screen's own
                  controls. What the bar says is `describe` and
                  `sound_state`, plain functions
    results.py    ordering and filtering the Discover list: the sort orders,
                  the per-type chips and their counts, the step from one
                  found signal to the next, and `known_name` - what a card
                  is titled: the user's saved name, the station's own from
                  the history, or the band plan's channel name, never a
                  saved classification. No Qt
    learn/        glossary.yaml + loader: what every control means, in plain
                  English, plus the search ranking and the [[slug]] link
                  resolver. Data, like the band plan; no Qt. Control captions
                  link into it by slug, so a slug is a promise. A bare
                  [[slug]] reads as the title set into its sentence
                  (`link_words`), **bold** and *italic* are drawn, and an
                  article's `page:` is where its Go to leads. `keywords:`
                  are searched like `also:` and never shown
    learn_view.py the Learn screen, the last page: the title with the
                  search beside it, a chip per heading with its count, and
                  the topics as cards in a `CardGrid` whose rows are even.
                  An article is a 720 px column centred on the page, its
                  heading above the title, *Where to find it* with Go to
                  (`pageRequested`, offered only for a page the window says
                  is there and not where Back already goes), See also as
                  wrapping chips, Previous and Next in reading order
                  (`learn.neighbours`), and beside it from 1050 px the
                  heading's other articles. Back names the page it returns
                  to. Nothing is level-gated, and it is the one page the
                  window keeps with no radio
    basemap/      us.bsm + loader: the land, lakes, state lines and places
                  the aircraft map draws on - filled areas, not an outline.
                  Data, like the band plan; a second region is a second file
    bookmarks_view.py  the Bookmarks page, third on the rail, with the star:
                  the saved frequencies as cards (`BookmarkCard`), under a
                  heading per group from Standard and in frequency order at
                  Simple, each clicked to listen, with a pin and a pencil.
                  The pencil opens `BookmarkEditor` - name, group, mode,
                  bandwidth, notes, Pin to Discover, Listen, Delete - saved
                  field by field as each is left, beside the cards from
                  1100 px and in their place below. *Monitor* (a menu of
                  groups from Standard) and Import/Export (Standard) head
                  it. The watch runs on Discover, which the window shows
                  (`DiscoverView.watch_bookmarks`); Discover also draws the
                  pins, under its explanation, until there is a list
    watch.py      which saved channels Monitor can watch and the sweep that
                  covers them: broadcast stations left out
                  (`Band.continuous`), and the words for both. No Qt, so the
                  page that offers a watch and the one that runs it agree
    trunk_view.py    the Trunked screen, the sixth page: a control channel
                  typed in, the system it belongs to, *Talking now* as cards
                  updated in place, *Heard* as a sortable ledger, and from
                  Standard the neighbouring sites with a button to go to
                  each. The engine holds the radio for the session; leaving
                  the page gives it back, like the aircraft screen. Two
                  bars head it: the system bar (the frequency, *Recent* -
                  the control channels read before, by who they were -
                  Listen, Back after Go there, the system's name) and the
                  calls bar (Set up voice or Play calls, Record calls and
                  a menu of its options, the hold, one line of what the
                  voice is doing). Under them the explanation until the
                  first Listen, then the calls as cards (`CardGrid`, no
                  narrower than the widest card) beside a tab panel from
                  1100 px and over it below: Heard, System from Standard
                  (sites, standby channels, patches, plans, the decoder's
                  upkeep) and Messages at Expert. Hold and Skip are on
                  each call and in Heard's right-click menu. The hold field
                  takes a number typed in and shows the hold however it
                  was set, lit, with Stop holding beside it; skips are
                  listed beside Stop skipping. Play calls is remembered
                  where the decoder is installed and handed to the engine
                  at Listen, never at launch.
                  Discover's *Open system* arrives through `open_system`,
                  and the page waits for the sweep to let go of the radio.
                  The listening screen's notice arrives the same way.
                  Talkgroups are named on a card's pencil, in Heard or by
                  CSV import, and Record calls records each call as it
                  plays, one conversation to a file
    recordings.py    the Recordings screen, the fifth page: chips for
                  Recordings, Saved songs and Re-cuts, each with its count,
                  over the list as cards (Sort; multi-select; Space plays,
                  Delete deletes), beside the card picked from 1100 px and
                  over it below: its heading with Show in folder and
                  Delete, two tabs - the Songs pane and Remove silence - or
                  a note saying why it cannot be cut, and the player at the
                  foot, under Save ticked songs and outside what scrolls,
                  so a short window never hides it. + and - in the list
                  zoom it. One status line at the foot says what was written
                  and what was refused. Delete is the Recycle Bin, asked
                  once, a recording with its notes. Every decision is in
                  audio/extract.py and audio/catalog.py. The main window
                  mutes the radio while it is the page showing, through the
                  listening screen's own Mute box, and leaving it stops the
                  player
    songreview.py    the Songs pane: what the rule found in the selected
                  recordings, ticked as it left them, the songs laid along
                  the foot of the player's strip, and the two boundaries
                  set from where you are listening, in an editor shown once
                  a song is picked. Edits are kept per recording across a
                  change of selection and a Refresh
    widgets/      spectrum.py, waterfall.py, meter.py,
                  frequency.py (the digit readout, and three ways to move
                  it: the wheel, a click on the top or bottom half of a
                  digit, and the step buttons the view puts either side),
                  colormaps.py, axes.py, aircraftcard.py,
                  signalcard.py (`PickCard`, the frame both Discover lists
                  share: clicked anywhere to listen, its button a dim ▶
                  lit on hover, focus or the card last picked; and
                  `card_text`, the title and the line under it),
                  cardgrid.py (the cards in as many columns as the width
                  holds, up to four: `columns_for`; top-aligned, or with
                  `fill_rows` each row as tall as its tallest card),
                  elided.py (a one-line label that ends in "…" rather
                  than widening its card, measured to the fraction of a
                  pixel; `ClampedLabel`, prose held to a fixed number of
                  lines - the band's description on the listening screen;
                  and `PhraseLabel`, a line of facts that wraps between
                  them, never after a separator - the aircraft cards),
                  trunkcard.py (one call on a trunked system, and every
                  word the Trunked page says, as plain functions - which
                  badge, why it is silent, what the status line reads -
                  and `CallLinger`, how long an ended call's card stays;
                  its badges are links into Learn),
                  digitalnotice.py (the listening screen's offer to set
                  up the voice decoder on a digital channel that has none,
                  with the Trunked page's confirmation),
                  trunknotice.py (the listening screen's word that the
                  channel is a control channel, under the pager log, with
                  the way to the Trunked page),
                  bookmarkpopup.py (the Listen page's naming pop-up under
                  *Bookmark frequency*: name, and group from Standard,
                  saved only on Save; Edit and Remove on a saved one),
                  bookmarkcard.py (a saved frequency as a card: its title
                  and line as plain functions, the band's own mode not
                  named twice; on the Bookmarks page a pin, a pencil and a
                  ▶ that stays a glyph, on Discover the ▶ alone),
                  activitycard.py (one watched channel: how busy, what it
                  sounded like, Hold and Skip - updated rather than rebuilt,
                  because its numbers change five times a second and its
                  buttons must not move),
                  stationpanel.py (what the station says about itself, as
                  one panel beside the band, in two lines: who it is - the
                  source, the name, the programme type - then what it is
                  playing, with the HD, STEREO, MONO and TRAFFIC flags
                  along the top. `station_info` decides what it says and is
                  a plain function over a frame; `BadgeHold` decides how
                  long a flag keeps its place, against an injectable
                  clock, because a per-frame measurement painted 30 times
                  a second strobes),
                  planemap.py (the aircraft map, and `AutoFrame`: where
                  it looks and when it may move - only when an aircraft
                  nears the edge, drawing in only after 30 s, gliding
                  either way, and the user's once they zoom or drag),
                  pagerlog.py,
                  player.py (the page's player: `Track`, one recording
                  however many files the cap split it into; `Strip`, the
                  recording drawn as its verdicts, clicked or dragged to
                  seek, zoomed by buttons or the wheel down to ten seconds
                  across, with a ruler of the times in view and a page
                  turned after the head while it plays - the view's
                  arithmetic is plain functions (`fit_view`, `zoom_view`,
                  `follow_view`); and `PlayerPanel` - back 10 s, play,
                  forward 30 s, the clock, the zoom and its scrollbar, and
                  a volume. The one place the app decodes audio
                  (QtMultimedia), to listen and never to cut),
                  recordingcard.py (a recording, saved song or re-cut as a
                  card: what it is titled, the facts under it, the order
                  Sort puts them in, as plain functions, and the delegate
                  that paints them),
                  icons.py (Segoe Fluent Icons code points by name, in
                  ordinary strings; Qt falls back to the icon font for any
                  private-use character, so no widget sets a font for one),
                  flow.py (a row of buttons that wraps rather than widening
                  the window - the Discover band chips, which side by side
                  were 1312 px of a 900 px window, its type chips, and its
                  Scan row, whose options `push_last` keeps at the right
                  until they have to drop under it),
                  panel.py (the sectioned, level-gated control column: it
                  measures the width its widest row needs and is a splitter
                  pane the user can widen from there. Each heading also
                  folds the rows under it away, so three things can hide a
                  row and all three have to agree),
                  help.py (a control's own name as the way in to what it
                  means: the clickable caption and the question mark for
                  rows that carry their own text),
                  viewspan.py (how much of the captured window is on screen:
                  the zoom and pan arithmetic, and the wheel, drag and click
                  the spectrum and the waterfall share),
                  rangepicker.py (the whole dial as tick boxes, at Expert:
                  what each stretch is labelled, what window it will really
                  be swept through, and how long the sweep will take)
    assets/       the application's own artwork: bettersdr.ico, compiled
                  from BetterSDRLogo.svg and committed, plus the Windows
                  app id that stops the taskbar showing Python's icon
drivers/win-x64/  bundled RTL-SDR Blog driver V1.4.0 (committed on purpose)
packaging/        the two entry-point shims a frozen build needs, and
                  nothing else. `bettersdr/app.py` imports its siblings
                  relatively, which resolves to nothing when it *is* the
                  frozen __main__ - so these import the package properly
                  and hand over. Not part of the radio
BetterSDR.spec    the PyInstaller recipe: one folder, two executables, one
                  module archive between them
BetterSDR.cmd     the front door, and the only name a user needs. Finds a
                  Python and runs tools/setup.py: installs the first time,
                  opens the app every time after. A script rather than a
                  program, because Smart App Control blocks the latter
Getting Started.txt  the install, in four steps, in plain text so it can be
                  read in the folder before anything is installed. Step 3
                  is Zadig, and it is the step everything else depends on
tools/
  setup.py        what BetterSDR.cmd runs. Two things at once on purpose:
                  the installer on the first run, the launcher on every one
                  after - see the warm path in `main`. Standard library
                  only; it is what runs before anything is installed
  build_app.py    builds the packaged application and then checks what came
                  out: every file, and every module, in the bundle
  check_bundle.py runs the application out of the bundle with a bare
                  interpreter, because the executable itself is blocked
  make_icon.py    compiles ui/assets/bettersdr.ico from the logo. Run by
                  hand; its output is committed
  build_basemap.py  compiles ui/basemap/us.bsm from Natural Earth and the
                  US Census. Run by hand; its output is committed, so nothing
                  at runtime parses a shapefile or downloads anything
  screenshots.py  photographs every page of the real window at every
                  level, offscreen, on the real dongle after a real scan:
                  how the redesign is shown to the user between pages.
                  `--sizes common` repeats it at the window's minimum and
                  maximised on five common screens (logical pixels, which
                  is what display scaling leaves the app). `--topic`
                  photographs Learn articles after its home page, and
                  `--search` the page with a search typed in.
                  Silent, writes no settings, and works on copies of the
                  bookmarks, history and talkgroup names. Needs BetterSDR
                  closed, since that holds the dongle
tests/
  synth.py        synthetic IQ generator — most tests need no hardware
  synth_adsb.py   Mode S bursts; synth_pocsag.py  pager transmissions;
                  synth_flex.py  a FLEX frame in any of the four modes;
                  synth_p25.py  a P25 control channel, C4FM or the simulcast
                  form, at any window rate
  fake_dsdneo.py  a stand-in for the voice decoder, run as a real child
                  process: the IQ socket, the audio layout and the control
                  API as dsd-neo's source describes them
  synth_audio.py  what a demodulator hands over: speech with a syllable
                  rhythm and a wandering pitch, sustained music, a tone, an
                  FSK bit stream, static and a dead carrier. Also what a
                  synthetic station plays, for `test_repro.py`
```

### Threading model

Three threads, one direction of data flow, no locks on the hot path:

1. **Reader thread** — `rtlsdr_read_sync()` in a loop into a preallocated ring buffer. `read_sync` is the default because it releases the GIL inside the C call and lets the scanner retune synchronously between reads, so one mechanism serves both listening and scanning. It has one cost, and exactly one thing cannot pay it: between two reads no USB transfer is in flight, and **HD Radio does not decode through that gap**. `Reader.set_gapless` switches to `rtlsdr_read_async`, which keeps several transfers queued, for the length of an HD session only. librtlsdr calls the read callback on the reader thread, so `Device` still has exactly one owner either way — but **no device call may be made from inside that callback**: libusb is not reentrant, so a control transfer issued from within its own event handling returns `LIBUSB_ERROR_BUSY`, librtlsdr prints `r82xx_set_freq: failed=-6` and carries on, and the radio silently does not retune. A pending command ends the stream instead.
2. **DSP thread** — consumes blocks; writes audio into the sounddevice jitter buffer and display frames into a single-slot mailbox. **Scanning runs on this same thread**, taking turns with listening rather than adding a consumer: two things draining one ring would each get half the samples. Audio stops for the length of a sweep, so scan-time starvation cannot pollute the underrun count that reports real faults.
3. **Qt GUI thread** — a 30 Hz timer reads the latest mailbox value. Never blocks, never touches the device, drops frames rather than queueing them.

Device control calls are serialised through a command queue consumed by the reader thread between reads. **Never call into `Device` from the GUI thread.**

## Conventions

### Threads and the device

- **`Device` is not thread-safe by design.** The reader thread owns it. Do not add
  locks; use `Reader.submit()` / `.tune()` / `.set_gain()`, which run the call
  between reads. `tests/test_reader.py` asserts that only the `sdr-reader` thread
  ever touches the device.
- **A device command that raises must never kill the reader thread.**
  `_drain_commands` catches every exception: a rejected command is a diagnosable
  condition, never a reason to stop pumping samples. It once unwound leaving
  `errors` at 0 and `last_error` at None, so the app went deaf with nothing
  upstream able to say why.
- **The GUI owns no threads and never touches `Device`.** `ui/` reads
  `Engine.latest()` on a 30 Hz timer and nothing else. Anything that needs the radio
  goes through `Engine`, which serialises it onto the right thread.
- **The mailbox drops frames; it does not queue them.** A GUI that stalls should
  resume with the current picture, not work through a stale backlog.
- **Anything that runs on the reader thread stops the radio.** A gain probe is
  340 ms of it. Park the audio sink around such work rather than let the underrun
  count absorb it, and size the work in time so it does not grow tenfold when the
  window narrows.

### DSP

- **DSP stages are stateful and block-oriented.** Anything with history carries it
  across calls and exposes `reset()`. Demodulators buffer whatever does not divide
  evenly into their decimation chain, so USB read sizes stay independent of DSP
  arithmetic.
- **No Python loops over samples.** Everything in `dsp/` is vectorised NumPy. The
  conversion path runs on every sample the app ever sees.
- **Anything sized for 2.4 MS/s is a latent bug.** Buffer sizes, block sizes and
  step plans get written against the default rate and quietly break when the window
  narrows. Express them as a duration or a fraction of the rate, and check the
  answer at 240 kS/s as well as at 2.4 MS/s.
- **PSD levels are calibrated dBFS.** A full-scale tone reads 0 dB whatever the FFT
  size or window, so a detection threshold means the same thing at every display
  setting. The scanner and the display share `dsp/psd.py` deliberately: if the
  detector measured the band differently from the picture, "the app found a signal I
  can't see" becomes possible, and explainability is the product.
- **Audio may have two channels.** Anything downstream of a demodulator takes
  `(frames,)` or `(frames, channels)` and works along the frame axis. A stage that
  derives a control signal — a gain, a gate, a noise estimate — derives **one** from
  all the channels and applies it to all of them, or else mixes down and says so.
  Independent per-channel control is a stereo image that wanders, which is a
  stranger fault than any level error.
- **The audio chain owns the end of the path, not the demodulator.** Volume and the
  final limiter come after the AGC, so a gain rider has the full range to work with
  and the volume slider still does something. Every demodulator the engine builds
  gets `volume=1.0` and `clip=False`.
- **An optional stage costs one boolean test when it is off.** `FrontEnd` and
  `AudioChain` return the block they were handed — the same object — when nothing is
  enabled, so the whole Phase 3 feature set is free on a default install. Anything
  added there must keep that property.
- **A decoder that taps the demodulator gets a slot of its own.** RDS and the
  pager decoder both want the point between the discriminator and the
  de-emphasis, and their attach conditions happen to be mutually exclusive — so
  one shared slot would work right up until it didn't, and the failure would be a
  feature that silently stopped working. `mpx_sink` and `data_sink` are separate
  for that reason and no other. **Two decoders that are wanted at once are one
  listener, not two.** POCSAG and FLEX attach on the same channels, and which
  one a channel carries is not something the band plan can say — so
  `decode/pager.py` runs both behind one `process` and the slot still has
  exactly one occupant. The fan-out lives in `decode/`, not in the engine,
  because the engine's job is to attach one thing to one slot.
- **A block-at-a-time reader is not a continuous one, and two decoders care.** Every
  analog mode, the scanner and ADS-B start each block fresh. An OFDM receiver tracks
  a frame across blocks, and a FLEX frame is sliced whole from one anchor, so what
  matters to them is how *often* the stream is discontinuous, not how much is
  missing — and the capture percentage cannot see the difference. Anything that has
  to follow a signal across block boundaries needs `Reader.set_gapless`. **And a
  stream restart is longer than the jitter buffer** — two underruns per retune
  against none on block reads — so the pager decoder earns the stream by reading a
  frame rather than being given it on attach, and every excursion that borrows the
  radio takes it back first, where `_end_hd` is called.

### The radio as a shared resource

- **Gain belongs to the band, not to the session.** How loud a band is has nothing
  to do with how loud the last one was, and the difference measures 30 dB between FM
  broadcast and AM. Any moment the front end is pointed at something materially
  different — a new band, a new window, a card clicked in Discover — re-measures.
  `Engine.auto_gain` de-duplicates, so callers may ask freely.
- **A feature that borrows the radio gives back everything it took, and changes
  nothing the user can see while it holds it.** A sweep, the aircraft screen and a
  trunked session all park the tuner somewhere else; none may move `center_hz`,
  `mode` or the audio path, because a view arriving mid-excursion reads exactly
  those to set itself up. A retune does not empty the ring, so anything that
  decodes across one fences out what was captured before it.
  What was borrowed is restored in the order it was taken — window, then frequency,
  then a fresh gain measurement at the frequency being returned to.
  **A request made while the radio is out is what comes back, not a change
  now.** A card pressed mid-sweep tunes and asks for its band's window before
  the DSP thread has ended the sweep. So `set_sample_rate` records the request
  as the window to hand back, under `_loan_lock`. The sweep returns to
  `center_hz`, not to where it started, and the window handed back is checked
  against it. The listening screen's re-check is `Engine.guard_window`, never
  `set_sample_rate(engine.sample_rate)`, which mid-sweep is the borrowed rate.
  Without this, 2 m opened at the AM band's 240 kHz (Amendment 27, step 3).
- **The window width is a correctness setting, not a display preference.**
  `frontend.safe_sample_rate` guards every path that picks a frequency, and it only
  ever narrows — so a deliberate choice survives unless it would put the
  upconverter's oscillator on screen instead of a station.
- **A sweep must take nothing from the band it was listening to** — not its window
  and not its gain. Both leaked once, and both produced measurements that looked
  ordinary and were wrong.
- **Recording is written from the ring, not from the audio path.** The clock drift
  correction resamples by up to 0.5%, which is right for listening and wrong for
  anything anybody might later measure.

### What the app says

- **Diagnostics are pure logic.** `doctor.py` has no UI imports so both the CLI and
  the wizard share it. Keep it that way.
- **User-facing strings avoid jargon.** `doctor.py` remedies are written for someone
  who has never heard of a USB driver. No dB values, no "demodulator", no acronyms
  in Simple mode.
- **The classifier says why, and says when it is unsure.** Every `Signal` carries
  `reasons`; a card with `certain` false is badged BEST GUESS. "Unknown signal" and
  "Unmodulated carrier" are valid, non-embarrassing answers, and a confident wrong
  one costs trust in every other line on the screen.
- **A measurement that cannot be trusted is not reported.** The calibration
  assistant refuses rather than returning a confident number derived from a
  wandering reference — same principle as "Unknown signal".
- **A classification the app has since disproved must not stay on the card.** Where
  a later, more direct measurement contradicts an earlier inference, the inference
  loses — and says so — rather than both being displayed and left to the reader.
  "Unmodulated carrier" over a badge reading Voice is the app contradicting itself
  on one line.
- **Two weak signals agreeing beats one strong one, where neither can be trusted
  alone.** A song is only saved if the station named it *and* the audio sounded like
  music. Either on its own is wrong in a way the other catches.
- **What a station transmits is data, not truth, and it repeats.** Anything read off
  RDS has to survive a slogan shaped exactly like a song title, a title that
  scrolls, and the same string coming round every four minutes all afternoon.
  `decode/songtag.py` answers "is this the station or the programme" from *elapsed
  time* rather than from the string, because no rule about the string itself can
  separate them.
- **A feature that runs unattended states its limits before it starts, and reports
  why it stopped.** A control claiming to be recording when it is not is worse than
  no control.
- **A manual recording is what you heard; an unattended one is not.** `record.py`
  writes `AudioChain.process`, volume and all. Repro-Radio writes `AudioChain.body`
  — after the AGC, before volume and mute — because a folder of files recorded at
  whatever the slider happened to be at is unusable, and muting the speakers must
  not produce hours of zeros. **The format is the user's, and it is one decision.**
  `ReproSettings.file_format` picks between `encode.Mp3Recorder` and
  `record.AudioRecorder`, which share `record._Recorder`, so the caps, the disk
  guard and the renaming are one implementation either way; the bit rate, the
  15 kHz band limit and whether a saved song can carry ID3 tags all follow from
  that one answer rather than being offered as four more rows. A recording keeps
  the format it was opened in, because the drop-down can be moved while a file is
  running and a `.wav` name over a stream of MP3 frames is a file nothing will
  play. **Only the unattended one has a button now**: a
  Record audio button beside Repro-Radio was the same feature offered twice and
  worse the second time, so the listening screen drives `record.py` for raw IQ
  only and Repro-Radio is how the app records sound.

### Data, not code paths

- **The band plan is data.** `scan/bandplan/us.yaml` drives the ribbon, the auto
  mode/bandwidth on tuning, and the classifier. A second region is a second file,
  not a second code path. Same bargain for the Learn glossary and the basemap: a
  rewrite for a different audience, or a second language, is a second file.
  `ui/learn/glossary.yaml` carries the articles, their aliases, their
  cross-references and where each control lives, in the order a beginner meets
  them — which is why the home page browses by category rather than offering an
  A-Z.
- **A channel has two names and both ship.** "Channel 16" is what somebody on a boat
  says; "International Distress, Safety and Calling" is what the rule book and the
  chart say, and it is the phrase to search for. The friendly one is shown at every
  level and the official one from Standard up — the same progressive disclosure as
  the controls, applied to words.
- **A channel list is listed, never counted off the raster.** CB channel 23 sits
  above 24 and 25, marine channels carry an A where the US uses the ship half of a
  duplex pair simplex, and NOAA numbers its seven channels out of frequency order.
  Every channel must also land on its band's raster, because `snap` and `channel`
  are two answers to the same question and a click that tunes somewhere the app then
  refuses to name is the NOAA-at-162.537 fault again.
- **"Unallocated" is not the same as "nothing here".** Half the tunable dial is
  licensed to somebody, and `allocations` in the band plan says to whom — read only
  where `find` came back empty, and only from Standard upwards. They are
  deliberately not `Band`s: a band is a promise that the app has something to offer
  there, and it carries a mode, a raster and a place on the ribbon that none of this
  wants.
- **Nothing is fetched while the app is running; what it needs, it carries.** The
  aircraft map's basemap is 400 KB of public-domain vectors compiled into the
  package, not tiles — because a tile is a network request, a service that can go
  away and an attribution obligation, in an application whose whole claim is that it
  works off a dongle and a laptop. Same bargain as `drivers/win-x64/`.
  **There is one exception, and it is a button.** The trunked voice decoder,
  dsd-neo, is released every week or two, so it is not committed. The
  Trunked page's *Set up voice...* fetches the newest stable release from its
  authors' GitHub, never `nightly`. It asks one confirmation first, stating
  the version, the download, the room it takes, the folder and the licence,
  and it checks the download against the published sha256 before unpacking.
  Nothing else is fetched, nothing is fetched without that press, and the
  request names the app and nobody else (User-Agent `BetterSDR`). It is
  also the one new binary the app puts on disk and runs, so a refusal by
  Smart App Control is reported in setup's words, on the page that
  installed it.

### The interface

- **A colour is a token, and a widget says what it is.** Nothing in `ui/`
  types a hex value the theme owns: Python uses `theme.C`, a stylesheet uses
  `@token` through `theme.qss()`, and a widget that is a primary button, a
  chip or a card gets `theme.set_role` rather than a rule of its own. A page's
  stylesheet holds only what is particular to that page. Domain palettes -
  the map, the verdict strip, the meter's gradient - are their own business.
  `tests/test_shell.py` fails if a retired palette colour comes back.
- **A page reads at every common screen size, not one monitor's.** Windows'
  display scaling makes a 1920 x 1080 laptop at 150% a 1280 x 720 window,
  so the same machine can want one column at one setting and three at the
  next. Layouts take their shape from the room they are given: columns
  from `cardgrid.columns_for`, rows that wrap (`FlowLayout`), lines that
  elide (`ElidedLabel`), a picker that gives way on a short window. Every
  page of the redesign is photographed at `--sizes common` before it is
  shown.
- **Hover text is wrapped, because Qt will not.** A plain tooltip is drawn
  on one line until it is wider than the whole screen, which on a 2560
  monitor was 1,400 px of explanation (2026-12-19). Every tooltip in `ui/`
  goes through `theme.hover_text` - `setToolTip`, `setTabToolTip`, a model's
  tooltip role and `QToolTip.showText` alike - and `tests/test_tooltips.py`
  fails a file that sets one any other way, short literals excepted. Not
  an application-wide event filter: that is a Python call, and a grab of
  the interpreter lock, for each of ~3,000 events a second. A tooltip is a
  sentence; the explanation is the Learn article behind the control's name.
- **Fusion, always.** The Windows 11 style draws parts of itself from the
  system's light or dark setting, which put white drop-downs in a dark app
  on a light-mode Windows; Fusion draws only from the palette and the sheet,
  so the offscreen screenshot is the window.
- **The radio is on every page, so its sound control is too.** The bar's
  volume and speaker button are bound to the listening screen's slider and
  Mute box, which are not in the column any more and are still the one
  record of both - the Recordings page's mute still goes through that box
  (`ListenView.hold_mute`), and the bar only shows it. The launch silence is
  a Play button: not started is not muted, and showing either as the other is
  the app misdescribing its own speakers.
- **Discover is the landing screen at every level.** Opening on a spectrum is what
  every other SDR application does; being shown a list of what is actually out there
  is the argument this one is making.
- **The app opens silent, and a person's choice is what starts the speakers.**
  The frequency it opens on was chosen by the settings file, not by the user this
  morning, so playing it at launch means greeting somebody with static.
  `Engine.start_audio` lifts that silence, from three places: the listening screen
  appearing (`MainWindow._show_page`), a monitor session starting with audio, and
  the ▶ on the now-playing bar. Nothing puts it back - the radio goes on playing
  behind Discover afterwards, because by then it is what was chosen. Until it is
  lifted the bar shows ▶, never a speaker, because a speaker over silence is the
  app lying about its own state (`shell.sound_state`, `Engine.silent`).
- **What the station says about itself is a panel, not a caption.** RDS and HD Radio
  are the one place on the dial where the transmitter tells you who it is, and they
  used to arrive as two unheaded lines under the band description with the HD and
  stereo flags floating up beside the band name. `ui/widgets/stationpanel.py` is
  that information beside the band instead - which is also what lets it stop hiding
  rows, because a row coming and going in the header's vertical run moved the
  spectrum down the screen every time a station published its programme type. It is
  two lines and no more: who the transmitter is - the source, the name, the
  programme type, the callsign, and at Expert how well the subcarrier is being read
  - is one sentence in one size on one line, and the second line is what is being
  broadcast right now. A badge there means what it says or is not drawn: STEREO is
  read from the audio and not the pilot, MONO is a badge of its own rather than the
  absence of one, and a hollow HD badge is a station that carries HD against a
  filled one that is being decoded. **A badge also stays long enough to be read.**
  Every one of them is a per-frame measurement painted thirty times a second, and a
  station on the edge of the stereo threshold crosses it several times a second, so
  `BadgeHold` gives each one a floor on how briefly it can appear and a delay on it
  going away; the badge labels are relabelled rather than rebuilt, because a tooltip
  carrying the blend percentage changes on nearly every frame and tearing the label
  down to say so made it blink. Only tagged fields are called a song - RadioText
  gets no musical note, because a slogan is shaped exactly like a title and only
  `decode/songtag.py`'s elapsed time can tell them apart.
- **A list nobody can read is the same failure as a list that is wrong.** An indoor
  aerial fills the airband with 83 unmodulated carriers, every one of them real RF
  the app is right to report. `ui/results.py` is the answer: an order the user
  picks, and a chip per classification that puts a whole kind out of sight. Hiding
  is by the classifier's own label, so the filter is worded in the same plain
  English as the cards, and the chip and the status line both keep saying how many
  are held back — a filter that persists between sittings must never be mistakable
  for a sweep that found nothing.
- **The Discover list is walked from the listening screen, not reached back into.**
  The step buttons either side of the frequency readout move through what Discover
  is *showing* — its order, minus what its chips are hiding. `DiscoverView` emits
  what it draws and `ListenView.set_results` takes it; neither view knows the other
  exists, the same as every other crossing in `ui/`.
- **A gesture on a pane reports what it asked for; it does not act alone.** Both
  panes emit `viewChanged` and are told what to display, which is what stops the two
  of them drifting apart by a pixel per drag.
- **The window is what the radio captured; the view is what is on screen.**
  `ui/widgets/viewspan.py` expresses zoom and offset in fractions of the window
  rather than in hertz, so they still mean the same thing after a retune or a change
  of window width. Zooming is a display operation and makes no device call at all.
  The listening screen owns the one copy of it, because the spectrum, the waterfall
  and the ribbon must show the same span and none of them knows the others exist.
  **Zoom is a standing preference; a pan is about the window it was made in** — so a
  retune keeps the zoom and re-centres the pan.
- **Tuning into a new band adopts that band's mode and bandwidth**, but only on a
  change of band, so a deliberate choice survives retuning within one. In Simple
  mode there is no mode control at all, so without this an AM airband transmission
  would be demodulated as wideband FM and the app would look broken.
- **The band chips are the beginner's list; Expert gets the whole dial.** A short
  list of busy, legal, interesting bands is the right way in and the wrong ceiling.
  At Expert `bandplan.coverage` replaces the chips with every stretch between
  500 kHz and 1.766 GHz — replaces, because two selections on one screen with no way
  to tell which one Scan is about to use is worse than either alone. A chip is
  levelled like any other control (`scan: standard`), and one levelled out of
  sight hands the selection back to FM Radio rather than staying chosen unseen.
  **A chip is a name, not a band**: Trunked Radio is two bands, because the
  towers transmit at 769-775 and 851-861 MHz and one band spanning both
  would sweep 75 MHz of phones nobody pressed it for. Public Safety is two
  as well, 150.8-156 and 450-462.5 MHz, and its trunked half is the other
  chip.
- **A selection of ranges is what the user asked for; a sweep plan is not the same
  thing.** `bandplan.sweep_ranges` is the step between them. Touching stretches are
  merged, because stepping them separately covers the boundary twice; stretches that
  will be given *different windows* are never merged, because one window for both is
  wrong about one of them.
- **A sweep and a watch answer different questions, and the screen says which.**
  Scan asks "what is transmitting right now", which is right for broadcast bands and
  close to useless for the bands people want a scanner for. Monitor keeps sweeping
  and counts. Their orderings are not the same either, so the Order control offers
  different lists in the two modes rather than one list where half the entries
  silently fall back to another.
- **A control's own name is the way in to what it means.** `topic=` at a row's call
  site is one more word beside `level`, and for the same reason — explaining a
  control belongs where the control is declared, not in a second list that will
  drift out of step. Two captions read "Threshold" and two read "Depth", which is
  exactly why this cannot be a lookup keyed on the caption text.
- **Nothing may look clickable and then do nothing.** A caption is only made a link
  where `learn.has()` says there is an article, an inline `[[slug]]` with nothing
  behind it renders as plain prose, and a see-also chip for a missing article is not
  drawn. The failure this guards against is the one nobody reports: a renamed slug
  leaves forty captions looking normal and quietly never offering anything again.
  `tests/test_learn.py` reads every `topic=` in `ui/` and checks it.
- **The Learn tab is not level-gated, and that is deliberate.** Levels decide what
  you may change, never what you may understand. Somebody in Simple mode who has
  read the words "RF gain" somewhere is precisely the reader the tab exists for.
- **No control may be reachable only by the mouse wheel.** A wheel is a two-finger
  trackpad gesture on a laptop, which a beginner may never have used deliberately —
  so the digit readout is also two buttons per digit (upper half up, lower half
  down) and carries a step button either side. The step is the band's channel raster
  where it has one, and otherwise the largest fixed step that still fits inside the
  channel being listened through.
- **And no control may be changed by a wheel that was only passing over it.** The
  control column is forty rows deep, so the wheel is how it is read, and Qt gives
  the turn to whatever is under the pointer — which was a demodulation mode changed
  on the way past, with nothing said and the control off screen before the effect
  is heard. `panel.guard_wheel` fits every field with a filter: a spin box or a
  slider takes the wheel only once it has been clicked, and a closed drop-down
  never does, because a drop-down is scrolled by opening it and the open list is a
  window of its own. A refused turn is handed to the column rather than dropped —
  swallowing it stops the scroll dead wherever the pointer happens to be.
- **A press of an arrow has to move something the user can tell moved, and there are
  four ways it does not.** The arrows can be somewhere else — the moment a
  stylesheet touches a spin box Qt takes over laying its buttons out, and the
  Windows 11 style puts them *side by side*, up to the left of down, with four dead
  pixels above and below, so aiming at the top right corner steps the wrong way.
  It does the same with no stylesheet at all, so this is every page's problem,
  not the column's: the application sheet carries `theme.SPIN_ARROWS` for every
  spin box in the app, a page sheet that styles one must append it again
  (`panel.SPIN_ARROWS` is the same string), and `tests/test_spin_arrows.py`
  clicks each page's arrows under both styles, with and without the application
  sheet, and fails a source file that styles a spin box without it. The
  Trunked page's frequency box was reported dead on hardware for want of it.
  The step can be too small to see: 1 kHz of a bandwidth box that runs to 2500 is
  two hundred presses to double 200 kHz, so `proportional_step` makes it about a
  twentieth of the value, on a 1-2-5 ladder. The step can be finer than the hardware:
  a tuner's gain is chosen from a list of 29, not given as a number, so librtlsdr
  rounds 44.9 back to the 44.5 already in effect and the box then shows a gain the
  receiver is not running at — `next_gain_db` steps along `Engine.gains_db` instead.
  And the control can be one nothing is listening to: a threshold beside an unticked
  check box, or a floor pushed above its own ceiling. Each of those is greyed, which
  is the app saying so.
- **A typed number is one setting, not four.** Qt reports a spin box on every
  keystroke, so 1250 kHz entered by hand is 1, 12, 125 and 1250 — four demodulators
  rebuilt, or four retunes. `fit_to_column` turns keyboard tracking off for every
  field in the column, so what is reported is the number the user finished typing.
- **A name on the ribbon is measured, never estimated, and the one being listened to
  always wins.** Whether a label fits is a question about a font and a number of
  pixels, so it is answered with `QFontMetrics` and the view box's width. Names are
  collected first and drawn last, because whether one can be drawn depends on the
  others; `without_collisions` resolves them by rank, and the band, allocation or
  channel the receiver is actually on outranks everything, keeps its name even when
  it is wider than its own block, and is the only one drawn on a backing. Each lane
  is resolved separately.
- **A column's width is measured from the rows in it, never declared.**
  `fit_to_column` stops one field running away with the width; it does not make a
  fixed number enough for the widest *row*. `ControlPanel.fit_to_contents` asks the
  built layout, at Expert, with the scrollbar's own hint added — and every part of
  that sentence was wrong once. See **Amendment 21** in docs/PLAN.md.
- **A control hidden on its own leaves half a row behind.** `add_wide` wraps a
  control that carries a question mark, so `setVisible(False)` leaves the question
  mark floating with nothing to its left. `panel.set_row_visible` is how a view
  hides a row.
- **Three things can hide a row, and whoever ran last must not win.** Its level,
  its section being folded away, and the view's own reason - HD Radio on a build
  with no decoder, a status line with nothing to say. Each is recorded on the row
  and the visibility is derived from all three, because the view's reasons are
  re-applied on a 30 Hz timer and a bare `setVisible(True)` would reopen a section
  the user had just shut. Never call `setVisible` on a panel row; call
  `panel.set_row_visible`.
- **A heading goes when the section under it is empty, whoever emptied it.** The
  level taking every row and the view emptying every row look identical on screen
  - a title over a gap - so a heading is drawn only where some row is both at this
  level and filled. `set_row_visible` re-asks for itself rather than being told to,
  because a call site that had to remember could forget, and a heading over nothing
  reads as the app rather than as a bug.
- **A level and a fold answer different questions.** A level is how much of the
  radio somebody wants to be shown; a fold is which of it they are using this
  afternoon. Somebody at Expert listening to one FM station wants the whole dial
  available and none of it on screen, which no level can express. Folds are
  remembered per section by a key derived from the heading, and the column is
  measured with every one of them open - a row inside a folded section is not in
  the layout's minimum, exactly like a row below the current level.
- **A pane whose contents arrive later cannot be sized by its size hint.** A
  splitter opens at the hints of its panes, and stretch factors only decide how
  *extra* room is shared out. State the opening sizes, and give a pane the room its
  own click asked for.
- **The three stacked panes share `AXIS_WIDTH`.** A waterfall offset from the
  spectrum above it puts every frequency wrong by a few hundred kHz.
- **Never set a stylesheet on a `QScrollArea` viewport.** It drags every descendant
  through the stylesheet style, and `QLabel` is a `QFrame`, so each one starts
  painting a frame it never asked for. Use a palette, or name the content widget.
- **Widget logic that can be pure, is.** Colour maps, the digit arithmetic and the
  waterfall ring are plain functions tested without a window.
- **Nothing user-facing may leave the radio somewhere a beginner cannot get back
  from.** The bias tee asks first and is never restored from settings; the window
  width is clamped by `safe_sample_rate` whatever is remembered; a corrupt settings
  file is replaced by defaults rather than reported.
- **Tuning across a band is not listening to it.** `core/history.py` records a
  frequency only after `DWELL_SECONDS`, because the digit tuner emits one frequency
  per keystroke — the same argument as the scanner's persistence gate. The threshold
  must stay longer than the few seconds RDS and HD Radio take to name a station, or
  every entry would be promoted before anything could name it. A name therefore
  arrives through `name()` afterwards, never as an argument to `tune()`. Listening
  time is accrued from the view's own timer, so a station left playing behind the
  Discover screen accrues nothing, and `MAX_TICK_SECONDS` stops a minimised window
  coming back and claiming the hour.

### Install and packaging

- **The way in is a clone and a double-click, not a download.** Smart App Control
  refuses to start an unsigned program on a clean Windows 11 machine and offers no
  way past the dialog. `BetterSDR.cmd` hands a script to the signed `cmd.exe`, which
  runs a signed interpreter, which installs nothing but ordinary packages. Anything
  added to the setup path must keep that property: the moment it writes a new binary
  and runs it, it is back to being blocked.
- **Smart App Control stays on, and nothing the app prints ever suggests otherwise.**
  The reader is a beginner, and talking one of them out of a Windows security
  feature - one Windows will not let them switch back on without reinstalling it -
  is not a remedy this project is entitled to offer, however well it would work.
  Every block that can actually be hit has an honest alternative: the Mark of the
  Web, which `Unblock-File` clears, or a reputation lookup that has not caught up,
  which clears by itself and wants *try it again* rather than a setting changed.
  Where there is no fix, the remedy says so and says what to report. This is also
  the standing answer to the frozen build: signing is the way past it, not the
  user's security settings. `tests/test_setup.py` reads every remedy and checks.
- **The driver comes before the software, and the instructions for it are a text
  file in the checkout.** Zadig is step 3 of four in `Getting Started.txt`, done
  before setup ever runs, because a beginner whose first experience of the app is a
  failed driver check has already been told the thing does not work. `doctor.py` is
  the second line of defence now, not the first.
- **One name, two jobs, and the second has to feel like the second.**
  `BetterSDR.cmd` installs the first time and launches every time after. The warm
  path in `tools/setup.py` is what makes that true: one import probe, then the app,
  and none of the installation news. An installer that reprints four steps of
  progress on every launch is a launcher nobody believes.
- **`tools/setup.py` may import only the standard library.** It is what runs before
  anything is installed. This is not a style preference; an import of anything else
  is a script that cannot run on the machine it exists to set up.
- **A frozen build's entry point is a shim, never a module of the application.**
  `bettersdr/app.py` imports its siblings relatively, and as a frozen `__main__`
  that resolves to nothing — silently, with the whole package missing from the
  bundle and no warning anywhere. `packaging/` holds the two shims and nothing else.
- **Anything found by a path is found relative to the package**, with
  `Path(__file__).parent`, and the packaging collects it into the package's own
  folder. That one rule is why the band plan, the basemap, the glossary and the icon
  need no frozen-specific code at all — and it is checked by
  `tests/test_packaging.py` rather than assumed, because getting the destination
  wrong removes a feature without removing an import.
- **A build that reports success has written a folder, not a working program.**
  `tools/build_app.py` checks every file *and* every module in what it produced, and
  `tools/check_bundle.py` runs the application out of the bundle. Both exist because
  a bundle missing the entire application looked completely normal.

### Tests and style

- **Tests use synthetic IQ.** Plant a signal with known parameters, assert the
  pipeline recovers them. Hardware tests are a separate manual checklist in
  docs/PLAN.md — never in the automated suite.
- Line length 90, ruff with `E,F,I,UP,B,SIM`. Keep `ruff check .` clean.

## Git

The user commits from their editor; do not run state-changing git commands.
Ask rather than committing.

The DLLs in `drivers/win-x64/` are committed deliberately; bundling them is the whole point of the absolute-path load strategy.
So are `vendor/nrsc5/win-x64/nrsc5.exe` and `bettersdr/ui/assets/bettersdr.ico`,
for the same reason: what the program needs, it carries. `dist/` and `build/`
are not - they are outputs, and both are ignored. Nor is dsd-neo: it is
fetched on request into `%LOCALAPPDATA%\BetterSDR\plugins`, never into the
repository.
