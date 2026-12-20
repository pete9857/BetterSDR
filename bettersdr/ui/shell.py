"""The frame around the pages: the navigation rail and the now-playing bar.

Two things used to share one strip along the top of the window - six page
buttons and three level buttons, drawn identically - so the control that
changes *how much of the whole app is shown* looked like a seventh page, and
which page you were on was one shade of grey from which you were not. They
are now different kinds of thing in different places.

**The rail** is the pages, as icons with their names under them, down the
left edge where the eye starts. It costs 76 px of width rather than the
38 px of height the strip cost, and the listening screen has height to
spare far less than width. The level is at the foot of the rail, showing
what it is set to and opening a picker that says what each level means -
the descriptions were tooltips before, on buttons nobody hovers.

**The bar** is the radio, on every page. The app keeps playing behind
Discover, the map and the Learn tab - deliberately, see
`Engine.start_audio` - but the volume and the mute lived only on the
listening screen, so the one thing everybody wants to change from anywhere
could be changed from one place. The bar shows what is playing and lets it
be turned down or off from wherever you are, and says so when another page
has borrowed the radio, which used to be visible only as silence.

The bar's volume and mute are not a second copy of the listening screen's:
`MainWindow` binds them to that screen's own controls, which stay the one
record of both (settings, the Recordings screen's hold). What the bar says
is worked out by `describe`, a plain function over the engine's state, for
the same reason the station panel's words are: it can be tested without a
window, and it is the part that has to be right.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRectF, QSize, Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..scan.classifier import format_frequency
from . import theme
from .assets import icon_path
from .levels import Level
from .theme import C, hover_text
from .widgets.icons import glyph

RAIL_WIDTH = 76
BAR_HEIGHT = 60


# -- the rail --------------------------------------------------------------


class RailButton(QAbstractButton):
    """One destination on the rail: a glyph with its name underneath.

    Painted rather than styled, because a stylesheet can neither put an icon
    font's glyph above a caption nor draw the small accent bar that marks
    where you are - and that bar is the one mark on the rail that has to be
    impossible to miss.
    """

    def __init__(self, icon: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._glyph = glyph(icon)
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedSize(64, 58)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        # A ring only for focus that arrived by the keyboard. Somebody who
        # tabs along the rail needs to see where they are; somebody who
        # clicked does not need a second mark beside the selection.
        self._keyboard_focus = False

    def focusInEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self._keyboard_focus = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
        )
        super().focusInEvent(event)

    def set_text(self, text: str) -> None:
        self.setText(text)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        return QSize(64, 58)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        on = self.isChecked()
        hovered = self.underMouse() and self.isEnabled()
        if on or hovered:
            path = QPainterPath()
            path.addRoundedRect(rect, 10, 10)
            painter.fillPath(path, QColor(C.ACCENT_SOFT if on else C.FIELD))
        if on:
            bar = QPainterPath()
            bar.addRoundedRect(
                QRectF(rect.left(), rect.center().y() - 9, 3, 18), 1.5, 1.5
            )
            painter.fillPath(bar, QColor(C.ACCENT))
        if self.hasFocus() and self._keyboard_focus:
            painter.setPen(QColor(C.ACCENT))
            painter.drawRoundedRect(rect, 10, 10)

        if not self.isEnabled():
            glyph_colour, text_colour = C.TEXT_OFF, C.TEXT_OFF
        elif on:
            glyph_colour, text_colour = C.ACCENT_TEXT, C.TEXT
        elif hovered:
            glyph_colour, text_colour = C.TEXT, C.TEXT
        else:
            glyph_colour, text_colour = C.TEXT_2, C.TEXT_2

        icon_font = QFont()
        icon_font.setFamilies(list(theme.ICON_FAMILIES))
        icon_font.setPixelSize(20)
        painter.setFont(icon_font)
        painter.setPen(QColor(glyph_colour))
        painter.drawText(
            QRectF(rect.left(), rect.top() + 7, rect.width(), 24),
            Qt.AlignmentFlag.AlignCenter,
            self._glyph,
        )
        label_font = QFont(self.font())
        label_font.setPixelSize(11)
        label_font.setWeight(QFont.Weight.DemiBold if on else QFont.Weight.Normal)
        painter.setFont(label_font)
        painter.setPen(QColor(text_colour))
        painter.drawText(
            QRectF(rect.left() - 2, rect.top() + 33, rect.width() + 4, 16),
            Qt.AlignmentFlag.AlignCenter,
            self.text(),
        )
        painter.end()


class _LevelOption(QAbstractButton):
    """One level in the picker: its name, and a sentence saying what it means."""

    def __init__(self, level: Level, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.level = level
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFixedSize(360, 58)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isChecked()
        if on or self.underMouse() or self.hasFocus():
            path = QPainterPath()
            path.addRoundedRect(rect, 8, 8)
            painter.fillPath(path, QColor(C.ACCENT_SOFT if on else C.HOVER))
        # The radio mark on the left: a ring, filled when this is the level.
        centre = QRectF(rect.left() + 12, rect.center().y() - 8, 16, 16)
        painter.setPen(QColor(C.ACCENT if on else C.BORDER_STRONG))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(centre)
        if on:
            painter.setBrush(QColor(C.ACCENT))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(centre.adjusted(4, 4, -4, -4))

        title = QFont(self.font())
        title.setPixelSize(13)
        title.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title)
        painter.setPen(QColor(C.TEXT))
        text_left = rect.left() + 40
        painter.drawText(
            QRectF(text_left, rect.top() + 9, rect.width() - 48, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.level.label,
        )
        body = QFont(self.font())
        body.setPixelSize(12)
        painter.setFont(body)
        painter.setPen(QColor(C.TEXT_2))
        painter.drawText(
            QRectF(text_left, rect.top() + 28, rect.width() - 48, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.level.description,
        )
        painter.end()


class LevelPicker(QFrame):
    """The three levels, each with what it means, in a popup off the rail."""

    chosen = QtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("levelPicker")
        self.setStyleSheet(
            theme.qss(
                "QFrame#levelPicker { background: @overlay; "
                "border: 1px solid @border; border-radius: 12px; }"
            )
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 10, 8, 8)
        layout.setSpacing(2)
        heading = QLabel("How much of the radio to show")
        theme.set_role(heading, "eyebrow")
        heading.setContentsMargins(10, 0, 0, 6)
        layout.addWidget(heading)
        self._options: list[_LevelOption] = []
        for level in Level:
            option = _LevelOption(level)
            option.clicked.connect(lambda _=False, lv=level: self._pick(lv))
            layout.addWidget(option)
            self._options.append(option)
        note = QLabel("The radio is the same at every level; only the controls change.")
        theme.set_role(note, "caption")
        note.setWordWrap(True)
        note.setContentsMargins(10, 6, 10, 0)
        layout.addWidget(note)

    def set_level(self, level: Level) -> None:
        for option in self._options:
            option.setChecked(option.level is level)

    def _pick(self, level: Level) -> None:
        self.set_level(level)
        self.hide()
        self.chosen.emit(int(level))

    def open_beside(self, anchor: QWidget) -> None:
        self.adjustSize()
        corner = anchor.mapToGlobal(QPoint(anchor.width() + 8, anchor.height()))
        self.move(corner.x(), corner.y() - self.height())
        self.show()
        for option in self._options:
            if option.isChecked():
                option.setFocus()


class NavRail(QFrame):
    """The pages down the left edge, and the level at the foot of them."""

    pageClicked = QtSignal(int)
    levelChosen = QtSignal(int)

    def __init__(
        self,
        pages: Sequence[tuple[str, str]],
        level: Level,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("rail")
        self.setFixedWidth(RAIL_WIDTH)
        self.setStyleSheet(
            theme.qss("QFrame#rail { background: @rail; border-right: 1px solid @line; }")
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 12, 6, 10)
        layout.setSpacing(4)

        mark = QLabel()
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setToolTip("BetterSDR")
        path = icon_path()
        if path is not None:
            mark.setPixmap(_logo(str(path), 30))
        else:
            mark.setText("SDR")
        mark.setFixedHeight(40)
        layout.addWidget(mark)
        layout.addSpacing(8)

        self.buttons: list[RailButton] = []
        for index, (icon, name) in enumerate(pages):
            button = RailButton(icon, name)
            button.setAutoExclusive(True)
            button.clicked.connect(lambda _=False, i=index: self.pageClicked.emit(i))
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)
            self.buttons.append(button)
        if self.buttons:
            self.buttons[0].setChecked(True)
        layout.addStretch(1)

        self.level_button = RailButton("sliders", level.label)
        self.level_button.setCheckable(False)
        self.level_button.setToolTip("How much of the radio to show")
        self.level_button.clicked.connect(self._open_levels)
        layout.addWidget(self.level_button, 0, Qt.AlignmentFlag.AlignHCenter)

        self.picker = LevelPicker(self)
        self.picker.set_level(level)
        self.picker.chosen.connect(self._level_picked)
        self.level = level

    def select(self, index: int) -> None:
        if 0 <= index < len(self.buttons):
            self.buttons[index].setChecked(True)

    def set_level(self, level: Level) -> None:
        self.level = level
        self.picker.set_level(level)
        self.level_button.set_text(level.label)

    def set_enabled_pages(self, enabled: bool, keep: Sequence[int] = ()) -> None:
        """Every page button and the level, on or off - all but `keep`.

        `keep` is what stays usable without a radio: the page the problem
        is shown on, and Learn.
        """
        for index, button in enumerate(self.buttons):
            button.setEnabled(enabled or index in keep)
        self.level_button.setEnabled(enabled)

    def _open_levels(self) -> None:
        self.picker.open_beside(self.level_button)

    def _level_picked(self, value: int) -> None:
        self.set_level(Level(value))
        self.levelChosen.emit(value)


def _logo(path: str, size: int) -> QPixmap:
    from PySide6.QtGui import QIcon

    ratio = 2
    pixmap = QIcon(path).pixmap(QSize(size * ratio, size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


# -- the now-playing bar ---------------------------------------------------


@dataclass(frozen=True)
class NowPlaying:
    """What the bar says, worked out from the engine's state."""

    icon: str
    title: str
    subtitle: str
    # Whether what is described is the user's own station - the thing the
    # listening screen is tuned to - rather than another page's borrowing.
    own: bool = True


