"""Create one root-owned file containing an existing CPA or Keeper credential."""

import argparse
from getpass import getpass
import grp
import os
from pathlib import Path
import re
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="POOL.management or POOL.keeper")
    name = parser.parse_args().name
    if os.geteuid() != 0 or not sys.stdin.isatty():
        sys.exit("Run with sudo in an interactive terminal")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,35}\.(management|keeper)", name):
        sys.exit("Expected POOL.management or POOL.keeper")
    directory = Path("/etc/cpa-deck")
    if directory.is_symlink() or directory.stat().st_uid != 0 or directory.stat().st_mode & 0o022:
        sys.exit("Check /etc/cpa-deck ownership and mode")
    gid = grp.getgrnam("cpa-deck").gr_gid
    path = directory / name
    if path.exists() or path.is_symlink():
        sys.exit("File already exists. No changes made.")
    value = getpass("Existing upstream credential (input hidden): ")
    if not value.strip() or not re.fullmatch(r"[ -~]{1,4096}", value):
        sys.exit("Expected a non-empty single line of printable ASCII")
    if getpass("Confirm credential: ") != value:
        sys.exit("Inputs differ. No file created.")
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as out:
        out.write(value + "\n")
        out.flush()
        os.fsync(out.fileno())
        os.fchown(out.fileno(), 0, gid)
        os.fchmod(out.fileno(), 0o640)
    print("Created", path)


if __name__ == "__main__":
    main()
