"""Compatibility wrapper for callers that execute ``python main.py``."""

import sys
import types
from pathlib import Path

_SRC_ROOT = str(Path(__file__).resolve().parent / "src")
if _SRC_ROOT not in sys.path:
    sys.path.insert(0, _SRC_ROOT)

# pylint: disable=wrong-import-position
from copyright_license_checker import cli as _cli  # noqa: E402


class _LegacyModule(types.ModuleType):
    """Delegate attribute access to the namespaced CLI, except for ``main``.

    ``main.main()`` keeps its historical behavior (raise ``SystemExit`` with the
    compliance status) while every other name, including patched ones, is shared
    with ``copyright_license_checker.cli``.
    """

    def __getattr__(self, name):
        if name == "main":
            return _cli.legacy_main
        return getattr(_cli, name)

    def __setattr__(self, name, value):
        setattr(_cli, name, value)

    def __delattr__(self, name):
        delattr(_cli, name)


if __name__ == "__main__":
    _cli.legacy_main()
else:
    sys.modules[__name__] = _LegacyModule(__name__, __doc__)
