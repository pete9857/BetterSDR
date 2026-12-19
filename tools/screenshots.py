"""Photograph every page of the real window, offscreen, with the dongle attached.

    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --levels expert --pages listen
    .venv/Scripts/python.exe tools/screenshots.py OUT_DIR --size 1240x800 --scan 0

The redesign (Amendment 27 in docs/PLAN.md) is steered from pictures: each
page is reworked, photographed at the levels it changes at, and shown to the
user before the next one is started. This is how the pictures are taken. It
opens the real `MainWindow` on the real engine, runs a real scan so Discover
has real cards on it, then shows each page at each level and saves the window
as `<level>_<index>_<page>.png` in OUT_DIR.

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
        "--scan", type=float, default=25.0, help="seconds of scan for Discover (0: none)"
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

    width, height = (int(n) for n in args.size.lower().split("x"))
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
        for level in levels:
            window._level_changed(int(level))
            for index, page in enumerate(window.PAGES):
                if wanted and page.lower() not in wanted:
                    continue
                window._show_page(index)
                pump(PAGE_SECONDS.get(page.lower(), 0.6) + 0.3)
                name = f"{level.name.lower()}_{index}_{page.lower()}.png"
                window.grab().save(str(args.out / name))
                print(args.out / name)
        window._show_page(window.DISCOVER)
        pump(0.3)
    finally:
        window.close()
        engine.stop()
        shutil.rmtree(scratch, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
