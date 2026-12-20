"""Naming a bookmark as it is saved: the pop-up under the Listen page's button.

The user asked for the chance to name a frequency while saving it
(2026-12-19). Before this the star saved it at once under whatever the app
could find to call it - the station's callsign, a channel's name, or the
band - and renaming it meant going to the Bookmarks page and finding it.

So the button opens this, under itself, with that name already typed and
selected: Enter keeps it, typing replaces it. **Nothing is saved until Save**
(or Enter); Escape, Cancel or a click anywhere else leaves the list as it
was, because a pop-up that had already saved what it is asking about makes
Cancel a lie. On a frequency already saved it opens with the saved name,
says so in its heading, and offers Remove - which is how a bookmark is taken
out from the Listen page now, two clicks rather than one stray one.

The group is offered from Standard, as it is on the Bookmarks page; at
Simple a new bookmark is filed under its band, as before. Everything else a
bookmark has - its pin, notes, how it is heard - stays on the Bookmarks
page, and the pop-up says so rather than growing into a second editor.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPoint, Qt
from PySide6.QtCore import Signal as QtSignal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..theme import qss, set_role
from .panel import guard_wheel

POPUP_WIDTH = 340

POPUP_STYLE = qss("""
QDialog#bookmarkPopupWindow { background: transparent; }
QFrame#bookmarkPopup {
    background: @overlay; border: 1px solid @border-strong; border-radius: 10px;
}
QFrame#bookmarkPopup QLabel#fieldLabel { color: @text-2; }
QFrame#bookmarkPopup QLabel[role="heading"] { color: @text; }
QFrame#bookmarkPopup QLabel[role="caption"] { color: @text-3; }
""")
# The colours of the labels are said again here because the pop-up is a
# child of the page that opens it, and the Listen page's sheet greys every
# label under it - which would otherwise be the pop-up's title too.

NEW_TITLE = "Bookmark this frequency"
EDIT_TITLE = "Edit bookmark"
ELSEWHERE = "Pins and notes are on the Bookmarks page."


def chosen_name(typed: str, fallback: str) -> str:
    """The name to save: what was typed, or the suggestion if it was cleared.

    A bookmark with no name at all still lists, by its frequency, but the
    suggestion was the app's best answer a moment ago and is better than
    nothing.
    """
    return " ".join(typed.split()) or fallback


def group_choices(groups: Sequence[str], current: str) -> list[str]:
    """The groups to offer: every one in use, and this one, alphabetically."""
    return sorted({*groups, current} - {""}, key=str.lower)


class BookmarkPopup(QDialog):
    """Name, and from Standard group, one frequency being bookmarked."""

    # The name and the group, when Save is pressed.
    saved = QtSignal(str, str)
    # Remove, on a frequency that was already saved.
    removed = QtSignal()

    def __init__(
        self,
        parent: QWidget,
        *,
        frequency: str,
        name: str,
        fallback: str,
        group: str,
        groups: Sequence[str],
        show_group: bool,
        existing: bool,
    ) -> None:
        super().__init__(
            parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
        )
        self.setObjectName("bookmarkPopupWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setStyleSheet(POPUP_STYLE)
        self.setFixedWidth(POPUP_WIDTH)
        self._fallback = fallback or frequency
        self.existing = existing

        frame = QFrame(self)
        frame.setObjectName("bookmarkPopup")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)

        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        self.title = QLabel(EDIT_TITLE if existing else NEW_TITLE)
        set_role(self.title, "heading")
        layout.addWidget(self.title)
        where = QLabel(frequency)
        set_role(where, "caption")
        layout.addWidget(where)

        fields = QGridLayout()
        fields.setHorizontalSpacing(10)
        fields.setVerticalSpacing(8)
        fields.setColumnStretch(1, 1)

        self.name = QLineEdit(name)
        self.name.setPlaceholderText(self._fallback)
        # Selected, so typing replaces the suggestion and Enter keeps it.
        self.name.selectAll()
        fields.addWidget(_field_label("Name"), 0, 0)
        fields.addWidget(self.name, 0, 1)

        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.group.addItems(group_choices(groups, group))
        self.group.setCurrentText(group)
        self.group.setToolTip("Type a new name to start a group of its own.")
        guard_wheel(self.group)
        if show_group:
            fields.addWidget(_field_label("Group"), 1, 0)
            fields.addWidget(self.group, 1, 1)
        else:
            self.group.hide()
        layout.addLayout(fields)

        note = QLabel(ELSEWHERE)
        set_role(note, "caption")
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.remove_button = QPushButton("Remove")
        set_role(self.remove_button, "danger")
        self.remove_button.setAutoDefault(False)
        self.remove_button.clicked.connect(self._remove)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        self.save_button = QPushButton("Save")
        set_role(self.save_button, "primary")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self.accept)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)
        # Only now the row has a parent: shown any earlier, Remove is a
        # window of its own for an instant, which takes the focus and shuts
        # the pop-up.
        self.remove_button.setVisible(existing)

        for button in (self.remove_button, self.cancel_button, self.save_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.name.setFocus()

    def accept(self) -> None:
        self.saved.emit(
            chosen_name(self.name.text(), self._fallback),
            self.group.currentText().strip(),
        )
        super().accept()

    def _remove(self) -> None:
        self.removed.emit()
        super().reject()

    def show_under(self, anchor: QWidget) -> None:
        """Open just under `anchor`, centred on it, and on the screen."""
        self.adjustSize()
        below = anchor.mapToGlobal(QPoint(anchor.width() // 2, anchor.height() + 4))
        x = below.x() - self.width() // 2
        y = below.y()
        screen = anchor.screen()
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(x, area.right() - self.width()))
            if y + self.height() > area.bottom():
                y = anchor.mapToGlobal(QPoint(0, 0)).y() - self.height() - 4
        self.move(x, y)
        self.show()
        self.name.setFocus()


def _field_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("fieldLabel")
    return label


__all__ = [
    "EDIT_TITLE",
    "ELSEWHERE",
    "NEW_TITLE",
    "BookmarkPopup",
    "chosen_name",
    "group_choices",
]
