/* Film — 2 · Frames. The library, with the frames placed among its photos.

   Every photo in the library from those days is here, those kept only in iCloud too, so
   where a frame sits among them is where it will sit in Photos. That is what you read:
   tiles carry no time of their own (pointing at one shows it), and a drop lands on the
   side of the photo you let go on, in the gap between it and its neighbour. */
"use strict";

/* How far the arrows move a frame. ↑ and ↓ go a size up or down; a typed number of
   minutes, or a clock time, says exactly. */
const STEPS = [60, 600, 3600, 86400];
const STEP_NAMES = { 60: "1 min", 600: "10 min", 3600: "1 h", 86400: "1 day" };
// Frames dropped beside a photo together are at most this far apart, in shooting order —
// closer where the gap to the next photo is smaller, so they stay in it.
const GAP = 60;

const P = {
  frames: [],                   // every frame, in shooting order: {id, roll, url, seq, t, pinned, locked, zone, …}
  byId: new Map(),
  byRoll: new Map(),            // roll id → its frames, in shooting order
  rolls: new Map(),
  lib: [],                      // the library photos, in time order: {t, url, fav, id, z, o, i}
  libMessage: "",
  range: "",
  libSpan: null,
  days: new Map(),              // "YYYY-MM-DD" → {sec, grid, n, z, lib, key}
  dayKeys: [],
  sel: new Set(),
  anchor: null,                 // where a ⇧-click range starts
  attach: null,                 // the drop the arrows are still adjusting: {ids, t, side, offset, shift, key, el}
  step: 60,
  typed: null,                  // minutes or a clock time being typed, as text
  undo: [],
  redo: [],
  drops: 0,
  saveTimer: null,
  focusLib: null,               // the library photo last clicked, for space
  lastTouched: "film",
};

const PIN = `<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M9.8 1.2l5 5-1.4 1.4-.9-.6-2.6 2.6.3 3.1-1.4 1.4-2.9-2.9-3.6 3.6-1-1 3.6-3.6-2.9-2.9 1.4-1.4 3.1.3 2.6-2.6-.6-.9z"/></svg>`;
const LOCK = `<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M4.5 7V5a3.5 3.5 0 0 1 7 0v2h.5a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1zm1.6 0h3.8V5a1.9 1.9 0 0 0-3.8 0z"/></svg>`;
const frameBits = `<span class="when"></span><span class="pin">${PIN}</span><span class="lock">${LOCK}</span>` +
  `<span class="late" title="Earlier than a frame shot before it on the same roll">!</span><span class="zchip"></span>`;

async function openFrames() {
  const data = await ask("placement");
  if (!data) return;
  applyMode(data.mode);
  setScreen("frames");
  P.frames = data.frames.map((f, seq) => ({
    id: f.id, roll: f.roll, url: f.url, seq,
    t: f.t ? toT(f.t) : null, pinned: !!f.pinned, locked: !!f.locked, zone: f.zone || "",
    ez: "", run: null, zoneChange: false, zoneFrom: null, out: false, filmEl: null, libEl: null,
  }));
  P.byId = new Map(P.frames.map((f) => [f.id, f]));
  P.byRoll = new Map();
  for (const f of P.frames) {
    if (!P.byRoll.has(f.roll)) P.byRoll.set(f.roll, []);
    P.byRoll.get(f.roll).push(f);
  }
  P.rolls = new Map(data.rolls.map((roll) => [roll.id, roll]));
  Object.assign(P, { sel: new Set(), anchor: null, attach: null, typed: null, undo: [], redo: [] });
  renderStrip();

  const range = `${data.range.start}/${data.range.end}`;
  let fresh = false;
  if (range !== P.range) {
    $("library").innerHTML = `<p class="lib-empty">Reading your library…</p>`;
    await loadLibrary(data.range.start, data.range.end);
    P.range = range;
    fresh = true;
  }
  renderLibrary();
  changed(false);
  const first = P.frames.find((f) => f.libEl);
  if (first) first.libEl.scrollIntoView({ block: "center" });
  else $("library").scrollTop = 0;
  // On arriving with a new stretch of library: the tour the first time, and then a look
  // at which zones the library is in, before any frame is dropped beside them.
  const touring = firstVisit("frames", () => { if (fresh) showZones(true); });
  if (!touring && fresh) showZones(true);
}

async function loadLibrary(start, end) {
  const lib = await ask("library", start, end);
  P.lib = ((lib && lib.photos) || []).map((p, i) => ({ t: toT(p.t), url: p.url, fav: p.fav, id: p.id, z: p.z || "", o: p.o, cam: p.cam || "", i }));
  P.libMessage = (lib && lib.message) || "";
  P.libSpan = [start, end];
  P.libPending = (lib && lib.pending) || 0;
  watchPictures();
}

/* Photos kept only in iCloud arrive at full size a few at a time. Ask again every few
   seconds while any are pending, and swap each picture in as it lands. Stops when the
   dates change, since the page will have been reloaded for those. */
let pictureTimer = null;
function watchPictures() {
  clearTimeout(pictureTimer);
  if (!P.libPending) return;
  const [start, end] = P.libSpan;
  pictureTimer = setTimeout(async () => {
    const lib = await ask("library", start, end);
    if (!P.libSpan || P.libSpan[0] !== start || P.libSpan[1] !== end) return;
    const fresh = new Map(((lib && lib.photos) || []).map((p) => [p.id, p]));
    for (const photo of P.lib) {
      const next = fresh.get(photo.id);
      if (!next || next.url === photo.url) continue;
      photo.url = next.url;
      const tile = document.querySelector(`#library .tile.lib[data-id="${CSS.escape(photo.id)}"]`);
      if (!tile) continue;
      const img = document.createElement("img");
      img.alt = "";
      img.loading = "lazy";
      img.decoding = "async";
      img.src = next.url;
      const old = tile.querySelector("img, .nopic");
      if (old) old.replaceWith(img); else tile.prepend(img);
    }
    P.libPending = (lib && lib.pending) || 0;
    watchPictures();
  }, 4000);
}

/* ── the film strip ── */

function renderStrip() {
  // The grid sits inside the scroller rather than being it: as a fixed-height grid,
  // WebKit squeezed the rows shorter than the square tiles and they overlapped.
  $("film").innerHTML = `<div class="strip-grid">${P.frames.map((f) =>
    `<div class="tile" data-id="${f.id}"><img src="${f.url}" alt="" loading="lazy">${frameBits}</div>`).join("")}</div>`;
  $("film").querySelectorAll(".tile").forEach((el) => { P.byId.get(el.dataset.id).filmEl = el; });
}

/* ── the library, with the placed frames among its photos ── */

