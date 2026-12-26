"""Tests for ``remote_session_reviver.py`` (``--mode install-skill`` and ``--mode check-skill``)."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import remote_session_reviver as rsr  # noqa: E402 - import follows the sys.path bootstrap above


class RemoteSessionReviverInstallTest(unittest.TestCase):
    """Dry-run, idempotent apply, check-skill, and symlink/path safety guards."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.source = self.root / "SKILL.md"
        self.source.write_text(
            "# Reviver skill\nbody\n", encoding="utf-8", newline="\n"
        )
        self.target_dir = (
            self.home / ".claude" / "scheduled-tasks" / "remote-session-reviver"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        seams = rsr.Seams(home=self.home, out=out, err=err)
        code = rsr.main(argv, seams=seams)
        return code, out.getvalue(), err.getvalue()

    def test_install_skill_dry_run_does_not_write_and_exits_zero(self) -> None:
        code, out, err = self._run(
            [
                "--mode",
                "install-skill",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code, rsr.EXIT_OK, err)
        self.assertIn("DRY-RUN", out)
        self.assertIn("--apply", out)
        self.assertFalse(self.target_dir.exists())

    def test_install_skill_apply_creates_dir_writes_atomically_and_is_idempotent(
        self,
    ) -> None:
        code, out, err = self._run(
            [
                "--mode",
                "install-skill",
                "--apply",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code, rsr.EXIT_OK, err)
        self.assertIn("Installed", out)
        installed = self.target_dir / "SKILL.md"
        self.assertTrue(installed.is_file())
        self.assertEqual(installed.read_bytes(), self.source.read_bytes())

        # Second --apply is idempotent
        code2, out2, err2 = self._run(
            [
                "--mode",
                "install-skill",
                "--apply",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code2, rsr.EXIT_OK, err2)
        self.assertIn("Up to date", out2)

        # Dry-run when already up to date reports up to date
        code_dry, out_dry, err_dry = self._run(
            [
                "--mode",
                "install-skill",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code_dry, rsr.EXIT_OK, err_dry)
        self.assertIn("Up to date", out_dry)

        # Updating source causes dry-run to report update and --apply to replace atomically
        self.source.write_text("# Reviver skill v2\n", encoding="utf-8", newline="\n")
        code_dry2, out_dry2, _err_dry2 = self._run(
            [
                "--mode",
                "install-skill",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code_dry2, rsr.EXIT_OK)
        self.assertIn("DRY-RUN", out_dry2)
        self.assertIn("update", out_dry2.lower())

        code3, out3, err3 = self._run(
            [
                "--mode",
                "install-skill",
                "--apply",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code3, rsr.EXIT_OK, err3)
        self.assertIn("Updated", out3)
        self.assertEqual(installed.read_bytes(), self.source.read_bytes())

    def test_check_skill_reports_missing_out_of_date_and_up_to_date(self) -> None:
        # Missing
        code, out, err = self._run(
            [
                "--mode",
                "check-skill",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code, rsr.EXIT_DIFF, err)
        self.assertIn("missing", out.lower())

        # Out of date
        self.target_dir.mkdir(parents=True)
        (self.target_dir / "SKILL.md").write_text(
            "stale\n", encoding="utf-8", newline="\n"
        )
        code2, out2, _err2 = self._run(
            [
                "--mode",
                "check-skill",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code2, rsr.EXIT_DIFF)
        self.assertIn("out of date", out2.lower())

        # Up to date
        (self.target_dir / "SKILL.md").write_bytes(self.source.read_bytes())
        code3, out3, _err3 = self._run(
            [
                "--mode",
                "check-skill",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code3, rsr.EXIT_OK)
        self.assertIn("up to date", out3.lower())

    def test_default_target_dir_and_source_use_home_and_sibling_skill(self) -> None:
        code, out, err = self._run(["--mode", "install-skill"])
        self.assertEqual(code, rsr.EXIT_OK, err)
        self.assertIn(str(self.target_dir), out)

    def test_refuses_apply_with_check_skill_and_control_chars(self) -> None:
        code, _out, err = self._run(["--mode", "check-skill", "--apply"])
        self.assertEqual(code, rsr.EXIT_USAGE)
        self.assertIn("--apply", err)

        code2, _out2, err2 = self._run(
            ["--mode", "install-skill", "--target-dir", f"{self.target_dir}\x07bad"]
        )
        self.assertEqual(code2, rsr.EXIT_USAGE)
        self.assertIn("control character", err2.lower())

        code3, _out3, err3 = self._run(
            ["--mode", "install-skill", "--source", f"{self.source}\n"]
        )
        self.assertEqual(code3, rsr.EXIT_USAGE)
        self.assertIn("control character", err3.lower())

    def test_refuses_missing_or_directory_source(self) -> None:
        missing = self.root / "nope.md"
        code, _out, err = self._run(
            [
                "--mode",
                "install-skill",
                "--source",
                str(missing),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code, rsr.EXIT_USAGE)
        self.assertIn("ERROR:", err)

        dir_source = self.root / "dir_source"
        dir_source.mkdir()
        code2, _out2, err2 = self._run(
            [
                "--mode",
                "install-skill",
                "--source",
                str(dir_source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code2, rsr.EXIT_USAGE)
        self.assertIn("regular file", err2)

    @unittest.skipUnless(os.name == "posix", "POSIX symlink tests")
    def test_symlink_and_non_file_guards_refuse_unsafe_paths(self) -> None:
        # Symlink source
        sym_source = self.root / "sym_skill.md"
        sym_source.symlink_to(self.source)
        code, _out, err = self._run(
            [
                "--mode",
                "install-skill",
                "--source",
                str(sym_source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code, rsr.EXIT_USAGE)
        self.assertIn("symbolic link", err.lower())

        # Symlink parent directory (~/.claude -> elsewhere)
        decoy = self.root / "decoy"
        decoy.mkdir()
        (self.home / ".claude").symlink_to(decoy)
        code2, _out2, err2 = self._run(
            [
                "--mode",
                "install-skill",
                "--apply",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code2, rsr.EXIT_USAGE)
        self.assertIn("symlink", err2.lower())
        (self.home / ".claude").unlink()

        # Symlink destination SKILL.md
        self.target_dir.mkdir(parents=True)
        dest_file = self.target_dir / "SKILL.md"
        dest_file.symlink_to(self.source)
        code3, _out3, err3 = self._run(
            [
                "--mode",
                "install-skill",
                "--apply",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code3, rsr.EXIT_USAGE)
        self.assertIn("symbolic link", err3.lower())
        dest_file.unlink()

        # Directory where destination SKILL.md belongs
        dest_file.mkdir()
        code4, _out4, err4 = self._run(
            [
                "--mode",
                "check-skill",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code4, rsr.EXIT_USAGE)
        self.assertIn("regular file", err4.lower())

    def test_refuses_file_blocking_target_dir_ancestor(self) -> None:
        (self.home / ".claude").write_text("not a dir", encoding="utf-8", newline="\n")
        code, _out, err = self._run(
            [
                "--mode",
                "install-skill",
                "--apply",
                "--source",
                str(self.source),
                "--target-dir",
                str(self.target_dir),
            ]
        )
        self.assertEqual(code, rsr.EXIT_USAGE)
        self.assertIn("not a directory", err.lower())

    def test_help_documents_defaults_and_prerequisites(self) -> None:
        parser = rsr.build_parser(self.target_dir, self.source)
        help_text = parser.format_help()
        self.assertIn("Prerequisites:", help_text)
        self.assertIn("Exit codes:", help_text)
        self.assertIn("--mode", help_text)
        self.assertIn("--apply", help_text)

    def test_custom_target_dir_outside_home_installs_safely(self) -> None:
        outside = self.root / "outside_dir" / "task"
        code, out, err = self._run(
            [
                "--mode",
                "install-skill",
                "--apply",
                "--source",
                str(self.source),
                "--target-dir",
                str(outside),
            ]
        )
        self.assertEqual(code, rsr.EXIT_OK, err)
        self.assertIn("Installed", out)
        self.assertEqual((outside / "SKILL.md").read_bytes(), self.source.read_bytes())

    def test_tmp_target_dir_and_relative_target_dir_and_oserror_paths(self) -> None:
        from unittest import mock

        # Regression: /tmp/<subdir> on macOS (where /tmp -> private/tmp) must succeed.
        tmp_sample = Path("/tmp") / f"rsr-test-{os.getpid()}-dryrun"
        code, out, err = self._run(
            [
                "--mode",
                "install-skill",
                "--source",
                str(self.source),
                "--target-dir",
                str(tmp_sample),
            ]
        )
        self.assertEqual(code, rsr.EXIT_OK, err)
        self.assertIn("DRY-RUN", out)

        # Relative target-dir branch in _relative_walk_root
        rel_root, rel_parts = rsr._relative_walk_root(Path("rel/task"), self.home)
        self.assertEqual(rel_root, Path("."))
        self.assertEqual(rel_parts, ("rel", "task"))

        # OSError handling in _read_source, _check_target_ancestors, _read_destination, write
        with mock.patch.object(
            rsr.atomic_write, "read_bytes_nofollow", side_effect=PermissionError("no")
        ):
            code_src, _o, err_src = self._run(
                [
                    "--mode",
                    "install-skill",
                    "--source",
                    str(self.source),
                    "--target-dir",
                    str(self.target_dir),
                ]
            )
        self.assertEqual(code_src, rsr.EXIT_USAGE)
        self.assertIn("ERROR:", err_src)

        with mock.patch.object(Path, "lstat", side_effect=PermissionError("no")):
            anc_err = rsr._check_target_ancestors(self.target_dir, self.home)
            dest_bytes, dest_err = rsr._read_destination(self.target_dir / "SKILL.md")
        self.assertIsNotNone(anc_err)
        self.assertIsNone(dest_bytes)
        self.assertIsNotNone(dest_err)

        self.target_dir.mkdir(parents=True)
        dest_file = self.target_dir / "SKILL.md"
        dest_file.write_bytes(b"old")
        with mock.patch.object(
            rsr.atomic_write, "read_bytes_nofollow", side_effect=PermissionError("no")
        ):
            dest_bytes2, dest_err2 = rsr._read_destination(dest_file)
        self.assertIsNone(dest_bytes2)
        self.assertIsNotNone(dest_err2)

        with mock.patch.object(
            rsr.atomic_write, "replace_bytes", side_effect=PermissionError("ro")
        ):
            code_wr, _ow, err_wr = self._run(
                [
                    "--mode",
                    "install-skill",
                    "--apply",
                    "--source",
                    str(self.source),
                    "--target-dir",
                    str(self.target_dir),
                ]
            )
        self.assertEqual(code_wr, rsr.EXIT_USAGE)
        self.assertIn("could not install", err_wr)

    def test_c1_surrogate_reparse_and_size_cap_guards(self) -> None:
        # Unicode C1 control char and lone surrogate are rejected in path text.
        self.assertIsNotNone(rsr._check_path_text("--target-dir", Path("bad\x85path")))
        self.assertIsNotNone(
            rsr._check_path_text("--target-dir", Path("bad\ud800path"))
        )

        # Reparse point at source, destination, and target ancestor is refused.
        reparse = mock.MagicMock()
        reparse.st_mode = 0o100600
        reparse.st_file_attributes = 0x400
        with mock.patch.object(Path, "lstat", return_value=reparse):
            src_bytes, src_err = rsr._read_source(self.source)
            dst_bytes, dst_err = rsr._read_destination(self.source)
        self.assertIsNone(src_bytes)
        self.assertIsNotNone(src_err)
        self.assertIsNone(dst_bytes)
        self.assertIsNotNone(dst_err)

        reparse_dir = mock.MagicMock()
        reparse_dir.st_mode = 0o040700
        reparse_dir.st_file_attributes = 0x400
        with mock.patch.object(Path, "lstat", return_value=reparse_dir):
            anc_err = rsr._check_target_ancestors(self.target_dir, self.home)
        self.assertIsNotNone(anc_err)
        assert anc_err is not None
        self.assertIn("symlink", anc_err.lower())

        # Oversized source or destination is refused by byte cap.
        oversized = self.root / "big.md"
        oversized.write_bytes(b"a" * (1024 * 1024 + 1))
        big_src, big_src_err = rsr._read_source(oversized)
        big_dst, big_dst_err = rsr._read_destination(oversized)
        self.assertIsNone(big_src)
        self.assertIsNotNone(big_src_err)
        self.assertIsNone(big_dst)
        self.assertIsNotNone(big_dst_err)

        # CLI paths propagate destination refusal for both install-skill and check-skill.
        self.target_dir.mkdir(parents=True)
        (self.target_dir / rsr.SKILL_FILENAME).write_bytes(b"a" * (1024 * 1024 + 1))
        for mode in ("install-skill", "check-skill"):
            code, _out, err = self._run(
                [
                    "--mode",
                    mode,
                    "--source",
                    str(self.source),
                    "--target-dir",
                    str(self.target_dir),
                ]
            )
            self.assertEqual(code, rsr.EXIT_USAGE)
            self.assertIn("ERROR:", err)

    def test_relative_walk_root_resolves_var_alias_beside_tmp(self) -> None:
        base, parts = rsr._relative_walk_root(
            Path("/var/folders/example/skill"), self.home
        )
        self.assertEqual(base, Path("/var").resolve())
        self.assertEqual(parts, ("folders", "example", "skill"))


if __name__ == "__main__":
    unittest.main()
