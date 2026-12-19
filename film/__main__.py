#!/usr/bin/env python3
"""
Film — date rolls of scans against your Photos library, then import them.

1. Rolls. Each roll's camera, lens, film, ISO, the time zone it was shot in and the dates
   it was shot between. The scans are copied into the app as they arrive, and Vision turns
   any frame that is the wrong way up — you see every turn before it is saved.
2. Frames. Your library is the main view and the frames sit in a strip beside it. A frame
   is dated by dragging it onto the library photo it was taken beside; the arrow keys, a
   typed number of minutes or a typed clock time say exactly where. ⌘-click pins a frame,
   and moving a pin stretches the frames between it and the next one.
3. Import. Pick frames across the rolls and send them to a Photos album.

In Photos mode does the same for scans that are already in the Photos library — found by
the scanner named in their metadata. Photos shows the camera a file was imported with and
can't be told another, so its third step imports each scan afresh, with the camera, lens,
ISO and date written into the file, gives the new copy the old one's albums, favourite and
keywords (and the film as a keyword), and deletes the old one.

    python film

Needs exiftool (brew install exiftool) and pywebview. Your original folders are never
touched: everything is written into the copies, and Photos is only changed when you import,
update scans already in it, or ask it to put library photos in a different time zone.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time as clock
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from functools import wraps
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))            # inside the packaged app


def run_helper(argv: list[str]) -> int:
    """The two jobs Film runs in a child process, when the child has to be the packaged
    app itself (there is no separate Python to point at). photos_app._helper_command
    builds the command line; the child gets here before any window code is imported."""
    flag, *rest = argv
    if flag == "--run-osxphotos":
        from osxphotos.cli.cli import cli_main
        sys.argv = ["osxphotos", *rest]
        cli_main()
        return 0
    import photos_app
    return photos_app._delete_child(rest[0])


if __name__ == "__main__" and FROZEN and len(sys.argv) > 2 \
        and sys.argv[1] in ("--run-osxphotos", "--delete-photos"):
    sys.exit(run_helper(sys.argv[1:]))

import webview

# `python film` puts this folder on the path; `python film/__main__.py` and the app's
# launcher may not.
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import photos_app
from version import FEEDBACK_URL, VERSION
import set_roll_metadata as engine
import timeline
from library_context import LibraryUnavailable, PhotoLibrary, ScanGroup, group_scans
from store import GEAR_FIELDS, MODES, Store, clone_or_copy
from thumbs import TableSlot, ThumbnailServer, thumbnail

WEB_DIR = HERE / "web"
ISO = "%Y-%m-%dT%H:%M:%S"
EXIF_FMT = "%Y:%m:%d %H:%M:%S"
# More than this and the library pane would be a slow page for nobody's benefit — a span
# that long is a typo in the dates, not a trip.
MOST_LIBRARY_PHOTOS = 15000
# Full-size originals of photos Photos keeps only in iCloud, one folder a photo, fetched by
# Photos a few at a time. Until one lands the library shows Photos' small thumbnail for it.
ICLOUD_CACHE = Path.home() / ".cache" / "import_film" / "icloud"
ICLOUD_BATCH = 25
# Where the copies that replace scans in Photos go, besides the albums the scans were in.
ADJUSTED_ALBUM = "Utility/Adjusted Film"
# Where scans that have been replaced go if they can't be deleted — Photos asked and you
# said no — so they are easy to find and delete later.
REPLACED_ALBUM = "Utility/Replaced by Film"
# A roll of scans in Photos is remembered under this and its first scan's UUID, the way a
# folder's roll is remembered under its path.
IN_PHOTOS = "photos:"
# Past this a roll's dates are a slip — a start typed before its end was — and counting
# decades of library on every keystroke would stall the window for nothing.
LONGEST_ROLL = timedelta(days=400)

_rotation_cache: tuple | None = None


def _rotation() -> tuple[object | None, str]:
    """auto_rotate, imported the first time something asks to turn a frame. It pulls in
    Pillow and Apple's Vision bridge, which dating a roll doesn't need."""
    global _rotation_cache
    if _rotation_cache is None:
        try:
            import auto_rotate
        except Exception as exc:                 # Pillow missing, or a broken pyobjc
            _rotation_cache = (None, f"Rotation is unavailable here: {exc}")
        else:
            _rotation_cache = (auto_rotate, "")
    return _rotation_cache


def _iso(when: datetime) -> str:
    return when.strftime(ISO)


def _parse_iso(raw) -> datetime | None:
    try:
        return datetime.strptime(str(raw or "")[:19], ISO)
    except ValueError:
        return None


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _parse_day(raw) -> date | None:
    try:
        return date.fromisoformat(str(raw or "").strip()[:10])
    except ValueError:
        return None


def read_files(exe: str, files: list[Path]) -> dict[Path, dict]:
    """Gear and dates for every file, in one exiftool call — the same tags
    read_gear_records() asks for, plus the capture date and its zone offset."""
    if not files:
        return {}
    proc = subprocess.run(
        [exe, "-j", "-charset", "filename=utf8",
         "-Make", "-Model", "-LensModel", "-XMP-aux:Lens", "-ISO",
         "-XMP:Subject", "-IPTC:Keywords",
         "-DateTimeOriginal", "-CreateDate", "-OffsetTimeOriginal", *map(str, files)],
        capture_output=True, text=True)
    try:
        records = json.loads(proc.stdout) if proc.stdout.strip() else []
    except json.JSONDecodeError:
        records = []
    by_name = {str(f): f for f in files}
    return {by_name[r["SourceFile"]]: r for r in records if r.get("SourceFile") in by_name}


def _dated(record: dict) -> tuple[datetime | None, str]:
    """A file's capture date, and the zone offset written with it if there is one."""
    when = None
    for tag in ("DateTimeOriginal", "CreateDate"):
        raw = str(record.get(tag, "") or "").strip()
        if raw and not raw.startswith("0000"):
            try:
                when = datetime.strptime(raw[:19], EXIF_FMT)
                break
            except ValueError:
                continue
    return when, timeline.parse_zone(str(record.get("OffsetTimeOriginal", "") or "")) or ""


@dataclass
class Place:
    """What has been said about one frame's time: where it went, whether it is pinned or
    locked there, and the zone it was shot in if that isn't simply the roll's."""
    when: datetime | None = None
    pinned: bool = False
    locked: bool = False
    zone: str = ""

    def record(self) -> list:
        return [_iso(self.when) if self.when else None, self.pinned, self.locked, self.zone]

    @classmethod
    def read(cls, raw) -> Place | None:
        """From the page or from disk: [iso | null, pinned, locked, zone] — or the older
        [iso, pinned], which is all the first version of this window kept."""
        if not isinstance(raw, list) or not raw:
            return None
        when = _parse_iso(raw[0]) if raw[0] else None
        zone = timeline.parse_zone(str(raw[3])) if len(raw) > 3 and raw[3] else None
        pinned = bool(when and len(raw) > 1 and raw[1])
        place = cls(when, pinned, bool(pinned and len(raw) > 2 and raw[2]), zone or "")
        return place if place.when or place.zone else None


@dataclass
class Scan:
    """One frame of an In Photos roll: a scan already in the Photos library."""
    uuid: str
    picture: Path | TableSlot | None = None
    when: datetime | None = None   # its date in Photos now
    zone: str = ""                 # its zone in Photos now


@dataclass(eq=False)
class Roll:
    """One camera loaded with one film: a folder of scans, or — when the window is In
    Photos — scans already in the Photos library."""
    id: str
    name: str
    source: Path                   # the folder it came from, never written to
    folder: Path                   # where its copies are, which everything is written to
    frames: list[Path]             # the copies; empty for a roll in Photos
    gear: dict[str, str]
    # The gear as the copies already carry it — what tells a save whether there is
    # anything to write.
    on_file: dict[str, str]
    scanner: str = ""
    zone_text: str = ""            # as typed, so a typo stays on screen to be fixed
    zone: str = ""                 # as understood, or empty
    start: date | None = None
    end: date | None = None
    # Quarter turns waiting for the save, by frame. Shown straight away, written then.
    turns: dict[int, int] = field(default_factory=dict)
    places: dict[int, Place] = field(default_factory=dict)
    checked: bool = False          # Vision has looked at which way up every frame is
    dirty: bool = False            # changed since the dates were last written
    written: bool = False          # the dates have been written at least once
    imported: dict[int, dict] = field(default_factory=dict)
    scans: list[Scan] = field(default_factory=list)    # a roll in Photos: its frames
    # Whether the frames are in the order they were shot. A roll an iPhone saved into
    # Photos has lost the lab's frame numbers, and with them any way of knowing.
    ordered: bool = True
    # A roll in Photos: what it was first found as, kept when its scans are replaced by
    # copies with new UUIDs.
    origin: str = ""

    @property
    def in_photos(self) -> bool:
        return bool(self.scans)

    @property
    def size(self) -> int:
        return len(self.scans) if self.in_photos else len(self.frames)

    def key(self, index: int) -> str:
        """What a frame is known by between runs: its file's name, or its UUID."""
        return self.scans[index].uuid if self.in_photos else self.frames[index].name

    @property
    def memory(self) -> str:
        """What the roll is remembered by, so adding it again picks it up where it was."""
        if self.in_photos:
            return self.origin or IN_PHOTOS + self.scans[0].uuid
        return str(self.source)

    def frame_id(self, index: int) -> str:
        return f"{self.id}.{index}"

    def zones(self) -> list[str]:
        return timeline.effective_zones(
            [self.places[k].zone if k in self.places else "" for k in range(self.size)],
            self.zone)


def _locked(method):
    """pywebview answers each call from the page on a thread of its own, so two can arrive
    at once — a save of the placements while a field is being set, say."""
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper

