from __future__ import annotations

from qfluentwidgets import Theme, setTheme, setThemeColor

ACCENT_COLOR = "#ff6900"  # Xiaomi orange
OK_COLOR = "#4cb86a"
WARNING_COLOR = "#e0a030"
ERROR_COLOR = "#e5534b"
PLOT_BACKGROUND = "#202020"
SERIES_COLORS = ("#ff8a3d", "#4aa8ff", "#5fd08a", "#d58cff", "#ffd24a", "#ff6f91")


def apply_theme() -> None:
    """Fluent (Windows 11) dark theme with the brand accent for every Fluent widget."""

    setTheme(Theme.DARK)
    setThemeColor(ACCENT_COLOR)
