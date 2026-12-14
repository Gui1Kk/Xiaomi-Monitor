from __future__ import annotations

from qfluentwidgets import Theme, setTheme, setThemeColor

ACCENT_COLOR = "#ff6900"  # Xiaomi orange
PLOT_BACKGROUND = "#202020"


def apply_theme() -> None:
    """Fluent (Windows 11) dark theme with the brand accent for every Fluent widget."""

    setTheme(Theme.DARK)
    setThemeColor(ACCENT_COLOR)
