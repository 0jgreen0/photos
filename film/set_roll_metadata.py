#!/usr/bin/env python3
"""
set_roll_metadata.py — give a scanned film roll its real metadata, before you import it.

Apple Photos keeps date adjustments in its own database, not in the file, so a date fixed
in Photos doesn't follow the scan anywhere else. This writes the dates into the files
themselves (via exiftool), so they survive export, backup, and every other app.

Everything is asked for in the terminal — nothing goes on the command line.

DATES, either:
  1) SET a roll date.    Every frame gets the roll's date, each one `step` seconds after
     the last (filename order), so Photos keeps the frames in the order they were shot
     instead of shuffling an identically-timestamped pile. If the roll is split across
     subfolders it asks which order they were shot in, since alphabetical rarely is.
  2) SHIFT existing dates. For when the scanner's clock was off: every frame moves by the
     same offset, so the spacing you already have is preserved.

It writes AllDates (DateTimeOriginal + CreateDate + ModifyDate) and, if you want, the
Finder created/modified dates too.

THE GEAR, optionally: camera, lens, film stock and ISO. These are constants for the whole
roll — one camera, one film — so they're asked once and written to every frame. Film has
no EXIF field of its own, so it goes in as a keyword, which is also what drives a Smart
Album in Photos.

Dry run by default: it prints the before/after table and asks before touching anything.

    python film/set_roll_metadata.py

Requires exiftool:  brew install exiftool
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

# Stills exiftool will happily date-stamp. Matched case-insensitively.
IMAGE_EXTS = {
    ".jpg", ".jpeg", ".jpe", ".tif", ".tiff", ".png", ".heic", ".heif", ".webp",
    ".dng", ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".sr2", ".raf", ".orf",
    ".rw2", ".pef", ".srw", ".3fr", ".iiq",
}

EXIF_FMT = "%Y:%m:%d %H:%M:%S"


# ─────────────────────────────── input plumbing ────────────────────────────────

def natural_key(path: Path):
    """Sort key that puts IMG_2 before IMG_10 (plain string sort does not)."""
    parts = re.split(r"(\d+)", path.name.lower())
    return (str(path.parent).lower(),
            [int(p) if p.isdigit() else p for p in parts])


def clean_path_input(raw: str) -> str:
    """Make a pasted-or-dragged path usable: strip quotes and Finder's backslash escapes."""
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        raw = raw[1:-1]
    else:
        raw = re.sub(r"\\(.)", r"\1", raw)  # drag-and-drop escapes spaces as "\ "
    return os.path.expanduser(raw.strip())


def find_images(folder: Path, recursive: bool) -> list[Path]:
    it = folder.rglob("*") if recursive else folder.glob("*")
    return sorted((p for p in it
                   if p.is_file()
                   and p.suffix.lower() in IMAGE_EXTS
                   and not p.name.startswith(".")),
                  key=natural_key)


def parse_datetime(raw: str) -> datetime | None:
    """Accept the date formats a person actually types. Midday if no time is given."""
    raw = raw.strip().replace("/", "-")
    if "-" not in raw and raw.count(":") >= 2:
        raw = raw.replace(":", "-", 2)  # exiftool's own "1998:06:15 14:30:00" form
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%m-%d-%Y", "%d-%m-%Y", "%Y-%m", "%Y"):
        try:
            dt = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        # A bare date/month/year means "sometime that day" — noon reads better than midnight,
        # and keeps a timezone wobble from sliding the roll onto the previous day.
        if "%H" not in fmt:
            dt = dt.replace(hour=12)
        return dt
    return None


SHIFT_UNITS = {"y": "y", "yr": "y", "yrs": "y", "year": "y", "years": "y",
               "mo": "mo", "mon": "mo", "month": "mo", "months": "mo",
               "d": "d", "day": "d", "days": "d",
               "h": "h", "hr": "h", "hrs": "h", "hour": "h", "hours": "h",
               "m": "m", "min": "m", "mins": "m", "minute": "m", "minutes": "m",
               "s": "s", "sec": "s", "secs": "s", "second": "s", "seconds": "s"}