# Where frames imported without an album are noted as having gone.
NO_ALBUM = "your library"


class Api:
    """Everything the page can ask for. Each method returns plain JSON-able data."""

    def __init__(self, store: Store | None = None, library: PhotoLibrary | None = None,
                 fetch_dir: Path | None = None):
        self._exiftool = engine.require_exiftool()
        self._server = ThumbnailServer()
        self._store = store or Store()
        self._fetch_dir = fetch_dir or ICLOUD_CACHE
        self._fetcher = ThreadPoolExecutor(max_workers=1)     # one export at a time, in Photos
        self._fetch_queued: set[str] = set()     # iCloud-only photos waiting on, or in, a fetch
        self._fetch_failed: set[str] = set()     # Photos gave nothing; not tried again this run
        self._fetch_lock = threading.Lock()
        self._rolls: list[Roll] = []
        self._next_id = 0
        self._lock = threading.RLock()
        # How many times each file's pixels have changed this session, for the URL — the
        # web view caches images hard, and a turned frame has to be fetched again.
        self._versions: dict[Path, int] = {}
        self._busy = ""
        self._counts: dict[tuple, int | None] = {}
        self._warmers = ThreadPoolExecutor(max_workers=4)
        self._checking: list[tuple[Roll, int]] = []      # frames waiting for Vision
        self._checker: threading.Thread | None = None
        self._check_notes = Counter()
        self._made_folders: dict[str, str] = {}          # path → UUID, made this session
        self._copying = False
        self._opening_notes: list[str] = []
        self._found: dict[str, ScanGroup] = {}           # the scans last found in Photos
        self._mode = self._store.last()["mode"]
        if library is not None:
            self._library, self._library_error = library, ""
        else:
            try:
                self._library: PhotoLibrary | None = PhotoLibrary()
                self._library_error = ""
            except LibraryUnavailable as exc:
                self._library, self._library_error = None, str(exc)
        self._open_session()

    # ── the session ─────────────────────────────────────────────────────────────

    def _open_session(self) -> None:
        """Bring back the rolls that were open in this mode when the window last closed."""
        saved = self._store.session(self._mode)
        if not saved:
            return
        if self._mode == "library":
            return self._open_scans(saved)
        rolls: list[tuple[Roll, dict]] = []
        for record in saved:
            folder = Path(str(record.get("folder", "")))
            names = [str(n) for n in record.get("frames") or []]
            frames = [folder / n for n in names if (folder / n).is_file()]
            name = str(record.get("name") or folder.name)
            if not frames:
                self._opening_notes.append(f"“{name}” had gone from the workspace, so it "
                                           "isn't here — add its folder again.")
                continue
            roll_id = str(record.get("id") or "")
            if not roll_id or any(r.id == roll_id for r, _ in rolls):
                roll_id = self._new_id()
            self._next_id = max(self._next_id, _number(roll_id))
            roll = Roll(id=roll_id, name=name, source=Path(str(record.get("source", folder))),
                        folder=folder, frames=frames, gear={}, on_file={})
            rolls.append((roll, record))

        every = [f for roll, _ in rolls for f in roll.frames]
        files = read_files(self._exiftool, every)
        for roll, record in rolls:
            mine = [files[f] for f in roll.frames if f in files]
            roll.on_file = engine.summarise_gear(mine)
            roll.scanner = engine.scanned_on(mine)
            gear = record.get("gear") if isinstance(record.get("gear"), dict) else {}
            roll.gear = {k: str(gear.get(k, roll.on_file.get(k, "")) or "") for k in GEAR_FIELDS}
            self._read_record(roll, record)
            index = {path.name: k for k, path in enumerate(roll.frames)}
            for name, quarters in (record.get("turns") or {}).items():
                if name in index and isinstance(quarters, int) and quarters % 4:
                    roll.turns[index[name]] = quarters % 4
            roll.checked = bool(record.get("checked"))
            self._rolls.append(roll)
            for frame in roll.frames:
                self._warmers.submit(thumbnail, frame)

    def _read_record(self, roll: Roll, record: dict) -> None:
        """What a session or the memory says about a roll beyond its frames: its zone and
        dates, where each frame went, and what has been sent to Photos."""
        self._set_zone(roll, str(record.get("zone", "")))
        roll.start, roll.end = _parse_day(record.get("start")), _parse_day(record.get("end"))
        index = {roll.key(k): k for k in range(roll.size)}
        # A session keeps them as "places"; the memory by folder as "frames".
        places = record.get("places") if "places" in record else record.get("frames")
        for key, raw in (places if isinstance(places, dict) else {}).items():
            place = Place.read(raw)
            if key in index and place:
                roll.places[index[key]] = place
        for key, note in (record.get("imported") or {}).items():
            if key in index and isinstance(note, dict):
                roll.imported[index[key]] = note
        if "dirty" in record:
            roll.dirty = bool(record.get("dirty"))
            roll.written = bool(record.get("written"))

    def _open_scans(self, saved: list[dict]) -> None:
        """In Photos mode's rolls, each looked up again in the library — a scan may have
        been deleted since, and its date changed in Photos by hand."""
        uuids = [str(u) for record in saved for u in record.get("scans") or []]
        try:
            now = self._library.photos(uuids) if self._library else {}
        except LibraryUnavailable:
            now = {}
        for record in saved:
            keys = [str(u) for u in record.get("scans") or []]
            name = str(record.get("name") or "Scans")
            # Without the library there is nothing to show, but the roll is kept as it
            # was rather than dropped from the session.
            scans = [self._scan(now[u]) if u in now else Scan(u) for u in keys
                     if u in now or self._library is None]
            if len(scans) < len(keys):
                gone = len(keys) - len(scans)
                self._opening_notes.append(f"{plural(gone, 'scan')} of “{name}” "
                                           f"{'is' if gone == 1 else 'are'} no longer in your library.")
            if not scans:
                continue
            roll_id = str(record.get("id") or "")
            if not roll_id or self._roll(roll_id):
                roll_id = self._new_id()
            self._next_id = max(self._next_id, _number(roll_id))
            gear = record.get("gear") if isinstance(record.get("gear"), dict) else {}
            roll = Roll(id=roll_id, name=name, source=Path("Photos"), folder=Path(),
                        frames=[], gear={k: str(gear.get(k, "") or "") for k in GEAR_FIELDS},
                        on_file={}, scans=scans, ordered=bool(record.get("ordered", True)),
                        checked=True, origin=str(record.get("origin") or ""))
            self._read_record(roll, record)
            self._rolls.append(roll)

    @staticmethod
    def _scan(photo) -> Scan:
        return Scan(photo.uuid, photo.picture, photo.when.replace(microsecond=0),
                    timeline.library_zone(photo.zone_name, photo.zone_offset))

    @_locked
    def remembered(self) -> dict:
        """What the page asked to have kept from one launch to the next."""
        return self._store.window()

    def remember(self, changes: dict) -> None:
        if isinstance(changes, dict):
            self._store.save_window(changes)

    def set_mode(self, mode: str) -> dict:
        """Scans dropped in as folders, or scans already in Photos. Each mode keeps its
        own rolls; switching puts one set away and brings the other back."""
        if mode not in MODES or mode == self._mode:
            return self.state()
        if self._busy:
            return self.state([f"{self._busy.rstrip('…')} — a moment."])
        self._remember()
        self._rolls, self._checking, self._counts = [], [], {}
        self._mode = mode
        self._store.save_last(mode=mode)
        self._open_session()
        self._queue_checks([r for r in self._rolls if not r.checked])
        return self.state()

    def resume(self) -> None:
        """Once the window is up: finish any check of which way up that a close cut short."""
        with self._lock:
            self._queue_checks([r for r in self._rolls if not r.checked])

    def _new_id(self) -> str:
        self._next_id += 1
        return f"r{self._next_id}"

    def _session_record(self, roll: Roll) -> dict:
        record = {
            "id": roll.id,
            "name": roll.name,
            "gear": dict(roll.gear),
            "zone": roll.zone_text,
            "start": roll.start.isoformat() if roll.start else "",
            "end": roll.end.isoformat() if roll.end else "",
            "places": {roll.key(k): place.record() for k, place in sorted(roll.places.items())},
            "dirty": roll.dirty,
            "written": roll.written,
            "imported": {roll.key(k): note for k, note in sorted(roll.imported.items())},
        }
        if roll.in_photos:
            return {**record, "scans": [scan.uuid for scan in roll.scans],
                    "ordered": roll.ordered, "origin": roll.memory}
        return {**record,
                "source": str(roll.source),
                "folder": str(roll.folder),
                "frames": [path.name for path in roll.frames],
                "turns": {roll.key(k): q for k, q in sorted(roll.turns.items()) if q % 4},
                "checked": roll.checked}

    def _remember(self, roll: Roll | None = None) -> None:
        """Write down every open roll — and, for the one that changed, a note by the folder
        it came from (or its first scan in Photos), so adding it again later picks it up
        where it was."""
        problem = self._store.save_session([self._session_record(r) for r in self._rolls],
                                           self._mode)
        if roll is not None:
            problem = self._store.save_roll(roll.memory, {
                "zone": roll.zone,
                "start": roll.start.isoformat() if roll.start else "",
                "end": roll.end.isoformat() if roll.end else "",
                "frames": {roll.key(k): place.record() for k, place in sorted(roll.places.items())},
                **({"gear": dict(roll.gear),
                    "imported": {roll.key(k): n for k, n in sorted(roll.imported.items())}}
                   if roll.in_photos else {}),
            }) or problem
        if problem:
            self._opening_notes.append(problem)

    # ── rolls ───────────────────────────────────────────────────────────────────

    @staticmethod
    def _groups_in(folder: Path) -> dict[Path, list[Path]]:
        """Every directory that directly holds images is one roll — so dropping a trip's
        folder of five lab folders gives five rolls, not one pile."""
        groups: dict[Path, list[Path]] = {}
        for path in engine.find_images(folder, recursive=True):
            groups.setdefault(path.parent, []).append(path)
        return {d: groups[d] for d in sorted(groups, key=engine.natural_key)}

    def add_paths(self, paths: list[str]) -> dict:
        """A Finder drop, or what the folder chooser returned. Each roll is copied into the
        workspace before it appears — outside the lock, so the window stays answerable
        while a big one copies across disks."""
        folders: list[Path] = []
        for raw in paths or []:
            path = Path(engine.clean_path_input(str(raw)))
            folder = path if path.is_dir() else path.parent
            if folder not in folders:
                folders.append(folder)

        problems: list[str] = []
        plan: list[tuple[str, Path, str, list[Path]]] = []
        with self._lock:
            if self._mode != "scans" and folders:
                # A folder of scans is the other mode's business: switch to it, and the
                # rolls in Photos are kept for when you switch back.
                self.set_mode("scans")
            if self._copying:
                return self.state(["Still copying the last folder in — drop this one again "
                                   "when it's done."])
            loaded = {roll.source for roll in self._rolls}
            for folder in folders:
                groups = self._groups_in(folder)
                if not groups:
                    problems.append(f"No scans in “{folder.name}”.")
                    continue
                for directory, frames in groups.items():
                    name = (directory.name if directory == folder
                            else str(directory.relative_to(folder)))
                    if directory in loaded:
                        problems.append(f"“{name}” is already here.")
                        continue
                    loaded.add(directory)
                    plan.append((self._new_id(), directory, name, frames))
            if not plan:
                return self.state(problems)
            self._copying = True
            self._busy = "Copying…"

        copied: list[tuple[str, Path, str, Path, list[Path]]] = []
        total, done = sum(len(frames) for *_, frames in plan), 0
        try:
            for roll_id, directory, name, frames in plan:
                dest = self._store.new_roll_folder(roll_id)
                copies = []
                try:
                    for frame in frames:
                        target = dest / frame.name
                        clone_or_copy(frame, target)
                        copies.append(target)
                        done += 1
                        if done % 4 == 0 or done == total:
                            self._busy = f"Copying “{name}” in — {done} of {total}…"
                            self._push("progress", self._busy)
                except OSError as exc:
                    self._store.discard_roll_folder(dest)
                    problems.append(f"Couldn't copy “{name}” in ({exc.strerror or exc}) — "
                                    "nothing of it was kept.")
                    continue
                copied.append((roll_id, directory, name, dest, copies))
        finally:
            with self._lock:
                self._copying = False
                self._busy = ""

        with self._lock:
            records = read_files(self._exiftool, [f for *_, copies in copied for f in copies])
            last = self._store.last()
            fresh = []
            for roll_id, directory, name, dest, copies in copied:
                mine = [records[f] for f in copies if f in records]
                on_file = engine.summarise_gear(mine)
                # Whatever the files don't say, last time's answer fills — shown in the
                # form and listed before anything is written, so a roll shot on something
                # else gets noticed rather than silently tagged.
                gear = {k: on_file.get(k, "") or last["gear"].get(k, "") for k in GEAR_FIELDS}
                roll = Roll(id=roll_id, name=name, source=directory, folder=dest,
                            frames=copies, gear=gear, on_file=on_file,
                            scanner=engine.scanned_on(mine))
                self._restore(roll, records, last["zone"])
                self._rolls.append(roll)
                fresh.append(roll)
                for frame in copies:
                    self._warmers.submit(thumbnail, frame)
            self._remember()
            self._queue_checks(fresh)
            return self.state(problems)

    def _restore(self, roll: Roll, records: dict[Path, dict], last_zone: str) -> None:
        """Pick a new roll up where its folder was left: from what this window said about
        it before, or else from dates someone deliberately wrote into it — a capture date
        with a zone offset is never what a scanner leaves, it is what this app writes."""
        saved = self._store.roll(roll.source)
        if saved:
            roll.start, roll.end = _parse_day(saved.get("start")), _parse_day(saved.get("end"))
            self._set_zone(roll, str(saved.get("zone", "")))
            index = {path.name: k for k, path in enumerate(roll.frames)}
            for name, raw in (saved.get("frames") or {}).items():
                place = Place.read(raw)
                if name in index and place:
                    roll.places[index[name]] = place
            # The folder may already carry these dates, written into it by the window
            # before this one; if every frame does, there is nothing waiting to be written.
            on_disk = [_dated(records.get(path, {})) for path in roll.frames]
            roll.written = all(when and offset for when, offset in on_disk)
            roll.dirty = not roll.written or any(
                place.when and place.when != on_disk[k][0] for k, place in roll.places.items())
            return

        dated = {k: _dated(records.get(path, {})) for k, path in enumerate(roll.frames)}
        deliberate = {k: (when, offset) for k, (when, offset) in dated.items() if when and offset}
        if deliberate:
            roll.places = {k: Place(when) for k, (when, _) in deliberate.items()}
            days = [when.date() for when, _ in deliberate.values()]
            roll.start, roll.end = min(days), max(days)
            self._set_zone(roll, Counter(o for _, o in deliberate.values()).most_common(1)[0][0])
            roll.written = True
        else:
            # Rolls dropped together are usually one trip, in one place.
            earlier = [r.zone for r in self._rolls if r.zone]
            self._set_zone(roll, earlier[-1] if earlier else last_zone)

    @staticmethod
    def _set_zone(roll: Roll, raw: str) -> None:
        parsed = timeline.parse_zone(raw)
        roll.zone_text, roll.zone = (parsed, parsed) if parsed else ((raw or "").strip(), "")

    def pick_folder(self) -> dict:
        """The native folder chooser — the way in that works whatever a drag carries."""
        dialog = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        chosen = webview.windows[0].create_file_dialog(
            dialog if dialog is not None else webview.FOLDER_DIALOG, allow_multiple=True)
        return self.add_paths(list(chosen or []))

    @_locked
    def remove_roll(self, roll_id: str) -> dict:
        """Close a roll and delete its copies. The folder it came from was never touched,
        and what was said about it is kept by that folder, so adding it again brings it
        back."""
        roll = self._roll(roll_id)
        if roll is None:
            return self.state()
        self._remember(roll)
        self._rolls = [r for r in self._rolls if r is not roll]
        self._checking = [(r, k) for r, k in self._checking if r is not roll]
        if roll.in_photos:
            self._counts = {}           # its scans count as library photos again
        else:          # a roll in Photos has no copies to delete
            self._store.discard_roll_folder(roll.folder)
        self._remember()
        return self.state()

    # ── scans already in Photos ─────────────────────────────────────────────────

    def _group_name(self, group: ScanGroup) -> str:
        added = group.added.replace(tzinfo=timezone.utc).astimezone()
        name = f"Added {added.day} {added:%b %Y}"
        return f"{name} · {group.part} of {group.parts}" if group.parts > 1 else name

    def find_scans(self) -> dict:
        """The scans in the library, by roll, newest first — for the picker. Each says how
        many frames, whether they are in shot order, how many already have a real date,
        and whether it is open here or has been updated before."""
        if self._library is None:
            return {"groups": [], "message": self._library_error}
        try:
            groups = group_scans(self._library.scans())
        except LibraryUnavailable as exc:
            return {"groups": [], "message": str(exc)}
        with self._lock:
            self._found = {g.key: g for g in groups}
            open_now = self._scan_uuids()
        out = []
        for group in reversed(groups):
            memory = self._store.roll(IN_PHOTOS + group.key)
            out.append({
                "key": group.key,
                "name": self._group_name(group),
                "count": len(group.photos),
                "ordered": group.ordered or len(group.photos) == 1,
                "dated": sum(p.dated for p in group.photos),
                "updated": sum(1 for n in (memory.get("imported") or {}).values()
                               if isinstance(n, dict) and n.get("album")),
                "open": any(p.uuid in open_now for p in group.photos),
                "thumbs": [self._server.url_for(p.picture) for p in group.photos[:8] if p.picture],
            })
        return {"groups": out, "message": ""}

    @_locked
    def add_scans(self, keys: list[str]) -> dict:
        """Open rolls of scans from the picker. Nothing is copied: a roll in Photos is its
        scans' UUIDs. Scans someone has already dated start where they are, so a roll
        dated by hand in Photos is a roll to check rather than one to do again."""
        if self._mode != "library":
            self.set_mode("library")
        open_now = self._scan_uuids()
        last = self._store.last()
        problems = []
        for key in keys or []:
            group = self._found.get(str(key))
            if group is None or any(p.uuid in open_now for p in group.photos):
                continue
            ordered = group.ordered or len(group.photos) == 1
            roll = Roll(id=self._new_id(), name=self._group_name(group), source=Path("Photos"),
                        folder=Path(), frames=[], gear={k: "" for k in GEAR_FIELDS}, on_file={},
                        scanner=group.scanner, scans=[self._scan(p) for p in group.photos],
                        ordered=ordered, checked=True, origin=IN_PHOTOS + group.key)
            saved = self._store.roll(roll.memory)
            if saved:
                self._read_record(roll, saved)
                # Notes from before the camera, lens and ISO were asked for keep only the film.
                gear = saved.get("gear") if isinstance(saved.get("gear"), dict) else saved
                roll.gear = {k: str(gear.get(k) or "") for k in GEAR_FIELDS}
                roll.written = bool(roll.places)
                roll.dirty = True
            else:
                dated = [(k, scan) for k, (scan, photo) in enumerate(zip(roll.scans, group.photos))
                         if photo.dated and scan.when]
                for k, scan in dated:
                    roll.places[k] = Place(scan.when, zone=scan.zone)
                if dated:
                    days = [scan.when.date() for _, scan in dated]
                    roll.start, roll.end = min(days), max(days)
                zones = Counter(scan.zone for _, scan in dated if scan.zone)
                self._set_zone(roll, zones.most_common(1)[0][0] if zones else
                               next((r.zone for r in reversed(self._rolls) if r.zone), last["zone"]))
                roll.gear = dict(last["gear"])
                roll.dirty = True
            self._rolls.append(roll)
            open_now.update(scan.uuid for scan in roll.scans)
            self._counts = {}           # counts leave the open scans out
            self._remember(roll)
            for scan in roll.scans:
                if scan.picture:
                    self._warmers.submit(thumbnail, scan.picture)
        self._remember()
        return self.state(problems)

    def _roll(self, roll_id: str) -> Roll | None:
        return next((r for r in self._rolls if r.id == roll_id), None)

    def _frame(self, frame_id: str) -> tuple[Roll | None, int]:
        roll_id, _, index = str(frame_id).partition(".")
        roll = self._roll(roll_id)
        try:
            index = int(index)
        except ValueError:
            return None, -1
        return (roll, index) if roll and 0 <= index < roll.size else (None, -1)

    @_locked
    def set_field(self, roll_id: str, name: str, value: str) -> dict:
        """One field of one roll: camera, lens, film, iso, zone, start or end."""
        roll = self._roll(roll_id)
        if roll is None:
            return self.state()
        value = str(value or "").strip()
        if name in GEAR_FIELDS:
            roll.gear[name] = value
        elif name == "zone":
            before = roll.zone
            self._set_zone(roll, value)
            roll.dirty = roll.dirty or roll.zone != before
        elif name in ("start", "end"):
            day = _parse_day(value)
            setattr(roll, name, day)
            roll.dirty = True
            # A roll's first date is usually typed first: give the end the same day to
            # start from, rather than an error, and likewise the other way round.
            if day and name == "start" and (roll.end is None or roll.end < day):
                roll.end = day
            if day and name == "end" and (roll.start is None or roll.start > day):
                roll.start = day
        self._remember(roll)
        return self.state()

    @_locked
    def copy_to_all(self, roll_id: str) -> dict:
        """This roll's camera, lens, film, ISO and zone onto every other roll — the usual
        case is one camera and one trip. Dates aren't copied: rolls are shot one after
        another, so each has its own."""
        roll = self._roll(roll_id)
        if roll is None:
            return self.state()
        for other in self._rolls:
            if other is not roll:
                other.gear = dict(roll.gear)
                other.dirty = other.dirty or other.zone != roll.zone
                other.zone_text, other.zone = roll.zone_text, roll.zone
                self._remember(other)
        return self.state()

    def _errors(self, roll: Roll) -> dict[str, str]:
        errors = {}
        if not roll.zone_text:
            errors["zone"] = "Needed"
        elif not roll.zone:
            errors["zone"] = "Not a time zone — try Europe/Rome, or +02:00"
        if roll.start is None:
            errors["start"] = "Needed"
        if roll.end is None:
            errors["end"] = "Needed"
        iso = roll.gear.get("iso", "")
        if iso and not (iso.isdigit() and int(iso) > 0):
            errors["iso"] = "A whole number"
        return errors

    def _missing(self) -> str:
        """What stands between the Rolls step and the next one, in a sentence — or nothing."""
        if not self._rolls:
            return "Add a roll first" if self._mode == "scans" else "Find scans in Photos first"
        for roll in self._rolls:
            errors = self._errors(roll)
            if errors:
                wants = sorted({"a time zone" if k == "zone" else "a whole-number ISO"
                                if k == "iso" else "dates" for k in errors})
                return f"“{roll.name}” needs {' and '.join(wants)}"
        return ""

    def _library_count(self, start: date | None, end: date | None) -> int | None:
        """How many library photos fall between two dates — a check that the dates you
        typed are the trip you meant, before you are on the next screen finding out."""
        if (self._library is None or start is None or end is None or end < start
                or end - start > LONGEST_ROLL):
            return None
        key = (start, end)
        if key not in self._counts:
            try:
                self._counts[key] = len(self._library.moments(
                    datetime.combine(start, time.min), datetime.combine(end, time.max),
                    exclude=self._scan_uuids()))
            except LibraryUnavailable:
                return None
        return self._counts[key]

    def _gear_changed(self, roll: Roll) -> bool:
        """Whether the save has camera details to write into the copies. A roll in Photos
        has none: its gear goes into the fresh copies its scans are replaced with."""
        return not roll.in_photos and any(
            (roll.gear.get(k) or "") != (roll.on_file.get(k) or "") for k in GEAR_FIELDS)

    def _scan_uuids(self) -> set[str]:
        """The scans open in In Photos mode — kept out of the library they are being
        dated against, or each would sit beside itself — and any they replaced that are
        still in the library, because you chose not to delete them."""
        return {uuid for roll in self._rolls for uuid in
                [*(scan.uuid for scan in roll.scans),
                 *(str(n["replaced"]) for n in roll.imported.values() if n.get("replaced"))]}

    def _url(self, path: Path) -> str:
        return f"{self._server.url_for(path)}?v={self._versions.get(path, 0)}"

    def _frame_url(self, roll: Roll, index: int) -> str:
        if roll.in_photos:
            picture = roll.scans[index].picture
            return self._server.url_for(picture) if picture else ""
        return self._url(roll.frames[index])

    # ── which way is up ─────────────────────────────────────────────────────────

    @_locked
    def turn(self, frame_ids: list[str], quarters) -> dict:
        """Turn frames a quarter at a time. Nothing is written until the save — the page
        shows the turn straight away, so a wrong one costs nothing."""
        rotation, problem = _rotation()
        if rotation is None:
            return self.state([problem])
        try:
            quarters = int(quarters)
        except (TypeError, ValueError):
            quarters = 1
        refused = 0
        touched = set()
        for frame_id in frame_ids or []:
            roll, index = self._frame(frame_id)
            if roll is None or roll.in_photos:     # Photos turns its own
                continue
            if roll.frames[index].suffix.lower() not in rotation.TAGGABLE:
                refused += 1
                continue
            roll.turns[index] = (roll.turns.get(index, 0) + quarters) % 4
            # A frame turned by hand is yours: Vision, still working down the roll,
            # mustn't come along afterwards and turn it again.
            self._checking = [(r, k) for r, k in self._checking
                              if not (r is roll and k == index)]
            touched.add(roll.id)
        if touched:
            self._remember()
        return self.state([f"{refused} of those can't hold an orientation tag (PNG) — "
                           "auto_rotate.py can turn their pixels instead."] if refused else [])

    def _queue_checks(self, rolls: list[Roll]) -> None:
        """Ask Vision which way up every frame of these rolls is, on a thread of its own —
        it takes a good part of a second a frame. Frames already turned by hand are left
        alone. Called with the lock held."""
        rotation, problem = _rotation()
        if rotation is None or rotation.VISION_ERROR:
            for roll in rolls:
                roll.checked = True
            if rolls:
                self._check_notes["unavailable"] += 1
            return
        for roll in rolls:
            self._checking += [(roll, k) for k in range(len(roll.frames))
                               if not roll.turns.get(k)
                               and roll.frames[k].suffix.lower() in rotation.TAGGABLE]
            if not any(r is roll for r, _ in self._checking):
                roll.checked = True
        if self._checking and not self._busy:
            # Said now, not when the thread gets going, so the page never sees a gap in
            # which Save could run ahead of the check.
            self._busy = "Checking which way is up…"
        if self._checking and (self._checker is None or not self._checker.is_alive()):
            self._checker = threading.Thread(target=self._check_worker, args=(rotation,),
                                             daemon=True)
            self._checker.start()

    def _check_worker(self, rotation) -> None:
        quarter_of = {v: q for q, v in rotation.QUADRANT_TO_EXIF.items()}
        done = 0
        current: dict[Path, int] = {}
        while True:
            with self._lock:
                if not self._checking:
                    break
                roll, k = self._checking.pop(0)
                left = len(self._checking)
                path = roll.frames[k]
                # One exiftool call for the rest of the roll, rather than one a frame.
                unread = [] if path in current else [roll.frames[j] for r, j in
                                                     [(roll, k), *self._checking] if r is roll]
            done += 1
            self._busy = f"Checking which way is up — {done} of {done + left}…"
            self._push("progress", self._busy)
            try:
                if unread:
                    current.update(rotation.read_orientations(self._exiftool, unread))
                [job] = rotation.analyse([path], current, want_tilt=False)
            except Exception as exc:
                print(f"Vision couldn't look at a frame: {exc}", file=sys.stderr)
                self._check_notes["failed"] += 1
                continue
            with self._lock:
                if any(r is roll for r in self._rolls) and not roll.turns.get(k):
                    if job["call"] == rotation.UPRIGHT:
                        self._check_notes["blind" if "no faces" in job["why"] else "upright"] += 1
                    elif job["confident"]:
                        roll.turns[k] = quarter_of.get(job["call"], 0)
                        self._check_notes["turned"] += 1
                    else:
                        self._check_notes["unsure"] += 1
                if not any(r is roll for r, _ in self._checking):
                    roll.checked = True
                    self._remember()
        with self._lock:
            self._busy = ""
            notes = self._check_notes
            self._check_notes = Counter()
            parts = []
            if notes["turned"]:
                parts.append(f"Vision turned {notes['turned']} frame"
                             f"{'s' if notes['turned'] != 1 else ''} the right way up — "
                             "check them before you save")
            if notes["unsure"]:
                parts.append(f"{notes['unsure']} it wasn't sure about")
            if notes["blind"]:
                parts.append(f"{notes['blind']} had no face or text to judge by")
            if notes["failed"]:
                parts.append(f"{notes['failed']} couldn't be checked — turn them by hand if "
                             "they need it")
            self._remember()
            state = self.state([" · ".join(parts) + "."] if parts else [])
        self._push("applyState", state)

    def _push(self, function: str, value) -> None:
        """Tell the page something it didn't ask for, from a worker thread."""
        try:
            webview.windows[0].evaluate_js(f"window.{function}({json.dumps(value)})")
        except Exception:
            pass        # the window has gone, or isn't up yet; nobody to tell

    # ── saving step 1 ───────────────────────────────────────────────────────────

    @_locked
    def save_setup(self) -> dict:
        """Write the turns and the gear into the copies, and remember the rest.

        One button for the whole first step: turns go in as the EXIF Orientation tag (no
        pixel touched), gear as the same tags the terminal script writes. Rolls whose gear
        already matches the files are left alone."""
        missing = self._missing()
        if missing:
            return {"ok": False, "state": self.state([missing + "."])}
        if self._busy:
            return {"ok": False, "state": self.state([f"{self._busy.rstrip('…')} — a moment."])}

        notes: list[str] = []
        turned = tagged = 0
        turning = [(roll, k) for roll in self._rolls for k, q in roll.turns.items() if q % 4]
        if turning:
            rotation, problem = _rotation()
            if rotation is None:
                return {"ok": False, "state": self.state([problem])}
            paths = [roll.frames[k] for roll, k in turning]
            current = rotation.read_orientations(self._exiftool, paths)
            jobs = [{"path": roll.frames[k], "call": rotation.QUADRANT_TO_EXIF[roll.turns[k] % 4]}
                    for roll, k in turning]
            turned = rotation.write_tags(self._exiftool, jobs, current, preserve_file_dates=False)
            for roll, k in turning:
                self._versions[roll.frames[k]] = self._versions.get(roll.frames[k], 0) + 1
                roll.turns.pop(k, None)
            if turned < len(jobs):
                notes.append(f"{len(jobs) - turned} frame(s) wouldn't take the turn.")

        blocks = []
        for roll in self._rolls:
            if not self._gear_changed(roll):
                continue
            extra, _ = engine.gear_args(**roll.gear)
            # A changed film stock replaces the old keyword rather than joining it — two
            # keywords and nothing could tell which one names the film.
            old_film = (roll.on_file.get("film") or "").strip()
            if old_film and old_film != roll.gear.get("film", "").strip():
                extra = [f"-XMP:Subject-={old_film}", f"-IPTC:Keywords-={old_film}", *extra]
            if extra:
                blocks += [["-overwrite_original", "-P", *extra, str(p)] for p in roll.frames]
            roll.on_file = dict(roll.gear)
        if blocks:
            tagged, failures = engine.exiftool_batch(self._exiftool, blocks)
            engine.report_problems(failures)
            if tagged < len(blocks):
                notes.append(f"{len(blocks) - tagged} frame(s) wouldn't take the camera "
                             "details — see the log.")

        used = next((r for r in self._rolls if any(r.gear.values())), self._rolls[0])
        self._store.save_last(used.gear, self._rolls[-1].zone)
        self._remember()
        result = {"ok": True, "state": self.state(notes)}
        result["written"] = {"turned": turned, "tagged": tagged}
        return result

    # ── step 2: frames ──────────────────────────────────────────────────────────

    def _sequence(self) -> list[Roll]:
        """The rolls in the order they were shot — by the dates you gave them."""
        return sorted(self._rolls, key=lambda r: (r.start or date.max, r.end or date.max,
                                                  engine.natural_key(r.folder), r.name))

    @_locked
    def placement(self) -> dict:
        """Everything the Frames step starts from: every frame in shooting order, with
        where it has been placed, and the stretch of library worth showing."""
        rolls = self._sequence()
        frames, days = [], []
        for roll in rolls:
            days += [d for d in (roll.start, roll.end) if d]
            for k in range(roll.size):
                place = roll.places.get(k) or Place()
                if place.when:
                    days.append(place.when.date())
                frames.append({"id": roll.frame_id(k), "roll": roll.id,
                               "url": self._frame_url(roll, k),
                               "t": _iso(place.when) if place.when else None,
                               "pinned": place.pinned, "locked": place.locked,
                               "zone": place.zone})
        first = min(days) if days else date.today()
        last = max(days) if days else first
        return {
            "frames": frames,
            "rolls": [{"id": r.id, "name": r.name, "zone": r.zone, "count": r.size,
                       "ordered": r.ordered,
                       "start": r.start.isoformat() if r.start else "",
                       "end": r.end.isoformat() if r.end else ""} for r in rolls],
            "mode": self._mode,
            # A day either side: the frame you are placing was often shot the evening
            # before the first phone photo of the trip.
            "range": {"start": (first - timedelta(days=1)).isoformat(),
                      "end": (last + timedelta(days=1)).isoformat()},
        }

    def library(self, start: str, end: str) -> dict:
        """Every library photo between two dates, in time order, each with the zone Photos
        has it in — those kept only in iCloud too, drawn from Photos' own thumbnail table.
        All of them, so where a frame sits among them is where it will sit in Photos."""
        if self._library is None:
            return {"photos": [], "message": self._library_error}
        first, last = _parse_day(start), _parse_day(end)
        if first is None or last is None:
            return {"photos": [], "message": "No dates to show."}
        with self._lock:
            leave_out = self._scan_uuids()
        try:
            found = self._library.between(datetime.combine(first, time.min),
                                          datetime.combine(last, time.max),
                                          limit=MOST_LIBRARY_PHOTOS + len(leave_out))
        except LibraryUnavailable as exc:
            return {"photos": [], "message": str(exc)}
        shown = sorted((p for p in found if p.uuid not in leave_out), key=lambda p: p.when)
        notes = []
        if len(shown) >= MOST_LIBRARY_PHOTOS:
            notes.append(f"Showing the first {MOST_LIBRARY_PHOTOS:,} photos — the rolls' "
                         "dates, or frames placed far from them, span a long time.")
            shown = shown[:MOST_LIBRARY_PHOTOS]
        if self._library.stale:
            notes.append("Read from Photos' last saved copy — recent changes may not show.")
        # Photos kept only in iCloud have no file here: use one fetched from Photos if it has
        # landed, else ask for it (in the background) and show Photos' thumbnail meanwhile.
        pictures, wanted = {}, []
        for p in shown:
            if p.thumb is None and p.original is None:
                fetched = self._fetched_picture(p.uuid)
                if fetched:
                    pictures[p.uuid] = fetched
                elif p.uuid not in self._fetch_failed:
                    wanted.append(p.uuid)
        self._want_from_icloud(wanted)
        if wanted:
            notes.append(f"Fetching {len(wanted):,} photo{'s' if len(wanted) != 1 else ''} "
                         "from iCloud at full size — they sharpen as they arrive.")
        return {
            "photos": [{"t": _iso(p.when),
                        "url": self._picture_url(pictures.get(p.uuid) or p.picture, p.slot),
                        "fav": p.favorite, "id": p.uuid, "o": p.zone_offset, "cam": p.camera,
                        "z": timeline.library_zone(p.zone_name, p.zone_offset)} for p in shown],
            "message": " ".join(notes),
            "pending": len(wanted),
        }

    def _picture_url(self, picture, slot) -> str:
        """The URL for a photo's picture; "" if Photos has none at all. The table slot is the
        fallback when the picture is a file that won't render."""
        if picture is None:
            return ""
        return self._server.url_for(picture, fallback=None if picture is slot else slot)

    def _fetched_picture(self, uuid: str) -> Path | None:
        """The full-size original Photos has written out for a photo kept in iCloud, if any."""
        folder = self._fetch_dir / uuid
        if not folder.is_dir():
            return None
        for entry in sorted(folder.iterdir()):
            if entry.is_file() and entry.stat().st_size:
                return entry
        return None

    def _want_from_icloud(self, uuids: list[str]) -> None:
        """Queue a background fetch for those not already queued or given up on."""
        with self._fetch_lock:
            new = [u for u in uuids if u not in self._fetch_queued and u not in self._fetch_failed]
            self._fetch_queued.update(new)
        if new:
            self._fetcher.submit(self._fetch_from_icloud, new)

    def _fetch_from_icloud(self, uuids: list[str]) -> None:
        """Have Photos write out the originals of these, ICLOUD_BATCH at a time, into a folder
        each. Photos downloads them from iCloud first, which is slow, so the page is told
        to ask again rather than being held up."""
        for start in range(0, len(uuids), ICLOUD_BATCH):
            batch = uuids[start:start + ICLOUD_BATCH]
            folders = {uuid: self._fetch_dir / uuid for uuid in batch}
            for folder in folders.values():
                folder.mkdir(parents=True, exist_ok=True)
            try:
                photos_app.export_originals(folders)
            except Exception as exc:       # Photos refused, or AppleScript timed out
                print(f"Couldn't fetch {len(batch)} photos from iCloud: {exc}", file=sys.stderr)
            with self._fetch_lock:
                for uuid in batch:
                    self._fetch_queued.discard(uuid)
                    if self._fetched_picture(uuid) is None:
                        self._fetch_failed.add(uuid)

    def _take_places(self, places: dict | None) -> None:
        """Adopt the page's placements: {frame id: [iso | null, pinned, locked, zone] |
        null} for every frame it knows. None means keep what is already here."""
        if places is None:
            return
        touched = set()
        for frame_id, raw in places.items():
            roll, index = self._frame(frame_id)
            if roll is None:
                continue
            place = Place.read(raw)
            old = roll.places.get(index)
            if place:
                roll.places[index] = place
            else:
                roll.places.pop(index, None)
            if (old.record() if old else None) != (place.record() if place else None):
                if not old or not place or old.when != place.when or old.zone != place.zone:
                    roll.dirty = True
                touched.add(roll.id)
        for roll in self._rolls:
            if roll.id in touched:
                self._remember(roll)

    @_locked
    def save_places(self, places: dict) -> dict:
        """Remember where the frames are — called as you go, so closing loses nothing."""
        self._take_places(places)
        return {"ok": True}

    @_locked
    def write_dates(self, places: dict | None = None) -> dict:
        """Write a date into every frame: where you placed it, or — for the frames you
        didn't — spread between the placed frames either side of it, within the roll's
        dates. Each in its zone, no two on the same second, and the Finder's dates to
        match. The page asks first.

        A roll in Photos has no files: its dates are settled here, in Film's notes, and
        go to Photos on the third step. One that has lost its shot order can't be spread —
        there is no telling which frames an unplaced one sat between — so only the frames
        you placed are given dates, and the rest keep the ones they have."""
        self._take_places(places)
        rolls = self._sequence()
        missing = [r.name for r in rolls if not r.zone or not r.start or not r.end]
        if missing:
            return {"ok": False, "problems": [f"“{missing[0]}” needs its time zone and dates "
                                              "— go back to Rolls."]}
        owners: list[tuple[Roll, int]] = []
        wanted: list[datetime] = []
        zones: list[str] = []
        for roll in rolls:
            times = [roll.places[k].when if k in roll.places else None
                     for k in range(roll.size)]
            zoned = roll.zones()
            if roll.ordered:
                times = timeline.fill_unplaced(times, timeline.noon(roll.start),
                                               timeline.noon(roll.end))
            for k, when in enumerate(times):
                if when is not None:
                    owners.append((roll, k))
                    wanted.append(when)
                    zones.append(zoned[k])
        final = timeline.separate_seconds(wanted)

        blocks = []
        for (roll, k), when, zone in zip(owners, final, zones):
            if roll.in_photos:
                continue
            # The Finder's dates always follow: a folder of scans that sorts by the day it
            # was scanned is the confusion this whole app exists to undo.
            blocks.append(engine.date_block(roll.frames[k], when, True,
                                            offset=timeline.zone_offset(zone, when)))
        updated, failures = engine.exiftool_batch(self._exiftool, blocks) if blocks else (0, [])
        engine.report_problems(failures)

        # What was written is where the frames now are — the unplaced ones included, so
        # the page can show where the spread put them, and the next session finds them.
        for (roll, k), when in zip(owners, final):
            old = roll.places.get(k) or Place()
            roll.places[k] = Place(when, old.pinned, old.locked, old.zone)
        for roll in rolls:
            roll.dirty = False
            roll.written = True
            self._remember(roll)
        settled = sum(1 for roll, _ in owners if roll.in_photos)
        return {
            "ok": updated == len(blocks),
            "written": {"updated": updated + settled, "total": len(blocks) + settled},
            # exiftool's own lines name files; the window doesn't. They are in the log.
            "problems": [f"exiftool reported {len(failures)} problem(s) — see the log."]
                        if failures else [],
            "places": {roll.frame_id(k): place.record()
                       for roll in rolls for k, place in roll.places.items()},
        }

    def change_library_zone(self, uuids: list[str], zone: str, keep_clock: bool) -> dict:
        """Put library photos in another time zone, through Photos. The page reads the
        library again afterwards to show where they landed."""
        parsed = timeline.parse_zone(str(zone or ""))
        if not parsed:
            return {"ok": False, "problems": ["That isn't a time zone — try Europe/Rome, "
                                              "or +02:00."]}
        uuids = [str(u) for u in uuids or [] if u]
        if not uuids:
            return {"ok": False, "problems": ["No photos to change."]}
        with self._lock:
            if self._busy:
                return {"ok": False, "problems": [f"{self._busy.rstrip('…')} — a moment."]}
            self._busy = f"Putting {len(uuids)} library photo{'s' if len(uuids) != 1 else ''} in {parsed}…"
        try:
            photos_app.set_zone(uuids, parsed, bool(keep_clock))
            missed = self._not_in_zone(uuids, parsed)
        except (photos_app.PhotosRefused, LibraryUnavailable) as exc:
            return {"ok": False, "problems": [str(exc)]}
        finally:
            with self._lock:
                self._busy = ""
        if missed:
            return {"ok": False, "changed": len(uuids) - missed, "problems": [
                f"{missed} of {len(uuids)} didn't change. The log says why."
                if len(uuids) > 1 else "It didn't change. The log says why."]}
        return {"ok": True, "zone": parsed}

    def _not_in_zone(self, uuids: list[str], zone: str) -> int:
        """How many of these the library doesn't have in a zone they were just put in.
        Photos writes a change a beat after it says it has, so it gets a few seconds."""
        if self._library is None:
            return 0
        for attempt in range(10):
            clock.sleep(1.0)
            found = self._library.photos(uuids)
            missed = sum(1 for p in found.values()
                         if p.zone_offset != timeline.offset_at(
                             zone, p.when - timedelta(seconds=p.zone_offset or 0)))
            if not missed:
                break
        return missed

    # ── step 3: import ──────────────────────────────────────────────────────────

    @_locked
    def imports(self) -> dict:
        """Every frame in shooting order, with the date it was written with and the album
        it has gone to, if it has."""
        rolls = self._sequence()
        frames = []
        for roll in rolls:
            zones = roll.zones()
            for k in range(roll.size):
                place = roll.places.get(k)
                note = roll.imported.get(k) or {}
                album = str(note.get("album", ""))
                # A scan replaced before its roll's gear changed carries the old gear, so
                # it isn't done.
                if roll.in_photos and note.get("gear") != roll.gear:
                    album = ""
                frames.append({"id": roll.frame_id(k), "roll": roll.id,
                               "url": self._frame_url(roll, k),
                               "t": _iso(place.when) if place and place.when else None,
                               "zone": zones[k], "album": album})
        return {
            "frames": frames,
            "rolls": [{"id": r.id, "name": r.name, "count": r.size, "ordered": r.ordered,
                       "gear": _summary(r.gear),
                       "dirty": r.dirty, "written": r.written} for r in rolls],
            "mode": self._mode,
            "album": ADJUSTED_ALBUM,
            "busy": self._busy,
        }

    def albums(self) -> dict:
        """Your albums, newest first, and your folders — read from the library itself, so
        it's instant and Photos isn't disturbed."""
        if self._library is None:
            return {"albums": [], "folders": [], "message": self._library_error}
        try:
            albums, folders = self._library.albums()
        except LibraryUnavailable as exc:
            return {"albums": [], "folders": [], "message": str(exc)}
        return {
            "albums": [{"id": a.uuid, "title": a.title, "path": a.path, "count": a.count}
                       for a in albums],
            "folders": [{"id": f.uuid, "path": f.path} for f in folders],
            "message": "",
        }

    def make_in_photos(self, kind: str, name: str, parent: str = "") -> dict:
        """Make an album or a folder in Photos now, at the top level or in the folder whose
        UUID is given. Answers with its UUID and the lists as they then are. One already
        there by that name is used as it is."""
        kind = "folder" if kind == "folder" else "album"
        name, parent = str(name or "").strip(), str(parent or "")
        if not name:
            return {"ok": False, "problems": [f"Give the {kind} a name."]}
        if self._library is None:
            return {"ok": False, "problems": [self._library_error]}
        with self._lock:
            if self._busy:
                return {"ok": False, "problems": [f"{self._busy.rstrip('…')} — a moment."]}
            self._busy = f"Making the {kind}…"
        try:
            albums, folders = self._library.albums()
            inside = next((f for f in folders if f.uuid == parent), None)
            if parent and inside is None:
                return {"ok": False, "problems": ["That folder has gone from Photos."]}
            path = f"{inside.path}/{name}" if inside else name
            there = folders if kind == "folder" else albums
            found = next((a for a in there if a.path.lower() == path.lower()), None)
            made = found.uuid if found else photos_app.make(kind, name, parent)
            # Photos writes it to the library a beat after it says it has.
            for _ in range(16):
                if any(a.uuid == made for group in self._library.albums() for a in group):
                    break
                clock.sleep(0.5)
            else:
                return {"ok": False, "problems": [f"Photos hasn't listed the new {kind} yet. "
                                                  "Refresh the list in a moment."]}
        except (photos_app.PhotosRefused, LibraryUnavailable) as exc:
            return {"ok": False, "problems": [str(exc)]}
        finally:
            with self._lock:
                self._busy = ""
        return {"ok": True, "id": made, "existed": bool(found), **self.albums()}

    def _album_for(self, choice: dict) -> tuple[str, str]:
        """The album to import into, as (UUID, path) — made, with any folders it is to sit
        in, if it doesn't exist yet."""
        if choice.get("none"):
            return "", NO_ALBUM
        if choice.get("id"):
            return str(choice["id"]), str(choice.get("path") or "")
        wanted = [part.strip() for part in str(choice.get("new") or "").split("/") if part.strip()]
        if not wanted:
            raise photos_app.PhotosRefused("Give the new album a name.")
        albums, folders = self._library.albums() if self._library else ([], [])
        path = "/".join(wanted)
        existing = next((a for a in albums if a.path.lower() == path.lower()), None)
        if existing:
            return existing.uuid, existing.path
        known = {f.path.lower(): f.uuid for f in folders}
        known.update(self._made_folders)
        parent = ""
        for depth in range(1, len(wanted)):
            here = "/".join(wanted[:depth])
            if here.lower() in known:
                parent = known[here.lower()]
                continue
            parent = photos_app.make("folder", wanted[depth - 1], parent)
            self._made_folders[here.lower()] = parent
        return photos_app.make("album", wanted[-1], parent), path

    def import_frames(self, frame_ids: list[str], choice: dict) -> dict:
        """Send frames to Photos, into an album or none, in shooting order. Their rolls' dates must be
        written first — the page offers to — so Photos files them where they belong."""
        with self._lock:
            chosen = []
            for frame_id in frame_ids or []:
                roll, k = self._frame(frame_id)
                if roll is not None:
                    chosen.append((roll, k))
            if not chosen:
                return {"ok": False, "problems": ["Pick some frames first."]}
            stale = sorted({roll.name for roll, _ in chosen if roll.dirty or not roll.written})
            if stale:
                return {"ok": False, "needsWrite": stale}
            if self._busy:
                return {"ok": False, "problems": [f"{self._busy.rstrip('…')} — a moment."]}
            order = {roll.id: n for n, roll in enumerate(self._sequence())}
            chosen.sort(key=lambda rk: (order[rk[0].id], rk[1]))
            files = [roll.frames[k] for roll, k in chosen]
            self._busy = "Importing into Photos…"
        try:
            uuid, path = self._album_for(choice or {})
            into = f"“{path}”" if uuid else path
            self._push("progress", f"Importing into {into}…")
            taken = photos_app.import_into(
                uuid, files, progress=lambda done, total: self._push(
                    "progress", f"Importing into {into} — {done} of {total}…"))
        except photos_app.PhotosRefused as exc:
            return {"ok": False, "problems": [str(exc)]}
        finally:
            with self._lock:
                self._busy = ""
        with self._lock:
            stamp = datetime.now().isoformat(timespec="seconds")
            for roll, k in chosen:
                roll.imported[k] = {"album": path, "at": stamp}
            self._remember()
            return {"ok": True, "taken": taken, "total": len(files), "album": path,
                    "imports": self.imports()}

    def update_photos(self, frame_ids: list[str]) -> dict:
        """In Photos mode's last step: replace scans in the library with copies that carry
        their camera, lens, ISO, date and zone in the file. Photos reads a camera from a
        file when it is imported and never again, so this is the only way it shows one.

        Each scan's original is copied out of the library — or, if it is only in iCloud,
        exported by Photos — and stamped by exiftool the way Folders mode stamps its
        copies, then imported into Utility/Adjusted Film. The new copy is given back what
        Photos held about the old one: its albums, favourite, keywords, title, caption,
        location and any turn made in Photos, and the film as a keyword. Other edits and
        named people don't come across; the original is what goes back in.

        Every new copy is read back from the library, and only one that checks out has
        its old one deleted — Photos asks first, and keeps them in Recently Deleted.
        Scans already replaced, with nothing changed since, are left alone."""
        with self._lock:
            chosen = [(roll, k) for roll, k in map(self._frame, frame_ids or [])
                      if roll is not None and roll.in_photos]
            if not chosen:
                return {"ok": False, "problems": ["Pick some scans first."]}
            stale = sorted({roll.name for roll, _ in chosen if roll.dirty or not roll.written})
            if stale:
                return {"ok": False, "needsWrite": stale}
            if self._busy:
                return {"ok": False, "problems": [f"{self._busy.rstrip('…')} — a moment."]}
            if self._library is None:
                return {"ok": False, "problems": [self._library_error]}
            jobs = []
            for roll, k in chosen:
                scan, place, zones = roll.scans[k], roll.places.get(k), roll.zones()
                # A scan nobody placed, in a roll that lost its order, keeps its date.
                when, zone = ((place.when, zones[k]) if place and place.when
                              else (scan.when, scan.zone or zones[k]))
                note = roll.imported.get(k) or {}
                old_film = str((note.get("gear") or {}).get("film") or "").strip()
                film = (roll.gear.get("film") or "").strip()
                jobs.append({"roll": roll, "k": k, "uuid": scan.uuid, "when": when, "zone": zone,
                             "gear": dict(roll.gear), "film": film, "note": note,
                             "stale": old_film if old_film and old_film != film else ""})
            self._busy = "Updating Photos…"
        workspace = self._store.rolls_dir / f"replacing-{os.getpid()}-{clock.time_ns()}"
        problems: list[str] = []
        try:
            outcome = self._replace(jobs, workspace, problems)
        except (photos_app.PhotosRefused, LibraryUnavailable, OSError) as exc:
            return {"ok": False, "problems": [str(exc)]}
        finally:
            self._store.discard_roll_folder(workspace)
            with self._lock:
                self._busy = ""

        with self._lock:
            stamp = datetime.now().isoformat(timespec="seconds")
            for job, photo in outcome["replaced"]:
                roll, k = job["roll"], job["k"]
                old = roll.scans[k]
                roll.scans[k] = Scan(photo.uuid, photo.picture or old.picture,
                                     photo.when.replace(microsecond=0),
                                     timeline.library_zone(photo.zone_name, photo.zone_offset))
                roll.imported[k] = {"album": ADJUSTED_ALBUM, "at": stamp, "gear": job["gear"],
                                    "replaced": job["uuid"],
                                    **({"kept": True} if job["uuid"] in outcome["kept"] else {})}
            self._counts = {}
            for roll in {job["roll"] for job in jobs}:
                self._remember(roll)
            self._remember()
            return {"ok": True, "total": len(jobs), "replaced": len(outcome["replaced"]),
                    "skipped": outcome["skipped"], "wrong": outcome["wrong"],
                    "deleted": outcome["deleted"],
                    "kept": REPLACED_ALBUM if outcome["kept"] else "",
                    "problems": problems + outcome["problems"],
                    "album": ADJUSTED_ALBUM, "imports": self.imports()}

    def _replace(self, jobs: list[dict], workspace: Path, problems: list[str]) -> dict:
        """update_photos' work, outside the lock: copy out, stamp, import, restore, check,
        delete. Returns what became of each job."""
        library = self._library
        now = library.photos([job["uuid"] for job in jobs])
        todo = [job for job in jobs if not (
            job["note"].get("album") and job["note"].get("gear") == job["gear"]
            and _agrees(now.get(job["uuid"]), job["when"], job["zone"]))]
        outcome = {"replaced": [], "skipped": len(jobs) - len(todo), "wrong": 0, "deleted": 0,
                   "kept": set(), "problems": []}
        missing = [job for job in todo if job["when"] is None or job["uuid"] not in now]
        if missing:
            problems.append(f"{plural(len(missing), 'scan')} had no date or had gone from "
                            "the library, and weren't replaced.")
        todo = [job for job in todo if job not in missing]
        if not todo:
            return outcome
        carried = library.carried([job["uuid"] for job in todo])

        # 1. The originals, out of the library: a clone of each on this Mac's disk, and
        # Photos' own export of any kept only in iCloud. Each in a folder of its own,
        # under the name it arrived with, which is the name it goes back in with.
        self._push("progress", f"Copying {plural(len(todo), 'original')} out of Photos…")
        absent: dict[str, Path] = {}
        for job in todo:
            folder = workspace / job["uuid"]
            folder.mkdir(parents=True)
            source = carried[job["uuid"]].original
            if source:
                clone_or_copy(source, folder / (carried[job["uuid"]].name or source.name))
            else:
                absent[job["uuid"]] = folder
        if absent:
            self._push("progress", f"Downloading {plural(len(absent), 'original')} from iCloud…")
            photos_app.export_originals(absent)
        for job in todo:
            found = [f for f in (workspace / job["uuid"]).iterdir() if f.is_file()]
            job["file"] = found[0] if len(found) == 1 else None
        lost = [job for job in todo if job["file"] is None]
        if lost:
            problems.append(f"Photos didn't give up the originals of {plural(len(lost), 'scan')}, "
                            "so they weren't replaced.")
        todo = [job for job in todo if job not in lost]

        # 2. Stamped as Folders mode stamps its copies: date and zone, camera, lens and
        # ISO, the film as a keyword — and a turn made in Photos, since the edit that
        # turned it isn't coming along.
        self._push("progress", f"Writing the camera and dates into {plural(len(todo), 'scan')}…")
        blocks = []
        for job in todo:
            extra = [f"-XMP:Subject-={job['stale']}", f"-IPTC:Keywords-={job['stale']}"] if job["stale"] else []
            extra += engine.gear_args(**job["gear"])[0]
            extra += _turn_args(job["file"], carried[job["uuid"]].orientation)
            blocks.append(engine.date_block(job["file"], job["when"], True, extra,
                                            offset=timeline.zone_offset(job["zone"], job["when"])))
        _, failures = engine.exiftool_batch(self._exiftool, blocks)
        engine.report_problems(failures)
        written = read_files(self._exiftool, [job["file"] for job in todo])
        unstamped = [job for job in todo if _dated(written.get(job["file"], {}))
                     != (job["when"], timeline.zone_offset(job["zone"], job["when"]))]
        if unstamped:
            problems.append(f"exiftool couldn't write into {plural(len(unstamped), 'scan')}, "
                            "so they weren't replaced — see the log.")
        todo = [job for job in todo if job not in unstamped]
        if not todo:
            return outcome

        # 3. Into Photos. Whatever was taken before a refusal is carried on with.
        album, path = self._album_for({"new": ADJUSTED_ALBUM})
        taken: dict[Path, str] = {}
        try:
            photos_app.import_files(album, [job["file"] for job in todo], progress=lambda done, total:
                                    self._push("progress", f"Importing into Photos — {done} of {total}…"),
                                    taken=taken)
        except photos_app.PhotosRefused as exc:
            problems.append(str(exc))
        for job in todo:
            job["new"] = taken.get(job["file"])
        todo = [job for job in todo if job["new"]]
        if not todo:
            return outcome

        # 4. What Photos held about the old ones. If any of it is refused, nothing is
        # deleted: the new copies stay in Utility/Adjusted Film beside the old ones.
        self._push("progress", "Bringing over albums, favourites and keywords…")
        try:
            by_album: dict[str, list[str]] = {}
            by_words: dict[tuple[tuple[str, ...], str], list[str]] = {}
            for job in todo:
                was = carried[job["uuid"]]
                for old_album in was.albums:
                    by_album.setdefault(old_album, []).append(job["new"])
                words = [w for w in was.keywords if w != job["stale"]]
                if job["film"] and job["film"] not in words:
                    words.append(job["film"])
                if words or job["stale"]:
                    by_words.setdefault((tuple(words), job["stale"]), []).append(job["new"])
            for old_album, members in by_album.items():
                photos_app.add_to_album(old_album, members)
            for (words, drop), members in by_words.items():
                photos_app.set_keywords(members, list(words), [drop] if drop else [])
            photos_app.restore([{"uuid": job["new"], "favorite": carried[job["uuid"]].favorite,
                                 "title": carried[job["uuid"]].title,
                                 "caption": carried[job["uuid"]].caption,
                                 "location": carried[job["uuid"]].location} for job in todo])
        except photos_app.PhotosRefused as exc:
            copies = f"{len(todo)} new cop{'y' if len(todo) == 1 else 'ies'}"
            outcome["problems"].append(f"{exc} {copies} went into “{path}”, but nothing was "
                                       "deleted — remove the new copies there, then update again.")
            return outcome

        # 5. Read back: each new copy must have its date, zone and camera before its old
        # one goes. Photos fills in what it read from a file a moment after the import.
        self._push("progress", "Checking the new copies…")
        after: dict = {}
        for _ in range(10):
            clock.sleep(1.0)
            after = library.photos([job["new"] for job in todo])
            if all(_checks_out(after.get(job["new"]), job) for job in todo):
                break
        good = [job for job in todo if _checks_out(after.get(job["new"]), job)]
        outcome["wrong"] = len(todo) - len(good)
        outcome["replaced"] = [(job, after[job["new"]]) for job in good]

        # 6. The old ones, deleted — Photos asks first. If it can't, or you say no, they
        # are gathered into one album to be deleted by hand.
        old = [job["uuid"] for job in good]
        if old:
            self._push("progress", "Photos is asking whether to delete the old copies…")
            try:
                outcome["deleted"] = photos_app.delete(old)
            except photos_app.PhotosRefused as exc:
                outcome["problems"].append(str(exc))
                outcome["kept"] = set(old)
                try:
                    kept_album, _ = self._album_for({"new": REPLACED_ALBUM})
                    photos_app.add_to_album(kept_album, old)
                except photos_app.PhotosRefused as again:
                    outcome["problems"].append(str(again))
        return outcome

    # ── state for the Rolls step ────────────────────────────────────────────────

    @_locked
    def state(self, problems: list[str] | None = None) -> dict:
        rolls = []
        for roll in self._rolls:
            errors = self._errors(roll)
            rolls.append({
                "id": roll.id,
                "name": roll.name,
                "gear": dict(roll.gear),
                "scanner": roll.scanner,
                "zone": roll.zone_text,
                "start": roll.start.isoformat() if roll.start else "",
                "end": roll.end.isoformat() if roll.end else "",
                "errors": errors,
                "library": self._library_count(roll.start, roll.end),
                "days": (roll.end - roll.start).days + 1 if roll.start and roll.end else 0,
                "placed": sum(1 for p in roll.places.values() if p.when),
                "imported": sum(1 for n in roll.imported.values() if n.get("album")),
                "checking": any(r is roll for r, _ in self._checking),
                "gearChanged": self._gear_changed(roll),
                "gearShown": engine.gear_args(**roll.gear)[1] if self._gear_changed(roll) else [],
                "inPhotos": roll.in_photos,
                "ordered": roll.ordered,
                "frames": [{"id": roll.frame_id(k), "url": self._frame_url(roll, k),
                            "turn": roll.turns.get(k, 0) % 4}
                           for k in range(roll.size)],
            })
        missing = self._missing()
        notes = list(problems or [])
        if self._opening_notes:
            notes = self._opening_notes + notes
            self._opening_notes = []
        return {
            "rolls": rolls,
            "mode": self._mode,
            "ready": not missing,
            "missing": missing,
            "busy": self._busy,
            "macZone": timeline.mac_zone(),
            "libraryError": self._library_error,
            "problems": notes,
        }

    def zones(self) -> list[str]:
        return timeline.ZONE_NAMES

    def open_feedback(self) -> None:
        """Open the feedback form in the browser. Only the version of Film and of macOS
        go along, in the address — no paths, file names or log lines — so the form can
        say what it was filed from without anyone having to look it up."""
        import platform
        import urllib.parse
        import webbrowser
        query = urllib.parse.urlencode({"v": VERSION, "os": platform.mac_ver()[0]})
        webbrowser.open(f"{FEEDBACK_URL}?{query}")