function renderLibrary() {
  const box = $("library");
  P.days = new Map();
  P.dayKeys = [];
  const groups = new Map();
  for (const photo of P.lib) {
    const key = dayOf(photo.t);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(photo);
  }
  let html = P.libMessage ? `<p class="lib-note">${esc(P.libMessage)}</p>` : "";
  if (!P.lib.length) {
    const [from, to] = (P.libSpan || ["", ""]).map((d) => d && dayName(d));
    html += `<div class="lib-empty"><h2>Nothing in your library from ${esc(from)} to ${esc(to)}</h2>
      <p>With no photos to drop frames beside, they are spread across each roll's dates when you
      write them. Check the rolls' dates if that's not right.</p></div>`;
  }
  for (const [key, photos] of groups) {
    const zones = dayZones(photos);
    html += `<section class="day" data-day="${key}" data-lib="${photos.length}">
      <h3 class="day-head"><span>${dayName(key)}</span><span class="dz${zones.moved ? " moved" : ""}" title="${esc(zones.title)}">${esc(zones.label)}</span><span class="n"></span></h3>
      <div class="grid">${photos.map((p) => `<div class="tile lib${p.fav ? " fav" : ""}" data-t="${p.t}" data-i="${p.i}" data-id="${esc(p.id)}">${p.url ? `<img src="${p.url}" alt="" loading="lazy" decoding="async">` : `<div class="nopic"></div>`}<span class="when">${clock(p.t)}</span></div>`).join("")}</div>
    </section>`;
  }
  box.innerHTML = html;
  box.querySelectorAll(".day").forEach((sec) => {
    const day = { sec, key: sec.dataset.day, grid: sec.querySelector(".grid"), n: sec.querySelector(".n"), lib: Number(sec.dataset.lib) };
    P.days.set(day.key, day);
    P.dayKeys.push(day.key);
  });
  P.focusLib = null;
  const touched = new Set(P.days.values());
  for (const f of P.frames) {
    f.libEl = null;
    if (f.t !== null) seat(f, touched);
  }
  settle(touched);
}

/* The zones a day's photos are in: "Rome", "New York → Rome" on the day you flew, or
   "New York + Rome" on a day the two are mixed all through — a camera that never learnt
   where it was. A change of clock for daylight saving isn't a move. */
function dayZones(photos) {
  const byOffset = new Map(), order = [];
  for (const p of photos) {
    if (p.o === null || p.o === undefined) continue;
    if (!byOffset.has(p.o)) byOffset.set(p.o, []);
    byOffset.get(p.o).push(p);
    if (order[order.length - 1] !== p.o) order.push(p.o);
  }
  const names = new Map([...byOffset].map(([o, list]) => [o, zoneShort(bestName(list), list[0].t) || offsetName(o, list[0].t)]));
  const distinct = [...new Set(order)];
  const labels = [...new Set(distinct.map((o) => names.get(o)))];
  const mixed = order.length > distinct.length;
  return {
    label: labels.join(mixed ? " + " : " → "),
    moved: labels.length > 1,
    title: distinct.map((o) => `${names.get(o)}: ${plural(byOffset.get(o).length, "photo")}`).join("\n"),
  };
}

/* The day a time falls on, made if no library photo was taken that day. */
function dayFor(key) {
  let day = P.days.get(key);
  if (day) return day;
  const sec = document.createElement("section");
  sec.className = "day";
  sec.dataset.day = key;
  sec.innerHTML = `<h3 class="day-head"><span>${dayName(key)}</span><span class="dz"></span><span class="n"></span></h3><div class="grid"></div>`;
  const at = P.dayKeys.findIndex((k) => k > key);
  $("library").insertBefore(sec, at < 0 ? null : P.days.get(P.dayKeys[at]).sec);
  P.dayKeys.splice(at < 0 ? P.dayKeys.length : at, 0, key);
  day = { sec, key, grid: sec.querySelector(".grid"), n: sec.querySelector(".n"), lib: 0 };
  P.days.set(key, day);
  return day;
}

/* Put a frame's tile where its time says, among the library photos — or take it out of
   the library if it has no time. Library photos come before a frame on the same second,
   and frames on the same second go in shooting order. */
function seat(f, touched) {
  const oldDay = f.libEl && f.libEl.parentNode ? P.days.get(f.libEl.closest(".day").dataset.day) : null;
  if (f.t === null) {
    if (f.libEl) f.libEl.remove();
    f.libEl = null;
    if (oldDay) touched.add(oldDay);
    return;
  }
  if (!f.libEl) {
    f.libEl = document.createElement("div");
    f.libEl.className = "tile frame";
    f.libEl.dataset.id = f.id;
    f.libEl.innerHTML = `<img src="${f.url}" alt="" decoding="async">${frameBits}`;
  }
  const day = dayFor(dayOf(f.t));
  let before = null;
  for (const child of day.grid.children) {
    if (child === f.libEl) continue;
    const t = Number(child.dataset.t);
    const later = t !== f.t ? t > f.t
      : child.classList.contains("frame") && P.byId.get(child.dataset.id).seq > f.seq;
    if (later) { before = child; break; }
  }
  if (f.libEl.parentNode !== day.grid || f.libEl.nextSibling !== before) day.grid.insertBefore(f.libEl, before);
  f.libEl.dataset.t = f.t;
  touched.add(day);
  if (oldDay && oldDay !== day) touched.add(oldDay);
}

/* After frames have moved: drop the days only a frame was holding open, and recount. */
function settle(touched) {
  for (const day of touched) {
    if (!day) continue;
    if (!day.lib && !day.grid.children.length) {
      day.sec.remove();
      P.days.delete(day.key);
      P.dayKeys = P.dayKeys.filter((k) => k !== day.key);
      continue;
    }
    const frames = day.grid.querySelectorAll(".frame").length;
    day.n.innerHTML = [
      day.lib ? plural(day.lib, "photo") : "",
      frames ? `<b>${plural(frames, "frame")}</b>` : "",
    ].filter(Boolean).join(" · ");
  }
}

/* ── moving frames, and what the pins say about it ───────────────────────────
   Film is shot in order, and a pin is a frame you are sure of. So a pinned frame can't
   be moved past the frames that hold it in the roll's order — a move that would take it
   there is cut short — and as it moves, the frames between it and the next anchor either
   side stretch to follow, keeping their rhythm. An anchor is the next pin that way, or,
   with none, the roll's first or last placed frame. A locked pin moves on its own,
   stretching nothing, but still can't pass the placed frames beside it. Frames that
   aren't pinned go wherever they are put; one that ends up out of order is marked.

   All of that rests on knowing the order a roll was shot in. A roll an iPhone saved into
   Photos has lost it, so on such a roll pins hold nothing in place and stretch nothing,
   and nothing is marked out of order: each frame goes exactly where it is put. */

const ordered = (f) => (P.rolls.get(f.roll) || {}).ordered !== false;

/* The frames between a pinned frame and its anchor one way along its roll (dir −1 or 1),
   nearest first — or null when nothing placed lies that way. */
