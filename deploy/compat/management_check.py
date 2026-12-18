"""Run the release's health probe from the maintenance script directory."""

import os
import runpy
import sys
from pathlib import Path


def main():
    shim = runpy.run_path(str(Path(__file__).with_name("pool_registry.py")))
    python = str(shim["VENV"] / "bin/python")
    os.execv(
        python,
        [
            python,
            "-I",
            "-B",
            "-m",
            "cpa_deck.managed",
            "--config",
            shim["CONFIG"],
            "probe",
            *sys.argv[1:],
        ],
    )


if __name__ == "__main__":
    main()
