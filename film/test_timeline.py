#!/usr/bin/env python3
"""Tests for timeline.py and store.py — run with:  python film/test_timeline.py"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from store import Store, clone_or_copy
from timeline import (effective_zones, fill_unplaced, library_zone, noon, out_of_order,
                      parse_zone, separate_seconds, zone_offset)

D = datetime
START, END = noon(date(1998, 6, 1)), noon(date(1998, 6, 10))


class TestFill(unittest.TestCase):
    def test_placed_frames_are_kept_exactly(self):
        times = [D(1998, 6, 2, 9), D(1998, 6, 3, 10), D(1998, 6, 4, 11)]
        self.assertEqual(fill_unplaced(times, START, END), times)

    def test_nothing_placed_spreads_end_to_end(self):
        out = fill_unplaced([None] * 10, START, END)
        self.assertEqual(out[0], START)
        self.assertEqual(out[-1], END)
        self.assertEqual({b - a for a, b in zip(out, out[1:])}, {timedelta(days=1)})

    def test_single_unplaced_frame_takes_the_start(self):
        self.assertEqual(fill_unplaced([None], START, END), [START])

    def test_interior_run_spreads_between_neighbours(self):
        out = fill_unplaced([D(1998, 6, 2, 10), None, None, D(1998, 6, 2, 10, 3)], START, END)
        self.assertEqual(out[1:3], [D(1998, 6, 2, 10, 1), D(1998, 6, 2, 10, 2)])

    def test_leading_run_reaches_back_to_the_roll_start(self):
        out = fill_unplaced([None, None, D(1998, 6, 5, 12)], START, END)
        self.assertEqual(out[0], START)
        self.assertEqual(out[1], D(1998, 6, 3, 12))

    def test_trailing_run_reaches_forward_to_the_roll_end(self):
        out = fill_unplaced([D(1998, 6, 8, 12), None, None], START, END)
        self.assertEqual(out[-1], END)
        self.assertEqual(out[1], D(1998, 6, 9, 12))

    def test_start_after_first_placed_frame_steps_back_a_minute(self):
        placed = D(1998, 5, 20, 15)          # before the roll's own start date
        out = fill_unplaced([None, None, placed], START, END)
        self.assertEqual(out[:2], [placed - timedelta(minutes=2), placed - timedelta(minutes=1)])

    def test_end_before_last_placed_frame_steps_forward_a_minute(self):
        placed = D(1998, 6, 20, 15)          # after the roll's own end date
        out = fill_unplaced([placed, None, None], START, END)
        self.assertEqual(out[1:], [placed + timedelta(minutes=1), placed + timedelta(minutes=2)])


class TestSeparate(unittest.TestCase):
    def test_distinct_times_untouched(self):
        times = [D(2020, 1, 1, 10), D(2020, 1, 1, 9), D(2020, 1, 1, 11)]
        self.assertEqual(separate_seconds(times), times)

    def test_collisions_move_up_in_shooting_order(self):
        t = D(2020, 1, 1, 10)
        self.assertEqual(separate_seconds([t, t, t]),
                         [t, t + timedelta(seconds=1), t + timedelta(seconds=2)])

    def test_cascade_stops_at_free_seconds(self):
        t = D(2020, 1, 1, 10)
        out = separate_seconds([t, t, t + timedelta(seconds=1), t + timedelta(seconds=10)])
        self.assertEqual(out[3], t + timedelta(seconds=10))
        self.assertEqual(len({o for o in out}), 4)

    def test_microseconds_count_as_the_same_second(self):
        t = D(2020, 1, 1, 10)
        out = separate_seconds([t, t.replace(microsecond=400000)])
        self.assertEqual(out, [t, t + timedelta(seconds=1)])


class TestOrder(unittest.TestCase):
    def test_flags_the_frame_that_goes_backwards(self):
        times = [D(2020, 1, 1, 10), None, D(2020, 1, 1, 9), D(2020, 1, 1, 11)]
        self.assertEqual(out_of_order(times), [2])

    def test_in_order_is_clean(self):
        self.assertEqual(out_of_order([D(2020, 1, 1, h) for h in range(5)]), [])


class TestZones(unittest.TestCase):
    def test_spellings(self):
        self.assertEqual(parse_zone("europe/rome"), "Europe/Rome")
        self.assertEqual(parse_zone("UTC+2"), "+02:00")
        self.assertEqual(parse_zone("-0530"), "-05:30")
        self.assertIsNone(parse_zone("Narnia"))

    def test_daylight_saving_per_date(self):
        self.assertEqual(zone_offset("Europe/Rome", D(2020, 1, 15, 12)), "+01:00")
        self.assertEqual(zone_offset("Europe/Rome", D(2020, 7, 15, 12)), "+02:00")

    def test_a_zone_holds_until_the_next_frame_that_names_one(self):
        self.assertEqual(effective_zones(["", "", "Europe/Rome", "", "+01:00", ""], "America/New_York"),
                         ["America/New_York", "America/New_York", "Europe/Rome", "Europe/Rome",
                          "+01:00", "+01:00"])
        self.assertEqual(effective_zones([], "UTC"), [])

    def test_library_spellings(self):
        self.assertEqual(library_zone("Europe/Rome", 7200), "Europe/Rome")
        self.assertEqual(library_zone("GMT-0400", -14400), "-04:00")
        self.assertEqual(library_zone("GMT+0530", 19800), "+05:30")
        self.assertEqual(library_zone(None, -9000), "-02:30")
        self.assertEqual(library_zone("US/Eastern", -14400), "US/Eastern")
        self.assertEqual(library_zone(None, None), "")


class TestStore(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder), legacy=None)
            store.save_roll(Path("/x/roll 1"), {"zone": "Europe/Rome", "frames": {"a.tif": ["1998-06-02T10:00:00", True]}})
            again = Store(Path(folder), legacy=None)
            record = again.roll(Path("/x/roll 1"))
            self.assertEqual(record["zone"], "Europe/Rome")
            self.assertEqual(record["frames"]["a.tif"], ["1998-06-02T10:00:00", True])
            self.assertEqual(again.roll(Path("/x/other")), {})

    def test_last_used_falls_back_to_the_first_windows_default(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "gear.json").write_text('{"camera": "Nikon FM2", "film": "Portra 400"}')
            store = Store(Path(folder), legacy=None)
            self.assertEqual(store.last()["gear"]["camera"], "Nikon FM2")
            store.save_last({"camera": "Leica M6"}, "Europe/Rome")
            self.assertEqual(store.last(), {"gear": {"camera": "Leica M6", "lens": "", "film": "",
                                                     "iso": ""}, "zone": "Europe/Rome",
                                            "mode": "scans"})
            store.save_last(mode="library")
            self.assertEqual(store.last()["mode"], "library")
            self.assertEqual(store.last()["zone"], "Europe/Rome")

    def test_session_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder), legacy=None)
            self.assertEqual(store.session(), [])
            store.save_session([{"id": "r1", "name": "roll 1"}])
            self.assertEqual(Store(Path(folder), legacy=None).session(), [{"id": "r1", "name": "roll 1"}])
            # Each mode keeps its own.
            self.assertEqual(store.session("library"), [])
            store.save_session([{"id": "r2", "scans": ["U1"]}], "library")
            self.assertEqual(store.session("library"), [{"id": "r2", "scans": ["U1"]}])
            self.assertEqual(store.session(), [{"id": "r1", "name": "roll 1"}])

    def test_old_notes_are_copied_across_once(self):
        with tempfile.TemporaryDirectory() as old, tempfile.TemporaryDirectory() as new:
            (Path(old) / "last.json").write_text('{"zone": "Europe/Rome"}')
            store = Store(Path(new) / "Film", legacy=Path(old))
            self.assertEqual(store.last()["zone"], "Europe/Rome")
            self.assertTrue((Path(old) / "last.json").exists())       # copied, not moved
            store.save_last({}, "Asia/Tokyo")
            Store(Path(new) / "Film", legacy=Path(old))                # again: not re-copied
            self.assertEqual(store.last()["zone"], "Asia/Tokyo")

    def test_discard_never_leaves_the_workspace(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "app", legacy=None)
            outside = Path(folder) / "precious"
            outside.mkdir()
            store.discard_roll_folder(outside)
            self.assertTrue(outside.exists())
            inside = store.new_roll_folder("r1")
            store.discard_roll_folder(inside)
            self.assertFalse(inside.exists())

    def test_copy_leaves_the_original_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            original, copy = Path(folder) / "a.jpg", Path(folder) / "b.jpg"
            original.write_bytes(b"scan")
            clone_or_copy(original, copy)
            copy.write_bytes(b"changed")
            self.assertEqual(original.read_bytes(), b"scan")


if __name__ == "__main__":
    unittest.main()
