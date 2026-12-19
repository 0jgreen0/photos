#!/usr/bin/env python3
"""
library_context.py — "what else was I photographing that week?"

Dating a roll from the frames alone is guesswork. Dating it next to the digital photos
you took on the same trip is not: you recognise the hotel, the hire car, the weather.
This pulls those neighbouring photos out of the Apple Photos library so the GUI can
show them beside the scan you're dating — and finds the scans already in the library,
for the window's In Photos mode.

It reads, and only reads. The library's SQLite database is opened read-only and Photos.app
is never spoken to. Nothing here can alter the library.

The facts about the schema that everything below depends on:

  * ZASSET.ZDATECREATED is seconds since 2001-01-01 UTC (Core Data's epoch), NOT local
    time. The wall-clock time the photo was taken is that plus ZTIMEZONEOFFSET, which
    lives one table over in ZADDITIONALASSETATTRIBUTES.
  * Most assets already have a thumbnail on disk at
    resources/derivatives/<first char of UUID>/<UUID>_1_105_c.jpeg, so showing a
    hundred of them costs no decoding at all. Some carry a _1_102_o / _1_101_o variant
    instead, so the directory is indexed by UUID rather than guessed at.
  * In an iCloud-optimised library some assets have nothing on disk at all — no
    derivative, no original. Every one of them still has a small picture in Photos' own
    thumbnail table (resources/derivatives/thumbs/*.ithmb), at slot ZASSET.ZTHUMBNAILINDEX,
    so every photo can be shown; see thumbs.TableSlot.
  * ZEXTENDEDATTRIBUTES keeps the date and camera the file arrived with; a date adjusted
    in Photos since changes ZASSET, not that. A scanner writes no date, so a scan carries
    the day it arrived until someone dates it — and one dated more than a day away from
    when it was added has been dated by someone, in Photos or before it was imported.
  * An edit made in Photos is kept beside the original, in resources/renders/<dir>/
    <UUID>….plist: raw-deflated JSON whose "metadata" holds the orientation the photo is
    shown at — so a scan turned in Photos says so there, and its file never changes.
  * Album membership and keywords are join tables whose names carry Core Data's entity
    numbers (Z_33ASSETS, Z_1KEYWORDS…), which move between versions of Photos. They are
    found by the shape of their columns rather than by name.

Run it on its own to check them:

    python film/library_context.py 1998-06-15      # a day's photos, and what draws each
    python film/library_context.py scans           # the scans in the library, by roll
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import sqlite3
import sys
import threading
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from set_roll_metadata import SCANNER_SIGNS
from thumbs import TRAILER, TableSlot, slot_dimensions

CORE_DATA_EPOCH = datetime(2001, 1, 1)

# Only what Photos itself shows in the Library. ZVISIBILITYSTATE is 0 for that and 2 for
# what it keeps out of sight: the frames of a burst you didn't pick, and the copies it
# makes of your photos when you share them to a shared album or an iCloud link
# (ZSAVEDASSETTYPE 4). Those copies are a frozen snapshot of the photo as it was shared —
# with the camera's original time zone, not one you have since set in Get Info — so left
# in they show the same photo twice, hours apart, in two zones. On this library that was
# ten thousand of them.
#
# ZBUNDLESCOPE is 0 for the Library itself. Photos sent to you in Messages are kept too
# (scope 3, saved-type 12, each tied to a ZCONVERSATION) for Shared with You; they are in
# no Library view, and Photos keeps no file for them, only a slot in the thumbnail table.
# Shared-album copies are scope 2. On this library, 1,356 Messages photos.
IN_LIBRARY = ("a.ZTRASHEDSTATE = 0 AND a.ZHIDDEN = 0 AND a.ZVISIBILITYSTATE = 0"
              " AND a.ZSAVEDASSETTYPE != 4 AND a.ZBUNDLESCOPE = 0")

COLUMNS = """a.ZUUID, a.ZDATECREATED, x.ZTIMEZONEOFFSET, a.ZFAVORITE,
           a.ZDIRECTORY, a.ZFILENAME, x.ZTIMEZONENAME, e.ZCAMERAMODEL, a.ZTHUMBNAILINDEX"""
JOINS = """FROM ZASSET a
 LEFT JOIN ZADDITIONALASSETATTRIBUTES x ON x.ZASSET = a.Z_PK
 LEFT JOIN ZEXTENDEDATTRIBUTES e ON e.ZASSET = a.Z_PK"""
ASSET_QUERY = f"""
    SELECT {COLUMNS}
      {JOINS}
     WHERE {IN_LIBRARY}
       AND a.ZDATECREATED BETWEEN ? AND ?
