/* Film — the time zones of the library photos from each roll's days, against that roll's
   own zone.

   A roll has one zone. Library photos from its days can sit in another — a trip, or a
   camera still on home time — and a frame dropped beside a photo takes that photo's zone.
   So for each roll: its zone, then only the zones the library shows that differ from it.
   A box for each: ticked, the frames shot in that zone take it; unticked, they keep the
   roll's zone. Any run of photos can be put in another zone from here, through Photos. */
"use strict";

const Z = {
  sections: [],     // one per roll shown: {roll, rows, frames}
  editing: null,    // "section.row" whose Photos form is open
  working: false,
};

const knownOffset = (p) => p.o !== null && p.o !== undefined;

/* "NIKON D7100", or "iPhone 13 Pro and NIKON D7100" — what took a group's photos. */
function camerasOf(photos) {
  const counts = new Map();
  for (const p of photos) if (p.cam) counts.set(p.cam, (counts.get(p.cam) || 0) + 1);
  const names = [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([name]) => name);
  return names.length > 2 ? `${names.slice(0, 2).join(", ")} and others` : names.join(" and ");
}

/* The best name for photos at one offset: a place name says more than an offset, since it
   knows about daylight saving. */
function bestName(photos) {
  const names = new Map();
  for (const p of photos) if (p.z) names.set(p.z, (names.get(p.z) || 0) + 1);
  const ranked = [...names.entries()].sort((a, b) => (isFixed(a[0]) - isFixed(b[0])) || b[1] - a[1]);
  return ranked.length ? ranked[0][0] : "";
}

const offsetZone = (seconds) => {
  const sign = seconds < 0 ? "-" : "+", a = Math.abs(seconds);
  return `${sign}${String(Math.floor(a / 3600)).padStart(2, "0")}:${String(Math.round((a % 3600) / 60)).padStart(2, "0")}`;
};

/* The named zone a row is in: its own, or the one its bare offset stands for. */
const placeOf = (g) => (g.zone && !isFixed(g.zone) ? g.zone : placeFor(g.o, g.from));

const groupName = (g) => (g.o === null ? "No zone" : zoneShort(g.zone, g.from) || offsetName(g.o, g.from));

/* A few pictures from a zone's photos — only those Photos gave a picture to, since a photo
   with none would show as an empty box. */
function zoneThumbs(photos) {
  const shown = sample(photos.filter((p) => p.url), 4);
  return shown.length ? shown.map((p) => `<img src="${p.url}" alt="" loading="lazy">`).join("") : `<span class="zrun-blank"></span>`;
}

/* A few photos spread across a group, so a glance shows what it was. */
function sample(photos, n) {
  if (photos.length <= n) return photos;
  return Array.from({ length: n }, (_, k) => photos[Math.round((k * (photos.length - 1)) / (n - 1))]);
}

/* The zones the library shows on a roll's days other than the roll's own: one row each,
   earliest first. */
function zoneRows(roll) {
  const from = toT(`${roll.start}T00:00:00`), to = toT(`${roll.end}T23:59:59`);
  const mine = offsetOf(roll.zone, toT(`${roll.start}T12:00:00`));
  const byOffset = new Map();
  for (const p of P.lib) {
    if (p.t < from || p.t > to || !knownOffset(p) || p.o === mine) continue;
    if (!byOffset.has(p.o)) byOffset.set(p.o, []);
    byOffset.get(p.o).push(p);
  }
  return [...byOffset.entries()].map(([o, photos]) => {
    const row = { o, photos, zone: bestName(photos), from: photos[0].t, to: photos[photos.length - 1].t, cameras: camerasOf(photos) };
    row.name = placeOf(row) || offsetZone(o);
    return row;
  }).sort((a, b) => a.from - b.from);
}

/* The library photo nearest in time to a moment, among those that have a zone. */
function nearest(known, t) {
  let lo = 0, hi = known.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (known[mid].t < t) lo = mid + 1; else hi = mid;
  }
  const after = known[lo], before = known[lo - 1];
  if (!after) return before;
  if (!before) return after;
  return t - before.t <= after.t - t ? before : after;
}

/* The placed frames of a roll, grouped by the zone of the library photo nearest each one —
   the frames a row's box decides. Unplaced frames have no time, so they are left out. */
function framesByOffset(roll) {
  const known = P.lib.filter(knownOffset);
  const byOffset = new Map();
  if (!known.length) return byOffset;
  for (const f of P.frames) {
    if (f.roll !== roll.id || f.t === null || f.t === undefined) continue;
    const photo = nearest(known, f.t);
    if (!byOffset.has(photo.o)) byOffset.set(photo.o, []);
    byOffset.get(photo.o).push(f);
  }
  return byOffset;
}

