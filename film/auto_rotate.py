#!/usr/bin/env python3
"""
auto_rotate.py — work out which way is up, for scans that arrive sideways.

A scan carries no orientation tag, so nothing downstream knows a portrait frame was fed
into the scanner on its side. This asks Apple's Vision framework (already on your Mac —
no cloud, no new dependencies) and fixes what it's sure about.

How it decides, in order:
  1. FACE ROLL — Vision reports the roll angle of every face it finds. A face lying at
     +90° means the whole frame needs a quarter turn clockwise. This is the strong signal:
     face *detection* alone is useless here, because Vision finds faces at any rotation,
     but the roll angle it reports is unambiguous.
  2. TEXT — for frames with no faces, a fast text pass at all four rotations. Upright text
     is read; sideways text isn't found at all. Upside-down text IS still "read", as
     mirrored gibberish, so the strings are scored against the system dictionary to tell
     "SUMMER HOLIDAY" from "AvaiioH 83trNVNns".
  3. Nothing conclusive → the frame is left alone and listed as undecided. Landscapes
     with no face and no text genuinely have no up, and a guess is worse than a shrug.

Optionally also straightens small tilts (Vision's horizon detector) for frames that have
a horizon to find.

Two ways to write the fix:
  * TAG ONLY (default) — sets the EXIF Orientation tag. No pixel is touched, so it is
    exactly lossless and instant. Photos honours it on import.
  * ROTATE PIXELS — bakes it in for software that ignores the tag. Uses exiftran for
    JPEGs when installed (`brew install exiftran`, truly lossless); otherwise re-encodes,
    which costs a little quality.

Dry run by default: it prints the full table and writes nothing until you confirm.

    python film/auto_rotate.py

Requires exiftool (`brew install exiftool`). Shares its folder prompts with
set_roll_metadata.py.
"""

from __future__ import annotations

import io
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

try:
    from set_roll_metadata import (ask, ask_yes, exiftool_batch, find_tool, prompt_folder,
                                   report_problems, require_exiftool)
except ImportError:
    print("auto_rotate.py expects set_roll_metadata.py to sit beside it "
          "(it shares the prompts).", file=sys.stderr)
    raise

try:
    import Vision
    from Foundation import NSData
except ImportError:
    # The window imports this module for its orientation arithmetic — compose(),
    # read_orientations(), write_tags() — none of which needs Vision. Failing the whole
    # import here would take manual rotation down with the automatic kind, so the
    # complaint is held back until something actually asks Vision a question.
    Vision = NSData = None
    VISION_ERROR = ("Apple's Vision framework isn't reachable from this Python.\n"
                    "  Install the bridge with:  pip install pyobjc-framework-Vision")
else:
    VISION_ERROR = ""


def require_vision() -> None:
    if Vision is None:
        raise RuntimeError(VISION_ERROR)

try:
    import pillow_heif
except ImportError:
    try:
        # The packaged app ships pi-heif, which decodes HEIC but has no encoder (and so
        # none of the GPL code an encoder needs). It registers the same way.
        import pi_heif as pillow_heif
    except ImportError:
        pillow_heif = None
if pillow_heif is not None:
    pillow_heif.register_heif_opener()

# EXIF Orientation values, as the tag defines them. 6 = "rotate 90° CW to display".
# Verified against Vision: a frame whose faces read at roll +90° needs 6.
UPRIGHT = 1
QUADRANT_TO_EXIF = {0: 1, 1: 6, 2: 3, 3: 8}
EXIF_DEGREES = {1: 0, 6: 90, 3: 180, 8: 270}          # clockwise turn the tag asks for
EXIF_LABEL = {1: "—", 6: "90° CW", 3: "180°", 8: "90° CCW"}
EXIF_TO_PIL = {6: Image.ROTATE_270, 3: Image.ROTATE_180, 8: Image.ROTATE_90}
EXIF_TO_EXIFTRAN = {6: "-9", 3: "-1", 8: "-2"}        # exiftran -h: 90 / 180 / 270 CW