def _summary(gear: dict[str, str]) -> list[str]:
    """A roll's camera, lens, film and ISO, to show in a line."""
    words = [(gear.get(k) or "").strip() for k in ("camera", "lens", "film")]
    iso = (gear.get("iso") or "").strip()
    if iso.isdigit() and int(iso) > 0:
        words.append(f"ISO {iso}")
    return [w for w in words if w]


# EXIF's orientations as the clockwise turn they ask for.
TURN_DEGREES = {1: 0, 6: 90, 3: 180, 8: 270}


def _turn_args(path: Path, orientation: int) -> list[str]:
    """exiftool arguments that show a file at the orientation Photos showed it at. A HEIC
    keeps its turn in a box of its own, which is all macOS reads; anything else takes the
    EXIF tag."""
    if orientation not in TURN_DEGREES:
        return []
    if path.suffix.lower() in (".heic", ".heif"):
        return [f"-Rotation={TURN_DEGREES[orientation]}"]
    return [f"-Orientation#={orientation}"]


def _checks_out(photo, job: dict) -> bool:
    """Whether a new copy in the library has the date, zone and camera it was given."""
    if photo is None or not _agrees(photo, job["when"], job["zone"]):
        return False
    camera = (job["gear"].get("camera") or "").strip()
    return not camera or photo.camera == camera.split(None, 1)[-1]


