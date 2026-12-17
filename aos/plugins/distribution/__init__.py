"""Run a bundled report in the same isolated Python environment as AOS."""

import subprocess
import sys


def run(module, args):
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-m", f"{__package__}.reports.{module}", *args],
        check=False,
    )
    return result.returncode if result.returncode >= 0 else 128 - result.returncode
