/* Film — the parts every screen shares.

   Three screens. Rolls is a form, and Python owns it: each change goes over and the answer
   comes back. Frames is an editor driven by gestures and keys, so it keeps its own state
   in the page — a drop or a nudge has to land instantly — and hands Python the result to
   remember as it goes and, at the end, to write. Import is a picker over what Python
   knows about the frames and the albums.

   Two modes share the three screens. Folders: scans dropped in, copied, dated and
   imported. In Photos: scans already in the library, dated the same way and updated where
   they are — so the third step is Update rather than Import.

   rolls.js, frames.js, zones.js, import.js and tour.js each hold one part; this file holds
   what they share, and starts the page. */
"use strict";

const $ = (id) => document.getElementById(id);
const api = () => window.pywebview.api;
const esc = (text) => String(text).replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/* What is kept from one launch to the next. Python keeps it: the web view is private, so
   its localStorage goes when the window closes. Nothing is saved until what was kept has
   been read, or the defaults set on the way up would replace it. */
let kept = null;
let unsaved = {};
let saveTimer = 0;
function remember(key, value) {
  if (!kept || kept[key] === value) return;
  kept[key] = unsaved[key] = value;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => { const changes = unsaved; unsaved = {}; ask("remember", changes); }, 250);
}
const recall = (key) => (kept && key in kept ? kept[key] : null);

let screen = "rolls";
let mode = "scans";             // "scans" (Folders) or "library" (In Photos)
let booted = false;
const pointer = { x: 0, y: 0 };

/* ── talking to Python ──────────────────────────────────────────────────── */

async function ask(method, ...args) {
  try {
    return await api()[method](...args);
  } catch (error) {
    toast(String((error && error.message) || error));
    return null;
  }
}

function toast(message) {
  const box = $("toast");
  box.textContent = message;
  box.hidden = false;
  // A popover, shown afresh, so it sits in front of any dialog that is open.
  if (box.showPopover) {
    if (box.matches(":popover-open")) box.hidePopover();
    box.showPopover();
  }
  clearTimeout(box._timer);
  // Long enough to read: a flat few seconds took the longer ones away mid-sentence.
  box._timer = setTimeout(() => { box.hidden = true; }, Math.min(14000, 2600 + message.length * 55));
}

/* Python, from a worker thread: how a copy, a check or an import is getting on. */
window.progress = (text) => {
  const where = { rolls: "summary", frames: "hudWhat", import: "impSummary" }[screen];
  $(where).textContent = text;
};

/* ── time ───────────────────────────────────────────────────────────────────
   Every time in here is wall-clock seconds, counted as if the clock were UTC. A scan's
   time has no zone yet and each library photo's is its own local time, so this is the one
   representation in which both mean what they say — and no daylight-saving change on this
   Mac can lose or double an hour in the arithmetic. */

function toT(iso) {
  const [day, clockPart = "00:00:00"] = iso.split("T");
  const [y, m, d] = day.split("-").map(Number);
  const [hh, mm, ss] = clockPart.split(":").map(Number);
  return Date.UTC(y, m - 1, d, hh || 0, mm || 0, ss || 0) / 1000;
}
const toIso = (t) => new Date(t * 1000).toISOString().slice(0, 19);
const dayOf = (t) => toIso(t).slice(0, 10);
const clock = (t, seconds) => toIso(t).slice(11, seconds ? 19 : 16);
const midnight = (t) => t - (((t % 86400) + 86400) % 86400);
const UTC = { timeZone: "UTC" };
const dayName = (key) => new Date(`${key}T12:00:00Z`).toLocaleDateString(undefined,
  { ...UTC, weekday: "long", day: "numeric", month: "long", year: "numeric" });
const shortDay = (t) => new Date(t * 1000).toLocaleDateString(undefined, { ...UTC, day: "numeric", month: "short" });
// To the minute and no finer: with the whole library on screen, where a frame sits among
// the photos says more than its seconds would.
const longWhen = (t) => new Date(t * 1000).toLocaleDateString(undefined,
  { ...UTC, weekday: "short", day: "numeric", month: "short", year: "numeric" }) + ` ${clock(t)}`;

/* ── time zones ─────────────────────────────────────────────────────────── */

let ZONE_NAMES = [];
let ZONE_FOLDED = new Map();
const FIXED = /^(?:utc|gmt)?\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?$/i;