function reachOf(f, dir, moving) {
  if (!ordered(f)) return null;
  const list = P.byRoll.get(f.roll);
  const between = [];
  for (let i = list.indexOf(f) + dir; i >= 0 && i < list.length; i += dir) {
    const g = list[i];
    if (g.pinned || moving.has(g)) return { anchor: g, between };
    between.push(g);
  }
  let far = -1;
  between.forEach((g, n) => { if (g.t !== null) far = n; });
  return far < 0 ? null : { anchor: between[far], between: between.slice(0, far) };
}

/* The placed frame beside a locked one, one way along its roll. */
function neighbourOf(f, dir, moving) {
  if (!ordered(f)) return null;
  const list = P.byRoll.get(f.roll);
  for (let i = list.indexOf(f) + dir; i >= 0 && i < list.length; i += dir) {
    const g = list[i];
    if (g.t !== null && !moving.has(g)) return { anchor: g, between: [] };
  }
  return null;
}

/* Move `list` to timeOf(frame, k), within what the pins allow. Returns a sentence if the
   move was cut short, or "". */
function place(list, timeOf) {
  const moving = new Set(list);
  const old = new Map(list.map((f) => [f, f.t]));
  const want = list.map((f, k) => timeOf(f, k));
  // How far the whole move may be shifted and still keep every pin between its anchors.
  let lo = -Infinity, hi = Infinity;
  list.forEach((f, k) => {
    if (!f.pinned || want[k] === null) return;
    for (const dir of [-1, 1]) {
      const reach = f.locked ? neighbourOf(f, dir, moving) : reachOf(f, dir, moving);
      if (!reach || moving.has(reach.anchor) || reach.anchor.t === null) continue;
      const margin = reach.between.length + 1;
      if (dir < 0) lo = Math.max(lo, reach.anchor.t + margin - want[k]);
      else hi = Math.min(hi, reach.anchor.t - margin - want[k]);
    }
  });
  const shift = lo <= hi ? Math.min(Math.max(0, lo), hi) : 0;
  const touched = new Set();
  list.forEach((f, k) => { f.t = want[k] === null ? null : want[k] + shift; seat(f, touched); });

  for (const f of list) {
    if (!f.pinned || f.locked || f.t === null || old.get(f) === null) continue;
    for (const dir of [-1, 1]) {
      const reach = reachOf(f, dir, moving);
      if (!reach) continue;
      const a = reach.anchor;
      // Two pins moving together share the stretch between them; do it once.
      if (dir > 0 && moving.has(a) && a.pinned && !a.locked) continue;
      stretch(a, f, reach.between, old, touched);
    }
  }
  settle(touched);
  if (!shift) return "";
  return list.some((f) => f.locked)
    ? "A locked frame can't pass the placed frames either side of it — it went as far as it could."
    : "A pinned frame can't pass the frames that hold it in shooting order — it went as far as it could.";
}

/* Re-time the frames between anchor `a` and pin `p` in proportion: a frame a third of the
   way from one to the other before the move is a third of the way after it. */
function stretch(a, p, between, old, touched) {
  const aOld = old.has(a) ? old.get(a) : a.t, pOld = old.get(p);
  if (aOld === null || pOld === null || a.t === null) return;
  if (aOld === a.t && pOld === p.t) return;
  const span = pOld - aOld;
  for (const g of between) {
    if (g.t === null) continue;
    const ratio = span ? (g.t - aOld) / span : (g.seq - a.seq) / (p.seq - a.seq);
    g.t = Math.round(a.t + ratio * (p.t - a.t));
    seat(g, touched);
  }
}

/* ── after every change ── */

/* Each frame's zone is its own if it has one, else the one before it on the roll, else
   the roll's. Film is shot in order, so a frame earlier than one shot before it on the
   same roll was probably dropped beside the wrong photo: it is marked, never corrected.

   Frames on the same clock are one run, however each one's zone is spelt: dropped beside
   phone and camera photos by turns, a roll shot in New York is "America/New_York" and
   "-04:00" by turns too, and that isn't a journey. A run takes a place's name if any frame
   in it has one. `ez` is still what gets written. */
function markOrder() {
  for (const [rollId, list] of P.byRoll) {
    let latest, zone = (P.rolls.get(rollId) || {}).zone || "", run = null, t = null;
    const inOrder = (P.rolls.get(rollId) || {}).ordered !== false;
    for (const f of list) {
      zone = f.zone || zone;
      f.ez = zone;
      t = f.t ?? t;
      f.zoneChange = run !== null && !sameClock(run, zone, t);
      if (!run || f.zoneChange) run = { zone, t };
      else if (isFixed(run.zone) && !isFixed(zone)) run.zone = zone;
      f.run = run;
      f.out = false;
      if (f.t === null || !inOrder) continue;
      if (latest !== undefined && f.t < latest) f.out = true;
      else latest = f.t;
    }
  }
}

/* Whether a zone carries on a run. Two named places never do, even on the same time: Rome
   then Berlin is a journey. */
function sameClock(run, zone, t) {
  if (zone === run.zone) return true;
  if (!zone || !run.zone || !(isFixed(zone) || isFixed(run.zone))) return false;
  if (offsetOf(zone, t ?? run.t) === offsetOf(run.zone, t ?? run.t)) return true;
  // -04:00 then -05:00 is New York either side of the clocks changing.
  const place = (z, when) => (isFixed(z) ? placeFor(offsetOf(z), when) : z);
  return place(zone, t) !== "" && place(zone, t) === place(run.zone, run.t);
}

/* The name a frame's zone goes by: its run's. */
const runName = (f) => (f.run ? zoneShort(f.run.zone, f.run.t) : "");

function refresh(f) {
  const selected = P.sel.has(f.id);
  for (const el of [f.filmEl, f.libEl]) {
    if (!el) continue;
    el.classList.toggle("selected", selected);
    el.classList.toggle("pinned", f.pinned);
    el.classList.toggle("locked", f.locked);
    el.classList.toggle("out", f.out);
    const chip = el.querySelector(".zchip");
    const text = f.zoneChange ? runName(f) : "";
    if (chip.textContent !== text) chip.textContent = text;
  }
  if (f.filmEl) {
    f.filmEl.classList.toggle("placed", f.t !== null);
    f.filmEl.querySelector(".when").textContent = f.t === null ? "" : shortDay(f.t);
  }
  if (f.libEl) f.libEl.querySelector(".when").textContent = clock(f.t);
}

function changed(save = true) {
  markOrder();
  P.frames.forEach(refresh);
  document.querySelectorAll(".tile.anchor").forEach((el) => el.classList.remove("anchor"));
  if (P.attach && P.attach.el) P.attach.el.classList.add("anchor");
  renderHud();
  const placed = P.frames.filter((f) => f.t !== null).length;
  const pins = P.frames.filter((f) => f.pinned).length;
  $("placedCount").textContent = `${placed} of ${plural(P.frames.length, "frame")} placed` + (pins ? ` · ${pins} pinned` : "");
  $("filmCount").textContent = placed === P.frames.length ? "all placed" : `${P.frames.length - placed} to place`;
  $("undo").disabled = !P.undo.length;
  if (save) scheduleSave();
}

/* ── remembering ── */

