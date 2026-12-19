/* Film — the time zones your library is in, for the stretch the rolls cover.

   A frame dropped beside a library photo takes that photo's zone, so a library photo in
   the wrong zone sends frames the wrong way too — and the usual culprit, a camera that
   Photos filed under this Mac's zone, is easy to miss in a grid of thumbnails. So on
   arriving at Frames you see the zones laid end to end: where they change, which few
   photos sit oddly in a zone of their own, and whether each roll's zone agrees with its
   library. Any run of photos can be put in another zone from here, through Photos. */
"use strict";

const Z = {
  stretches: [],
  editing: null,                // [stretch, group] whose zone is being changed
  working: false,
};

const knownOffset = (p) => p.o !== null && p.o !== undefined;
// A phone sets its zone from the network wherever it is; a camera keeps whatever its clock
// was set to, and Photos files it under that. So where the two disagree, the phone is the
// one to believe.
const isPhone = (camera) => /iphone|ipad|pixel|galaxy|^sm-/i.test(camera || "");

/* "NIKON D7100", or "iPhone 13 Pro and NIKON D7100" — what took a group's photos. */
function camerasOf(photos) {
  const counts = new Map();
  for (const p of photos) if (p.cam) counts.set(p.cam, (counts.get(p.cam) || 0) + 1);
  const names = [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([name]) => name);
  return names.length > 2 ? `${names.slice(0, 2).join(", ")} and others` : names.join(" and ");
}

/* The best name for a group of photos at one offset: a place name says more than an
   offset, since it knows about daylight saving. */
function bestName(photos) {
  const names = new Map();
  for (const p of photos) if (p.z) names.set(p.z, (names.get(p.z) || 0) + 1);
  const ranked = [...names.entries()].sort((a, b) => (isFixed(a[0]) - isFixed(b[0])) || b[1] - a[1]);
  return ranked.length ? ranked[0][0] : "";
}

/* The library cut into stretches of days that share the same zones — so a week in Rome
   is one stretch, the day you flew is the next, and a week where every day has photos
   in two zones (a camera that never learnt where it was, among a phone that did) is one
   stretch with two groups in it, rather than a hundred runs of a few photos each. */
function zoneStretches() {
  const days = [];
  for (const p of P.lib) {
    const key = dayOf(p.t);
    let day = days[days.length - 1];
    if (!day || day.key !== key) { day = { key, groups: new Map() }; days.push(day); }
    const o = knownOffset(p) ? p.o : null;
    if (!day.groups.has(o)) day.groups.set(o, []);
    day.groups.get(o).push(p);
  }
  const signature = (day) => [...day.groups.keys()].filter((o) => o !== null).sort((a, b) => a - b).join(",");
  const stretches = [];
  for (const day of days) {
    const last = stretches[stretches.length - 1];
    const sig = signature(day);
    // A day with no zone at all says nothing either way: it joins the stretch it is in.
    if (last && (last.sig === sig || !sig)) { last.days.push(day); continue; }
    stretches.push({ sig, days: [day] });
  }
  for (const stretch of stretches) {
    const groups = new Map();
    for (const day of stretch.days) {
      for (const [o, photos] of day.groups) {
        if (!groups.has(o)) groups.set(o, []);
        groups.get(o).push(...photos);
      }
    }
    const made = [...groups.entries()].map(([o, photos]) => ({
      o, photos, zone: bestName(photos), from: photos[0].t, to: photos[photos.length - 1].t,
      phones: photos.filter((p) => isPhone(p.cam)).length, cameras: camerasOf(photos),
    }));
    // The group to measure the others against: the one the phones are in, or failing
    // that the biggest. It goes first.
    const known = made.filter((g) => g.o !== null);
    const main = known.sort((a, b) => b.phones - a.phones || b.photos.length - a.photos.length)[0] || made[0];
    stretch.groups = [main, ...made.filter((g) => g !== main)
      .sort((a, b) => (a.o === null) - (b.o === null) || b.photos.length - a.photos.length)];
    stretch.main = main;
    stretch.from = stretch.days[0].key;
    stretch.to = stretch.days[stretch.days.length - 1].key;
    stretch.count = stretch.groups.reduce((n, g) => n + g.photos.length, 0);
    const offsets = stretch.groups.filter((g) => g.o !== null);
    // Two offsets under one place name is a clock change for daylight saving, not a mix.
    stretch.mixed = offsets.length > 1 && new Set(offsets.map((g) => placeOf(g) || g.o)).size > 1;
  }
  stretches.forEach((stretch, n) => {
    const before = stretches[n - 1];
    if (!before) return;
    const a = before.main, b = stretch.main;
    stretch.dst = a.o !== b.o && placeOf(a) && placeOf(a) === placeOf(b);
    stretch.moved = a.o !== b.o && !stretch.dst;
  });
  return stretches;
}

