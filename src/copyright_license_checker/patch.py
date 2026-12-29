# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause

"""
Module to represent and process patch files.
"""

import re
from pathlib import Path

from .file_types import EXCLUDED_EXTENSIONS
from .ignore_config import IgnoreConfig


class Patch:
    """
    Class to represent a patch file.
    """

    def __init__(self, patchfile: Path, ignore_path: Path | None = None) -> None:
        """
        Initialize the Patch object.

        Args:
            patchfile (Path): The path to the patch file.
            ignore_path (Path | None): The repository's .licenseignore path.
        """
        self.patchfile = Path(patchfile)
        self.ignore_config = IgnoreConfig(ignore_path)

        # git writes the raw bytes of any file it takes for text, so the patch
        # is not always valid UTF-8.
        self.patch_content = self.patchfile.read_text(encoding="utf-8", errors="replace")

        # Split patch into meta (git commit, summary) vs. code content
        file_delimiter_regex = r"^diff .* b\/(?P<file_name>.*)$"
        r = re.split(file_delimiter_regex, self.patch_content, flags=re.MULTILINE)
        patch_content = r[1:]
        files_changes = list(zip(patch_content[::2], patch_content[1::2]))

        # Create the list of changes in each file
        self.changes = []
        for path_name, file_change in files_changes:
            # figure change type
            change_type = re.search(r"(\w*) file mode", file_change, re.MULTILINE)
            if change_type and change_type.group(1) == "new":
                change_type = "ADDED"
            elif change_type and change_type.group(1) == "deleted":
                change_type = "DELETED"
            elif re.search("rename from .*\nrename to .*", file_change, re.MULTILINE):
                # A pure rename has no hunks. A rename with content changes
                # must receive the same downstream checks as a modification.
                has_content_hunks = re.search(r"^@@ ", file_change, re.MULTILINE)
                change_type = "RENAMED_MODIFIED" if has_content_hunks else "RENAMED"
            else:
                change_type = "MODIFIED"

            # match[0] contains meta, match[1] contains file content if any
            file_content = re.split(r"(?:\+\+\+ .*|GIT binary patch)", file_change)
            file_content = file_content[1] if len(file_content) > 1 else None

            file_type = "binary" if "GIT binary patch" in file_change else "source"

            # Skip files that match hardcoded exclusions or config-based exclusions
            if path_name.endswith(EXCLUDED_EXTENSIONS):
                continue

            if self.ignore_config.is_excluded(path_name):
                continue

            self.changes.append(
                {
                    "path_name": path_name,
                    "file_type": file_type,
                    "change_type": change_type,
                    "content": file_content,
                }
            )

    def get_changes(self):
        """
        Get the list of changes in the patch file.

        Returns:
            list: A list of dictionaries representing the changes in each file.
        """
        return self.changes