"""
# What the scans need besides: when each was added, and the name, camera and date it
# arrived with.
SCAN_QUERY = f"""
    SELECT {COLUMNS}, a.ZADDEDDATE, x.ZORIGINALFILENAME, e.ZCAMERAMAKE, e.ZDATECREATED
      {JOINS}
     WHERE {IN_LIBRARY} AND a.ZKIND = 0 AND scanner(e.ZCAMERAMAKE, e.ZCAMERAMODEL)
"""
# Photos added together arrived in one go — a roll saved from a transfer, a folder
# imported. Further apart than this, they are separate deliveries.
BATCH_GAP = timedelta(minutes=10)
# A scan dated this far from when it was added has been given a real date. Nearer, it is
# the day it arrived — perhaps nudged a few minutes to reorder it, which dates nothing.
DATED_BY_SOMEONE = timedelta(days=1)


# ZGENERICALBUM.ZKIND for an album you made, and for a folder of them.
ALBUM_KIND = 2
FOLDER_KIND = 4000


@dataclass
class Album:
    """An album or a folder, by the UUID Photos' scripting knows it by."""
    uuid: str
    title: str
    folders: tuple[str, ...]     # the folders it sits in, outermost first
    count: int = 0
    created: float = 0.0

    @property
    def path(self) -> str:
        return "/".join((*self.folders, self.title))


class LibraryUnavailable(Exception):
    """Raised when the library can't be read. Always recoverable: the GUI drops the
    context strip and carries on dating the roll, which is the part that matters."""


@dataclass
class ContextPhoto:
    uuid: str
    when: datetime          # local wall-clock time the shutter fired
    favorite: bool
    thumb: Path | None
    original: Path | None
    zone_name: str | None = None     # as Photos keeps it: "Europe/Rome", "GMT+0200"…
    zone_offset: int | None = None   # seconds east of UTC
    camera: str = ""                 # the model in the file's EXIF, "" if none
    slot: TableSlot | None = None    # its picture in Photos' thumbnail table

    @property
    def picture(self) -> Path | TableSlot | None:
        """What to draw it from: Photos' own thumbnail, else the original, else — for a
        photo kept only in iCloud — its slot in the thumbnail table."""
        return self.thumb or self.original or self.slot


@dataclass
class ScanPhoto(ContextPhoto):
    """A library photo whose camera is a film scanner."""
    added: datetime = CORE_DATA_EPOCH     # UTC
    name: str = ""                        # the file's name when it arrived — never shown
    scanner: str = ""
    arrived: datetime | None = None       # the date it arrived with, UTC
    dated: bool = False                   # someone has given it a real date since


@dataclass
class ScanGroup:
    """One roll's worth of scans, as far as the library can tell: those that arrived
    together and, where the lab's frame numbers survive, carry the same roll number."""
    photos: list[ScanPhoto]
    ordered: bool                 # in shot order, from the lab's frame numbers
    added: datetime
    scanner: str
    part: int = 1                 # of the rolls that arrived together
    parts: int = 1
    key: str = field(init=False)

    def __post_init__(self):
        self.key = self.photos[0].uuid