/* Each roll's own zone against the library from its days. */
function rollChecks() {
  const checks = [];
  for (const roll of P.rolls.values()) {
    if (!roll.start || !roll.end || !roll.zone) continue;
    const from = toT(`${roll.start}T00:00:00`), to = toT(`${roll.end}T23:59:59`);
    const offsets = new Map(), names = new Map();
    for (const p of P.lib) {
      if (p.t < from || p.t > to || !knownOffset(p)) continue;
      offsets.set(p.o, (offsets.get(p.o) || 0) + 1);
      if (p.z && !isFixed(p.z)) names.set(p.o, p.z);
    }
    if (!offsets.size) continue;
    const [common] = [...offsets.entries()].sort((a, b) => b[1] - a[1]);
    const mine = offsetOf(roll.zone, toT(`${roll.start}T12:00:00`));
    checks.push({ roll, agrees: mine === common[0], libraryZone: names.get(common[0]) || placeFor(common[0], from) || offsetZone(common[0]) });
  }
  return checks;
}

const offsetZone = (seconds) => {
  const sign = seconds < 0 ? "-" : "+", a = Math.abs(seconds);
  return `${sign}${String(Math.floor(a / 3600)).padStart(2, "0")}:${String(Math.round((a % 3600) / 60)).padStart(2, "0")}`;
};

const groupName = (g) => (g.o === null ? "No zone" : zoneShort(g.zone, g.from) || offsetName(g.o, g.from));

/* A few pictures from a zone's photos — only those Photos gave a picture to, since a photo
   with none would show as an empty box. */
function zoneThumbs(photos) {
  const shown = sample(photos.filter((p) => p.url), 4);
  return shown.length ? shown.map((p) => `<img src="${p.url}" alt="" loading="lazy">`).join("") : `<span class="zrun-blank"></span>`;
}

/* The named zone a group is in: its own, or the one its bare offset stands for. */
const placeOf = (g) => (g.zone && !isFixed(g.zone) ? g.zone : placeFor(g.o, g.from));

function showZones(arriving = false) {
  if (screen !== "frames") return;
  if (!P.lib.length) {
    if (!arriving) toast("No library photos from these dates, so no zones to show.");
    return;
  }
  Z.stretches = zoneStretches();
  Z.editing = null;
  renderZones();
  if (!$("zones").open) $("zones").showModal();
}

