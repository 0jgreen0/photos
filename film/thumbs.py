#!/usr/bin/env python3
"""
thumbs.py — turn any photo on disk into something a web view can show, quickly.

Three problems, all solved here.

First, format. A roll of scans is TIFFs, or DNGs, or 16-bit PNGs — things no browser
will render. macOS's own ImageIO reads all of them (62 formats on this machine, raw
included) and will hand back a downscaled, orientation-corrected JPEG in about ten
milliseconds, which is faster and far less code than decoding them in Python. Pillow is
kept as a fallback for the rare file ImageIO won't open. A video — which the library pane
meets whenever Photos kept no still for a clip — gets a frame taken from it by AVFoundation.

Second, delivery. WKWebView won't load file:// images from a page, and pushing a hundred
base64 thumbnails across the JS bridge every time the slider moves is wasteful — the
context strip re-queries constantly. So a tiny HTTP server runs on the loopback
interface and the page just uses <img src>, which gets browser caching for free.

That server is locked down deliberately: it binds 127.0.0.1 only, on a kernel-assigned
port, behind a random per-session token, and it will only serve paths that have been
explicitly registered. A request can't name a file — it names an opaque id we issued —
so there is no path to traverse.

Third, photos that live only in iCloud. They have no file on this Mac at all, but Photos
keeps a small picture of every photo in its library in a table of its own
(resources/derivatives/thumbs/*.ithmb) — that is how it draws the grid without
downloading anything. Each slot in the table is a BC7-compressed texture with its size at
the end; ImageIO reads BC7 when it is wrapped in a KTX header, so a slot becomes a JPEG
like any other file here (TableSlot).
"""

from __future__ import annotations

import hashlib
import secrets
import struct
import sys
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import Quartz
from Foundation import NSURL, NSData

# PyObjC resolves framework symbols lazily, and that resolution is not thread-safe: two
# threads reaching for the same name at once can race and raise KeyError. Thumbnails are
# rendered from a warming pool and from the server's request threads simultaneously, so
# every symbol used below is pulled into a module global here, on the main thread, at
# import time — after which the lookups are plain dict hits and the race can't happen.
_CGImageSourceCreateWithURL = Quartz.CGImageSourceCreateWithURL
_CGImageSourceCreateWithData = Quartz.CGImageSourceCreateWithData
_NSDataWithBytes = NSData.dataWithBytes_length_
_CGImageSourceGetCount = Quartz.CGImageSourceGetCount
_CGImageSourceCreateThumbnailAtIndex = Quartz.CGImageSourceCreateThumbnailAtIndex
_CGImageDestinationCreateWithURL = Quartz.CGImageDestinationCreateWithURL
_CGImageDestinationAddImage = Quartz.CGImageDestinationAddImage
_CGImageDestinationFinalize = Quartz.CGImageDestinationFinalize
_THUMBNAIL_OPTIONS = {
    Quartz.kCGImageSourceCreateThumbnailFromImageAlways: True,
    # Bake in the EXIF orientation, or half a roll comes out on its side.
    Quartz.kCGImageSourceCreateThumbnailWithTransform: True,
}
_MAX_PIXEL_KEY = Quartz.kCGImageSourceThumbnailMaxPixelSize
_QUALITY_OPTIONS = {Quartz.kCGImageDestinationLossyCompressionQuality: 0.82}

CACHE_DIR = Path.home() / ".cache" / "import_film" / "thumbs"
DEFAULT_SIZE = 400
# What ?px= may ask for. The contact sheet wants small and instant; the enlarged view
# wants enough detail to recognise a place by. Beyond this it would be cheaper to open
# the file itself, and a runaway number would have us re-rendering a 60MP scan in full.
MAX_SIZE = 2400


def _cache_key(src: Path, max_px: int) -> str:
    """Identify a thumbnail by the file's identity, not just its name — so re-scanning
    a frame to the same filename doesn't serve up the old picture."""
    try:
        stat = src.stat()
        stamp = f"{stat.st_mtime_ns}:{stat.st_size}"
    except OSError:
        stamp = "missing"
    return hashlib.sha1(f"{src}|{stamp}|{max_px}".encode()).hexdigest()


def _render_with_imageio(src: Path, dest: Path, max_px: int) -> bool:
    """macOS's own decoder. Handles raw, TIFF, HEIC and the rest without help."""
    source = _CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(str(src)), None)
    if source is None or _CGImageSourceGetCount(source) == 0:
        return False
    image = _CGImageSourceCreateThumbnailAtIndex(
        source, 0, _THUMBNAIL_OPTIONS | {_MAX_PIXEL_KEY: max_px})
    if image is None:
        return False
    return _write_jpeg(image, dest)


