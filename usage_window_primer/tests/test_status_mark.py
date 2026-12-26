"""Tests that `status_html`'s inline primer mark matches the tray's PrimerMark geometry."""

from __future__ import annotations

import math
import re
import sys
import unittest
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import FIXED_NOW  # noqa: E402 - import follows the sys.path bootstrap above
from state_store import EMPTY_STATE  # noqa: E402 - same bootstrap
from status_html import render_status_html  # noqa: E402 - same bootstrap

#: The tray's primer-mark geometry (PrimerMark.swift): center, arc radius, start angle, and sweep on
#: the 24-unit y-down grid. The page's inline mark must match it point for point.
_MARK_CENTER = 12.0
_MARK_RADIUS = 9.0
_MARK_START_DEGREES = -90.0
_MARK_SWEEP_DEGREES = 300.0
_MARK_TOLERANCE = 0.01
_ARC_PATTERN = re.compile(r'<path d="M([\d.]+) ([\d.]+) A9 9 0 1 1 ([\d.]+) ([\d.]+)"')
_SPARK_PATH = 'd="M12 6.6 Q12 12 17.4 12 Q12 12 12 17.4 Q12 12 6.6 12 Q12 12 12 6.6 Z"'


def _mark_point(degrees: float) -> tuple[float, float]:
    """The point at *degrees* on the primer-mark arc, in the y-down grid PrimerMark.swift uses."""
    radians = math.radians(degrees)
    return (
        _MARK_CENTER + _MARK_RADIUS * math.cos(radians),
        _MARK_CENTER + _MARK_RADIUS * math.sin(radians),
    )


def _page() -> str:
    """A rendered page with no config and an empty state; the mark is state-independent."""
    return render_status_html(
        None, EMPTY_STATE, [], now=FIXED_NOW, state_dir_label="~/.usage_window_primer"
    )


class MarkGeometryTest(unittest.TestCase):
    """The inline primer mark matches the tray's PrimerMark: opening in the upper left."""

    def test_arc_endpoints_match_tray_geometry(self) -> None:
        match = _ARC_PATTERN.search(_page())
        assert match is not None, "A1 arc path not found in the page"
        start_x, start_y, end_x, end_y = (float(value) for value in match.groups())
        want_start = _mark_point(_MARK_START_DEGREES)
        want_end = _mark_point(_MARK_START_DEGREES + _MARK_SWEEP_DEGREES)
        self.assertAlmostEqual(start_x, want_start[0], delta=_MARK_TOLERANCE)
        self.assertAlmostEqual(start_y, want_start[1], delta=_MARK_TOLERANCE)
        self.assertAlmostEqual(end_x, want_end[0], delta=_MARK_TOLERANCE)
        self.assertAlmostEqual(end_y, want_end[1], delta=_MARK_TOLERANCE)
        # The gap runs from 10 o'clock to 12 o'clock: both ends sit above center, the
        # start is at 12 o'clock, and the end is left of center, so the opening is upper left.
        self.assertAlmostEqual(start_x, _MARK_CENTER, delta=_MARK_TOLERANCE)
        self.assertLess(start_y, _MARK_CENTER)
        self.assertLess(end_x, _MARK_CENTER)
        self.assertLess(end_y, _MARK_CENTER)

    def test_spark_uses_curved_points_like_tray(self) -> None:
        self.assertIn(_SPARK_PATH, _page())


if __name__ == "__main__":
    unittest.main()
