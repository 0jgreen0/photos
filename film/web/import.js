/* Film — 3 · Import. Pick frames across the rolls; send them to a Photos album.

   When the window is In Photos, the same screen is Update: the scans are in Photos already, so each
   is replaced by a new copy with its camera, lens, ISO and date in the file, which keeps the old
   one's albums, favourite and keywords. */
"use strict";

const I = {
  frames: [],                   // in shooting order: {id, roll, url, t, zone, album, seq}
  byId: new Map(),
  rolls: [],
  sel: new Set(),
  anchor: null,
  albums: [],
  folders: [],
  albumMessage: "",
  album: "",                    // In Photos mode: the one album updated scans go into
  choice: null,                 // {id, path} for an album that exists, {new: path}, or {none: true}
  query: "",
  sending: false,               // an import is running: the album it goes to stays put
  highlight: 0,
};

async function openImport() {
  const [data, albums] = await Promise.all([ask("imports"), ask("albums")]);
  if (!data) return;
  applyMode(data.mode);
  setScreen("import");
  adoptImports(data);
  if (albums) adoptAlbums(albums);
  // The album last imported into is usually the one you want again.
  const last = recall("filmAlbum");
  if (mode === "library") I.choice = { new: I.album };
  else if (!I.choice && last) {
    try {
      const saved = JSON.parse(last);
      if (saved.id ? I.albums.some((a) => a.id === saved.id) : saved.new || saved.none) I.choice = saved;
    } catch (error) { /* not ours */ }
  }
  if (!I.sel.size) I.sel = new Set(I.frames.filter((f) => !f.album).map((f) => f.id));
  renderImport();
  renderAlbums();
  firstVisit(tourFor("import"));
}

function adoptImports(data) {
  I.frames = data.frames.map((f, seq) => ({ ...f, t: f.t ? toT(f.t) : null, seq }));
  I.byId = new Map(I.frames.map((f) => [f.id, f]));
  I.rolls = data.rolls;
  I.album = data.album || "";
  I.sel = new Set([...I.sel].filter((id) => I.byId.has(id)));
}

function renderImport() {
  const byRoll = new Map(I.rolls.map((roll) => [roll.id, []]));
  for (const f of I.frames) byRoll.get(f.roll).push(f);
  $("impFrames").innerHTML = I.rolls.map((roll) => {
    const frames = byRoll.get(roll.id);
    const sent = frames.filter((f) => f.album).length;
    const inPhotos = mode === "library";
    const verb = inPhotos ? "set" : "written";
    const status = !roll.written ? `<span class="imp-flag">Dates not ${verb} yet — they will be, first</span>`
      : roll.dirty ? `<span class="imp-flag">Changed since the dates were ${verb} — they'll be ${verb} again first</span>`
      : `<span class="muted">Dates ${verb}</span>`;
    const order = inPhotos && !roll.ordered && roll.count > 1
      ? `<span class="imp-flag" title="The lab's frame numbers were lost on the way into Photos">Order may be wrong — only placed scans are re-dated</span>` : "";
    return `<section class="imp-roll" data-roll="${roll.id}">
      <h3 class="imp-roll-head"><span>${esc(roll.name)}</span>
        <span class="muted">${plural(roll.count, inPhotos ? "scan" : "frame")}${sent ? ` · ${sent === frames.length ? "all" : sent} ${inPhotos ? "updated" : "in Photos"}` : ""}${inPhotos && roll.gear.length ? ` · ${roll.gear.map(esc).join(" · ")}` : ""}</span>
        ${status}${order}
        <button class="link" data-pick-roll="${roll.id}">Select roll</button></h3>
      <div class="imp-grid">${frames.map((f) => `
        <div class="tile imp${f.album ? " sent" : ""}${I.sel.has(f.id) ? " selected" : ""}" data-id="${f.id}" title="${f.album ? `${mode === "library" ? "Updated" : "In Photos"} · ${esc(f.album)}` : f.t === null && mode === "library" ? "Keeps the date it has in Photos" : ""}">
          <img src="${f.url}" alt="" loading="lazy">
          ${f.t !== null ? `<span class="when">${shortDay(f.t)} ${clock(f.t)}</span>` : ""}
          ${f.album ? `<span class="sent-badge">✓</span>` : ""}
        </div>`).join("")}</div>
    </section>`;
  }).join("");
  renderImportFooter();
}

