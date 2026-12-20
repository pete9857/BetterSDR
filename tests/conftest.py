"""What every test shares: offscreen Qt, with the fonts it would really use.

Offscreen Qt finds no fonts unless it is told where they are, and then every
glyph is a box of a width of its own. A test asking whether the listening
screen's top row fits the window's 900 px minimum measured those boxes and
came out 74 px wider than the real window does. These are the two lines
`tools/screenshots.py` sets, for the same reason. Set before any test module
makes the application, which is the only time Qt reads them.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts")
)
