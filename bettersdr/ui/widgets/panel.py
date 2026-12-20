"""The right-hand control column: grouped rows that appear with the level.

Phase 3 takes the listening screen from eight controls to about forty, which
is more than fits on any laptop and far more than belongs in one flat list. So
controls are grouped under headings and the whole column scrolls, and every
row still carries the minimum level at which it appears - promoting a control
stays a one-word change at its call site.

A section hides itself when every row in it is hidden. Without that, Simple
mode would be a screen of headings with nothing underneath them, which reads
as an app that has broken rather than one that is being quiet.

**The viewport is never given a stylesheet.** A stylesheet on a
`QScrollArea`'s viewport drags every descendant through the stylesheet style,
and `QLabel` is a `QFrame`, so each label starts painting a border it never
asked for. The content widget is named and styled instead, and the viewport
gets a palette.

**No row may dictate the column width.** A combo box asks to be as wide as
its longest entry, and the sound-card list contains names like "Speakers
(Realtek(R) Audio)" - which demanded 278 px of a 250 px column. The scroll
area cannot shrink a child below its minimum, and horizontal scrolling is
off, so the surplus was simply cut off the right-hand edge: buttons lost the
end of their centred captions and every spin box lost its arrows. Every field
is passed through `fit_to_column` on the way in, which is what keeps the
column honest.

**And the column is then measured rather than guessed.** `fit_to_column`
stops one field running away with the width; it does not make a fixed 272 px
enough for the widest *row*, which is a caption plus a field plus the space
between them. Measured at Expert, with the scrollbar the column always has,
that came to 305 px - so the fixed width cut 33 px off every spin box's
arrows and the right-hand edge of every combo. `fit_to_contents` asks the
built layout what it needs and adopts that as the minimum the column may
ever be, which is a number that cannot drift when a caption is reworded.
The panel is then a splitter pane rather than a fixed one: the minimum is
what keeps it honest, and the user is free to give it more.

**And the wheel scrolls the column rather than editing it.** Forty rows do
not fit on a laptop, so the way to the bottom of this panel is the wheel -
and Qt gives a wheel turn to whatever is under the pointer, which on the way
past is a combo box that has just changed the demodulation mode. Nothing
announces that, and the control is off screen before the effect is heard. So
a field takes the wheel only once it has been asked for: `guard_wheel` gives
every field a filter, a spin box or a slider has to be clicked first, and a
closed drop-down never takes it at all - a drop-down is scrolled by opening
it, and the open list is a window of its own that the filter never sees.
Every refused turn is handed to the column, because swallowing it stops the
scroll dead wherever the pointer happens to be, which reads as a stuck panel.

**And a spin box's arrows are stacked, and the whole of them is live.** The
moment a stylesheet touches a `QSpinBox`, Qt lays the up and down buttons out
itself - and the Windows 11 style puts them *side by side*, up to the left of
down, with four dead pixels of frame above and below each. Aiming at the top
right corner for "up" therefore hits either nothing or the down button, which
is the one wrong answer a stepper can give. The buttons are positioned here
instead: `subcontrol-origin: border` and top right over bottom right, so up
is above down and every pixel from the top border to the bottom one belongs
to one of them. The arrows are Qt's own `arrow-up-16.png` and
`arrow-down-16.png` out of the style library's resources, because a styled
button draws no arrow at all unless it is given an image, and a picture
carried inside Qt is one this app does not have to ship, collect into a
bundle or find a path to at runtime.

**A row can say what it means.** Passing `topic=` makes the caption a link
into the Learn tab - see `widgets/help.py` - and the panel gathers every one
of them onto a single `helpRequested`, so the listening screen connects once
rather than forty times. It is one more word at the call site, exactly like
`level`, and for the same reason: explaining a control belongs where the
control is declared, not in a second list that will drift out of step with
this one.

**And a section can be folded away.** Levels answer "how much of the radio do
I want to be shown"; collapsing answers "which of it am I using this
afternoon", and they are not the same question - somebody at Expert who is
listening to one FM station still wants the whole dial available and none of
it on screen. Clicking a heading folds the rows under it; the heading itself
never goes, because it is the only way to get them back.

**Three things can hide a row, and all three have to agree.** Its level, its
section being folded, and the view's own reason - HD Radio on a build with no
decoder, a status line with nothing to say. They arrive at different moments
from different code, so whoever ran last would otherwise win: a 30 Hz refresh
calling `setVisible(True)` on a row inside a folded section puts it back on
screen on its own. Each is recorded on the row and the visibility is derived
from all of them, which is what `set_row_visible` and `Section.apply_level`
are both doing.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..learn import has
from ..levels import Level
from ..theme import SPIN_ARROWS as THEME_SPIN_ARROWS
from ..theme import C, qss
from .help import HelpButton, HelpLabel, label_for

# Everything a heading may contain that a settings key may not.
_NOT_A_NAME = re.compile(r"[^a-z0-9]+")

# The width the column opens at, before `fit_to_contents` measures what the
# rows actually need. It is a floor rather than a ceiling now: a panel
# narrower than this looks like a strip whatever fits in it.
PANEL_WIDTH = 272
# How much wider than its own minimum the column is allowed to be dragged.
# Not a technical limit - it is that a control column half the window wide
# is a worse screen than a spectrum, and nothing in here gets better with
# more room.
MAX_PANEL_WIDTH = 520
# How little a combo box may shrink to. Small enough that the sound-card list
# cannot widen the panel, large enough that "System default" and "First to
# talk" read whole: at six characters the Output box said "System defa" at
# every size (2026-12-18), because the column's one shared caption width was
# set by its longest caption and the fields were left what remained.
MIN_FIELD_CHARS = 14
BACKGROUND = C.SURFACE
# Where a wrapped control remembers the row it was put in. A Qt property
# rather than an attribute, because the widget is a C++ object whose Python
# wrapper is not guaranteed to be the same one twice.
ROW_PROPERTY = "panelRow"
# And where a labelled field remembers its caption, for the same reason.
CAPTION_PROPERTY = "panelCaption"
# The two other reasons a row can be off screen, kept beside the row for the
# same reason: whichever of the three ran last must not be the one that wins.
# `panelAllowed` is what the level and the fold between them permit;
# `panelWanted` is whether the view has anything to put there.
ALLOWED_PROPERTY = "panelAllowed"
WANTED_PROPERTY = "panelWanted"
# Which way a heading will go when it is clicked. A pair of triangles rather
# than a plus and a minus: the triangle points at where the rows are, or at
# where they would be.
OPEN_GLYPH = "▾"
CLOSED_GLYPH = "▸"

# The spin box arrows, stacked and filling the right-hand edge - see the
# module notes for what the Windows 11 style does without them. Shared: any
# stylesheet that styles a spin box itself has to carry these too, or its
# boxes get the side-by-side buttons back.
# Now drawn by the application stylesheet for every spin box in the app;
# named here still, because a page that styles a spin box itself has to
# carry these after its own rules. See `theme.SPIN_ARROWS`.
SPIN_ARROWS = THEME_SPIN_ARROWS

PANEL_STYLE = qss("""
QWidget#panelContent { background: @surface; }
QWidget#panelContent QLabel { color: @text-2; background: transparent; }
QLabel#sectionTitle {
    color: @text-3; font-size: 11px; font-weight: 700;
    border-top: 1px solid @line;
    padding: 14px 0 6px 0; margin-top: 8px;
}
QLabel#sectionTitle[firstSection="true"] {
    border-top: none; padding-top: 4px; margin-top: 0px;
}
QLabel#sectionTitle:hover { color: @text; }
QWidget#panelContent QCheckBox { color: @text; padding: 3px 0; }
QPushButton#panelButton { padding: 5px 10px; }
""") + SPIN_ARROWS


def section_key(title: str) -> str:
    """A stable name for a section, for remembering that it was folded away.

    Derived from the heading rather than declared beside it, so a section
    cannot be added without one. A reworded heading forgets that it was
    collapsed, which is a shrug the next click fixes; a key typed by hand and
    mistyped matches nothing for ever, and nobody reports a section for
    failing to stay shut.
    """
    return _NOT_A_NAME.sub("-", title.lower()).strip("-")


def row_states(
    rows: Sequence[tuple[Level, bool]], level: Level, collapsed: bool
) -> tuple[tuple[bool, ...], bool]:
    """Which rows this level and this fold allow, and whether the heading is
    drawn.

    Each row is the level it appears at and whether the view has anything to
    put in it. Two questions come back, and they do not have the same answer.

    A folded section still has its heading, because the heading is the only
    way to unfold it - so the fold decides the rows and has no say over the
    title.

    A section with nothing to show has no heading either, and *nothing to
    show* means both things: no row at this level, and no row the view has
    filled. Simple mode would otherwise be a column of titles with nothing
    under them, which reads as an app that has broken rather than one being
    quiet - and the second half is not hypothetical, because at Simple the
    broadcast section is the HD Radio rows and nothing else, and those go
    away on every band that cannot carry HD.
    """
    reached = tuple(level >= minimum for minimum, _wanted in rows)
    allowed = tuple(row and not collapsed for row in reached)
    drawn = any(
        row and wanted
        for row, (_minimum, wanted) in zip(reached, rows, strict=True)
    )
    return allowed, drawn


def _row_of(widget: QWidget) -> QWidget:
    """The thing the layout actually holds, which may be a wrapper."""
    row = widget.property(ROW_PROPERTY)
    return row if isinstance(row, QWidget) else widget


def _flag(row: QWidget, name: str) -> bool:
    """One of the row's own reasons, defaulting to yes when never set."""
    value = row.property(name)
    return True if value is None else bool(value)