function refreshImportSelection() {
  $("impFrames").querySelectorAll(".tile.imp").forEach((el) => el.classList.toggle("selected", I.sel.has(el.dataset.id)));
  renderImportFooter();
}

function renderImportFooter() {
  const n = I.sel.size;
  const path = I.choice ? (I.choice.path || I.choice.new) : "";
  $("importGo").disabled = !n || !I.choice;
  $("impUnsent").textContent = mode === "library" ? "Select what isn't updated yet" : "Select what isn't in Photos yet";
  if (mode === "library") {
    $("importGo").textContent = n ? `Update ${plural(n, "scan")}` : "Update";
    $("impSummary").innerHTML = !n ? "Click a scan to pick it — ⇧-click across rolls, ⌘-click to add one, ⌘A for all."
      : `<b>${plural(n, "scan")}</b> updated in Photos, and added to <b>${esc(path)}</b>`;
    return;
  }
  $("importGo").textContent = n ? `Import ${plural(n, "frame")}` : "Import";
  $("impSummary").innerHTML = !n ? "Click a frame to pick it — ⇧-click across rolls, ⌘-click to add one, ⌘A for all."
    : !I.choice ? `<b>${plural(n, "frame")}</b> · pick an album on the right, or <b>No album</b>`
    : I.choice.none ? `<b>${plural(n, "frame")}</b> into your library, <b>no album</b>`
    : `<b>${plural(n, "frame")}</b> into <b>${esc(path)}</b>${I.choice.new ? " <span class=\"muted\">(new)</span>" : ""}`;
}

/* ── the albums ── */

/* The lists as Photos has them now. An album you had picked keeps its place if it was
   renamed or moved, and is let go if it was deleted. */
function adoptAlbums(answer) {
  I.albumMessage = answer.message || "";
  if (answer.message) return;       // couldn't be read: what was listed still stands
  I.albums = answer.albums || [];
  I.folders = answer.folders || [];
  if (I.choice && I.choice.id) {
    const now = I.albums.find((a) => a.id === I.choice.id);
    I.choice = now ? { id: now.id, path: now.path } : null;
  }
}

async function refreshAlbums() {
  if (mode === "library" || I.sending) return;
  const answer = await ask("albums");
  if (!answer || screen !== "import") return;
  adoptAlbums(answer);
  renderAlbums();
  renderImportFooter();
  return answer;
}

/* New…: an album, or a folder to put one in. Making a folder leaves the dialog open, ready
   for an album inside it. */
function askMake() {
  const form = $("makeForm");
  form.reset();
  makeNote("");
  fillFolders("");
  $("makeAsk").showModal();
  form.elements.name.focus();
}

function makeNote(text, failed = false) {
  $("makeNote").textContent = text;
  $("makeNote").classList.toggle("failed", failed);
}

function fillFolders(chosen) {
  const folders = [...I.folders].sort((a, b) => a.path.localeCompare(b.path, undefined, { numeric: true }));
  $("makeForm").elements.parent.innerHTML = `<option value="">No folder</option>` +
    folders.map((f) => `<option value="${esc(f.id)}">${esc(f.path)}</option>`).join("");
  $("makeForm").elements.parent.value = chosen;
}

async function makeGo(event) {
  event.preventDefault();
  const form = $("makeForm"), { kind, name, parent } = form.elements;
  const what = kind.value, called = name.value.trim();
  if (!called) { makeNote(`Give the ${what} a name.`, true); return name.focus(); }
  const controls = [...form.elements];
  controls.forEach((el) => { el.disabled = true; });
  makeNote(`Making the ${what} in Photos…`);
  const answer = await ask("make_in_photos", what, called, parent.value);
  controls.forEach((el) => { el.disabled = false; });
  if (!answer || !answer.ok) {
    makeNote(((answer && answer.problems) || ["Photos didn't make it."]).join(" "), true);
    return name.focus();
  }
  adoptAlbums(answer);
  if (what === "folder") {
    kind.value = "album";
    name.value = "";
    fillFolders(answer.id);
    makeNote(`${answer.existed ? "That folder was already there." : "Folder made."} Name an album to go in it, or close.`);
    $("makeCancel").textContent = "Close";
    name.focus();
  } else {
    const album = I.albums.find((a) => a.id === answer.id);
    if (album) I.choice = { id: album.id, path: album.path };
    remember("filmAlbum", JSON.stringify(I.choice));
    I.query = $("albumSearch").value = "";
    $("makeAsk").close();
    toast(answer.existed ? `“${called}” was already there, so it's picked.` : `“${called}” made and picked.`);
  }
  renderAlbums();
  renderImportFooter();
}

