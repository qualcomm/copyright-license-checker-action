# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause

"""
Tests for the helper functions in main.py.

Covers repository license resolution, command-line parsing, report rendering,
and the main entry point wiring.
"""

# main.py replaces itself with the namespaced implementation at import time.
# pylint: disable=no-member
import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch as mock_patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main  # noqa: E402  pylint: disable=wrong-import-position
from tests.scancode_mock import TempCwdMixin  # noqa: E402  pylint: disable=wrong-import-position


class LicenseFileTestCase(TempCwdMixin, unittest.TestCase):
    """Base case that runs each test inside a scratch working directory."""


class TestDetectLicenseFromFile(LicenseFileTestCase):
    """detect_license_from_file shells out to scancode and parses its report."""

    def install_scancode_mock(self, expression):
        """
        Patch subprocess.run to emit a scancode report for a single file.

        Args:
            expression: SPDX expression to report, or None for no detection.
        """

        def fake_run(cmd, **_kwargs):
            output_file = cmd[cmd.index("--json-pp") + 1]
            detections = [] if expression is None else [{"license_expression_spdx": expression}]
            report = {
                "files": [{"path": "LICENSE", "type": "file", "license_detections": detections}]
            }
            Path(output_file).write_text(__import__("json").dumps(report), encoding="utf-8")
            return MagicMock(returncode=0)

        patcher = mock_patch("main.subprocess.run", side_effect=fake_run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_file_returns_none(self):
        """A path that does not exist yields None without invoking scancode."""
        self.assertIsNone(main.detect_license_from_file("does/not/exist"))

    def test_detected_expression_is_returned(self):
        """The first detection's SPDX expression is returned."""
        Path("LICENSE").write_text("MIT license text", encoding="utf-8")
        self.install_scancode_mock("MIT")
        self.assertEqual(main.detect_license_from_file("LICENSE"), "MIT")

    def test_no_detection_returns_none(self):
        """A report with no detections yields None."""
        Path("LICENSE").write_text("unrecognizable", encoding="utf-8")
        self.install_scancode_mock(None)
        self.assertIsNone(main.detect_license_from_file("LICENSE"))

    def test_scancode_failure_returns_none(self):
        """A subprocess error is swallowed and reported as None."""
        Path("LICENSE").write_text("MIT license text", encoding="utf-8")
        patcher = mock_patch("main.subprocess.run", side_effect=OSError("scancode missing"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertIsNone(main.detect_license_from_file("LICENSE"))


class TestGetLicense(LicenseFileTestCase):
    """get_license resolves the repository's own license."""

    def test_bsd_detection_is_coerced_to_clear(self):
        """Any detected BSD variant is normalized to BSD-3-Clause-Clear."""
        Path("LICENSE").write_text("BSD text", encoding="utf-8")
        with mock_patch("main.detect_license_from_file", return_value="BSD-2-Clause"):
            self.assertEqual(main.get_license("org/repo"), "BSD-3-Clause-Clear")

    def test_non_bsd_detection_is_returned_as_is(self):
        """A non-BSD detection is returned unchanged."""
        Path("LICENSE").write_text("GPL text", encoding="utf-8")
        with mock_patch("main.detect_license_from_file", return_value="GPL-2.0-only"):
            self.assertEqual(main.get_license("org/repo"), "GPL-2.0-only")

    def test_config_fallback_by_suffix_match(self):
        """With no LICENSE file, a config project name suffix match wins."""
        self.assertEqual(main.get_license("someorg/meta-qcom-kernel"), "GPL-2.0")

    def test_config_fallback_by_exact_match(self):
        """An exact config project name also matches."""
        self.assertEqual(main.get_license("targoy-qti/qli_test_repo"), "GPL-2.0")

    def test_default_when_nothing_matches(self):
        """With no LICENSE file and no config entry, the default is returned."""
        self.assertEqual(main.get_license("unknown/repository"), "BSD-3-Clause-Clear")

    def test_alternate_license_filenames_are_found(self):
        """COPYING is among the recognized license filenames."""
        Path("COPYING").write_text("MIT text", encoding="utf-8")
        with mock_patch("main.detect_license_from_file", return_value="MIT") as detect:
            self.assertEqual(main.get_license("org/repo"), "MIT")
            self.assertTrue(detect.called)


class TestParseArgs(unittest.TestCase):
    """Tests for the command-line interface used by the action."""

    def test_positional_args_are_required(self):
        """The existing patch-file and repository arguments are preserved."""
        args = main.parse_args(["pr.patch", "org/repo"])
        self.assertEqual(args.patch_file, "pr.patch")
        self.assertEqual(args.repo_name, "org/repo")

    def test_mode_defaults_to_opensource(self):
        """With no --mode flag, mode defaults to opensource."""
        args = main.parse_args(["pr.patch", "org/repo"])
        self.assertEqual(args.mode, "opensource")

    def test_mode_accepts_proprietary(self):
        """--mode proprietary is accepted."""
        args = main.parse_args(["pr.patch", "org/repo", "--mode", "proprietary"])
        self.assertEqual(args.mode, "proprietary")

    def test_invalid_mode_exits(self):
        """An unrecognized --mode value fails through argparse."""
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                main.parse_args(["pr.patch", "org/repo", "--mode", "bogus"])
        self.assertEqual(caught.exception.code, 2)

    def test_proprietary_entities_defaults_to_empty_string(self):
        """With no flag, proprietary_entities defaults to an empty string."""
        args = main.parse_args(["pr.patch", "org/repo"])
        self.assertEqual(args.proprietary_entities, "")

    def test_proprietary_entities_is_captured(self):
        """--proprietary-entities is captured verbatim for later parsing."""
        args = main.parse_args(
            ["pr.patch", "org/repo", "--proprietary-entities", "Acme Robotics,Other Co"]
        )
        self.assertEqual(args.proprietary_entities, "Acme Robotics,Other Co")

    def test_malformed_proprietary_entities_exits_cleanly(self):
        """Malformed proprietary-entity CSV fails through argparse, not a traceback."""
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as caught:
                main.parse_args(
                    ["pr.patch", "org/repo", "--proprietary-entities", '"Acme Corp, Inc.']
                )
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("argument --proprietary-entities", stderr.getvalue())
        self.assertIn("must be valid CSV", stderr.getvalue())

    def test_missing_positional_exits(self):
        """Omitting a required positional argument fails through argparse."""
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                main.parse_args(["pr.patch"])
        self.assertEqual(caught.exception.code, 2)


class TestResolveInternalEntities(unittest.TestCase):
    """resolve_internal_entities builds the entity list passed to LicenseChecker."""

    def test_empty_string_returns_only_defaults(self):
        """An empty proprietary_entities value returns just the built-in defaults."""
        self.assertEqual(main.resolve_internal_entities(""), main.DEFAULT_INTERNAL_ENTITIES)

    def test_extra_entities_are_appended(self):
        """
        User-supplied entities are appended after the defaults. Entity names
        are parsed as CSV fields.
        """
        result = main.resolve_internal_entities("Acme Robotics,Other Co")
        self.assertEqual(result, main.DEFAULT_INTERNAL_ENTITIES + ["Acme Robotics", "Other Co"])

    def test_quoted_comma_in_entity_is_preserved(self):
        """A CSV-quoted entity name retains its embedded comma."""
        result = main.resolve_internal_entities('"Acme Corp, Inc.",Other Co')
        self.assertEqual(result, main.DEFAULT_INTERNAL_ENTITIES + ["Acme Corp, Inc.", "Other Co"])

    def test_malformed_csv_is_rejected(self):
        """An unterminated quoted entity is rejected rather than partially parsed."""
        with self.assertRaisesRegex(ValueError, "must be valid CSV"):
            main.resolve_internal_entities('"Acme Corp, Inc.')

    def test_whitespace_around_entries_is_stripped(self):
        """Surrounding whitespace on each comma-separated entry is stripped."""
        result = main.resolve_internal_entities("  Acme Robotics , Other Co  ")
        self.assertEqual(result, main.DEFAULT_INTERNAL_ENTITIES + ["Acme Robotics", "Other Co"])

    def test_blank_entries_are_dropped(self):
        """A trailing comma or blank entry does not produce an empty string entity."""
        result = main.resolve_internal_entities("Acme Robotics,,")
        self.assertEqual(result, main.DEFAULT_INTERNAL_ENTITIES + ["Acme Robotics"])

    def test_does_not_mutate_the_default_list(self):
        """The returned list is a new object; DEFAULT_INTERNAL_ENTITIES is untouched."""
        original = list(main.DEFAULT_INTERNAL_ENTITIES)
        main.resolve_internal_entities("Acme Robotics")
        self.assertEqual(main.DEFAULT_INTERNAL_ENTITIES, original)


class TestBeautifyOutput(unittest.TestCase):
    """
    beautify_output is a pure rendering concern: it prints the report and
    returns. Exit-code semantics live in main() (see TestMainEntryPoint).
    """

    def render(self, flagged: dict, warnings: dict) -> str:
        """
        Call beautify_output, capturing its stdout.

        Args:
            flagged: Blocking-issue dictionary.
            warnings: Warning-issue dictionary.

        Returns:
            The captured stdout.
        """
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            main.beautify_output(flagged, warnings, "BSD-3-Clause-Clear", "PREFIX")
        return buffer.getvalue()

    def test_no_issues_reports_success(self):
        """A clean run reports success."""
        output = self.render({}, {})
        self.assertIn("No license or copyright issues detected", output)

    def test_blocking_issues_are_rendered(self):
        """Blocking issues are rendered under the blocking-errors heading."""
        flagged = {
            "src/a.c": {
                "license_issues": ["Incompatible license added: GPL-2.0-only"],
                "copyright_issues": [],
            },
            "src/b.c": {
                "license_issues": ["Incompatible license added: GPL-3.0-only"],
                "copyright_issues": [],
            },
        }
        output = self.render(flagged, {})
        self.assertIn("B L O C K I N G   E R R O R S", output)
        self.assertIn("src/a.c", output)

    def test_warnings_only_reports_warnings(self):
        """Warnings are reported without the blocking-errors heading."""
        warnings = {
            "src/c.c": {
                "license_issues": ["Incompatible license added: LicenseRef-scancode-unknown"],
                "copyright_issues": [],
            }
        }
        output = self.render({}, warnings)
        self.assertIn("W A R N I N G S", output)
        self.assertNotIn("B L O C K I N G", output)

    def test_copyright_issues_are_rendered(self):
        """Copyright issues appear under their own heading."""
        flagged = {
            "src/d.c": {
                "license_issues": [],
                "copyright_issues": ["Copyright deletions detected: ['Copyright (c) 2019 X']"],
            }
        }
        output = self.render(flagged, {})
        self.assertIn("COPYRIGHT ISSUES", output)

    def test_compliance_doc_is_referenced(self):
        """Every report links to COMPLIANCE.md."""
        flagged = {"src/e.c": {"license_issues": ["x"], "copyright_issues": []}}
        output = self.render(flagged, {})
        self.assertIn("COMPLIANCE.md", output)


class TestMainEntryPoint(LicenseFileTestCase):
    """
    main() wires the pieces together: resolve the repo license, pick the allowed
    list, run both checkers and route issues into blocking vs. warning buckets.
    """

    def run_main(
        self,
        argv: list,
        license_issues: dict,
        copyright_issues: dict,
        license_warning_issues: dict = None,
    ):
        """
        Run main() with both checkers stubbed out.

        Args:
            argv: Replacement sys.argv.
            license_issues: Blocking half of LicenseChecker.run()'s return value.
            copyright_issues: Return value for CopyrightChecker.run().
            license_warning_issues: Warning half of LicenseChecker.run()'s return value.

        Returns:
            Tuple of (captured stdout, exit code).
        """
        buffer = io.StringIO()
        license_checker = MagicMock()
        license_checker.run.return_value = (license_issues, license_warning_issues or {})
        copyright_checker = MagicMock()
        copyright_checker.run.return_value = copyright_issues

        with (
            mock_patch.object(sys, "argv", argv),
            mock_patch("main.Patch"),
            mock_patch("main.LicenseChecker", return_value=license_checker),
            mock_patch("main.CopyrightChecker", return_value=copyright_checker),
        ):
            with contextlib.redirect_stdout(buffer):
                with self.assertRaises(SystemExit) as caught:
                    main.legacy_main()
        return buffer.getvalue(), caught.exception.code

    def test_legacy_main_attribute_raises_system_exit_with_status(self):
        """main.main() keeps the historical SystemExit contract for legacy launchers."""
        license_checker = MagicMock()
        license_checker.run.return_value = ({"src/a.c": ["blocking"]}, {})
        copyright_checker = MagicMock()
        copyright_checker.run.return_value = {}

        with (
            mock_patch.object(sys, "argv", ["main.py", "pr.patch", "org/repo"]),
            mock_patch("main.Patch"),
            mock_patch("main.LicenseChecker", return_value=license_checker),
            mock_patch("main.CopyrightChecker", return_value=copyright_checker),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(SystemExit) as caught:
                main.main()

        self.assertEqual(caught.exception.code, 1)

    def test_blocking_issues_emit_error_annotations(self):
        """Blocking issues create file-level GitHub Actions errors."""
        with mock_patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            output, _ = self.run_main(
                ["main.py", "pr.patch", "org/repo"],
                {"src/a.c": ["Incompatible license added: GPL-2.0-only"]},
                {"src/b.c": ["Copyright deletions detected"]},
            )
        self.assertIn("::error file=src/a.c::Incompatible license added: GPL-2.0-only", output)
        self.assertIn("::error file=src/b.c::Copyright deletions detected", output)

    def test_non_blocking_issues_emit_warning_annotations(self):
        """Non-blocking issues create file-level GitHub Actions warnings."""
        with mock_patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            output, _ = self.run_main(
                ["main.py", "pr.patch", "org/repo"],
                {},
                {},
                {"src/a.c": ["License detection needs review"]},
            )
        self.assertIn("::warning file=src/a.c::License detection needs review", output)

    def test_workflow_annotation_values_are_escaped(self):
        """Annotation paths and messages cannot inject workflow commands."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            main.emit_workflow_annotations(
                {"src/a,b:c%\n.c": {"license_issues": ["bad%\nissue"], "copyright_issues": []}},
                {},
            )
        self.assertEqual(
            output.getvalue(),
            "::error file=src/a%2Cb%3Ac%25%0A.c::bad%25%0Aissue\n",
        )

    def test_clean_run_exits_zero(self):
        """With no issues from either checker, main() exits 0."""
        _, code = self.run_main(["main.py", "pr.patch", "org/repo"], {}, {})
        self.assertEqual(code, 0)

    def test_blocking_license_issue_fails(self):
        """A real license issue produces a non-zero exit."""
        _, code = self.run_main(
            ["main.py", "pr.patch", "org/repo"],
            {"src/a.c": ["Incompatible license added: GPL-2.0-only"]},
            {},
        )
        self.assertEqual(code, 1)

    def test_license_warning_exits_zero(self):
        """A checker-supplied warning is rendered without failing the action."""
        output, code = self.run_main(
            ["main.py", "pr.patch", "org/repo"],
            {},
            {},
            {
                "src/a.c": [
                    "Incompatible license added: LicenseRef-scancode-unknown-license-reference"
                ]
            },
        )
        self.assertEqual(code, 0)
        self.assertIn("W A R N I N G S", output)

    def test_blocking_issue_is_not_reclassified_from_its_message(self):
        """main() honors checker severity instead of inspecting license prose."""
        _, code = self.run_main(
            ["main.py", "pr.patch", "org/repo"],
            {"src/a.c": ["License deleted: LicenseRef-scancode-unknown-license-reference"]},
            {},
        )
        self.assertEqual(code, 1)

    def test_copyright_issue_blocks(self):
        """A copyright deletion is always a blocking issue."""
        _, code = self.run_main(
            ["main.py", "pr.patch", "org/repo"],
            {},
            {"src/a.c": ["Copyright deletions detected: ['Copyright (c) 2019 X']"]},
        )
        self.assertEqual(code, 1)

    def test_license_and_copyright_issues_merge_per_file(self):
        """Issues of both kinds on one file are merged into a single entry."""
        output, code = self.run_main(
            ["main.py", "pr.patch", "org/repo"],
            {"src/a.c": ["Incompatible license added: GPL-2.0-only"]},
            {"src/a.c": ["Copyright deletions detected: ['Copyright (c) 2019 X']"]},
        )
        self.assertEqual(code, 1)
        self.assertIn("LICENSE ISSUES", output)
        self.assertIn("COPYRIGHT ISSUES", output)

    def test_many_flagged_files_still_exit_one(self):
        """
        The exit code is 1 for any number of flagged files, never the count.

        A POSIX exit status is 8 bits, so handing the OS a file count masked
        every exact multiple of 256 back to 0 -- a PR breaking 256 files
        reported a passing build. The wrap happens at the OS boundary, which an
        in-process test cannot observe (SystemExit still carries the full int),
        so this pins the contract that removes the hazard: the value handed to
        sys.exit is always 1, whatever the count. Checks 255/256/257 to cover
        the boundary either side of the first wrap, and 512 for the second.
        """
        for file_count in (255, 256, 257, 512):
            with self.subTest(file_count=file_count):
                license_issues = {
                    f"src/file_{idx}.c": ["Incompatible license added: GPL-2.0-only"]
                    for idx in range(file_count)
                }
                output, code = self.run_main(
                    ["main.py", "pr.patch", "org/repo"], license_issues, {}
                )
                self.assertEqual(code, 1)
                self.assertEqual(output.count("F I L E:"), file_count)

    def test_permissive_repo_gets_permissive_allowed_list(self):
        """A permissive repo license selects the permissive allowed list."""
        with (
            mock_patch("main.get_license", return_value="MIT"),
            mock_patch("main.Patch"),
            mock_patch("main.CopyrightChecker") as copyright_cls,
            mock_patch("main.LicenseChecker") as license_cls,
        ):
            license_cls.return_value.run.return_value = ({}, {})
            copyright_cls.return_value.run.return_value = {}
            with mock_patch.object(sys, "argv", ["main.py", "pr.patch", "org/repo"]):
                with contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        main.legacy_main()
            self.assertEqual(license_cls.call_args[0][1], main.PERMISSIVE_LICENSES)
            self.assertEqual(license_cls.call_args.kwargs["mode"], "opensource")
            self.assertEqual(
                license_cls.call_args.kwargs["proprietary_entities"],
                main.DEFAULT_INTERNAL_ENTITIES,
            )

    def test_copyleft_repo_gets_copyleft_allowed_list(self):
        """A copyleft repo license selects the copyleft allowed list."""
        with (
            mock_patch("main.get_license", return_value="GPL-2.0-only"),
            mock_patch("main.Patch"),
            mock_patch("main.CopyrightChecker") as copyright_cls,
            mock_patch("main.LicenseChecker") as license_cls,
        ):
            license_cls.return_value.run.return_value = ({}, {})
            copyright_cls.return_value.run.return_value = {}
            with mock_patch.object(sys, "argv", ["main.py", "pr.patch", "org/repo"]):
                with contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        main.legacy_main()
            self.assertEqual(license_cls.call_args[0][1], main.COPYLEFT_LICENSES)

    def test_compound_expression_is_parsed_into_components(self):
        """An unrecognized compound expression is split into its components."""
        with (
            mock_patch("main.get_license", return_value="GPL-2.0-only AND MIT"),
            mock_patch("main.Patch"),
            mock_patch("main.CopyrightChecker") as copyright_cls,
            mock_patch("main.LicenseChecker") as license_cls,
        ):
            license_cls.return_value.run.return_value = ({}, {})
            copyright_cls.return_value.run.return_value = {}
            with mock_patch.object(sys, "argv", ["main.py", "pr.patch", "org/repo"]):
                with contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        main.legacy_main()
            self.assertEqual(license_cls.call_args[0][1], ["GPL-2.0-only", "MIT"])

    def test_proprietary_mode_uses_permissive_baseline_without_license_lookup(self):
        """Proprietary mode skips repo LICENSE lookup and uses the canonical permissive list."""
        with (
            mock_patch("main.get_license") as get_license,
            mock_patch("main.Patch"),
            mock_patch("main.CopyrightChecker") as copyright_cls,
            mock_patch("main.LicenseChecker") as license_cls,
        ):
            license_cls.return_value.run.return_value = ({}, {})
            copyright_cls.return_value.run.return_value = {}
            argv = [
                "main.py",
                "pr.patch",
                "org/repo",
                "--mode",
                "proprietary",
                "--proprietary-entities",
                "Acme Robotics",
            ]
            with mock_patch.object(sys, "argv", argv):
                with contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        main.legacy_main()
            get_license.assert_not_called()
            self.assertEqual(license_cls.call_args[0][1], main.PERMISSIVE_LICENSES)
            self.assertEqual(license_cls.call_args.kwargs["mode"], "proprietary")
            self.assertEqual(
                license_cls.call_args.kwargs["proprietary_entities"],
                main.DEFAULT_INTERNAL_ENTITIES + ["Acme Robotics"],
            )


if __name__ == "__main__":
    unittest.main()