def _agrees(photo, when: datetime, zone: str) -> bool:
    """Whether a library photo already has this date, in this zone, to the second."""
    if photo is None or photo.zone_offset is None:
        return False
    offset = timeline.zone_offset(zone, when)
    sign = -1 if offset[0] == "-" else 1
    seconds = sign * (int(offset[1:3]) * 3600 + int(offset[4:6]) * 60)
    return photo.when.replace(microsecond=0) == when and int(photo.zone_offset) == seconds


def _number(roll_id: str) -> int:
    try:
        return int(str(roll_id).lstrip("r"))
    except ValueError:
        return 0


def _on_drop(api: Api, window: webview.Window):
    """A Finder drop. pywebview hands the real path back on `pywebviewFullPath`; a dropped
    folder doesn't always match, so any paths its drag delegate captured are swept up too."""
    def handler(event):
        paths = [file["pywebviewFullPath"]
                 for file in (event.get("dataTransfer") or {}).get("files", [])
                 if file.get("pywebviewFullPath")]
        try:
            from webview.dom import _dnd_state
            leftovers = [path for _, path in _dnd_state["paths"]]
            _dnd_state["paths"].clear()
            paths += [p for p in leftovers if p not in paths]
        except Exception:
            pass  # private structure; if it moves, the folder button still works
        if paths:
            window.evaluate_js(f"window.rollsDropped({json.dumps(api.add_paths(paths))})")
    return handler