function albumMatches() {
  const q = I.query.trim().toLowerCase();
  const list = q ? I.albums.filter((a) => a.path.toLowerCase().includes(q)) : I.albums;
  const exact = q && I.albums.some((a) => a.path.toLowerCase() === q || a.title.toLowerCase() === q);
  return { list: list.slice(0, 200), offerNew: !!q && !exact };
}

function renderAlbums() {
  if (mode === "library") {
    const parts = I.album.split("/");
    $("impFixedTitle").textContent = parts[parts.length - 1];
    $("impFixedPath").textContent = parts.length > 1 ? `in ${parts.slice(0, -1).join("/")}` : "";
    return;
  }
  const { list, offerNew } = albumMatches();
  const typed = I.query.trim().replace(/\s*\/\s*/g, "/").replace(/^\/|\/$/g, "");
  const items = [];
  // A name that matches nothing is a new album, offered first; a partial one that
  // matches albums offers them first, and the new one after.
  const newRow = [];
  if (offerNew) {
    const parts = typed.split("/");
    const folder = parts.slice(0, -1).join("/");
    const known = !folder || I.folders.some((f) => f.path.toLowerCase() === folder.toLowerCase());
    newRow.push(`<button class="album new${I.choice && I.choice.new === typed ? " on" : ""}" data-new="${esc(typed)}">
      <span class="album-title">New album “${esc(parts[parts.length - 1])}”</span>
      <span class="album-path muted">${folder ? `in ${esc(folder)}${known ? "" : " (new folder)"}` : "at the top level"}</span></button>`);
  }
  if (!I.query.trim()) {
    items.push(`<button class="album${I.choice && I.choice.none ? " on" : ""}" data-none="1">
      <span class="album-title">No album</span>
      <span class="album-path muted">Just your library</span></button>`);
  }
  if (!list.length) items.push(...newRow);
  for (const album of list) {
    const folder = album.path.slice(0, album.path.length - album.title.length).replace(/\/$/, "");
    items.push(`<button class="album${I.choice && I.choice.id === album.id ? " on" : ""}" data-album="${esc(album.id)}">
      <span class="album-title">${esc(album.title)}</span>
      <span class="album-path muted">${folder ? esc(folder) + " · " : ""}${album.count.toLocaleString()}</span></button>`);
  }
  if (list.length) items.push(...newRow);
  if (!items.length) {
    items.push(`<p class="muted album-empty">${esc(I.albumMessage || (I.query ? "No album by that name." : "No albums yet — type a name for a new one."))}</p>`);
  }
  $("albumList").innerHTML = items.join("");
  I.highlight = Math.min(I.highlight, Math.max(0, $("albumList").querySelectorAll(".album").length - 1));
  $("albumList").querySelectorAll(".album").forEach((el, k) => el.classList.toggle("hl", k === I.highlight && document.activeElement === $("albumSearch")));
}

function chooseAlbum(el) {
  if (!el) return;
  if (el.dataset.none) I.choice = { none: true };
  else if (el.dataset.new) I.choice = { new: el.dataset.new };
  else {
    const album = I.albums.find((a) => a.id === el.dataset.album);
    if (album) I.choice = { id: album.id, path: album.path };
  }
  remember("filmAlbum", JSON.stringify(I.choice));
  renderAlbums();
  renderImportFooter();
}

function albumSearchKeys(event) {
  if (event.target !== $("albumSearch")) return;
  const items = [...$("albumList").querySelectorAll(".album")];
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    I.highlight = Math.min(Math.max(I.highlight + (event.key === "ArrowDown" ? 1 : -1), 0), Math.max(items.length - 1, 0));
    renderAlbums();
    const el = $("albumList").querySelectorAll(".album")[I.highlight];
    if (el) el.scrollIntoView({ block: "nearest" });
  } else if (event.key === "Enter") {
    event.preventDefault();
    chooseAlbum(items[I.highlight]);
  } else if (event.key === "Escape") {
    $("albumSearch").blur();
    renderAlbums();
  }
}

/* ── selecting ── */