function placesPayload() {
  const out = {};
  for (const f of P.frames) {
    out[f.id] = f.t === null && !f.zone ? null : [f.t === null ? null : toIso(f.t), f.pinned, f.locked, f.zone];
  }
  return out;
}

function scheduleSave() {
  clearTimeout(P.saveTimer);
  P.saveTimer = setTimeout(savePlaces, 600);
}

async function savePlaces() {
  if (!P.saveTimer) return;
  clearTimeout(P.saveTimer);
  P.saveTimer = null;
  await ask("save_places", placesPayload());
}

/* ── undo ── */

/* `key` folds a run of the same adjustment into one step: a drop and every arrow press
   that fine-tunes it are undone together, as is a run of nudges to one selection. */
function snapshot(key = null) {
  const top = P.undo[P.undo.length - 1];
  if (key && top && top.key === key) return;
  P.undo.push({ key, state: P.frames.map((f) => [f.t, f.pinned, f.locked, f.zone]) });
  if (P.undo.length > 300) P.undo.shift();
  P.redo = [];
}

function restore(state) {
  const touched = new Set();
  P.frames.forEach((f, k) => {
    const [t, pinned, locked, zone] = state[k];
    Object.assign(f, { pinned, locked, zone });
    if (f.t !== t) { f.t = t; seat(f, touched); }
  });
  settle(touched);
}

function undo(back = true) {
  const from = back ? P.undo : P.redo, to = back ? P.redo : P.undo;
  const step = from.pop();
  if (!step) return;
  to.push({ key: null, state: P.frames.map((f) => [f.t, f.pinned, f.locked, f.zone]) });
  if (P.undo.length) P.undo[P.undo.length - 1].key = null;
  restore(step.state);
  P.attach = null;
  P.typed = null;
  changed();
}

/* ── selecting ── */

const selectedFrames = () => P.frames.filter((f) => P.sel.has(f.id));

function select(ids, keepAttach = false) {
  P.sel = new Set(ids);
  if (!keepAttach) P.attach = null;
  P.typed = null;
  changed(false);
}

function rangeIds(fromId, toId) {
  const a = P.byId.get(fromId).seq, b = P.byId.get(toId).seq;
  return P.frames.slice(Math.min(a, b), Math.max(a, b) + 1).map((f) => f.id);
}

/* Bring the selection into view in the other pane: picked in the strip, find it in the
   library; picked in the library, find it in the strip. */
function reveal(inLibrary) {
  const list = selectedFrames();
  if (inLibrary) {
    const f = list.filter((x) => x.libEl).sort((a, b) => a.t - b.t)[0];
    if (f) f.libEl.scrollIntoView({ block: "nearest" });
  } else if (list[0]) {
    list[0].filmEl.scrollIntoView({ block: "nearest" });
  }
}

/* ── placing ── */

/* The zone a drop target was shot in: a library photo's own, or a placed frame's. */
function targetZone(tile) {
  if (tile.dataset.id) {
    const f = P.byId.get(tile.dataset.id);
    return { zone: f ? f.ez : "", from: f ? f.zoneFrom : null };
  }
  const photo = P.lib[Number(tile.dataset.i)];
  return { zone: photo ? photo.z : "", from: photo ? photo.id : null };
}

/* Frames dropped on a photo — or on a frame already placed — go on the side of it you let
   go on, in the gap between it and the next photo that way: a minute apart in shooting
   order, or closer if the gap is smaller, so the order you see is the order Photos will
   have. They take the zone the photo was taken in. Then ← → put them on the other side,
   ⇧← ⇧→ slide them further by the step, and a typed number or clock time says exactly
   where. */
function dropOn(target, ids, side = 1) {
  const list = ids.map((id) => P.byId.get(id)).sort((a, b) => a.seq - b.seq);
  P.drops += 1;
  const key = `drop${P.drops}`;
  snapshot(key);
  const { zone, from } = targetZone(target);
  if (zone) list.forEach((f) => { f.zone = zone; f.zoneFrom = from; });
  // offset null: fitted into the gap beside the photo. A number: the nearest frame that
  // many seconds from it, the rest a minute apart. shift: what ⇧← ⇧→ have added since.
  P.attach = { ids: list.map((f) => f.id), t: Number(target.dataset.t), side, offset: null, shift: 0, key, el: target };
  P.sel = new Set(P.attach.ids);
  P.typed = null;
  lay();
}

/* The time of the next tile along from `el` one way (−1 earlier, 1 later) — a library
   photo or a placed frame, but none of the frames being moved — or null at the end. */
function besideTime(el, dir, moving) {
  let day = P.days.get(el.closest(".day").dataset.day);
  let at = el;
  for (;;) {
    at = at ? (dir > 0 ? at.nextElementSibling : at.previousElementSibling) : null;
    while (!at) {
      const k = P.dayKeys.indexOf(day.key) + dir;
      if (k < 0 || k >= P.dayKeys.length) return null;
      day = P.days.get(P.dayKeys[k]);
      at = dir > 0 ? day.grid.firstElementChild : day.grid.lastElementChild;
    }
    if (at.dataset.id && moving.has(at.dataset.id)) continue;
    return Number(at.dataset.t);
  }
}

/* Where the k-th of n dropped frames goes: in the gap on the drop's side of the photo. */
function fittedTimes(n) {
  const { t, side, el, ids } = P.attach;
  const other = el.isConnected ? besideTime(el, side, new Set(ids)) : null;
  const gap = other === null ? GAP : Math.min(GAP, Math.abs(other - t) / (n + 1));
  // Whole seconds while there is room for them; within one second, a fraction keeps the
  // order on screen, and the dates written still come out in it.
  const tidy = (x) => (gap >= 1 ? Math.round(x) : x);
  return (k) => tidy(side > 0 ? t + gap * (k + 1) : t - gap * (n - k));
}

function lay() {
  const { ids, t, side, offset, shift } = P.attach;
  const n = ids.length;
  const base = offset === null ? fittedTimes(n)
    : (k) => (side > 0 ? t + offset + k * GAP : t + offset - (n - 1 - k) * GAP);
  const held = place(ids.map((id) => P.byId.get(id)), (f, k) => base(k) + shift);
  changed();
  reveal(true);
  if (held) toast(held);
}

function setSide(side) {
  if (!P.attach || P.attach.side === side) return;
  snapshot(P.attach.key);
  P.attach.side = side;
  if (P.attach.offset !== null) P.attach.offset = side * Math.abs(P.attach.offset);
  P.attach.shift = 0;
  lay();
}

/* ⇧← ⇧→ on a drop: the whole group a step earlier or later, keeping its spacing. */
function slide(direction) {
  snapshot(P.attach.key);
  P.attach.shift += direction * P.step;
  lay();
}

function setStep(seconds) {
  P.step = seconds;
  changed(false);
}

function stepBy(direction) {
  const next = direction > 0
    ? STEPS.find((s) => s > P.step) || STEPS[STEPS.length - 1]
    : [...STEPS].reverse().find((s) => s < P.step) || STEPS[0];
  setStep(next);
}

