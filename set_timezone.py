#!/usr/bin/env python3
"""
set_timezone.py — change the timezone of photos already in Apple Photos, keeping their times.

Scans dated without a timezone get your Mac's zone on import, so a 14:30 frame from Italy
lands as 14:30 New York and sorts six hours away from the phone photos beside it. This
re-labels them as 14:30 in the zone you give — the clock time stays, only the zone changes.

Select the photos in Photos (or name an album), then:

    python set_timezone.py Europe/Rome
    python set_timezone.py Europe/Rome --album "Italy 2024"

It shows the current date/time/zone of every photo and asks before changing anything.
A place name like Europe/Rome handles daylight saving per photo; +02:00 also works.

Uses osxphotos (already in this folder's .venv) — Photos must be running.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

VENV_TOOL = Path(__file__).resolve().parent / ".venv" / "bin" / "osxphotos"


def main() -> int:
    ap = argparse.ArgumentParser(description="Change photos' timezone in Photos, keeping their times.")
    ap.add_argument("zone", help="Europe/Rome, +02:00, …")
    ap.add_argument("--album", help="act on this album instead of the current selection")
    ap.add_argument("-y", "--yes", action="store_true", help="don't ask before changing")
    args = ap.parse_args()

    exe = str(VENV_TOOL) if VENV_TOOL.exists() else shutil.which("osxphotos")
    if not exe:
        sys.exit("osxphotos not found — pip install osxphotos")
    target = ["--album", args.album] if args.album else []
    where = f"album “{args.album}”" if args.album else "the photos selected in Photos"

    print(f"Current date/time/timezone for {where}:\n")
    if subprocess.run([exe, "timewarp", "--inspect", *target]).returncode:
        return 1

    if not args.yes and input(f"\nSet these to {args.zone}, keeping the times? [y/N] "
                              ).strip().lower() != "y":
        print("Cancelled — nothing changed.")
        return 0

    # --match-time: 14:30 New York becomes 14:30 Rome, not 20:30 Rome.
    cmd = [exe, "timewarp", "--timezone", args.zone, "--match-time", "--force", *target]
    if subprocess.run(cmd).returncode:
        return 1
    print("\nAfter:\n")
    subprocess.run([exe, "timewarp", "--inspect", *target])
    return 0


if __name__ == "__main__":
    sys.exit(main())
