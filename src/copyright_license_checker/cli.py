# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause

import argparse
import csv
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__, config
from .copyright_checker import CopyrightChecker, DEFAULT_INTERNAL_ENTITIES
from .exceptions import CheckerExecutionError, InvalidConfigurationError
from .license_scancode import LicenseChecker
from .licenses import (
    COPYLEFT_LICENSES,
    PERMISSIVE_LICENSES,
    is_copyleft,
    split_license_components,
)
from .patch import Patch

LOG_PREFIX = "< file license/copyright check >"


def detect_license_from_file(license_file_path: Path | str, strict: bool = False) -> str:
    """
    Detect the license from a LICENSE file using scancode.

    Args:
        license_file_path (str): Path to the LICENSE file.
        strict (bool): Raise instead of warning when ScanCode cannot run or
            produces unreadable output. Legacy callers keep the lenient default.

    Returns:
        str: The detected SPDX license identifier, or None if detection fails.

    Raises:
        CheckerExecutionError: If strict and ScanCode fails operationally.
    """
    license_file_path = Path(license_file_path)
    if not license_file_path.exists():
        return None

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            output_file = Path(tmpdir) / "scancode_results.json"

            # Run scancode on the LICENSE file
            subprocess.run(
                [
                    "scancode",
                    "--license",
                    "--strip-root",
                    "--quiet",
                    "--json-pp",
                    str(output_file),
                    license_file_path,
                ],
                check=True,
                capture_output=True,
            )

            # Parse the results
            data = json.loads(output_file.read_text(encoding="utf-8"))

            # Extract the license from the first file result
            for file_result in data.get("files", []):
                if file_result["type"] == "file":
                    license_detections = file_result.get("license_detections", [])
                    if license_detections:
                        # Return the SPDX license expression
                        return license_detections[0].get("license_expression_spdx", None)

            return None
    except (
        OSError,
        subprocess.SubprocessError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ) as exc:
        if strict:
            raise CheckerExecutionError(
                f"ScanCode could not inspect {license_file_path}: {exc}"
            ) from exc
        print(f"Warning: Failed to detect license from {license_file_path}: {exc}")
        return None
    # TODO: pylint wants specific exception types here (broad-exception-caught).
    # subprocess failures, JSON parse errors, and missing keys are all handled
    # identically (log + return None), so a broad catch is deliberate; revisit
    # if scancode's failure modes are enumerated more precisely later.
    except Exception as e:  # pylint: disable=broad-exception-caught
        print(f"Warning: Failed to detect license from {license_file_path}: {e}")
        return None


def get_license(repo_name: str, repo_root: Path | None = None, strict: bool = False) -> str:
    """
    Detect the license from the project's LICENSE file.
    Falls back to config file lookup if LICENSE file is not found or detection fails.
    If neither works, returns the default license (BSD-3-Clause-Clear).

    Args:
        repo_name (str): The name of the repository.
        repo_root (Path | None): Root containing the license file. Defaults to
            the current directory for legacy callers.
        strict (bool): Propagate ScanCode operational failures as
            CheckerExecutionError instead of falling back to config.

    Returns:
        str: The license of the repository.
    """
    # Try to find and read LICENSE file in current directory
    # Include both lowercase and uppercase variations for case-insensitive matching
    license_file_candidates = [
        "LICENSE",
        "LICENSE.txt",
        "LICENSE.TXT",
        "LICENSE.md",
        "LICENSE.MD",
        "COPYING",
        "COPYING.txt",
        "COPYING.TXT",
        "License",
        "License.txt",
        "License.md",
    ]

    root = repo_root if repo_root is not None else Path.cwd()
    detected_license = None
    for license_file in license_file_candidates:
        license_path = root / license_file
        if license_path.exists():
            print(f"{LOG_PREFIX} Found license file: {license_file}")
            detected_license = detect_license_from_file(license_path, strict=strict)
            if detected_license:
                print(f"{LOG_PREFIX} Detected license: {detected_license}")
                # If detected license contains "bsd" (case-insensitive), treat as default license
                if "bsd" in detected_license.lower():
                    print(f"{LOG_PREFIX} License contains 'bsd', using default: BSD-3-Clause-Clear")
                    return "BSD-3-Clause-Clear"
                return detected_license
            break

    # Fallback to config file lookup
    print(f"{LOG_PREFIX} License file not found or detection failed, checking config...")
    for project in config.data["projects"]:
        if (
            repo_name.endswith(f"/{project['PROJECT_NAME']}")
            or repo_name == project["PROJECT_NAME"]
        ):
            print(f"{LOG_PREFIX} Using license from config: {project['MARKINGS']}")
            return project["MARKINGS"]

    # Return the default license if nothing else works
    print(f"{LOG_PREFIX} Using default license: BSD-3-Clause-Clear")
    return "BSD-3-Clause-Clear"


