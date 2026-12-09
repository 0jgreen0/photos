#!/usr/bin/env python3
"""
make_app.py — wrap the window in a double-clickable Mac app.

`python film` needs a terminal, the right virtual environment and a memory of which
folder to be in. None of that is interesting once the thing works, so this builds an
ordinary .app around it: an icon to keep in the Dock, and a launcher that knows where the
interpreter lives.

    python film/make_app.py          # writes "Film.app" beside the project

Nothing is copied into the bundle — the launcher runs this same working copy, so editing
the code changes what the icon opens, with no rebuild. Rebuild only to change the icon.

Two things about macOS permissions, both of which bite on the first run:

  * The project lives under ~/Documents, which is protected. A new app has no access to
    it and gets "Operation not permitted" before Python even finishes starting. macOS
    only offers the user the choice if it can attribute the access to a real, signed
    application — which is why the launcher below is a compiled binary rather than the
    obvious shell script (the ask would be attributed to /bin/bash, and silently denied)
    and why the bundle is ad-hoc signed at the end.
  * The Photos library needs Full Disk Access, granted per application, and this is a
    new application. Everything except the library pane works without it.
  * Importing, and changing library photos' time zones, ask Photos to do it — macOS
    asks once whether Film may control Photos, and once whether it may change your
    photos.
"""

from __future__ import annotations

import plistlib
import shutil
import sysconfig
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
APP = PROJECT / "Film.app"
NAME = "Film"
BUNDLE_ID = "com.jackgreen.film"
ENTRY = "film"
# The apps this one replaces, built by the earlier versions of this script. Theirs is a
# launcher pointing at code that has moved, so they would only fail to open.
REPLACED = (PROJECT / "Import Film.app", PROJECT / "Import Film 2.app")

# Where Homebrew and MacPorts install things. exiftool lives in one of these and in
# none of the four directories a windowed launch is given.
TOOL_PATH = "/opt/homebrew/bin:/usr/local/bin:/opt/local/bin"

# What macOS says when Film first asks for something. Shared with the packaged build
# (packaging/film.spec), so the two apps ask in the same words.
PERMISSION_TEXT = {
    # It reads the Photos library, which lives under ~/Pictures, and — when you ask —
    # puts library photos in another time zone, or deletes scans it has replaced.
    "NSPhotoLibraryUsageDescription":
        "Film shows the photos you took around the days a roll was shot, so you can "
        "date its frames against them. When you ask, it changes photos' time zones "
        "and deletes scans it has replaced with dated copies.",
    # Importing and updating are Photos' own jobs: Film asks it to, by Apple Event.
    "NSAppleEventsUsageDescription":
        "Film asks Photos to import your dated scans into the album you choose, and to "
        "update scans already in your library.",
}

# The safelight amber the window uses for anything pinned, and its dark ground.
AMBER = (242, 115, 22)
INK = (26, 26, 29)
BONE = (246, 246, 247)


def draw_icon(size: int = 1024, lit: int = 1) -> Image.Image:
    """A strip of film, three frames of it, the middle one exposed.

    It has to survive being 32 pixels wide in a Dock, so it is three shapes and two
    colours — a rounded ground, sprocket holes, one amber frame — and no detail that
    only exists at full size."""
    scale = size / 1024
    px = lambda n: round(n * scale)
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    # macOS rounds its own icons to about 22% of the side.
    draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=px(225), fill=INK)

    strip_top, strip_bottom = px(212), px(812)
    draw.rectangle([px(96), strip_top, px(928), strip_bottom], fill=BONE)

    # Sprocket holes along both edges of the strip.
    hole_w, hole_h = px(58), px(44)
    for i in range(6):
        x = px(150) + i * px(128)
        for y in (strip_top + px(36), strip_bottom - px(36) - hole_h):
            draw.rounded_rectangle([x, y, x + hole_w, y + hole_h],
                                   radius=px(12), fill=INK)

    # Three frames, the middle one lit: the one you are looking at.
    frame_top, frame_bottom = strip_top + px(132), strip_bottom - px(132)
    for i in range(3):
        fill = AMBER if i == lit else INK
        x = px(128) + i * px(272)
        draw.rounded_rectangle([x, frame_top, x + px(240), frame_bottom],
                               radius=px(16), fill=fill)
    return image


def build_icns(destination: Path, lit: int = 1) -> None:
    """PNG at every size macOS asks for, then let iconutil pack them."""
    with tempfile.TemporaryDirectory() as temporary:
        iconset = Path(temporary) / "icon.iconset"
        iconset.mkdir()
        master = draw_icon(1024, lit)
        for side in (16, 32, 128, 256, 512):
            master.resize((side, side), Image.LANCZOS).save(iconset / f"icon_{side}x{side}.png")
            master.resize((side * 2, side * 2), Image.LANCZOS).save(
                iconset / f"icon_{side}x{side}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(destination)],
                       check=True)