def set_row_visible(widget: QWidget, shown: bool) -> None:
    """Say whether the view has anything to put in this row.

    `add_wide` may wrap a control in a row of its own to carry the question
    mark that explains it, and `setVisible` on the control alone then hides
    half a row. Every caller that hides a control for a reason of its own
    goes through here, and a control that was never wrapped is simply itself.

    The wish is recorded rather than acted on directly, because it is only
    one of three: a row inside a folded section stays folded however often a
    30 Hz refresh says it has something to show.
    """
    row = _row_of(widget)
    # A labelled row is two widgets in the layout, and the caption has to go
    # with its field or it is left reading "Slot to hear" over nothing.
    caption = widget.property(CAPTION_PROPERTY)
    for part in (row, caption) if isinstance(caption, QWidget) else (row,):
        part.setProperty(WANTED_PROPERTY, bool(shown))
        part.setVisible(bool(shown) and _flag(part, ALLOWED_PROPERTY))
    # And the heading follows, because emptying the last row of a section is
    # how a heading is left over a gap. Found by walking up rather than
    # declared at the call site: a view that forgot would leave a title with
    # nothing under it, which is precisely the state nobody reports.
    owner = _panel_of(row)
    if owner is not None:
        owner.refresh_headings()


def _panel_of(row: QWidget) -> ControlPanel | None:
    node = row.parentWidget()
    while node is not None:
        if isinstance(node, ControlPanel):
            return node
        node = node.parentWidget()
    return None


