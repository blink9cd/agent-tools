"""Tests for `uwp_icon`: the dawn gauge drawings, their geometry, and the committed copies."""

from __future__ import annotations

import contextlib
import io
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import _uwp_fixtures  # noqa: F401 - puts src/ and the shared libraries on sys.path
import atomic_write
import menubar
import uwp_cli
import uwp_icon

#: The SVG namespace, as ElementTree spells a tag inside it.
NS = "{http://www.w3.org/2000/svg}"
#: The project folder: `src/` sits one below it.
PROJECT = Path(uwp_icon.__file__).resolve().parents[1]
MARK_SWIFT = PROJECT / "app" / "Sources" / "PrimerCore" / "PrimerMark.swift"
#: A `public static let name: CGFloat = value` line in the Swift mark.
SWIFT_CONSTANT = re.compile(r"static let (\w+): CGFloat = (-?\d+(?:\.\d+)?)")
SWIFT_CENTER = re.compile(r"static let center = CGPoint\(x: (\d+), y: (\d+)\)")


def elements(text: str, tag: str) -> list[ET.Element]:
    """Every `tag` element in the SVG `text`."""
    return ET.fromstring(text).findall(f".//{NS}{tag}")


def swift_constants() -> dict[str, float]:
    """The Swift mark's CGFloat constants, read as text."""
    swift = MARK_SWIFT.read_text(encoding="utf-8")
    return {name: float(value) for name, value in SWIFT_CONSTANT.findall(swift)}


class GeometryTest(unittest.TestCase):
    """The icon restates `PrimerMark.swift`'s geometry; a change to either fails here."""

    def test_the_constants_match_the_swift_mark(self) -> None:
        swift = swift_constants()
        for name, ours in (
            ("grid", uwp_icon.GRID),
            ("arcRadius", uwp_icon.ARC_RADIUS),
            ("arcLineWidth", uwp_icon.ARC_LINE_WIDTH),
            ("arcStartDegrees", uwp_icon.ARC_START_DEGREES),
            ("arcSweepDegrees", uwp_icon.ARC_SWEEP_DEGREES),
            ("sparkOuterRadius", uwp_icon.SPARK_OUTER_RADIUS),
        ):
            with self.subTest(name=name):
                self.assertEqual(swift[name], ours)

    def test_the_center_matches_the_swift_mark(self) -> None:
        found = SWIFT_CENTER.search(MARK_SWIFT.read_text(encoding="utf-8"))
        assert found is not None
        self.assertEqual(
            (float(found.group(1)), float(found.group(2))), uwp_icon.CENTER
        )

    def test_point_at_runs_y_down(self) -> None:
        self.assertEqual(uwp_icon.point_at(90.0), (12.0, 21.0))
        start = uwp_icon.point_at(uwp_icon.ARC_START_DEGREES)
        self.assertAlmostEqual(start[0], 12.0, places=6)
        self.assertAlmostEqual(start[1], 3.0, places=6)

    def test_the_progress_run_is_the_tray_arc_the_long_way(self) -> None:
        self.assertEqual(uwp_icon.progress_path(), "M12 3 A9 9 0 1 1 4.206 7.5")

    def test_the_spark_curves_through_the_center(self) -> None:
        self.assertEqual(
            uwp_icon.spark_path(),
            "M12 6.6 Q12 12 17.4 12 Q12 12 12 17.4 Q12 12 6.6 12 Q12 12 12 6.6 Z",
        )


class TextTest(unittest.TestCase):
    """The small text helpers."""

    def test_num_drops_trailing_zeros(self) -> None:
        self.assertEqual(uwp_icon.num(152.0), "152")
        self.assertEqual(uwp_icon.num(2.2), "2.2")

    def test_num_never_writes_negative_zero(self) -> None:
        self.assertEqual(uwp_icon.num(-0.0001), "0")

    def test_the_grid_center_lands_on_the_canvas_center(self) -> None:
        self.assertEqual(
            uwp_icon.on_grid(30.0, ""),
            '<g transform="translate(152 152) scale(30)"></g>',
        )


class LargeTest(unittest.TestCase):
    """The drawing above 32 pixels."""

    def setUp(self) -> None:
        self.text = uwp_icon.large_svg()

    def test_it_is_deterministic(self) -> None:
        self.assertEqual(self.text, uwp_icon.large_svg())

    def test_it_defines_the_dawn_and_the_glow(self) -> None:
        stops = [s.get("stop-color") for s in elements(self.text, "stop")]
        self.assertEqual(stops, list(uwp_icon.SKY))
        filters = {f.get("id") for f in elements(self.text, "filter")}
        self.assertEqual(filters, {"glow"})

    def test_the_tile_and_its_hairline(self) -> None:
        tile, hairline = elements(self.text, "rect")
        self.assertEqual(
            (tile.get("x"), tile.get("width"), tile.get("rx"), tile.get("fill")),
            ("100", "824", "185", "url(#sky)"),
        )
        self.assertEqual(hairline.get("stroke-opacity"), "0.18")

    def test_the_track_is_a_full_gray_circle(self) -> None:
        (track,) = elements(self.text, "circle")
        self.assertEqual(
            (track.get("cx"), track.get("cy"), track.get("r"), track.get("fill")),
            ("12", "12", "9", "none"),
        )
        self.assertEqual(track.get("stroke"), uwp_icon.TRACK_COLOR)
        self.assertEqual(track.get("stroke-width"), "2.2")

    def test_the_progress_the_glow_and_the_spark(self) -> None:
        paths = elements(self.text, "path")
        progress = [p for p in paths if p.get("stroke") == uwp_icon.PROGRESS_COLOR]
        self.assertEqual(len(progress), 1)
        self.assertEqual(progress[0].get("stroke-linecap"), "round")
        sparks = [p for p in paths if p.get("fill") == uwp_icon.SPARK_COLOR]
        self.assertEqual(len(sparks), 2)
        self.assertEqual(sparks[0].get("filter"), "url(#glow)")

    def test_the_document_ends_in_one_newline(self) -> None:
        self.assertTrue(self.text.endswith("</svg>\n"))


