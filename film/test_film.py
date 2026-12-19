#!/usr/bin/env python3
"""The window's Python half against real files — run with:  python film/test_film.py

Makes a few small JPEGs, adds them as a roll through Api, and checks what lands where: the
copies are written and the originals aren't, zones changed mid-roll come out as the right
offsets, and a fresh Api finds the session where the last one left it. Needs exiftool.
No Photos library is read — the library pane is switched off for these."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import importlib.util
import re
import sys

from PIL import Image

# The window lives in __main__.py, so `python film` runs it; loaded here under a name.
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("film_app", HERE / "__main__.py")
film = importlib.util.module_from_spec(spec)
sys.modules["film_app"] = film
spec.loader.exec_module(film)

from store import Store  # noqa: E402
import photos_app  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from library_context import Album, ContextPhoto, ScanPhoto, group_scans, lab_number  # noqa: E402


class NoLibrary:
    """Stands in for PhotoLibrary: nothing to show, nothing to count."""
    stale = False

    def moments(self, start, end, exclude=frozenset()):
        return []

    def between(self, start, end, limit=None):
        return []

    def albums(self):
        return [], []


def exif(path: Path, *tags: str) -> dict:
    out = subprocess.run(["exiftool", "-j", *[f"-{t}" for t in tags], str(path)],
                         capture_output=True, text=True).stdout
    return json.loads(out)[0]


class TestApi(unittest.TestCase):
    def setUp(self):
        film._rotation_cache = (None, "switched off for the tests")
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.source = root / "Italy" / "roll 1"
        self.source.mkdir(parents=True)
        for n in range(1, 6):
            Image.new("RGB", (64, 48), (n * 40, 90, 120)).save(self.source / f"{n:02d}.jpg")
        self.store = Store(root / "app", legacy=None)

    def tearDown(self):
        self.tmp.cleanup()

    def api(self):
        return film.Api(store=self.store, library=NoLibrary())

    def test_a_roll_from_add_to_write_to_reopen(self):
        api = self.api()
        state = api.add_paths([str(self.source)])
        [roll] = state["rolls"]
        self.assertEqual(len(roll["frames"]), 5)
        copies = sorted((self.store.rolls_dir / roll["id"]).iterdir())
        self.assertEqual([c.name for c in copies], [f"{n:02d}.jpg" for n in range(1, 6)])

        api.set_field(roll["id"], "zone", "America/New_York")
        api.set_field(roll["id"], "start", "2024-05-01")
        api.set_field(roll["id"], "end", "2024-05-03")
        self.assertTrue(api.save_setup()["ok"])

        ids = [f["id"] for f in roll["frames"]]
        places = {
            ids[0]: ["2024-05-01T09:00:00", True, False, ""],
            ids[2]: ["2024-05-02T15:00:00", False, False, "Europe/Rome"],   # flew over
            ids[4]: ["2024-05-03T10:00:00", True, True, ""],
        }
        answer = api.write_dates(places)
        self.assertTrue(answer["ok"], answer)

        # Before the border: New York in May is −4. From frame 3 on: Rome, +2 — the
        # unplaced frame 4 and frame 5 included, though neither said so itself.
        offsets = [exif(c, "OffsetTimeOriginal")["OffsetTimeOriginal"] for c in copies]
        self.assertEqual(offsets, ["-04:00", "-04:00", "+02:00", "+02:00", "+02:00"])
        self.assertEqual(exif(copies[2], "DateTimeOriginal")["DateTimeOriginal"],
                         "2024:05:02 15:00:00")
        # The originals are exactly as they were.
        for original in sorted(self.source.iterdir()):
            self.assertNotIn("DateTimeOriginal", exif(original, "DateTimeOriginal"))

        # A new window, as after a restart: the roll is back, placed, pinned, locked.
        again = self.api()
        [back] = again.state()["rolls"]
        self.assertEqual(back["zone"], "America/New_York")
        frames = {f["id"]: f for f in again.placement()["frames"]}
        self.assertTrue(frames[ids[4]]["locked"])
        self.assertEqual(frames[ids[2]]["zone"], "Europe/Rome")
        self.assertEqual(frames[ids[2]]["t"], "2024-05-02T15:00:00")
        self.assertEqual(again.imports()["rolls"][0]["dirty"], False)

        # Moving one frame makes the roll's dates stale until they are written again.
        again.save_places({ids[1]: ["2024-05-01T11:00:00", False, False, ""]})
        self.assertTrue(again.imports()["rolls"][0]["dirty"])
        self.assertEqual(again.import_frames(ids[:2], {"id": "x"})["needsWrite"], ["roll 1"])

    def test_adding_the_same_folder_twice_is_refused(self):
        api = self.api()
        api.add_paths([str(self.source)])
        state = api.add_paths([str(self.source)])
        self.assertEqual(len(state["rolls"]), 1)
        self.assertIn("already here", state["problems"][0])

    def test_remove_deletes_the_copies_and_keeps_the_notes(self):
        api = self.api()
        [roll] = api.add_paths([str(self.source)])["rolls"]
        api.set_field(roll["id"], "zone", "Europe/Rome")
        api.save_places({roll["frames"][0]["id"]: ["2024-05-01T09:00:00", False, False, ""]})
        folder = self.store.rolls_dir / roll["id"]
        self.assertTrue(folder.exists())
        self.assertEqual(api.remove_roll(roll["id"])["rolls"], [])
        self.assertFalse(folder.exists())
        self.assertEqual(len(list(self.source.iterdir())), 5)
        # Dropped in again, it remembers.
        [back] = api.add_paths([str(self.source)])["rolls"]
        self.assertEqual(back["zone"], "Europe/Rome")
        self.assertEqual(back["placed"], 1)

    def test_turns_waiting_for_a_save_survive_a_restart(self):
        film._rotation_cache = None
        api = self.api()
        api._queue_checks = lambda rolls: None          # no Vision pass for this one
        [roll] = api.add_paths([str(self.source)])["rolls"]
        api.turn([roll["frames"][1]["id"]], 1)
        again = self.api()
        again._queue_checks = lambda rolls: None
        self.assertEqual([f["turn"] for f in again.state()["rolls"][0]["frames"]], [0, 1, 0, 0, 0])


def scan(uuid, name, added, when=None, dated=False, offset=-14400, zone="America/New_York"):
    when = when or added + timedelta(seconds=offset)
    return ScanPhoto(uuid=uuid, when=when, favorite=False, thumb=None, original=None,
                     zone_name=zone, zone_offset=offset, camera="EZ Controller",
                     added=added, name=name, scanner="NORITSU KOKI EZ Controller",
                     arrived=added, dated=dated)


class TestGrouping(unittest.TestCase):
    def test_lab_numbers(self):
        self.assertEqual(lab_number("000012340001.jpg"), ("00001234", 1))
        self.assertEqual(lab_number("51010026.heic"), ("5101", 26))
        self.assertEqual(lab_number("AAAAAAAA-BBBB-4CCC-8DDD-EEEEEEEEEEEE000012580003.heic"),
                         ("00001258", 3))
        self.assertIsNone(lab_number("IMG_5730.JPG"))

    def test_deliveries_split_by_roll_and_keep_frame_order(self):
        t = datetime(2025, 9, 10, 4, 7)
        photos = [scan("a", "000012350002.jpg", t), scan("b", "000012340002.jpg", t),
                  scan("c", "000012340001.jpg", t), scan("d", "000012350001.jpg", t),
                  # an hour later: another delivery, renamed by an iPhone on the way in
                  scan("e", "IMG_7102.JPG", t + timedelta(hours=1, seconds=1)),
                  scan("f", "IMG_7101.JPG", t + timedelta(hours=1))]
        photos.sort(key=lambda p: p.added)
        groups = group_scans(photos)
        self.assertEqual([[p.uuid for p in g.photos] for g in groups],
                         [["c", "b"], ["d", "a"], ["f", "e"]])
        self.assertEqual([g.ordered for g in groups], [True, True, False])
        self.assertEqual([(g.part, g.parts) for g in groups], [(1, 2), (2, 2), (1, 1)])


class FakeLibrary(NoLibrary):
    """A library holding a few scans, with real files for originals. Fake Photos imports
    a file by reading what exiftool wrote into it, and deletes by forgetting."""
    path = Path("/nowhere/Photos Library.photoslibrary")

    def __init__(self, root: Path):
        added = datetime(2026, 8, 31, 1, 52)
        self.items = [scan(f"U{n}", f"IMG_{8054 + n}.JPG", added + timedelta(seconds=n)) for n in range(4)]
        # One already dated by hand in Photos, in Rome.
        self.items[2] = scan("U2", "IMG_8056.JPG", added + timedelta(seconds=2),
                             when=datetime(2026, 8, 12, 15, 0),
                             dated=True, offset=7200, zone="Europe/Rome")
        self.items += [scan(f"L{n}", f"000012340{n:03d}.jpg", datetime(2025, 9, 10, 4, 7))
                       for n in range(1, 4)]
        originals = root / "originals"
        originals.mkdir(parents=True)
        self.tmp_originals = originals
        self.originals = {}
        for photo in self.items:
            if photo.uuid != "U3":                 # U3 is kept only in iCloud
                self.originals[photo.uuid] = originals / f"{photo.uuid}.jpeg"
                Image.new("RGB", (60, 40), (200, 120, 40)).save(self.originals[photo.uuid])
        self.names = {p.uuid: p.name for p in self.items}
        # What Photos holds beside the files, changed by fake Photos as it is told to.
        self.keywords = {"U0": ["upload"]}
        self.in_albums = {"U0": ["TRIP"], "U1": ["TRIP"]}
        self.favourites = {"U1"}
        self.made = 0

    def scans(self):
        return sorted((p for p in self.items if p.camera == "EZ Controller"), key=lambda p: p.added)

    def photos(self, uuids):
        return {p.uuid: p for p in self.items if p.uuid in uuids}

    def carried(self, uuids):
        from library_context import Carried
        return {p.uuid: Carried(uuid=p.uuid, original=self.originals.get(p.uuid), name=self.names[p.uuid],
                                favorite=p.uuid in self.favourites,
                                keywords=list(self.keywords.get(p.uuid, [])),
                                albums=list(self.in_albums.get(p.uuid, [])),
                                orientation=6 if p.uuid == "U1" else 0)
                for p in self.items if p.uuid in uuids}

    def albums(self):
        return [], [Album(uuid="UTIL", title="Utility", folders=())]

    def take(self, path: Path, album: str) -> str:
        """Photos importing a file: its date, zone, camera and keywords are what the file
        says, and it goes into the album it was imported into."""
        record = film.read_files(film.engine.require_exiftool(), [path])[path]
        when, offset = film._dated(record)
        self.made += 1
        uuid = f"N{self.made}"
        # Photos keeps its own copy of the file, under the name it came with.
        self.originals[uuid] = path.parent.parent / f"{uuid}.kept{path.suffix}"
        self.originals[uuid].write_bytes(path.read_bytes())
        self.originals[uuid] = self.originals[uuid].rename(
            Path(self.tmp_originals) / f"{uuid}{path.suffix}")
        self.names[uuid] = path.name
        subject = record.get("Subject") or []
        self.keywords[uuid] = subject if isinstance(subject, list) else [subject]
        self.in_albums[uuid] = [album]
        seconds = (-1 if offset[0] == "-" else 1) * (int(offset[1:3]) * 3600 + int(offset[4:6]) * 60)
        self.items.append(ContextPhoto(uuid=uuid, when=when, favorite=False, thumb=None,
                                       original=path, zone_name=None, zone_offset=seconds,
                                       camera=str(record.get("Model") or "")))
        return uuid


class TestInPhotos(unittest.TestCase):
    PATCHED = ("set_keywords", "add_to_album", "make", "import_files", "export_originals",
               "restore", "delete")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "app", legacy=None)
        self.library = FakeLibrary(Path(self.tmp.name))
        self.calls = []
        self.apis = []
        self.files = {}                            # what each new copy's file said
        self.saved = {name: getattr(photos_app, name) for name in self.PATCHED}
        self.saved_sleep = film.clock.sleep

        def import_files(album, files, progress=None, taken=None):
            taken = {} if taken is None else taken
            for path in files:
                taken[path] = self.library.take(path, album)
                self.files[taken[path]] = exif(path, "Model", "ISO", "LensModel", "Orientation#",
                                               "DateTimeOriginal", "OffsetTimeOriginal", "Subject")
            self.calls.append(["import", album, [p.name for p in files]])
            return taken

        def export_originals(wanted):
            self.calls.append(["export", sorted(wanted)])
            for uuid, folder in wanted.items():
                name = next(p.name for p in self.library.items if p.uuid == uuid)
                Image.new("RGB", (60, 40)).save(folder / name, "JPEG")

        def delete(uuids):
            self.calls.append(["delete", list(uuids)])
            self.library.items = [p for p in self.library.items if p.uuid not in uuids]
            return len(uuids)

        def set_keywords(uuids, add, drop=()):
            self.calls.append(["keywords", list(uuids), list(add), list(drop)])
            for uuid in uuids:
                kept = [w for w in self.library.keywords.get(uuid, []) if w not in drop and w not in add]
                self.library.keywords[uuid] = kept + list(add)

        def add_to_album(album, uuids):
            self.calls.append(["album", album, list(uuids)])
            for uuid in uuids:
                if album not in self.library.in_albums.setdefault(uuid, []):
                    self.library.in_albums[uuid].append(album)

        def restore(jobs):
            self.calls.append(["restore", jobs])
            self.library.favourites |= {job["uuid"] for job in jobs if job["favorite"]}

        photos_app.set_keywords = set_keywords
        photos_app.add_to_album = add_to_album
        photos_app.make = lambda kind, name, parent="": self.calls.append(["make", kind, name, parent]) or f"NEW-{name}"
        photos_app.import_files = import_files
        photos_app.export_originals = export_originals
        photos_app.restore = restore
        photos_app.delete = delete
        film.clock.sleep = lambda seconds: None

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(photos_app, name, value)
        film.clock.sleep = self.saved_sleep
        for api in self.apis:                       # a background fetch must not outlive its folder
            api._fetcher.shutdown(wait=True, cancel_futures=True)
        self.tmp.cleanup()

    def api(self):
        api = film.Api(store=self.store, library=self.library,
                       fetch_dir=Path(self.tmp.name) / "icloud")
        self.apis.append(api)
        return api

    def opened(self, api):
        """The renamed roll — four scans, order lost, one dated by hand — open, with gear."""
        api.set_mode("library")
        renamed = api.find_scans()["groups"][0]
        [roll] = api.add_scans([renamed["key"]])["rolls"]
        for name, value in [("camera", "Nikon FM2"), ("lens", "50mm f/1.8"),
                            ("film", "Portra 400"), ("iso", "400")]:
            api.set_field(roll["id"], name, value)
        return roll

    def test_find_open_date_and_replace(self):
        api = self.api()
        self.assertEqual(api.set_mode("library")["mode"], "library")
        found = api.find_scans()["groups"]
        self.assertEqual([g["count"] for g in found], [4, 3])          # newest first
        renamed, lab = found
        self.assertFalse(renamed["ordered"])
        self.assertTrue(lab["ordered"])
        self.assertEqual(renamed["dated"], 1)

        roll = self.opened(api)
        self.assertTrue(roll["inPhotos"])
        roll = api.state()["rolls"][0]
        # The scan dated by hand starts where it is, and gives the roll its dates and zone.
        self.assertEqual((roll["start"], roll["end"], roll["zone"]),
                         ("2026-08-12", "2026-08-12", "Europe/Rome"))
        self.assertTrue(api.find_scans()["groups"][0]["open"])
        ids = [f["id"] for f in roll["frames"]]
        answer = api.write_dates({ids[0]: ["2026-08-12T09:30:00", False, False, ""]})
        self.assertTrue(answer["ok"], answer)
        # Order lost: the frames nobody placed are left alone rather than spread.
        self.assertEqual(sorted(answer["places"]), sorted([ids[0], ids[2]]))

        result = api.update_photos(ids)
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["replaced"], result["wrong"], result["deleted"], result["kept"]),
                         (4, 0, 4, ""))
        # Back in under the names they arrived with; U3 had to come down from iCloud.
        self.assertIn(["export", ["U3"]], self.calls)
        [imported] = [c for c in self.calls if c[0] == "import"]
        self.assertEqual(imported, ["import", "NEW-Adjusted Film",
                                    ["IMG_8054.JPG", "IMG_8055.JPG", "IMG_8056.JPG", "IMG_8057.JPG"]])
        n0, n1, n2, n3 = self.files["N1"], self.files["N2"], self.files["N3"], self.files["N4"]
        self.assertEqual((n0["Model"], n0["ISO"], n0["LensModel"]), ("FM2", 400, "50mm f/1.8"))
        self.assertEqual((n0["DateTimeOriginal"], n0["OffsetTimeOriginal"]),
                         ("2026:08:12 09:30:00", "+02:00"))
        # The unplaced keep the dates they had in Photos, in their own zones.
        self.assertEqual((n1["DateTimeOriginal"], n1["OffsetTimeOriginal"]),
                         ("2026:08:30 21:52:01", "-04:00"))
        self.assertEqual((n2["DateTimeOriginal"], n2["OffsetTimeOriginal"]),
                         ("2026:08:12 15:00:00", "+02:00"))
        self.assertEqual(n1["Orientation"], 6)              # turned in Photos, turned in the file
        self.assertEqual(n3["Subject"], "Portra 400")
        # What Photos held about the old ones, given back.
        self.assertIn(["album", "TRIP", ["N1", "N2"]], self.calls)
        self.assertIn(["keywords", ["N1"], ["upload", "Portra 400"], []], self.calls)
        self.assertIn(["keywords", ["N2", "N3", "N4"], ["Portra 400"], []], self.calls)
        [restore] = [c[1] for c in self.calls if c[0] == "restore"]
        self.assertEqual([j["uuid"] for j in restore if j["favorite"]], ["N2"])
        self.assertEqual([c for c in self.calls if c[0] == "delete"], [["delete", ["U0", "U1", "U2", "U3"]]])
        # The roll is its new copies now, every one done.
        self.assertEqual({f["album"] for f in result["imports"]["frames"]}, {"Utility/Adjusted Film"})
        self.assertEqual(result["imports"]["rolls"][0]["gear"],
                         ["Nikon FM2", "50mm f/1.8", "Portra 400", "ISO 400"])

        # A new window: In Photos mode reopens with the new copies, placed where they were.
        again = self.api()
        [back] = again.state()["rolls"]
        self.assertEqual(back["imported"], 4)
        self.assertEqual(again.placement()["frames"][0]["t"], "2026-08-12T09:30:00")
        self.assertEqual(again.set_mode("scans")["rolls"], [])
        self.assertEqual(len(again.set_mode("library")["rolls"]), 1)

        # Nothing changed: nothing to do.
        self.calls.clear()
        result = again.update_photos(ids)
        self.assertEqual((result["replaced"], result["skipped"]), (0, 4))
        self.assertFalse([c for c in self.calls if c[0] == "import"])

        # A corrected film: replaced again, and the old film's keyword comes off.
        again.set_field(back["id"], "film", "Portra 160")
        self.assertEqual({f["album"] for f in again.imports()["frames"]}, {""})
        again.write_dates(None)
        self.calls.clear()
        result = again.update_photos(ids)
        self.assertEqual(result["replaced"], 4)
        # Carried forward from the copies they replace: keywords, albums and favourite.
        self.assertIn(["keywords", ["N5"], ["upload", "Portra 160"], ["Portra 400"]], self.calls)
        self.assertIn(["keywords", ["N6", "N7", "N8"], ["Portra 160"], ["Portra 400"]], self.calls)
        self.assertIn(["album", "TRIP", ["N5", "N6"]], self.calls)
        self.assertEqual(self.library.keywords["N5"], ["upload", "Portra 160"])
        self.assertIn("N6", self.library.favourites)
        self.assertEqual(self.files["N5"]["Subject"], "Portra 160")

    def test_old_copies_kept_when_deleting_is_refused(self):
        def refuse(uuids):
            raise photos_app.PhotosRefused("You chose not to delete them.")
        photos_app.delete = refuse
        api = self.api()
        roll = self.opened(api)
        api.write_dates(None)
        result = api.update_photos([f["id"] for f in roll["frames"]])
        self.assertEqual((result["replaced"], result["deleted"], result["kept"]),
                         (4, 0, "Utility/Replaced by Film"))
        self.assertIn(["album", "NEW-Replaced by Film", ["U0", "U1", "U2", "U3"]], self.calls)
        # Still in the library, but not shown beside the copies that replaced them.
        self.library.between = lambda start, end, limit=None: list(self.library.items)
        shown = {p["id"] for p in api.library("2026-08-01", "2026-08-30")["photos"]}
        self.assertFalse(shown & {"U0", "U1", "U2", "U3", "N1", "N2", "N3", "N4"})

    def test_a_copy_that_doesnt_check_out_keeps_its_old_one(self):
        take = self.library.take

        def take_badly(path, album):
            uuid = take(path, album)
            if path.name == "IMG_8055.JPG":
                self.library.items[-1].camera = "EZ Controller"
            return uuid
        self.library.take = take_badly
        api = self.api()
        roll = self.opened(api)
        api.write_dates(None)
        result = api.update_photos([f["id"] for f in roll["frames"]])
        self.assertEqual((result["replaced"], result["wrong"]), (3, 1))
        self.assertIn(["delete", ["U0", "U2", "U3"]], self.calls)
        self.assertEqual([s["id"] for s in api.state()["rolls"][0]["frames"]][1], roll["frames"][1]["id"])
        self.assertIn("U1", {scan.uuid for r in api._rolls for scan in r.scans})

    def test_open_scans_stay_out_of_the_library_pane(self):
        api = self.api()
        api.set_mode("library")
        key = api.find_scans()["groups"][0]["key"]
        api.add_scans([key])
        self.library.between = lambda start, end, limit=None: list(self.library.items)
        shown = {p["id"] for p in api.library("2026-08-01", "2026-08-30")["photos"]}
        self.assertFalse(shown & {"U0", "U1", "U2", "U3"})
        self.assertTrue({"L1", "L2", "L3"} <= shown)

    def test_icloud_only_photos_are_fetched_at_full_size(self):
        self.library.between = lambda start, end, limit=None: list(self.library.items)
        api = self.api()
        first = api.library("2026-08-01", "2026-08-30")
        self.assertGreater(first["pending"], 0)      # every item here has no file on this Mac
        api._fetcher.shutdown(wait=True)             # let the background fetch finish
        self.assertIn(["export", sorted(p.uuid for p in self.library.items)], self.calls)
        self.assertEqual(api._fetched_picture("U3").parent.name, "U3")
        again = api.library("2026-08-01", "2026-08-30")
        self.assertEqual(again["pending"], 0)
        self.assertNotIn("from iCloud", again["message"])

    def test_a_photo_photos_wont_give_up_is_not_asked_for_again(self):
        self.library.between = lambda start, end, limit=None: list(self.library.items)

        def refuse(wanted):
            raise RuntimeError("Photos is busy")
        photos_app.export_originals = refuse
        api = self.api()
        first = api.library("2026-08-01", "2026-08-30")
        api._fetcher.shutdown(wait=True)
        self.assertGreater(first["pending"], 0)
        self.assertIsNone(api._fetched_picture("U3"))
        # Given up on: no new fetch is queued (the pool is shut, so queuing would raise).
        again = api.library("2026-08-01", "2026-08-30")
        self.assertEqual(again["pending"], 0)
        self.assertIn("U3", api._fetch_failed)


class SlotLayout(unittest.TestCase):
    """Photos' thumbnail table: the picture's size is two 16-bit numbers in the trailer, not
    one 32-bit number — the wrong reading made every slot look empty."""

    def test_a_slot_reports_its_picture_size(self):
        from thumbs import TRAILER, slot_dimensions
        side = 120
        stamp, unknown, format_number = bytes(16), bytes(4), (2).to_bytes(4, "little")
        raw = bytes(side * side) + stamp + (120).to_bytes(2, "little") + (68).to_bytes(2, "little") + unknown + format_number
        self.assertEqual(len(raw), side * side + TRAILER)
        self.assertEqual(slot_dimensions(raw), (120, 68))


class ThumbnailFallback(unittest.TestCase):
    """A photo whose file won't render is shown with Photos' own picture of it, not left blank."""

    def setUp(self):
        from thumbs import ThumbnailServer
        self.tmp = tempfile.TemporaryDirectory()
        self.bad = Path(self.tmp.name) / "broken.heic"
        self.bad.write_bytes(b"not an image")
        self.good = Path(self.tmp.name) / "good.jpg"
        Image.new("RGB", (60, 40), (1, 2, 3)).save(self.good)
        self.server = ThumbnailServer()

    def tearDown(self):
        self.server.shutdown()
        self.tmp.cleanup()

    def fetch(self, url):
        from urllib.request import urlopen
        with urlopen(url) as response:
            return response.status, response.read()

    def test_the_fallback_is_served_when_the_file_wont_render(self):
        status, body = self.fetch(self.server.url_for(self.bad, fallback=self.good))
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"\xff\xd8"))      # a JPEG

    def test_without_a_fallback_it_still_fails(self):
        from urllib.error import HTTPError
        with self.assertRaises(HTTPError) as caught:
            self.fetch(self.server.url_for(self.bad))
        self.assertEqual(caught.exception.code, 415)


class WhichWayUp(unittest.TestCase):
    """macOS 27 stopped taking {} for Vision's options, and every check failed unseen."""

    def test_vision_answers(self):
        import auto_rotate
        from PIL import Image
        if auto_rotate.VISION_ERROR:
            self.skipTest("no Vision here")
        self.assertEqual(auto_rotate.decide(Image.new("RGB", (400, 300), "white")),
                         (auto_rotate.UPRIGHT, "no faces or text", False))

    def test_a_short_word_in_junk_is_still_junk(self):
        import auto_rotate
        self.assertEqual(auto_rotate.plausibility(["4f<-'.thY&. .Y."]), 0.2)
        self.assertEqual(auto_rotate.plausibility(["SUMMER HOLIDAY"]), 1.0)


class ScriptWords(unittest.TestCase):
    """AppleScript compiles `set kind to …` and then refuses to run it: the word is its own."""

    def test_every_variable_can_be_set(self):
        scripts = [value for name, value in vars(photos_app).items()
                   if name.startswith("_") and isinstance(value, str) and "on run argv" in value]
        self.assertGreaterEqual(len(scripts), 6)
        words = set(re.findall(r"^\s*(?:if .* then )?set (\w+) to ", "\n".join(scripts), re.M))
        self.assertIn("whatToMake", words)
        for word in sorted(words):
            done = subprocess.run(["osascript", "-e", f"on run argv\nset {word} to 1\nreturn {word}\nend run"],
                                  capture_output=True, text=True)
            self.assertEqual(done.stdout.strip(), "1", f"{word}: {done.stderr}")


if __name__ == "__main__":
    unittest.main()
