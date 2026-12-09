/* Film — 1 · Rolls. A form per roll, owned by Python — and, when the window is In Photos, the picker
   that finds scans already in the library. */
"use strict";

let S = null;                   // the Rolls state, as Python last sent it

const R = {
  sel: new Set(),
  anchor: null,
  cards: new Map(),
  pendingField: Promise.resolve(),
  tried: false,                 // "Needed" only turns red once you've tried to go on
  mode: "",                     // the mode the cards were built for
  found: [],                    // the scan picker's rolls, as Python found them
  picked: new Set(),
};

function applyState(next) {
  if (!next || !next.rolls) return;
  S = next;
  applyMode(S.mode);
  if (R.mode !== S.mode) {
    // The other mode's rolls: a roll id can mean a different roll there.
    for (const card of R.cards.values()) card.el.remove();
    R.cards.clear();
    R.sel = new Set();
    R.mode = S.mode;
  }
  if (S.problems && S.problems.length) toast(S.problems.join("\n"));
  renderRolls();
  renderRollsFooter();
  setStepsEnabled(S.ready && !S.busy);
  if (LB && LB.kind === "rolls") renderLightbox();
  placeTour();
}
window.applyState = applyState;
window.rollsDropped = (state) => {
  if (screen !== "rolls") go("rolls");
  applyState(state);
};

async function call(method, ...args) {
  const answer = await ask(method, ...args);
  if (answer) applyState(answer);
  return answer;
}

const FIELDS = [
  // group, key, label, placeholder, kind
  ["gear", "camera", "Camera", "e.g. Nikon FM2", ""],
  ["gear", "lens", "Lens", "e.g. 50mm f/1.8", ""],
  ["gear", "film", "Film", "e.g. Portra 400", ""],
  ["gear", "iso", "ISO", "400", "narrow"],
  ["when", "zone", "Time zone", "", "zone"],
  ["when", "start", "From", "", "date"],
  ["when", "end", "To", "", "date"],
];

function rollFrames() {
  return S ? S.rolls.flatMap((roll) => roll.frames.map((frame, k) =>
    ({ ...frame, roll, fixed: roll.inPhotos, caption: `${roll.name} · ${k + 1} of ${roll.frames.length}` }))) : [];
}

function renderRolls() {
  const list = $("rolls");
  $("drop").hidden = S.rolls.length > 0;
  $("findEmpty").hidden = S.rolls.length > 0;
  const live = new Set(S.rolls.map((roll) => roll.id));
  for (const [id, card] of R.cards) {
    if (!live.has(id)) { card.el.remove(); R.cards.delete(id); }
  }
  const frames = new Set(rollFrames().map((f) => f.id));
  R.sel = new Set([...R.sel].filter((id) => frames.has(id)));
  S.rolls.forEach((roll, position) => {
    let card = R.cards.get(roll.id);
    if (!card) { card = buildCard(roll); R.cards.set(roll.id, card); }
    if (list.children[position] !== card.el) list.insertBefore(card.el, list.children[position] || null);
    updateCard(card, roll);
  });
}

/* Built once per roll and then updated in place, so a field you have just tabbed into
   isn't swept away by the answer to the one you left. A roll in Photos has no turns:
   Photos turns its own photos. */