/* Ticked when every placed frame there already takes that zone. */
const ticked = (frames, o) => frames.length > 0 && frames.every((f) => f.zone && offsetOf(f.zone, f.t) === o);

function showZones(arriving = false) {
  if (screen !== "frames") return;
  if (!P.lib.length) {
    if (!arriving) toast("No library photos from these dates, so no zones to show.");
    return;
  }
  Z.editing = null;
  renderZones();
  if (!$("zones").open) $("zones").showModal();
}

function renderZones() {
  const first = P.lib[0].t, last = P.lib[P.lib.length - 1].t;
  $("zonesTitle").textContent = `Time zones, ${shortDay(first)} – ${shortDay(last)}`;
  const rolls = [...P.rolls.values()].filter((roll) => roll.start && roll.end && roll.zone);
  Z.sections = rolls.map((roll) => ({ roll, rows: zoneRows(roll), frames: framesByOffset(roll) }));
  const body = Z.sections.map((section, s) => sectionHtml(section, s)).join("");
  $("zonesBody").innerHTML = body || `<p class="muted">No library photos from these dates.</p>`;
  $("zonesDone").disabled = Z.working;
}

function sectionHtml({ roll, rows }, s) {
  const head = `<div class="zroll-head"><b>${esc(roll.name)}</b> is set to <b>${esc(zoneLong(roll.zone, toT(`${roll.start}T12:00:00`)))}</b></div>`;
  if (!rows.length) {
    const from = toT(`${roll.start}T00:00:00`), to = toT(`${roll.end}T23:59:59`);
    const any = P.lib.some((p) => p.t >= from && p.t <= to);
    return `<section class="zroll">${head}<p class="muted">${any ? "The library is all in that zone for these days." : "No library photos from these days."}</p></section>`;
  }
  const items = rows.map((row, i) => rowHtml(Z.sections[s], row, s, i)).join("");
  return `<section class="zroll">${head}${items}
    <p class="muted zroll-explain">Ticked, the frames shot in that zone take it. Unticked, they keep the roll's zone.</p></section>`;
}

function rowHtml(section, row, s, i) {
  const placed = section.frames.get(row.o) || [];
  const on = ticked(placed, row.o);
  const when = `${longWhen(row.from)} – ${dayOf(row.from) === dayOf(row.to) ? clock(row.to) : longWhen(row.to)}`;
  const note = placed.length ? "" : " · no frames placed beside it yet";
  const editing = Z.editing === `${s}.${i}`;
  return `<div class="zrow">
    <label class="zrow-check">
      <input type="checkbox" data-tick="${s}.${i}" ${on ? "checked" : ""} ${!placed.length || Z.working ? "disabled" : ""}>
      <span><b>${esc(groupName(row))}</b> <span class="muted">${plural(row.photos.length, "photo")} · ${when}${note}</span></span>
    </label>
    <div class="zrun-thumbs">${zoneThumbs(row.photos)}</div>
    ${editing ? "" : `<button class="ghost" data-change="${s}.${i}" ${Z.working ? "disabled" : ""}>Change in Photos…</button>`}
    ${editing ? zoneEditor(row, s, i, section.roll) : ""}
  </div>`;
}

function zoneEditor(row, s, i, roll) {
  return `<form class="zedit" data-form="${s}.${i}">
    <label class="field zone"><span>Put these ${plural(row.photos.length, "photo")} in</span>
      <input name="zone" list="zoneNames" value="${esc(roll.zone)}" spellcheck="false" autocomplete="off"></label>
    <label class="choice"><input type="radio" name="keep" value="moment" checked>
      <span><b>Keep the moment</b> — the clock moves to match, as Get Info in Photos does. <span class="zexample" data-keep="moment"></span></span></label>
    <label class="choice"><input type="radio" name="keep" value="clock">
      <span><b>Keep the clock time</b> — only the zone changes. <span class="zexample" data-keep="clock"></span></span></label>
    <div class="zedit-actions">
      <span class="zedit-status muted"></span>
      <button type="button" class="ghost" data-cancel>Cancel</button>
      <button type="submit" class="primary">Change in Photos</button>
    </div>
  </form>`;
}

/* Ticking or unticking a row sets the frames it decides to that zone, or back to the roll's. */
function setTicked(section, row, on) {
  snapshot();
  for (const f of section.frames.get(row.o) || []) {
    f.zone = on ? (normalZone(row.name) || row.name) : "";
    f.zoneFrom = null;
  }
  changed();
  renderZones();
}

