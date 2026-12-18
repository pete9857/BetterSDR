"""Installing the voice decoder: what is fetched, what is checked, what is left.

No network: a fake stands in for GitHub, serving a release record and a zip
built here. The real release was looked at once by hand (2026-12-17) for the
shape of its record and its archive - see docs/FACTS.md - and that shape is
what these build.
"""

from __future__ import annotations

import hashlib
import io
import json
import threading
import zipfile
from pathlib import Path

import pytest

from bettersdr.core import plugins
from bettersdr.core.plugins import (
    DSD_NEO,
    Installer,
    InstallError,
    choose_release,
    install,
    installed,
    latest_release,
    uninstall,
    unpacked_size,
    zip_contents,
)

FILES = {
    "bin/dsd-neo.exe": b"MZ" + b"\0" * 5_000,
    "bin/SoapySDRUtil.exe": b"MZ" + b"\1" * 900,
    "lib/libdsd.dll": b"MZ" + b"\2" * 12_000,
    "share/doc/README.md": b"# dsd-neo\n" * 40,
}


def _zip(files: dict[str, bytes] = FILES, directories: bool = True) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if directories:
            for folder in ("bin/", "lib/", "share/", "share/doc/"):
                archive.writestr(folder, b"")
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _record(data: bytes, version: str = "2.14.1", **changes) -> dict:
    asset = {
        "name": f"dsd-neo-msvc-x86_64-native-v{version}.zip",
        "size": len(data),
        "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        "browser_download_url": f"https://example.invalid/v{version}.zip",
    }
    asset.update(changes.pop("asset", {}))
    record = {
        "tag_name": f"v{version}",
        "prerelease": False,
        "draft": False,
        "published_at": "2026-12-06T00:00:00Z",
        "assets": [
            {"name": "dsd-neo-linux-x86_64-v2.14.1.tar.gz", "size": 1},
            asset,
        ],
    }
    record.update(changes)
    return record


class FakeHttp:
    def __init__(self, data: bytes, record: dict | None = None) -> None:
        self.data = data
        self.record = record if record is not None else _record(data)
        self.ranges: list[tuple[int, int]] = []
        self.streams = 0
        self.fail: Exception | None = None

    def json(self, url: str):
        if self.fail is not None:
            raise self.fail
        assert url == DSD_NEO.latest_url
        return self.record

    def range(self, url: str, first: int, last: int) -> bytes:
        self.ranges.append((first, last))
        return self.data[first : last + 1]

    def stream(self, url: str):
        self.streams += 1
        for at in range(0, len(self.data), 4_096):
            yield self.data[at : at + 4_096]


@pytest.fixture(autouse=True)
def plugin_home(monkeypatch, tmp_path) -> Path:
    monkeypatch.setenv("BETTERSDR_PLUGINS", str(tmp_path / "plugins"))
    monkeypatch.delenv("BETTERSDR_DSDNEO", raising=False)
    return tmp_path / "plugins" / "dsd-neo"


def _leftovers(home: Path) -> list[str]:
    if not home.exists():
        return []
    return sorted(p.name for p in home.iterdir() if p.name.startswith("."))


# -- choosing a release --------------------------------------------------------


def test_the_windows_build_is_chosen_with_its_checksum():
    data = _zip()
    release = choose_release(_record(data))
    assert release.version == "2.14.1"
    assert release.tag == "v2.14.1"
    assert release.asset == "dsd-neo-msvc-x86_64-native-v2.14.1.zip"
    assert release.size == len(data)
    assert release.sha256 == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"prerelease": True}, "test build"),
        ({"draft": True}, "test build"),
        ({"assets": [{"name": "dsd-neo-linux.tar.gz"}]}, "no build for Windows"),
        ({"asset": {"digest": None}}, "no way to check it"),
        ({"asset": {"digest": "sha256:abc"}}, "no way to check it"),
    ],
)
def test_a_release_that_cannot_be_trusted_is_a_sentence(changes, words):
    with pytest.raises(InstallError, match=words):
        choose_release(_record(_zip(), **changes))


def test_the_nightly_is_never_what_is_asked_for():
    assert DSD_NEO.latest_url.endswith("/releases/latest")
    assert "nightly" not in DSD_NEO.latest_url


def test_the_user_agent_names_the_app_and_nobody_else():
    assert plugins.USER_AGENT == "BetterSDR"


# -- how big it is, before it is fetched ---------------------------------------


def test_the_unpacked_size_is_read_from_the_end_of_the_zip():
    data = _zip()
    http = FakeHttp(data)
    files, total = unpacked_size(choose_release(http.record), http)
    assert files == len(FILES)
    assert total == sum(len(v) for v in FILES.values())
    assert len(http.ranges) == 1


