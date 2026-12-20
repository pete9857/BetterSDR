"""Listening to a recording: the strip it is drawn as, and the transport.

The Recordings screen's player, for every recording whatever band it came
from. It used to be four buttons inside the Songs tab, among the controls
for a song's boundaries - so a recording a station named no songs in, which
the page sends to Remove silence, could not be heard at all, and nor could
anything without readings in its notes (Amendment 27, step 6). Now it sits
at the foot of the page, under both tabs, and plays whatever is picked in
the list: a recording, a saved song or a re-cut.

**The strip is the timeline.** What the recording sounded like, one colour a
stretch, where its notes say (`bands`); a plain bar where they do not. The
songs the Songs tab knows of along its foot, the yellow play head on top,
and the part already heard tinted. Click or drag anywhere on it to move the
head. The Songs tab sets a boundary from the head, which is why the head is
a line and the boundaries are buttons: a drag places a boundary to several
seconds, and the ear places it to one.

**And it zooms**, because a whole recording across one strip is two or three
seconds a pixel, and finding where a song starts wants a fraction of one.
The buttons beside the clock halve and double what is shown, centred on the
head; the wheel zooms about the pointer, as it does over the spectrum; a
scrollbar under the strip moves along, and so do Shift and the wheel. A
ruler along the top says what times are in view. While it plays, the view
turns the page when the head runs off its right-hand end - unless the view
had been moved away from the head, in which case it is left where it was put.

**Several files, one recording.** The recorder splits a session at its time
cap, and the cut is a rollover, not an ending - so a track is a list of
files with where each begins, the head is in seconds from the start of the
first, and the player moves on to the next file when one ends.

Playback is QtMultimedia, the one place in the app that decodes audio; see
`ui/songreview.py` for why that is allowed here and nowhere else. Where it
is missing the panel says so and the rest of the page still works.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPolygonF
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollBar,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ...audio import extract
from ...audio.catalog import RECORDING, Item
from ...scan import voice
from ..theme import C, hover_text, qss, set_role, set_state
from . import panel
from .elided import ElidedLabel
from .icons import glyph

try:  # pragma: no cover - present in every supported install
    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except ImportError:  # pragma: no cover - a build without QtMultimedia
    QMediaPlayer = None  # type: ignore[assignment]

# How far the two skip buttons move the head: back ten to hear something
# again, forward thirty to get past it - the podcast player's pair.
BACK_S = 10.0
FORWARD_S = 30.0
# What the volume opens at, as a share of full. The radio's own slider is a
# different control; this one is the recordings'.
VOLUME = 0.8
# How often the head follows the sound while it plays.
FOLLOW_MS = 100

# What a stretch of the recording is painted as. These are the verdicts
# `scan/voice.py` writes into the notes, and the colours say what matters for
# finding a song boundary: music is the thing being looked for, talking is
# what ends one, and everything the classifier would not stand behind is the
# same flat grey rather than four shades nobody can tell apart.
VERDICT_COLOURS = {
    voice.MUSIC: "#2f7d63",
    voice.VOICE: "#b5762f",
    voice.TONE: "#7a5ca8",
    voice.DATA: "#3c4654",
    voice.NOISE: "#2a2f38",
    voice.SILENCE: "#1a1e25",
    voice.UNCLEAR: C.BORDER,
}
UNKNOWN_COLOUR = C.BORDER
# The songs laid along the foot: the ticked ones solid, the rest dimmed, and
# whichever row is selected picked out. A song that is not going to be cut
# still has to be visible, because seeing where it sits is how somebody
# decides to tick it.
SONG_COLOUR = C.ACCENT
SONG_OFF_COLOUR = "#46606e"
SONG_PICKED_COLOUR = C.ACCENT_TEXT
HEAD_COLOUR = "#ffd166"
# The part of a recording with no readings that has been heard.
PLAYED_COLOUR = C.ACCENT_LINE
# How much of the recording each column of the strip is a summary of.
#
# The readings are one a second and they flicker: half an hour of 96.5 MHz
# in the middle of a record alternates music, data and unclear from one
# second to the next, which drawn raw is a barcode nobody can find a boundary
# in. A column takes whichever reading the surrounding nine seconds mostly
# gave, which is both legible and the honest summary - the question the strip
# is there to answer is "was there music through here", and that is a
# question about a stretch rather than about one second.
SMOOTH_S = 9.0
# The times along the top, then the recording itself under them.
RULER_PX = 14
STRIP_PX = RULER_PX + 46
LANE_PX = 9
RULER_FONT_PX = 10

# -- zooming ------------------------------------------------------------------
#
# The least the strip shows across its width. Ten seconds is a tenth of a
# second a pixel on the narrowest window, finer than anybody places a
# boundary by ear, and ten times finer than the readings under it.
MIN_SPAN_S = 10.0
# One press of a zoom button halves or doubles what is shown.
ZOOM_STEP = 2.0
# One notch of the wheel: the spectrum's (`viewspan.WHEEL_STEP`), so the
# wheel zooms the same amount wherever it does.
WHEEL_STEP = 1.2
# Shift and the wheel move along by this share of what is shown, a notch.
PAN_SHARE = 0.1
# When the head runs off the right-hand end while playing, the view turns the
# page and puts it this far in from the left, so what comes next is in sight.
FOLLOW_AT = 0.1
# The ruler's times are at least this far apart, so no label meets the next;
# and they fall on whichever of these steps is the first to manage it.
TICK_GAP_PX = 72
TICK_STEPS_S = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)
# Under this much shown, a time read off the strip carries its tenths.
TENTHS_UNDER_S = 120.0

PLAYER_STYLE = qss("""
QFrame#player { background: @surface; border: 1px solid @line; border-radius: 12px; }
QPushButton#playButton {
    min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px;
    padding: 0px; border-radius: 20px; font-size: 16px;
    background: @field; color: @accent-text; border: 1px solid @border-strong;
}
QPushButton#playButton:hover { background: @hover; border-color: @accent; }
QPushButton#playButton[playing="true"] {
    background: @accent-soft; border-color: @accent; color: @accent-text;
}
QPushButton#playButton:disabled {
    background: @surface; border-color: @line; color: @text-off;
}
QPushButton#skip { padding: 4px 8px; font-size: 16px; }
QPushButton#zoomLabel { padding: 4px 6px; font-size: 12px; color: @text-2; }
QPushButton#zoomLabel:disabled { color: @text-3; }
QScrollBar:horizontal {
    background: @field; border-radius: 5px; height: 10px; margin: 1px 0px;
}
QScrollBar::handle:horizontal {
    background: @border-strong; border-radius: 4px; min-width: 32px; margin: 1px;
}
QScrollBar::handle:horizontal:hover { background: @text-3; }
QLabel#clock { color: @text; font-size: 13px; }
QLabel#playerNote { color: @text-3; font-size: 12px; }
QLabel#playerNote[warn="true"] { color: @warn; }
""")


def format_time(seconds: float) -> str:
    """`1:02:03` for an hour, `4:05` under one - the way a player writes it."""
    whole = int(max(0.0, float(seconds)))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def clock_text(at_s: float, seconds: float) -> str:
    """`0:42 / 3:21`: where the head is, of how long."""
    return f"{format_time(min(at_s, seconds))} / {format_time(seconds)}"


def moment_text(at_s: float, shown_s: float) -> str:
    """A time read off the strip: `24:59`, or `24:59.6` once the strip is
    zoomed in far enough for a tenth to be a place somebody can point at."""
    text = format_time(at_s)
    if shown_s < TENTHS_UNDER_S:
        text += f".{int(max(0.0, at_s) * 10) % 10}"
    return text


def span_text(shown_s: float, seconds: float) -> str:
    """What the label beside the zoom buttons says: how much is in view."""
    if seconds <= 0 or shown_s >= seconds - 1e-6:
        return "Showing all"
    if shown_s < 60:
        return f"Showing {shown_s:.0f} s"
    return f"Showing {format_time(shown_s)}"


# -- the view: which stretch of the recording the strip shows -----------------


def fit_view(start: float, shown: float, seconds: float) -> tuple[float, float]:
    """A view held inside the recording.

    No narrower than `MIN_SPAN_S` - or the whole of a recording shorter than
    that - no wider than the whole, and never off either end.
    """
    if seconds <= 0:
        return 0.0, 0.0
    shown = max(min(MIN_SPAN_S, seconds), min(seconds, float(shown)))
    start = max(0.0, min(seconds - shown, float(start)))
    return start, shown


def zoom_view(
    shown: float,
    seconds: float,
    factor: float,
    anchor_s: float,
    anchor_at: float = 0.5,
) -> tuple[float, float]:
    """`factor` times less of the recording than `shown` (more, under 1),
    with the moment `anchor_s` put `anchor_at` of the way across - unless
    that would run off an end, which the fit wins."""
    _, shown = fit_view(0.0, shown / factor, seconds)
    return fit_view(anchor_s - anchor_at * shown, shown, seconds)


def follow_view(start: float, shown: float, seconds: float, head_s: float) -> float:
    """Where the view starts once the head has run off it while playing: the
    page turned, with the head `FOLLOW_AT` in from the left."""
    if start <= head_s <= start + shown:
        return start
    return fit_view(head_s - FOLLOW_AT * shown, shown, seconds)[0]


def tick_step(shown: float, width: float, gap_px: float = TICK_GAP_PX) -> float:
    """How far apart the ruler's times are: the first of `TICK_STEPS_S` that
    leaves `gap_px` between them, or whole hours on a very long recording."""
    if shown <= 0 or width <= 0:
        return 0.0
    for step in TICK_STEPS_S:
        if step * width / shown >= gap_px:
            return float(step)
    return 3600.0 * math.ceil(gap_px * shown / width / 3600.0)


def tick_times(start: float, shown: float, step: float) -> list[float]:
    """The times the ruler marks, from the first whole step in view."""
    if step <= 0 or shown <= 0:
        return []
    first = math.ceil(start / step - 1e-9)
    times = []
    at = first * step
    while at <= start + shown + 1e-9:
        times.append(at)
        first += 1
        at = first * step
    return times


@dataclass(frozen=True)
class Track:
    """What the player plays: the files of one item, end to end."""

    key: tuple[str, ...]
    files: tuple[Path, ...]
    offsets: tuple[float, ...]
    lengths: tuple[float, ...]
    verdicts: extract.Verdicts | None = None

    @property
    def seconds(self) -> float:
        return float(sum(self.lengths))

    def place(self, at_s: float) -> tuple[int, float]:
        """Which file a moment falls in, and how far into it.

        A moment past the end is the end of the last file, so a head left
        there plays nothing rather than raising.
        """
        if not self.files:
            raise ValueError("A track needs at least one file.")
        at_s = max(0.0, float(at_s))
        index = max(0, bisect_right(self.offsets, at_s) - 1)
        index = min(index, len(self.files) - 1)
        return index, min(at_s - self.offsets[index], self.lengths[index])


def track_of(item: Item | None) -> Track | None:
    """The track an item plays, or None for one that cannot be played."""
    if item is None or not item.playable:
        return None
    return Track(item.key, item.files, item.offsets, item.lengths, item.verdicts)


def track_of_session(session: extract.Session) -> Track | None:
    """A session's track, keyed as its item in the list is, so picking a
    song in the Songs tab does not reload a recording already playing."""
    clips = [clip for clip in session.clips if clip.audio is not None]
    if not clips:
        return None
    files = tuple(clip.audio for clip in clips)
    lengths = tuple(clip.seconds for clip in clips)
    offsets, total = [], 0.0
    for length in lengths:
        offsets.append(total)
        total += length
    return Track(
        (RECORDING, *(str(path) for path in files)),
        files,
        tuple(offsets),
        lengths,
        extract.Verdicts(session.events),
    )


def bands(
    verdicts: extract.Verdicts,
    seconds: float,
    width: int,
    smooth_s: float = SMOOTH_S,
    *,
    start: float = 0.0,
    shown: float | None = None,
) -> list[tuple[int, int, str]]:
    """The verdict stream as runs of pixels, for painting.

    Pure, and the reason the strip is testable: each column takes whichever
    reading the `smooth_s` around its centre mostly gave, and touching
    columns of one colour are joined into a run. Two things fall out of
    that - a strip that is legible rather than a barcode, and a few hundred
    rectangles to draw instead of one per second of a four-hour recording.

    `start` and `shown` are the stretch in view when the strip is zoomed in;
    by default, the whole recording.
    """
    shown = seconds - start if shown is None else shown
    if width <= 0 or seconds <= 0 or shown <= 0 or not verdicts.times:
        return []
    columns: list[str] = []
    half = max(smooth_s, shown / width) / 2.0
    for column in range(width):
        middle = start + (column + 0.5) * shown / width
        inside = verdicts.between(middle - half, middle + half)
        if not inside:
            # Nothing within reach: take the reading in force, so the strip
            # stays continuous across a stretch the recorder wrote none for.
            index = max(0, bisect_right(verdicts.times, middle) - 1)
            columns.append(verdicts.kinds[index] if verdicts.kinds else "")
            continue
        counts: dict[str, int] = {}
        for _, kind in inside:
            counts[kind] = counts.get(kind, 0) + 1
        columns.append(max(counts, key=lambda kind: counts[kind]))
    runs: list[tuple[int, int, str]] = []
    start = 0
    for column in range(1, width + 1):
        if column == width or columns[column] != columns[start]:
            runs.append((start, column - start, columns[start]))
            start = column
    return runs


class Strip(QWidget):
    """A recording drawn as a line: what it sounded like, the songs on it,
    and where the head is - the whole of it, or a stretch zoomed in on.
    Click or drag to move the head; `seeked` says where it was let go.
    `viewChanged` says which stretch is shown, as a start and a length."""

    seeked = QtSignal(float)
    viewChanged = QtSignal(float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(STRIP_PX)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # For the time under the pointer, read off the ruler.
        self.setMouseTracking(True)
        self.seconds = 0.0
        self.head_s = 0.0
        self.view_start = 0.0
        self.view_shown = 0.0
        self.dragging = False
        self.hover_x: float | None = None
        self._runs: list[tuple[int, int, str]] = []
        self._runs_for: tuple | None = None
        self._verdicts: extract.Verdicts | None = None
        self._songs: list[tuple[float, float, bool, bool]] = []

    def show_session(self, verdicts: extract.Verdicts | None, seconds: float) -> None:
        """A new recording, shown whole."""
        self._verdicts = verdicts if verdicts is not None and verdicts.times else None
        self.seconds = max(0.0, float(seconds))
        self.head_s = min(self.head_s, self.seconds)
        self._runs_for = None
        self._set_view(0.0, self.seconds)
        self.update()

    def show_songs(self, songs: list[tuple[float, float, bool, bool]]) -> None:
        """`(start, end, ticked, selected)` for each song on this recording."""
        self._songs = list(songs)
        self.update()

    @property
    def songs(self) -> list[tuple[float, float, bool, bool]]:
        return list(self._songs)

    @property
    def readings(self) -> bool:
        """Whether the strip is drawing what the recording sounded like."""
        return self._verdicts is not None

    # -- the view ----------------------------------------------------------

    @property
    def view(self) -> tuple[float, float]:
        """The stretch shown: where it starts and how long it is."""
        return self.view_start, self.view_shown

    @property
    def zoomed_in(self) -> bool:
        return self.seconds > 0 and self.view_shown < self.seconds - 1e-6

    @property
    def can_zoom_in(self) -> bool:
        return self.seconds > 0 and self.view_shown > min(MIN_SPAN_S, self.seconds) + 1e-6

    def in_view(self, at_s: float) -> bool:
        return self.view_start - 1e-6 <= at_s <= self.view_start + self.view_shown + 1e-6

    def _set_view(self, start: float, shown: float) -> None:
        view = fit_view(start, shown, self.seconds)
        if view == (self.view_start, self.view_shown):
            return
        self.view_start, self.view_shown = view
        self.update()
        self.viewChanged.emit(*view)

    def zoom(
        self,
        factor: float,
        anchor_s: float | None = None,
        anchor_at: float = 0.5,
    ) -> None:
        """Show `factor` times less of the recording, or more under 1.

        The moment `anchor_s` is kept `anchor_at` of the way across. By
        default that is the head, put in the middle - so a song picked in the
        Songs tab is zoomed in on with as much before its start as after it -
        or the middle of what is shown, while the head is out of sight.
        """
        if self.seconds <= 0:
            return
        if anchor_s is None:
            anchor_at = 0.5
            if self.in_view(self.head_s):
                anchor_s = self.head_s
            else:
                anchor_s = self.view_start + self.view_shown / 2.0
        self._set_view(
            *zoom_view(self.view_shown, self.seconds, factor, anchor_s, anchor_at)
        )

    def show_all(self) -> None:
        self._set_view(0.0, self.seconds)

    def pan_to(self, start: float) -> None:
        self._set_view(start, self.view_shown)

    def show_head(self) -> None:
        """Bring the head into sight, in the middle, if it is out of it."""
        if self.zoomed_in and not self.in_view(self.head_s):
            self._set_view(self.head_s - self.view_shown / 2.0, self.view_shown)

    def set_head(self, seconds: float, *, follow: bool = False) -> None:
        """Move the head. `follow` is the sound moving it: the view turns the
        page if the head was in sight and has just run off the end of it."""
        was_in_view = self.in_view(self.head_s)
        self.head_s = max(0.0, min(self.seconds, float(seconds)))
        if follow and was_in_view and not self.in_view(self.head_s):
            self.pan_to(
                follow_view(self.view_start, self.view_shown, self.seconds, self.head_s)
            )
        self.update()

    def _x(self, seconds: float) -> float:
        """Where a moment is drawn, which is off either end when it is out
        of view."""
        if self.view_shown <= 0:
            return 0.0
        return self.width() * (seconds - self.view_start) / self.view_shown

    def _at(self, x: float) -> float:
        if self.width() <= 0 or self.view_shown <= 0:
            return 0.0
        return self.view_start + max(0.0, min(1.0, x / self.width())) * self.view_shown

    # -- gestures ----------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() == Qt.MouseButton.LeftButton and self.seconds > 0:
            self.dragging = True
            self.set_head(self._at(event.position().x()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self.hover_x = float(event.position().x())
        if self.dragging:
            self.set_head(self._at(self.hover_x))
            event.accept()
            return
        self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self.dragging and event.button() == Qt.MouseButton.LeftButton:
            self.dragging = False
            self.set_head(self._at(event.position().x()))
            self.seeked.emit(self.head_s)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.hover_x = None
        self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        """The wheel zooms about the pointer; Shift and the wheel, or a
        sideways swipe, move along. Nothing else here takes the wheel - the
        player is not inside anything that scrolls - so a turn passing over
        the strip changes only what it shows, never what is heard."""
        if self.seconds <= 0:
            super().wheelEvent(event)
            return
        delta = event.angleDelta()
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if shift or abs(delta.x()) > abs(delta.y()):
            notches = (delta.y() or delta.x()) / 120.0 if shift else delta.x() / 120.0
            self.pan_to(self.view_start - notches * PAN_SHARE * self.view_shown)
        elif delta.y():
            x = float(event.position().x())
            self.zoom(
                WHEEL_STEP ** (delta.y() / 120.0),
                self._at(x),
                max(0.0, min(1.0, x / max(1, self.width()))),
            )
        event.accept()

    # -- painting ----------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width()
        field = self.height() - RULER_PX
        if self.seconds > 0:
            self._paint_ruler(painter, width)
        painter.save()
        painter.translate(0, RULER_PX)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(0, 0, width, field), 6, 6)
        painter.setClipPath(outline)
        painter.fillRect(0, 0, width, field, QColor(C.FIELD))
        band = field - LANE_PX - 2
        if self._verdicts is not None and self.seconds > 0:
            want = (
                width,
                self.seconds,
                len(self._verdicts.times),
                self.view_start,
                self.view_shown,
            )
            if want != self._runs_for:
                # Smoothed in proportion to what is shown, so zooming in
                # brings out the seconds a whole-recording view summarises.
                self._runs = bands(
                    self._verdicts,
                    self.seconds,
                    width,
                    SMOOTH_S * self.view_shown / self.seconds,
                    start=self.view_start,
                    shown=self.view_shown,
                )
                self._runs_for = want
            for start, span, kind in self._runs:
                colour = VERDICT_COLOURS.get(kind, UNKNOWN_COLOUR)
                painter.fillRect(start, 0, span, band, QColor(colour))
        elif self.seconds > 0:
            # No readings: the part heard, so the strip is still a timeline.
            heard = max(0.0, min(float(width), self._x(self.head_s)))
            painter.fillRect(QRectF(0, 0, heard, band), QColor(PLAYED_COLOUR))
        painter.fillRect(0, band, width, field - band, QColor(C.SURFACE))
        for start_s, end_s, ticked, picked in self._songs:
            left = self._x(start_s)
            right = max(left + 2.0, self._x(end_s))
            if right < 0 or left > width:
                continue
            if picked:
                colour = QColor(SONG_PICKED_COLOUR)
            else:
                colour = QColor(SONG_COLOUR if ticked else SONG_OFF_COLOUR)
            painter.fillRect(QRectF(left, band + 2, right - left, LANE_PX), colour)
            if picked:
                painter.setPen(colour)
                painter.drawRect(QRectF(left, 0.5, right - left - 1, band - 1))
        if self.seconds > 0:
            self._paint_head(painter, width, field, band)
            if self.hover_x is not None and not self.dragging:
                hover = QColor(C.TEXT)
                hover.setAlpha(90)
                painter.fillRect(QRectF(self.hover_x, 0, 1, field), hover)
        painter.restore()
        painter.end()

    def _paint_ruler(self, painter: QPainter, width: int) -> None:
        """The times in view along the top, and the time under the pointer."""
        font = painter.font()
        font.setPixelSize(RULER_FONT_PX)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        baseline = RULER_PX - 4
        tick = QColor(C.TEXT_3)
        painter.setPen(tick)
        step = tick_step(self.view_shown, width)
        for at in tick_times(self.view_start, self.view_shown, step):
            x = round(self._x(at))
            painter.fillRect(QRectF(x, RULER_PX - 4, 1, 4), tick)
            text = format_time(at)
            if x + 3 + metrics.horizontalAdvance(text) <= width:
                painter.drawText(QPointF(x + 3, baseline), text)
        if self.hover_x is not None and not self.dragging:
            text = moment_text(self._at(self.hover_x), self.view_shown)
            wide = metrics.horizontalAdvance(text) + 8
            left = max(0.0, min(width - wide, self.hover_x - wide / 2.0))
            box = QRectF(left, 0, wide, RULER_PX - 1)
            painter.setPen(QColor(C.BORDER_STRONG))
            painter.setBrush(QColor(C.OVERLAY))
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QColor(C.TEXT))
            painter.drawText(QPointF(left + 4, baseline), text)
        head = self._x(self.head_s)
        if -1 <= head <= width + 1:
            # The head's cap, so the line is findable over a busy strip.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(HEAD_COLOUR))
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(head - 4, RULER_PX - 6),
                        QPointF(head + 4, RULER_PX - 6),
                        QPointF(head, RULER_PX),
                    ]
                )
            )
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_head(self, painter: QPainter, width: int, field: int, band: int) -> None:
        """The head where it is, or a pointer at the edge it is off."""
        head = self._x(self.head_s)
        colour = QColor(HEAD_COLOUR)
        if -1 <= head <= width + 1:
            painter.fillRect(QRectF(head - 1, 0, 2, field), colour)
            return
        middle = band / 2.0
        tip, back = (3.0, 10.0) if head < 0 else (width - 3.0, width - 10.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(tip, middle),
                    QPointF(back, middle - 6),
                    QPointF(back, middle + 6),
                ]
            )
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)


class MediaPlayer(QObject):
    """A track played end to end, file after file.

    A seek issued in the same breath as a new source is dropped - the media
    is not loaded yet - so it is held (`_pending`) until the file reports
    itself loaded. Pressing *Play the end* on a fresh recording otherwise
    played it from the beginning and ran past the stop.
    """

    ended = QtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.available = QMediaPlayer is not None
        self.track: Track | None = None
        self._index = -1
        self._pending: float | None = None
        self._continuing = False
        if not self.available:  # pragma: no cover - a build without QtMultimedia
            self.player = None
            return
        self.output = QAudioOutput(self)
        self.output.setVolume(VOLUME)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.output)
        self.player.mediaStatusChanged.connect(self._status)

    def load(self, track: Track | None) -> None:
        """Point at a track. Playing stops if it is a different one."""
        if track is not None and self.track is not None and track.key == self.track.key:
            self.track = track
            return
        self.forget()
        self.track = track

    def play(self, at_s: float) -> None:
        if not self.available or self.track is None:
            return
        index, into = self.track.place(at_s)
        if index != self._index:
            self._index = index
            self._pending = into
            self.player.setSource(QUrl.fromLocalFile(str(self.track.files[index])))
        else:
            self._pending = None
            self.player.setPosition(int(into * 1000))
        self.player.play()

    def _status(self, status) -> None:
        if not self.available:  # pragma: no cover
            return
        if self._pending is not None and status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferingMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            self.player.setPosition(int(self._pending * 1000))
            self._pending = None
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._next()

    def _next(self) -> None:
        """One file has ended: the next one, or the end of the track."""
        track = self.track
        if track is not None and 0 <= self._index < len(track.files) - 1:
            self.play(track.offsets[self._index + 1])
            return
        self.ended.emit()

    def pause(self) -> None:
        if self.available and self.player.isPlaying():
            self.player.pause()

    def forget(self) -> None:
        """Stop, and let go of the file, so the folder is not held open."""
        self._pending = None
        self._index = -1
        if self.available:
            self.player.stop()
            self.player.setSource(QUrl())

    def set_volume(self, share: float) -> None:
        if self.available:
            self.output.setVolume(max(0.0, min(1.0, float(share))))

    def set_muted(self, muted: bool) -> None:
        if self.available:
            self.output.setMuted(bool(muted))

    @property
    def playing(self) -> bool:
        return bool(self.available and self.player.isPlaying())

    @property
    def opening(self) -> bool:
        """Whether a file is still loading, with a seek waiting on it."""
        return self._pending is not None

    @property
    def position_s(self) -> float:
        if not self.available or self.track is None or self._index < 0:
            return 0.0
        offset = self.track.offsets[self._index]
        if self._pending is not None:
            # Still opening the file. Reporting zero here would walk the
            # play head back to the start of the file for a moment.
            return offset + self._pending
        return offset + self.player.position() / 1000.0


class PlayerPanel(QFrame):
    """The strip, the transport and the volume, for whatever is picked."""

    # Playing or not, so the list can mark the card being heard.
    playingChanged = QtSignal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("player")
        self.setStyleSheet(PLAYER_STYLE)
        self.media = MediaPlayer(self)
        self.media.ended.connect(self._ended)
        self._stop_at: float | None = None
        self._was_playing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 10)
        layout.setSpacing(4)
        self.strip = Strip()
        self.strip.seeked.connect(self.seek)
        self.strip.viewChanged.connect(self._view_changed)
        layout.addWidget(self.strip)
        # Moving along while zoomed in. Its room is kept while it is hidden,
        # so zooming in does not move the strip under the pointer.
        self.scroll = QScrollBar(Qt.Orientation.Horizontal)
        self.scroll.setToolTip(
            hover_text("Move along the recording. Shift and the wheel do too.")
        )
        self.scroll.valueChanged.connect(self._scrolled)
        keep = self.scroll.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.scroll.setSizePolicy(keep)
        self.scroll.setVisible(False)
        self._scrolling = False
        layout.addWidget(self.scroll)
        layout.addSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.back_button = self._skip("back-10", f"Back {BACK_S:.0f} seconds", -BACK_S)
        self.play_button = QPushButton(glyph("play"))
        self.play_button.setObjectName("playButton")
        self.play_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_button.setAutoDefault(False)
        self.play_button.setToolTip("Play (Space, from the list)")
        self.play_button.clicked.connect(self.toggle)
        self.forward_button = self._skip(
            "forward-30", f"Forward {FORWARD_S:.0f} seconds", FORWARD_S
        )
        row.addWidget(self.back_button)
        row.addWidget(self.play_button)
        row.addWidget(self.forward_button)
        row.addSpacing(6)
        self.clock = QLabel(clock_text(0.0, 0.0))
        self.clock.setObjectName("clock")
        row.addWidget(self.clock)
        row.addSpacing(10)
        # What cannot be played and why, or that the radio is quiet while
        # this page is showing - one line either way, giving way first.
        self.note = ElidedLabel("")
        self.note.setObjectName("playerNote")
        row.addWidget(self.note, 1)
        # How much is in view, then the two buttons: the label to their left,
        # so its words changing never moves a button being pressed again.
        self.zoom_label = QPushButton(span_text(0.0, 0.0))
        self.zoom_label.setObjectName("zoomLabel")
        set_role(self.zoom_label, "subtle")
        self.zoom_label.setAutoDefault(False)
        self.zoom_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_label.setToolTip("Show all of it again.")
        self.zoom_label.clicked.connect(self.show_all)
        row.addWidget(self.zoom_label)
        self.zoom_out_button = self._tool(
            "zoom-out", "Zoom out (- from the list)", self.zoom_out
        )
        self.zoom_in_button = self._tool(
            "zoom-in",
            "Zoom in on the yellow line, to find exactly where a song starts or "
            "ends (+ from the list). The wheel over the strip zooms too.",
            self.zoom_in,
        )
        row.addWidget(self.zoom_out_button)
        row.addWidget(self.zoom_in_button)
        row.addSpacing(6)
        self.mute_button = QPushButton(glyph("volume"))
        set_role(self.mute_button, "subtle")
        self.mute_button.setCheckable(True)
        self.mute_button.setAutoDefault(False)
        self.mute_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute_button.setToolTip("Mute the recording")
        self.mute_button.toggled.connect(self._mute_toggled)
        row.addWidget(self.mute_button)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(int(VOLUME * 100))
        self.volume.setFixedWidth(110)
        self.volume.setToolTip(
            hover_text("How loud the recording plays. The radio has its own.")
        )
        self.volume.valueChanged.connect(self._volume_changed)
        panel.guard_wheel(self.volume)
        row.addWidget(self.volume)
        layout.addLayout(row)

        self._controls = [
            self.back_button,
            self.play_button,
            self.forward_button,
            self.strip,
        ]
        self._timer = QTimer(self)
        self._timer.setInterval(FOLLOW_MS)
        self._timer.timeout.connect(self._follow)
        self.set_track(None)

    def _skip(self, icon: str, tip: str, delta: float) -> QPushButton:
        return self._tool(icon, tip, lambda: self.skip(delta))

    def _tool(self, icon: str, tip: str, slot) -> QPushButton:
        button = QPushButton(glyph(icon))
        button.setObjectName("skip")
        set_role(button, "subtle")
        button.setAutoDefault(False)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(hover_text(tip))
        button.clicked.connect(lambda _=False: slot())
        return button

    # -- what is loaded ----------------------------------------------------

    @property
    def track(self) -> Track | None:
        return self.media.track

    @property
    def available(self) -> bool:
        return self.media.available

    def set_track(self, track: Track | None, reason: str = "") -> None:
        """Load what is picked. The same track again changes nothing, so a
        refresh of the list does not stop what is playing."""
        same = (
            track is not None
            and self.media.track is not None
            and track.key == self.media.track.key
        )
        if not same:
            self._stop_at = None
            self.media.load(track)
            self.strip.show_songs([])
            self.strip.show_session(
                None if track is None else track.verdicts,
                0.0 if track is None else track.seconds,
            )
            self.strip.set_head(0.0)
        else:
            self.media.load(track)
        playable = track is not None and self.available
        for widget in self._controls:
            widget.setEnabled(playable)
        if not self.available:  # pragma: no cover - a build without QtMultimedia
            self._say("This copy of the app cannot play audio.", warn=True)
        elif track is None:
            self._say(
                reason or "Pick something in the list to play it.", warn=bool(reason)
            )
        else:
            self._say("The radio is muted while this page is open.")
        self._show_clock()
        self._view_changed(*self.strip.view)
        self._report()

    def _say(self, text: str, *, warn: bool = False) -> None:
        self.note.setText(text)
        self.note.setToolTip(hover_text(text))
        set_state(self.note, "warn", "true" if warn else "false")

    # -- the transport -----------------------------------------------------

    @property
    def head_s(self) -> float:
        return self.strip.head_s

    @property
    def playing(self) -> bool:
        return self.media.playing

    def play(self, at_s: float | None = None, stop_at: float | None = None) -> None:
        """Play from `at_s`, or from the head; from the start if the head is
        at the end. `stop_at` pauses there, for *Play the end*."""
        track = self.media.track
        if track is None:
            return
        if at_s is None:
            at_s = self.strip.head_s
            if at_s >= track.seconds - 0.25:
                at_s = 0.0
        self._stop_at = stop_at
        self.strip.set_head(at_s)
        self.strip.show_head()
        self.media.play(at_s)
        self._timer.start()
        self._show_clock()
        self._report(True)

    def pause(self) -> None:
        self.media.pause()
        self._timer.stop()
        self._stop_at = None
        self._report(False)

    def toggle(self) -> None:
        if self.media.playing:
            self.pause()
        else:
            self.play()

    def skip(self, delta: float) -> None:
        track = self.media.track
        if track is None:
            return
        at = max(0.0, min(track.seconds, self.position_s + delta))
        self.seek(at)

    @property
    def position_s(self) -> float:
        return self.media.position_s if self.media.playing else self.strip.head_s

    def seek(self, at_s: float) -> None:
        """Move the head; carry on playing from there if it was playing."""
        self.strip.set_head(at_s)
        self.strip.show_head()
        if self.media.playing:
            self._stop_at = None
            self.media.play(self.strip.head_s)
        self._show_clock()

    def place_head(self, at_s: float) -> None:
        """Move the head without playing: the Songs tab, on picking a song."""
        if not self.media.playing:
            self.strip.set_head(at_s)
            self.strip.show_head()
            self._show_clock()

    # -- zooming -----------------------------------------------------------

    def zoom_in(self) -> None:
        self.strip.zoom(ZOOM_STEP)

    def zoom_out(self) -> None:
        self.strip.zoom(1.0 / ZOOM_STEP)

    def show_all(self) -> None:
        self.strip.show_all()

    def _view_changed(self, start: float, shown: float) -> None:
        """The buttons, the label and the scrollbar, for what is in view."""
        seconds = self.strip.seconds
        loaded = self.media.track is not None and self.available and seconds > 0
        zoomed = loaded and self.strip.zoomed_in
        self.zoom_label.setText(span_text(shown, seconds))
        self.zoom_label.setEnabled(zoomed)
        self.zoom_out_button.setEnabled(zoomed)
        self.zoom_in_button.setEnabled(loaded and self.strip.can_zoom_in)
        self._scrolling = True
        try:
            # In tenths of a second, which a four-hour recording still fits.
            self.scroll.setRange(0, max(0, round((seconds - shown) * 10)))
            self.scroll.setPageStep(max(1, round(shown * 10)))
            self.scroll.setSingleStep(max(1, round(shown * PAN_SHARE * 10)))
            self.scroll.setValue(round(start * 10))
        finally:
            self._scrolling = False
        self.scroll.setVisible(zoomed)

    def _scrolled(self, value: int) -> None:
        if not self._scrolling:
            self.strip.pan_to(value / 10.0)

    def stop(self) -> None:
        self.pause()

    def release(self) -> None:
        """Stop and let go of the file, for a cut, a delete or leaving."""
        self._timer.stop()
        self._stop_at = None
        track = self.media.track
        self.media.forget()
        self.media.track = track
        self._report(False)

    def shutdown(self) -> None:
        self.release()

    def _follow(self) -> None:
        if self.strip.dragging:
            return
        if not self.media.playing and not self.media.opening:
            self._timer.stop()
            self._report(False)
            return
        at = self.media.position_s
        self.strip.set_head(at, follow=True)
        self._show_clock()
        if self._stop_at is not None and at >= self._stop_at:
            self.pause()

    def _ended(self) -> None:
        track = self.media.track
        if track is not None:
            self.strip.set_head(track.seconds, follow=True)
        self._timer.stop()
        self._show_clock()
        self._report(False)

    def _show_clock(self) -> None:
        track = self.media.track
        seconds = 0.0 if track is None else track.seconds
        self.clock.setText(clock_text(self.strip.head_s, seconds))

    def _report(self, playing: bool | None = None) -> None:
        playing = self.media.playing if playing is None else playing
        self.play_button.setText(glyph("pause" if playing else "play"))
        self.play_button.setToolTip(hover_text(
            "Pause (Space, from the list)" if playing else "Play (Space, from the list)"
        ))
        set_state(self.play_button, "playing", "true" if playing else "false")
        if playing != self._was_playing:
            self._was_playing = playing
            self.playingChanged.emit(playing)

    def _volume_changed(self, value: int) -> None:
        self.media.set_volume(value / 100.0)
        if value > 0 and self.mute_button.isChecked():
            self.mute_button.setChecked(False)

    def _mute_toggled(self, muted: bool) -> None:
        self.media.set_muted(muted)
        self.mute_button.setText(glyph("mute" if muted else "volume"))
        self.mute_button.setToolTip(hover_text(
            "Unmute the recording" if muted else "Mute the recording"
        ))


__all__ = [
    "BACK_S",
    "FORWARD_S",
    "MediaPlayer",
    "PlayerPanel",
    "MIN_SPAN_S",
    "ZOOM_STEP",
    "Strip",
    "Track",
    "bands",
    "clock_text",
    "fit_view",
    "follow_view",
    "format_time",
    "moment_text",
    "span_text",
    "tick_step",
    "tick_times",
    "track_of",
    "track_of_session",
    "zoom_view",
]
