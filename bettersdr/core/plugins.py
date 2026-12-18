"""Programs BetterSDR does not ship, fetched only when the user asks for them.

There is one, and it is the voice decoder for trunked radio: dsd-neo, a
separate GPL-3 program by another author that decodes P25 Phase I and II
voice. Amendment 25 of docs/PLAN.md decided against committing a copy of it,
the way `vendor/nrsc5/` is committed, because it is released every week or
two and a committed copy would always be stale. Instead the Trunked page
offers to install it, says what that means first - the version, the size of
the download, the room it takes and where it goes - and only then fetches it
from the project's own GitHub release. That is the one exception to "nothing
is fetched while the app is running", and it happens only on a press of a
button that has already said what it will do.

Three rules, each one there because the other way round is a real failure:

* **Only a stable release.** `releases/latest` on the GitHub API never
  returns a pre-release, and the rolling `nightly` build is one. A release
  that is somehow marked as either is refused anyway.
* **Checked before it is unpacked.** The API publishes a sha256 for every
  asset; a download that does not match it is thrown away, and a release
  that does not publish one is not installed at all, because there would be
  nothing to check it against.
* **Unpacked beside the old one, then swapped in.** A failed or cancelled
  install leaves whatever was there before working, and nothing half-written
  is ever where the app looks for the program.

Standard library only, no Qt: this is called from the page, but it is about
files and HTTP, and `tests/test_plugins.py` drives it with a fake server.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

from .settings import APP_NAME, config_dir

# What GitHub's API is told is asking. It wants a name and nothing more; no
# address or account goes with it.
USER_AGENT = "BetterSDR"
HTTP_TIMEOUT_S = 20.0
# How much of a download to read at a time: the progress bar moves in steps
# of this, and it bounds what a stalled read holds in memory.
CHUNK_BYTES = 256 * 1024
# Room kept free on the disk beyond what the install itself needs, so that
# installing a decoder can never be what fills a drive.
SPARE_BYTES = 100 * 1024 * 1024
# How far from the end of a zip its directory can start and still be read
# with one request: the end record is 22 bytes plus a comment of up to 64 KB.
_TAIL_BYTES = 22 + 65_535
_END_RECORD = b"PK\x05\x06"
_DIRECTORY_ENTRY = b"PK\x01\x02"
# What Windows says when it refuses to run a program it does not recognise.
# Same code `core/native.py` matches for a refused DLL.
_POLICY_BLOCKED = 4551


@dataclass(frozen=True)
class Plugin:
    """Where a program comes from and what in its download is the program."""

    key: str
    name: str
    repository: str
    asset: re.Pattern[str]
    executable: str
    licence: str
    homepage: str
    # Overrides every installed copy, for development and for tests.
    environment: str

    @property
    def latest_url(self) -> str:
        return f"https://api.github.com/repos/{self.repository}/releases/latest"


DSD_NEO = Plugin(
    key="dsd-neo",
    name="dsd-neo",
    repository="arancormonk/dsd-neo",
    # The native MSVC build. The project also publishes Android, Linux and
    # macOS builds under the same release, and a nightly under its own tag.
    asset=re.compile(r"^dsd-neo-msvc-x86_64-native-v(?P<version>\d+(?:\.\d+)*)\.zip$"),
    executable="bin/dsd-neo.exe",
    licence="GPL-3.0",
    homepage="https://github.com/arancormonk/dsd-neo",
    environment="BETTERSDR_DSDNEO",
)


class InstallError(Exception):
    """Something the user can be told in a sentence, and what to do about it."""


# -- where things go ------------------------------------------------------------


def plugins_root() -> Path:
    """The folder every fetched program lives under, one folder each.

    `%LOCALAPPDATA%` rather than the settings folder: twenty megabytes of
    program is machine-specific, and a roaming profile should not carry it
    from computer to computer.
    """
    override = os.environ.get("BETTERSDR_PLUGINS")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / APP_NAME / "plugins"
    return config_dir() / "plugins"


def plugin_dir(plugin: Plugin = DSD_NEO) -> Path:
    return plugins_root() / plugin.key


def _manifest_path(plugin: Plugin) -> Path:
    return plugin_dir(plugin) / "installed.json"


@dataclass(frozen=True)
class Installed:
    """A program that has been fetched and unpacked."""

    version: str
    folder: Path
    executable: Path
    sha256: str = ""
    installed_at: float = 0.0
    source: str = ""


def installed(plugin: Plugin = DSD_NEO) -> Installed | None:
    """The installed copy, or None - never an exception.

    A manifest pointing at a program that is no longer there is the same as
    no manifest: somebody deleted the folder, and the page should offer to
    install it again rather than offer a decoder that will not start.
    """
    override = os.environ.get(plugin.environment)
    if override:
        path = Path(override)
        if not path.is_file():
            return None
        return Installed("development", path.parent, path)
    try:
        record = json.loads(_manifest_path(plugin).read_text(encoding="utf-8"))
        folder = plugin_dir(plugin) / str(record["folder"])
        executable = folder / plugin.executable
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not executable.is_file():
        return None
    return Installed(
        version=str(record.get("version", "")),
        folder=folder,
        executable=executable,
        sha256=str(record.get("sha256", "")),
        installed_at=float(record.get("installed_at", 0.0) or 0.0),
        source=str(record.get("source", "")),
    )


def executable(plugin: Plugin = DSD_NEO) -> Path | None:
    found = installed(plugin)
    return None if found is None else found.executable


# -- what the release is --------------------------------------------------------


@dataclass(frozen=True)
class Release:
    """One stable release, as much as can be known before downloading it."""

    version: str
    tag: str
    asset: str
    url: str
    size: int
    sha256: str
    published: str = ""
    # Read from the end of the zip with a byte range; None if that failed.
    unpacked_bytes: int | None = None
    files: int | None = None


class Http(Protocol):
    """The three things the installer asks of the network."""

    def json(self, url: str) -> Any: ...

    def range(self, url: str, first: int, last: int) -> bytes: ...

    def stream(self, url: str) -> Iterator[bytes]: ...


class UrllibHttp:
    """The real network, through the standard library."""

    def _open(self, url: str, headers: dict[str, str] | None = None):
        request = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, **(headers or {})}
        )
        return urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S)  # noqa: S310

    def json(self, url: str) -> Any:
        with self._open(url, {"Accept": "application/vnd.github+json"}) as response:
            return json.loads(response.read().decode("utf-8"))

    def range(self, url: str, first: int, last: int) -> bytes:
        # Both ends given: GitHub's storage refuses an open-ended range with
        # a 501, which was found on the first look at this release.
        with self._open(url, {"Range": f"bytes={first}-{last}"}) as response:
            if response.status != 206:
                raise InstallError("The server does not answer partial requests.")
            return response.read()

    def stream(self, url: str) -> Iterator[bytes]:
        with self._open(url) as response:
            while True:
                chunk = response.read(CHUNK_BYTES)
                if not chunk:
                    return
                yield chunk


def _network_error(error: BaseException) -> InstallError:
    if isinstance(error, InstallError):
        return error
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 403:
            return InstallError(
                "GitHub turned the request away for now, which it does when "
                "it has been asked too often from one place. Try again in an "
                "hour."
            )
        return InstallError(
            f"GitHub answered with an error ({error.code}). Try again later."
        )
    return InstallError(
        "Could not reach GitHub to fetch the voice decoder. Check that the "
        "computer is connected to the internet and try again."
    )


def choose_release(record: Any, plugin: Plugin = DSD_NEO) -> Release:
    """The asset worth installing out of one release record from the API.

    Pure, so the refusals can be tested without a network: a pre-release, a
    draft, a release with no Windows build and one whose build carries no
    checksum are each a sentence rather than a download.
    """
    if not isinstance(record, dict):
        raise InstallError("GitHub's answer was not a release.")
    if record.get("prerelease") or record.get("draft"):
        raise InstallError(
            "The newest release is a test build, and only finished releases "
            "are installed. Try again in a few days."
        )
    for asset in record.get("assets") or ():
        name = str(asset.get("name", ""))
        found = plugin.asset.match(name)
        if found is None:
            continue
        digest = str(asset.get("digest") or "")
        if not digest.startswith("sha256:") or len(digest) != len("sha256:") + 64:
            raise InstallError(
                f"The {plugin.name} release does not say what its download "
                "should contain, so there would be no way to check it. It was "
                "not installed."
            )
        return Release(
            version=found.group("version"),
            tag=str(record.get("tag_name", "")),
            asset=name,
            url=str(asset.get("browser_download_url", "")),
            size=int(asset.get("size", 0)),
            sha256=digest.split(":", 1)[1].lower(),
            published=str(record.get("published_at", "")),
        )
    raise InstallError(
        f"The newest {plugin.name} release has no build for Windows yet. Try "
        "again in a few days."
    )


def zip_contents(tail: bytes, tail_start: int) -> tuple[int, int, int, int] | None:
    """Read a zip's directory from its last bytes: (files, bytes, cd_start, cd_size).

    `files` and `bytes` are None-able in spirit: when the directory starts
    before `tail_start` they cannot be counted yet, and the answer is
    (-1, -1, cd_start, cd_size) so the caller can fetch exactly the
    directory. None means this is not a zip this function can read - zip64
    included, which a download this size never needs.
    """
    end = tail.rfind(_END_RECORD)
    if end < 0 or len(tail) - end < 22:
        return None
    (_, _, _, _, entries, cd_size, cd_start, _) = struct.unpack(
        "<4s4H2IH", tail[end : end + 22]
    )
    if entries == 0xFFFF or cd_start == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
        return None
    if cd_start < tail_start:
        return (-1, -1, cd_start, cd_size)
    directory = tail[cd_start - tail_start : cd_start - tail_start + cd_size]
    counted = _count_directory(directory, entries)
    if counted is None:
        return None
    return (*counted, cd_start, cd_size)


def _count_directory(directory: bytes, entries: int) -> tuple[int, int] | None:
    files = 0
    total = 0
    at = 0
    for _ in range(entries):
        if directory[at : at + 4] != _DIRECTORY_ENTRY or len(directory) < at + 46:
            return None
        fields = struct.unpack("<4s6H3I5H2I", directory[at : at + 46])
        size, name_length, extra_length, comment_length = fields[9:13]
        name = directory[at + 46 : at + 46 + name_length]
        if not name.endswith(b"/"):
            files += 1
            total += size
        at += 46 + name_length + extra_length + comment_length
    return files, total


def unpacked_size(release: Release, http: Http) -> tuple[int, int] | None:
    """How many files the download unpacks to, and how many bytes, if it can say.

    Read from the end of the zip with an explicit byte range - the central
    directory lists every file with its size - so the confirmation can say
    how much room the install takes before anything has been downloaded.
    """
    if release.size <= 0:
        return None
    first = max(0, release.size - _TAIL_BYTES)
    try:
        tail = http.range(release.url, first, release.size - 1)
        found = zip_contents(tail, first)
        if found is None:
            return None
        files, total, cd_start, cd_size = found
        if files < 0:
            directory = http.range(release.url, cd_start, cd_start + cd_size - 1)
            end = tail.rfind(_END_RECORD)
            entries = struct.unpack("<H", tail[end + 10 : end + 12])[0]
            counted = _count_directory(directory, entries)
            if counted is None:
                return None
            files, total = counted
    except (InstallError, OSError, ValueError, struct.error):
        return None
    return files, total


def latest_release(plugin: Plugin = DSD_NEO, http: Http | None = None) -> Release:
    """Ask GitHub for the newest stable release, and how big it is unpacked."""
    http = http or UrllibHttp()
    try:
        record = http.json(plugin.latest_url)
    except Exception as error:  # noqa: BLE001 - every failure is one sentence
        raise _network_error(error) from error
    release = choose_release(record, plugin)
    sizes = unpacked_size(release, http)
    if sizes is not None:
        release = replace(release, files=sizes[0], unpacked_bytes=sizes[1])
    return release


# -- installing -----------------------------------------------------------------


Progress = Callable[[str, int, int], None]


def _room_needed(release: Release) -> int:
    # The zip and what it unpacks to exist at once for a moment, and the old
    # version too until the swap. Unknown unpacked size: assume three times
    # the download, which is more than this one has ever needed.
    unpacked = release.unpacked_bytes or 3 * release.size
    return release.size + unpacked + SPARE_BYTES


def _safe_members(archive: zipfile.ZipFile, plugin: Plugin) -> list[zipfile.ZipInfo]:
    """Every member, refusing any that would land outside its folder.

    A zip may name `../../something` or an absolute path; extracting that
    would write wherever the archive's author chose. None of these releases
    has, and checking costs nothing.
    """
    members = archive.infolist()
    names = set()
    for member in members:
        name = member.filename.replace("\\", "/")
        parts = [part for part in name.split("/") if part]
        if name.startswith("/") or ":" in name or ".." in parts:
            raise InstallError(
                "The download contains a file that would be written outside "
                "its own folder, so it was not installed."
            )
        names.add("/".join(parts))
    if plugin.executable not in names:
        raise InstallError(
            f"The download does not contain {plugin.executable}, so this "
            "release cannot be used. It was not installed."
        )
    return members


def _write_manifest(plugin: Plugin, record: dict[str, Any]) -> None:
    path = _manifest_path(plugin)
    scratch = path.with_suffix(".tmp")
    scratch.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(scratch, path)


def install(
    release: Release,
    plugin: Plugin = DSD_NEO,
    http: Http | None = None,
    progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> Installed:
    """Download, check, unpack and swap in one release. Raises `InstallError`.

    `progress(stage, done, total)` is called as it goes - "download" with
    bytes, then "unpack" with files - from the calling thread. Setting
    `cancel` stops at the next chunk and leaves nothing behind.
    """
    http = http or UrllibHttp()
    report = progress or (lambda stage, done, total: None)
    cancel = cancel or threading.Event()
    home = plugin_dir(plugin)
    home.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(home).free
    if free < _room_needed(release):
        raise InstallError(
            f"There is not enough free space on the drive: the voice decoder "
            f"needs about {_megabytes(_room_needed(release) - SPARE_BYTES)} "
            f"and {_megabytes(free)} is free."
        )
    folder = f"v{release.version}"
    download = home / f".download-{folder}.zip"
    staging = Path(tempfile.mkdtemp(prefix=f".staging-{folder}-", dir=home))
    try:
        digest = hashlib.sha256()
        done = 0
        try:
            with open(download, "wb") as out:
                for chunk in http.stream(release.url):
                    if cancel.is_set():
                        raise InstallError("Cancelled. Nothing was installed.")
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    report("download", done, release.size)
        except InstallError:
            raise
        except Exception as error:  # noqa: BLE001
            raise _network_error(error) from error
        if done != release.size or digest.hexdigest() != release.sha256:
            raise InstallError(
                "The download did not match what its publisher says it should "
                "contain, so it was thrown away. Try again; if it happens "
                "again, it is worth reporting."
            )
        report("check", done, release.size)
        try:
            with zipfile.ZipFile(download) as archive:
                members = _safe_members(archive, plugin)
                for count, member in enumerate(members, start=1):
                    if cancel.is_set():
                        raise InstallError("Cancelled. Nothing was installed.")
                    archive.extract(member, staging)
                    report("unpack", count, len(members))
        except zipfile.BadZipFile as error:
            raise InstallError(
                "The download is not a readable archive, so it was thrown away."
            ) from error
        target = home / folder
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        os.replace(staging, target)
        record = {
            "version": release.version,
            "folder": folder,
            "sha256": release.sha256,
            "installed_at": time.time(),
            "source": release.url,
            "licence": plugin.licence,
        }
        _write_manifest(plugin, record)
        _remove_others(plugin, keep=folder)
    finally:
        with contextlib.suppress(OSError):
            download.unlink()
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    found = installed(plugin)
    if found is None:  # pragma: no cover - the manifest was just written
        raise InstallError("The voice decoder was unpacked but cannot be found.")
    return found


def _remove_others(plugin: Plugin, keep: str) -> None:
    """Old versions go once the new one is in place. A locked file stays.

    A version still running - the page left open in a second window, say -
    cannot be deleted on Windows, and that is not worth failing the install
    over; it goes the next time.
    """
    for entry in plugin_dir(plugin).iterdir():
        if entry.is_dir() and entry.name.startswith("v") and entry.name != keep:
            shutil.rmtree(entry, ignore_errors=True)


def uninstall(plugin: Plugin = DSD_NEO) -> bool:
    """Remove the program and its folder. False if any of it could not go."""
    home = plugin_dir(plugin)
    if not home.exists():
        return True
    shutil.rmtree(home, ignore_errors=True)
    return not home.exists()


def _megabytes(count: float) -> str:
    return f"{count / 1e6:.1f} MB"


# -- whether Windows will run it -------------------------------------------------


def blocked(error: BaseException) -> bool:
    """Whether an error starting a program is Windows refusing to run it."""
    if getattr(error, "winerror", None) == _POLICY_BLOCKED:
        return True
    return "application control policy" in str(error).lower()


def blocked_remedy(name: str) -> str:
    """Why Windows refused the decoder, in the words setup uses for a blocked file.

    Never with advice to switch the protection off: the reader is a
    beginner, and Smart App Control cannot be switched back on without
    reinstalling Windows.
    """
    return (
        f"Windows would not start {name}. This is Windows' own Smart App "
        "Control, not a fault in BetterSDR: it turns away programs it has not "
        "seen before unless they carry a signature it recognises, and this one "
        "does not. Try again in a minute, with the internet connected - "
        "Windows checks programs it does not recognise against its own online "
        "service, and often stops objecting once that has finished. If it "
        "happens every time, it is worth reporting rather than working around. "
        "Running BetterSDR as an administrator does not help."
    )


def check_runs(found: Installed, timeout_s: float = 15.0) -> str | None:
    """Start the program once with `-h`; None if it ran, else what went wrong.

    Done straight after installing, so that a program Windows will not run
    is reported on the page that installed it rather than in the middle of
    the first call somebody wanted to hear.
    """
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.run(
            [str(found.executable), "-h"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=str(found.folder),
            env=child_environment(),
            creationflags=flags,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        # Running and not finished is still running.
        return None
    except OSError as error:
        if blocked(error):
            return blocked_remedy(found.executable.name)
        return f"{found.executable.name} would not start: {error}"
    return None


def child_environment() -> dict[str, str]:
    """The environment a fetched program runs in: ours, minus its own settings.

    dsd-neo reads a config file, an API port and a token from variables of
    its own if they are set, and somebody who also runs it by hand may have
    set them. What BetterSDR starts must be what BetterSDR asked for, and it
    must never stop to run its interactive first-time setup.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("DSD_NEO_")
    }
    env["DSD_NEO_NO_BOOTSTRAP"] = "1"
    return env