/* A zone as typed, in the spelling Python uses — or "" if it isn't one. */
function normalZone(raw) {
  const text = String(raw || "").trim();
  if (!text) return "";
  if (/^(utc|gmt|z)$/i.test(text)) return "UTC";
  const named = ZONE_FOLDED.get(text.toLowerCase());
  if (named) return named;
  const fixed = FIXED.exec(text);
  if (fixed && Number(fixed[2]) <= 14 && Number(fixed[3] || 0) < 60) {
    return `${fixed[1]}${fixed[2].padStart(2, "0")}:${(fixed[3] || "00")}`;
  }
  return "";
}

const isFixed = (zone) => /^[+-]\d\d:\d\d$/.test(zone || "");

/* Where a bare offset probably is. Cameras and some phones record only "−4 h", which names
   nowhere, so it is called after the first of these that kept that time on that date:
   −4 h is New York in July and Halifax in January. */
const PLACES = ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles",
  "America/Anchorage", "Pacific/Honolulu", "Europe/London", "Europe/Paris", "Europe/Athens",
  "America/Argentina/Buenos_Aires", "America/Halifax", "America/Phoenix", "America/St_Johns",
  "America/Noronha", "Atlantic/Azores", "Atlantic/Cape_Verde", "Atlantic/Reykjavik",
  "Africa/Lagos", "Africa/Johannesburg", "Africa/Nairobi", "Asia/Tehran", "Asia/Dubai",
  "Asia/Kabul", "Asia/Karachi", "Asia/Kolkata", "Asia/Kathmandu", "Asia/Dhaka", "Asia/Yangon",
  "Asia/Bangkok", "Asia/Shanghai", "Asia/Tokyo", "Australia/Adelaide", "Australia/Darwin",
  "Australia/Sydney", "Australia/Brisbane", "Pacific/Noumea", "Pacific/Auckland",
  "Pacific/Fiji", "Pacific/Tongatapu", "Pacific/Pago_Pago"];
// Wider than the city it is listed under.
const PLACE_TIMES = { "Europe/Paris": "Central European time", "Europe/Athens": "Eastern European time" };

/* The named zones in the library on screen, commonest first, then the rolls' own: a likelier
   answer than the list, so a bare +2 h among Rome photos is Rome. */
let nearbyZones = { lib: null, names: [] };
function zonesNearby() {
  if (nearbyZones.lib !== P.lib) {
    const counts = new Map();
    for (const p of P.lib) if (p.z && p.z !== "UTC" && !isFixed(p.z)) counts.set(p.z, (counts.get(p.z) || 0) + 1);
    nearbyZones = { lib: P.lib, names: [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([z]) => z) };
  }
  return [...nearbyZones.names, ...[...P.rolls.values()].map((r) => r.zone).filter((z) => z && !isFixed(z))];
}

/* The named zone a bare offset stands for on a date, or "" if nowhere keeps that time. */
function placeFor(seconds, t) {
  if (seconds === null || seconds === undefined) return "";
  const when = t ?? (P.lib.length ? P.lib[0].t : Date.now() / 1000);
  return [...zonesNearby(), ...PLACES].find((zone) => offsetOf(zone, when) === seconds) || "";
}

/* "Europe/Rome" → "Rome", "US/Eastern" → "US Eastern", and a bare "-04:00" → "New York
   time": short enough for a tile. `t` is when, since an offset means a different place in
   summer and winter. */
function zoneShort(zone, t) {
  if (!zone) return "";
  if (isFixed(zone)) return offsetName(offsetOf(zone), t);
  if (zone.startsWith("US/")) return zone.replace("/", " ");
  return zone.split("/").pop().replace(/_/g, " ");
}

/* A zone in full where it has a name, and in words where it is only an offset. */
const zoneLong = (zone, t) => (isFixed(zone) ? zoneShort(zone, t) : zone || "");

const offsetFormats = new Map();
/* Seconds east of UTC that a zone stands at on a wall-clock time. Close enough at the
   hour a clock changes, which is all a comparison of zones needs. */