class SmallTest(unittest.TestCase):
    """The drawing at 32 pixels and below."""

    def setUp(self) -> None:
        self.text = uwp_icon.small_svg()

    def test_it_has_no_gradient_or_filter_and_one_rect(self) -> None:
        for tag in ("linearGradient", "filter"):
            with self.subTest(tag=tag):
                self.assertEqual(elements(self.text, tag), [])
        self.assertEqual(len(elements(self.text, "rect")), 1)

    def test_a_flat_tile_and_a_bigger_mark(self) -> None:
        self.assertEqual(elements(self.text, "rect")[0].get("fill"), uwp_icon.SMALL_SKY)
        self.assertIn(f"scale({uwp_icon.num(uwp_icon.SMALL_SCALE)})", self.text)
        (track,) = elements(self.text, "circle")
        self.assertEqual(track.get("stroke"), uwp_icon.TRACK_COLOR)
        fills = [p.get("fill") for p in elements(self.text, "path")]
        self.assertEqual(fills.count(uwp_icon.SPARK_COLOR), 1)


class FilesTest(unittest.TestCase):
    """`drawings`, `stale`, and `write_all` over a temporary folder."""

    def setUp(self) -> None:
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name) / "icon"

    def test_written_drawings_are_current(self) -> None:
        written = uwp_icon.write_all(self.folder)
        self.assertEqual(
            [p.name for p in written], ["app-icon.svg", "app-icon-small.svg"]
        )
        self.assertEqual(uwp_icon.stale(self.folder), [])

    def test_a_changed_drawing_is_stale(self) -> None:
        uwp_icon.write_all(self.folder)
        atomic_write.replace_text(self.folder / "app-icon.svg", "<svg/>\n")
        self.assertEqual(uwp_icon.stale(self.folder), [self.folder / "app-icon.svg"])

    def test_a_missing_drawing_is_stale(self) -> None:
        self.assertEqual(len(uwp_icon.stale(self.folder)), 2)

    def test_the_committed_folder_sits_beside_the_entry_script(self) -> None:
        self.assertEqual(uwp_icon.ICON_DIR, PROJECT / "icon")


class IconModesTest(unittest.TestCase):
    """`--mode icon-write` and `--mode icon-check`: no host, and no other option."""

    def setUp(self) -> None:
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name) / "icon"

    def run_icons(self, *, write: bool) -> tuple[int, str]:
        """Run the icon mode against the temporary folder; its code and its output."""
        shown = io.StringIO()
        code = uwp_cli.run_icons(write, shown, self.folder)
        return code, shown.getvalue()

    def test_write_then_check_passes(self) -> None:
        code, said = self.run_icons(write=True)
        self.assertEqual(code, 0)
        self.assertEqual(said, "wrote app-icon.svg\nwrote app-icon-small.svg\n")
        code, said = self.run_icons(write=False)
        self.assertEqual(code, 0)
        self.assertEqual(said, "usage-window-primer icons: 2 current, 0 stale\n")

    def test_check_names_a_stale_drawing(self) -> None:
        self.run_icons(write=True)
        atomic_write.replace_text(self.folder / "app-icon-small.svg", "<svg/>\n")
        code, said = self.run_icons(write=False)
        self.assertEqual(code, 1)
        self.assertIn("STALE: app-icon-small.svg", said)
        self.assertIn("usage-window-primer icons: 1 current, 1 stale", said)
        self.assertIn("--mode icon-write", said)

    def test_the_committed_drawings_are_current_and_no_host_is_built(self) -> None:
        def no_host() -> object:
            raise AssertionError("an icon mode must not build a host")

        with (
            mock.patch.object(menubar, "real_host", no_host),
            contextlib.redirect_stdout(io.StringIO()) as shown,
        ):
            code = menubar.main(["--mode", "icon-check"])
        self.assertEqual(code, 0, shown.getvalue())
        self.assertIn("2 current, 0 stale", shown.getvalue())

    def test_an_unwritable_folder_is_exit_1(self) -> None:
        atomic_write.replace_text(self.folder.parent / "blocker", "")
        blocked = self.folder.parent / "blocker" / "icon"
        with (
            mock.patch.object(uwp_icon, "ICON_DIR", blocked),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            code = menubar.main(["--mode", "icon-write"])
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err.getvalue())


class IconPairingTest(unittest.TestCase):
    """Every other mode's option is refused with an icon mode, exit 2, one ERROR line."""

    def test_each_foreign_option_is_refused(self) -> None:
        for mode in uwp_cli.ICON_MODES:
            for extra, said in (
                (("--format", "json"), "--format json"),
                (("--state", "on"), "--state"),
                (("--label", "local.usage-window-primer"), "--label"),
                (("--out-dir", "x"), "--out-dir"),
                (("--sign",), "--sign"),
                (("--no-sign",), "--sign"),
            ):
                with (
                    self.subTest(mode=mode, extra=extra),
                    contextlib.redirect_stderr(io.StringIO()) as err,
                ):
                    code = menubar.main(["--mode", mode, *extra])
                    self.assertEqual(code, 2)
                    self.assertEqual(err.getvalue().count("ERROR:"), 1)
                    self.assertIn(said, err.getvalue())


if __name__ == "__main__":
    unittest.main()
