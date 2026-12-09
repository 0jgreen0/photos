#!/usr/bin/env python3
"""
timeline.py — from where you put the frames to the dates they are written with.

The Frames step leaves every frame either placed (you dragged it beside a library photo, or
evened it out between two pins) or not placed at all. Writing needs a date for every one,
in a time zone, with no two files sharing a second. That translation lives here, with no
window and no files attached, because it is the part that has to be right.

    python film/test_timeline.py
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

ONE_SECOND = timedelta(seconds=1)

# ── time zones ──────────────────────────────────────────────────────────────────
# A scan carries a wall-clock time and nothing else, and Photos files a date with no zone
# under whatever zone the Mac is in — so a 14:30 frame from Rome lands as 14:30 New York.
# Every date written carries an explicit offset, worked out per frame from a named zone so
# a roll that runs across a daylight-saving change gets each side of it right.

ZONE_NAMES = sorted(available_timezones())
_ZONES_FOLDED = {name.lower(): name for name in ZONE_NAMES}
_FIXED = re.compile(r"^(?:utc|gmt)?\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?$", re.I)


def parse_zone(raw: str) -> str | None:
    """A zone as typed — "Europe/Rome", "europe/rome", "UTC", "+02:00", "UTC+2", "-0530" —
    in the one spelling used everywhere else, or None if it isn't one."""
    text = (raw or "").strip()
    if not text:
        return None
    if text.lower() in ("utc", "gmt", "z"):
        return "UTC"
    if text.lower() in _ZONES_FOLDED:
        return _ZONES_FOLDED[text.lower()]
    fixed = _FIXED.match(text)
    if fixed:
        sign, hours, minutes = fixed.group(1), int(fixed.group(2)), int(fixed.group(3) or 0)
        if hours <= 14 and minutes < 60:
            return f"{sign}{hours:02d}:{minutes:02d}"
    return None


def zone_offset(zone: str, when: datetime) -> str:
    """The "+02:00" a zone stands at on a given wall-clock date, as EXIF wants it."""
    if zone[0] in "+-":
        return zone
    try:
        delta = when.replace(tzinfo=ZoneInfo(zone)).utcoffset() or timedelta(0)
    except ZoneInfoNotFoundError:
        return "+00:00"
    minutes = int(delta.total_seconds() // 60)
    sign = "-" if minutes < 0 else "+"
    return f"{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def offset_at(zone: str, instant: datetime) -> int:
    """Seconds east of UTC a zone stands at, at a moment given in UTC. Unlike a clock time,
    a moment is never in doubt in the hour the clocks go back."""
    if zone[0] in "+-":
        hours, minutes = zone[1:].split(":")
        return (-1 if zone[0] == "-" else 1) * (int(hours) * 3600 + int(minutes) * 60)
    there = instant.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone))
    return int(there.utcoffset().total_seconds())


def effective_zones(explicit: list[str], default: str) -> list[str]:
    """The zone each frame of one roll is written in, in shooting order.

    A roll can cross a border: a frame dropped beside a library photo takes that photo's
    zone, and you can set one by hand. Every frame after it — placed or not — is in that
    zone too, until another frame says otherwise. Before the first one that says anything,
    the roll's own zone holds."""
    out, current = [], default
    for zone in explicit:
        current = zone or current
        out.append(current)
    return out


_PHOTOS_FIXED = re.compile(r"^GMT([+-])(\d{2}):?(\d{2})$")


def library_zone(name: str | None, offset: int | None) -> str:
    """A library photo's zone, spelt the way the rest of this window spells one.

    Photos keeps a name — "Europe/Rome" from a phone, "GMT+0200" for anything it was
    only given an offset for — and the offset in seconds. A name is better than an offset
    because it knows about daylight saving; with neither, there is nothing to say."""
    if name:
        fixed = _PHOTOS_FIXED.match(name)
        if fixed:
            return f"{fixed.group(1)}{fixed.group(2)}:{fixed.group(3)}"
        parsed = parse_zone(name)
        if parsed:
            return parsed
    if offset is None:
        return ""
    minutes = int(offset) // 60
    sign = "-" if minutes < 0 else "+"
    return f"{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def mac_zone() -> str:
    """The zone this Mac is set to, by name — offered as a suggestion, never assumed."""
    try:
        target = os.readlink("/etc/localtime")
    except OSError:
        return ""
    name = target.split("zoneinfo/", 1)[-1]
    return name if name in _ZONES_FOLDED.values() else ""


# ── dates ───────────────────────────────────────────────────────────────────────

def noon(day: date) -> datetime:
    """A bare date means noon, the convention the rest of Film uses — so a
    time-zone wobble can't slide a frame onto the day before."""
    return datetime.combine(day, time(12))


def fill_unplaced(times: list[datetime | None], start: datetime,
                  end: datetime) -> list[datetime]:
    """A date for every frame of one roll, keeping the ones you placed exactly.

    `times` is the roll in shooting order, None where a frame was never placed. Each run
    of unplaced frames is spread evenly between the placed frames either side of it. A run
    at the front of the roll reaches back to the roll's start date, one at the back
    reaches forward to its end — the dates you gave the roll stand in for a placed frame
    at either end, the same way the first window did it with its whole span. Where the
    roll's date is on the wrong side of a placed frame, the run steps a minute at a time
    away from that frame instead, so it still lands next to it."""
    n = len(times)
    out: list[datetime | None] = list(times)
    i = 0
    while i < n:
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < n and out[j] is None:
            j += 1
        # Frames i … j-1 have no date. Work out the two ends they are spread between,
        # and which frame sits on each end.
        if i == 0 and j == n:
            lo, hi, first, last = start, end, 0, n - 1
        elif i == 0:
            hi = out[j]
            lo = min(start, hi - timedelta(minutes=j))
            first, last = 0, j
        elif j == n:
            lo = out[i - 1]
            hi = max(end, lo + timedelta(minutes=n - i))
            first, last = i - 1, n - 1
        else:
            lo, hi, first, last = out[i - 1], out[j], i - 1, j
        span = (hi - lo).total_seconds()
        for k in range(i, j):
            out[k] = lo if last == first else lo + timedelta(
                seconds=round(span * (k - first) / (last - first)))
        i = j
    return out  # type: ignore[return-value]


def separate_seconds(times: list[datetime]) -> list[datetime]:
    """The same dates, nudged so that no two share a second.

    exiftool writes whole seconds, and two files on the same second leave Photos nothing
    to order them by. Frames are taken in time order — ties in the order they were shot —
    and any that land on or before the second of the one before them move up to the next
    free second. Frames that were already apart are left exactly where they were."""
    order = sorted(range(len(times)), key=lambda k: (times[k].replace(microsecond=0), k))
    out: list[datetime] = list(times)
    previous: datetime | None = None
    for k in order:
        when = times[k].replace(microsecond=0)
        if previous is not None and when <= previous:
            when = previous + ONE_SECOND
        out[k] = when
        previous = when
    return out


def out_of_order(times: list[datetime | None]) -> list[int]:
    """The placed frames of one roll that are earlier than a frame shot before them.

    Film is shot in order, so one of these usually means a frame was dropped beside the
    wrong photo. It is reported, never corrected: you may know the scanner numbered the
    strip backwards, and your placement is the better evidence."""
    flagged, latest = [], None
    for k, when in enumerate(times):
        if when is None:
            continue
        if latest is not None and when < latest:
            flagged.append(k)
        else:
            latest = when
    return flagged
