#!/usr/bin/env python3
"""
photos_app.py — what this window asks Photos.app to do.

  * Import finished scans into an album, making the album (and the folders it sits in)
    if it doesn't exist yet.
  * Change the time zone of photos already in the library — the phone that stayed on
    home time, the camera Photos filed under this Mac's zone — through osxphotos
    timewarp, the way set_timezone.py does from a terminal.
  * Replace scans that are already in the library (the window's In Photos mode) with
    copies that carry their camera, lens, ISO and date in the file: export any original
    that isn't on this Mac, import the new copies, give them back what Photos held about
    the old ones — albums, favourite, keywords, title, caption, location — and delete the
    old ones.

Everything else about the library is read straight from its database (library_context.py),
which is instant and can't disturb anything. These can't be done that way: Photos owns
its library and has to make the change itself.

Each request is a separate osascript or Python process with a time limit. Photos busy
indexing an import can sit on an AppleEvent for minutes, and a stuck child can be given up
on where a stuck call inside this process couldn't. The first one asks macOS for
permission to control Photos (System Settings → Privacy & Security → Automation).

Photos can't be told a camera. The camera, lens and ISO it shows are read from the file
when it is imported and never again, so a scan already in the library only gets them by
being imported afresh. Its scripting can't delete a photo either. PhotoKit can, and Photos
asks you before it does; the first time, macOS also asks whether Film may use the library.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

def _helper_command(job: str) -> list[str]:
    """The command prefix for the two jobs Film runs in a child process: "osxphotos" (the
    osxphotos command line, which the caller extends) and "delete" (the PhotoKit delete,
    which takes a listing file). From source that is this Python; in the packaged app
    `sys.executable` is the app itself, so it is asked, by flag, to do the job and exit
    (see run_helper in __main__.py)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, {"osxphotos": "--run-osxphotos", "delete": "--delete-photos"}[job]]
    if job == "osxphotos":
        return [sys.executable, "-m", "osxphotos"]
    return [sys.executable, str(Path(__file__).resolve()), "delete"]


# Photos' scripting ids are the database's UUIDs with a suffix that says what they are.
ALBUM_ID = "{}/L0/040"
FOLDER_ID = "{}/L0/020"
PHOTO_ID = "{}/L0/001"
# Photos takes a while per file — it copies, then thumbnails — so imports go in batches
# with progress between, and each batch has a generous limit.
BATCH = 24
BATCH_SECONDS = 600
# Keywords and album membership are one round trip a photo; these go in larger batches.
TAG_BATCH = 100
# How long Photos' "Delete N photos?" can wait for an answer.
DELETE_SECONDS = 600
# How long Photos gets to open its library, and to answer one question while it does.
OPEN_SECONDS = 90
PROBE_SECONDS = 20

# argv: how many words to add, then them; how many to take out, then them; then the
# photos. Matching ignores case, as Photos' own keyword list does.
_KEYWORDS = """
on run argv
    set i to 1
    set addWords to {}
    repeat ((item i of argv) as integer) times
        set i to i + 1
        copy item i of argv to end of addWords
    end repeat
    set i to i + 1
    set dropWords to {}
    repeat ((item i of argv) as integer) times
        set i to i + 1
        copy item i of argv to end of dropWords
    end repeat
    tell application "Photos"
        with timeout of %d seconds
            repeat with j from (i + 1) to count of argv
                set theItem to media item id (item j of argv)
                set theWords to keywords of theItem
                if theWords is missing value then set theWords to {}
                set kept to {}
                repeat with w in theWords
                    set w to w as text
                    if w is not in dropWords and w is not in addWords then copy w to end of kept
                end repeat
                set kept to kept & addWords
                -- In any order, the same words are no change.
                set changed to (count of kept) is not (count of theWords)
                considering case
                    repeat with w in kept
                        if (w as text) is not in theWords then set changed to true
                    end repeat
                end considering
                if changed then set keywords of theItem to kept
            end repeat
        end timeout
    end tell
end run
""" % BATCH_SECONDS

_ADD_TO_ALBUM = """
on run argv
    set albumID to item 1 of argv
    tell application "Photos"
        with timeout of %d seconds
            set theItems to {}
            repeat with i from 2 to count of argv
                copy media item id (item i of argv) to end of theItems
            end repeat
            add theItems to album id albumID
        end timeout
    end tell
end run
""" % BATCH_SECONDS