def wheel_wanted(dropdown: bool, focused: bool) -> bool:
    """Whether a wheel turn over a field should change what it says.

    A column of forty controls is scrolled with the wheel, so the wheel
    passes over every control in it on the way past - and Qt hands the turn
    to whatever is under the pointer, which changes the demodulation mode of
    a radio somebody was only scrolling past. A setting altered that way is
    worse than a slow scroll: nothing announces it, and the control is off
    screen by the time the effect is heard.

    So a field has to have been asked for first. A spin box or a slider is
    asked for by clicking it, which gives it the keyboard focus; a drop-down
    is asked for by opening it, and the open list is a window of its own that
    this never sees - so a closed combo box never takes the wheel at all, not
    even the one it has focus from having been used a moment ago. Everything
    a turn is refused goes to the column instead, which is what the user was
    doing with it.
    """
    return focused and not dropdown


class _WheelGuard(QObject):
    """Refuses the wheel on a field and gives the turn to the column.

    One object filtering for every field rather than a subclass per widget
    type: the call sites build ordinary `QComboBox`es and `QSpinBox`es, and a
    rule that only holds for the ones that remembered to say so is the kind
    that stops holding the first time somebody adds a row.

    The refused event is forwarded rather than dropped. Swallowing it stops
    the scroll dead the moment the pointer crosses a control, which reads as
    a stuck panel - and the pointer is over a control most of the way down
    this column.
    """

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() != QEvent.Type.Wheel:
            return False
        focused = bool(watched.hasFocus())
        if wheel_wanted(isinstance(watched, QComboBox), focused):
            return False
        _scroll_the_column(watched, event)
        return True