# CGImagePropertyOrientation values to test the text detector at — same numbering.
TEST_ORIENTATIONS = (1, 6, 3, 8)

# Formats whose Orientation tag viewers actually honour. PNG has no such tag worth writing.
TAGGABLE = {".jpg", ".jpeg", ".jpe", ".tif", ".tiff", ".heic", ".heif", ".dng", ".cr2",
            ".cr3", ".nef", ".nrw", ".arw", ".sr2", ".raf", ".orf", ".rw2", ".pef", ".srw"}
# Formats we can safely re-encode if the user wants pixels moved.
REWRITABLE = {".jpg", ".jpeg", ".jpe", ".tif", ".tiff", ".png", ".webp"}

ANALYSIS_SIDE = 1400   # Vision needs far less than full scan resolution
MIN_TILT = 0.4         # below this a "tilt" is noise, not a crooked scan
MAX_TILT = 8.0         # above this it isn't a tilt, it's a wrong quadrant

_WORDS: set[str] | None = None


# ──────────────────────────────── Vision plumbing ────────────────────────────────

def _nsdata(img: Image.Image) -> NSData:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    raw = buf.getvalue()
    return NSData.dataWithBytes_length_(raw, len(raw))


def _perform(data: NSData, orientation: int, request) -> list:
    # None, not {}: macOS 27 refuses an empty Python dict here ("key does not exist").
    handler = Vision.VNImageRequestHandler.alloc().initWithData_orientation_options_(
        data, orientation, None)
    ok, _err = handler.performRequests_error_([request], None)
    if not ok:
        return []
    return list(request.results() or [])


def face_rolls(data: NSData) -> list[tuple[float, float]]:
    """(roll in degrees, detection confidence) for every face, judged as the file lies."""
    request = Vision.VNDetectFaceRectanglesRequest.alloc().init()
    out = []
    for obs in _perform(data, UPRIGHT, request):
        roll = obs.roll()
        if roll is None:
            continue
        out.append((math.degrees(float(roll)), float(obs.confidence())))
    return out


def words() -> set[str]:
    """The system dictionary, used to tell real text from upside-down gibberish."""
    global _WORDS
    if _WORDS is None:
        try:
            with open("/usr/share/dict/words", encoding="utf-8", errors="ignore") as fh:
                _WORDS = {w.strip().lower() for w in fh if len(w.strip()) > 2}
        except OSError:
            _WORDS = set()
    return _WORDS


def plausibility(strings: list[str]) -> float:
    """0.2 (unreadable) … 1.0 (real words). Upside-down text still 'reads', but as junk.

    Four letters at least: leaves once read as "4f<-'.thY&. .Y.", and "thy" is a word."""
    tokens = [t.lower() for s in strings for t in re.findall(r"[A-Za-z]{4,}", s)]
    if not tokens:
        return 0.2
    hits = sum(1 for t in tokens if t in words())
    return 0.2 + 0.8 * (hits / len(tokens))


def text_score(data: NSData, orientation: int) -> tuple[float, list[str]]:
    """Fast-level OCR only: the accurate level silently corrects orientation itself,
    which would make every rotation score identically and tell us nothing."""
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(1)          # 1 = fast; 0 = accurate (self-orienting)
    request.setUsesLanguageCorrection_(False)
    total, found = 0.0, []
    for obs in _perform(data, orientation, request):
        candidates = obs.topCandidates_(1)
        if candidates and len(candidates):
            found.append(candidates[0].string())
            total += float(candidates[0].confidence())
    return total, found


def horizon_tilt(data: NSData, orientation: int) -> float | None:
    """Degrees to rotate to level the horizon, or None if Vision can't find one.
    Sign verified empirically: PIL's rotate() takes this value directly."""
    request = Vision.VNDetectHorizonRequest.alloc().init()
    results = _perform(data, orientation, request)
    if not results:
        return None
    return math.degrees(float(results[0].angle()))


# ─────────────────────────────────── the verdict ───────────────────────────────────