def parse_shift(raw: str) -> tuple[int, dict] | None:
    """Parse a time offset into (sign, {y, mo, d, h, m, s}).

    Accepts "2h30m", "-45s", "+1y 6mo", "1:30:00" (h:m:s) or "0:0:1 2:0:0" (exiftool's own
    Y:M:D h:m:s form). Returns None if it can't make sense of the string."""
    raw = raw.strip().lower()
    if not raw:
        return None
    sign = -1 if raw[0] == "-" else 1
    raw = raw.lstrip("+-").strip()
    fields = {"y": 0, "mo": 0, "d": 0, "h": 0, "m": 0, "s": 0}

    # Colon forms first: "h:m:s", "m:s", or exiftool's "Y:M:D h:m:s".
    if ":" in raw:
        chunks = raw.split()
        if len(chunks) == 2 and ":" in chunks[0] and ":" in chunks[1]:
            date_part, time_part = chunks
        elif len(chunks) == 1:
            date_part, time_part = None, chunks[0]
        else:
            return None
        try:
            if date_part is not None:
                y, mo, d = (int(x) for x in date_part.split(":"))
                fields.update(y=y, mo=mo, d=d)
            tb = [int(x) for x in time_part.split(":")]
        except ValueError:
            return None
        if len(tb) == 3:
            fields.update(h=tb[0], m=tb[1], s=tb[2])
        elif len(tb) == 2:
            fields.update(m=tb[0], s=tb[1])
        else:
            return None
        return sign, fields

    # Unit form: "2h30m", "1y 6mo", "90s".
    tokens = re.findall(r"(\d+(?:\.\d+)?)\s*([a-z]+)", raw)
    if not tokens or re.sub(r"\d+(?:\.\d+)?\s*[a-z]+\s*", "", raw):
        return None
    for value, unit in tokens:
        key = SHIFT_UNITS.get(unit)
        if key is None:
            return None
        fields[key] += int(float(value))
    return sign, fields