def _write_jpeg(image, dest: Path) -> bool:
    destination = _CGImageDestinationCreateWithURL(
        NSURL.fileURLWithPath_(str(dest)), "public.jpeg", 1, None)
    if destination is None:
        return False
    _CGImageDestinationAddImage(destination, image, _QUALITY_OPTIONS)
    return bool(_CGImageDestinationFinalize(destination))


# Some library entries are clips with no still beside them. ImageIO can't read a movie,
# and leaving a broken picture in the pane hides a clue: a video from that afternoon
# dates a roll as well as a photo does.
MOVIE_SUFFIXES = {".mov", ".mp4", ".m4v"}
_movie_lock = threading.Lock()


def _render_movie_still(src: Path, dest: Path, max_px: int) -> bool:
    """A frame from half a second into a video — the very first is often black."""
    if src.suffix.lower() not in MOVIE_SUFFIXES:
        return False
    # Imported on first use rather than at startup, since most libraries' clips do have a
    # still and this never runs. All of it happens under one lock for the reason the
    # Quartz names above are bound up front: PyObjC's lazy lookups aren't thread-safe.
    with _movie_lock:
        try:
            import AVFoundation
            import CoreMedia
        except ImportError:
            return False
        asset = AVFoundation.AVURLAsset.URLAssetWithURL_options_(
            NSURL.fileURLWithPath_(str(src)), None)
        generator = AVFoundation.AVAssetImageGenerator.assetImageGeneratorWithAsset_(asset)
        generator.setAppliesPreferredTrackTransform_(True)     # portrait clips upright
        generator.setMaximumSize_((max_px, max_px))
        # The synchronous call comes back from PyObjC as a bare pointer, so wait on the
        # asynchronous one instead.
        done, frame = threading.Event(), []

        def finished(image, _actual, _error):
            frame.append(image)
            done.set()

        generator.generateCGImageAsynchronouslyForTime_completionHandler_(
            CoreMedia.CMTimeMakeWithSeconds(0.5, 600), finished)
        if not done.wait(10) or frame[0] is None:
            return False
        return _write_jpeg(frame[0], dest)


@dataclass(frozen=True)
class TableSlot:
    """One photo's picture in Photos' own thumbnail table — for a photo with no file here.

    A slot is `size` bytes: BC7 blocks for the picture, then a 16-byte stamp that changes
    whenever Photos redraws the slot, then the width and height as 16-bit little-endian
    numbers, then a four-byte format number (2 in the libraries seen so far). The largest table this library has is 120 pixels on the long side: small,
    but a photo you took is recognisable at that, and it costs no download."""
    table: Path
    index: int
    size: int

    def __str__(self) -> str:
        return f"{self.table}#{self.index}"


TRAILER = 28
# A KTX 1 file holding one BC7 picture (GL_COMPRESSED_RGBA_BPTC_UNORM, base format RGBA).
_KTX_ID = bytes([0xAB, 0x4B, 0x54, 0x58, 0x20, 0x31, 0x31, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A])
_GL_BC7, _GL_RGBA = 0x8E8C, 0x1908


def _read_slot(slot: TableSlot) -> bytes | None:
    try:
        with open(slot.table, "rb") as table:
            table.seek(slot.index * slot.size)
            raw = table.read(slot.size)
    except OSError:
        return None
    return raw if len(raw) == slot.size else None


def slot_dimensions(raw: bytes) -> tuple[int, int]:
    """Width and height of the picture in a slot: two little-endian 16-bit numbers, 12 bytes
    from the slot's end (the last four bytes are a format number, not a pixel count)."""
    return struct.unpack_from("<HH", raw, len(raw) - 12)