function offsetOf(zone, t) {
  if (!zone) return null;
  if (zone === "UTC") return 0;
  if (isFixed(zone)) {
    const [h, m] = zone.slice(1).split(":").map(Number);
    return (zone[0] === "-" ? -1 : 1) * (h * 3600 + m * 60);
  }
  let format = offsetFormats.get(zone);
  if (!format) {
    try {
      format = new Intl.DateTimeFormat("en-US", { timeZone: zone, hourCycle: "h23", year: "numeric",
        month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
    } catch (error) {
      return null;
    }
    offsetFormats.set(zone, format);
  }
  const parts = Object.fromEntries(format.formatToParts(new Date(t * 1000)).map((p) => [p.type, p.value]));
  const there = Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day),
    Number(parts.hour) % 24, Number(parts.minute), Number(parts.second)) / 1000;
  return Math.round((there - t) / 900) * 900;
}

/* A bare offset in words: "New York time", or "4 h 45 min behind GMT" for one that nowhere
   keeps — a camera's clock set wrong. */
function offsetName(seconds, t) {
  if (seconds === null || seconds === undefined) return "";
  const place = placeFor(seconds, t);
  if (place) {
    return PLACE_TIMES[place] && !zonesNearby().includes(place) ? PLACE_TIMES[place] : `${zoneShort(place)} time`;
  }
  const h = Math.floor(Math.abs(seconds) / 3600), m = Math.round((Math.abs(seconds) % 3600) / 60);
  return `${[h ? `${h} h` : "", m ? `${m} min` : ""].filter(Boolean).join(" ")} ${seconds < 0 ? "behind" : "ahead of"} GMT`;
}

/* ── screens ────────────────────────────────────────────────────────────── */

function setScreen(name) {
  screen = name;
  document.body.dataset.screen = name;
  $("rollsScreen").hidden = name !== "rolls";
  $("framesScreen").hidden = name !== "frames";
  $("importScreen").hidden = name !== "import";
  $("toRolls").classList.toggle("on", name === "rolls");
  $("toFrames").classList.toggle("on", name === "frames");
  $("toImport").classList.toggle("on", name === "import");
  $("toast").hidden = true;       // whatever it said was about the other screen
  closeLightbox();
  remember("filmScreen", name);
}

/* The step buttons. Leaving Rolls saves it — Frames and Import both stand on what it
   writes — and leaving Frames hands Python where everything is. */
async function go(name) {
  if (name === screen) return;
  if (screen === "frames") await savePlaces();
  if (name === "rolls") {
    setScreen("rolls");
    applyState(await ask("state"));
    return firstVisit("rolls");
  }
  if (screen === "rolls") return saveAndContinue(name);
  return name === "frames" ? openFrames() : openImport();
}

function setStepsEnabled(ready) {
  $("toFrames").disabled = !ready;
  $("toImport").disabled = !ready;
}

/* Which mode the window is in, as Python last said. A change of mode is a different set of
   rolls, so whatever the Frames screen had read is read again next time. */
function applyMode(next) {
  if (!next || next === mode && document.body.dataset.mode) return;
  if (next !== mode) { P.range = ""; I.choice = null; I.sel = new Set(); }
  mode = next;
  document.body.dataset.mode = mode;
  $("toImportName").textContent = mode === "library" ? "Update" : "Import";
  $("writeDates").textContent = mode === "library" ? "Set dates…" : "Write dates…";
  for (const button of document.querySelectorAll(".modes button")) {
    button.classList.toggle("on", button.dataset.mode === mode);
    button.setAttribute("aria-checked", String(button.dataset.mode === mode));
  }
}

/* The name a tour goes by: Update has its own, since it does something else. */
const tourFor = (name) => (name === "import" && mode === "library" ? "update" : name);

/* ── how big ──────────────────────────────────────────────────────────────
   Each pane its own: the library wants to show a day at a glance, the strip wants to
   show a roll, and neither should move when the other changes. */

const ZOOMS = {
  lib: { prop: "--tile", steps: [64, 80, 96, 116, 140, 170, 210, 260], start: 3, out: "libZoomOut", in: "libZoomIn" },
  film: { prop: "--ftile", steps: [56, 68, 84, 100, 124, 150, 190, 240], start: 2, out: "filmZoomOut", in: "filmZoomIn" },
  imp: { prop: "--itile", steps: [72, 90, 110, 136, 170, 210, 260], start: 2, out: "impZoomOut", in: "impZoomIn" },
};

function zoom(which, delta) {
  const z = ZOOMS[which];
  z.at = delta === 0 ? z.start : Math.min(Math.max(z.at + delta, 0), z.steps.length - 1);
  applyZoom(which);
}