@dataclass
class Carried:
    """What Photos holds about a photo besides its file — what a copy imported in its
    place has to be given back."""
    uuid: str
    original: Path | None         # the file as it was imported, if it is on this Mac
    name: str                     # the file's name when it arrived
    favorite: bool = False
    title: str = ""
    caption: str = ""
    location: tuple[float, float] | None = None
    keywords: list[str] = field(default_factory=list)
    albums: list[str] = field(default_factory=list)       # UUIDs of albums you made
    # The EXIF orientation Photos shows it at, when it was turned in Photos; 0 if not.
    orientation: int = 0


def _to_core_data(when: datetime) -> float:
    return (when - CORE_DATA_EPOCH).total_seconds()


def _from_core_data(seconds: float) -> datetime:
    return CORE_DATA_EPOCH + timedelta(seconds=seconds)


def _is_scanner(make: str | None, model: str | None) -> bool:
    return bool(SCANNER_SIGNS.search(f"{make or ''} {model or ''}"))


def find_library() -> Path:
    """Locate the system photo library, or say clearly that we couldn't.

    A library named in IMPORT_FILM_LIBRARY is used or nothing is — quietly falling back to
    a different library than the one you asked for would be worse than showing none."""
    override = os.environ.get("IMPORT_FILM_LIBRARY")
    if override:
        path = Path(override).expanduser()
        if (path / "database" / "Photos.sqlite").is_file():
            return path
        raise LibraryUnavailable(f"No Photos library at {path} (from IMPORT_FILM_LIBRARY).")

    candidates = [Path.home() / "Pictures" / "Photos Library.photoslibrary"]
    candidates += sorted((Path.home() / "Pictures").glob("*.photoslibrary"))
    for path in candidates:
        if (path / "database" / "Photos.sqlite").is_file():
            return path
    raise LibraryUnavailable(
        "No Photos library found. Set IMPORT_FILM_LIBRARY to its path if it isn't in ~/Pictures.")