function nudge(direction, seconds = P.step) {
  const list = selectedFrames().filter((f) => f.t !== null);
  if (!list.length) return toast("Drag them onto a photo in your library first — then the arrows move them.");
  snapshot(`nudge:${seconds}:${[...P.sel].join()}`);
  const held = place(list, (f) => f.t + direction * seconds);
  changed();
  reveal(true);
  if (held) toast(held);
}

const canMove = () => !!P.attach || selectedFrames().some((f) => f.t !== null);

/* What can be typed: minutes, "-12" or "2.5", or a clock time, "14:30" or "14:30:15". */
const TYPING = [/^-?\d{0,6}(\.\d*)?$/, /^\d{1,2}(:\d{0,2}(:\d{0,2})?)?$/];

function typeKey(key) {
  const now = P.typed === null ? "" : P.typed;
  let next = now + key;
  if (key === "." && !/\d$/.test(now)) next = `${now}0.`;
  if (!TYPING.some((pattern) => pattern.test(next))) return renderHud();
  P.typed = next;
  renderHud();
}

function applyTyped() {
  const text = P.typed || "";
  P.typed = null;
  if (text.includes(":")) return applyClock(text);
  const minutes = parseFloat(text);
  if (!Number.isFinite(minutes)) return renderHud();
  const seconds = Math.round(Math.abs(minutes) * 60);
  if (P.attach) {
    // On a drop, minutes from the photo: the nearest frame lands exactly that far away.
    snapshot(P.attach.key);
    P.attach.side = minutes < 0 ? -1 : 1;
    P.attach.offset = Math.round(minutes * 60);
    P.attach.shift = 0;
    return lay();
  }
  if (!seconds) return renderHud();
  nudge(minutes < 0 ? -1 : 1, seconds);
}

/* A clock time: on a drop, the first frame at that time on the photo's day, the rest a
   minute apart after it; otherwise the first selected frame at that time on its own day,
   and the others moved by as much, so they keep their spacing. */
