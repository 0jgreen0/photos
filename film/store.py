#!/usr/bin/env python3
"""
store.py — what the window keeps between runs, and where it keeps the scans.

Dating a roll is an evening's work, and a window that forgets it on close, or on a crash,
makes it two evenings. So everything about the rolls you have open — the camera, the
dates, where each frame went, the turns not yet saved — is written down as you go, and the
next launch opens on exactly that.

The scans themselves are copied in when a roll is added. Every turn, tag and date is then
written into the copy, so the folder you dropped is never touched, can be on a card or a
drive that goes away, and is still there as it was if anything goes wrong. On the same disk
the copy is an APFS clone — it takes no space until a file is changed. Import sends the
copies to Photos; removing a roll deletes them.

Plain JSON and plain folders under ~/Library/Application Support/Film, so all of it can be
read, edited or deleted by hand:

    session.json    the rolls open now, in full
    library-session.json
                    the same for In Photos mode, whose rolls are scans already in the
                    Photos library — by UUID, since nothing of them is copied
    Rolls/<id>/     each one's scans
    rolls.json      what was said about any folder ever added, by where it came from — so
                    a roll removed and dropped in again picks up where it was
    last.json       the last camera, lens, film, ISO and zone, which a new roll starts from,
                    and which mode the window was last in
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path

APP_SUPPORT = Path.home() / "Library" / "Application Support" / "Film"
# Where this app kept its notes when it was called Import Film. Read once, on the first
# run under the new name, so nothing already placed is lost to the rename.
LEGACY = Path.home() / "Library" / "Application Support" / "Import Film"
LEGACY_FILES = ("rolls.json", "last.json", "gear.json")
# What the first window saved when you pressed "Set as default" — used until this one has
# a last-used of its own, so the gear you already told it about isn't asked for again.
FIRST_WINDOW_GEAR = "gear.json"
GEAR_FIELDS = ("camera", "lens", "film", "iso")
# Scans dropped in as folders, or scans already in the Photos library.
MODES = ("scans", "library")
MOST_ROLLS = 400            # beyond this the oldest memories are forgotten


def _read(path: Path) -> dict:
    """A JSON object, or nothing. A broken file is nothing — it is convenience, and refusing
    to start over it would be absurd."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    """Replace the file whole, so a crash mid-write leaves the old one rather than half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.part")
    staging.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    staging.replace(path)


# ── copying ─────────────────────────────────────────────────────────────────────

try:
    _clonefile = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True).clonefile
    _clonefile.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32)
    _clonefile.restype = ctypes.c_int
except (OSError, AttributeError):         # not a Mac, or one too old to clone
    _clonefile = None


def clone_or_copy(source: Path, destination: Path) -> None:
    """Copy one file, as an APFS clone when both ends are on the same disk.

    A clone shares the original's blocks until one side is written to, so a gigabyte
    roll lands in the workspace instantly and costs nothing — and exiftool writes a new
    file rather than editing in place, so changing the copy never reaches the original.
    Across disks it falls back to an ordinary copy, dates and all."""
    if _clonefile is not None and not destination.exists():
        if _clonefile(os.fsencode(source), os.fsencode(destination), 0) == 0:
            return
    shutil.copy2(source, destination)