function applyZoom(which) {
  const z = ZOOMS[which];
  document.documentElement.style.setProperty(z.prop, `${z.steps[z.at]}px`);
  $(z.out).disabled = z.at === 0;
  $(z.in).disabled = z.at === z.steps.length - 1;
  remember(`filmZoom.${which}`, String(z.at));
}

/* ⌘− and ⌘+ size whichever pane the pointer is over. */
function zoomHere() {
  if (screen === "import") return "imp";
  const under = document.elementFromPoint(pointer.x, pointer.y);
  return under && under.closest("#filmPane") ? "film" : "lib";
}

/* ── enlarging ──────────────────────────────────────────────────────────── */

let LB = null;                  // {kind, index}
// Each screen says what can be stepped through, and what to do on the way out.
const LIGHTBOX = {};

const lightboxItems = () => (LB && LIGHTBOX[LB.kind] ? LIGHTBOX[LB.kind].items() : []);

function openLightbox(kind, index) {
  LB = { kind, index };
  if (!lightboxItems()[index]) { LB = null; return; }
  $("lightbox").hidden = false;
  renderLightbox();
}

function renderLightbox() {
  const items = lightboxItems();
  const item = items[LB.index];
  if (!item) return closeLightbox();
  const img = $("lbImage");
  const src = `${item.url}${item.url.includes("?") ? "&" : "?"}px=1800`;
  if (img.getAttribute("src") !== src) img.src = src;
  const turn = item.turn || 0;
  img.style.setProperty("--turn", turn);
  img.classList.toggle("sideways", turn % 2 === 1);
  $("lbCaption").textContent = `${item.caption}   ·   ${LB.index + 1} of ${items.length}`;
  $("lbPrev").disabled = LB.index === 0;
  $("lbNext").disabled = LB.index === items.length - 1;
  $("lbTools").hidden = LB.kind !== "rolls" || !!item.fixed;
}

function stepLightbox(delta) {
  if (!LB) return;
  const next = LB.index + delta;
  if (next < 0 || next >= lightboxItems().length) return;
  LB.index = next;
  renderLightbox();
}

function closeLightbox() {
  if (!LB) return;
  // Leave the selection where the arrows left off.
  const item = lightboxItems()[LB.index];
  const source = LIGHTBOX[LB.kind];
  LB = null;
  $("lightbox").hidden = true;
  $("lbImage").removeAttribute("src");
  if (item && source && source.close) source.close(item);
}

function lightboxKeys(event) {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "r") {
    event.preventDefault();
    return turnLightbox(event.shiftKey ? -1 : 1);
  }
  if (event.key === "Escape" || event.key === " ") { event.preventDefault(); return closeLightbox(); }
  if (event.key === "ArrowLeft") { event.preventDefault(); stepLightbox(-1); }
  if (event.key === "ArrowRight") { event.preventDefault(); stepLightbox(1); }
}

/* ── asking first ───────────────────────────────────────────────────────── */

let pendingAction = null;

function confirmThen({ title, body, warn, go: label, run }) {
  $("confirmTitle").textContent = title;
  $("confirmBody").innerHTML = body;
  $("confirmWarn").textContent = warn || "";
  $("confirmWarn").hidden = !warn;
  $("confirmGo").textContent = label;
  pendingAction = run;
  $("confirm").showModal();
}

/* ══ starting ════════════════════════════════════════════════════════════════ */

async function boot() {
  // pywebview defines its object before it has filled in the methods; it says when.
  if (booted || !window.pywebview || !window.pywebview.api ||
      typeof window.pywebview.api.state !== "function") return;
  booted = true;
  kept = (await ask("remembered")) || {};
  for (const [which, z] of Object.entries(ZOOMS)) {
    const saved = recall(`filmZoom.${which}`);
    if (saved !== null && Number.isFinite(Number(saved))) z.at = Math.min(Math.max(Number(saved), 0), z.steps.length - 1);
    applyZoom(which);
  }
  if (Number(recall("filmStrip"))) setStripWidth(Number(recall("filmStrip")));
  const names = await ask("zones");
  if (names) {
    ZONE_NAMES = names;
    ZONE_FOLDED = new Map(names.map((n) => [n.toLowerCase(), n]));
  }
  applyState(await ask("state"));
  if (names) {
    const mac = S && S.macZone;
    const ordered = mac ? [mac, ...names.filter((n) => n !== mac)] : names;
    $("zoneNames").innerHTML = ordered.map((n) => `<option value="${esc(n)}">${n === mac ? "this Mac" : ""}</option>`).join("");
  }
  // Back where you were: an evening's work picks up on the screen it was left on, as
  // long as there is nothing on Rolls still waiting to be saved.
  const last = recall("filmScreen");
  const pending = S && S.rolls.some((roll) => roll.gearChanged || roll.frames.some((f) => f.turn));
  if (S && S.ready && !S.busy && !pending && (last === "frames" || last === "import")) {
    return last === "frames" ? openFrames() : openImport();
  }
  // In Photos with nothing open yet: straight to the scans — once the tour, if any, is done.
  const pick = () => { if (mode === "library" && S && !S.rolls.length) openScanPicker(); };
  if (!firstVisit("rolls", pick)) pick();
}
window.addEventListener("pywebviewready", boot);

