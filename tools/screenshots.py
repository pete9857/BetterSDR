"""Photograph every page of the real window, offscreen, with the dongle attached.

    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --levels expert --pages listen
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --size 1240x800 --scan 0
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --pages discover --sizes common
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --pages listen --freq 90.3
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --pages aircraft --adsb 60
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --pages trunked --trunk 854.4875
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --pages learn --topic squelch
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --pages bookmarks --edit

The redesign (Amendment 27 in docs/PLAN.md) is steered from pictures: each
page is reworked, photographed at the levels it changes at, and shown to the
user before the next one is started. This is how the pictures are taken. It
opens the real `MainWindow` on the real engine, runs a real scan so Discover
has real cards on it, then shows each page at each level and saves the window
as `<level>_<index>_<page>.png` in OUT_DIR.

`--sizes` photographs the same pages at several window sizes after the one
scan, named for the screen each stands for: `common` is the window's 900 x 600
minimum and the screens most people have, maximised - so less the taskbar and
the title bar. They are logical pixels, which is what Windows' display
scaling hands the app: a 1920 x 1080 laptop at 125% is the 1536 x 864 entry,
and at 150% the 1280 x 720 one. A page is not finished until it reads at all
of them. `--pick` marks the first Discover card as the one picked, so the
pictures show a lit card as well as resting ones. `--freq` tunes the listening
screen first, the way typing a frequency would, and waits `--settle` seconds
for the station to name itself: the settings file's frequency is wherever the
app was last left, which may be a stretch of AM with no station panel at all.
`--adsb` listens for aircraft for that many seconds before the pictures, so
the aircraft screen shows what the sky gave it rather than its empty state.
`--trunk` reads that control channel on the Trunked screen for
`--trunk-seconds` first, as Open system on a Discover card would, and
`--play-calls` follows the calls too - silently, like everything else here.
The session lasts while the Trunked screen is the page showing, so photograph
it with `--pages trunked`: any other page would end it. `--topic` opens those
articles on the Learn screen after its home page, a picture each, as a click
on a control's name would - so Back names the page before it - and
`--search` photographs the home page with that typed in the search box.
`--edit` photographs the Bookmarks page again with its editor open on the
first saved frequency, which is the page's other shape.

It changes nothing a person would notice afterwards. The speakers stay
silent (volume 0, and the launch silence is never lifted), no settings are
written, and the bookmarks, history and talkgroup names are read from copies
in a temporary folder, so a page that saves one writes to the copy.

Two things offscreen Qt needs that are not obvious: `QT_QPA_FONTDIR`, without
which it finds no fonts at all and every glyph is a box, and pumping the event
loop rather than sleeping, because the pages draw from timers.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE_SECONDS = {"listen": 2.5, "aircraft": 2.5, "trunked": 2.5}
# What a maximised window leaves of each screen: the taskbar (48 px) and the
# title bar (about 32) come off the height.
CHROME_PX = 80
COMMON_SCREENS = ("1280x720", "1366x768", "1536x864", "1920x1080", "2560x1440")


def window_sizes(sizes: str, size: str) -> list[tuple[str, int, int]]:
    """(tag, width, height) for each picture size asked for.

    `--sizes` names screens, and each is photographed as a window maximised
    on it; `min` is the window's own minimum. Without `--sizes`, `--size` is
    the exact window size and the pictures carry no tag, as they always did.
    """
    if not sizes:
        width, height = (int(n) for n in size.lower().split("x"))
        return [("", width, height)]
    names: list[str] = []
    for name in (n.strip().lower() for n in sizes.split(",")):
        names.extend(("min", *COMMON_SCREENS) if name == "common" else (name,))
    out = []
    for name in names:
        if name == "min":
            out.append(("900x600", 900, 600))
            continue
        width, height = (int(n) for n in name.split("x"))
        out.append((name, width, height - CHROME_PX))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path, help="folder for the pictures")
    parser.add_argument("--size", default="1400x900", help="window size, WxH")
    parser.add_argument(
        "--levels", default="simple,standard,expert", help="comma-separated levels"
    )
    parser.add_argument(
        "--pages", default="", help="comma-separated pages (default: every page)"
    )
    parser.add_argument(
        "--sizes", default="", help="screens, e.g. 1366x768,1920x1080, or 'common'"
    )
    parser.add_argument(
        "--scan", type=float, default=25.0, help="seconds of scan for Discover (0: none)"
    )
    parser.add_argument(
        "--pick", action="store_true", help="mark the first Discover card as picked"
    )
    parser.add_argument(
        "--freq", type=float, default=0.0, help="tune Listen to this many MHz first"
    )
    parser.add_argument(
        "--settle",
        type=float,
        default=15.0,
        help="seconds to let a --freq station name itself",
    )
    parser.add_argument(
        "--adsb",
        type=float,
        default=0.0,
        help="seconds to listen for aircraft first (0: the screen as it opens)",
    )
    parser.add_argument(
        "--trunk",
        type=float,
        default=0.0,
        help="read this control channel, in MHz, on the Trunked screen first",
    )
    parser.add_argument(
        "--trunk-seconds",
        type=float,
        default=30.0,
        help="seconds to read a --trunk control channel before the pictures",
    )
    parser.add_argument(
        "--play-calls",
        action="store_true",
        help="with --trunk, follow the calls as well (the speakers stay silent)",
    )
    parser.add_argument(
        "--topic",
        default="",
        help="comma-separated Learn articles to photograph after its home page",
    )
    parser.add_argument(
        "--search", default="", help="photograph Learn with this typed in its search"
    )
    parser.add_argument(
        "--edit",
        action="store_true",
        help="photograph Bookmarks again with its editor open on the first entry",
    )
    args = parser.parse_args(argv)

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
    sys.path.insert(0, str(ROOT))

    from PySide6.QtWidgets import QApplication

    from bettersdr.core.bookmarks import BookmarkStore
    from bettersdr.core.engine import Engine
    from bettersdr.core.history import History
    from bettersdr.core.native import RtlSdrError
    from bettersdr.core.settings import Settings, config_dir
    from bettersdr.core.talkgroups import FILE_NAME as TALKGROUPS
    from bettersdr.core.talkgroups import TalkgroupBook
    from bettersdr.ui.levels import Level
    from bettersdr.ui.main_window import MainWindow

    sizes = window_sizes(args.sizes, args.size)
    width, height = sizes[0][1], sizes[0][2]
    levels = [Level[name.strip().upper()] for name in args.levels.split(",")]
    wanted = {name.strip().lower() for name in args.pages.split(",") if name.strip()}
    args.out.mkdir(parents=True, exist_ok=True)

    scratch = Path(tempfile.mkdtemp(prefix="bettersdr-shots-"))
    for name in ("bookmarks.json", "history.json", TALKGROUPS):
        if (config_dir() / name).exists():
            shutil.copy2(config_dir() / name, scratch / name)

    app = QApplication([])
    settings = Settings()
    engine = Engine(sample_rate=2_400_000, fft_size=int(settings["fft_size"]))
    engine.volume = 0.0
    try:
        engine.start(int(float(settings["frequency_hz"])))
    except RtlSdrError as exc:
        shutil.rmtree(scratch, ignore_errors=True)
        print(f"No pictures taken: {exc}. Close BetterSDR first; it holds the dongle.")
        return 1
    engine.audio.volume = 0.0
    engine.start_audio = lambda: None  # the launch silence is never lifted

    window = MainWindow(
        engine,
        level=levels[0],
        settings=None,
        bookmarks=BookmarkStore.open(scratch / "bookmarks.json"),
        history=History.open(scratch / "history.json"),
        talkgroups=TalkgroupBook.open(scratch / TALKGROUPS),
    )
    window.resize(width, height)
    window.show()

    def pump(seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    try:
        pump(1.0)
        if args.scan > 0:
            window.discover._scan_clicked()
            pump(args.scan)
            if engine.scanning:
                window.discover._scan_clicked()
            pump(1.0)
        if args.pick and window.discover.listed:
            window.discover._picked(window.discover.listed[0].frequency_hz)
        if args.freq > 0:
            window.view.frequency.set_value(int(round(args.freq * 1e6)), notify=True)
            pump(args.settle)
        if args.adsb > 0:
            window._show_page(window.PAGES.index("Aircraft"))
            window.aircraft._receive_clicked()
            pump(args.adsb)
        if args.trunk > 0:
            window._show_page(window.PAGES.index("Trunked"))
            window.trunked.open_system(args.trunk * 1e6)
            if args.play_calls:
                window.trunked._play_clicked(True)
            pump(args.trunk_seconds)
        for tag, width, height in sizes:
            window.resize(width, height)
            pump(0.3)
            for level in levels:
                window._level_changed(int(level))
                for index, page in enumerate(window.PAGES):
                    if wanted and page.lower() not in wanted:
                        continue
                    window._show_page(index)
                    pump(PAGE_SECONDS.get(page.lower(), 0.6) + 0.3)
                    name = f"{level.name.lower()}_{index}_{page.lower()}.png"
                    if tag:
                        name = f"{tag}_{name}"
                    window.grab().save(str(args.out / name))
                    print(args.out / name)
                    extras = ()
                    if index == window.LEARN:
                        extras = _learn_pictures(window, args, pump)
                    elif index == window.BOOKMARKS and args.edit:
                        extras = _bookmark_pictures(window, pump)
                    if extras:
                        for suffix in extras:
                            extra = name.replace(".png", f"_{suffix}.png")
                            window.grab().save(str(args.out / extra))
                            print(args.out / extra)
        window._show_page(window.DISCOVER)
        pump(0.3)
    finally:
        window.close()
        engine.stop()
        shutil.rmtree(scratch, ignore_errors=True)
    return 0


def _bookmark_pictures(window, pump):
    """The Bookmarks page with its editor open, then closed again."""
    page = window.bookmarks_view
    if not page.store.entries:
        return
    page.edit(page.store.entries[0])
    pump(0.4)
    yield "edit"
    page.close_editor()


def _learn_pictures(window, args, pump):
    """The Learn screen's other states: a search, then each article asked
    for. A generator, so each is photographed before the next replaces it."""
    if args.search:
        window.learn.search.setText(args.search)
        pump(0.4)
        yield "search"
        window.learn.search.clear()
    for slug in (s.strip() for s in args.topic.split(",") if s.strip()):
        window._before_learn = window.LISTEN
        window.learn.show_topic(slug, from_app=True, came_from="Listen")
        pump(0.4)
        yield slug
    window.learn.show_home()


if __name__ == "__main__":
    raise SystemExit(main())