# One filter for the whole application. It is stateless, and a QObject per
# field would be forty objects whose only job is to outlive nothing.
_GUARD = _WheelGuard()


def _scroll_the_column(widget: QWidget, event: QEvent) -> None:
    """Hand a refused wheel turn to the scrolling area the field sits in."""
    node = widget.parentWidget()
    while node is not None:
        if isinstance(node, QAbstractScrollArea):
            QApplication.sendEvent(node.viewport(), event)
            return
        node = node.parentWidget()


def guard_wheel(widget: QWidget) -> QWidget:
    """Make a field ignore the wheel until it has been asked for.

    The focus policy goes with it: a combo box and a spin box both take the
    focus on a wheel turn by default, so scrolling past one would leave it
    lit up as the control the keyboard is now pointed at.
    """
    if not isinstance(widget, QComboBox | QAbstractSpinBox | QAbstractSlider):
        return widget
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    widget.installEventFilter(_GUARD)
    return widget


def fit_to_column(widget: QWidget) -> QWidget:
    """Stop one field from setting the width of the whole column.

    A combo box's minimum width is its longest entry, and the sound-card list
    is full of names nobody chose. Capping the contents length decouples the
    two: the box still fills whatever the column gives it, and elides what
    does not fit rather than pushing the panel wider than it is allowed to be.

    Every field is then told to expand, so they all end at the same place. A
    column of boxes each sized to its own contents has a ragged right edge
    that reads as carelessness even when nobody can say what is wrong with it.

    Every field passes through here on its way into a row, which is why the
    wheel guard is fitted here too: a rule about what the wheel does that a
    call site has to remember is a rule that stops holding the first time
    somebody adds a control.

    And why a spin box stops reporting every keystroke. Qt's default is to
    emit `valueChanged` on each character typed, so a bandwidth of 1250 kHz
    entered by hand is four settings - 1, 12, 125, 1250 - and every one of
    them is a demodulator rebuilt, or in the correction box a retune. What
    the user meant is the number they finished typing, which is what
    `keyboardTracking(False)` reports: on Enter, or on the focus leaving.
    The arrows and the wheel are unaffected, because a step is finished the
    moment it happens.
    """
    guard_wheel(widget)
    if isinstance(widget, QAbstractSpinBox):
        widget.setKeyboardTracking(False)
    if isinstance(widget, QComboBox):
        widget.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        widget.setMinimumContentsLength(MIN_FIELD_CHARS)
    elif not isinstance(widget, QAbstractSpinBox):
        return widget
    policy = widget.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
    widget.setSizePolicy(policy)
    return widget