class Store:
    def __init__(self, folder: Path = APP_SUPPORT, legacy: Path | None = LEGACY):
        self.folder = folder
        self.rolls_dir = folder / "Rolls"
        self._session_files = {"scans": folder / "session.json",
                               "library": folder / "library-session.json"}
        self._rolls_file = folder / "rolls.json"
        self._last_file = folder / "last.json"
        self._window_file = folder / "window.json"
        self._first_gear = folder / FIRST_WINDOW_GEAR
        self._lock = threading.Lock()
        self._rolls: dict | None = None
        if legacy is not None:
            self._adopt(legacy)

    def _adopt(self, legacy: Path) -> None:
        """Copy the old name's notes across, once — copied rather than moved, so the
        archived first window still finds its own."""
        for name in LEGACY_FILES:
            old, new = legacy / name, self.folder / name
            if old.is_file() and not new.exists():
                try:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(old, new)
                except OSError:
                    pass        # a convenience lost, nothing worse

    # ── the open session ────────────────────────────────────────────────────────

    def session(self, mode: str = "scans") -> list[dict]:
        """The rolls that were open in a mode, in the order they were added."""
        rolls = _read(self._session_files[mode]).get("rolls")
        return [r for r in rolls if isinstance(r, dict)] if isinstance(rolls, list) else []

    def save_session(self, rolls: list[dict], mode: str = "scans") -> str:
        """Write down every open roll of a mode. Returns a complaint, or an empty string."""
        with self._lock:
            try:
                _write(self._session_files[mode], {
                    "rolls": rolls, "saved": datetime.now().isoformat(timespec="seconds")})
            except OSError as exc:
                return f"Couldn't save your progress ({exc})."
        return ""

    def new_roll_folder(self, roll_id: str) -> Path:
        """An empty folder for one roll's copies."""
        folder = self.rolls_dir / roll_id
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        return folder

    def discard_roll_folder(self, folder: Path) -> None:
        """Delete one roll's copies — only ever inside the workspace."""
        folder = Path(folder)
        try:
            folder.resolve().relative_to(self.rolls_dir.resolve())
        except ValueError:
            return              # not ours: never delete anything outside the workspace
        shutil.rmtree(folder, ignore_errors=True)

    # ── memory by source folder ─────────────────────────────────────────────────

    def _all(self) -> dict:
        if self._rolls is None:
            self._rolls = _read(self._rolls_file)
        return self._rolls

    def roll(self, folder: Path) -> dict:
        """What was last said about the roll that came from this folder, or nothing."""
        with self._lock:
            record = self._all().get(str(folder))
        return dict(record) if isinstance(record, dict) else {}

    def save_roll(self, folder: Path, record: dict) -> str:
        """Remember one roll by where it came from. Returns a complaint, or ""."""
        with self._lock:
            rolls = self._all()
            rolls[str(folder)] = {**record, "saved": datetime.now().isoformat(timespec="seconds")}
            if len(rolls) > MOST_ROLLS:
                keep = sorted(rolls, key=lambda k: str(rolls[k].get("saved", "")))[-MOST_ROLLS:]
                self._rolls = rolls = {k: rolls[k] for k in keep}
            try:
                _write(self._rolls_file, rolls)
            except OSError as exc:
                return f"Couldn't save your progress ({exc})."
        return ""

    # ── last used ───────────────────────────────────────────────────────────────

    def last(self) -> dict:
        """{"gear": {...}, "zone": "..."} from the last save, falling back to the first
        window's saved default for the gear."""
        saved = _read(self._last_file)
        gear = saved.get("gear") if isinstance(saved.get("gear"), dict) else None
        if not gear:
            gear = _read(self._first_gear)
        gear = {name: str(gear.get(name, "") or "").strip() for name in GEAR_FIELDS}
        mode = saved.get("mode") if saved.get("mode") in MODES else "scans"
        return {"gear": gear, "zone": str(saved.get("zone", "") or ""), "mode": mode}

    def window(self) -> dict[str, str]:
        """What the page remembers between launches: tours seen, the screen it was on, tile
        sizes. Its own localStorage is wiped whenever the window closes."""
        return {k: v for k, v in _read(self._window_file).items() if isinstance(v, str)}

    def save_window(self, changes: dict) -> None:
        with self._lock:
            try:
                _write(self._window_file, {**self.window(), **{str(k): str(v) for k, v in changes.items()}})
            except OSError:
                pass        # a convenience lost, nothing worse

    def save_last(self, gear: dict | None = None, zone: str = "", mode: str = "") -> None:
        current = _read(self._last_file)
        if gear and any(str(gear.get(name, "")).strip() for name in GEAR_FIELDS):
            current["gear"] = {name: str(gear.get(name, "")).strip() for name in GEAR_FIELDS}
        if zone:
            current["zone"] = zone
        if mode in MODES:
            current["mode"] = mode
        try:
            _write(self._last_file, current)
        except OSError:
            pass            # a convenience lost, nothing worse