# Answers a line for each photo Photos took: its id, a tab, its file name.
_IMPORT = """
on run argv
    set albumID to item 1 of argv
    set fileList to {}
    repeat with i from 2 to count of argv
        copy (POSIX file (item i of argv)) to end of fileList
    end repeat
    set answer to {}
    tell application "Photos"
        with timeout of %d seconds
            -- Never ask about duplicates: the question is a sheet in Photos that nobody
            -- is looking at, and the import waits on it forever. Film keeps its own
            -- note of what it has imported and asks before sending anything twice.
            if albumID is "" then
                set theItems to import fileList skip check duplicates true
            else
                set theItems to import fileList into album id albumID skip check duplicates true
            end if
        end timeout
        if theItems is missing value then return ""
        repeat with theItem in theItems
            copy ((id of theItem) & tab & (filename of theItem)) to end of answer
        end repeat
    end tell
    set AppleScript's text item delimiters to linefeed
    return answer as text
end run
""" % BATCH_SECONDS

# argv: pairs of a photo's id and the folder to put its original in.
_EXPORT = """
on run argv
    tell application "Photos"
        with timeout of %d seconds
            repeat with i from 1 to count of argv by 2
                set theItem to media item id (item i of argv)
                export {theItem} to (POSIX file (item (i + 1) of argv) as alias) with using originals
            end repeat
        end timeout
    end tell
end run
""" % BATCH_SECONDS

# argv: six to a photo — its id, "1" for a favourite, title, caption, then latitude and
# longitude in millionths of a degree ("" for none). Whole numbers, so no locale can read
# the decimal point differently.
_RESTORE = """
on run argv
    tell application "Photos"
        with timeout of %d seconds
            repeat with i from 1 to count of argv by 6
                set theItem to media item id (item i of argv)
                if item (i + 1) of argv is "1" then set favorite of theItem to true
                if item (i + 2) of argv is not "" then set name of theItem to item (i + 2) of argv
                if item (i + 3) of argv is not "" then set description of theItem to item (i + 3) of argv
                if item (i + 4) of argv is not "" then
                    set lat to ((item (i + 4) of argv) as integer) / 1000000
                    set lon to ((item (i + 5) of argv) as integer) / 1000000
                    set location of theItem to {lat, lon}
                end if
            end repeat
        end timeout
    end tell
end run
""" % BATCH_SECONDS

_MAKE = """
on run argv
    -- Not "kind": AppleScript keeps that word for itself, and can't set it (-10006).
    set whatToMake to item 1 of argv
    set theName to item 2 of argv
    set parentID to item 3 of argv
    tell application "Photos"
        if whatToMake is "album" then
            if parentID is "" then
                set made to make new album named theName
            else
                set made to make new album named theName at folder id parentID
            end if
        else
            if parentID is "" then
                set made to make new folder named theName
            else
                set made to make new folder named theName at folder id parentID
            end if
        end if
        return id of made
    end tell
end run
"""


class PhotosRefused(Exception):
    """Photos said no, or never answered. The message is for the window."""


def _explain(stderr: str) -> str:
    text = (stderr or "").strip()
    if "-1743" in text or "Not authorized" in text:
        return ("Photos won't take instructions from Film yet — allow it in System "
                "Settings → Privacy & Security → Automation, then try again.")
    if "-1712" in text:
        return "Photos didn't answer in time — it may be busy importing. Try again shortly."
    return f"Photos refused: {text.splitlines()[-1] if text else 'no reason given'}"


def _running() -> bool:
    return subprocess.run(["pgrep", "-x", "Photos"], capture_output=True).returncode == 0


def ready() -> None:
    """Have Photos open and answering, or raise.

    A script that finds Photos closed starts it without a window, and on macOS 27 Photos
    then waits for ever for a library that only a window opens: it answers nothing, and
    won't quit either. So it is opened the way the Dock does, before any script runs."""
    if not _running():
        opened = subprocess.run(["open", "-a", "Photos"], capture_output=True, text=True)
        if opened.returncode != 0:
            raise PhotosRefused("Photos wouldn't open. Open it yourself, then try again.")
        time.sleep(3)
    deadline = time.monotonic() + OPEN_SECONDS
    while True:
        try:
            # 0 while the library is still opening.
            done = subprocess.run(
                ["osascript", "-e", 'tell application "Photos" to count of media items'],
                capture_output=True, text=True, timeout=PROBE_SECONDS)
        except subprocess.TimeoutExpired:
            done = None
        if done is not None:
            if done.returncode == 0 and done.stdout.strip() not in ("", "0"):
                return
            if "-1743" in done.stderr:
                raise PhotosRefused(_explain(done.stderr))
        if time.monotonic() >= deadline:
            raise PhotosRefused("Photos isn't answering. Force quit it (⌥⌘esc), open it "
                                "again, then try again.")
        time.sleep(1)