class PhotoLibrary:
    """Read-only window onto the Photos library, keyed by date."""

    def __init__(self, path: Path | None = None):
        self.path = path or find_library()
        self.db = self.path / "database" / "Photos.sqlite"
        self._derivatives = self.path / "resources" / "derivatives"
        self._originals = self.path / "originals"
        # One connection per thread. SQLite refuses to let a connection cross threads,
        # and the GUI calls in here from a pool of them, so a single cached handle works
        # until it suddenly doesn't. Opening is cheap — these are read-only, lock-free
        # reads — so each thread just gets its own.
        self._local = threading.local()
        self._derivative_index: dict[str, dict[str, Path]] = {}
        self._table: tuple[Path, int] | None = None
        self._table_found = False
        # True when the live log couldn't be read and recent edits may be missing.
        self.stale = False

    # ── connection ──────────────────────────────────────────────────────────────

    def _connect(self) -> sqlite3.Connection:
        """Open the live database without disturbing it.

        Read-only, but *through* the write-ahead log. Photos keeps its edits in
        Photos.sqlite-wal and folds them into the main file only now and then — weeks
        apart, on a library left open — so a read that skips the log (`immutable=1`) sees
        a snapshot from the last fold: every date or timezone you have since adjusted in
        Photos reads as it was before, and recent imports aren't there at all. A WAL
        reader takes no lock a writer waits on, so Photos carries on regardless.

        `immutable=1` is kept only as the fallback for when the log can't be opened, and
        `stale` says so, so the interface can admit it."""
        connection = getattr(self._local, "connection", None)
        if connection is None:
            if not self.db.is_file():
                raise LibraryUnavailable(f"No Photos database at {self.db}")
            failure: sqlite3.Error | None = None
            for mode in ("mode=ro", "immutable=1"):
                try:
                    connection = sqlite3.connect(f"file:{self.db}?{mode}", uri=True)
                    connection.execute("SELECT ZUUID, ZDATECREATED FROM ZASSET LIMIT 1")
                except sqlite3.Error as exc:
                    failure, connection = exc, None
                    continue
                self.stale = mode == "immutable=1"
                break
            if connection is None:
                # A renamed column means a Photos version this doesn't know about yet.
                raise LibraryUnavailable(
                    f"Couldn't read the Photos library ({failure}). It may need Full Disk "
                    "Access for this terminal, or be a newer library format.") from failure
            connection.create_function("scanner", 2, _is_scanner, deterministic=True)
            self._local.connection = connection
        return connection

    def close(self) -> None:
        connection = getattr(self._local, "connection", None)
        if connection is not None:
            connection.close()
            self._local.connection = None

    # ── lookups ─────────────────────────────────────────────────────────────────

    # Derivative names aren't quite predictable — most are "<uuid>_1_105_c.jpeg" but a
    # minority use _1_102_o / _1_101_o — so each hex directory is scanned once and
    # indexed by UUID. One scandir of ~1,500 entries beats a glob per photo.
    _DERIVATIVE_RANK = ("_1_105_c", "_1_102_o", "_1_101_o")

    def _derivatives_in(self, bucket: str) -> dict[str, Path]:
        if bucket not in self._derivative_index:
            index: dict[str, Path] = {}
            try:
                entries = list(os.scandir(self._derivatives / bucket))
            except OSError:
                entries = []
            for entry in entries:
                uuid, _, tail = entry.name.partition("_")
                if not tail or not entry.is_file():
                    continue
                rank = next((i for i, suffix in enumerate(self._DERIVATIVE_RANK)
                             if entry.name.endswith(suffix + ".jpeg")), len(self._DERIVATIVE_RANK))
                previous = index.get(uuid)
                if previous is None or rank < previous[0]:
                    index[uuid] = (rank, Path(entry.path))
            self._derivative_index[bucket] = {u: p for u, (_, p) in index.items()}
        return self._derivative_index[bucket]

    def _thumb_for(self, uuid: str) -> Path | None:
        return self._derivatives_in(uuid[0]).get(uuid)

    def _original_for(self, directory: str | None, filename: str | None) -> Path | None:
        if not directory or not filename:
            return None
        candidate = self._originals / directory / filename
        return candidate if candidate.is_file() else None

    def _thumbnail_table(self) -> tuple[Path, int] | None:
        """The biggest of Photos' thumbnail tables, and how many bytes one slot takes.

        A slot is a square of BC7 blocks — a byte a pixel — and a 28-byte trailer, and a
        table is a whole number of slots. The slot size isn't written down anywhere, so it
        is found: a side that is a multiple of four, whose slots divide the file exactly,
        and whose first filled slots say they are that big."""
        if self._table_found:
            return self._table
        best: tuple[int, Path, int] | None = None
        for table in (self.path / "resources" / "derivatives" / "thumbs").glob("*.ithmb"):
            try:
                length = table.stat().st_size
                with open(table, "rb") as handle:
                    for side in range(16, 1025, 4):
                        size = side * side + TRAILER
                        if length % size or length < size * 4:
                            continue
                        sides = []
                        for k in range(4):
                            handle.seek(k * size)
                            width, height = slot_dimensions(handle.read(size))
                            sides.append(max(width, height))
                        if side in sides and all(s <= side for s in sides):
                            if best is None or side > best[0]:
                                best = (side, table, size)
                            break
            except OSError:
                continue
        self._table = (best[1], best[2]) if best else None
        self._table_found = True
        return self._table

    def _slot_for(self, index: int | None) -> TableSlot | None:
        table = self._thumbnail_table()
        if table is None or index is None or index < 0:
            return None
        # Photos packs the slot number into the high 32 bits; the low bits name the format
        # the picture was drawn in, which the slot itself doesn't need.
        slot = int(index) >> 32 if int(index) >= 1 << 32 else int(index)
        return TableSlot(table[0], slot, table[1])

    def _photo(self, row, cls=ContextPhoto, **more) -> ContextPhoto | None:
        uuid, created, offset, favorite, directory, filename, zone, camera, slot = row[:9]
        if created is None:
            return None
        return cls(
            uuid=uuid,
            when=_from_core_data(created + (offset or 0)),
            favorite=bool(favorite),
            thumb=self._thumb_for(uuid),
            original=self._original_for(directory, filename),
            zone_name=zone,
            zone_offset=offset,
            camera=camera or "",
            slot=self._slot_for(slot),
            **more)

    def _rows(self, query: str, args: tuple = ()) -> list[tuple]:
        try:
            return self._connect().execute(query, args).fetchall()
        except sqlite3.Error as exc:
            # Everything upstream handles one exception type; a live library being
            # rewritten underneath a read lands here too.
            raise LibraryUnavailable(f"Couldn't read the Photos library ({exc}).") from exc

    def between(self, start: datetime, end: datetime,
                limit: int | None = 400) -> list[ContextPhoto]:
        """Every visible photo shot between two local wall-clock times — or the first
        `limit` of them, when given one."""
        rows = self._rows(
            ASSET_QUERY + " ORDER BY a.ZDATECREATED LIMIT ?",
            # Offsets run to ±14 h, and the stored date is UTC, so fetch a day either
            # side and let the exact filtering happen once each row's offset is known.
            (_to_core_data(start - timedelta(days=1)),
             _to_core_data(end + timedelta(days=1)),
             -1 if limit is None else limit * 4))
        photos = [p for p in map(self._photo, rows) if p and start <= p.when <= end]
        return photos if limit is None else photos[:limit]

    def photos(self, uuids: list[str]) -> dict[str, ContextPhoto]:
        """These photos as they are in the library now, by UUID. Any no longer in it —
        deleted, or hidden — are simply missing from the answer."""
        found: dict[str, ContextPhoto] = {}
        wanted = list(dict.fromkeys(uuids))
        for start in range(0, len(wanted), 500):
            chunk = wanted[start:start + 500]
            rows = self._rows(f"SELECT {COLUMNS} {JOINS} WHERE {IN_LIBRARY} AND a.ZUUID IN "
                              f"({','.join('?' * len(chunk))})", tuple(chunk))
            found.update((p.uuid, p) for p in map(self._photo, rows) if p)
        return found

    def albums(self) -> tuple[list[Album], list[Album]]:
        """Every album you made, and every folder, each with the folders it sits in —
        newest first, since a roll is usually going into the album made for the trip.

        Smart albums, shared albums and the ones Photos makes itself are left out: none
        of them can be imported into."""
        try:
            rows = self._connect().execute(
                """SELECT Z_PK, ZUUID, ZTITLE, ZKIND, ZPARENTFOLDER, ZCACHEDCOUNT, ZCREATIONDATE
                     FROM ZGENERICALBUM
                    WHERE ZTRASHEDSTATE = 0 AND ZKIND IN (?, ?)""",
                (ALBUM_KIND, FOLDER_KIND)).fetchall()
        except sqlite3.Error as exc:
            raise LibraryUnavailable(f"Couldn't read the Photos library ({exc}).") from exc
        folders = {pk: (title or "", parent) for pk, _, title, kind, parent, _, _ in rows
                   if kind == FOLDER_KIND}

        def path_of(parent) -> tuple[str, ...]:
            names, seen = [], set()
            while parent in folders and parent not in seen:
                seen.add(parent)
                title, parent = folders[parent]
                names.append(title)
            return tuple(reversed(names))

        albums, folder_list = [], []
        for pk, uuid, title, kind, parent, count, created in rows:
            if not uuid or not title:
                continue
            item = Album(uuid=uuid, title=title, folders=path_of(parent), count=count or 0,
                         created=created or 0.0)
            (albums if kind == ALBUM_KIND else folder_list).append(item)
        albums.sort(key=lambda a: -a.created)
        folder_list.sort(key=lambda f: f.path.lower())
        return albums, folder_list

    def moments(self, start: datetime, end: datetime,
                exclude: set[str] | frozenset[str] = frozenset()) -> list[datetime]:
        """When every photo between two local times was taken — and nothing else; those
        in `exclude` (the scans being dated, when the window is In Photos) left out.

        This is for counting, not showing, so no pictures are looked up."""
        rows = self._rows(
            f"""SELECT a.ZUUID, a.ZDATECREATED, x.ZTIMEZONEOFFSET
                 FROM ZASSET a
            LEFT JOIN ZADDITIONALASSETATTRIBUTES x ON x.ZASSET = a.Z_PK
                WHERE {IN_LIBRARY}
                  AND a.ZDATECREATED BETWEEN ? AND ?""",
            # The same day either side as between(), for the same ±14 h of offsets.
            (_to_core_data(start - timedelta(days=1)), _to_core_data(end + timedelta(days=1))))
        found = (_from_core_data(created + (offset or 0))
                 for uuid, created, offset in rows if created is not None and uuid not in exclude)
        return [when for when in found if start <= when <= end]

    # ── scans already in the library ────────────────────────────────────────────

    def _join_table(self, table: str, left: str, right: str) -> tuple[str, str, str]:
        """A many-to-many table by the shape of its name and columns — Z_<n>ASSETS with
        Z_<n>ALBUMS and Z_<n>ASSETS, say — since the numbers change between versions."""
        def shaped(name: str, tail: str) -> bool:
            return bool(re.fullmatch(rf"Z_\d+{tail}", name))

        for (name,) in self._rows("SELECT name FROM sqlite_master WHERE type = 'table'"):
            if not shaped(name, table):
                continue
            columns = [row[1] for row in self._rows(f"PRAGMA table_info({name})")]
            a = next((c for c in columns if shaped(c, left)), None)
            b = next((c for c in columns if shaped(c, right) and c != a), None)
            if a and b:
                return name, a, b
        raise LibraryUnavailable(f"Couldn't find Photos' {table.lower()} table — a newer "
                                 "library format?")

    def _orientation(self, uuid: str, directory: str | None) -> int:
        """The orientation an edit made in Photos shows a photo at, or 0."""
        for plist in (self.path / "resources" / "renders" / (directory or "")).glob(f"{uuid}*.plist"):
            try:
                outer = plistlib.loads(plist.read_bytes())
                edit = json.loads(zlib.decompress(outer["adjustmentData"], -15))
                return int(edit.get("metadata", {}).get("orientation") or 0)
            except (OSError, ValueError, KeyError, TypeError, zlib.error,
                    plistlib.InvalidFileException):
                return 0
        return 0

    def carried(self, uuids: list[str]) -> dict[str, Carried]:
        """Everything about these photos that lives in Photos rather than in their files:
        favourite, title, caption, location, keywords, the albums you put them in, and a
        turn made in Photos. Other edits aren't read — a replacement keeps the original."""
        found: dict[str, Carried] = {}
        wanted = list(dict.fromkeys(uuids))
        if not wanted:
            return found
        albums_table, album_column, asset_column = self._join_table("ASSETS", "ALBUMS", "ASSETS")
        words_table, owner_column, word_column = self._join_table(
            "KEYWORDS", "ASSETATTRIBUTES", "KEYWORDS")
        for start in range(0, len(wanted), 500):
            chunk = wanted[start:start + 500]
            marks = ",".join("?" * len(chunk))
            rows = self._rows(
                f"""SELECT a.Z_PK, x.Z_PK, a.ZUUID, a.ZDIRECTORY, a.ZFILENAME, a.ZFAVORITE,
                           a.ZLATITUDE, a.ZLONGITUDE, a.ZADJUSTMENTSSTATE, x.ZTITLE,
                           x.ZORIGINALFILENAME, d.ZLONGDESCRIPTION
                      FROM ZASSET a
                      JOIN ZADDITIONALASSETATTRIBUTES x ON x.ZASSET = a.Z_PK
                 LEFT JOIN ZASSETDESCRIPTION d ON d.ZASSETATTRIBUTES = x.Z_PK
                     WHERE a.ZUUID IN ({marks})""", tuple(chunk))
            by_asset, by_attributes = {}, {}
            for (asset, attributes, uuid, directory, filename, favorite, lat, lon, edited,
                 title, name, caption) in rows:
                located = lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180
                item = Carried(uuid=uuid, original=self._original_for(directory, filename),
                               name=name or filename or "", favorite=bool(favorite),
                               title=title or "", caption=caption or "",
                               location=(lat, lon) if located and (lat or lon) else None,
                               orientation=self._orientation(uuid, directory) if edited else 0)
                found[uuid] = by_asset[asset] = by_attributes[attributes] = item
            if not by_asset:
                continue
            assets = ",".join(map(str, by_asset))
            for asset, album in self._rows(
                    f"""SELECT j.{asset_column}, g.ZUUID FROM {albums_table} j
                          JOIN ZGENERICALBUM g ON g.Z_PK = j.{album_column}
                         WHERE g.ZKIND = ? AND g.ZTRASHEDSTATE = 0
                           AND j.{asset_column} IN ({assets})""", (ALBUM_KIND,)):
                by_asset[asset].albums.append(album)
            owners = ",".join(map(str, by_attributes))
            for owner, word in self._rows(
                    f"""SELECT j.{owner_column}, k.ZTITLE FROM {words_table} j
                          JOIN ZKEYWORD k ON k.Z_PK = j.{word_column}
                         WHERE j.{owner_column} IN ({owners})"""):
                if word:
                    by_attributes[owner].keywords.append(word)
        return found

    def scans(self) -> list[ScanPhoto]:
        """Every photo whose camera is a film scanner — a Noritsu's "EZ Controller", a
        Frontier, a Coolscan… (set_roll_metadata.SCANNER_SIGNS) — in the order they
        were added."""
        photos = []
        for row in self._rows(SCAN_QUERY + " ORDER BY a.ZADDEDDATE"):
            added, name, make, arrived = row[9:]
            added_at = _from_core_data(added or 0)
            dated = row[1] is not None and abs(_from_core_data(row[1]) - added_at) > DATED_BY_SOMEONE
            photo = self._photo(row, ScanPhoto, added=added_at, name=name or "",
                                scanner=" ".join(x.strip() for x in (make or "", row[7] or "")
                                                 if x and x.strip()),
                                arrived=_from_core_data(arrived) if arrived is not None else None,
                                dated=dated)
            if photo:
                photos.append(photo)
        return photos