class SectionHeader(QLabel):
    """A section's heading, which is also the control that folds it away.

    A label rather than a button, because it has to keep looking like a
    heading: a column of forty controls under nine buttons would read as
    fifty controls. The triangle and the pointing cursor are the whole of the
    affordance, and they are enough - somebody who never notices them has
    lost nothing, which is the right trade for a control whose entire job is
    to get out of the way.
    """

    clicked = QtSignal()

    def __init__(
        self, title: str, first: bool = False, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._title = title.upper()
        self.setObjectName("sectionTitle")
        # A rule above each heading, except the first, where a line under the
        # top of the panel would read as a stray border rather than a divider.
        self.setProperty("firstSection", "true" if first else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Show or hide these controls")
        self.set_collapsed(False)

    def set_collapsed(self, collapsed: bool) -> None:
        glyph = CLOSED_GLYPH if collapsed else OPEN_GLYPH
        self.setText(f"{glyph}  {self._title}")

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt's name
        # On release rather than on press, so a click that started on the
        # heading and ended somewhere else does nothing - the same forgiveness
        # every button gives.
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class Section:
    """One heading and the rows under it."""

    def __init__(
        self,
        title: str,
        level: Level,
        layout: QFormLayout,
        first: bool = False,
        on_help: Callable[[str], None] | None = None,
        key: str = "",
    ) -> None:
        self.level = level
        self.key = key or section_key(title)
        self.collapsed = False
        self._layout = layout
        self._on_help = on_help
        self._rows: list[tuple[QWidget, Level]] = []
        # What level this section was last shown at, so folding it can redraw
        # itself without the panel having to hand the level back in.
        self._shown_at = Level.EXPERT
        # Every help affordance in this section, so a caller can check what a
        # built panel actually offers without walking the widget tree.
        self.topics: list[str] = []

        self.header = SectionHeader(title, first)
        self.header.clicked.connect(self.toggle)
        layout.addRow(self.header)

    def _armed(self, widget: HelpLabel | HelpButton, topic: str) -> None:
        widget.helpRequested.connect(self._on_help)
        self.topics.append(topic)

    def add(
        self,
        label: str,
        widget: QWidget,
        level: Level | None = None,
        topic: str = "",
    ) -> QWidget:
        """A labelled row. `level` defaults to the section's own.

        `topic` makes the caption itself the way in to what it means, which is
        the whole reason this is here rather than in a lookup table keyed on
        the caption text: two rows are called "Threshold" and they are not the
        same threshold.
        """
        at = self.level if level is None else level
        caption = label_for(label, topic)
        if isinstance(caption, HelpLabel) and self._on_help is not None:
            self._armed(caption, topic)
        self._layout.addRow(caption, fit_to_column(widget))
        self._rows.append((caption, at))
        self._rows.append((widget, at))
        widget.setProperty(CAPTION_PROPERTY, caption)
        return widget

    def add_wide(
        self, widget: QWidget, level: Level | None = None, topic: str = ""
    ) -> QWidget:
        """A row with no caption, for buttons and checkboxes that read alone.

        A check box carries its own text, and clicking that text has to keep
        toggling it - so the way in to the explanation is a question mark
        beside the row rather than the row itself. The returned widget is
        still the one that was passed in; only what the layout holds changes.
        """
        at = self.level if level is None else level
        fit_to_column(widget)
        row: QWidget = widget
        if topic and has(topic) and self._on_help is not None:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(4)
            line.addWidget(widget, 1)
            button = HelpButton(topic)
            self._armed(button, topic)
            line.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        self._layout.addRow(row)
        # The container, not the child: hiding only the check box would leave
        # an empty row the height of a control at every level below its own.
        self._rows.append((row, at))
        # And the caller is given the way back to it, because a view that
        # hides a control for its own reasons - HD Radio on a build with no
        # decoder - would otherwise leave the question mark beside it
        # floating in the column with nothing to its left.
        widget.setProperty(ROW_PROPERTY, row)
        return widget

    def apply_level(self, level: Level) -> bool:
        """Show what belongs at this level. Returns whether anything is left.

        What the level and the fold allow is recorded on each row as well as
        applied, because the view hides rows for reasons of its own on a
        timer - and a refresh that ran afterwards would otherwise reopen a
        section the user had just shut.
        """
        self._shown_at = level
        allowed, drawn = row_states(self._states(), level, self.collapsed)
        for (widget, _minimum), permitted in zip(self._rows, allowed, strict=True):
            widget.setProperty(ALLOWED_PROPERTY, permitted)
            widget.setVisible(permitted and _flag(widget, WANTED_PROPERTY))
        self.header.setVisible(drawn)
        return drawn

    def _states(self) -> list[tuple[Level, bool]]:
        """Each row's level, and whether the view has filled it."""
        return [
            (minimum, _flag(widget, WANTED_PROPERTY))
            for widget, minimum in self._rows
        ]

    def refresh_header(self) -> None:
        """Re-ask whether this heading has anything under it. Rows untouched."""
        _allowed, drawn = row_states(self._states(), self._shown_at, self.collapsed)
        self.header.setVisible(drawn)

    def set_collapsed(self, collapsed: bool) -> None:
        """Fold the rows away, or put them back. The heading stays either way."""
        collapsed = bool(collapsed)
        if collapsed == self.collapsed:
            return
        self.collapsed = collapsed
        self.header.set_collapsed(collapsed)
        self.apply_level(self._shown_at)

    def toggle(self) -> None:
        self.set_collapsed(not self.collapsed)


class ControlPanel(QScrollArea):
    """A scrolling column of `Section`s."""

    # Somebody clicked a control's name wanting to know what it means. The
    # panel gathers every row's affordance onto this one signal, so the view
    # above it connects once and knows nothing about which rows offer it.
    helpRequested = QtSignal(str)

    def __init__(self, width: int = PANEL_WIDTH, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # What the column asks for when it is first laid out. A splitter takes
        # its opening sizes from the size hints of its panes, so this is how
        # the panel says how wide it would like to be without also insisting
        # on it - `fit_to_contents` raises it to whatever the rows need, and
        # `set_preferred_width` puts back whatever the user last dragged.
        self._preferred = int(width)
        self.setMinimumWidth(int(width))
        self.setMaximumWidth(MAX_PANEL_WIDTH)
        self.setWidgetResizable(True)
        # A scroll area is horizontally Expanding by default, which in a
        # splitter means it takes its share of every pixel the window grows
        # by - at Simple, where three controls are showing, that had the
        # column half as wide again as it needed to be. Preferred keeps it at
        # the width it asked for and gives the spectrum the rest; dragging
        # the handle still overrides it, which is the whole point of a
        # splitter.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # A palette, not a stylesheet - see the module docstring.
        palette = self.viewport().palette()
        palette.setColor(QPalette.ColorRole.Window, QColor(BACKGROUND))
        self.viewport().setPalette(palette)
        self.viewport().setAutoFillBackground(True)

        content = QWidget()
        content.setObjectName("panelContent")
        content.setStyleSheet(PANEL_STYLE)
        outer = QVBoxLayout(content)
        outer.setContentsMargins(10, 6, 10, 12)
        outer.setSpacing(0)

        self._form = QFormLayout()
        self._form.setHorizontalSpacing(10)
        self._form.setVerticalSpacing(7)
        self._form.setLabelAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self._form.setFormAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self._form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow
        )
        outer.addLayout(self._form)
        outer.addStretch(1)
        self.setWidget(content)

        self._sections: list[Section] = []
        # The level the sections were last told about, so folding one can be
        # answered without asking the view what level it is on.
        self._level = Level.EXPERT

    # -- width -------------------------------------------------------------

    def sizeHint(self):  # noqa: N802 - Qt's name
        """As tall as a scroll area likes, and exactly as wide as asked for.

        A `QScrollArea` left to itself hints at the size of everything it
        contains, which in a splitter would open this pane over half the
        window and push the spectrum into a strip.
        """
        hint = super().sizeHint()
        hint.setWidth(self._preferred)
        return hint

    def fit_to_contents(self) -> int:
        """Adopt the width the widest level actually needs, and return it.

        Measured at Expert, because that is the most this column can ever be
        asked to show and a hidden row is not in a layout's minimum: measure
        at Simple and Expert is cut off at the right-hand edge, which is the
        fault this exists to end arriving by a new route. Measuring with
        *every* row visible is not the same thing and is worse - it includes
        the rows this level does not have, and sized the column 90 px wider
        than anything it can display.

        The caller sets the level it actually wants immediately afterwards;
        every one of them does so anyway, because the level is what the view
        was constructed with.
        """
        content = self.widget()
        if content is None:
            return self._preferred
        # And with nothing folded, for exactly the same reason: a row inside
        # a collapsed section is not in the layout's minimum either, so a
        # column measured while one was shut would be cut off at the edge the
        # moment it was opened again.
        folded = self.collapsed_keys
        self.set_collapsed(())
        self.set_level(Level.EXPERT)
        needed = content.minimumSizeHint().width() + self._scrollbar_width()
        needed += 2 * self.frameWidth()
        self._preferred = max(self._preferred, needed)
        self.setMinimumWidth(self._preferred)
        self.setMaximumWidth(max(MAX_PANEL_WIDTH, self._preferred))
        self.set_collapsed(folded)
        self.updateGeometry()
        return self._preferred

    def set_preferred_width(self, width: int) -> int:
        """Open at `width`, or at the minimum if that is wider. Returns it."""
        self._preferred = max(self.minimumWidth(), min(self.maximumWidth(), int(width)))
        self.updateGeometry()
        return self._preferred

    @property
    def preferred_width(self) -> int:
        return self._preferred

    def _scrollbar_width(self) -> int:
        """The scrollbar's own width, which the column always loses.

        Always, not sometimes: forty rows do not fit on any screen this app
        runs on, so the vertical bar is permanently there and the viewport is
        permanently that much narrower than the pane.

        The hint, never the current width: a widget that has not been shown
        yet is 100 px wide by default, whatever it is, and asking a scrollbar
        how wide it is before anybody has seen it made the column 88 px too
        wide - which is the same class of mistake as measuring the rows
        before a level has hidden any of them.
        """
        return self.verticalScrollBar().sizeHint().width()

    def section(
        self, title: str, level: Level = Level.STANDARD, key: str = ""
    ) -> Section:
        section = Section(
            title,
            level,
            self._form,
            first=not self._sections,
            on_help=self.helpRequested.emit,
            key=key,
        )
        self._sections.append(section)
        return section

    def set_level(self, level: Level) -> None:
        self._level = level
        for section in self._sections:
            section.apply_level(level)
        self._mark_first()

    def _mark_first(self) -> None:
        """Take the rule off whichever heading is now at the top.

        The first section in the code is not always the first on screen: at
        Simple, Sound and tuning has no rows (the volume lives on the
        window's bar), so its heading goes and the next one up would wear a
        divider with nothing above it - a stray line along the top of the
        panel, which is what the flag exists to prevent.
        """
        found = False
        for section in self._sections:
            first = not found and not section.header.isHidden()
            found = found or first
            wanted = "true" if first else "false"
            if section.header.property("firstSection") != wanted:
                section.header.setProperty("firstSection", wanted)
                section.header.style().unpolish(section.header)
                section.header.style().polish(section.header)
                # A repolish redraws the heading under its new rule but keeps
                # the size it measured under the old one. A heading that had
                # been first at Simple kept its 25 px at Standard, so its text
                # sat on its own rule, and the one that took its place kept
                # 44 (2026-12-18). A style change is what has it measure again.
                QApplication.sendEvent(
                    section.header, QEvent(QEvent.Type.StyleChange)
                )

    # -- folding -----------------------------------------------------------

    @property
    def collapsed_keys(self) -> tuple[str, ...]:
        """Which sections are folded away, in the order they were built."""
        return tuple(
            section.key for section in self._sections if section.collapsed
        )

    def refresh_headings(self) -> None:
        """Drop the heading of any section the view has just emptied."""
        for section in self._sections:
            section.refresh_header()
        self._mark_first()

    def set_collapsed(self, keys: Iterable[str]) -> None:
        """Fold exactly the sections named, and open every other one.

        Named rather than indexed, and every section is addressed rather than
        only the ones in the list, so a remembered set from a build with one
        section fewer restores the sections it does know and opens the rest.
        """
        wanted = set(keys)
        for section in self._sections:
            section.set_collapsed(section.key in wanted)

    @property
    def topics(self) -> tuple[str, ...]:
        """Every topic this panel offers a way in to, in the order built.

        Exists for the test that asserts each one actually has an article
        behind it. A control that looks like a link and does nothing is the
        one failure this feature can have that nobody would report.
        """
        return tuple(topic for section in self._sections for topic in section.topics)


def on_change(widget: QWidget, slot: Callable[..., None]) -> None:
    """Connect whichever "the user changed this" signal a widget has.

    Saves every call site from remembering that a check box toggles, a spin
    box changes its value and a combo box changes its index.
    """
    for name in ("toggled", "valueChanged", "currentIndexChanged", "clicked"):
        signal = getattr(widget, name, None)
        if signal is not None:
            signal.connect(slot)
            return
    raise TypeError(f"{type(widget).__name__} has no change signal to connect")


__all__ = [
    "ALLOWED_PROPERTY",
    "CLOSED_GLYPH",
    "MAX_PANEL_WIDTH",
    "MIN_FIELD_CHARS",
    "OPEN_GLYPH",
    "PANEL_STYLE",
    "PANEL_WIDTH",
    "ROW_PROPERTY",
    "SPIN_ARROWS",
    "WANTED_PROPERTY",
    "ControlPanel",
    "Section",
    "SectionHeader",
    "fit_to_column",
    "guard_wheel",
    "on_change",
    "row_states",
    "section_key",
    "set_row_visible",
    "wheel_wanted",
]