def _osascript(script: str, args: list[str], timeout: float) -> str:
    if not _running():
        ready()
    try:
        done = subprocess.run(["osascript", "-", *args], input=script, capture_output=True,
                              text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise PhotosRefused("Photos didn't answer in time — it may be busy. "
                            "Try again shortly.") from exc
    if done.returncode != 0:
        raise PhotosRefused(_explain(done.stderr))
    return done.stdout.strip()


def make(kind: str, name: str, parent_uuid: str = "") -> str:
    """Make an album or a folder (kind "album" / "folder"), at the top level or inside the
    folder given. Returns its UUID."""
    made = _osascript(_MAKE, [kind, name, FOLDER_ID.format(parent_uuid) if parent_uuid else ""],
                      timeout=60)
    return made.split("/", 1)[0]


def import_files(album_uuid: str, files: list[Path], progress=None,
                 taken: dict[Path, str] | None = None) -> dict[Path, str]:
    """Import files into one album, or just the library if it is "", a batch at a time, in
    order. Returns the UUID of the
    photo each file became, for those Photos took. Two files of the same name never share
    a batch, so the name of a new photo says which file it came from.

    `progress(done, total)` is told after each batch. Pass `taken` to keep what went in
    before a batch that Photos refused."""
    taken = {} if taken is None else taken
    batches: list[list[Path]] = []
    for path in files:
        if not batches or len(batches[-1]) >= BATCH or path.name in {f.name for f in batches[-1]}:
            batches.append([])
        batches[-1].append(path)
    done = 0
    for batch in batches:
        answer = _osascript(_IMPORT, [ALBUM_ID.format(album_uuid) if album_uuid else "", *map(str, batch)],
                            timeout=BATCH_SECONDS + 30)
        by_name = {path.name: path for path in batch}
        for line in answer.splitlines():
            ident, _, name = line.partition("\t")
            if ident.strip() and name.strip() in by_name:
                taken[by_name[name.strip()]] = ident.strip().split("/", 1)[0]
        done += len(batch)
        if progress:
            progress(done, len(files))
    return taken


def import_into(album_uuid: str, files: list[Path], progress=None) -> int:
    """Import files into one album, or just the library if it is "". Returns how many
    Photos took."""
    return len(import_files(album_uuid, files, progress))


def set_zone(uuids: list[str], zone: str, keep_clock: bool) -> None:
    """Put library photos in another time zone.

    `keep_clock` keeps the time on the clock (14:30 New York becomes 14:30 Rome): right
    for a camera that only ever knew local time and was filed under the wrong zone. Off,
    the moment stays and the clock moves (14:30 New York becomes 20:30 Rome): right for a
    photo whose instant is true but whose zone label isn't."""
    if not uuids:
        return
    ready()
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as listing:
        listing.write("\n".join(uuids) + "\n")
    command = [*_helper_command("osxphotos"), "timewarp", "--timezone", zone, "--force",
               "--verbose", "--uuid-from-file", listing.name]
    if keep_clock:
        command.append("--match-time")
    try:
        # Somewhere out of the way: if it crashes, it leaves a log in the folder it ran in.
        done = subprocess.run(command, capture_output=True, text=True,
                              timeout=120 + 3 * len(uuids), cwd=tempfile.gettempdir())
    except subprocess.TimeoutExpired as exc:
        raise PhotosRefused("Changing the time zone took too long and was stopped — "
                            "some photos may have changed. Check them in Photos.") from exc
    finally:
        Path(listing.name).unlink(missing_ok=True)
    # It carries on past a photo it can't change and still reports success, so what it
    # said goes in the log, and the caller checks the library.
    print(done.stdout, done.stderr, sep="\n", file=sys.stderr, flush=True)
    if done.returncode != 0:
        raise PhotosRefused(f"osxphotos couldn't change them: {_osxphotos_reason(done)}")


def _osxphotos_reason(done: subprocess.CompletedProcess) -> str:
    """Why osxphotos stopped. After a crash that is the line under "encountered an error";
    the last line only says where to report it."""
    lines = [line.strip() for line in f"{done.stdout or ''}\n{done.stderr or ''}".splitlines()
             if line.strip()]
    for k, line in enumerate(lines[:-1]):
        if "encountered an error" in line:
            return lines[k + 1]
    return lines[-1] if lines else "no reason given"


# ── scans already in the library ────────────────────────────────────────────────

def set_keywords(uuids: list[str], add: list[str], drop: list[str] = ()) -> None:
    """Add keywords to library photos, keeping their others, and take out any of `drop`
    they have: the film a roll was saved with before it was corrected."""
    words = [str(len(add)), *add, str(len(drop)), *drop]
    for start in range(0, len(uuids), TAG_BATCH):
        batch = [PHOTO_ID.format(u) for u in uuids[start:start + TAG_BATCH]]
        _osascript(_KEYWORDS, [*words, *batch], timeout=BATCH_SECONDS + 30)


def add_to_album(album_uuid: str, uuids: list[str]) -> None:
    """Put library photos in an album as well. A photo already in it stays there once."""
    for start in range(0, len(uuids), TAG_BATCH):
        batch = [PHOTO_ID.format(u) for u in uuids[start:start + TAG_BATCH]]
        _osascript(_ADD_TO_ALBUM, [ALBUM_ID.format(album_uuid), *batch],
                   timeout=BATCH_SECONDS + 30)


def export_originals(wanted: dict[str, Path]) -> None:
    """Have Photos write out the originals of photos it keeps only in iCloud, each into
    the folder given for it ({UUID: folder}); it downloads them first."""
    pairs = [part for uuid, folder in wanted.items()
             for part in (PHOTO_ID.format(uuid), str(folder))]
    for start in range(0, len(pairs), 2 * BATCH):
        _osascript(_EXPORT, pairs[start:start + 2 * BATCH], timeout=BATCH_SECONDS + 30)


def restore(jobs: list[dict]) -> None:
    """Give new copies what Photos held about the photos they replace. A job is {"uuid",
    "favorite": bool, "title", "caption", "location": (lat, lon) | None}; only what is
    set is sent."""
    args = []
    for job in jobs:
        where = job.get("location")
        if not (job.get("favorite") or job.get("title") or job.get("caption") or where):
            continue
        args += [PHOTO_ID.format(job["uuid"]), "1" if job.get("favorite") else "",
                 job.get("title") or "", job.get("caption") or "",
                 str(round(where[0] * 1e6)) if where else "",
                 str(round(where[1] * 1e6)) if where else ""]
    for start in range(0, len(args), 6 * TAG_BATCH):
        _osascript(_RESTORE, args[start:start + 6 * TAG_BATCH], timeout=BATCH_SECONDS + 30)


def delete(uuids: list[str]) -> int:
    """Move library photos to Recently Deleted, through PhotoKit. Photos asks you first
    ("Allow Film to delete N photos?"), and the first time macOS asks whether Film may
    use the library at all. Returns how many went; raises if you said no, or nothing
    could be asked."""
    if not uuids:
        return 0
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as listing:
        json.dump(uuids, listing)
    try:
        done = subprocess.run([*_helper_command("delete"), listing.name],
                              capture_output=True, text=True, timeout=DELETE_SECONDS)
    except subprocess.TimeoutExpired as exc:
        raise PhotosRefused("Photos' question about deleting them went unanswered.") from exc
    finally:
        Path(listing.name).unlink(missing_ok=True)
    said = (done.stdout or "").strip().splitlines()
    if done.returncode == 0 and said and said[-1].startswith("deleted "):
        return int(said[-1].split()[1])
    if done.returncode == 3:
        raise PhotosRefused("Film isn't allowed to change your Photos library — allow it in "
                            "System Settings → Privacy & Security → Photos.")
    if done.returncode == 4:
        raise PhotosRefused("You chose not to delete them.")
    last = (done.stderr or "").strip().splitlines()
    raise PhotosRefused(f"PhotoKit couldn't delete them: {last[-1] if last else 'no reason given'}")


def _delete_child(listing: str) -> int:
    """The child delete() runs. Exit 3: no access to the library; 4: you said no."""
    import threading

    import Photos

    level = Photos.PHAccessLevelReadWrite
    status = Photos.PHPhotoLibrary.authorizationStatusForAccessLevel_(level)
    if status == Photos.PHAuthorizationStatusNotDetermined:
        answered = threading.Event()
        Photos.PHPhotoLibrary.requestAuthorizationForAccessLevel_handler_(
            level, lambda _: answered.set())
        answered.wait(DELETE_SECONDS)
        status = Photos.PHPhotoLibrary.authorizationStatusForAccessLevel_(level)
    if status != Photos.PHAuthorizationStatusAuthorized:
        return 3
    ids = [PHOTO_ID.format(u) for u in json.loads(Path(listing).read_text())]
    assets = Photos.PHAsset.fetchAssetsWithLocalIdentifiers_options_(ids, None)
    count = assets.count()
    if count:
        ok, error = Photos.PHPhotoLibrary.sharedPhotoLibrary().performChangesAndWait_error_(
            lambda: Photos.PHAssetChangeRequest.deleteAssets_(assets), None)
        if not ok:
            if error is not None and error.code() == Photos.PHPhotosErrorUserCancelled:
                return 4
            print(error, file=sys.stderr)
            return 1
    print(f"deleted {count}", flush=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "delete":
        sys.exit(_delete_child(sys.argv[2]))
    print("photos_app.py is run by Film, not by hand.", file=sys.stderr)
    sys.exit(2)
