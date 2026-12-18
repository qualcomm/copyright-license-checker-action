# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause

"""
Module to load optional .licenseignore configuration.
"""

import re
from pathlib import Path

import pathspec

from .exceptions import InvalidConfigurationError


class IgnoreConfig:
    """
    Handles loading and matching of .licenseignore patterns.
    """

    def __init__(self, ignore_path: Path | None = None):
        """
        Load patterns from ignore file.

        Args:
            ignore_path (Path | None): Path to the ignore file. Defaults to
                '.licenseignore' in the current directory for compatibility.

        Raises:
            InvalidConfigurationError: If a line is not a valid pattern.
        """
        path = Path(ignore_path) if ignore_path is not None else Path(".licenseignore")

        if path.exists():
            lines = path.read_text(encoding="utf-8").splitlines()
            self.patterns = []
            for number, line in enumerate(lines, start=1):
                pattern = line.strip()
                if not pattern or pattern.startswith("#"):
                    continue
                try:
                    pathspec.patterns.GitWildMatchPattern(pattern)
                except (ValueError, re.error) as exc:
                    raise InvalidConfigurationError(
                        f"invalid pattern in {path}, line {number}: {pattern!r}: {exc}"
                    ) from exc
                self.patterns.append(pattern)
            self.spec = pathspec.PathSpec.from_lines("gitwildmatch", self.patterns)
        else:
            self.patterns = []
            self.spec = None

    def is_excluded(self, file_path: str) -> bool:
        """
        Check if a file path should be excluded.

        Args:
            file_path (str): The file path to check

        Returns:
            bool: True if the file should be excluded, False otherwise
        """
        if not self.spec:
            return False
        return self.spec.match_file(file_path)