function applyClock(text) {
  const match = /^(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(text);
  if (!match || Number(match[1]) > 23 || Number(match[2]) > 59 || Number(match[3] || 0) > 59) {
    toast("A clock time is 24-hour HH:MM — 09:05, or 21:30.");
    return renderHud();
  }
  const into = Number(match[1]) * 3600 + Number(match[2]) * 60 + Number(match[3] || 0);
  if (P.attach) {
    snapshot(P.attach.key);
    P.attach.side = 1;
    P.attach.offset = midnight(P.attach.t) + into - P.attach.t;
    P.attach.shift = 0;
    return lay();
  }
  const list = selectedFrames().filter((f) => f.t !== null);
  if (!list.length) return toast("Drag them onto a photo in your library first — then a clock time moves them.");
  const delta = midnight(list[0].t) + into - list[0].t;
  snapshot();
  const held = place(list, (f) => f.t + delta);
  changed();
  reveal(true);
  if (held) toast(held);
}

/* ⌘-click pins a frame, and evens out every frame between it and the nearest pin on its
   roll either side — placed or not. It happens once, as you pin; after that, moving the
   pin stretches them. */
function togglePin(id) {
  const f = P.byId.get(id);
  if (f.t === null) {
    return toast("Place it first — a pin holds a frame that is already in your library, and evens out the frames between it and the next pin.");
  }
  snapshot();
  P.attach = null;
  P.sel = new Set([id]);
  if (f.pinned) {
    f.pinned = false;
    f.locked = false;
    changed();
    return;
  }
  f.pinned = true;
  if (!ordered(f)) {
    changed();
    return toast("Pinned. This roll's shot order isn't known, so its pins don't move the frames around them.");
  }
  const pins = P.byRoll.get(f.roll).filter((x) => x.pinned);
  const at = pins.indexOf(f);
  let evened = 0;
  if (at > 0) evened += spread(pins[at - 1], f);
  if (at < pins.length - 1) evened += spread(f, pins[at + 1]);
  changed();
  if (evened) toast(`Evened out ${plural(evened, "frame")} between the pins.`);
  else if (pins.length === 1) toast("Pinned. Move it and the frames before and after it stretch to follow — L locks it, so it moves alone.");
}

function spread(a, b) {
  const list = P.byRoll.get(a.roll);
  const between = list.slice(list.indexOf(a) + 1, list.indexOf(b));
  const gap = b.seq - a.seq;
  const touched = new Set();
  between.forEach((f) => { f.t = Math.round(a.t + ((b.t - a.t) * (f.seq - a.seq)) / gap); seat(f, touched); });
  settle(touched);
  return between.length;
}

/* L: lock the selected frames where they are — pinning them first if they aren't — so
   that moving one stretches nothing. L again unlocks. */
function toggleLock() {
  const list = selectedFrames().filter((f) => f.t !== null);
  if (!list.length) return toast("Select a placed frame first — L locks it, so moving it doesn't stretch the frames around it.");
  snapshot();
  const lock = !list.every((f) => f.locked);
  for (const f of list) {
    f.locked = lock;
    if (lock) f.pinned = true;
  }
  changed();
}

function unplace(list) {
  list = list.filter((f) => f.t !== null);
  if (!list.length) return;
  snapshot();
  P.attach = null;
  // Back out of the library, it was shot nowhere in particular again.
  list.forEach((f) => { f.pinned = false; f.locked = false; f.zone = ""; f.zoneFrom = null; });
  const touched = new Set();
  list.forEach((f) => { f.t = null; seat(f, touched); });
  settle(touched);
  changed();
}

/* Z: the zone the selected frames were shot in, by hand. */
function askZone() {
  const list = selectedFrames();
  if (!list.length) return toast("Select frames first — Z sets the time zone they were shot in.");
  $("zoneAskTitle").textContent = `Time zone for ${plural(list.length, "frame")}`;
  $("zoneAskInput").value = list[0].zone || "";
  $("zoneAskInput").placeholder = list[0].ez ? `${runName(list[0])} — from the frame before` : "e.g. Europe/Rome, or +02:00";
  $("zoneAskNote").textContent = "Leave it empty and they follow the frame before them on the roll. Every frame after them follows too, until one says otherwise.";
  $("zoneAsk").showModal();
  $("zoneAskInput").select();
}

function setZone(raw) {
  const list = selectedFrames();
  const zone = normalZone(raw);
  snapshot();
  list.forEach((f) => { f.zone = zone; f.zoneFrom = null; });
  changed();
}

/* ── the HUD ── */

/* A distance in time, to the minute. */
function stepName(seconds) {
  const minutes = Math.round(Math.abs(seconds) / 60);
  if (STEP_NAMES[minutes * 60]) return STEP_NAMES[minutes * 60];
  if (minutes % 1440 === 0) return `${minutes / 1440} days`;
  if (minutes % 60 === 0) return `${minutes / 60} h`;
  return minutes > 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes} min`;
}

const KEY = (k) => `<kbd>${k}</kbd>`;

function renderHud() {
  if (screen !== "frames") return;
  const sel = selectedFrames();
  const placed = sel.filter((f) => f.t !== null);
  let what = "", keys = "";
  if (P.typed !== null) {
    if (P.typed.includes(":")) {
      what = `<span class="typed">${esc(P.typed)}</span> on the clock` +
        (P.attach ? " — the first frame at that time on the photo's day" : "");
    } else {
      const negative = P.typed.startsWith("-");
      const shown = (negative ? "−" : "") + (P.typed.replace("-", "") || "…");
      const sense = P.attach ? (negative ? "before the photo" : "after the photo") : (negative ? "earlier" : "later");
      what = `<span class="typed">${shown} min</span> ${sense}`;
    }
    keys = `${KEY("⏎")} apply · ${KEY("esc")} cancel`;
  } else if (P.attach) {
    const n = P.attach.ids.length, { side, t } = P.attach;
    const times = P.attach.ids.map((id) => P.byId.get(id).t).filter((x) => x !== null);
    const near = side > 0 ? Math.min(...times) : Math.max(...times);
    const away = near - t;
    const where = Math.abs(away) < 60 ? `just ${away < 0 ? "before" : "after"}` : `${stepName(away)} ${away > 0 ? "after" : "before"}`;
    what = `<b>${plural(n, "frame")}</b> ${n > 1 ? (side > 0 ? "starting " : "ending ") : ""}${where} the ${clock(t)} photo`;
    const zone = runName(P.byId.get(P.attach.ids[0]));
    if (zone) what += ` <span class="muted">· ${esc(zone)}</span>`;
    keys = `${KEY("←")}${KEY("→")} before / after · ${KEY("⇧")}${KEY("←")}${KEY("→")} move ${stepName(P.step)} · ${KEY("↑")}${KEY("↓")} step · type minutes or 14:30 · ${KEY("⏎")} done`;
  } else if (!sel.length) {
    what = `Select frames on the right — click, ${KEY("⇧")}-click, or drag across them — then drag them beside the photo they were taken next to. They land on the side you let go.`;
  } else if (!placed.length) {
    what = `<b>${plural(sel.length, "frame")}</b> — drag ${sel.length === 1 ? "it" : "them"} onto the photo in your library ${sel.length === 1 ? "it was" : "they were"} taken beside.`;
    keys = `${KEY("Z")} zone`;
  } else {
    const times = placed.map((f) => f.t).sort((a, b) => a - b);
    const first = times[0], last = times[times.length - 1];
    const one = placed[0];
    what = placed.length === 1
      ? `<b>${longWhen(first)}</b>${one.locked ? " · locked" : one.pinned ? " · pinned" : ""}`
      : `<b>${plural(placed.length, "frame")}</b> ${longWhen(first)} – ${dayOf(first) === dayOf(last) ? clock(last) : longWhen(last)}`;
    const zones = [...new Set(placed.map(runName).filter(Boolean))];
    if (zones.length) what += ` <span class="muted">· ${esc(zones.join(", "))}</span>`;
    if (placed.length < sel.length) what += ` <span class="muted">· ${sel.length - placed.length} not placed</span>`;
    keys = `${KEY("←")}${KEY("→")} move ${stepName(P.step)} · ${KEY("↑")}${KEY("↓")} step · type minutes or 14:30 · ${KEY("⌘")}-click pin · ${KEY("L")} lock · ${KEY("Z")} zone · ${KEY("⌫")} take out`;
  }
  $("hudWhat").innerHTML = what;
  $("hudKeys").innerHTML = keys;

  const live = canMove();
  const shown = [...new Set([...STEPS, P.step])].sort((a, b) => a - b);
  $("stepChips").innerHTML = shown.map((s) =>
    `<button data-step="${s}" class="${s === P.step ? "on" : ""}" ${live ? "" : "disabled"}>${stepName(s)}</button>`).join("");
}

/* ── pointer: selecting, carrying, dropping ──────────────────────────────────
   Done with pointer events rather than HTML drag and drop: the web view cancels image
   drags, can't scroll the library while one is under way, and would hand an internal drag
   to the Finder-drop handler. Here a press on a selected frame carries the selection; a
   press anywhere else in the strip sweeps a selection across the frames, and sweeping on
   out into the library carries what was swept. */

let press = null;

function onPointerDown(event) {
  if (event.button !== 0 || screen !== "frames" || LB) return;
  const inStrip = !!event.target.closest("#film");
  const inLibrary = !!event.target.closest("#library");
  if (!inStrip && !inLibrary) return;
  const tile = event.target.closest(".tile");
  const id = tile && (inStrip || tile.classList.contains("frame")) ? tile.dataset.id : null;
  const at = { x: event.clientX, y: event.clientY };
  event.preventDefault();

  if (inLibrary && tile && !id) {
    // A library photo: picked out for space to enlarge, and the end of any drop's tuning.
    if (P.focusLib) P.focusLib.classList.remove("focus");
    P.focusLib = tile;
    tile.classList.add("focus");
    P.lastTouched = "lib";
    if (P.attach) { P.attach = null; changed(false); }
    return;
  }
  if (!id) {
    select([]);
    if (inStrip) press = { kind: "paint", id: null, ...at };
    return;
  }
  P.lastTouched = "film";
  if (event.metaKey || event.ctrlKey) { press = { kind: "pin", id, ...at }; return; }
  if (event.shiftKey) {
    select(rangeIds(P.anchor || id, id));
    press = { kind: "carry", id, ...at, inStrip };
    return;
  }
  const wasSelected = P.sel.has(id);
  if (!wasSelected) {
    select([id]);
    P.anchor = id;
  }
  press = { kind: inStrip && !wasSelected ? "paint" : "carry", id, ...at, wasSelected, inStrip };
}

function onPointerMove(event) {
  if (!press) return;
  if (!press.active) {
    if (Math.hypot(event.clientX - press.x, event.clientY - press.y) < 5) return;
    if (press.kind === "pin") { press = null; return; }
    press.active = true;
    if (press.kind === "carry") startCarry();
  }
  if (press.kind === "paint") paintTo(event.clientX, event.clientY);
  else carryTo(event.clientX, event.clientY);
}

function onPointerUp() {
  const p = press;
  press = null;
  scroller.speed = 0;
  if (!p) return;
  if (!p.active) {
    if (p.kind === "pin") togglePin(p.id);
    else if (p.wasSelected && P.sel.size > 1) { select([p.id]); P.anchor = p.id; }
    if (p.id) reveal(p.inStrip);
    return;
  }
  if (p.kind === "carry") finishCarry(p);
}

function paintTo(x, y) {
  const strip = $("filmPane").getBoundingClientRect();
  if (x < strip.left - 8 && P.sel.size) {
    press.kind = "carry";
    startCarry();
    carryTo(x, y);
    return;
  }
  autoscroll($("film"), y);
  const hit = document.elementFromPoint(x, y);
  const tile = hit && hit.closest("#film .tile");
  if (!tile) return;
  if (!press.id) { press.id = tile.dataset.id; P.anchor = press.id; }
  select(rangeIds(press.id, tile.dataset.id));
}

function startCarry() {
  press.ids = selectedFrames().map((f) => f.id);
  press.carried = new Set(press.ids);
  P.attach = null;
  P.typed = null;
  $("ghost").innerHTML = press.ids.slice(0, 3).map((id) => `<img src="${P.byId.get(id).url}" alt="">`).join("") +
    (press.ids.length > 1 ? `<span class="count">${press.ids.length}</span>` : "");
  $("ghost").hidden = false;
  document.body.classList.add("carrying");
  changed(false);
}

function carryTo(x, y) {
  $("ghost").style.transform = `translate(${x + 14}px, ${y + 12}px)`;
  findTarget(x, y);
  const lib = $("library").getBoundingClientRect();
  autoscroll(x >= lib.left && x <= lib.right ? $("library") : null, y);
}

/* Any tile in the library is somewhere to drop: a photo, or a frame already placed —
   except the frames being carried. */
function findTarget(x, y) {
  const hit = document.elementFromPoint(x, y);
  let tile = hit && hit.closest("#library .tile");
  if (tile && tile.dataset.id && press.carried.has(tile.dataset.id)) tile = null;
  if (press.target !== tile) {
    if (press.target) press.target.classList.remove("target", "drop-before", "drop-after");
    if (tile) tile.classList.add("target");
    press.target = tile;
  }
  // The half of the photo under the pointer is the side the frames will land on.
  if (tile) {
    const r = tile.getBoundingClientRect();
    press.side = x < r.left + r.width / 2 ? -1 : 1;
    tile.classList.toggle("drop-before", press.side < 0);
    tile.classList.toggle("drop-after", press.side > 0);
  }
  // Back over the strip: a drop there takes placed frames back out of the library.
  press.unplace = !!(hit && hit.closest("#filmPane")) && press.ids.some((id) => P.byId.get(id).t !== null);
  $("filmPane").classList.toggle("unplace-target", press.unplace);
}

function finishCarry(p) {
  $("ghost").hidden = true;
  document.body.classList.remove("carrying");
  $("filmPane").classList.remove("unplace-target");
  if (p.target) p.target.classList.remove("target", "drop-before", "drop-after");
  if (p.cancelled) return changed(false);
  if (p.target) dropOn(p.target, p.ids, p.side || 1);
  else if (p.unplace) unplace(p.ids.map((id) => P.byId.get(id)));
  else changed(false);
}

/* While carrying near the top or bottom of a pane, scroll it — faster the nearer the
   edge — so a photo three days further on is in reach without letting go. */
const scroller = { box: null, speed: 0, raf: 0 };

function autoscroll(box, y) {
  scroller.box = box;
  scroller.speed = 0;
  if (box) {
    const r = box.getBoundingClientRect(), edge = 44;
    const into = y < r.top + edge ? -(r.top + edge - y) : y > r.bottom - edge ? y - (r.bottom - edge) : 0;
    const depth = Math.min(1, Math.abs(into) / edge);
    scroller.speed = into ? Math.sign(into) * Math.round(3 + 40 * depth * depth) : 0;
  }
  if (scroller.speed && !scroller.raf) scroller.raf = requestAnimationFrame(scrollTick);
}

function scrollTick() {
  scroller.raf = 0;
  if (!press || !press.active || !scroller.speed || !scroller.box) return;
  scroller.box.scrollTop += scroller.speed;
  if (press.kind === "carry") findTarget(pointer.x, pointer.y);
  else paintTo(pointer.x, pointer.y);
  scroller.raf = requestAnimationFrame(scrollTick);
}

/* ── keys ── */

function framesKeys(event) {
  if (press && press.active && event.key === "Escape") {
    press.cancelled = true;
    finishCarry(press);
    press = null;
    return;
  }
  if (event.metaKey || event.ctrlKey) {
    const key = event.key.toLowerCase();
    if (key === "z") { event.preventDefault(); return undo(!event.shiftKey); }
    if (key === "a") { event.preventDefault(); return select(P.frames.map((f) => f.id)); }
    return;
  }
  const typable = /^[0-9]$/.test(event.key) || event.key === "." || event.key === ":";
  if (P.typed !== null) {
    if (typable || (event.key === "-" && P.typed === "")) { event.preventDefault(); return typeKey(event.key); }
    if (event.key === "Backspace") { event.preventDefault(); P.typed = P.typed.slice(0, -1); return renderHud(); }
    if (event.key === "Enter") { event.preventDefault(); return applyTyped(); }
    if (event.key === "Escape") { P.typed = null; return renderHud(); }
    P.typed = null;             // anything else: typing is over, and the key does its own job
  }
  if (typable || event.key === "-") {
    event.preventDefault();
    if (canMove()) return typeKey(event.key);
    return toast(P.sel.size ? "Drag them onto a photo in your library first — then type minutes, or a time like 14:30."
                            : "Select a placed frame first — then type minutes, or a time like 14:30.");
  }
  switch (event.key) {
    case "ArrowLeft":
    case "ArrowRight": {
      event.preventDefault();
      const direction = event.key === "ArrowLeft" ? -1 : 1;
      if (P.attach) return event.shiftKey ? slide(direction) : setSide(direction);
      if (P.sel.size) nudge(direction);
      return;
    }
    case "ArrowUp":
    case "ArrowDown":
      event.preventDefault();
      return stepBy(event.key === "ArrowUp" ? 1 : -1);
    case "Enter":
      if (P.attach) { P.attach = null; changed(false); }
      return;
    case "Escape":
      if (P.attach) { P.attach = null; changed(false); } else select([]);
      return;
    case "Backspace":
    case "Delete":
      event.preventDefault();
      return unplace(selectedFrames());
    case " ":
      event.preventDefault();
      return enlargeHere();
    case "l":
    case "L":
      event.preventDefault();
      return toggleLock();
    case "z":
    case "Z":
      event.preventDefault();
      return askZone();
    default:
  }
}

/* ── writing ── */

/* The time zones a roll is dated in, in words: "all on Rome time", or "frames 1–8 on Rome
   time, 9–37 on New York time". A roll whose order was lost, or that goes back and forth,
   is counted instead. */
function zoneStory(rollId) {
  const list = P.byRoll.get(rollId) || [];
  const runs = [];
  list.forEach((f, k) => {
    if (!runs.length || f.zoneChange) {
      const name = runName(f);
      runs.push({ name: !name ? "no time zone" : isFixed(f.run.zone) || name === "UTC" ? name : `${name} time`, from: k + 1 });
    }
    runs[runs.length - 1].to = k + 1;
  });
  const on = (name) => `on <b>${esc(name)}</b>`;
  const totals = new Map();
  for (const run of runs) totals.set(run.name, (totals.get(run.name) || 0) + run.to - run.from + 1);
  if (totals.size <= 1) return runs.length ? `all ${on(runs[0].name)}` : "";
  if (runs.length > 4 || (P.rolls.get(rollId) || {}).ordered === false) {
    return [...totals].map(([name, n], k) => `${k ? n : plural(n, "frame")} ${on(name)}`).join(", ");
  }
  return runs.map(({ name, from, to }, k) =>
    `${k ? "" : from === to ? "frame " : "frames "}${from === to ? from : `${from}–${to}`} ${on(name)}`).join(", ");
}

async function writeDates() {
  await savePlaces();
  markOrder();
  const inPhotos = mode === "library";
  const total = P.frames.length;
  const placed = P.frames.filter((f) => f.t !== null);
  const out = P.frames.filter((f) => f.out).length;
  const unplaced = P.frames.filter((f) => f.t === null);
  const spread = unplaced.filter(ordered).length, left = unplaced.length - spread;
  const rolls = [...P.rolls.values()];
  const items = [];
  if (placed.length) items.push(`<li>${placed.length === total ? (total === 1 ? "Dated" : "All dated") : `<b>${placed.length}</b> dated`} by where you placed ${placed.length === 1 ? "it" : "them"} in your library</li>`);
  if (spread) {
    items.push(`<li><b>${spread}</b> you didn't place, spread between the placed frames either side of them — or across their roll's dates</li>`);
  }
  if (left) items.push(`<li><b>${left}</b> you didn't place from rolls whose order was lost keep the dates they have in Photos</li>`);
  const story = (roll) => zoneStory(roll.id).replace(/^./, (c) => c.toUpperCase());
  items.push(rolls.length === 1 ? `<li>${story(rolls[0])}</li>`
    : rolls.map((roll) => `<li>${esc(roll.name)}: ${zoneStory(roll.id)}</li>`).join(""));
  confirmThen({
    title: inPhotos ? `Set dates for ${plural(total - left, "scan")}?` : `Write dates into ${plural(total, "scan")}?`,
    body: `<ul>${items.join("")}</ul><p class="muted">` + (inPhotos
      ? "Nothing in Photos changes until <b>Update</b>."
      : "Only <i>Film</i>'s copies change, not your original folders.") + "</p>",
    warn: out ? `${plural(out, "frame")} marked ! ${out === 1 ? "is" : "are"} earlier than a frame shot before ${out === 1 ? "it" : "them"} on the same roll, and will be written that way.` : "",
    go: inPhotos ? "Set dates" : "Write dates",
    run: async () => {
      $("hudWhat").textContent = "Writing…";
      const answer = await ask("write_dates", placesPayload());
      if (!answer) return renderHud();
      if (answer.places) adoptPlaces(answer.places);
      changed(false);
      const { updated = 0, total: all = 0 } = answer.written || {};
      toast([updated === all ? `Done — ${plural(updated, "scan")} dated. ${inPhotos ? "Update sends the dates to Photos." : "Import sends them to Photos."}`
                             : `${updated} of ${all} written — the rest didn't take; see the log.`,
             ...(answer.problems || [])].join("\n"));
    },
  });
}