function buildCard(roll) {
  const el = document.createElement("section");
  el.className = "roll";
  el.dataset.roll = roll.id;
  const field = ([, key, label, placeholder, kind]) => `
    <label class="field ${kind}">
      <span>${label}</span>
      <input data-field="${key}" type="${kind === "date" ? "date" : "text"}" ${kind === "date" ? "required" : ""}
             ${key === "zone" ? 'list="zoneNames"' : ""} placeholder="${esc(placeholder)}"
             spellcheck="false" autocomplete="off">
      <small></small>
    </label>`;
  el.innerHTML = `
    <div class="roll-head">
      <h2>${esc(roll.name)}</h2>
      <span class="meta"></span>
      <span class="actions">
        <button class="link" data-act="copy" title="Give every other roll this camera, lens, film, ISO and time zone">Same for every roll</button>
        <button class="link" data-act="remove" title="${roll.inPhotos ? "Close this roll — nothing in Photos changes" : "Close this roll and delete its copies — the folder it came from isn't touched"}">Remove</button>
      </span>
    </div>
    <div class="fields">
      <div class="group">${FIELDS.filter((f) => f[0] === "gear").map(field).join("")}</div>
      <div class="group">${FIELDS.filter((f) => f[0] === "when").map(field).join("")}</div>
      <div class="check-line"></div>
    </div>
    <div class="frames">${roll.frames.map((frame) => `
      <div class="thumb" data-id="${frame.id}">
        <img src="${frame.url}" alt="" loading="lazy" draggable="false">
        ${roll.inPhotos ? "" : `<span class="turns"><button data-turn="-1" title="Turn anticlockwise (⇧⌘R)">↺</button><button data-turn="1" title="Turn clockwise (⌘R)">↻</button></span>`}
      </div>`).join("")}</div>`;
  const card = { el, inputs: {}, thumbs: new Map() };
  el.querySelectorAll("input[data-field]").forEach((input) => { card.inputs[input.dataset.field] = input; });
  el.querySelectorAll(".thumb").forEach((thumb) => card.thumbs.set(thumb.dataset.id, thumb));
  return card;
}

function updateCard(card, roll) {
  for (const [key, input] of Object.entries(card.inputs)) {
    const value = key in roll.gear ? roll.gear[key] : roll[key];
    if (document.activeElement !== input) input.value = value || "";
    if (key === "zone") input.placeholder = S.macZone ? `e.g. ${S.macZone}` : "e.g. Europe/Rome";
    const error = roll.errors[key] || "";
    const shown = error === "Needed" && !R.tried ? "" : error;
    input.closest(".field").classList.toggle("bad", !!shown);
    input.closest(".field").querySelector("small").textContent = shown;
  }

  const meta = [plural(roll.frames.length, roll.inPhotos ? "scan" : "frame")];
  if (roll.placed) meta.push(`${roll.placed} placed`);
  const sent = roll.inPhotos ? "updated" : "in Photos";
  if (roll.imported) meta.push(roll.imported === roll.frames.length ? `all ${sent}` : `${roll.imported} ${sent}`);
  if (roll.checking) meta.push("Vision is checking which way is up…");
  card.el.querySelector(".meta").textContent = meta.join(" · ");
  card.el.querySelector("[data-act=copy]").hidden = S.rolls.length < 2;

  // A check that the dates are the trip you meant, before the next screen shows you.
  const notes = [];
  if (S.libraryError) notes.push("Your Photos library can't be read, so there will be nothing to place against.");
  else if (roll.days > 400) notes.push(`That's ${roll.days.toLocaleString()} days for one roll — is the year right?`);
  else if (roll.library === 0) notes.push("Nothing in your library from these dates — is the year right?");
  else if (roll.library) notes.push(`${roll.library.toLocaleString()} photos in your library from these dates.`);
  if (roll.inPhotos && !roll.ordered && roll.frames.length > 1) {
    notes.push("The lab's frame numbers were lost on the way into Photos, so this may not be the order they were shot in. Only the frames you place are re-dated.");
  } else if (roll.scanner && !roll.gear.camera && !roll.inPhotos) {
    notes.push(`The files name ${roll.scanner} — the lab's scanner, not the camera, so it isn't filled in.`);
  }
  card.el.querySelector(".check-line").textContent = notes.join(" ");

  for (const frame of roll.frames) {
    const thumb = card.thumbs.get(frame.id);
    if (!thumb) continue;
    const img = thumb.querySelector("img");
    if (img.getAttribute("src") !== frame.url) {
      // A frame just saved upright: the new picture arrives turned, so the old turn
      // shouldn't animate back off it.
      img.style.transition = "none";
      img.src = frame.url;
      requestAnimationFrame(() => { img.style.transition = ""; });
    }
    thumb.style.setProperty("--turn", frame.turn);
    thumb.classList.toggle("turned", frame.turn !== 0);
    thumb.classList.toggle("selected", R.sel.has(frame.id));
    thumb.title = frame.turn ? "Turned — written when you save" : "";
  }
}

