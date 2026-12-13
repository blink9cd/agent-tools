"""Tests for `uwp_switch`: exact-label primer switch safety and own-agent switch."""

from __future__ import annotations

import contextlib
import io
import unittest

import _uwp_fixtures as fx
import uwp_switch

PRIMER_LABEL = "local.usage-window-primer"


class SwitchPrimerTest(unittest.TestCase):
    """Verify `switch_primer` toggles strictly the declared primer label."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def test_switches_primer_off_and_on_when_label_omitted(self) -> None:
        self.kit.put_plist(PRIMER_LABEL)
        self.assertEqual(
            uwp_switch.switch_primer(self.kit.host, self.kit.layout, on=False), 0
        )
        self.assertEqual(
            uwp_switch.switch_primer(self.kit.host, self.kit.layout, on=True), 0
        )
        self.assertEqual(
            self.kit.out.getvalue(),
            f"{uwp_switch.SWITCH_TOOL}: switched off {PRIMER_LABEL}\n"
            f"{uwp_switch.SWITCH_TOOL}: switched on {PRIMER_LABEL}\n",
        )

    def test_accepts_explicit_matching_label(self) -> None:
        self.kit.put_plist(PRIMER_LABEL)
        code = uwp_switch.switch_primer(
            self.kit.host, self.kit.layout, on=False, label=PRIMER_LABEL
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            self.kit.out.getvalue(),
            f"{uwp_switch.SWITCH_TOOL}: switched off {PRIMER_LABEL}\n",
        )

    def test_refuses_another_local_label_without_touching_launchd(self) -> None:
        other = "local.other-agent"
        self.kit.put_plist(other)
        code = uwp_switch.switch_primer(
            self.kit.host, self.kit.layout, on=True, label=other
        )
        self.assertEqual(code, 2)
        first = self.kit.out.getvalue().splitlines()[0]
        self.assertTrue(
            first.startswith(f"{uwp_switch.SWITCH_TOOL}: could not switch on: "), first
        )
        self.assertIn(PRIMER_LABEL, first)
        self.assertIn("ERROR:", self.kit.err.getvalue())
        self.assertEqual(self.kit.switch_calls, [])

    def test_refuses_trays_own_label_without_touching_launchd(self) -> None:
        self.kit.put_app()
        code = uwp_switch.switch_primer(
            self.kit.host,
            self.kit.layout,
            on=False,
            label=self.kit.layout.launchd_label,
        )
        self.assertEqual(code, 2)
        first = self.kit.out.getvalue().splitlines()[0]
        self.assertTrue(
            first.startswith(f"{uwp_switch.SWITCH_TOOL}: could not switch off: "), first
        )
        self.assertEqual(self.kit.switch_calls, [])

    def test_refuses_missing_primer_plist(self) -> None:
        code = uwp_switch.switch_primer(self.kit.host, self.kit.layout, on=False)
        self.assertEqual(code, 2)
        self.assertIn("no plist", self.kit.out.getvalue())
        self.assertEqual(self.kit.switch_calls, [])


class SwitchOwnTest(unittest.TestCase):
    """Verify `switch_own` and `report_unbuilt`."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def test_switch_own_disables_and_enables_tray(self) -> None:
        self.kit.put_app()
        self.assertEqual(
            uwp_switch.switch_own(self.kit.host, self.kit.layout, on=False), 0
        )
        self.assertEqual(
            uwp_switch.switch_own(self.kit.host, self.kit.layout, on=True), 0
        )
        self.assertEqual(
            self.kit.out.getvalue(),
            f"{uwp_switch.SWITCH_TOOL}: switched off\n"
            f"{uwp_switch.SWITCH_TOOL}: switched on\n",
        )

    def test_report_unbuilt_prints_could_not_line(self) -> None:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = uwp_switch.report_unbuilt(on=True, error=OSError("no launchctl"))
        self.assertEqual(code, 2)
        self.assertEqual(
            out.getvalue(),
            f"{uwp_switch.SWITCH_TOOL}: could not switch on: no launchctl\n",
        )
        self.assertEqual(err.getvalue(), "ERROR: no launchctl\n")


if __name__ == "__main__":
    unittest.main()