def test_a_directory_longer_than_the_tail_is_fetched_on_its_own(monkeypatch):
    data = _zip()
    monkeypatch.setattr(plugins, "_TAIL_BYTES", 40)
    http = FakeHttp(data)
    files, total = unpacked_size(choose_release(http.record), http)
    assert (files, total) == (len(FILES), sum(len(v) for v in FILES.values()))
    assert len(http.ranges) == 2


def test_something_that_is_not_a_zip_has_no_size():
    assert zip_contents(b"not a zip at all", 0) is None
    http = FakeHttp(b"x" * 500)
    assert unpacked_size(choose_release(_record(http.data)), http) is None


def test_the_latest_release_carries_its_sizes():
    data = _zip()
    release = latest_release(http=FakeHttp(data))
    assert release.files == len(FILES)
    assert release.unpacked_bytes == sum(len(v) for v in FILES.values())


@pytest.mark.parametrize(
    ("error", "words"),
    [
        (OSError("no route"), "connected to the internet"),
        (
            plugins.urllib.error.HTTPError("u", 403, "rate", {}, None),  # type: ignore[arg-type]
            "Try again in an hour",
        ),
        (
            plugins.urllib.error.HTTPError("u", 500, "oops", {}, None),  # type: ignore[arg-type]
            "error \\(500\\)",
        ),
    ],
)
def test_the_network_failing_is_a_sentence(error, words):
    http = FakeHttp(_zip())
    http.fail = error
    with pytest.raises(InstallError, match=words):
        latest_release(http=http)


# -- installing -----------------------------------------------------------------


def test_an_install_puts_the_program_where_it_will_be_found(plugin_home):
    data = _zip()
    http = FakeHttp(data)
    seen: list[str] = []
    found = install(choose_release(http.record), http=http,
                    progress=lambda step, done, total: seen.append(step))
    assert found.version == "2.14.1"
    assert found.executable == plugin_home / "v2.14.1" / "bin" / "dsd-neo.exe"
    assert found.executable.read_bytes() == FILES["bin/dsd-neo.exe"]
    assert (plugin_home / "v2.14.1" / "share" / "doc" / "README.md").is_file()
    assert seen[0] == "download" and "check" in seen and seen[-1] == "unpack"
    manifest = json.loads((plugin_home / "installed.json").read_text(encoding="utf-8"))
    assert manifest["licence"] == "GPL-3.0"
    assert manifest["sha256"] == hashlib.sha256(data).hexdigest()
    assert installed() == found
    assert plugins.executable() == found.executable
    assert _leftovers(plugin_home) == []


def test_a_download_that_does_not_match_is_thrown_away(plugin_home):
    data = _zip()
    http = FakeHttp(data, _record(_zip({"bin/dsd-neo.exe": b"other"})))
    release = choose_release(http.record)
    # The record describes one archive and the server sends another.
    with pytest.raises(InstallError, match="did not match"):
        install(release, http=http)
    assert installed() is None
    assert _leftovers(plugin_home) == []
    assert not (plugin_home / "v2.14.1").exists()


def test_an_archive_that_writes_outside_its_folder_is_refused(plugin_home):
    data = _zip({"bin/dsd-neo.exe": b"MZ", "../escaped.txt": b"!"}, directories=False)
    http = FakeHttp(data)
    with pytest.raises(InstallError, match="outside"):
        install(choose_release(http.record), http=http)
    assert not (plugin_home.parent / "escaped.txt").exists()
    assert installed() is None
    assert _leftovers(plugin_home) == []


def test_an_archive_without_the_program_is_refused(plugin_home):
    http = FakeHttp(_zip({"bin/other.exe": b"MZ"}))
    with pytest.raises(InstallError, match="does not contain bin/dsd-neo.exe"):
        install(choose_release(http.record), http=http)
    assert installed() is None


def test_cancelling_leaves_nothing_behind(plugin_home):
    http = FakeHttp(_zip())
    cancel = threading.Event()

    def progress(step, done, total):
        cancel.set()

    with pytest.raises(InstallError, match="Cancelled"):
        install(choose_release(http.record), http=http, progress=progress, cancel=cancel)
    assert installed() is None
    assert _leftovers(plugin_home) == []


def test_too_little_room_is_said_before_anything_is_fetched(plugin_home, monkeypatch):
    http = FakeHttp(_zip())

    class Usage:
        free = 1_000

    monkeypatch.setattr(plugins.shutil, "disk_usage", lambda _path: Usage())
    with pytest.raises(InstallError, match="not enough free space"):
        install(choose_release(http.record), http=http)
    assert http.streams == 0