function renderRollsFooter() {
  const frames = S.rolls.reduce((n, roll) => n + roll.frames.length, 0);
  const turning = S.rolls.reduce((n, roll) => n + roll.frames.filter((f) => f.turn).length, 0);
  $("continue").disabled = !S.rolls.length || !!S.busy;
  if (S.busy) { $("summary").textContent = S.busy; return; }
  if (!S.rolls.length) { $("summary").textContent = ""; return; }
  $("summary").innerHTML = `<b>${plural(S.rolls.length, "roll")}</b> · ${plural(frames, mode === "library" ? "scan" : "frame")}` +
    (turning ? ` · ${turning} to turn when you save` : "") +
    (S.missing ? ` · ${esc(S.missing)}` : "");
}

/* Turned on screen at once; written into the copies with everything else on save. A scan
   already in Photos isn't Film's to turn. */
function turnFrames(ids, quarters) {
  const fixed = new Set(rollFrames().filter((f) => f.fixed).map((f) => f.id));
  ids = ids.filter((id) => !fixed.has(id));
  if (!ids.length) return toast("Scans already in Photos are turned in Photos.");
  for (const roll of S.rolls) {
    for (const frame of roll.frames) {
      if (ids.includes(frame.id)) frame.turn = (((frame.turn + quarters) % 4) + 4) % 4;
    }
  }
  renderRolls();
  renderRollsFooter();
  if (LB && LB.kind === "rolls") renderLightbox();
  call("turn", ids, quarters);
}

function turnLightbox(quarters) {
  if (!LB || LB.kind !== "rolls") return;
  const item = lightboxItems()[LB.index];
  if (item) turnFrames([item.id], quarters);
}

LIGHTBOX.rolls = {
  items: rollFrames,
  close: (item) => { R.sel = new Set([item.id]); R.anchor = item.id; if (S) renderRolls(); },
};

function rollSelectionRange(from, to) {
  const order = rollFrames().map((f) => f.id);
  const [a, b] = [order.indexOf(from), order.indexOf(to)].sort((x, y) => x - y);
  return a < 0 ? [to] : order.slice(a, b + 1);
}

/* Save the Rolls step, then go on to `next` — Frames, unless you clicked Import. */
async function saveAndContinue(next = "frames") {
  // A field still focused hasn't sent its value; blurring sends it, and it is waited for.
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  await R.pendingField;
  if (!S || !S.rolls.length) return toast("Drop a folder of scans on the window first.");
  if (S.busy) return toast(`${S.busy.replace(/…$/, "")} — a moment.`);
  if (!S.ready) {
    R.tried = true;
    renderRolls();
    return toast(`${S.missing}.`);
  }
  const turning = S.rolls.reduce((n, roll) => n + roll.frames.filter((f) => f.turn).length, 0);
  const tagged = S.rolls.filter((roll) => roll.gearChanged && roll.gearShown.length);
  if (!turning && !tagged.length) return finishSetup(next);

  const items = [];
  if (turning) items.push(`<li>Turn <b>${plural(turning, "frame")}</b> — the orientation tag only; no pixels are re-encoded</li>`);
  for (const roll of tagged) {
    items.push(`<li>${S.rolls.length > 1 ? `<b>${esc(roll.name)}</b>: ` : ""}` +
      roll.gearShown.map(([what, value]) => `${esc(what)} <b>${esc(value)}</b>`).join(" · ") +
      ` <span class="muted">(${plural(roll.frames.length, "frame")})</span></li>`);
  }
  confirmThen({
    title: "Save into the scans?",
    body: `<ul>${items.join("")}</ul><p class="muted">Written into <i>Film</i>'s copies — the folders you added stay exactly as they were. Dates are written on the next screen.</p>`,
    go: "Save & continue",
    run: () => finishSetup(next),
  });
}

