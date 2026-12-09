# Building the shareable Film.app

`film/make_app.py` builds an app for *your own* Mac: it points back at this folder and the
Python you have installed. This folder builds the one you can hand to other people — it
carries its own Python, libraries and [exiftool](https://exiftool.org), and runs on any
Apple-silicon Mac with macOS 11 or later.

```bash
python3 -m venv ~/film-build-env
~/film-build-env/bin/pip install -r packaging/requirements-build.txt
~/film-build-env/bin/python packaging/build_app.py
```

That writes `dist/Film.app`, `dist/Film-<version>-arm64.zip` and a `.sha256` file beside
it. (`build/`, `dist/` and `packaging/cache/` are not committed.) The version comes from
[`film/version.py`](../film/version.py); change it there.

## How it differs from running from source

- **exiftool** is downloaded once (version and SHA-256 pinned in `build_app.py`) and
  placed inside the app. Film finds that copy before any on your `PATH`.
- **Helper jobs.** From source, Film starts `python -m osxphotos` and a PhotoKit delete
  script in child processes. Inside the app there is no separate Python, so the app starts
  *itself* with `--run-osxphotos …` / `--delete-photos <file>` (`run_helper` in
  `film/__main__.py`, `_helper_command` in `film/photos_app.py`).
- **HEIC** is decoded by `pi-heif`, not `pillow-heif`. The latter ships an HEIC *encoder*
  (x265) that is under the GPL; Film never encodes HEIC in the app.
- **Log:** `~/Library/Logs/Film.log`, written by the app itself.

## Not signed by Apple

The build is signed *ad hoc*, which is what `codesign -s -` does without a Developer ID.
Anyone opening it for the first time sees "Apple could not verify…". They open
**System Settings → Privacy & Security**, scroll to the message about Film, click **Open
Anyway**, and confirm. The same screen is where Photos and Full Disk Access are granted.
Each new build has a new ad-hoc identity, so macOS may ask for those permissions again
after an update.

Signing and notarizing properly needs an Apple Developer Program membership (US$99 a
year): sign with a Developer ID Application certificate instead of `-`, then
`xcrun notarytool submit … --wait` and `xcrun stapler staple Film.app`.

## When a build misbehaves

Run it from a terminal to see what it prints: `dist/Film.app/Contents/MacOS/Film`. A
missing module or data file shows up as a traceback; add the package to the collection
list in `film.spec`. Test the helper jobs without a window:

```bash
dist/Film.app/Contents/MacOS/Film --run-osxphotos --version
```