def test_a_new_version_replaces_the_old_one(plugin_home):
    old = FakeHttp(_zip(), _record(_zip(), version="2.14.0"))
    install(choose_release(old.record), http=old)
    assert (plugin_home / "v2.14.0").exists()
    new = FakeHttp(_zip())
    found = install(choose_release(new.record), http=new)
    assert found.version == "2.14.1"
    assert not (plugin_home / "v2.14.0").exists()


def test_a_deleted_program_is_not_installed(plugin_home):
    http = FakeHttp(_zip())
    found = install(choose_release(http.record), http=http)
    found.executable.unlink()
    assert installed() is None


def test_removing_takes_the_whole_folder(plugin_home):
    http = FakeHttp(_zip())
    install(choose_release(http.record), http=http)
    assert uninstall()
    assert not plugin_home.exists()
    assert installed() is None
    assert uninstall()


def test_the_development_override_wins(monkeypatch, tmp_path):
    program = tmp_path / "dsd-neo.exe"
    program.write_bytes(b"MZ")
    monkeypatch.setenv("BETTERSDR_DSDNEO", str(program))
    assert plugins.executable() == program
    monkeypatch.setenv("BETTERSDR_DSDNEO", str(tmp_path / "missing.exe"))
    assert plugins.executable() is None


# -- running it ------------------------------------------------------------------


def test_windows_refusing_the_program_is_recognised():
    error = OSError("refused")
    error.winerror = 4551  # type: ignore[attr-defined]
    assert plugins.blocked(error)
    assert plugins.blocked(OSError("blocked by an Application Control policy"))
    assert not plugins.blocked(FileNotFoundError("missing"))


def test_the_remedy_never_suggests_switching_protection_off():
    spoken = " ".join(plugins.blocked_remedy("dsd-neo.exe").lower().split())
    assert "dsd-neo.exe" in spoken
    assert "smart app control" in spoken
    assert "turn it off" not in spoken
    assert "turn off" not in spoken
    assert "switch it off" not in spoken
    assert "does not help" in spoken  # about running as administrator


def test_a_program_that_will_not_start_is_found_after_installing(plugin_home):
    http = FakeHttp(_zip())
    found = install(choose_release(http.record), http=http)
    # Not a real program: Windows cannot run it, and says so as an error.
    problem = plugins.check_runs(found)
    assert problem is not None and "dsd-neo.exe" in problem


def test_the_childs_environment_is_ours_without_its_own_settings(monkeypatch):
    monkeypatch.setenv("DSD_NEO_CONFIG", "C:/somewhere/else.ini")
    monkeypatch.setenv("DSD_NEO_API_PORT", "9999")
    env = plugins.child_environment()
    assert "DSD_NEO_CONFIG" not in env and "DSD_NEO_API_PORT" not in env
    assert env["DSD_NEO_NO_BOOTSTRAP"] == "1"
    assert "PATH" in env or "Path" in env


# -- the page's installer --------------------------------------------------------


def test_the_installer_checks_then_installs(plugin_home, monkeypatch):
    monkeypatch.setattr(plugins, "check_runs", lambda found: None)
    installer = Installer(http=FakeHttp(_zip()))
    assert installer.state.stage == "idle" and installer.state.installed is None
    installer.check()
    installer.join(5)
    state = installer.state
    assert state.stage == "ready"
    assert state.release is not None and state.release.files == len(FILES)
    installer.install()
    installer.join(5)
    state = installer.state
    assert state.stage == "done" and state.message == ""
    assert state.installed is not None and state.installed.version == "2.14.1"
    assert state.fraction == 1.0


def test_the_installer_reports_a_refusal(plugin_home, monkeypatch):
    monkeypatch.setattr(
        plugins, "check_runs", lambda found: plugins.blocked_remedy("dsd-neo.exe")
    )
    installer = Installer(http=FakeHttp(_zip()))
    installer.check()
    installer.join(5)
    installer.install()
    installer.join(5)
    state = installer.state
    # Installed, and the page is told that Windows will not run it.
    assert state.stage == "done"
    assert "Smart App Control" in state.message


def test_the_installer_reports_a_failure_in_a_sentence(plugin_home):
    http = FakeHttp(_zip(), _record(_zip(), prerelease=True))
    installer = Installer(http=http)
    installer.check()
    installer.join(5)
    assert installer.state.stage == "failed"
    assert "test build" in installer.state.message
    installer.install()  # nothing to install: no release was found
    assert installer.state.stage == "failed"


def test_a_check_can_be_declined(plugin_home):
    installer = Installer(http=FakeHttp(_zip()))
    installer.check()
    installer.join(5)
    installer.cancel()
    assert installer.state.stage == "idle" and installer.state.release is None