async function finishSetup(next) {
  $("summary").textContent = "Saving…";
  const answer = await ask("save_setup");
  if (!answer) return;
  applyState(answer.state);
  if (!answer.ok) return;
  const { turned = 0, tagged = 0 } = answer.written || {};
  const said = [];
  if (turned) said.push(`turned ${plural(turned, "frame")}`);
  if (tagged) said.push(`tagged ${plural(tagged, "frame")}`);
  if (said.length) toast(`Saved — ${said.join(", ")}.`);
  return next === "import" ? openImport() : openFrames();
}

function removeRoll(rollId) {
  const roll = S.rolls.find((r) => r.id === rollId);
  if (!roll) return;
  confirmThen({
    title: `Remove “${roll.name}”?`,
    body: roll.inPhotos
      ? `<p>It closes here; nothing in Photos changes. Open it again from <b>Find scans</b> and its dates and placements come back.</p>`
      : `<p>Its copies in <i>Film</i> are deleted. The folder it came from isn't touched, and if you add it again, its dates and placements come back.</p>` +
        (roll.imported ? `<p class="muted">The ${plural(roll.imported, "frame")} already imported stay in Photos.</p>` : ""),
    go: "Remove",
    run: () => call("remove_roll", rollId),
  });
}

/* ── In Photos: finding the scans ── */

async function openScanPicker() {
  R.picked = new Set();
  $("scanList").innerHTML = `<p class="muted">Looking through your library…</p>`;
  $("scanPickerNote").textContent = "";
  renderPickerFoot();
  if (!$("scanPicker").open) $("scanPicker").showModal();
  const found = await ask("find_scans");
  if (!found) return;
  R.found = found.groups || [];
  const total = R.found.reduce((n, g) => n + g.count, 0);
  $("scanPickerNote").textContent = found.message ||
    (R.found.length ? `${plural(total, "scan")} by a film scanner, in ${plural(R.found.length, "roll")}, newest first.`
                    : "No photos in your library name a film scanner as their camera.");
  renderScanList();
}

function renderScanList() {
  $("scanList").innerHTML = R.found.map((g) => {
    const notes = [plural(g.count, "scan")];
    if (g.dated) notes.push(g.dated === g.count ? "all dated already" : `${g.dated} dated already`);
    if (g.updated) notes.push(`${g.updated} updated by <i>Film</i>`);
    return `<label class="scan-row${g.open ? " open" : ""}${R.picked.has(g.key) ? " on" : ""}" data-key="${esc(g.key)}">
      <input type="checkbox" ${g.open ? "disabled checked" : R.picked.has(g.key) ? "checked" : ""}>
      <span class="scan-thumbs">${g.thumbs.map((url) => `<img src="${url}" alt="" loading="lazy">`).join("")}</span>
      <span class="scan-text"><b>${esc(g.name)}</b>
        <span class="muted">${notes.join(" · ")}</span>
        ${g.open ? `<span class="muted">Open</span>` : !g.ordered ? `<span class="scan-flag" title="Saved through an iPhone, these lost the lab's frame numbers">Order may be wrong</span>` : ""}</span>
    </label>`;
  }).join("");
  renderPickerFoot();
}

function renderPickerFoot() {
  const n = R.picked.size;
  const scans = R.found.filter((g) => R.picked.has(g.key)).reduce((sum, g) => sum + g.count, 0);
  $("scanPickerGo").disabled = !n;
  $("scanPickerGo").textContent = n ? `Open ${plural(n, "roll")}` : "Open";
  $("scanPickerCount").textContent = n ? plural(scans, "scan") : "";
}

