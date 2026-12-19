"""The listening screen's offer to set up the voice decoder on a digital channel.

The words are plain functions and are tested as such. The install flow is
driven through the real widget, offscreen, against an installer that touches
neither the network nor the disk, because it is the one place this screen
fetches anything and the order of its steps - ask first, fetch only on yes,
tell the engine only once Windows has agreed to run it - is the point.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from bettersdr.core import plugins
from bettersdr.decode.dmr import DmrSniff
from bettersdr.decode.dmrvoice import DmrStatus
from bettersdr.ui.widgets import digitalnotice
from bettersdr.ui.widgets.digitalnotice import DigitalNotice, notice_text, wanted

RELEASE = plugins.Release(
    version="2.14.1",
    tag="v2.14.1",
    asset="dsd-neo-2.14.1-windows-x86_64.zip",
    url="https://example.invalid/dsd-neo.zip",
    size=9_100_000,
    sha256="0" * 64,
    unpacked_bytes=20_800_000,
    files=131,
)
INSTALLED = plugins.Installed("2.14.1", Path("C:/p/v2.14.1"), Path("C:/p/v2.14.1/x.exe"))
REPEATER = DmrStatus(DmrSniff(data=3, source="repeater"))
CONTROL = DmrStatus(DmrSniff(data=3, csbks=3, source="repeater", systems=(0, 3, 0)))


def _state(stage="idle", installed=None, **more) -> plugins.InstallState:
    return plugins.InstallState(stage=stage, installed=installed, **more)


def test_offered_on_a_digital_channel_with_no_decoder():
    assert wanted(REPEATER, _state())
    assert notice_text(REPEATER, _state()) == digitalnotice.OFFER
    assert "not included" in digitalnotice.OFFER and "asks" in digitalnotice.OFFER


def test_not_offered_where_there_is_nothing_to_play_or_nothing_to_do():
    assert not wanted(None, _state())
    assert not wanted(CONTROL, _state())
    off = DmrStatus(REPEATER.reading, enabled=False)
    assert not wanted(off, _state())
    assert not wanted(REPEATER, _state(installed=INSTALLED))


def test_it_says_where_the_install_is_and_why_it_failed():
    assert "GitHub" in notice_text(REPEATER, _state("checking"))
    progress = _state("installing", step="download", done=4_550_000, total=9_100_000)
    assert "4.5 of 9.1 MB" in notice_text(REPEATER, progress)
    failed = _state("failed", message="The download did not match.")
    assert wanted(REPEATER, failed)
    assert notice_text(REPEATER, failed) == "The download did not match."
    refused = _state("done", installed=INSTALLED, message="Windows would not run it.")
    assert wanted(REPEATER, refused)
    assert notice_text(REPEATER, refused) == "Windows would not run it."


def test_a_decoder_that_will_not_start_is_explained_here():
    status = DmrStatus(REPEATER.reading, error="The voice decoder stopped.")
    assert wanted(status, _state(installed=INSTALLED))
    text = notice_text(status, _state(installed=INSTALLED))
    assert text == "The voice decoder stopped."


class FakeInstaller:
    """`plugins.Installer`'s stages, moved by the test instead of by threads."""

    def __init__(self) -> None:
        self.state = _state()
        self.calls: list[str] = []

    def refresh(self) -> None:
        self.calls.append("refresh")

    def check(self) -> None:
        self.calls.append("check")
        self.state = _state("checking")

    def install(self) -> None:
        self.calls.append("install")
        self.state = _state("installing", step="download", total=RELEASE.size)

    def cancel(self) -> None:
        self.calls.append("cancel")
        self.state = _state()


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _notice(answer: bool) -> tuple[DigitalNotice, FakeInstaller, list[str], list[int]]:
    installer = FakeInstaller()
    notice = DigitalNotice(installer=installer)  # type: ignore[arg-type]
    asked: list[str] = []

    def confirm(text: str) -> bool:
        asked.append(text)
        return answer

    notice._confirm = confirm  # type: ignore[method-assign]
    done: list[int] = []
    notice.installed.connect(lambda: done.append(1))
    return notice, installer, asked, done


def test_nothing_is_fetched_until_the_question_is_answered_yes(app):
    notice, installer, asked, done = _notice(answer=True)
    notice.update_state(REPEATER)
    assert not notice.isHidden()
    assert notice.setup_button.isVisible() or not notice.isVisible()
    assert installer.calls == []
    notice.setup_button.click()
    assert installer.calls == ["check"]
    installer.state = _state("ready", release=RELEASE)
    notice.update_state(REPEATER)
    (prompt,) = asked
    # The listening screen's own words, and every one of the five facts.
    assert "digital radio channels like this one" in prompt
    assert "dsd-neo 2.14.1" in prompt and "9.1 MB" in prompt
    assert "removed again from the Trunked screen" in prompt
    assert "turn off" not in prompt.lower()
    assert installer.calls == ["check", "install"]
    # Asked once, however often the timer comes round meanwhile.
    notice.update_state(REPEATER)
    assert len(asked) == 1
    installer.state = _state("done", installed=INSTALLED)
    notice.update_state(REPEATER)
    assert done == [1]
    assert notice.isHidden()


def test_not_now_fetches_nothing(app):
    notice, installer, asked, done = _notice(answer=False)
    notice.update_state(REPEATER)
    notice.setup_button.click()
    installer.state = _state("ready", release=RELEASE)
    notice.update_state(REPEATER)
    assert len(asked) == 1
    assert installer.calls == ["check", "cancel"]
    assert done == []


def test_a_release_found_without_being_asked_for_is_not_asked_about(app):
    """The Trunked screen has an installer of its own; this one answers only its press."""
    notice, installer, asked, done = _notice(answer=True)
    installer.state = _state("ready", release=RELEASE)
    notice.update_state(REPEATER)
    assert asked == [] and installer.calls == []


def test_installed_but_refused_by_windows_does_not_tell_the_engine(app):
    notice, installer, asked, done = _notice(answer=True)
    notice.setup_button.click()
    installer.state = _state("ready", release=RELEASE)
    notice.update_state(REPEATER)
    installer.state = _state("done", installed=INSTALLED, message="Windows refused it.")
    notice.update_state(REPEATER)
    assert done == []
    assert notice.text.text() == "Windows refused it."
