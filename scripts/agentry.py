#!/usr/bin/env python3
"""Agentry maintenance CLI.

Install or remove plugin components, inspect installation state and manifest
inventory, generate tool packaging, and validate repository consistency using
the canonical agentry.json manifest.

Usage:
    python3 scripts/agentry.py <command> [options]
    python3 scripts/agentry.py --help
    python3 scripts/agentry.py <command> --help

Commands: install, status, uninstall, inventory, generate, validate.
See README.md for installation examples and development tasks.
"""

import hashlib
import importlib.util
import os
import sys
from pathlib import Path


def _load_main():
    """Load the adjacent implementation under a name unique to its directory."""
    package_dir = Path(__file__).resolve().parent / "agentry_lib"
    # sys.path cannot override an already cached agentry_lib from another
    # checkout. A path-based package name isolates relative imports as well.
    package_name = "_agentry_" + hashlib.sha256(os.fsencode(package_dir)).hexdigest()
    if package_name in sys.modules:
        return importlib.import_module(f"{package_name}.cli").main

    spec = importlib.util.spec_from_file_location(
        package_name, package_dir / "__init__.py", submodule_search_locations=[str(package_dir)]
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules[package_name] = package
    try:
        spec.loader.exec_module(package)
        return importlib.import_module(f"{package_name}.cli").main
    except BaseException:
        # Discard partially loaded modules so a corrected checkout can retry.
        for name in list(sys.modules):
            if name == package_name or name.startswith(package_name + "."):
                sys.modules.pop(name, None)
        raise


main = _load_main()


if __name__ == "__main__":
    try:
        code = main()
        # Flush inside the guard: piped stdout is block-buffered, so a closed
        # downstream pipe (e.g. `... | head`) only errors on flush, not on the
        # earlier print() calls. Catch it here rather than at interpreter exit.
        sys.stdout.flush()
    except BrokenPipeError:
        # Redirect remaining stdout to devnull so the final shutdown flush does
        # not re-raise on the dead pipe. Exit with the conventional SIGPIPE code
        # (128 + 13) so a closed pipe is not mistaken for a real failure/drift.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        code = 141
    except (KeyboardInterrupt, EOFError):
        # Cancelled at an interactive prompt (Ctrl-C / Ctrl-D): exit quietly
        # without a traceback. 130 is the conventional code for SIGINT.
        print()
        code = 130
    sys.exit(code)