def describe(
    *,
    center_hz: float,
    band_name: str = "",
    band_icon: str = "",
    station: str = "",
    programme: str = "",
    scanning: bool = False,
    monitoring: bool = False,
    receiving_adsb: bool = False,
    receiving_trunk: bool = False,
    trunk_call: str = "",
) -> NowPlaying:
    """What the radio is doing, in the bar's two lines.

    A page that has borrowed the radio wins over the station, because the
    station is not what is coming out of the speakers while it holds it - and
    saying so is the whole reason the bar mentions borrowing at all. Monitor
    is checked before a plain scan: a monitor session is a sweep that also
    plays what it finds.
    """
    if receiving_adsb:
        return NowPlaying(
            "plane", "Listening for aircraft", "1090 MHz · on the Aircraft page", False
        )
    if receiving_trunk:
        # `trunk_call` is the talkgroup a call is being played from, as the
        # Trunked page names it: what is coming out of the speakers, which
        # is what this bar is for.
        if trunk_call:
            return NowPlaying(
                "tower", trunk_call, "Playing a call · on the Trunked page", False
            )
        return NowPlaying(
            "tower", "Following a trunked system", "On the Trunked page", False
        )
    if monitoring:
        return NowPlaying(
            "waves", "Monitoring", "Playing channels as they come up", False
        )
    if scanning:
        return NowPlaying(
            "search", "Scanning", "Sound pauses until the scan finishes", False
        )
    title = format_frequency(center_hz)
    parts = [part for part in (station, programme) if part]
    if not parts and band_name:
        parts = [band_name]
    elif band_name and not programme:
        parts.append(band_name)
    return NowPlaying(band_icon or "radio", title, "  ·  ".join(parts))