def shift_datetime(dt: datetime, sign: int, f: dict) -> datetime:
    """Apply a parsed shift. Months/years move by calendar, clamped to the month's length."""
    months = sign * (f["y"] * 12 + f["mo"])
    if months:
        total = (dt.year * 12 + dt.month - 1) + months
        year, month = divmod(total, 12)
        month += 1
        # 31 Jan + 1 month has no 31 Feb; land on the last real day instead.
        day = min(dt.day, [31, 29 if (year % 4 == 0 and (year % 100 or year % 400 == 0)) else 28,
                           31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
        dt = dt.replace(year=year, month=month, day=day)
    return dt + sign * timedelta(days=f["d"], hours=f["h"], minutes=f["m"], seconds=f["s"])


def describe_shift(sign: int, f: dict) -> str:
    bits = [f"{f[k]}{lbl}" for k, lbl in
            (("y", "y"), ("mo", "mo"), ("d", "d"), ("h", "h"), ("m", "m"), ("s", "s")) if f[k]]
    return ("+" if sign > 0 else "-") + (" ".join(bits) or "0s")


def ask(prompt: str, default: str = "") -> str:
    """input(), but a closed stdin (Ctrl-D, or a finished pipe) cancels instead of crashing."""
    try:
        return input(prompt).strip() or default
    except EOFError:
        print("\nNo more input — cancelled, nothing was written.")
        sys.exit(130)


def ask_yes(prompt: str, default_yes: bool = True) -> bool:
    suffix = " [Y/n]: " if default_yes else " [y/N]: "
    answer = ask(prompt + suffix).lower()
    if not answer:
        return default_yes
    return answer.startswith("y")


# ───────────────────────────────── exiftool I/O ─────────────────────────────────

# Where package managers put things, in the order they'd win on a normal PATH. A GUI
# app is launched with a bare one — /usr/bin:/bin:/usr/sbin:/sbin — because nothing
# read your shell profile, so `which` alone finds nothing Apple didn't ship. That makes
# "exiftool isn't installed" a lie told to the one person who definitely installed it.
TOOL_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", "/sw/bin")


def bundled_tool(name: str) -> str | None:
    """A tool shipped inside the packaged app (Film.app/Contents/Resources/<name>/<name>).
    PyInstaller sets sys._MEIPASS to where it unpacked the app's files."""
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        return None
    candidate = Path(base) / name / name
    return str(candidate) if candidate.is_file() and os.access(candidate, os.X_OK) else None


def find_tool(name: str) -> str | None:
    """Locate a command-line tool whether or not PATH has been set up for us. The copy
    inside the packaged app wins: it is the version the app was tested with."""
    shipped = bundled_tool(name)
    if shipped:
        return shipped
    found = shutil.which(name)
    if found:
        return found
    for folder in TOOL_DIRS:
        candidate = Path(folder) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


EXIFTOOL_MISSING = ("exiftool isn't installed (or isn't on PATH).\n"
                    "  Install it with:  brew install exiftool\n"
                    "  or download from: https://exiftool.org")


def require_exiftool() -> str:
    exe = find_tool("exiftool")
    if not exe:
        print(EXIFTOOL_MISSING, file=sys.stderr)
        sys.exit(1)
    return exe


def read_dates(exe: str, files: list[Path]) -> dict[Path, datetime | None]:
    """Current DateTimeOriginal (falling back to CreateDate) for every file, in one call."""
    proc = subprocess.run(
        [exe, "-j", "-n", "-charset", "filename=utf8",
         "-DateTimeOriginal", "-CreateDate", "-SourceFile", *map(str, files)],
        capture_output=True, text=True)
    dates: dict[Path, datetime | None] = {f: None for f in files}
    if not proc.stdout.strip():
        return dates
    try:
        records = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return dates
    by_name = {str(f): f for f in files}
    for rec in records:
        key = by_name.get(rec.get("SourceFile", ""))
        if key is None:
            continue
        for tag in ("DateTimeOriginal", "CreateDate"):
            raw = str(rec.get(tag, "") or "").strip()
            if not raw or raw.startswith("0000"):
                continue
            try:
                dates[key] = datetime.strptime(raw[:19], EXIF_FMT)
                break
            except ValueError:
                continue
    return dates


def read_gear_records(exe: str, files: list[Path]) -> dict[Path, dict]:
    """Whatever camera, lens, film and ISO these files already carry, in one call.

    A roll coming back from a lab is often already tagged — by the scanner, by the
    software that made the TIFFs, or by a previous run of this very script — and asking
    someone to retype what the file already says is how you end up with two answers that
    disagree."""
    if not files:
        return {}
    proc = subprocess.run(
        [exe, "-j", "-charset", "filename=utf8",
         "-Make", "-Model", "-LensModel", "-XMP-aux:Lens", "-ISO",
         "-XMP:Subject", "-IPTC:Keywords", *map(str, files)],
        capture_output=True, text=True)
    if not proc.stdout.strip():
        return {}
    try:
        records = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}
    by_name = {str(f): f for f in files}
    found: dict[Path, dict] = {}
    for record in records:
        key = by_name.get(record.get("SourceFile", ""))
        if key is not None:
            found[key] = record
    return found


# Lab scanners sign their scans in Make and Model — the camera's place — so a roll back
# from a Noritsu arrives claiming it was shot on an "EZ Controller". Matched against
# Make and Model together, case-insensitively. The bare model numbers are tied to their
# maker because on their own they collide with real cameras (an Olympus SP-350).
SCANNER_SIGNS = re.compile(
    r"noritsu|ez ?controller|frontier|fuji.*\bsp-\d{3,4}\b|coolscan|nikon.*\bls-\d{2,4}\b|"
    r"perfection|expression \d|plustek|opticfilm|pakon|flextight|imacon|canoscan|"
    r"dimage scan|reflecta|pacific image|primefilm|artixscan|epson.*artisan|scanner",
    re.IGNORECASE)


def _agreed(records: list[dict], *tags: str) -> str:
    """The value most of the frames carry for these tags, or nothing."""
    values = [str(record.get(tag, "") or "").strip()
              for record in records for tag in tags]
    values = [value for value in values if value]
    return max(set(values), key=values.count) if values else ""


def _make_and_model(records: list[dict]) -> str:
    make, model = _agreed(records, "Make"), _agreed(records, "Model")
    if make and model:
        # "NIKON CORPORATION" + "NIKON FM2" would otherwise read as both at once.
        first = make.split()[0].lower()
        return model if model.lower().startswith(first) else f"{make} {model}"
    return model or make


def scanned_on(records: list[dict]) -> str:
    """The scanner a roll's Make and Model actually name, or nothing if they look like a
    camera. Shown beside the camera field so an empty one doesn't look like an oversight."""
    name = _make_and_model(records)
    return name if name and SCANNER_SIGNS.search(name) else ""


def summarise_gear(records: list[dict]) -> dict[str, str]:
    """Boil a roll's worth of tags down to the four answers the form asks for.

    A roll is one camera loaded with one film, so where the frames disagree the majority
    wins — one stray frame carrying a different scanner's name shouldn't decide what the
    roll was shot on. A scanner's name is never offered as the camera: written back, it
    would stamp every frame as shot on the machine that digitised it."""
    def agreed(*tags: str) -> str:
        return _agreed(records, *tags)

    camera = "" if scanned_on(records) else _make_and_model(records)

    # Film stock has no field of its own — it goes in as a keyword — so the only honest
    # way back out is a keyword every frame of the roll shares. If there are several,
    # there is no way to tell which one names the film, so none is offered.
    shared: set[str] | None = None
    for record in records:
        words: set[str] = set()
        for tag in ("Subject", "Keywords"):
            raw = record.get(tag)
            if isinstance(raw, list):
                words.update(str(word).strip() for word in raw)
            elif raw:
                words.add(str(raw).strip())
        words.discard("")
        shared = words if shared is None else (shared & words)
    film = next(iter(shared)) if shared and len(shared) == 1 else ""

    iso = agreed("ISO")
    if iso.replace(".", "", 1).isdigit():
        iso = str(int(float(iso)))
    elif not iso.isdigit():
        iso = ""

    return {"camera": camera, "lens": agreed("LensModel", "Lens"), "film": film, "iso": iso}


def exiftool_batch(exe: str, blocks: list[list[str]]) -> tuple[int, list[str]]:
    """Run one exiftool process over many per-file argument blocks (an -execute apiece).

    Far faster than a process per file. Returns (files updated, problem lines)."""
    lines: list[str] = []
    for block in blocks:
        lines += list(block) + ["-execute"]

    with tempfile.NamedTemporaryFile("w", suffix=".args", delete=False,
                                     encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
        argfile = fh.name
    try:
        proc = subprocess.run([exe, "-charset", "filename=utf8", "-@", argfile],
                              capture_output=True, text=True)
    finally:
        os.unlink(argfile)

    updated = len(re.findall(r"^\s*1 image files updated", proc.stdout, re.M))
    return updated, [ln for ln in proc.stderr.splitlines() if ln.strip()]


def report_problems(problems: list[str], limit: int = 20) -> None:
    if not problems:
        return
    print("\nexiftool reported:", file=sys.stderr)
    for line in problems[:limit]:
        print("  " + line, file=sys.stderr)
    if len(problems) > limit:
        print(f"  … and {len(problems) - limit} more", file=sys.stderr)


def date_block(path: Path, when: datetime, touch_file_dates: bool,
               extra: list[str] = (), offset: str | None = None) -> list[str]:
    """The exiftool arguments that stamp one file — its date, plus any roll-wide tags.

    Pulled out so a caller with different metadata per roll can assemble one batch
    across all of them without restating what a date write looks like.

    `offset` ("+02:00") is the time zone the date was shot in. It goes into the EXIF
    OffsetTime tags, which is what Photos reads the zone from, and onto the Finder dates,
    which are then the right instant rather than the same clock time in this Mac's zone."""
    stamp = when.strftime(EXIF_FMT)
    block = ["-overwrite_original", f"-AllDates={stamp}"]
    if offset:
        block += [f"-OffsetTimeOriginal={offset}", f"-OffsetTimeDigitized={offset}",
                  f"-OffsetTime={offset}"]
    if touch_file_dates:
        file_stamp = stamp + (offset or "")
        block += [f"-FileModifyDate={file_stamp}", f"-FileCreateDate={file_stamp}"]
    else:
        block += ["-P"]  # leave the Finder modification date alone
    return block + list(extra) + [str(path)]


def write_dates(exe: str, plan: list[tuple[Path, datetime]], touch_file_dates: bool,
                extra: list[str] = ()) -> int:
    """Stamp each file with its own timestamp, plus any roll-wide metadata."""
    blocks = [date_block(path, when, touch_file_dates, extra) for path, when in plan]
    updated, problems = exiftool_batch(exe, blocks)
    report_problems(problems)
    return updated


# ────────────────────────────────── the prompts ─────────────────────────────────

def image_dirs(files: list[Path]) -> list[Path]:
    """The folders the images actually live in, in the order `files` presents them."""
    seen: list[Path] = []
    for f in files:
        if f.parent not in seen:
            seen.append(f.parent)
    return seen


def prompt_shooting_order(folder: Path, files: list[Path]) -> list[Path]:
    """Put the subfolders in shooting order.

    A roll split across subfolders ("strip 3", "roll 2b", "negs_second_half") almost never
    sorts alphabetically into the order the frames were shot, and the whole point of the
    per-frame step is to preserve that order. So ask, rather than guess."""
    groups = image_dirs(files)
    if len(groups) < 2:
        return files

    def label(d: Path) -> str:
        return "(top level)" if d == folder else str(d.relative_to(folder))

    print("\n  The images sit in these folders:")
    for i, d in enumerate(groups, 1):
        n = sum(1 for f in files if f.parent == d)
        print(f"    {i}) {label(d)}  ({n} image{'s' if n != 1 else ''})")

    while True:
        raw = ask(f"  Put them in shooting order, e.g. {','.join(str(i) for i in range(len(groups), 0, -1))}"
                  "  (Enter keeps the order above): ")
        if not raw:
            return files
        picks = [p for p in re.split(r"[,\s]+", raw) if p]
        if not all(p.isdigit() for p in picks):
            print("    numbers only, please.")
            continue
        order = [int(p) for p in picks]
        if sorted(order) != list(range(1, len(groups) + 1)):
            print(f"    list each of 1–{len(groups)} exactly once.")
            continue
        rank = {groups[n - 1]: i for i, n in enumerate(order)}
        print("    → " + " → ".join(label(groups[n - 1]) for n in order))
        return sorted(files, key=lambda f: (rank[f.parent], natural_key(f)))


def prompt_folder(order_subfolders: bool = False) -> tuple[Path, list[Path]]:
    """Ask for the folder and settle which files are in play.

    order_subfolders: also ask what order the subfolders were shot in. Only worth asking
    when the caller stamps frames sequentially — it's noise for anything order-blind."""
    while True:
        raw = ask("Folder of scans (drag it in, or type the path): ")
        if not raw:
            continue
        folder = Path(clean_path_input(raw))
        if not folder.is_dir():
            print(f"  {folder} isn't a folder — try again.")
            continue

        top = find_images(folder, recursive=False)
        deep = find_images(folder, recursive=True)
        files = top
        if len(deep) > len(top):
            extra = len(deep) - len(top)
            if not top:
                # Nothing loose in the folder itself — the subfolders are the whole job.
                if ask_yes(f"  All {extra} image(s) sit in subfolders. Include them?", True):
                    files = deep
            elif ask_yes(f"  {extra} more image(s) sit in subfolders. Include them?", False):
                files = deep
        if not files:
            print("  no images found there — try again.")
            continue
        if order_subfolders:
            files = prompt_shooting_order(folder, files)
        print(f"  → {len(files)} image(s), {files[0].name} … {files[-1].name}\n")
        return folder, files


def prompt_plan(files: list[Path], current: dict[Path, datetime | None]):
    """Ask what to do, and return (plan, summary) where plan is [(file, new datetime)]."""
    dated = sum(1 for v in current.values() if v)
    print(f"{dated} of {len(files)} file(s) already carry a capture date.\n")
    print("What do you want to do?")
    print("  1) Set the roll's date          (frames stepped apart, in filename order)")
    print("  2) Shift the existing dates     (scanner clock was off — spacing preserved)")
    choice = ask("Choice [1]: ", "1")
    while choice not in ("1", "2"):
        choice = ask("Enter 1 or 2 [1]: ", "1")

    if choice == "1":
        start = None
        while start is None:
            start = parse_datetime(ask("Roll date (e.g. 1998-06-15, or 1998-06-15 14:30): "))
            if start is None:
                print("  couldn't read that as a date — try YYYY-MM-DD [HH:MM].")
        step = None
        while step is None:
            raw = ask("Seconds between frames [60]: ", "60")
            try:
                step = int(float(raw))
            except ValueError:
                print("  give a whole number of seconds.")
                continue
            if step < 0:
                print("  the step can't be negative.")
                step = None
        plan = [(f, start + timedelta(seconds=i * step)) for i, f in enumerate(files)]
        summary = (f"set {len(plan)} frame(s) starting {start:%Y-%m-%d %H:%M:%S}"
                   f", {step}s apart")
        return plan, summary

    parsed = None
    while parsed is None:
        parsed = parse_shift(ask("Shift by (e.g. +2h30m, -45s, 1y 6mo, or 15:00:00): "))
        if parsed is None:
            print("  couldn't read that — try +2h30m, -45s, or h:mm:ss.")
    sign, fields = parsed
    plan = [(f, shift_datetime(current[f], sign, fields)) for f in files if current[f]]
    skipped = len(files) - len(plan)
    if skipped:
        print(f"  note: {skipped} file(s) have no date to shift — they'll be left alone.")
    summary = f"shift {len(plan)} frame(s) by {describe_shift(sign, fields)}"
    return plan, summary


def gear_args(camera: str = "", lens: str = "", film: str = "",
              iso: str = "") -> tuple[list[str], list[tuple[str, str]]]:
    """Turn camera/lens/film/ISO into exiftool arguments and rows to show back.

    Kept apart from the asking so the window and the terminal write the same tags from
    the same strings — two code paths producing almost-matching EXIF is the kind of drift
    you only discover years later, in someone else's photo app. Blank fields are skipped;
    a nonsense ISO is ignored rather than guessed at."""
    args: list[str] = []
    shown: list[tuple[str, str]] = []

    camera = (camera or "").strip()
    if camera:
        parts = camera.split(None, 1)
        if len(parts) == 2:                       # "Nikon FM2" → Make + Model, as EXIF wants
            args += [f"-Make={parts[0]}", f"-Model={parts[1]}"]
            shown += [("Camera make", parts[0]), ("Camera model", parts[1])]
        else:                                     # one word: it's a model, not a maker
            args += [f"-Model={camera}"]
            shown += [("Camera model", camera)]

    lens = (lens or "").strip()
    if lens:
        args += [f"-LensModel={lens}", f"-XMP-aux:Lens={lens}"]
        shown += [("Lens", lens)]

    film = (film or "").strip()
    if film:
        # No EXIF field means "film stock", so it goes in as a keyword instead — which is
        # also what drives a Smart Album in Photos. Remove-then-add so a second run on the
        # same roll doesn't stack duplicates.
        args += [f"-XMP:Subject-={film}", f"-XMP:Subject+={film}",
                 f"-IPTC:Keywords-={film}", f"-IPTC:Keywords+={film}"]
        shown += [("Film (as keyword)", film)]

    iso = (iso or "").strip()
    if iso.isdigit() and int(iso) > 0:
        args += [f"-ISO={iso}"]
        shown += [("ISO", iso)]

    return args, shown


def prompt_gear() -> tuple[list[str], list[tuple[str, str]]]:
    """Camera, lens, film and ISO — constants for the whole roll, since a roll is one
    camera loaded with one film. Returns (exiftool args, rows to show for confirmation)."""
    if not ask_yes("Also write camera, lens, film and ISO?", False):
        return [], []

    camera = ask("  Camera, make and model (e.g. Nikon FM2) [skip]: ")
    lens = ask("  Lens (e.g. 50mm f/1.8 Series E) [skip]: ")
    film = ask("  Film stock (e.g. Kodak Portra 400) [skip]: ")
    while True:
        iso = ask("  ISO (e.g. 400) [skip]: ")
        if not iso or (iso.isdigit() and int(iso) > 0):
            break
        print("    a whole number, please.")

    return gear_args(camera, lens, film, iso)


def print_table(plan, current, folder: Path, limit: int = 40) -> None:
    rows = [(str(p.relative_to(folder)),
             current[p].strftime(EXIF_FMT) if current.get(p) else "—",
             when.strftime(EXIF_FMT))
            for p, when in plan]
    name_w = max([len(r[0]) for r in rows] + [4])
    before_w = max([len(r[1]) for r in rows] + [6])
    print(f"\n  {'file'.ljust(name_w)}  {'before'.ljust(before_w)}  after")
    print(f"  {'-' * name_w}  {'-' * before_w}  {'-' * 19}")
    head = rows if len(rows) <= limit else rows[: limit - 5]
    for name, before, after in head:
        print(f"  {name.ljust(name_w)}  {before.ljust(before_w)}  {after}")
    if len(rows) > limit:
        print(f"  … {len(rows) - limit + 5} more …")
        for name, before, after in rows[-5:]:
            print(f"  {name.ljust(name_w)}  {before.ljust(before_w)}  {after}")
    print()


def main() -> int:
    exe = require_exiftool()
    print("\n— set_roll_metadata — writes into the files themselves, not a database "
          "(Ctrl-C to quit)\n")

    folder, files = prompt_folder(order_subfolders=True)
    print("Reading current dates…")
    current = read_dates(exe, files)
    plan, summary = prompt_plan(files, current)
    if not plan:
        print("Nothing to do.")
        return 0

    touch_file_dates = ask_yes("Also set the Finder created/modified dates to match?", True)
    extra, gear = prompt_gear()

    print_table(plan, current, folder)
    if gear:
        width = max(len(k) for k, _ in gear)
        print("  every frame also gets:")
        for key, value in gear:
            print(f"    {key.ljust(width)}  {value}")
        print()
    print(f"About to {summary}"
          + (", plus the Finder dates." if touch_file_dates else "."))
    if not ask_yes("Write these changes to the files?", False):
        print("Nothing written — that was a dry run.")
        return 0

    print("\nWriting…", flush=True)
    updated = write_dates(exe, plan, touch_file_dates, extra)
    print(f"\nDone: {updated} of {len(plan)} file(s) updated.")
    if updated < len(plan):
        print("Some files didn't take the change — see the exiftool output above.",
              file=sys.stderr)
        return 1
    print("Originals were overwritten in place (no _original backups kept).")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCancelled — nothing was written.")
        sys.exit(130)