function importRange(fromId, toId) {
  const a = I.byId.get(fromId).seq, b = I.byId.get(toId).seq;
  return I.frames.slice(Math.min(a, b), Math.max(a, b) + 1).map((f) => f.id);
}

function onImportClick(event) {
  const pickRoll = event.target.closest("[data-pick-roll]");
  if (pickRoll) {
    const ids = I.frames.filter((f) => f.roll === pickRoll.dataset.pickRoll).map((f) => f.id);
    I.sel = event.metaKey || event.shiftKey ? new Set([...I.sel, ...ids]) : new Set(ids);
    return refreshImportSelection();
  }
  const tile = event.target.closest(".tile.imp");
  if (!tile) {
    if (!event.target.closest("button")) { I.sel = new Set(); refreshImportSelection(); }
    return;
  }
  const id = tile.dataset.id;
  // ⇧-click runs in shooting order, across one roll's end and into the next.
  if (event.shiftKey && I.anchor && I.byId.has(I.anchor)) I.sel = new Set([...(event.metaKey ? I.sel : []), ...importRange(I.anchor, id)]);
  else if (event.metaKey) {
    if (I.sel.has(id)) I.sel.delete(id); else I.sel.add(id);
    I.anchor = id;
  } else {
    I.sel = new Set([id]);
    I.anchor = id;
  }
  refreshImportSelection();
}

function importKeys(event) {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "a") {
    event.preventDefault();
    I.sel = new Set(I.frames.map((f) => f.id));
    return refreshImportSelection();
  }
  if (event.key === "Escape") { I.sel = new Set(); return refreshImportSelection(); }
  if (mode !== "library" && !event.metaKey && !event.ctrlKey && !$("albumNew").disabled) {
    if (event.key.toLowerCase() === "n") { event.preventDefault(); return askMake(); }
    if (event.key.toLowerCase() === "r") { event.preventDefault(); return $("albumRefresh").click(); }
  }
  if (event.key === "Enter") { event.preventDefault(); return importGo(); }
  if (event.key === " ") {
    event.preventDefault();
    const first = I.frames.find((f) => I.sel.has(f.id));
    if (first) openLightbox("imp", first.seq);
  }
}

LIGHTBOX.imp = {
  items: () => I.frames.map((f) => ({ id: f.id, url: f.url,
    caption: (f.t === null ? (mode === "library" ? "Keeps the date it has in Photos" : "Not dated yet")
      : `${longWhen(f.t)}${f.zone ? ` · ${zoneLong(f.zone, f.t)}` : ""}`) + (f.album ? ` · in ${f.album}` : "") })),
  close: (item) => { I.sel = new Set([item.id]); I.anchor = item.id; refreshImportSelection(); },
};

/* ── importing ── */

function importGo() {
  if (mode === "library") return updateGo();
  const ids = I.frames.filter((f) => I.sel.has(f.id)).map((f) => f.id);
  if (!ids.length) return toast("Pick some frames first.");
  if (!I.choice) { $("albumSearch").focus(); return toast("Pick an album on the right, or No album."); }
  const path = I.choice.path || I.choice.new;
  const rollIds = new Set(ids.map((id) => I.byId.get(id).roll));
  const stale = I.rolls.filter((roll) => rollIds.has(roll.id) && (roll.dirty || !roll.written));
  const again = ids.filter((id) => I.byId.get(id).album);
  const items = [];
  if (stale.length) items.push(`<li>Dates are written first, into ${stale.length === 1 ? `“${esc(stale[0].name)}”` : plural(stale.length, "roll")} — the same as <b>Write dates</b> on Frames</li>`);
  items.push(`<li>${plural(ids.length, "frame")} ${ids.length === 1 ? "goes" : "go"} into ${I.choice.none ? "your library, in <b>no album</b>" : `${I.choice.new ? "a new album, " : ""}<b>${esc(path)}</b>`}, in shooting order</li>`);
  confirmThen({
    title: `Import ${plural(ids.length, "frame")} into Photos?`,
    body: `<ul>${items.join("")}</ul><p class="muted">Photos keeps its own copy. <i>Film</i>'s copies stay until you remove the roll on Rolls. The first time, macOS asks whether <i>Film</i> may control Photos.</p>`,
    warn: again.length ? `${plural(again.length, "frame")} ${again.length === 1 ? "is" : "are"} already in Photos and would be there twice.` : "",
    go: stale.length ? "Write dates & import" : "Import",
    run: () => runImport(ids, stale.length > 0),
  });
}

