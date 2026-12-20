"""Glyphs for the kinds of signal the app can find, and for its own controls.

Segoe Fluent Icons code points, not emoji. Emoji did the job of being
recognisable - a beginner reads a picture of an aeroplane faster than the
word "airband", and speed of recognition is the whole job of an icon in a
list - but they arrive in somebody else's colours, a head taller than the
word beside them, and as an empty box wherever the emoji font has no
picture for one (a shield, a pager). The Fluent glyphs are drawn in the
text's own colour at the text's own size, by the font Windows 11 draws its
own interface with, so an icon in a caption looks like part of the caption.

They need nothing set on the widget that shows them: the application font
lists the icon font after the text font (`theme.apply`), and Qt falls back
to it for any private-use code point in any string. That is why `glyph`
still returns a plain string and every call site is unchanged.

Names come from the band plan's `icon:` field, so adding a band with a new
icon is a data change here and nothing else.
"""

from __future__ import annotations

# A broadcast tower radiating: "something is transmitting".
FALLBACK = "\ue704"

GLYPHS = {
    # Band-plan icons.
    "radio": "\ue704",
    "globe": "\ue909",
    "truck": "\ue804",
    "ham": "\uec05",
    "music": "\ue8d6",
    "nav": "\ue707",
    "plane": "\ue709",
    "satellite": "\ue93e",
    "boat": "\ue7c1",
    "cloud": "\ue753",
    "shield": "\uea18",
    "key": "\ue72e",
    "walkie": "\ue720",
    "speaker": "\ue767",
    "pager": "\ue8bd",
    "chip": "\ue964",
    "wave": "\ue9d9",
    # The app's own controls.
    "left": "\ue76b",
    "right": "\ue76c",
    "up": "\ue70e",
    "down": "\ue70d",
    "back": "\ue72b",
    "question": "\ue897",
    "info": "\ue946",
    "star": "\ue734",
    "star-filled": "\ue735",
    # Pinned to Discover, on the Bookmarks page (Amendment 28).
    "pin": "\ue718",
    "pin-filled": "\ue842",
    "import": "\ue8b5",
    "export": "\uede1",
    "search": "\ue721",
    "headphones": "\ue7f6",
    "tower": "\uec05",
    "record": "\ue7c8",
    "book": "\ue82d",
    "volume": "\ue767",
    "mute": "\ue74f",
    "play": "\ue768",
    "pause": "\ue769",
    "stop": "\ue71a",
    # Solid, for a record button that is recording: the outline one beside
    # its words read as a tick box.
    "stop-filled": "\uee95",
    "folder": "\ue838",
    "history": "\ue81c",
    "warning": "\ue7ba",
    "settings": "\ue713",
    "sliders": "\ue9e9",
    "add": "\ue710",
    "remove": "\ue738",
    "close": "\ue711",
    "check": "\ue73e",
    "list": "\ue8fd",
    "people": "\ue716",
    "refresh": "\ue72c",
    "edit": "\ue70f",
    "save": "\ue74e",
    "download": "\ue896",
    "open": "\ue8a7",
    "chart": "\ue9d2",
    "waves": "\ue93e",
    "dot": "\ue91f",
    # The player's: back ten seconds and forward thirty, the pair a podcast
    # player offers and the only pair the font draws with the numbers in.
    "back-10": "\ued3c",
    "forward-30": "\ued3d",
    "delete": "\ue74d",
    "sort": "\ue8cb",
    "cut": "\ue8c6",
    # The player's strip, zoomed in to find where a song starts.
    "zoom-in": "\ue8a3",
    "zoom-out": "\ue71f",
}


def glyph(name: str) -> str:
    """The glyph for an icon name, or a neutral one for anything unknown.

    Never raises. A band plan with a typo in it should show a generic aerial,
    not crash the screen that is meant to be the friendly one.
    """
    return GLYPHS.get(name, FALLBACK)


__all__ = ["FALLBACK", "GLYPHS", "glyph"]