# -- the page's view of an install ----------------------------------------------


@dataclass(frozen=True)
class InstallState:
    """Where an install is, for a page polling on a timer."""

    stage: str = "idle"  # idle, checking, ready, installing, done, failed
    release: Release | None = None
    installed: Installed | None = None
    step: str = ""  # download, check, unpack
    done: int = 0
    total: int = 0
    message: str = ""

    @property
    def busy(self) -> bool:
        return self.stage in ("checking", "installing")

    @property
    def fraction(self) -> float:
        return self.done / self.total if self.total else 0.0


class Installer:
    """Runs the two network steps off the GUI thread and reports where it is.

    The page owns no threads, so this one belongs here: `check` asks GitHub
    what would be installed, the page shows that and asks the user, and
    `install` does it. Each runs on a thread of its own and the page reads
    `state` on its timer, the way every other screen reads the engine.
    """

    def __init__(self, plugin: Plugin = DSD_NEO, http: Http | None = None) -> None:
        self.plugin = plugin
        self.http = http
        self._lock = threading.Lock()
        self._state = InstallState(installed=installed(plugin))
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def state(self) -> InstallState:
        with self._lock:
            return self._state

    def _set(self, **fields: Any) -> None:
        with self._lock:
            self._state = replace(self._state, **fields)

    def refresh(self) -> None:
        """Look at the disk again: somebody may have deleted the folder."""
        if not self.state.busy:
            self._set(installed=installed(self.plugin))

    def check(self) -> None:
        """Find out what would be installed. The answer arrives as stage `ready`."""
        if self.state.busy:
            return
        self._set(stage="checking", message="", release=None, done=0, total=0)
        self._run(self._check)

    def install(self) -> None:
        """Install the release `check` found."""
        release = self.state.release
        if self.state.busy or release is None:
            return
        self._cancel.clear()
        self._set(
            stage="installing", message="", step="download", done=0, total=release.size
        )
        self._run(lambda: self._install(release))

    def cancel(self) -> None:
        self._cancel.set()
        if self.state.stage == "ready":
            self._set(stage="idle", release=None)

    def remove(self) -> bool:
        if self.state.busy:
            return False
        done = uninstall(self.plugin)
        self._set(
            stage="idle",
            installed=installed(self.plugin),
            message=""
            if done
            else (
                "Some of the voice decoder could not be removed, probably "
                "because it is still running. Close BetterSDR and try again."
            ),
        )
        return done

    def join(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _run(self, work: Callable[[], None]) -> None:
        self._thread = threading.Thread(target=work, name="plugin-install", daemon=True)
        self._thread.start()

    def _check(self) -> None:
        try:
            release = latest_release(self.plugin, self.http)
        except InstallError as error:
            self._set(stage="failed", message=str(error))
            return
        self._set(stage="ready", release=release)

    def _install(self, release: Release) -> None:
        def progress(step: str, done: int, total: int) -> None:
            self._set(step=step, done=done, total=total)

        try:
            found = install(release, self.plugin, self.http, progress, self._cancel)
        except InstallError as error:
            self._set(
                stage="failed", message=str(error), installed=installed(self.plugin)
            )
            return
        except OSError as error:
            self._set(
                stage="failed",
                message=f"The voice decoder could not be written to disk: {error}",
                installed=installed(self.plugin),
            )
            return
        problem = check_runs(found)
        self._set(stage="done", installed=found, message=problem or "")


__all__ = [
    "DSD_NEO",
    "InstallError",
    "InstallState",
    "Installed",
    "Installer",
    "Plugin",
    "Release",
    "blocked",
    "blocked_remedy",
    "check_runs",
    "child_environment",
    "choose_release",
    "executable",
    "install",
    "installed",
    "latest_release",
    "plugin_dir",
    "plugins_root",
    "uninstall",
    "unpacked_size",
    "zip_contents",
]
