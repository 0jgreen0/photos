#!/usr/bin/env python3
"""
build_app.py — build the shareable Film.app and its release zip.

    python3 -m venv /path/to/build-env
    /path/to/build-env/bin/pip install -r packaging/requirements-build.txt
    /path/to/build-env/bin/python packaging/build_app.py

Writes dist/Film.app and dist/Film-<version>-arm64.zip (plus its SHA-256). Unlike the app
`film/make_app.py` builds for the machine it runs on, this one carries its own Python,
libraries and exiftool, and runs anywhere on Apple silicon, macOS 11 or later.

It is signed ad hoc, not with an Apple Developer ID: macOS lets people open it after
Privacy & Security → "Open Anyway" (see packaging/README.md).
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "film"))

import make_app                                              # noqa: E402
from version import VERSION                                  # noqa: E402

BUILD = ROOT / "build"
DIST = ROOT / "dist"
CACHE = ROOT / "packaging" / "cache"

# The exiftool Film was developed and tested against. Pinned, and checked: the archive
# is fetched from GitHub's tag, and a different file under the same URL must not be
# shipped without someone noticing.
EXIFTOOL_VERSION = "13.55"
EXIFTOOL_URL = f"https://github.com/exiftool/exiftool/archive/refs/tags/{EXIFTOOL_VERSION}.tar.gz"
EXIFTOOL_SHA256 = "5c9d422ad128fab728aacc5cc0aa77095d14cde74931389dd961d3d720e6b316"


def run(*command: str | Path, **kwargs) -> None:
    print("+", " ".join(str(c) for c in command), flush=True)
    subprocess.run([str(c) for c in command], check=True, **kwargs)


def prepare_exiftool() -> None:
    """build/exiftool/{exiftool, lib/, LICENSE, README}: the script and its Perl library.
    It runs on the Perl macOS ships, which is why the shebang is rewritten to say so."""
    CACHE.mkdir(parents=True, exist_ok=True)
    archive = CACHE / f"exiftool-{EXIFTOOL_VERSION}.tar.gz"
    if not archive.is_file():
        print(f"Downloading exiftool {EXIFTOOL_VERSION}", flush=True)
        urllib.request.urlretrieve(EXIFTOOL_URL, archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != EXIFTOOL_SHA256:
        archive.unlink()
        sys.exit(f"exiftool archive checksum mismatch ({digest}); deleted it. Not building.")

    target = BUILD / "exiftool"
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    prefix = f"exiftool-{EXIFTOOL_VERSION}/"
    with tarfile.open(archive) as tar:
        wanted = [m for m in tar.getmembers()
                  if m.name in (prefix + "exiftool", prefix + "LICENSE", prefix + "README")
                  or m.name.startswith(prefix + "lib/")]
        for member in wanted:
            member.name = member.name[len(prefix):]
        tar.extractall(target, members=wanted, filter="data")
    script = target / "exiftool"
    body = script.read_text()
    first, _, rest = body.partition("\n")
    if not first.startswith("#!"):
        sys.exit("exiftool script has no shebang line; unexpected archive layout")
    script.write_text("#!/usr/bin/perl\n" + rest)
    script.chmod(0o755)
    print(f"exiftool {EXIFTOOL_VERSION} ready in {target}", flush=True)


def prepare_icon() -> None:
    BUILD.mkdir(exist_ok=True)
    make_app.build_icns(BUILD / "icon.icns", 1)


def check_minimum_macos(app: Path) -> None:
    """The oldest macOS each compiled file in the bundle says it supports, against what
    Info.plist promises. A bundle that needs a newer macOS than it claims fails at launch
    on the people it said it was for."""
    needed = (0, 0)
    for path in app.rglob("*"):
        if path.is_symlink() or not path.is_file() or path.suffix not in (".so", ".dylib", ""):
            continue
        out = subprocess.run(["otool", "-l", str(path)], capture_output=True, text=True).stdout
        lines = out.splitlines()
        for i, line in enumerate(lines):
            if line.strip() == "cmd LC_BUILD_VERSION":
                for look in lines[i:i + 8]:
                    if look.strip().startswith("minos "):
                        major, _, minor = look.split()[1].partition(".")
                        needed = max(needed, (int(major), int(minor.split(".")[0] or 0)))
    print(f"Newest macOS any file in the app requires: {needed[0]}.{needed[1]}", flush=True)
    return needed


def main() -> int:
    if sys.platform != "darwin":
        sys.exit("Film is built on macOS.")
    prepare_exiftool()
    prepare_icon()
    shutil.rmtree(DIST, ignore_errors=True)
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", DIST, "--workpath", BUILD / "pyinstaller", ROOT / "packaging" / "film.spec")

    app = DIST / "Film.app"
    needed = check_minimum_macos(app)
    if needed > (11, 0):
        print(f"WARNING: the app needs macOS {needed[0]}.{needed[1]} but Info.plist says 11.0. "
              "Raise LSMinimumSystemVersion in packaging/film.spec.", file=sys.stderr)

    # PyInstaller signs ad hoc already; do the whole bundle once more so the seal covers
    # everything that was added after.
    run("codesign", "--force", "--deep", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)

    archive = DIST / f"Film-{VERSION}-arm64.zip"
    run("ditto", "-c", "-k", "--keepParent", app, archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (DIST / f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n")
    print(f"\nBuilt {app}\n      {archive}  ({archive.stat().st_size / 1e6:.0f} MB)\n"
          f"      sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
