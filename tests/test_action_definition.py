# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause

"""Tests for the Action's packaged checker invocation."""

import unittest
from pathlib import Path


class TestActionDefinition(unittest.TestCase):
    """Ensure the Action invokes the installed checker with its workspace root."""

    def setUp(self) -> None:
        """Load the composite Action definition."""
        repository_root = Path(__file__).resolve().parent.parent
        self.action_definition = (repository_root / "action.yml").read_text(encoding="utf-8")
        self.requirements_lock = (repository_root / "requirements.lock").read_text(encoding="utf-8")

    def test_installs_local_project_without_build_isolation(self) -> None:
        """Install the Action project from its locked private environment."""
        self.assertIn(
            'uv --no-config pip install --python "$PYTHON_PATH" --no-deps \\\n'
            '          --no-build-isolation --only-binary=lxml "$ACTION_PATH"',
            self.action_definition,
        )
        self.assertRegex(
            self.requirements_lock,
            r"(?m)^setuptools==[^\n]+ \\\n    --hash=sha256:[0-9a-f]{64}",
        )

    def test_invokes_console_command_with_workspace_root(self) -> None:
        """Pass the checked-out workspace explicitly to the installed checker."""
        self.assertIn("copyright-license-checker \\", self.action_definition)
        self.assertIn('--repo-root "$GITHUB_WORKSPACE"', self.action_definition)
        self.assertIn("--no-strict", self.action_definition)
        self.assertNotIn('python "$ACTION_PATH/main.py"', self.action_definition)