def _render_issue_section(output: list, log_prefix: str, files: dict, labels: dict) -> None:
    """
    Append one report section (blocking errors or warnings) to output.

    Args:
        output (list): The report's lines so far; appended to in place.
        log_prefix (str): The prefix to use for logging.
        files (dict): path -> {"license_issues": [...], "copyright_issues": [...]}.
        labels (dict): "title" (section header line), "license" and
            "copyright" (the per-file "├─ ..." lines introducing each issue
            type).
    """
    if not files:
        return
    output.append(f"{log_prefix} │")
    output.append(f"{log_prefix} │ ═══════════════════════════════════════════")
    output.append(f"{log_prefix} │ {labels['title']}")
    output.append(f"{log_prefix} │ ═══════════════════════════════════════════")
    for file, issues in files.items():
        output.append(f"{log_prefix} │")
        output.append(f"{log_prefix} │ ┌─ 📄 F I L E: {file}")
        if issues["license_issues"]:
            output.append(f"{log_prefix} │ │")
            output.append(f"{log_prefix} │ ├─ {labels['license']}")
            for issue in issues["license_issues"]:
                output.append(f"{log_prefix} │ │  • {issue}")
        if issues["copyright_issues"]:
            output.append(f"{log_prefix} │ │")
            output.append(f"{log_prefix} │ ├─ {labels['copyright']}")
            for issue in issues["copyright_issues"]:
                output.append(f"{log_prefix} │ │  • {issue}")
        output.append(f"{log_prefix} │ └─────────────────────────────────────────")


def beautify_output(
    flagged_files: dict, warning_files: dict, _license: str, log_prefix: str
) -> None:
    """
    Print the flagged files report in a beautified format.

    Purely a rendering concern: it prints the report and returns. The
    process exit code is decided by the caller, based on whether
    flagged_files is non-empty (see main()).

    Args:
        flagged_files (dict): A dictionary of flagged files with blocking issues.
        warning_files (dict): A dictionary of files with warning issues (non-blocking).
        _license (str) : The default/top level license of the repo (currently unused
            by the report body, kept for a stable call signature).
        log_prefix (str): The prefix to use for logging.
    """
    # Only show the report header if there are issues to report
    if not flagged_files and not warning_files:
        print(f"{log_prefix} ✅ No license or copyright issues detected")
        return

    output = []
    output.append(f"{log_prefix} ┌───────────────────────────────────────────┐")
    output.append(f"{log_prefix} │           **Flagged Files Report**         │")
    output.append(f"{log_prefix} ├───────────────────────────────────────────┤")

    # Add COMPLIANCE.md reference
    output.append(f"{log_prefix} │")
    output.append(f"{log_prefix} │ 📖 For more information, see: COMPLIANCE.md")
    output.append(
        f"{log_prefix} │    https://github.com/qualcomm/copyright-license-checker-action/blob/main/COMPLIANCE.md"  # noqa: E501
    )
    output.append(f"{log_prefix} ├───────────────────────────────────────────┤")

    _render_issue_section(
        output,
        log_prefix,
        flagged_files,
        {
            "title": "🚨  B L O C K I N G   E R R O R S",
            "license": "🚨 LICENSE ISSUES:",
            "copyright": "🚨 COPYRIGHT ISSUES:",
        },
    )
    _render_issue_section(
        output,
        log_prefix,
        warning_files,
        {
            "title": "⚠️   W A R N I N G S  (Non-blocking)",
            "license": "⚠️  LICENSE WARNINGS:",
            "copyright": "⚠️  COPYRIGHT WARNINGS:",
        },
    )

    output.append(f"{log_prefix} └───────────────────────────────────────────┘")

    # Print the entire output block
    print("\n".join(output))


def _escape_workflow_command(value: str, is_property: bool = False) -> str:
    """Escape a value for a GitHub Actions workflow command."""
    escaped = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if is_property:
        escaped = escaped.replace(":", "%3A").replace(",", "%2C")
    return escaped


def emit_workflow_annotations(flagged_files: dict, warning_files: dict) -> None:
    """
    Emit GitHub Actions annotations for every reported issue.

    Args:
        flagged_files: Files with blocking license or copyright issues.
        warning_files: Files with non-blocking license issues.
    """
    for level, files in (("error", flagged_files), ("warning", warning_files)):
        for file_path, issues in files.items():
            escaped_path = _escape_workflow_command(file_path, is_property=True)
            for issue_type in ("license_issues", "copyright_issues"):
                for issue in issues[issue_type]:
                    escaped_issue = _escape_workflow_command(issue)
                    print(f"::{level} file={escaped_path}::{escaped_issue}")