function renderZones() {
  const first = P.lib[0].t, last = P.lib[P.lib.length - 1].t;
  const moves = Z.stretches.filter((s) => s.moved).length, mixed = Z.stretches.filter((s) => s.mixed).length;
  $("zonesTitle").textContent = `Time zones in your library, ${shortDay(first)} – ${shortDay(last)}`;
  const lead = moves || mixed
    ? [moves ? `The zone changes ${moves === 1 ? "once" : `${moves} times`}` : "",
       mixed ? `${mixed === 1 ? "one stretch has" : `${mixed} stretches have`} photos in more than one zone at once` : ""]
        .filter(Boolean).join(", and ") + "."
    : `All in one zone${Z.stretches[0].main.zone ? ` — ${esc(groupName(Z.stretches[0].main))}` : ""}.`;

  const rows = Z.stretches.map((stretch, n) => {
    const days = stretch.from === stretch.to ? dayName(stretch.from) : `${dayName(stretch.from)} – ${dayName(stretch.to)}`;
    const note = stretch.moved ? `Changed from ${esc(groupName(Z.stretches[n - 1].main))}.`
      : stretch.dst ? "Clocks changed for daylight saving — same zone." : "";
    const groups = stretch.groups.map((g, k) => {
      const odd = stretch.mixed && k > 0 && g.o !== null;
      const editing = Z.editing && Z.editing[0] === n && Z.editing[1] === k;
      return `<div class="zgroup${odd ? " odd" : ""}">
        <div class="zrun-thumbs">${zoneThumbs(g.photos)}</div>
        <div class="zrun-text">
          <div><b>${esc(groupName(g))}</b> <span class="muted">${g.o === null ? "" : g.zone && !isFixed(g.zone) ? esc(g.zone) : "place not recorded"}</span></div>
          <div class="muted">${plural(g.photos.length, "photo")}${g.cameras ? ` from ${esc(g.cameras)}` : ""} · ${longWhen(g.from)} – ${dayOf(g.from) === dayOf(g.to) ? clock(g.to) : longWhen(g.to)}</div>
          ${odd ? `<div class="zrun-note">${oddNote(g, stretch.main)}</div>` : ""}
        </div>
        ${editing ? "" : `<button class="ghost" data-edit="${n}.${k}" ${Z.working ? "disabled" : ""}>Change…</button>`}
        ${editing ? zoneEditor(stretch, g, n, k) : ""}
      </div>`;
    }).join("");
    return `<div class="zrun${stretch.moved || stretch.mixed ? " flagged" : ""}">
      <div class="zrun-head"><b>${days}</b>${note ? ` <span class="zrun-note">${note}</span>` : ""}</div>
      ${groups}
    </div>`;
  }).join("");

  const checks = rollChecks().map(({ roll, agrees, libraryZone }) => agrees
    ? `<li><b>${esc(roll.name)}</b> is set to ${esc(zoneLong(roll.zone, toT(`${roll.start}T12:00:00`)))} — the same as your library those days.</li>`
    : `<li class="disagrees"><b>${esc(roll.name)}</b> is set to ${esc(zoneLong(roll.zone, toT(`${roll.start}T12:00:00`)))}, but most of your library those days is in ${esc(zoneLong(libraryZone))}.
         <button class="link" data-roll-zone="${esc(roll.id)}" data-zone="${esc(libraryZone)}">Use ${esc(zoneShort(libraryZone))} for the roll</button></li>`).join("");

  $("zonesBody").innerHTML = `<p>${lead} Frames you drop beside a photo take its zone, so it's worth putting right here first.</p>
    <div class="zruns">${rows}</div>
    ${checks ? `<ul class="zchecks">${checks}</ul>` : ""}
    <p class="muted">Press <kbd>Z</kbd> on selected frames to set theirs by hand. <b>Zones</b> at the top brings this back.</p>`;
  $("zonesDone").disabled = Z.working;
}

/* Why a group in a mixed stretch is the odd one out. */
function oddNote(group, main) {
  const where = esc(groupName(main));
  if (main.phones && group.phones < group.photos.length / 2) {
    return `Your phone${main.phones === 1 ? " was" : "s were"} in ${where} these days. ${esc(group.cameras || "A camera")} keeps the zone its clock was set to — usually home.`;
  }
  return `Mixed in among photos in ${where} — often a camera, or someone else's photos, filed under the wrong zone.`;
}

/* A few photos spread across a group, so a glance shows what it was. */
function sample(photos, n) {
  if (photos.length <= n) return photos;
  return Array.from({ length: n }, (_, k) => photos[Math.round((k * (photos.length - 1)) / (n - 1))]);
}

function zoneEditor(stretch, group, n, k) {
  // Photos mixed in among others most likely belong in the others' zone; otherwise the
  // rolls' zone is the likely answer.
  const rollZone = ([...P.rolls.values()][0] || {}).zone || "";
  const suggestion = stretch.mixed && group !== stretch.main ? placeOf(stretch.main) || offsetZone(stretch.main.o) : rollZone;
  return `<form class="zedit" data-form="${n}.${k}">
    <label class="field zone"><span>Put these ${plural(group.photos.length, "photo")} in</span>
      <input name="zone" list="zoneNames" value="${esc(suggestion)}" spellcheck="false" autocomplete="off"></label>
    <label class="choice"><input type="radio" name="keep" value="moment" checked>
      <span><b>Keep the moment</b> — the clock moves to match, as Get Info in Photos does. For a camera still on home time. <span class="zexample" data-keep="moment"></span></span></label>
    <label class="choice"><input type="radio" name="keep" value="clock">
      <span><b>Keep the clock time</b> — only the zone changes. For a camera set to local time but filed under the wrong zone. <span class="zexample" data-keep="clock"></span></span></label>
    <div class="zedit-actions">
      <span class="zedit-status muted"></span>
      <button type="button" class="ghost" data-cancel>Cancel</button>
      <button type="submit" class="primary">Change in Photos</button>
    </div>
  </form>`;
}