# The lab's own name for a scan: its order or roll number, then a four-digit frame number
# — "000012340001.jpg", "51010026.jpg". An iPhone saving one from a share puts a UUID in
# front ("AAAAAAAA-…-EEEEEEEEEEEE000012580003.heic") but keeps the number.
LAB_NUMBER = re.compile(
    r"^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?(\d{7,})$", re.I)
# What an iPhone renames a file to when it saves it: nothing of the lab's name survives.
RENAMED = re.compile(r"^(?:img_e?\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$",
                     re.I)


def lab_number(name: str) -> tuple[str, int] | None:
    """(roll, frame) from a lab's file name, or None."""
    match = LAB_NUMBER.match(Path(name).stem)
    if not match:
        return None
    digits = match.group(1)
    return digits[:-4], int(digits[-4:])


def _name_key(name: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name.lower())]


def group_scans(photos: list[ScanPhoto]) -> list[ScanGroup]:
    """Scans, in the order they were added, into rolls.

    Scans that arrived together, from the same scanner, are one delivery. Where the lab's
    numbers survive in the names, a delivery splits by roll number and each roll is in
    frame order — shot order, since a lab scans a strip from one end. A name that isn't an
    iPhone's still says something, so those go in name order. Scans an iPhone renamed on
    the way in have lost all of it: they stay in the order Photos has them, and the roll is
    marked as not being in shot order."""
    deliveries: list[list[ScanPhoto]] = []
    for photo in photos:
        last = deliveries[-1][-1] if deliveries else None
        if last and photo.added - last.added <= BATCH_GAP and photo.scanner == last.scanner:
            deliveries[-1].append(photo)
        else:
            deliveries.append([photo])

    groups: list[ScanGroup] = []
    for delivery in deliveries:
        rolls: dict[str, list[ScanPhoto]] = {}
        named, renamed = [], []
        for photo in delivery:
            number = lab_number(photo.name)
            if number:
                rolls.setdefault(number[0], []).append(photo)
            elif photo.name and not RENAMED.match(Path(photo.name).stem):
                named.append(photo)
            else:
                renamed.append(photo)
        made = [ScanGroup(sorted(roll, key=lambda p: lab_number(p.name)[1]), True,
                          delivery[0].added, delivery[0].scanner)
                for _, roll in sorted(rolls.items())]
        if named:
            made.append(ScanGroup(sorted(named, key=lambda p: _name_key(p.name)), True,
                                  delivery[0].added, delivery[0].scanner))
        if renamed:
            renamed.sort(key=lambda p: (p.arrived or p.added, p.added))
            made.append(ScanGroup(renamed, len(renamed) == 1, delivery[0].added, delivery[0].scanner))
        for part, group in enumerate(made, 1):
            group.part, group.parts = part, len(made)
        groups += made
    return groups