async function runImport(ids, writeFirst) {
  const buttons = ["importGo", "albumNew", "albumRefresh"].map($);
  buttons.forEach((el) => { el.disabled = true; });
  I.sending = true;
  try {
    await sendFrames(ids, writeFirst);
  } finally {
    I.sending = false;
    buttons.slice(1).forEach((el) => { el.disabled = false; });
  }
}

async function sendFrames(ids, writeFirst) {
  if (writeFirst) {
    $("impSummary").textContent = "Writing dates…";
    const written = await ask("write_dates", null);
    if (!written || !written.ok) {
      renderImportFooter();
      return toast(((written && written.problems) || ["The dates didn't write — nothing was imported."]).join("\n"));
    }
    P.range = "";               // Frames reads the written places afresh next time
  }
  $("impSummary").textContent = "Importing into Photos…";
  const answer = await ask("import_frames", ids, I.choice);
  if (!answer) return renderImportFooter();
  if (!answer.ok) {
    renderImportFooter();
    if (answer.needsWrite) return toast(`${answer.needsWrite.join(", ")} changed while importing — try again.`);
    return toast((answer.problems || ["Photos didn't take them."]).join("\n"));
  }
  adoptImports(answer.imports);
  if (I.choice.new) {
    // Made now, so it can be found by name next time.
    const fresh = await ask("albums");
    if (fresh) adoptAlbums(fresh);
    const made = I.albums.find((a) => a.path.toLowerCase() === I.choice.new.toLowerCase());
    if (made) { I.choice = { id: made.id, path: made.path }; remember("filmAlbum", JSON.stringify(I.choice)); }
  }
  I.sel = new Set();
  renderImport();
  renderAlbums();
  const into = I.choice.none ? answer.album : `“${answer.album}”`;
  toast(answer.taken === answer.total ? `Imported ${plural(answer.total, "frame")} into ${into}.`
    : `Photos took ${answer.taken} of ${answer.total} — it skips files it can't read. They're in ${into}.`);
}

/* ── In Photos: updating in place ── */

function updateGo() {
  const picked = I.frames.filter((f) => I.sel.has(f.id));
  if (!picked.length) return toast("Pick some scans first.");
  const rollIds = new Set(picked.map((f) => f.roll));
  const rolls = I.rolls.filter((roll) => rollIds.has(roll.id));
  const stale = rolls.filter((roll) => roll.dirty || !roll.written);
  // Only a roll that lost its order leaves unplaced scans where they are; setting the
  // dates of one in order spreads them between the placed ones.
  const unordered = new Set(rolls.filter((roll) => !roll.ordered).map((roll) => roll.id));
  const keeping = picked.filter((f) => f.t === null && unordered.has(f.roll)).length;
  const gear = (roll) => roll.gear.length ? roll.gear.map((w) => `<b>${esc(w)}</b>`).join(" · ")
    : "no camera set, so Photos goes on naming the scanner";
  const items = [];
  if (stale.length) items.push(`<li>Dates are set first for ${stale.length === 1 ? `“${esc(stale[0].name)}”` : plural(stale.length, "roll")} — the same as <b>Set dates</b> on Frames</li>`);
  items.push(`<li><b>${plural(picked.length, "scan")}</b> ${picked.length === 1 ? "is" : "are"} imported again, with the camera, lens, ISO, date and time zone written into the file — any already done are left alone</li>`);
  // One line when every roll has the same gear; otherwise a line a roll.
  if (new Set(rolls.map((roll) => roll.gear.join("\n"))).size === 1) items.push(`<li>${gear(rolls[0])}</li>`);
  else for (const roll of rolls) items.push(`<li><b>${esc(roll.name)}</b>: ${gear(roll)}</li>`);
  if (keeping) items.push(`<li>${plural(keeping, "scan")} you didn't place ${keeping === 1 ? "keeps its" : "keep their"} date</li>`);
  items.push(`<li>Albums, favourites, keywords and rotations carry over; the film is added as a keyword. Other edits and named people don't.</li>`);
  items.push(`<li>The new copies also go into <b>${esc(I.album)}</b>. Once each is checked, Photos asks before deleting the old ones, which stay in Recently Deleted for 30 days.</li>`);
  confirmThen({
    title: `Replace ${plural(picked.length, "scan")} in Photos?`,
    body: `<ul>${items.join("")}</ul><p class="muted">The first time, macOS asks whether <i>Film</i> may control Photos and change your library.</p>`,
    go: stale.length ? "Set dates & replace" : "Replace",
    run: () => runUpdate(picked.map((f) => f.id), stale.length > 0),
  });
}