def _parse_proprietary_entities_csv(proprietary_entities: str) -> list:
    """Return non-blank proprietary-entity fields parsed from a CSV value."""
    try:
        entries = next(csv.reader([proprietary_entities], skipinitialspace=True, strict=True))
    except csv.Error as exc:
        raise ValueError("proprietary_entities must be valid CSV") from exc
    return [entity.strip() for entity in entries if entity.strip()]


def _validate_proprietary_entities(proprietary_entities: str) -> str:
    """Validate a proprietary-entity CSV argument for argparse."""
    try:
        _parse_proprietary_entities_csv(proprietary_entities)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return proprietary_entities


def parse_args(argv: list) -> argparse.Namespace:
    """
    Parse command-line arguments.

    Args:
        argv: Argument list, excluding the program name (i.e. sys.argv[1:]).

    Returns:
        Parsed arguments with patch_file, repo_name, mode, and
        proprietary_entities attributes.

    Raises:
        SystemExit: If mode or proprietary_entities is invalid, or required
            positional arguments are missing.
    """
    parser = argparse.ArgumentParser(description="Copyright and license compliance checker.")
    parser.add_argument("patch_file", help="Path to the patch file to check.")
    parser.add_argument("repo_name", help="The name of the GitHub repository.")
    parser.add_argument(
        "--mode",
        choices=("opensource", "proprietary"),
        default="opensource",
        help="Compliance mode (default: opensource).",
    )
    parser.add_argument(
        "--proprietary-entities",
        default="",
        type=_validate_proprietary_entities,
        help=(
            "CSV copyright-holder strings, in addition to the built-in defaults, "
            "treated as internal authorship in proprietary mode. Quote names containing commas."
        ),
    )
    return parser.parse_args(argv)