def _main(argv: list[str]) -> int:
    """Standalone check: does the library open, do the pictures resolve, and which scans
    are in it?"""
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[-2].strip(), file=sys.stderr)
        return 2
    try:
        library = PhotoLibrary()
    except LibraryUnavailable as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Library: {library.path}")
    table = library._thumbnail_table()
    print(f"Thumbnail table: {table[0].name}, {table[1]} bytes a slot" if table
          else "Thumbnail table: none found — photos only in iCloud can't be shown")

    if argv[1] == "scans":
        try:
            groups = group_scans(library.scans())
        except LibraryUnavailable as exc:
            print(exc, file=sys.stderr)
            return 1
        for group in groups:
            dated = sum(p.dated for p in group.photos)
            print(f"  added {group.added:%Y-%m-%d %H:%M}  {len(group.photos):3} scans  "
                  f"{'in order  ' if group.ordered else 'ORDER LOST'}  "
                  f"{group.part}/{group.parts}  {dated:3} dated  {group.scanner}")
        print(f"\n{sum(len(g.photos) for g in groups)} scans in {len(groups)} rolls.")
        return 0

    from set_roll_metadata import parse_datetime      # same date formats as the CLI
    when = parse_datetime(argv[1])
    if when is None:
        print(f"Couldn't read {argv[1]!r} as a date — try YYYY-MM-DD.", file=sys.stderr)
        return 2
    day = datetime.combine(when.date(), datetime.min.time())
    try:
        photos = library.between(day, day + timedelta(days=1, microseconds=-1), limit=None)
    except LibraryUnavailable as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"{len(photos)} photo(s) on {when:%Y-%m-%d}"
          f"{' (snapshot — recent edits may be missing)' if library.stale else ''}:\n")
    for photo in sorted(photos, key=lambda p: p.when):
        source = ("derivative" if photo.thumb else "original" if photo.original
                  else "table" if photo.slot else "nothing")
        print(f"  {photo.when:%H:%M:%S}  {'★' if photo.favorite else ' '}  {source:10}  {photo.uuid}")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