async function runUpdate(ids, setFirst) {
  $("importGo").disabled = true;
  if (setFirst) {
    $("impSummary").textContent = "Setting dates…";
    const written = await ask("write_dates", null);
    if (!written || !written.ok) {
      renderImportFooter();
      return toast(((written && written.problems) || ["The dates didn't set — nothing was changed in Photos."]).join("\n"));
    }
    P.range = "";
  }
  $("impSummary").textContent = "Updating Photos…";
  const answer = await ask("update_photos", ids);
  if (!answer) return renderImportFooter();
  if (!answer.ok) {
    renderImportFooter();
    if (answer.needsWrite) return toast(`${answer.needsWrite.join(", ")} changed while updating — try again.`);
    return toast((answer.problems || ["Photos didn't take the changes."]).join("\n"));
  }
  adoptImports(answer.imports);
  P.range = "";                 // the library pane reads the new copies next time
  I.sel = new Set();
  renderImport();
  renderAlbums();
  const { replaced, skipped, wrong, total } = answer;
  const said = [];
  if (!replaced && skipped === total) said.push(`Nothing to do — ${total === 1 ? "it was" : `all ${total} were`} already done.`);
  else if (replaced) said.push(`Replaced ${plural(replaced, "scan")} — the new copies are in “${answer.album}”.`);
  if (replaced && skipped) said.push(`${skipped} ${skipped === 1 ? "was" : "were"} already done.`);
  if (wrong) said.push(`${wrong} new ${wrong === 1 ? "copy" : "copies"} didn't show the right date or camera, so the old ${wrong === 1 ? "one was" : "ones were"} kept — compare them in Photos.`);
  if (answer.deleted) said.push("The old copies are in Recently Deleted.");
  if (answer.kept) said.push(`The old copies weren't deleted — they're in “${answer.kept}”.`);
  toast([...said, ...(answer.problems || [])].join("\n"));
}

function wireImport() {
  $("impFrames").addEventListener("click", onImportClick);
  $("impFrames").addEventListener("mousedown", (event) => { if (event.shiftKey) event.preventDefault(); });
  $("impFrames").addEventListener("dblclick", (event) => {
    const tile = event.target.closest(".tile.imp");
    if (tile) openLightbox("imp", I.byId.get(tile.dataset.id).seq);
  });
  $("albumSearch").addEventListener("input", () => { I.query = $("albumSearch").value; I.highlight = 0; renderAlbums(); });
  $("albumSearch").addEventListener("focus", renderAlbums);
  $("albumSearch").addEventListener("blur", () => setTimeout(renderAlbums, 0));
  $("albumList").addEventListener("mousedown", (event) => event.preventDefault());   // keep the search's focus
  $("albumList").addEventListener("click", (event) => chooseAlbum(event.target.closest(".album")));
  $("albumRefresh").addEventListener("click", async () => {
    const answer = await refreshAlbums();
    if (answer) toast(answer.message || `${plural(I.albums.length, "album")}, up to date.`);
  });
  $("albumNew").addEventListener("click", askMake);
  $("makeCancel").addEventListener("click", () => $("makeAsk").close());
  $("makeAsk").addEventListener("close", () => { $("makeCancel").textContent = "Cancel"; });
  $("makeForm").addEventListener("submit", makeGo);
  // Back to the name, so ⏎ still creates after picking Album or Folder.
  $("makeForm").addEventListener("change", (event) => { if (event.target.name === "kind") $("makeForm").elements.name.focus(); });
  // Back from Photos, where an album may have been made, renamed or deleted.
  window.addEventListener("focus", () => { if (screen === "import" && !$("makeAsk").open && !$("confirm").open) refreshAlbums(); });
  $("importGo").addEventListener("click", importGo);
  $("impUnsent").addEventListener("click", () => {
    I.sel = new Set(I.frames.filter((f) => !f.album).map((f) => f.id));
    refreshImportSelection();
  });
}