@dataclass(frozen=True)
class Sound:
    """The bar's speaker button: which glyph, and what pressing it does."""

    glyph: str
    tooltip: str
    action: str  # "start", "mute", "unmute" or "" when it cannot be pressed


def sound_state(*, silent: bool, muted: bool, held: bool) -> Sound:
    """The speaker button, from the three reasons the radio can be quiet.

    The launch silence is a Play button rather than a crossed-out speaker:
    the app has not been asked to play yet, which is a different thing from
    having been asked to be quiet, and the first press of a beginner's should
    be the one that starts the sound.
    """
    if held:
        return Sound("mute", "The radio is muted while the Recordings page is open", "")
    if silent:
        return Sound("play", "Play the radio", "start")
    if muted:
        return Sound("mute", "Unmute", "unmute")
    return Sound("volume", "Mute", "mute")


class _Pill(QLabel):
    """A small rounded status: recording, overloaded."""

    def __init__(self, kind: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        colours = {
            "bad": (C.BAD_SOFT, C.BAD, C.BAD_LINE),
            "warn": (C.WARN_SOFT, C.WARN, C.WARN_LINE),
        }[kind]
        self.setStyleSheet(
            f"QLabel {{ background: {colours[0]}; color: {colours[1]};"
            f" border: 1px solid {colours[2]}; border-radius: 11px;"
            " padding: 2px 10px; font-size: 12px; font-weight: 600; }"
        )
        self.hide()

    def say(self, text: str, tooltip: str = "") -> None:
        if not text:
            self.hide()
            return
        if text != self.text():
            self.setText(text)
        self.setToolTip(hover_text(tooltip))
        self.show()


class _NowArea(QFrame):
    """The left of the bar - the icon and two lines - and a way to Listen."""

    clicked = QtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("nowArea")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Go to the listening screen")
        self.setStyleSheet(
            theme.qss(
                "QFrame#nowArea { border-radius: 10px; }"
                "QFrame#nowArea:hover { background: @field; }"
                "QLabel#nowIcon { background: @field; color: @accent-text;"
                " border-radius: 8px; font-size: 18px; }"
                "QLabel#nowTitle { font-size: 15px; font-weight: 600; }"
                "QLabel#nowSubtitle { font-size: 12px; color: @text-2; }"
            )
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 12, 4)
        layout.setSpacing(12)
        self.icon = QLabel()
        self.icon.setObjectName("nowIcon")
        self.icon.setFixedSize(38, 38)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.icon)
        lines = QVBoxLayout()
        lines.setSpacing(0)
        lines.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel()
        self.title.setObjectName("nowTitle")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("nowSubtitle")
        self.subtitle.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        lines.addStretch(1)
        lines.addWidget(self.title)
        lines.addWidget(self.subtitle)
        lines.addStretch(1)
        layout.addLayout(lines, 1)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class NowPlayingBar(QFrame):
    """The radio, on every page: what is playing, and how loud."""

    listenRequested = QtSignal()
    soundPressed = QtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("nowPlaying")
        self.setFixedHeight(BAR_HEIGHT)
        self.setStyleSheet(
            theme.qss(
                "QFrame#nowPlaying { background: @surface; border-top: 1px solid @line; }"
                "QLabel#tech { color: @text-3; font-size: 12px; }"
            )
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 16, 6)
        layout.setSpacing(10)

        self.now = _NowArea()
        self.now.clicked.connect(self.listenRequested)
        layout.addWidget(self.now, 1)

        self.recording = _Pill("bad")
        layout.addWidget(self.recording)
        self.overload = _Pill("warn")
        layout.addWidget(self.overload)
        self.tech = QLabel()
        self.tech.setObjectName("tech")
        self.tech.setToolTip("The window the radio is capturing, and its gain")
        layout.addWidget(self.tech)
        layout.addSpacing(8)

        self.sound = QToolButton()
        self.sound.setObjectName("soundButton")
        self.sound.setFixedSize(36, 36)
        theme.set_role(self.sound, "subtle")
        self.sound.setIconSize(QSize(18, 18))
        self.sound.clicked.connect(self._sound_clicked)
        layout.addWidget(self.sound)

        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(120)
        self.volume.setToolTip("Volume")
        layout.addWidget(self.volume)

        self._sound = Sound("", "", "")
        self._shown: NowPlaying | None = None

    def show_now(self, now: NowPlaying) -> None:
        if now == self._shown:
            return
        self._shown = now
        self.now.icon.setText(glyph(now.icon))
        self.now.title.setText(now.title)
        self.now.subtitle.setText(now.subtitle)
        self.now.subtitle.setVisible(bool(now.subtitle))

    def show_sound(self, sound: Sound) -> None:
        if sound == self._sound:
            return
        self._sound = sound
        colour = C.ACCENT_TEXT if sound.action == "start" else C.TEXT
        if not sound.action:
            colour = C.TEXT_OFF
        self.sound.setIcon(theme.icon(glyph(sound.glyph), colour, 18))
        self.sound.setToolTip(hover_text(sound.tooltip))
        self.sound.setEnabled(bool(sound.action))

    def _sound_clicked(self) -> None:
        if self._sound.action:
            self.soundPressed.emit(self._sound.action)


__all__ = [
    "BAR_HEIGHT",
    "RAIL_WIDTH",
    "LevelPicker",
    "NavRail",
    "NowPlaying",
    "NowPlayingBar",
    "RailButton",
    "Sound",
    "describe",
    "sound_state",
]