LAUNCHER_C = r'''
/* The bundle's main executable.

   A shell script would do the same work in three lines, but macOS attributes an app's
   file access to the binary that runs, and the project lives under ~/Documents, which is
   protected. Attributed to /bin/bash the request is refused rather than put to you; from
   a real binary inside a signed bundle, you get asked by name. */
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(void) {
    const char *home = getenv("HOME");
    char log[2048];

    /* Opened from the Dock there is no terminal, and exiftool's complaints are worth
       keeping — so everything printed lands in a log that can be read afterwards. */
    snprintf(log, sizeof log, "%s/Library/Logs/Film.log", home ? home : "/tmp");
    int fd = open(log, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd >= 0) {
        dup2(fd, STDOUT_FILENO);
        dup2(fd, STDERR_FILENO);
        if (fd > 2) close(fd);
    }

    /* The interpreter next door is a copy, so it knows neither where the standard
       library lives nor where the project's packages were installed. */
    setenv("PYTHONHOME", PYTHON_HOME, 1);
    setenv("PYTHONPATH", PYTHON_PATH, 1);

    /* Nothing launched from the Dock reads your shell profile, so PATH arrives as
       /usr/bin:/bin:/usr/sbin:/sbin and exiftool — the one thing this app cannot work
       without — may as well not be installed. */
    setenv("PATH", TOOL_PATH ":/usr/bin:/bin:/usr/sbin:/sbin", 1);
    setenv("IMPORT_FILM_WINDOWED", "1", 1);

    if (chdir(PROJECT_DIR) != 0) {
        perror("Film: cannot reach the project folder");
        return 1;
    }
    execl(INNER_PYTHON, INNER_PYTHON, ENTRY, (char *)NULL);
    perror("Film: cannot start Python");
    return 1;
}
'''


def bundled_interpreter(destination: Path) -> tuple[Path, str, str]:
    """Put a copy of the interpreter inside the bundle, and say how to run it.

    This is the whole trick behind the app having its own name and icon. AppKit decides
    what to call a process, and what to show in the Dock for it, from the bundle the
    running executable sits in — and the framework's interpreter sits in its own
    Python.app. Run that one and you get a Python rocket labelled "Python" no matter what
    our Info.plist says. A copy of the same binary inside *our* Contents/MacOS makes this
    bundle the answer to that question instead.

    The copy costs nothing: it is a few hundred kilobytes that links to the framework by
    absolute path, so it is the same interpreter, reached by a different name."""
    base = Path(sys.base_prefix)
    # The GUI build, which is what a windowed app wants; the plain one can't come
    # forward as an application at all.
    gui = base / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    source = gui if gui.is_file() else Path(sys._base_executable or sys.executable)
    shutil.copy2(source, destination)
    # Copying breaks the seal on the original signature, and macOS kills what it can't
    # verify — on launch, with no message. An ad-hoc signature is enough.
    subprocess.run(["codesign", "--force", "--sign", "-", str(destination)],
                   check=False, capture_output=True)
    destination.chmod(0o755)

    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    packages = PROJECT / ".venv" / "lib" / version / "site-packages"
    if not packages.is_dir():
        packages = Path(sysconfig.get_path("purelib"))
    return destination, str(base), str(packages)


def build_launcher(destination: Path, inner: Path, home: str, packages: str,
                   entry: str = ENTRY) -> None:
    """Compile the launcher, or fall back to a script if there's no compiler here."""
    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary) / "launcher.c"
        source.write_text(LAUNCHER_C)
        compiled = subprocess.run(
            ["clang", "-O2", "-Wall",
             f'-DPROJECT_DIR="{PROJECT}"', f'-DINNER_PYTHON="{inner}"',
             f'-DPYTHON_HOME="{home}"', f'-DPYTHON_PATH="{packages}"',
             f'-DTOOL_PATH="{TOOL_PATH}"', f'-DENTRY="{entry}"',
             "-o", str(destination), str(source)],
            capture_output=True, text=True)
    if compiled.returncode == 0:
        destination.chmod(0o755)
        return

    print(f"clang wouldn't build the launcher ({compiled.stderr.strip()[-200:]}), "
          "falling back to a script — macOS may then refuse it access to ~/Documents.",
          file=sys.stderr)
    destination.write_text(f'''#!/bin/bash
log="$HOME/Library/Logs/Film.log"
mkdir -p "$HOME/Library/Logs"
export PYTHONHOME={home!r} PYTHONPATH={packages!r}
export PATH="{TOOL_PATH}:$PATH" IMPORT_FILM_WINDOWED=1
cd {str(PROJECT)!r} || exit 1
exec {str(inner)!r} {entry} >>"$log" 2>&1
''')
    destination.chmod(0o755)


def build() -> Path:
    app = APP
    if app.exists():
        shutil.rmtree(app)
    for old in REPLACED:
        if (old / "Contents" / "Info.plist").is_file():
            shutil.rmtree(old)
    macos = app / "Contents" / "MacOS"
    resources = app / "Contents" / "Resources"
    macos.mkdir(parents=True)
    resources.mkdir(parents=True)

    inner, home, packages = bundled_interpreter(macos / "python")
    build_launcher(macos / "film", inner, home, packages, ENTRY)

    build_icns(resources / "icon.icns", 1)

    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": NAME,
        "CFBundleDisplayName": NAME,
        "CFBundleExecutable": "film",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleIconFile": "icon",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
        **PERMISSION_TEXT,
    }))

    # An ad-hoc signature is enough to give the bundle a stable identity, which is what
    # the permission dialogs key off. Without one macOS has nothing to name in the
    # prompt, and quietly denies instead of asking.
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)],
                   check=False, capture_output=True)
    # The Finder caches icons by bundle date; touching it makes the new one show up.
    subprocess.run(["touch", str(app)], check=False)
    return app


def main() -> int:
    app = build()
    print(f"Built {app}")
    print("\nDrag it to the Dock to keep it there, or right-click its Dock icon while "
          "it runs → Options → Keep in Dock.")
    print("\nThe first launch will ask for your Documents folder — the project lives "
          "there, and macOS treats a new app as a stranger to it. Say yes, or the window "
          "won't open at all.")
    print("The library pane additionally needs Full Disk Access, granted per app: "
          "System Settings → Privacy & Security → Full Disk Access → + → this bundle.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
