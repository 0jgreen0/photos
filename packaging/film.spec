# PyInstaller spec for the shareable Film.app. Run through packaging/build_app.py, which
# prepares build/exiftool and build/icon.icns first.
#
#     python packaging/build_app.py
from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent                      # noqa: F821  (SPECPATH is PyInstaller's)
FILM = ROOT / "film"
BUILD = ROOT / "build"
sys.path.insert(0, str(FILM))

import make_app                                   # permission texts, bundle id  # noqa: E402
from version import VERSION                       # noqa: E402

# Packages that carry data files or import their pieces by name, so static analysis
# misses them. Anything the app starts to need will show up as a traceback in
# ~/Library/Logs/Film.log; add it here.
datas = [(str(FILM / "web"), "web"), (str(BUILD / "exiftool"), "exiftool")]
binaries = []
hiddenimports = [
    # Film's own modules, some imported lazily or by bare name.
    "auto_rotate", "set_roll_metadata", "timeline", "store", "thumbs", "library_context",
    "photos_app", "version",
]
def dependency_closure(*roots: str) -> set[str]:
    """Every installed distribution the roots need, on this platform. osxphotos pulls in
    thirty-odd packages that load submodules and data files by name (bitstring's backends,
    utitools' uti.csv, textx grammars…), which PyInstaller's import scanning can't see."""
    import importlib.metadata as metadata
    from packaging.requirements import Requirement

    seen: set[str] = set()
    todo = list(roots)
    while todo:
        name = todo.pop().lower().replace("_", "-")
        if name in seen:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        seen.add(name)
        for text in dist.requires or []:
            requirement = Requirement(text)
            if requirement.marker is None or requirement.marker.evaluate({"extra": ""}):
                todo.append(requirement.name)
    return seen


import importlib.metadata as _metadata             # noqa: E402

_NOT_APP_CODE = {"pip", "setuptools", "wheel", "pyinstaller", "pyinstaller-hooks-contrib",
                 "altgraph", "macholib", "packaging"}
_wanted = dependency_closure("osxphotos", "pywebview", "pillow", "pi-heif",
                             "pyobjc-framework-Cocoa", "pyobjc-framework-Photos",
                             "pyobjc-framework-Quartz", "pyobjc-framework-Vision",
                             "pyobjc-framework-WebKit") - _NOT_APP_CODE
for module, dists in _metadata.packages_distributions().items():
    if module.startswith("_") or not ({d.lower().replace("_", "-") for d in dists} & _wanted):
        continue
    package_datas, package_binaries, package_imports = collect_all(module)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports
print(f"Film spec: collected {len(_wanted)} distributions", file=sys.stderr)

a = Analysis(                                     # noqa: F821
    [str(FILM / "__main__.py")],
    pathex=[str(FILM)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest", "sphinx", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)                                 # noqa: F821
exe = EXE(                                        # noqa: F821
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Film",
    console=False,
    argv_emulation=False,
    # Native architecture of the machine that builds it (Apple silicon).
)
coll = COLLECT(exe, a.binaries, a.datas, name="Film")  # noqa: F821
app = BUNDLE(                                     # noqa: F821
    coll,
    name="Film.app",
    icon=str(BUILD / "icon.icns"),
    bundle_identifier=make_app.BUNDLE_ID,
    version=VERSION,
    info_plist={
        "CFBundleName": make_app.NAME,
        "CFBundleDisplayName": make_app.NAME,
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "11.0",         # build_app.py checks this is true
        "NSHighResolutionCapable": True,
        **make_app.PERMISSION_TEXT,
    },
)
