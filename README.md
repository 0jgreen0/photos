# *Film* — getting scanned film into Photos, correctly

Everything for the trip a roll of film makes between the scanner and your Photos library.
An app, and the terminal tools it is built on, in one folder.

> **Back up first.** Film rewrites metadata inside image files, and its In Photos mode
> changes your Photos library and can move scans to Recently Deleted. It is provided as is,
> with no warranty ([MIT license](LICENSE)). Try one roll before you trust it with a library.

**Just want the app?** Download it from the
[latest release](https://github.com/0jgreen0/film/releases/latest) (macOS 11 or later,
Apple silicon). The build isn't signed by Apple, so the first launch takes one extra step —
[the steps are here](https://www.jackpetergreen.com/work/film.html).
**Feedback, bugs or ideas?** No GitHub account needed:
[send it from the form](https://www.jackpetergreen.com/work/film-feedback.html), or use
**Feedback** in the app's header.

The pieces:

| | |
|---|---|
| **`python film`** (or **Film.app**) | date rolls by dragging their frames onto your library, then import them into an album — or date scans already in Photos, where they are |
| **`python film/set_roll_metadata.py`** | the terminal version: real dates and gear, asked for at the prompt |
| **`python film/auto_rotate.py`** | which way is up, for scans that arrive sideways |
| **`python set_timezone.py`** | put photos already in Photos into another time zone, keeping their times |

They write into the files themselves — never a database — so the corrections survive
export, backup, and every other app. (The exception is scans already in Photos, which
*Film*'s In Photos mode changes in Photos itself.) The terminal tools are dry-run by
default and write nothing until you confirm.

---

## *Film* — the app

To run it from source you need macOS, Python 3 (developed on 3.14), and [Homebrew](https://brew.sh):

```bash
brew install exiftool
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python film
.venv/bin/python film/make_app.py   # builds Film.app beside the project, for the Dock
                                    # (it points at this folder: for you only, not shareable)
```

To build the shareable download instead, see [`packaging/`](packaging/README.md).

Three steps, along the top: **Rolls**, **Frames**, **Import**. Each screen has a short tour
the first time you reach it; **?** (or the `?` key) shows it again, and **Turn off tours**
stops them opening by themselves.

Two modes, switched beside the steps: **Folders**, for scans you drop in (everything
below), and **In Photos**, for scans that are already in your Photos library (see
[In Photos](#in-photos--scans-already-in-your-library)). Each mode keeps its own rolls.

Nothing you do is lost. Every roll you add is **copied into *Film*** —
`~/Library/Application Support/Film/Rolls/` — and every turn, tag and date is written
into the copy, so the folder you dropped is never touched. On the same disk the copy is an
APFS clone and takes no space until something is written. Where every frame is, the pins,
the zones and any turn not yet saved are written down as you go; close the window, or
let it crash, and the next launch opens on the same screen with everything where it was.
**Remove** on a roll deletes its copies (*Film* asks first); dropping the same folder in
again later brings its dates and placements back.

### 1 · Rolls

Drop folders of scans on the window, or **Add folder…**; each folder of images is a roll,
so a trip's folder of five lab folders becomes five rolls. For each one, fill in the
camera, lens, film, ISO, the **time zone** it was shot in and the **From/To** dates. Under
the dates it says how many library photos fall in them — a check that you typed the trip
you meant. **Same for every roll** copies the gear and zone to the others.

As each roll arrives, **Vision checks which way up every frame is** and turns the ones it
is sure of — the same judgement as `auto_rotate.py`. The footer says how far it has got.
A turn shows straight away and isn't written yet: an amber dot marks it. Turn any frame
yourself with its **↺ ↻**, or select some and press `⌘R` / `⇧⌘R`.

**Save & continue** writes the turns (the EXIF Orientation tag; no pixels re-encoded) and
the gear into the copies, after one confirmation listing exactly what goes in.

### 2 · Frames

Your library fills the window, day by day, over the rolls' dates and a day either side —
every photo, those kept only in iCloud as well. A photo with no file on this Mac is drawn
from the small picture Photos keeps of every photo in its own thumbnail table, so it looks
softer than the rest, but it is there, in its place. Because nothing is missing, where a
frame sits among the photos is where it will sit in Photos, and that is what you read: the
tiles carry no times (pointing at one shows it, to the minute), and nothing anywhere shows
seconds.

Each day's header names the **time zone** its photos are in — amber on a day it changes,
`New York → Rome` on the day you flew, `New York + Rome` on a day the two are mixed. The
frames sit in a strip on the right, in shooting order.

**Zones, first.** Arriving with a new stretch of library, *Film* shows the zones it is in,
stretch by stretch: where the zone changes, where two zones are mixed through the same
days, and whether each roll's zone agrees with its library. Each group says which camera
took it. Where a phone and a camera disagree the phone is believed — it sets its zone from
the network, while a camera keeps whatever its clock was set to. **Change…** puts a group
in another zone through Photos (osxphotos `timewarp`), showing what happens to its first
photo either way: *keep the moment* (the default, and what Get Info in Photos does) for a
camera still on home time, *keep the clock time* for one set to local time but filed under
the wrong zone. **Zones** in the header brings the overview back. Afterwards the library is
read again to check every photo changed.

Photos with only an offset recorded (`GMT-0400`) are named after a place that kept that time
on that date — one from your library those days if there is one, so "New York time".

The library pane shows what Photos' own Library shows. The copies Photos makes when you
share to a shared album or an iCloud link are left out: they are snapshots of each photo
as it was shared, with the camera's original zone rather than any you set since, so they
would show the same photo twice, hours apart.

**Placing.**

- **Select frames** in the strip: click, ⇧-click for a run, or sweep across them.
- **Drag them onto a library photo** — the one they were taken beside — or onto a frame
  already placed. Let go over its **left half** and they land before it, over its **right
  half** and they land after it; a bar down that edge shows which while you carry them.
  They go into the gap between that photo and its neighbour, a minute apart in shooting
  order — or closer, if the next photo is less than that away, so they stay in the gap —
  in **that photo's time zone**.
- Straight after a drop: **← →** put them on the other side of the photo; **⇧← ⇧→** slide
  them further, by the step; **↑ ↓** change the step (1 min, 10 min, 1 h, 1 day). Frames
  dropped together keep their spacing. Or type:
  - **minutes** and ⏎ — `5` puts them five minutes after the photo, `-5` five before;
  - a **clock time** and ⏎ — `14:30` puts the first at 14:30 on the photo's day.

  ⏎ or a click elsewhere finishes the drop.
- **Adjust placed frames** by selecting them: **← →** move them by the step, typed minutes
  move them by that much, and a typed clock time puts the first at that time and the rest
  with it.
- **Pin with ⌘-click.** Pinning evens out every frame between it and the nearest pin on
  its roll either side. After that, **moving a pin stretches** the frames between it and
  the next anchor either way — the next pin, or the roll's first or last placed frame —
  keeping their rhythm. A pin can't be moved past them: film is shot in order, so the move
  stops where it would. Drag the first and last frames of a roll beside the right photos,
  ⌘-click the last, and nudge it: everything before it follows.
- **L locks** a frame (pinning it if it wasn't). A locked frame moves on its own, stretching
  nothing, but still can't pass the placed frames beside it. **L** again unlocks.
- **Z sets the time zone** of the selected frames by hand. A frame's zone holds for every
  frame after it on the roll, until one says otherwise; a small label marks each frame
  where the zone changes.
- **⌫** takes frames back out of the library, as does dragging them back onto the strip.
  **⌘Z** / **⇧⌘Z** undo and redo.
- A red **!** marks a frame earlier than one shot before it on the same roll — usually one
  dropped beside the wrong photo. It is never corrected for you.
- **Space** or a double-click enlarges a frame or a photo. The library and the strip each
  have their own **− +**, and **⌘− ⌘+** size whichever is under the pointer.

**Write dates…** writes every frame: the ones you placed exactly where they are, the ones
you didn't spread between the placed frames either side of them (or across the roll's
dates, at either end). Each in its own zone, with the offset Photos reads, no two on the
same second, Finder dates to match.

### 3 · Import

Every frame, by roll, with the date it was written with. Pick frames — click, **⇧-click
across rolls**, ⌘-click to add or drop one, ⌘A for all, or *Select what isn't in Photos
yet* — and choose an album on the right. It lists your albums, newest first, and finds
them as you type. A name that doesn't exist makes a **new album**; `2026/Italy` makes it in
the 2026 folder, and makes the folder too if it isn't there. **No album**, at the top, just
adds them to your library. **New…** (N) makes an album or a folder in Photos straight away,
inside any folder you have. **↻** (R) reads the list from Photos again, as coming back to
the window does.

**Import** sends the frames to Photos in shooting order. If a roll has changed since its
dates were written, they are written first — the confirmation says so. Frames already
imported carry a ✓ and the album's name, and importing one again is pointed out before it
happens.

## In Photos — scans already in your library

Rolls that went into Photos before *Film* existed — saved from a WeTransfer link on a
phone, imported from a lab's download — still carry the day they were scanned, and name the scanner as their camera. **In
Photos** dates them against your library, then replaces each with a copy that has the
real camera, lens, ISO and date in the file.

**Finding them.** **Find scans…** looks through the library for photos whose camera is a
film scanner: a Noritsu (`EZ Controller`, `QSS-…`), a Frontier, a Coolscan, an Epson and
the rest in `set_roll_metadata.py`'s list. It groups them into rolls: scans that arrived
in Photos together are one delivery, and where the lab's file names survive (`000012340001.jpg`
— order 1234, frame 1) a delivery splits into its rolls, each in frame order. Pick the rolls
to work on. A scan that already has a real date — more than a day away from when it was
added — starts where it is, so a roll you dated by hand in Photos is a roll to check, not
to do again.

**Shot order.** A lab scans a strip from one end, so the frame numbers are the order the
roll was shot in. Scans saved into Photos through an iPhone lost them: the phone renames
each file (`IMG_7569.JPG`), and EZ Controller writes no date of its own, so nothing left in
the file says which frame it was. Their order is the order the phone happened to save
them in, and it can't be put back. Those rolls say **Order may be wrong**, and *Film* stops
relying on order for them: pins don't stretch the frames around them, nothing is marked
out of order, and the scans you don't place keep the dates they have rather than being
spread between the ones you do.

**Rolls**, **Frames** and the third step, **Update**, work as in Folders mode, with these
differences:

- A roll asks for the same camera, lens, film, ISO, time zone and dates. Photos turns its
  own photos, so there's nothing to turn.
- The scans you are dating are left out of the library beside them, so none sits next to
  itself.
- **Set dates…** settles the dates in *Film*'s notes; nothing in Photos changes yet.
- **Update** replaces the scans. Photos reads a photo's camera, lens and ISO from its file
  when it is imported, and nothing can change them afterwards, so each scan goes back in
  as a new copy:
  1. Its original is copied out of the library (Photos exports any it keeps only in
     iCloud), under the name it arrived with.
  2. The camera, lens, ISO, date and time zone are written into the file, as in Folders
     mode, with the film as a keyword. A scan you didn't place, in a roll that lost its
     order, keeps the date it has.
  3. The new copy is imported into **Utility/Adjusted Film**, made with the Utility folder
     if it isn't there, and given the old one's albums, favourite, keywords, title,
     caption and location. A rotation made in Photos is written into the file.
  4. Each new copy is read back from the library. Only once its date, zone and camera are
     right does Photos ask, once for the batch, whether to delete the old ones. They stay
     in Recently Deleted for 30 days. If you say no, they are gathered in
     **Utility/Replaced by Film** instead.

  The original is what goes back in, so edits other than rotation (crops, light) are
  dropped. So are named people: Photos finds the faces again and usually recognises
  people it knows, but any it misses need naming again. The new copies aren't in your
  existing Memories, and their date added is the day of the update. Scans already
  replaced, with nothing changed since, are left alone.

A roll in this mode is its scans' UUIDs, kept in
`~/Library/Application Support/Film/library-session.json`, and **Remove** only closes it.
Try one roll first, and have a backup.

### Permissions

macOS asks for each of these once, for Film.app:

- **Documents folder** — only for the app built from source with `make_app.py`, whose
  project lives there. Say yes, or the window won't open. The downloadable app doesn't
  ask.
- **Full Disk Access** (System Settings → Privacy & Security → Full Disk Access → + →
  Film.app) — to read the Photos library. Everything else works without it.
- **Automation → Photos** — the first import or update. Photos does the work; *Film* asks
  it to.
- **Photos** — the first time In Photos deletes the scans it has replaced, and the first
  time you change library photos' time zones.

Opened from the Dock, *Film* writes everything it would have printed to
`~/Library/Logs/Film.log`.

The downloadable app isn't signed by Apple, so macOS also blocks its first launch until
you click **Open Anyway** in System Settings → Privacy & Security, and may ask for the
permissions above again after an update.

---

## set_roll_metadata.py — real dates and gear for a scanned roll

Scans arrive stamped with the date they were *digitised*, not the date they were shot,
so Photos files a 1998 roll under this year. Fixing the date inside Photos only writes to
Photos' own database — the file itself still carries the wrong date everywhere else. This
stamps the real date into the files, **before** you import them.

```bash
brew install exiftool     # the one dependency
python film/set_roll_metadata.py   # everything else is asked for in the terminal
```

It asks for the folder, then offers two date jobs:

1. **Set the roll's date** — you give a date and a seconds-per-frame step (default 60).
   Frames are stamped in filename order, each one step after the last, so Photos keeps
   them in shooting order instead of shuffling an identically-timestamped pile.
2. **Shift the existing dates** — for when the scanner's clock was off. Everything moves
   by the same offset (`+2h30m`, `-45s`, `1y 6mo`, `15:00:00`), so existing spacing is
   preserved. Files with no date are left alone.

**Split across subfolders?** If the roll lives in several folders (`strip A`, `strip B`,
`second half`…), it lists them and asks which order they were *shot* in — alphabetical
rarely is. Numbering them `3,1,2` stamps them in that order, with the step running
continuously across the boundaries. Enter keeps the listed order.

**The gear, optionally.** It then offers to write the camera, lens, film stock and ISO.
These are constants for a roll — one camera, one film — so they're asked once and applied
to every frame:

| you type | where it goes |
| --- | --- |
| `Nikon FM2` | EXIF `Make` + `Model` (one word → `Model` only) |
| `50mm f/1.8 Series E` | EXIF `LensModel` + XMP `Lens` |
| `Kodak Portra 400` | a **keyword** (XMP `Subject` + IPTC `Keywords`) |
| `400` | EXIF `ISO` |

Film has no EXIF field of its own, so it goes in as a keyword — which is also what drives
a Smart Album in Photos. Every
field is skippable with Enter, and re-running the same roll won't stack duplicate keywords.

Dates are written as `AllDates` (DateTimeOriginal + CreateDate + ModifyDate) and, if you
say yes, the Finder created/modified dates too. It prints the full before/after table plus
everything else it's about to write, and **writes nothing unless you confirm** — the
default answer at that prompt is "no".

Handles JPEG, TIFF, PNG, HEIC and the common raw formats; adds an EXIF block to scans
that have none. Originals are overwritten in place, so keep a backup of a roll you can't
re-scan.

---

## auto_rotate.py — which way is up, for scans

A scan has no orientation tag, so nothing downstream knows a portrait frame went through
the scanner on its side. This asks Apple's **Vision** framework — on-device, no cloud, no
new dependencies beyond exiftool — and fixes only what it's sure about.

```bash
python film/auto_rotate.py
```

### How it decides

1. **Face roll.** Vision reports a roll angle for every face it finds; a face lying at
   +90° means the frame needs a quarter turn clockwise. This is the strong signal.
   Face *detection* alone is useless here — Vision finds faces at any rotation with
   near-identical confidence — but the roll angle it reports is unambiguous.
2. **Text**, for frames with no faces: a fast OCR pass at all four rotations. Sideways
   text isn't found at all; upside-down text *is* still "read", as mirrored gibberish, so
   the strings are scored against `/usr/share/dict/words` to tell `SUMMER HOLIDAY` from
   `AvaiioH 83trNVNns`. (The accurate OCR level is no use — it silently corrects
   orientation itself, so every rotation scores the same.)
3. **Undecided** otherwise. A landscape with no face and no text genuinely has no up, and
   a guess is worse than a shrug. Those are marked `?` and left alone unless you opt in.

### How it writes

- **Tag only** (default) — sets the EXIF `Orientation` tag. Not a pixel is touched, so it's
  exactly lossless and instant, and Photos honours it on import. Composes correctly with
  any tag the file already has. Skips PNGs, which have no orientation tag worth writing.
- **Rotate pixels** — for software that ignores the tag. Uses `exiftran` on JPEGs when
  installed (`brew install exiftran`), which is genuinely lossless; otherwise re-encodes at
  quality 95 and copies the metadata across.

Optionally also straightens small tilts (0.4°–8°) using Vision's horizon detector, in
pixel mode only, since that necessarily re-encodes.

Prints the full table — current tag, proposed turn, tilt, and the reason — and **writes
nothing until you confirm**. Re-running is a no-op: fixed frames read as already upright.

---

## How it fits together

All of it sits in `film/`, as plain sibling modules — the app and the terminal scripts
share one engine rather than two that drift apart.

| | |
|---|---|
| `__main__.py` | the app's Python half: rolls, the workspace, the bridge to the page |
| `timeline.py` | zones, filling the gaps between placed frames, unique seconds — pure, no I/O |
| `store.py` | what is kept between runs, a session for each mode, and the copies |
| `photos_app.py` | what Photos is asked to do: import, change a time zone, and date, tag and file scans already in it |
| `set_roll_metadata.py` | the shared engine: file finding, date parsing, gear tags, every exiftool write |
| `auto_rotate.py` | orientation, via Apple Vision |
| `library_context.py` | read-only lookups into the Photos library: photos by date, their zones, albums, and the scans already in it, by roll |
| `thumbs.py` | thumbnails through macOS's decoder — and from Photos' own thumbnail table, for photos only in iCloud — cached, served to the page |
| `web/` | the page: `app.js` (shared), `rolls.js`, `frames.js`, `zones.js`, `import.js`, `tour.js` |
| `make_app.py` | builds Film.app |

Each piece also runs on its own, which is the quickest way to tell what's broken:

```bash
python film/test_timeline.py                 # the arithmetic, and the store
python film/test_film.py                     # the app's Python half on real files (needs exiftool)
python film/library_context.py 2018-07-04    # a day's photos, and what each is drawn from
python film/library_context.py scans         # the scans already in the library, by roll
python film/thumbs.py <folder>               # the thumbnail pipeline
```