/* What either choice would do to the group's first photo, for the zone typed. */
function showExamples(form) {
  const [n, k] = form.dataset.form.split(".").map(Number);
  const group = Z.stretches[n].groups[k];
  const first = group.photos[0];
  const zone = normalZone(form.elements.zone.value);
  const examples = form.querySelectorAll(".zexample");
  if (!zone || first.o === null || first.o === undefined) { examples.forEach((el) => { el.textContent = ""; }); return; }
  const instant = first.t - first.o;
  const moved = instant + offsetOf(zone, instant + (offsetOf(zone, instant) || 0));
  const name = zoneShort(zone, first.t);
  for (const el of examples) {
    el.textContent = el.dataset.keep === "moment"
      ? `The first, ${clock(first.t)} ${groupName(group)}, becomes ${clock(moved)} ${name}${dayOf(moved) !== dayOf(first.t) ? ` on ${shortDay(moved)}` : ""}.`
      : `The first stays ${clock(first.t)}, in ${name}.`;
  }
}

async function changeGroup(n, k, form) {
  const group = Z.stretches[n].groups[k];
  const zone = normalZone(form.elements.zone.value);
  const status = form.querySelector(".zedit-status");
  if (!zone) { status.textContent = "That isn't a time zone — try Europe/Rome, or +02:00."; return; }
  const keepClock = form.elements.keep.value !== "moment";
  Z.working = true;
  form.querySelectorAll("button, input").forEach((el) => { el.disabled = true; });
  $("zonesDone").disabled = true;
  $("zonesBody").querySelectorAll("[data-edit]").forEach((el) => { el.disabled = true; });
  status.classList.remove("failed");
  status.textContent = `Changing ${plural(group.photos.length, "photo")} in Photos${group.photos.length > 100 ? " — this can take a minute or two" : ""}…`;
  const ids = group.photos.map((p) => p.id);
  const answer = await ask("change_library_zone", ids, zone, keepClock);
  Z.working = false;
  if (!answer || !answer.ok) {
    const why = ((answer && answer.problems) || ["Photos didn't make the change."]).join("\n");
    // Some went through: show the groups as they are now.
    if (answer && answer.changed) {
      await reloadLibrary();
      Z.stretches = zoneStretches();
      Z.editing = null;
      renderZones();
      return toast(why);
    }
    // Otherwise the form stays as it was filled in, to try again.
    form.querySelectorAll("button, input").forEach((el) => { el.disabled = false; });
    $("zonesDone").disabled = false;
    $("zonesBody").querySelectorAll("[data-edit]").forEach((el) => { el.disabled = false; });
    status.classList.add("failed");
    status.textContent = why;
    return;
  }
  // Frames dropped beside those photos were in the zone they had; now they are in this.
  const changedIds = new Set(ids);
  for (const f of P.frames) if (f.zoneFrom && changedIds.has(f.zoneFrom)) f.zone = answer.zone;
  await reloadLibrary();
  Z.stretches = zoneStretches();
  Z.editing = null;
  renderZones();
  toast(`${plural(ids.length, "photo")} now in ${zoneLong(answer.zone, group.from)}.`);
}

async function reloadLibrary() {
  const [start, end] = P.libSpan;
  const keep = $("library").scrollTop;
  await loadLibrary(start, end);
  renderLibrary();
  changed();
  $("library").scrollTop = keep;
}

async function useZoneForRoll(rollId, zone) {
  const state = await ask("set_field", rollId, "zone", zone);
  if (state) applyState(state);
  const roll = P.rolls.get(rollId);
  if (roll) roll.zone = normalZone(zone) || zone;
  changed(false);
  renderZones();
}

function wireZones() {
  $("zonesOpen").addEventListener("click", () => showZones(false));
  $("zones").addEventListener("cancel", (event) => { if (Z.working) event.preventDefault(); });
  $("zonesBody").addEventListener("click", (event) => {
    const edit = event.target.closest("[data-edit]");
    if (edit) {
      Z.editing = edit.dataset.edit.split(".").map(Number);
      renderZones();
      const input = $("zonesBody").querySelector(".zedit input[name=zone]");
      if (input) { showExamples(input.form); input.select(); }
      return;
    }
    if (event.target.closest("[data-cancel]")) { Z.editing = null; return renderZones(); }
    const rollZone = event.target.closest("[data-roll-zone]");
    if (rollZone) return useZoneForRoll(rollZone.dataset.rollZone, rollZone.dataset.zone);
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
    const [n, k] = form.dataset.form.split(".").map(Number);
    changeGroup(n, k, form);
  });
}