def _alert(message: str) -> None:
    """Complain where a Dock launch can see it — there is no terminal to print to."""
    script = f'display alert "Film" message {json.dumps(message)} as critical'
    subprocess.run(["osascript", "-e", script], capture_output=True)


def _log_to_file() -> None:
    """Opened from the Dock there is no terminal, and exiftool's complaints are worth
    keeping — so everything printed lands in ~/Library/Logs/Film.log. (The source-built
    app's launcher does the same in C; the packaged app has no such launcher.)"""
    try:
        path = Path.home() / "Library" / "Logs" / "Film.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(fd, 1)
        os.dup2(fd, 2)
        if fd > 2:
            os.close(fd)
        for stream in (sys.stdout, sys.stderr):
            if stream is not None:
                stream.reconfigure(line_buffering=True)
    except (OSError, AttributeError, ValueError):
        pass                    # no log is better than no window


def main() -> int:
    windowed = FROZEN or bool(os.environ.get("IMPORT_FILM_WINDOWED"))
    if FROZEN:
        _log_to_file()
        print(f"Film {VERSION} starting", file=sys.stderr, flush=True)
    if engine.find_tool("exiftool") is None:
        print(engine.EXIFTOOL_MISSING, file=sys.stderr)
        if windowed:
            if FROZEN:
                _alert("The copy of exiftool that comes inside Film is missing, so the app "
                       "is damaged.\n\nDownload Film again from its release page, replace "
                       "this copy, and open it again.")
            else:
                _alert("exiftool isn't installed, and Film can't read or write a single "
                       "date without it.\n\nInstall it with:\n    brew install exiftool\n\n"
                       "then open Film again.")
        return 1

    api = Api()
    window = webview.create_window("Film", str(WEB_DIR / "index.html"), js_api=api,
                                   width=1440, height=920, min_size=(1000, 680))

    def ready():
        # Registering the drop handler from Python is what switches pywebview's native
        # drag capture on; a listener added in JS alone gets names but never paths.
        try:
            window.dom.document.events.drop += _on_drop(api, window)
        except Exception as exc:
            print(f"Drag and drop unavailable ({exc}) — use Add folder.", file=sys.stderr)
        api.resume()

    window.events.loaded += ready
    webview.start(gui="cocoa", debug=bool(os.environ.get("IMPORT_FILM_DEBUG")))
    api._warmers.shutdown(wait=False, cancel_futures=True)
    api._fetcher.shutdown(wait=False, cancel_futures=True)
    api._server.shutdown()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nClosed.")
        sys.exit(130)