/* A picture that can't be drawn shows as an empty tile, not a broken-image glyph. */
const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEAAAAALAAAAAABAAEAAAI=";
document.addEventListener("error", (event) => {
  const img = event.target;
  if (img.tagName !== "IMG" || img.src === BLANK || img.id === "lbImage") return;
  img.src = BLANK;
}, true);

document.addEventListener("DOMContentLoaded", () => {
  for (const [which, z] of Object.entries(ZOOMS)) {
    z.at = z.start;
    applyZoom(which);
    $(z.out).addEventListener("click", () => zoom(which, -1));
    $(z.in).addEventListener("click", () => zoom(which, 1));
  }

  $("toRolls").addEventListener("click", () => go("rolls"));
  $("toFrames").addEventListener("click", () => go("frames"));
  $("toImport").addEventListener("click", () => go("import"));
  $("tourOpen").addEventListener("click", () => openTour(tourFor(screen)));
  $("feedbackOpen").addEventListener("click", () => api().open_feedback());
  window.addEventListener("pointermove", (event) => { pointer.x = event.clientX; pointer.y = event.clientY; }, true);

  $("toast").addEventListener("click", () => { $("toast").hidden = true; });
  // A clicked button lets go of the keyboard. Presses in the library don't take focus,
  // so otherwise ⏎ meant to finish a drop would press the button again.
  document.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (button && !button.closest("dialog")) button.blur();
  });
  $("lbClose").addEventListener("click", closeLightbox);
  $("lbPrev").addEventListener("click", () => stepLightbox(-1));
  $("lbNext").addEventListener("click", () => stepLightbox(1));
  $("lbLeft").addEventListener("click", () => turnLightbox(-1));
  $("lbRight").addEventListener("click", () => turnLightbox(1));
  $("lightbox").addEventListener("click", (event) => {
    if (!event.target.closest("figure, button")) closeLightbox();
  });
  $("confirm").addEventListener("close", () => {
    const run = pendingAction;
    pendingAction = null;
    if ($("confirm").returnValue === "go" && run) run();
  });

  document.addEventListener("keydown", (event) => {
    if (tourShowing()) return tourKeys(event);
    if (document.querySelector("dialog[open]")) return;      // a dialog has the keys
    if (LB) return lightboxKeys(event);
    const typing = event.target && typeof event.target.matches === "function" && event.target.matches("input");
    if (typing) return screen === "import" ? albumSearchKeys(event) : undefined;
    if (event.key === "?") { event.preventDefault(); return openTour(tourFor(screen)); }
    if (screen !== "rolls" && (event.metaKey || event.ctrlKey) && ["=", "+", "-", "0"].includes(event.key)) {
      event.preventDefault();
      return zoom(zoomHere(), event.key === "-" ? -1 : event.key === "0" ? 0 : 1);
    }
    if (screen === "frames") return framesKeys(event);
    if (screen === "import") return importKeys(event);
    rollsKeys(event);
  });

  // Internal drags are pointer events; the native kind is only ever a Finder drop, which
  // Python handles. These stop the web view navigating to a dropped file.
  document.addEventListener("dragstart", (event) => event.preventDefault());
  document.addEventListener("dragover", (event) => { event.preventDefault(); document.body.classList.add("dragging"); });
  document.addEventListener("dragleave", (event) => { if (event.relatedTarget === null) document.body.classList.remove("dragging"); });
  document.addEventListener("drop", (event) => { event.preventDefault(); document.body.classList.remove("dragging"); });

  wireRolls();
  wireFrames();
  wireZones();
  wireImport();
  wireTour();
  boot();
});