/* Where Python says the frames now are, after writing — the unplaced ones included. */
function adoptPlaces(places) {
  snapshot();
  const touched = new Set();
  for (const [id, [iso, pinned, locked, zone]] of Object.entries(places)) {
    const f = P.byId.get(id);
    if (!f) continue;
    const t = iso ? toT(iso) : null;
    Object.assign(f, { pinned: !!pinned, locked: !!locked, zone: zone || "" });
    if (f.t !== t) { f.t = t; seat(f, touched); }
  }
  settle(touched);
}

/* ── enlarging, resizing ── */

LIGHTBOX.film = {
  items: () => P.frames.map((f) => ({ id: f.id, url: f.url, caption: f.t === null ? "Not placed yet" : `${longWhen(f.t)}${f.ez ? ` · ${runName(f)}` : ""}` })),
  close: (item) => { if (screen === "frames") { select([item.id]); reveal(true); } },
};
LIGHTBOX.lib = {
  items: () => P.lib.map((p) => ({ url: p.url, caption: longWhen(p.t) + (p.z ? ` · ${p.z}` : "") + (p.fav ? " · ♥" : "") })),
};

function enlargeHere() {
  if (P.lastTouched === "lib" && P.focusLib) return openLightbox("lib", Number(P.focusLib.dataset.i));
  const first = selectedFrames()[0];
  if (first) openLightbox("film", first.seq);
}