async function openPicked() {
  const keys = R.found.filter((g) => R.picked.has(g.key)).map((g) => g.key);
  $("scanPicker").close();
  if (keys.length) await call("add_scans", keys);
}

function rollsKeys(event) {
  if (!S) return;
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "r") {
    event.preventDefault();           // and keep ⌘R from reloading the page
    if (!R.sel.size) return toast("Click a frame first — ⇧-click or ⌘-click for several.");
    return turnFrames([...R.sel], event.shiftKey ? -1 : 1);
  }
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "a") {
    event.preventDefault();
    R.sel = new Set(rollFrames().map((f) => f.id));
    return renderRolls();
  }
  if (event.key === "Escape") { R.sel = new Set(); return renderRolls(); }
  if (event.key === " " && R.sel.size) {
    event.preventDefault();
    const first = rollFrames().findIndex((f) => R.sel.has(f.id));
    openLightbox("rolls", first);
  }
}

function wireRolls() {
  $("add").addEventListener("click", () => call("pick_folder"));
  $("addEmpty").addEventListener("click", () => call("pick_folder"));
  $("findScans").addEventListener("click", openScanPicker);
  $("findEmptyGo").addEventListener("click", openScanPicker);
  for (const button of document.querySelectorAll(".modes button")) {
    button.addEventListener("click", async () => {
      if (button.dataset.mode === mode) return;
      const state = await call("set_mode", button.dataset.mode);
      if (state && state.mode === "library" && !state.rolls.length) openScanPicker();
    });
  }
  $("scanList").addEventListener("change", (event) => {
    const row = event.target.closest(".scan-row");
    if (!row || event.target.disabled) return;
    if (event.target.checked) R.picked.add(row.dataset.key); else R.picked.delete(row.dataset.key);
    row.classList.toggle("on", event.target.checked);
    renderPickerFoot();
  });
  $("scanList").addEventListener("dblclick", (event) => {
    const row = event.target.closest(".scan-row:not(.open)");
    if (!row) return;
    R.picked.add(row.dataset.key);
    openPicked();
  });
  $("scanPickerCancel").addEventListener("click", () => $("scanPicker").close());
  $("scanPickerGo").addEventListener("click", openPicked);
  $("continue").addEventListener("click", () => saveAndContinue("frames"));

  $("rolls").addEventListener("change", (event) => {
    const input = event.target.closest("input[data-field]");
    if (!input) return;
    const roll = input.closest(".roll").dataset.roll;
    R.pendingField = call("set_field", roll, input.dataset.field, input.value);
  });
  // Return in a field sends it, the way it would in any form.
  $("rolls").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target.matches("input[data-field]")) event.target.blur();
  });

  $("rolls").addEventListener("click", (event) => {
    const act = event.target.closest("[data-act]");
    if (act) {
      const roll = act.closest(".roll").dataset.roll;
      return act.dataset.act === "copy" ? call("copy_to_all", roll) : removeRoll(roll);
    }
    const turn = event.target.closest("[data-turn]");
    if (turn) {
      const id = turn.closest(".thumb").dataset.id;
      return turnFrames(R.sel.has(id) ? [...R.sel] : [id], Number(turn.dataset.turn));
    }
    const thumb = event.target.closest(".thumb");
    if (!thumb) return;
    const id = thumb.dataset.id;
    if (event.shiftKey && R.anchor) R.sel = new Set(rollSelectionRange(R.anchor, id));
    else if (event.metaKey) {
      if (R.sel.has(id)) R.sel.delete(id); else R.sel.add(id);
      R.anchor = id;
    } else {
      R.sel = new Set([id]);
      R.anchor = id;
    }
    renderRolls();
  });
  $("rolls").addEventListener("dblclick", (event) => {
    const thumb = event.target.closest(".thumb");
    if (thumb && !event.target.closest("[data-turn]")) {
      openLightbox("rolls", rollFrames().findIndex((f) => f.id === thumb.dataset.id));
    }
  });
}