def parse_cli_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse arguments for the new namespaced CLI entry point."""
    parser = argparse.ArgumentParser(description="Copyright and license compliance checker.")
    parser.add_argument("patch_file", help="Path to the patch file to check.")
    parser.add_argument(
        "repo_name",
        nargs="?",
        help="Repository name (defaults to the repository-root directory name).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help=(
            "Checkout containing LICENSE, COPYING, and .licenseignore "
            "(default: current directory)."
        ),
    )
    parser.add_argument(
        "--mode",
        choices=("opensource", "proprietary"),
        default="opensource",
        help="Compliance mode (default: opensource).",
    )
    parser.add_argument(
        "--proprietary-entities",
        default="",
        type=_validate_proprietary_entities,
        help="CSV additional internal copyright-holder strings.",
    )
    parser.add_argument(
        "--strict",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "Fail when ScanCode cannot inspect the repository license (default). "
            "Use --no-strict to warn and fall back to configuration."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"copyright-license-checker {__version__}",
    )
    return parser.parse_args(argv)


def resolve_internal_entities(proprietary_entities: str) -> list:
    """
    Resolve the internal-entity list from a CSV argument.

    Args:
        proprietary_entities: CSV-formatted extra entity strings, or "".

    Returns:
        DEFAULT_INTERNAL_ENTITIES extended with any user-supplied entries.
        Blank entries are dropped.

    Raises:
        ValueError: If proprietary_entities is not valid CSV.
    """
    extra = _parse_proprietary_entities_csv(proprietary_entities)
    return DEFAULT_INTERNAL_ENTITIES + extra


def resolve_allowed_licenses(
    mode: str, repo_name: str, repo_root: Path | None = None, strict: bool = False
) -> tuple:
    """
    Resolve the repository license and allowed-license baseline.

    Args:
        mode (str): "opensource" or "proprietary".
        repo_name (str): The name of the repository.

    Returns:
        tuple: (repo_license, allowed_licenses).
    """
    if mode == "proprietary":
        return "proprietary", PERMISSIVE_LICENSES

    repo_license = get_license(repo_name, repo_root, strict=strict)
    if repo_license in PERMISSIVE_LICENSES:
        return repo_license, PERMISSIVE_LICENSES
    if is_copyleft(repo_license):
        return repo_license, COPYLEFT_LICENSES

    # Handle complex expressions (e.g., "Example-Copy-Left-2.0-only AND
    # Example-Copy-Left-2.0-or-later").
    allowed_licenses = split_license_components(repo_license)
    return repo_license, allowed_licenses or [repo_license]


def _route_issues(
    flagged_license_files: dict, warning_license_files: dict, flagged_copyright_files: dict
) -> tuple:
    """
    Combine license and copyright checker output into report dictionaries.

    Args:
        flagged_license_files (dict): path -> blocking license issues.
        warning_license_files (dict): path -> non-blocking license issues.
        flagged_copyright_files (dict): path -> blocking copyright issues.

    Returns:
        tuple: (flagged_files, warning_files), each mapping
            path -> {"license_issues": [...], "copyright_issues": [...]}.
    """
    flagged_files = {}
    warning_files = {}

    for file, issues in warning_license_files.items():
        warning_files[file] = {"license_issues": list(issues), "copyright_issues": []}

    for file, issues in flagged_license_files.items():
        flagged_files[file] = {"license_issues": list(issues), "copyright_issues": []}

    for file, issues in flagged_copyright_files.items():
        if file in flagged_files:
            flagged_files[file]["copyright_issues"] = issues
        else:
            flagged_files[file] = {"license_issues": [], "copyright_issues": issues}

    return flagged_files, warning_files


def run_check(  # pylint: disable=too-many-arguments
    patch_path: Path,
    repo_name: str,
    repo_root: Path,
    mode: str,
    proprietary_entities: str,
    *,
    strict: bool = False,
) -> int:
    """Run the checker and return its compliance exit status."""
    # pylint: disable=too-many-locals
    # Clamp chatty logging from license_identifier
    logging.basicConfig(level=logging.WARNING)

    patch = Patch(patch_path, repo_root / ".licenseignore")
    internal_entities = resolve_internal_entities(proprietary_entities)
    repo_license, allowed_licenses = resolve_allowed_licenses(
        mode, repo_name, repo_root, strict=strict
    )

    license_checker = LicenseChecker(
        patch,
        allowed_licenses,
        mode=mode,
        proprietary_entities=internal_entities,
    )
    copyright_checker = CopyrightChecker(patch)

    flagged_license_files, warning_license_files = license_checker.run()
    flagged_copyright_files = copyright_checker.run()
    flagged_files, warning_files = _route_issues(
        flagged_license_files, warning_license_files, flagged_copyright_files
    )

    beautify_output(flagged_files, warning_files, repo_license, LOG_PREFIX)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        emit_workflow_annotations(flagged_files, warning_files)
    return 1 if flagged_files else 0


def legacy_main() -> None:
    """Run the root-script compatibility interface with its historical behavior."""
    args = parse_args(sys.argv[1:])
    raise SystemExit(
        run_check(
            Path(args.patch_file),
            args.repo_name,
            Path.cwd(),
            args.mode,
            args.proprietary_entities,
        )
    )


def _validate_input_files(patch_path: Path, ignore_path: Path) -> None:
    """
    Ensure the patch and optional ignore file can be read.

    The patch may hold bytes that are not UTF-8, but a patch that is not empty
    must have at least one diff line, so that nothing passes unchecked.

    Raises:
        InvalidConfigurationError: If either file cannot be used.
    """
    try:
        patch_text = patch_path.read_text(encoding="utf-8", errors="replace")
        if ignore_path.exists():
            ignore_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InvalidConfigurationError(f"input file is not readable: {exc}") from exc
    if patch_text.strip() and not re.search(r"^diff ", patch_text, re.MULTILINE):
        raise InvalidConfigurationError(f"input file is not readable: {patch_path}: no diff found")


def _normalize_cli_path(path: Path, argument: str, *, resolve: bool = False) -> Path:
    """Expand a CLI path, resolving it only when an absolute path is needed."""
    try:
        expanded = path.expanduser()
        return expanded.resolve() if resolve else expanded
    except (OSError, RuntimeError) as exc:
        raise InvalidConfigurationError(f"cannot resolve {argument} {path}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    """Run the new CLI and map invalid input and execution failures to exit codes."""
    args = parse_cli_args(argv)
    try:
        patch_path = _normalize_cli_path(Path(args.patch_file), "patch_file")
        repo_root = _normalize_cli_path(args.repo_root, "--repo-root", resolve=True)
        if not patch_path.is_file():
            raise InvalidConfigurationError(f"patch file is not readable: {patch_path}")
        if not repo_root.is_dir():
            raise InvalidConfigurationError(f"repository root is not a directory: {repo_root}")

        _validate_input_files(patch_path, repo_root / ".licenseignore")
        return run_check(
            patch_path,
            args.repo_name or repo_root.name,
            repo_root,
            args.mode,
            args.proprietary_entities,
            strict=args.strict,
        )
    except InvalidConfigurationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (
        CheckerExecutionError,
        OSError,
        subprocess.SubprocessError,
        json.JSONDecodeError,
    ) as exc:
        print(f"error: checker execution failed: {exc}", file=sys.stderr)
        return 3