def decide(img: Image.Image) -> tuple[int, str, bool]:
    """Return (EXIF orientation to apply, why, confident)."""
    require_vision()
    data = _nsdata(img)

    rolls = face_rolls(data)
    if rolls:
        votes: dict[int, float] = {}
        residuals = []
        for roll, conf in rolls:
            quadrant = round(roll / 90) % 4
            votes[quadrant] = votes.get(quadrant, 0.0) + conf
            residuals.append(abs(roll - round(roll / 90) * 90))
        best = max(votes, key=lambda q: votes[q])
        agreement = votes[best] / sum(votes.values())
        n = len(rolls)
        why = f"{n} face{'s' if n > 1 else ''}"
        # One tilted head can sit near a quadrant boundary; demand a clean lean.
        confident = agreement >= 0.75 and (sum(residuals) / len(residuals)) < 35
        return QUADRANT_TO_EXIF[best], why, confident

    scores = {}
    for orientation in TEST_ORIENTATIONS:
        raw, found = text_score(data, orientation)
        scores[orientation] = raw * plausibility(found)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best, best_score = ranked[0]
    runner_up = ranked[1][1]
    if best_score >= 0.5 and best_score >= 1.6 * max(runner_up, 1e-6):
        return best, "text", True
    if best_score > 0:
        return best, "text (weak)", False
    return UPRIGHT, "no faces or text", False


def compose(current: int, applied: int) -> int:
    """Existing tag + the turn we want = the tag to write. Mirrored tags aren't composed."""
    if current not in EXIF_DEGREES:
        return applied
    total = (EXIF_DEGREES[current] + EXIF_DEGREES[applied]) % 360
    return {v: k for k, v in EXIF_DEGREES.items()}[total]


def read_orientations(exe: str, files: list[Path]) -> dict[Path, int]:
    proc = subprocess.run(
        [exe, "-j", "-n", "-charset", "filename=utf8", "-Orientation", *map(str, files)],
        capture_output=True, text=True)
    out = {f: UPRIGHT for f in files}
    if not proc.stdout.strip():
        return out
    import json
    try:
        records = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return out
    by_name = {str(f): f for f in files}
    for rec in records:
        key = by_name.get(rec.get("SourceFile", ""))
        if key is not None:
            try:
                out[key] = int(rec.get("Orientation") or UPRIGHT)
            except (TypeError, ValueError):
                pass
    return out


def analyse(files: list[Path], current: dict[Path, int], want_tilt: bool) -> list[dict]:
    require_vision()
    plan = []
    for i, path in enumerate(files, 1):
        print(f"\r  [{i}/{len(files)}] {path.name[:48]:<48}", end="", flush=True)
        try:
            img = Image.open(path)
            img = ImageOps.exif_transpose(img).convert("RGB")  # judge what a viewer sees
        except Exception as exc:
            plan.append({"path": path, "call": UPRIGHT, "why": f"unreadable ({type(exc).__name__})",
                         "confident": False, "tilt": None})
            continue
        img.thumbnail((ANALYSIS_SIDE, ANALYSIS_SIDE))
        call, why, confident = decide(img)

        tilt = None
        if want_tilt:
            upright = img if call == UPRIGHT else img.transpose(EXIF_TO_PIL[call])
            angle = horizon_tilt(_nsdata(upright), UPRIGHT)
            if angle is not None and MIN_TILT <= abs(angle) <= MAX_TILT:
                tilt = round(angle, 2)

        plan.append({"path": path, "call": call, "why": why,
                     "confident": confident, "tilt": tilt})
    print("\r" + " " * 70 + "\r", end="")
    return plan


# ──────────────────────────────────── writing ────────────────────────────────────

def find_exiftran() -> str | None:
    # Same reason as exiftool: a windowed launch never saw your shell profile.
    return find_tool("exiftran")