def _render_table_slot(raw: bytes, dest: Path, max_px: int) -> bool:
    width, height = slot_dimensions(raw)
    blocks = ((width + 3) // 4) * ((height + 3) // 4)
    if not width or not height or blocks * 16 > len(raw) - TRAILER:
        return False        # an empty slot, or a table laid out some other way
    ktx = _KTX_ID + struct.pack("<13I", 0x04030201, 0, 1, 0, _GL_BC7, _GL_RGBA,
                                width, height, 0, 0, 1, 1, 0)
    ktx += struct.pack("<I", blocks * 16) + raw[:blocks * 16]
    source = _CGImageSourceCreateWithData(_NSDataWithBytes(ktx, len(ktx)), None)
    if source is None or _CGImageSourceGetCount(source) == 0:
        return False
    image = _CGImageSourceCreateThumbnailAtIndex(
        source, 0, _THUMBNAIL_OPTIONS | {_MAX_PIXEL_KEY: min(max_px, max(width, height))})
    return image is not None and _write_jpeg(image, dest)


def _render_with_pillow(src: Path, dest: Path, max_px: int) -> bool:
    try:
        from PIL import Image, ImageOps
        try:
            try:
                import pillow_heif
            except ImportError:
                import pi_heif as pillow_heif      # the packaged app's decode-only build
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        with Image.open(src) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((max_px, max_px))
            image.save(dest, "JPEG", quality=82)
        return True
    except Exception:
        return False


def thumbnail(src: Path | TableSlot, max_px: int = DEFAULT_SIZE) -> Path | None:
    """Path to a cached JPEG thumbnail of `src`, rendering it if we haven't already."""
    if isinstance(src, TableSlot):
        raw = _read_slot(src)
        if raw is None:
            return None
        # Keyed by the slot's own stamp, so a slot Photos has since given to another
        # photo, or redrawn, is never served from the cache as it was.
        key = hashlib.sha1(f"{src}|{raw[-TRAILER:-12].hex()}|{max_px}".encode()).hexdigest()

        def render(staging: Path) -> bool:
            return _render_table_slot(raw, staging, max_px)
    else:
        if not src.is_file():
            return None
        key = _cache_key(src, max_px)

        def render(staging: Path) -> bool:
            return (_render_with_imageio(src, staging, max_px)
                    or _render_movie_still(src, staging, max_px)
                    or _render_with_pillow(src, staging, max_px))

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    dest = CACHE_DIR / f"{key}.jpg"
    if dest.is_file() and dest.stat().st_size:
        return dest

    # Write via a unique temporary name so two threads racing on the same photo can't
    # leave a half-written JPEG behind for the next run to cache-hit on.
    staging = dest.with_suffix(f".{secrets.token_hex(4)}.part")
    try:
        if render(staging):
            staging.replace(dest)
            return dest
    finally:
        staging.unlink(missing_ok=True)
    return None


class ThumbnailServer:
    """Serves registered images to the web view over loopback, and nothing else."""

    def __init__(self, size: int = DEFAULT_SIZE):
        self.size = size
        self.token = secrets.token_urlsafe(16)
        self._paths: dict[str, tuple[Path | TableSlot, TableSlot | None]] = {}
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def register(self, src: Path | TableSlot, fallback: TableSlot | None = None) -> str:
        """Admit one file (or table slot) to the allowlist and return the id the page
        should ask for. If `src` won't render, `fallback` (Photos' own small picture of the
        same photo) is served instead, so a photo is shown rather than left blank."""
        if isinstance(src, Path):
            src = src.resolve()
        key = hashlib.sha1(f"{src}|{fallback}".encode()).hexdigest()[:20]
        with self._lock:
            self._paths[key] = (src, fallback)
        return key

    def url_for(self, src: Path | TableSlot, fallback: TableSlot | None = None) -> str:
        return f"{self.origin}/{self.token}/{self.register(src, fallback)}.jpg"

    def shutdown(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _make_handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass  # the console belongs to the app, not to every image request

            def do_GET(self):
                request = urlparse(self.path)
                parts = request.path.strip("/").split("/")
                if len(parts) != 2 or not secrets.compare_digest(parts[0], server.token):
                    self.send_error(404)
                    return
                with server._lock:
                    entry = server._paths.get(parts[1].removesuffix(".jpg"))
                if entry is None:
                    self.send_error(404)
                    return
                src, fallback = entry

                # ?px= asks for a different size of the same registered file — it can't
                # name anything new, so the allowlist still decides what is servable.
                query = parse_qs(request.query)
                size = server.size
                if query.get("px"):
                    try:
                        size = min(max(int(query["px"][0]), 64), MAX_SIZE)
                    except ValueError:
                        pass

                image = thumbnail(src, size)
                if image is None and fallback is not None:
                    image = thumbnail(fallback, size)
                if image is None:
                    self.send_error(415, "could not render that image")
                    return
                body = image.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(body)))
                # Callers put the file's modification time in the query string, so a
                # URL only repeats while the bytes behind it do — this can cache hard.
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                self.end_headers()
                self.wfile.write(body)

        return Handler


def _main(argv: list[str]) -> int:
    """Standalone check: render every image in a folder and report what came back."""
    import time

    from set_roll_metadata import find_images

    if len(argv) != 2:
        print("usage: python film/thumbs.py <folder of images>")
        return 2
    folder = Path(argv[1]).expanduser()
    files = find_images(folder, recursive=True)
    if not files:
        print(f"No images under {folder}")
        return 1

    print(f"{len(files)} image(s) under {folder}\n")
    failures = []
    start = time.time()
    for path in files:
        began = time.time()
        result = thumbnail(path)
        if result is None:
            failures.append(path)
        print(f"  {'ok ' if result else 'FAIL'}  {(time.time() - began) * 1000:6.0f}ms  {path.name}")
    print(f"\n{len(files) - len(failures)}/{len(files)} rendered "
          f"in {time.time() - start:.1f}s (cache: {CACHE_DIR})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