function setStripWidth(px) {
  const width = Math.round(Math.min(Math.max(180, px), Math.max(220, window.innerWidth - 420)));
  document.documentElement.style.setProperty("--film-width", `${width}px`);
  remember("filmStrip", String(width));
}

function startResize(event) {
  const startX = event.clientX;
  const startWidth = $("filmPane").getBoundingClientRect().width;
  document.body.classList.add("resizing");
  const move = (e) => setStripWidth(startWidth - (e.clientX - startX));
  const stop = () => {
    document.body.classList.remove("resizing");
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", stop);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", stop);
  event.preventDefault();
  event.stopPropagation();
}

function wireFrames() {
  $("library").addEventListener("pointerdown", onPointerDown);
  $("film").addEventListener("pointerdown", onPointerDown);
  window.addEventListener("pointermove", onPointerMove);
  window.addEventListener("pointerup", onPointerUp);
  window.addEventListener("pointercancel", () => {
    if (press && press.active && press.kind === "carry") { press.cancelled = true; finishCarry(press); }
    press = null;
  });
  $("library").addEventListener("dblclick", (event) => {
    const tile = event.target.closest(".tile");
    if (!tile) return;
    if (tile.dataset.id) openLightbox("film", P.byId.get(tile.dataset.id).seq);
    else openLightbox("lib", Number(tile.dataset.i));
  });
  $("film").addEventListener("dblclick", (event) => {
    const tile = event.target.closest(".tile");
    if (tile) openLightbox("film", P.byId.get(tile.dataset.id).seq);
  });
  $("stepChips").addEventListener("click", (event) => {
    const chip = event.target.closest("[data-step]");
    if (chip && !chip.disabled) setStep(Number(chip.dataset.step));
  });
  $("undo").addEventListener("click", () => undo(true));
  $("writeDates").addEventListener("click", writeDates);
  $("grip").addEventListener("pointerdown", startResize);
  $("grip").addEventListener("dblclick", () => setStripWidth(300));

  $("zoneAskCancel").addEventListener("click", () => $("zoneAsk").close());
  // WebKit spends ⏎ in a field with suggestions on the suggestion, not the form.
  $("zoneAskInput").addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    $("zoneAskForm").requestSubmit($("zoneAskForm").querySelector("button.primary"));
  });
  $("zoneAskForm").addEventListener("submit", (event) => {
    const raw = $("zoneAskInput").value;
    if (raw.trim() && !normalZone(raw)) {
      event.preventDefault();
      $("zoneAskNote").textContent = "That isn't a time zone — try Europe/Rome, or +02:00.";
      return;
    }
    setZone(raw);
  });
}