def write_tags(exe: str, jobs: list[dict], current: dict[Path, int],
               preserve_file_dates: bool = True) -> int:
    """Set the Orientation tag on each job's file.

    `preserve_file_dates` keeps the Finder modification date, which is what the terminal
    wants: turning a frame the right way up isn't an edit you'd want to re-sort a folder
    by. The window asks for the opposite, because its thumbnails are cached against that
    modification time — held still, the contact sheet would go on showing the old,
    sideways picture of a file that had in fact just been fixed."""
    blocks = []
    for job in jobs:
        final = compose(current.get(job["path"], UPRIGHT), job["call"])
        block = ["-overwrite_original", f"-Orientation#={final}"]
        if preserve_file_dates:
            block.append("-P")
        blocks.append(block + [str(job["path"])])
    updated, problems = exiftool_batch(exe, blocks)
    report_problems(problems)
    return updated


def edge_fill(img: Image.Image) -> tuple[int, int, int]:
    """Median colour of the frame's border — a less jarring fill than black for a deskew."""
    w, h = img.size
    edge = [img.getpixel((x, 0)) for x in range(0, w, max(1, w // 40))]
    edge += [img.getpixel((x, h - 1)) for x in range(0, w, max(1, w // 40))]
    edge += [img.getpixel((0, y)) for y in range(0, h, max(1, h // 40))]
    edge += [img.getpixel((w - 1, y)) for y in range(0, h, max(1, h // 40))]
    return tuple(sorted(c[i] for c in edge)[len(edge) // 2] for i in range(3))


def rotate_pixels(exe: str, job: dict, exiftran: str | None) -> tuple[bool, str]:
    """Move the pixels. Lossless via exiftran for plain-quadrant JPEGs; otherwise re-encode."""
    path: Path = job["path"]
    suffix = path.suffix.lower()

    if (exiftran and not job["tilt"] and job["call"] != UPRIGHT
            and suffix in (".jpg", ".jpeg", ".jpe")):
        proc = subprocess.run([exiftran, "-i", "-p", EXIF_TO_EXIFTRAN[job["call"]], str(path)],
                              capture_output=True, text=True)
        if proc.returncode == 0:
            return True, "lossless"
        return False, (proc.stderr.strip().splitlines() or ["exiftran failed"])[0]

    if suffix not in REWRITABLE:
        return False, "can't re-encode this format — use the tag instead"

    try:
        original = Image.open(path)
        fmt = original.format
        icc = original.info.get("icc_profile")
        img = ImageOps.exif_transpose(original)
        if job["call"] != UPRIGHT:
            img = img.transpose(EXIF_TO_PIL[job["call"]])
        if job["tilt"]:
            img = img.convert("RGB")
            img = img.rotate(job["tilt"], resample=Image.BICUBIC, expand=True,
                             fillcolor=edge_fill(img))
        save_args = {"icc_profile": icc} if icc else {}
        if fmt == "JPEG":
            save_args.update(quality=95, subsampling=0, optimize=True)
        with tempfile.NamedTemporaryFile(suffix=path.suffix, delete=False,
                                         dir=str(path.parent)) as fh:
            temp = Path(fh.name)
        img.save(temp, format=fmt, **save_args)
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"

    # Carry the metadata over to the rewritten file, and mark it as needing no rotation.
    subprocess.run([exe, "-TagsFromFile", str(path), "-all:all", "-Orientation#=1",
                    "-overwrite_original", "-charset", "filename=utf8", str(temp)],
                   capture_output=True, text=True)
    os.replace(temp, path)
    return True, "re-encoded"


# ──────────────────────────────────── the prompts ─────────────────────────────────

def print_table(plan: list[dict], current: dict[Path, int], folder: Path,
                limit: int = 40) -> None:
    rows = [(str(j["path"].relative_to(folder)),
             EXIF_LABEL.get(current.get(j["path"], UPRIGHT), f"tag {current.get(j['path'])}"),
             EXIF_LABEL[j["call"]] + ("" if j["confident"] or j["call"] == UPRIGHT else " ?"),
             f'{j["tilt"]:+.1f}°' if j["tilt"] else "",
             j["why"])
            for j in plan]
    widths = [max(len(r[i]) for r in rows + [("file", "now", "rotate", "tilt", "why")])
              for i in range(5)]
    head = ("file", "now", "rotate", "tilt", "why")
    print("  " + "  ".join(h.ljust(widths[i]) for i, h in enumerate(head)))
    print("  " + "  ".join("-" * widths[i] for i in range(5)))
    shown = rows if len(rows) <= limit else rows[:limit]
    for row in shown:
        print("  " + "  ".join(row[i].ljust(widths[i]) for i in range(5)))
    if len(rows) > limit:
        print(f"  … {len(rows) - limit} more")
    print()


def main() -> int:
    if VISION_ERROR:
        print(VISION_ERROR, file=sys.stderr)
        return 1
    exe = require_exiftool()
    print("\n— auto_rotate — asks Apple Vision which way is up (Ctrl-C to quit)\n")

    folder, files = prompt_folder()

    print("How should the fix be written?")
    print("  1) Set the EXIF Orientation tag   (lossless, instant — Photos honours it)")
    print("  2) Rotate the pixels              (for software that ignores the tag)")
    choice = ask("Choice [1]: ", "1")
    while choice not in ("1", "2"):
        choice = ask("Enter 1 or 2 [1]: ", "1")
    tag_only = choice == "1"

    exiftran = find_exiftran()
    want_tilt = False
    if not tag_only:
        if exiftran:
            print("  exiftran found — quarter turns on JPEGs will be lossless.")
        else:
            print("  note: without exiftran, JPEGs are re-encoded (slight quality cost).\n"
                  "        brew install exiftran  makes this lossless.")
        want_tilt = ask_yes("Also straighten small tilts where Vision finds a horizon?", False)

    apply_unsure = ask_yes("Apply low-confidence calls too?", False)

    print("\nReading current orientation tags…")
    current = read_orientations(exe, files)
    print(f"Asking Vision about {len(files)} frame(s)…")
    plan = analyse(files, current, want_tilt)

    def wanted(job: dict) -> bool:
        if job["call"] != UPRIGHT:
            return job["confident"] or apply_unsure
        # Levelling alone involves no guess about which way is up, so an undecided
        # frame with a clearly-found horizon is still safe to straighten.
        return bool(job["tilt"])

    jobs = [j for j in plan if wanted(j)]
    if tag_only:
        skipped = [j for j in jobs if j["path"].suffix.lower() not in TAGGABLE]
        jobs = [j for j in jobs if j["path"].suffix.lower() in TAGGABLE]

    print()
    print_table(plan, current, folder)
    unsure = sum(1 for j in plan if not j["confident"] and j["call"] != UPRIGHT)
    if unsure:
        print(f"{unsure} frame(s) marked '?' — Vision wasn't sure"
              + ("; they're included." if apply_unsure else "; they'll be left alone."))
    if tag_only and skipped:
        print(f"{len(skipped)} file(s) have no orientation tag worth writing "
              f"(e.g. PNG) — rerun with option 2 to rotate their pixels.")
    if not jobs:
        print("Nothing to change.")
        return 0

    tilts = sum(1 for j in jobs if j["tilt"])
    how = "by setting the tag only" if tag_only else "by rotating the pixels"
    print(f"\nAbout to fix {len(jobs)} frame(s) {how}"
          + (f" ({tilts} of them also straightened)." if tilts else "."))
    if not ask_yes("Write the changes?", False):
        print("Nothing written — that was a dry run.")
        return 0

    print("\nWriting…", flush=True)
    if tag_only:
        done = write_tags(exe, jobs, current)
        failures = []
    else:
        done, failures = 0, []
        for job in jobs:
            ok, note = rotate_pixels(exe, job, exiftran)
            if ok:
                done += 1
            else:
                failures.append(f"{job['path'].name}: {note}")

    print(f"\nDone: {done} of {len(jobs)} frame(s) fixed.")
    for line in failures:
        print("  ! " + line, file=sys.stderr)
    return 1 if done < len(jobs) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCancelled — nothing was written.")
        sys.exit(130)
