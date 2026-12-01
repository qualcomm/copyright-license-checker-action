# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause

"""Exceptions used to distinguish invalid input from checker failures."""


class CheckerError(Exception):
    """Base class for expected checker failures."""


class InvalidConfigurationError(CheckerError):
    """Raised when a user-supplied path or configuration is invalid."""


class CheckerExecutionError(CheckerError):
    """Raised when a required checker dependency cannot complete work."""
