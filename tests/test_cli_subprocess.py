# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause

"""Characterize the command-line interfaces in separate processes.

These tests invoke the installed console command and the legacy ``main.py``
wrapper rather than importing either implementation directly.
"""

import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

NEW_SOURCE_FILE_PATCH = """\
diff --git a/src/example.py b/src/example.py
new file mode 100644
index 0000000..1111111
--- /dev/null
+++ b/src/example.py
@@ -0,0 +1 @@
+print(\"example\")
"""


class _CliSubprocessFixture(unittest.TestCase):
    """Share the original temporary caller and fake scanner between CLI suites."""

    def setUp(self) -> None:
        """Create an isolated caller directory and a fake ScanCode executable."""
        # The directory must persist for the entire unittest case, including
        # subprocess execution, so addCleanup is the appropriate lifetime.
        # pylint: disable=consider-using-with
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.workspace = Path(self.temporary_directory.name)
        self.source_root = Path(__file__).resolve().parent.parent
        self.scancode_bin = self.workspace / "bin"
        self.scancode_bin.mkdir()
        self._write_scancode_stub()

    def _write_scancode_stub(self) -> None:
        """Write a deterministic ScanCode replacement and platform launcher."""
        stub = self.scancode_bin / "scancode.py"
        stub.write_text(
            textwrap.dedent("""\
                import json
                import os
                import sys
                from pathlib import Path

                exit_code = int(os.environ.get("SCANCODE_EXIT_CODE", "0"))
                if exit_code:
                    sys.exit(exit_code)

                output_file = Path(sys.argv[sys.argv.index("--json-pp") + 1])
                raw_report = os.environ.get("SCANCODE_RAW_REPORT")
                if raw_report is not None:
                    output_file.write_text(raw_report, encoding="utf-8")
                    sys.exit(0)
                bad_report = os.environ.get("SCANCODE_BAD_REPORT")
                if bad_report == "binary":
                    output_file.write_bytes(b"\\xff\\xfe")
                    sys.exit(0)
                if bad_report == "missing_type":
                    output_file.write_text(json.dumps({"files": [{"path": "x"}]}), encoding="utf-8")
                    sys.exit(0)
                target = Path(sys.argv[-1])
                detections = json.loads(os.environ.get("SCANCODE_DETECTIONS", "{}"))
                files = target.rglob("*") if target.is_dir() else [target]
                report_files = []
                for file_path in files:
                    if not file_path.is_file():
                        continue
                    expression = detections.get(file_path.name)
                    entry = {"path": file_path.name, "type": "file", "license_detections": []}
                    if expression is not None:
                        entry["license_detections"] = [{"license_expression_spdx": expression}]
                    report_files.append(entry)
                output_file.write_text(json.dumps({"files": report_files}), encoding="utf-8")
                """),
            encoding="utf-8",
        )
        if os.name == "nt":
            launcher = self.scancode_bin / "scancode.cmd"
            launcher.write_text(
                '@echo off\n"%SCANCODE_STUB_PYTHON%" "%~dp0scancode.py" %*\n', encoding="ascii"
            )
            return

        launcher = self.scancode_bin / "scancode"
        launcher.write_text(
            f'#!/bin/sh\nexec "$SCANCODE_STUB_PYTHON" {shlex.quote(str(stub))} "$@"\n',
            encoding="ascii",
        )
        launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)

    def _run_main(
        self,
        *arguments: str,
        cwd: Path,
        detections: dict[str, str | None] | None = None,
        extra_environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run the legacy entry point with a controlled environment."""
        environment = os.environ.copy()
        environment["PATH"] = f"{self.scancode_bin}{os.pathsep}{environment.get('PATH', '')}"
        environment["SCANCODE_DETECTIONS"] = json.dumps(detections or {})
        environment["SCANCODE_STUB_PYTHON"] = sys.executable
        if extra_environment:
            environment.update(extra_environment)
        return subprocess.run(
            [sys.executable, str(self.source_root / "main.py"), *arguments],
            cwd=cwd,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def _run_installed_command(
        self,
        *arguments: str,
        cwd: Path,
        detections: dict[str, str | None] | None = None,
        extra_environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run the installed console command with a controlled environment."""
        environment = os.environ.copy()
        environment["PATH"] = f"{self.scancode_bin}{os.pathsep}{environment.get('PATH', '')}"
        environment["SCANCODE_DETECTIONS"] = json.dumps(detections or {})
        environment["SCANCODE_STUB_PYTHON"] = sys.executable
        if extra_environment:
            environment.update(extra_environment)
        environment.pop("PYTHONPATH", None)
        return subprocess.run(
            ["copyright-license-checker", *arguments],
            cwd=cwd,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def _write_patch(self, directory: Path, filename: str = "change.patch") -> Path:
        """Write the standard new-source-file patch and return its path."""
        patch_file = directory / filename
        patch_file.parent.mkdir(parents=True, exist_ok=True)
        patch_file.write_text(NEW_SOURCE_FILE_PATCH, encoding="utf-8")
        return patch_file


class TestMalformedScanCodeReports(_CliSubprocessFixture):
    """Validate exact scanner reports through the original real CLI entry points."""

    def _run_report(
        self, report: dict, *, license_file: bool, legacy: bool = False
    ) -> subprocess.CompletedProcess[str]:
        """Feed an exact scanner report through either real CLI entry point."""
        caller = self.workspace / "report-caller"
        caller.mkdir()
        self._write_patch(caller)
        if license_file:
            (caller / "LICENSE").write_text("license text\n", encoding="utf-8")
            (caller / ".licenseignore").write_text("src/example.py\n", encoding="utf-8")
        environment = {"SCANCODE_RAW_REPORT": json.dumps(report)}
        if legacy:
            return self._run_main(
                "change.patch", "org/repo", cwd=caller, extra_environment=environment
            )
        return self._run_installed_command(
            "change.patch", cwd=caller, extra_environment=environment
        )

    def _assert_malformed_report(self, report: dict, *, license_file: bool) -> None:
        """Malformed successful scanner output is an operational failure."""
        result = self._run_report(report, license_file=license_file)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("ScanCode", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_license_discovery_rejects_report_without_files(self) -> None:
        """A missing required file list must not select fallback licensing."""
        self._assert_malformed_report({}, license_file=True)

    def test_patch_scan_rejects_report_without_files(self) -> None:
        """A missing required file list must not become an empty patch scan."""
        self._assert_malformed_report({}, license_file=False)

    def test_license_discovery_rejects_non_list_files(self) -> None:
        """An empty object is not a valid ScanCode file list."""
        self._assert_malformed_report({"files": {}}, license_file=True)

    def test_patch_scan_rejects_non_list_files(self) -> None:
        """An empty object must not silently skip scanned patch files."""
        self._assert_malformed_report({"files": {}}, license_file=False)

    def test_license_discovery_rejects_detection_without_expression(self) -> None:
        """An incomplete detection is different from a valid empty detection list."""
        self._assert_malformed_report(
            {"files": [{"type": "file", "path": "LICENSE", "license_detections": [{}]}]},
            license_file=True,
        )

    def test_patch_scan_preserves_missing_expression_execution_error(self) -> None:
        """The existing missing-expression batch error keeps its operational status."""
        self._assert_malformed_report(
            {"files": [{"type": "file", "path": "0_added.txt", "license_detections": [{}]}]},
            license_file=False,
        )

    def test_license_discovery_rejects_non_string_expression(self) -> None:
        """A numeric expression must not reach string-based license fallback logic."""
        self._assert_malformed_report(
            {
                "files": [
                    {
                        "type": "file",
                        "path": "LICENSE",
                        "license_detections": [{"license_expression_spdx": 42}],
                    }
                ]
            },
            license_file=True,
        )

    def test_patch_scan_rejects_non_string_expression(self) -> None:
        """A numeric expression must not escape batch parsing into license policy."""
        self._assert_malformed_report(
            {
                "files": [
                    {
                        "type": "file",
                        "path": "0_added.txt",
                        "license_detections": [{"license_expression_spdx": 42}],
                    }
                ]
            },
            license_file=False,
        )

    def test_license_discovery_rejects_non_string_file_type(self) -> None:
        """An invalid file type must not masquerade as a no-detection result."""
        self._assert_malformed_report(
            {"files": [{"type": None, "path": "LICENSE", "license_detections": []}]},
            license_file=True,
        )

    def test_patch_scan_rejects_non_string_file_type(self) -> None:
        """Invalid report entry types are execution failures, not empty scans."""
        self._assert_malformed_report(
            {"files": [{"type": None, "path": "0_added.txt", "license_detections": []}]},
            license_file=False,
        )

    def test_license_discovery_rejects_non_list_detections(self) -> None:
        """An empty object is different from a valid empty detection list."""
        self._assert_malformed_report(
            {"files": [{"type": "file", "path": "LICENSE", "license_detections": {}}]},
            license_file=True,
        )

    def test_patch_scan_rejects_non_list_detections(self) -> None:
        """Invalid detection lists must not erase the patch scanner's result."""
        self._assert_malformed_report(
            {"files": [{"type": "file", "path": "0_added.txt", "license_detections": {}}]},
            license_file=False,
        )

    def test_license_discovery_valid_empty_files_preserves_fallback(self) -> None:
        """A structurally valid empty report still permits established fallback."""
        result = self._run_report({"files": []}, license_file=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Using default license", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_patch_scan_valid_empty_files_preserves_missing_license_finding(self) -> None:
        """A valid no-detection report keeps the normal new-file finding."""
        result = self._run_report({"files": []}, license_file=False)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("checker execution failed", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_legacy_license_discovery_missing_files_preserves_fallback(self) -> None:
        """The legacy command retains its lenient fallback for malformed output."""
        result = self._run_report({}, license_file=True, legacy=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Using default license", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_legacy_license_discovery_missing_expression_preserves_fallback(self) -> None:
        """The legacy command keeps fallback after an incomplete LICENSE detection."""
        result = self._run_report(
            {"files": [{"type": "file", "path": "LICENSE", "license_detections": [{}]}]},
            license_file=True,
            legacy=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Using default license", result.stdout)
        self.assertNotIn("Traceback", result.stderr)


class TestLegacyCliSubprocess(_CliSubprocessFixture):
    """Pin the observable behavior of the root ``main.py`` command."""

    def test_help_is_available_without_scancode(self) -> None:
        """The legacy script exposes argparse help without scanning anything."""
        caller = self.workspace / "caller"
        caller.mkdir()

        result = self._run_main("--help", cwd=caller)

        self.assertEqual(result.returncode, 0)
        self.assertIn("usage:", result.stdout)
        self.assertIn("patch_file", result.stdout)
        self.assertIn("repo_name", result.stdout)

    def test_installed_command_reports_the_package_version(self) -> None:
        """The installed command reports the version used by package metadata."""
        caller = self.workspace / "caller"
        caller.mkdir()

        result = self._run_installed_command("--version", cwd=caller)

        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "copyright-license-checker 2.0.1\n")

    def test_invalid_arguments_exit_with_argparse_status(self) -> None:
        """Missing positionals and an invalid mode retain argparse's exit code."""
        caller = self.workspace / "caller"
        caller.mkdir()

        missing = self._run_main("change.patch", cwd=caller)
        invalid_mode = self._run_main("change.patch", "org/repo", "--mode", "unknown", cwd=caller)

        self.assertEqual(missing.returncode, 2)
        self.assertIn("the following arguments are required: repo_name", missing.stderr)
        self.assertEqual(invalid_mode.returncode, 2)
        self.assertIn("invalid choice", invalid_mode.stderr)

    def test_relative_patch_uses_callers_directory_and_ignore_uses_current_directory(self) -> None:
        """Patch lookup and repository configuration are intentionally independent."""
        caller = self.workspace / "caller"
        repository = self.workspace / "repository"
        caller.mkdir()
        repository.mkdir()
        self._write_patch(caller, "patches/change.patch")
        (repository / ".licenseignore").write_text("src/example.py\n", encoding="utf-8")

        result = self._run_main("../caller/patches/change.patch", "org/repo", cwd=repository)

        self.assertEqual(result.returncode, 0)
        self.assertIn("No license or copyright issues detected", result.stdout)

    def test_installed_command_uses_repo_root_without_changing_patch_resolution(self) -> None:
        """The installed command resolves the patch from the caller and config from its root."""
        caller = self.workspace / "caller"
        repository = self.workspace / "repository"
        caller.mkdir()
        repository.mkdir()
        self._write_patch(caller, "patches/change.patch")
        (repository / ".licenseignore").write_text("src/example.py\n", encoding="utf-8")

        result = self._run_installed_command(
            "patches/change.patch", "--repo-root", str(repository), cwd=caller
        )

        self.assertEqual(result.returncode, 0)
        self.assertIn("No license or copyright issues detected", result.stdout)

    def test_installed_command_derives_default_repo_name_from_relative_repo_root(self) -> None:
        """A relative --repo-root of '.' still yields the directory name for config lookup."""
        repository = self.workspace / "meta-qcom-kernel"
        repository.mkdir()
        self._write_patch(repository)

        result = self._run_installed_command("change.patch", "--repo-root", ".", cwd=repository)

        self.assertIn("Using license from config: GPL-2.0", result.stdout)

    def test_installed_command_maps_invalid_paths_and_scancode_failure_to_contract_codes(
        self,
    ) -> None:
        """The new CLI reserves codes 2 and 3 for usage and operational errors."""
        caller = self.workspace / "caller"
        caller.mkdir()
        self._write_patch(caller)

        missing = self._run_installed_command("missing.patch", cwd=caller)
        failed_scancode = self._run_installed_command(
            "change.patch",
            cwd=caller,
            extra_environment={"SCANCODE_EXIT_CODE": "9"},
        )

        self.assertEqual(missing.returncode, 2)
        self.assertIn("patch file is not readable", missing.stderr)
        self.assertEqual(failed_scancode.returncode, 3)
        self.assertIn("checker execution failed", failed_scancode.stderr)

    def test_installed_command_rejects_unexpandable_paths(self) -> None:
        """An unknown home directory is an input error for either path argument."""
        self._write_patch(self.workspace)
        unknown_home = "~__copyright_license_checker_no_such_user__"
        # Windows only guesses another user's home if USERPROFILE matches USERNAME.
        environment = {"USERPROFILE": str(self.workspace / "test-home"), "USERNAME": "test-user"}
        for argument, args in (
            ("patch_file", (f"{unknown_home}/change.patch",)),
            ("--repo-root", ("change.patch", "--repo-root", unknown_home)),
        ):
            with self.subTest(argument=argument):
                result = self._run_installed_command(
                    *args, cwd=self.workspace, extra_environment=environment
                )

                self.assertEqual(result.returncode, 2)
                self.assertIn(f"cannot resolve {argument}", result.stderr)
                self.assertIn(unknown_home, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_installed_command_maps_unreadable_input_files_to_invalid_input_code(self) -> None:
        """Non-UTF-8 patches and unreadable ignore files are input errors, not crashes."""
        caller = self.workspace / "caller"
        caller.mkdir()
        (caller / "binary.patch").write_bytes(b"\xff\xfe\x00")
        self._write_patch(caller)
        (caller / ".licenseignore").mkdir()

        binary_patch = self._run_installed_command("binary.patch", cwd=caller)
        ignore_directory = self._run_installed_command("change.patch", cwd=caller)

        self.assertEqual(binary_patch.returncode, 2)
        self.assertIn("input file is not readable", binary_patch.stderr)
        self.assertEqual(ignore_directory.returncode, 2)
        self.assertIn(".licenseignore", ignore_directory.stderr)

    def test_installed_command_exits_3_for_malformed_scancode_report(self) -> None:
        """Undecodable or structurally invalid ScanCode output is an execution failure."""
        caller = self.workspace / "caller"
        caller.mkdir()
        self._write_patch(caller)

        for bad_report in ("binary", "missing_type"):
            with self.subTest(bad_report=bad_report):
                result = self._run_installed_command(
                    "change.patch",
                    cwd=caller,
                    extra_environment={"SCANCODE_BAD_REPORT": bad_report},
                )

                self.assertEqual(result.returncode, 3)
                self.assertIn("ScanCode", result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_no_strict_matches_legacy_for_license_discovery_scancode_failure(self) -> None:
        """Non-strict mode falls back for LICENSE scan failures, unlike the default."""
        caller = self.workspace / "caller"
        caller.mkdir()
        self._write_patch(caller)
        (caller / ".licenseignore").write_text("src/example.py\n", encoding="utf-8")
        (caller / "LICENSE").write_text("license text\n", encoding="utf-8")

        strict = self._run_installed_command(
            "change.patch", cwd=caller, extra_environment={"SCANCODE_EXIT_CODE": "9"}
        )
        non_strict = self._run_installed_command(
            "change.patch",
            "--no-strict",
            cwd=caller,
            extra_environment={"SCANCODE_EXIT_CODE": "9"},
        )
        legacy = self._run_main(
            "change.patch", "org/repo", cwd=caller, extra_environment={"SCANCODE_EXIT_CODE": "9"}
        )

        self.assertEqual(strict.returncode, 3)
        self.assertIn("ScanCode could not inspect", strict.stderr)
        self.assertEqual(non_strict.returncode, legacy.returncode)
        self.assertEqual(non_strict.returncode, 0)
        self.assertIn("Failed to detect license", non_strict.stdout)
        self.assertEqual(legacy.returncode, 0)
        self.assertIn("Failed to detect license", legacy.stdout)

    def test_no_strict_matches_legacy_for_malformed_license_report(self) -> None:
        """Non-strict mode falls back when LICENSE ScanCode output is malformed."""
        caller = self.workspace / "caller"
        caller.mkdir()
        self._write_patch(caller)
        (caller / ".licenseignore").write_text("src/example.py\n", encoding="utf-8")
        (caller / "LICENSE").write_text("license text\n", encoding="utf-8")

        for bad_report in ("binary", "missing_type"):
            with self.subTest(bad_report=bad_report):
                environment = {"SCANCODE_BAD_REPORT": bad_report}
                strict = self._run_installed_command(
                    "change.patch", cwd=caller, extra_environment=environment
                )
                non_strict = self._run_installed_command(
                    "change.patch",
                    "--no-strict",
                    cwd=caller,
                    extra_environment=environment,
                )
                legacy = self._run_main(
                    "change.patch", "org/repo", cwd=caller, extra_environment=environment
                )

                self.assertEqual(strict.returncode, 3)
                self.assertIn("ScanCode could not inspect", strict.stderr)
                self.assertNotIn("Traceback", strict.stderr)
                self.assertEqual(non_strict.returncode, legacy.returncode)
                self.assertEqual(non_strict.returncode, 0)
                self.assertIn("Failed to detect license", non_strict.stdout)
                self.assertEqual(legacy.returncode, 0)
                self.assertIn("Failed to detect license", legacy.stdout)

    def test_blocking_finding_preserves_report_and_exit_code(self) -> None:
        """An incompatible license renders the established blocking report."""
        caller = self.workspace / "caller"
        caller.mkdir()
        self._write_patch(caller)

        result = self._run_main(
            "change.patch",
            "org/repo",
            cwd=caller,
            detections={"0_added.txt": "GPL-2.0-only"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn("Flagged Files Report", result.stdout)
        self.assertIn("Incompatible license added: GPL-2.0-only", result.stdout)

    def test_github_actions_environment_emits_escaped_annotation(self) -> None:
        """Action-style invocation adds an annotation without changing the report."""
        caller = self.workspace / "caller"
        caller.mkdir()
        self._write_patch(caller)

        result = self._run_main(
            "change.patch",
            "org/repo",
            cwd=caller,
            detections={"0_added.txt": "GPL-2.0-only"},
            extra_environment={"GITHUB_ACTIONS": "true"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn("Flagged Files Report", result.stdout)
        self.assertIn(
            "::error file=src/example.py::Incompatible license added: GPL-2.0-only", result.stdout
        )

    def test_action_style_command_invocation_preserves_report_and_annotation(self) -> None:
        """The packaged command's Action arguments retain report and annotation behavior."""
        repository = self.workspace / "repository"
        repository.mkdir()
        self._write_patch(repository)
        arguments = (
            "change.patch",
            "org/repo",
            "--repo-root",
            str(repository),
            "--mode",
            "opensource",
            "--proprietary-entities",
            "",
        )

        direct_result = self._run_installed_command(
            *arguments,
            cwd=repository,
            detections={"0_added.txt": "GPL-2.0-only"},
            extra_environment={"GITHUB_ACTIONS": "false"},
        )
        action_result = self._run_installed_command(
            *arguments,
            cwd=repository,
            detections={"0_added.txt": "GPL-2.0-only"},
            extra_environment={"GITHUB_ACTIONS": "true"},
        )

        annotation = "::error file=src/example.py::Incompatible license added: GPL-2.0-only\n"
        self.assertEqual(direct_result.returncode, 1)
        self.assertNotIn(annotation, direct_result.stdout)
        self.assertEqual(action_result.returncode, direct_result.returncode)
        self.assertEqual(action_result.stdout.removesuffix(annotation), direct_result.stdout)
        self.assertTrue(action_result.stdout.endswith(annotation))

    def test_missing_and_unreadable_patch_paths_propagate_legacy_failures(self) -> None:
        """Missing files and directories expose the current operational behavior."""
        caller = self.workspace / "caller"
        caller.mkdir()
        directory_patch = caller / "not-a-file.patch"
        directory_patch.mkdir()

        missing = self._run_main("missing.patch", "org/repo", cwd=caller)
        unreadable = self._run_main("not-a-file.patch", "org/repo", cwd=caller)

        self.assertEqual(missing.returncode, 1)
        self.assertIn("FileNotFoundError", missing.stderr)
        self.assertEqual(unreadable.returncode, 1)
        self.assertIn("IsADirectoryError", unreadable.stderr)

    def test_scancode_failure_propagates_legacy_operational_failure(self) -> None:
        """A failed ScanCode subprocess remains a nonzero legacy failure."""
        caller = self.workspace / "caller"
        caller.mkdir()
        self._write_patch(caller)

        result = self._run_main(
            "change.patch",
            "org/repo",
            cwd=caller,
            extra_environment={"SCANCODE_EXIT_CODE": "9"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn("CalledProcessError", result.stderr)

    def test_missing_scancode_propagates_legacy_operational_failure(self) -> None:
        """A missing ScanCode executable remains a nonzero legacy failure."""
        caller = self.workspace / "caller"
        caller.mkdir()
        self._write_patch(caller)

        result = self._run_main(
            "change.patch",
            "org/repo",
            cwd=caller,
            extra_environment={"PATH": ""},
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn("FileNotFoundError", result.stderr)


if __name__ == "__main__":
    unittest.main()