/* What either choice would do to the row's first photo, for the zone typed. */
function showExamples(form) {
  const [s, i] = form.dataset.form.split(".").map(Number);
  const row = Z.sections[s].rows[i];
  const first = row.photos[0];
  const zone = normalZone(form.elements.zone.value);
  const examples = form.querySelectorAll(".zexample");
  if (!zone || !knownOffset(first)) { examples.forEach((el) => { el.textContent = ""; }); return; }
  const instant = first.t - first.o;
  const moved = instant + offsetOf(zone, instant + (offsetOf(zone, instant) || 0));
  const name = zoneShort(zone, first.t);
  for (const el of examples) {
    el.textContent = el.dataset.keep === "moment"
      ? `The first, ${clock(first.t)} ${groupName(row)}, becomes ${clock(moved)} ${name}${dayOf(moved) !== dayOf(first.t) ? ` on ${shortDay(moved)}` : ""}.`
      : `The first stays ${clock(first.t)}, in ${name}.`;
  }
}

async function changeRow(s, i, form) {
  const row = Z.sections[s].rows[i];
  const zone = normalZone(form.elements.zone.value);
  const status = form.querySelector(".zedit-status");
  if (!zone) { status.textContent = "That isn't a time zone — try Europe/Rome, or +02:00."; return; }
  const keepClock = form.elements.keep.value !== "moment";
  Z.working = true;
  form.querySelectorAll("button, input").forEach((el) => { el.disabled = true; });
  $("zonesDone").disabled = true;
  $("zonesBody").querySelectorAll("[data-change]").forEach((el) => { el.disabled = true; });
  status.classList.remove("failed");
  status.textContent = `Changing ${plural(row.photos.length, "photo")} in Photos${row.photos.length > 100 ? " — this can take a minute or two" : ""}…`;
  const ids = row.photos.map((p) => p.id);
  const answer = await ask("change_library_zone", ids, zone, keepClock);
  Z.working = false;
  if (!answer || !answer.ok) {
    const why = ((answer && answer.problems) || ["Photos didn't make the change."]).join("\n");
    // Some went through: show the zones as they are now.
    if (answer && answer.changed) {
      await reloadLibrary();
      Z.editing = null;
      renderZones();
      return toast(why);
    }
    // Otherwise the form stays as it was filled in, to try again.
    form.querySelectorAll("button, input").forEach((el) => { el.disabled = false; });
    $("zonesDone").disabled = false;
    $("zonesBody").querySelectorAll("[data-change]").forEach((el) => { el.disabled = false; });
    status.classList.add("failed");
    status.textContent = why;
    return;
  }
  // Frames dropped beside those photos were in the zone they had; now they are in this.
  const changedIds = new Set(ids);
  for (const f of P.frames) if (f.zoneFrom && changedIds.has(f.zoneFrom)) f.zone = answer.zone;
  await reloadLibrary();
  Z.editing = null;
  renderZones();
  toast(`${plural(ids.length, "photo")} now in ${zoneLong(answer.zone, row.from)}.`);
}

async function reloadLibrary() {
  const [start, end] = P.libSpan;
  const keep = $("library").scrollTop;
  await loadLibrary(start, end);
  renderLibrary();
  changed();
  $("library").scrollTop = keep;
}

function wireZones() {
  $("zonesOpen").addEventListener("click", () => showZones(false));
  $("zones").addEventListener("cancel", (event) => { if (Z.working) event.preventDefault(); });
  $("zonesBody").addEventListener("change", (event) => {
    const box = event.target.closest("[data-tick]");
    if (!box) return;
    const [s, i] = box.dataset.tick.split(".").map(Number);
    setTicked(Z.sections[s], Z.sections[s].rows[i], box.checked);
  });
  $("zonesBody").addEventListener("click", (event) => {
    const change = event.target.closest("[data-change]");
    if (change) {
      Z.editing = change.dataset.change;
      renderZones();
      const input = $("zonesBody").querySelector(".zedit input[name=zone]");
      if (input) { showExamples(input.form); input.select(); }
      return;
    }
    if (event.target.closest("[data-cancel]")) { Z.editing = null; renderZones(); }
  });
  $("zonesBody").addEventListener("input", (event) => {
    const form = event.target.closest("[data-form]");
    if (form && event.target.matches("input[name=zone]")) showExamples(form);
  });
  $("zonesBody").addEventListener("keydown", (event) => {
    // As on the Z dialog: ⏎ in a field with suggestions should still send the form.
    const form = event.key === "Enter" && event.target.closest("[data-form]");
    if (!form || !event.target.matches("input[name=zone]")) return;
    event.preventDefault();
    form.requestSubmit();
  });
  $("zonesBody").addEventListener("submit", (event) => {
    const form = event.target.closest("[data-form]");
    if (!form) return;
    event.preventDefault();
    const [s, i] = form.dataset.form.split(".").map(Number);
    changeRow(s, i, form);
  });
}
