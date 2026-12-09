/* Film — the walkthrough.

   Most of what this window does is a gesture — a folder dropped on it, frames dragged onto
   a photo, a pin moved — and a gesture is the one thing a button label can't tell you
   exists. So each screen has a short tour, shown by itself the first time you reach it
   (unless you turn them off) and from ? (or the ? key) after that. Each step lights up the real control when it is
   on screen; the drags are also acted out in miniature on the card. */
"use strict";

const CURSOR = `<svg class="d-cursor" viewBox="0 0 12 18"><path d="M1 1v14l3.6-3.4 2.6 5.6 2.2-1-2.6-5.4H12z"/></svg>`;

const TOUR_DEMOS = {
  // A frame carried from the strip onto a library photo, landing just after it.
  drag: `
    <div class="d-library">
      ${["p1", "p2", "p3", "p4", "p2", "p1", "p3", "p4"].map((p, n) =>
        `<i class="d-at ${p}${n === 5 ? " d-hit" : ""}" style="left:${10 + (n % 4) * 40}px;top:${12 + Math.floor(n / 4) * 40}px"></i>`).join("")}
      <i class="d-at d-landed" style="left:${10 + 2 * 40}px;top:${12 + 40}px"></i>
    </div>
    <div class="d-strip">
      ${[0, 1, 2, 3, 4, 5].map((n) => `<i class="d-at${n === 1 ? " d-picked" : ""}" style="left:${12 + (n % 2) * 40}px;top:${12 + Math.floor(n / 2) * 38}px"></i>`).join("")}
    </div>
    <div class="d-ghost"><i></i>${CURSOR}</div>`,

  // Two pins, and the frames between them stretching as one moves.
  pins: `
    <div class="d-line"></div>
    <i class="d-frame d-pin-a" style="left:16px"></i>
    ${[1, 2, 3, 4].map((n) => `<i class="d-frame d-mid d-mid-${n}" style="--n:${n}"></i>`).join("")}
    <i class="d-frame d-pin-b"></i>
    <span class="d-pinmark d-pm-a"></span><span class="d-pinmark d-pm-b"></span>
    <span class="d-label" style="left:12px">pinned</span><span class="d-label d-label-b">pinned — moving</span>`,
};

const TOURS = {
  rolls: [
    {
      title: "Rolls → Frames → Import",
      body: "<i>Film</i> dates scans against the photos in your library, then imports them. " +
            "<kbd>→</kbd> next, <kbd>esc</kbd> skip.",
    },
    {
      target: [".modes"],
      title: "Folders or In Photos",
      body: "<b>Folders</b> dates scans you drop in, then imports them. <b>In Photos</b> " +
            "finds scans already in your library by the scanner that made them, and " +
            "updates them where they are.",
    },
    {
      target: ["#drop", "#add", "#findEmpty", "#findScans"],
      title: "Add rolls",
      body: "Drop a folder of scans anywhere on the window; a folder of folders adds one " +
            "roll each. Scans are copied in, so the originals aren't changed. The window " +
            "reopens where you left off.",
    },
    {
      target: [".roll .fields", "#rolls"],
      title: "Roll details",
      body: "Camera, lens, film and ISO are written to every frame. <b>Time zone</b> is " +
            "where the roll was shot; <b>From</b> and <b>To</b> set which days of the " +
            "library are shown. <b>Same for every roll</b> copies the gear and zone across.",
    },
    {
      target: [".roll .frames", "#rolls"],
      title: "Orientation",
      body: "Vision rotates frames that are the wrong way up as each roll is added. An " +
            "<b>amber dot</b> marks an unsaved rotation. <kbd>⌘R</kbd> / <kbd>⇧⌘R</kbd> " +
            "rotate the selected frame; <kbd>space</kbd> enlarges it.",
    },
    {
      target: ["#continue"],
      title: "Save & continue",
      body: "Saves rotations and details to <i>Film</i>'s copies and opens <b>Frames</b>. " +
            "<kbd>?</kbd> reopens this tour.",
    },
  ],
  frames: [
    {
      target: ["#library"],
      title: "Library",
      body: "Every photo from the rolls' days, by day, including those only in iCloud. " +
            "Each day shows its <b>time zone</b>, in amber where it changes. <b>Zones</b> " +
            "lists them all and corrects any that are wrong.",
    },
    {
      target: ["#filmPane"],
      demo: "drag",
      title: "Place frames",
      body: "Select frames (<kbd>⇧</kbd>-click, or drag across) and drop them on the " +
            "library photo they were taken next to. Let go on its left half and they go " +
            "before it, on its right half after it, in that photo's zone.",
    },
    {
      target: [".hud"],
      title: "Adjust",
      body: "<kbd>←</kbd> <kbd>→</kbd> put them before or after the photo. <kbd>⇧</kbd>" +
            "<kbd>←</kbd> <kbd>⇧</kbd><kbd>→</kbd> move them by the step, which " +
            "<kbd>↑</kbd> <kbd>↓</kbd> change. Or type minutes (<b>−20</b>) or a time " +
            "(<b>14:30</b>) and press <kbd>⏎</kbd>.",
    },
    {
      target: ["#film"],
      demo: "pins",
      title: "Pins",
      body: "<kbd>⌘</kbd>-click a placed frame to pin it; frames since the last pin are " +
            "spaced evenly. Moving a pin stretches the frames either side, and it can't " +
            "pass them. <kbd>L</kbd> locks a pin so it moves alone.",
    },
    {
      target: ["#zonesOpen"],
      title: "Time zones",
      body: "A dropped frame takes the zone of the photo it lands on, and later frames " +
            "follow. <kbd>Z</kbd> sets the zone of the selected frames.",
    },
    {
      target: ["#writeDates"],
      title: "Write dates",
      body: "Placements are saved as you go. <b>Write dates</b> (<b>Set dates</b> in In " +
            "Photos) fixes them and spaces unplaced frames between placed ones. " +
            "<kbd>⌘Z</kbd> undoes; <kbd>⌘−</kbd> <kbd>⌘+</kbd> resize the pane under the pointer.",
    },
  ],
  import: [
    {
      target: ["#impFrames"],
      title: "Select frames",
      body: "Click, <kbd>⇧</kbd>-click for a range, <kbd>⌘</kbd>-click to add or remove, " +
            "<kbd>⌘A</kbd> for all. <b>✓</b> marks frames already in Photos.",
    },
    {
      target: ["#impSide"],
      title: "Album",
      body: "Type to search, or pick <b>No album</b>. <b>New…</b> makes an album or a folder, and <b>↻</b> reads the " +
            "list from Photos again.",
    },
    {
      target: ["#importGo"],
      title: "Import",
      body: "Writes any unwritten dates first. On first use, macOS asks whether <i>Film</i> " +
            "may control Photos — allow it.",
    },
  ],
  update: [
    {
      target: ["#impFrames"],
      title: "Select scans",
      body: "Click, <kbd>⇧</kbd>-click for a range, <kbd>⌘</kbd>-click to add or remove, " +
            "<kbd>⌘A</kbd> for all. <b>✓</b> marks scans already updated.",
    },
    {
      target: ["#impFixed"],
      title: "Adjusted Film",
      body: "The new copies go into this album as well as the albums the old ones were in.",
    },
    {
      target: ["#importGo"],
      title: "Update",
      body: "Replaces each scan with a new copy that has its camera, lens, ISO and date in " +
            "the file. Albums, favourites, keywords and rotations carry over; other edits " +
            "and named people don't. Photos asks before deleting the old copies.",
    },
  ],
};

let tourName = null;
let tourAt = -1;                // the step on show, or -1 while the tour is closed
let tourAfter = null;           // what to do when this tour closes

const tourShowing = () => tourAt >= 0;
const tourSteps = () => TOURS[tourName] || [];

/* The tour for a screen, the first time it is reached. Returns whether one opened;
   `after` runs when it closes, or straight away if there was none. */
function firstVisit(name, after = null) {
  if (recall("filmTours") === "off" || recall(`filmTour.${name}`)) return false;
  openTour(name, after);
  return true;
}

/* The first of a step's targets that is actually on screen — most only exist once
   something has been dropped. */
function tourTarget(step) {
  for (const selector of step.target || []) {
    const element = document.querySelector(selector);
    if (!element) continue;
    const rect = element.getBoundingClientRect();
    // Both, not either: an empty list is full width and no height at all.
    if (rect.width && rect.height) return rect;
  }
  return null;
}

function openTour(name, after = null) {
  if (!TOURS[name]) return;
  if (LB) closeLightbox();
  tourName = name;
  tourAt = 0;
  tourAfter = after;
  $("tour").hidden = false;
  showTourStep();
}

function closeTour() {
  if (tourAt < 0) return;
  remember(`filmTour.${tourName}`, "1");
  tourAt = -1;
  $("tour").hidden = true;
  $("tourDemo").innerHTML = "";
  const after = tourAfter;
  tourAfter = null;
  if (after) after();
}

function stepTour(delta) {
  const next = tourAt + delta;
  if (next < 0) return;
  if (next >= tourSteps().length) return closeTour();
  tourAt = next;
  showTourStep();
}

function showTourStep() {
  const steps = tourSteps();
  const step = steps[tourAt];
  $("tourDemo").innerHTML = step.demo ? TOUR_DEMOS[step.demo] : "";
  $("tourDemo").hidden = !step.demo;
  $("tourTitle").textContent = step.title;
  $("tourBody").innerHTML = step.body;
  $("tourDots").innerHTML = steps.map((_, n) => `<i class="${n === tourAt ? "on" : ""}"></i>`).join("");
  const last = tourAt === steps.length - 1;
  $("tourBack").disabled = tourAt === 0;
  $("tourSkip").hidden = last;
  $("tourOff").hidden = recall("filmTours") === "off";
  $("tourNext").textContent = last ? "Done" : "Next";
  placeTour();
}

/* Light the target and set the card beside it — below, above, right or left, whichever
   fits first — or in the middle of the window when there's nothing to point at. */
function placeTour() {
  if (tourAt < 0) return;
  const rect = tourTarget(tourSteps()[tourAt]);
  const card = $("tourCard");
  const pad = 6, gap = 14, edge = 12;
  $("tour").classList.toggle("aimed", !!rect);
  $("tourShade").style.clipPath = "none";

  const width = card.offsetWidth, height = card.offsetHeight;
  const W = window.innerWidth, H = window.innerHeight;
  const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), Math.max(lo, hi));
  let x = (W - width) / 2, y = (H - height) / 2;

  if (rect) {
    const spot = {
      left: Math.max(rect.left - pad, 2), top: Math.max(rect.top - pad, 2),
      right: Math.min(rect.right + pad, W - 2), bottom: Math.min(rect.bottom + pad, H - 2),
    };
    Object.assign($("tourSpot").style, {
      left: `${spot.left}px`, top: `${spot.top}px`,
      width: `${spot.right - spot.left}px`, height: `${spot.bottom - spot.top}px`,
    });
    // An outer ring and an inner one, filled even-odd: everything but the spot.
    const [l, t, r, b] = [spot.left, spot.top, spot.right, spot.bottom].map((v) => `${Math.round(v)}px`);
    $("tourShade").style.clipPath = `polygon(evenodd, 0 0, 100% 0, 100% 100%, 0 100%, 0 0, ` +
      `${l} ${t}, ${r} ${t}, ${r} ${b}, ${l} ${b}, ${l} ${t})`;
    const across = clamp(rect.left + rect.width / 2 - width / 2, edge, W - width - edge);
    const down = clamp(rect.top + rect.height / 2 - height / 2, edge, H - height - edge);
    const fits = [
      [across, spot.bottom + gap, spot.bottom + gap + height <= H - edge],
      [across, spot.top - gap - height, spot.top - gap - height >= edge],
      [spot.right + gap, down, spot.right + gap + width <= W - edge],
      [spot.left - gap - width, down, spot.left - gap - width >= edge],
    ].find(([, , ok]) => ok);
    if (fits) [x, y] = fits;
    // A target as big as the window: the card sits inside it, bottom right.
    else [x, y] = [W - width - edge * 3, H - height - edge * 6];
  }
  card.style.left = `${Math.round(x)}px`;
  card.style.top = `${Math.round(y)}px`;
}

/* While the tour is up it has the keyboard: a stray key shouldn't pin a frame behind
   the card you are reading. */
function tourKeys(event) {
  const keys = { Escape: closeTour, ArrowRight: () => stepTour(1), Enter: () => stepTour(1),
                 ArrowLeft: () => stepTour(-1) };
  if (keys[event.key]) { event.preventDefault(); keys[event.key](); }
  else if (event.key === " ") event.preventDefault();
}

function wireTour() {
  $("tourNext").addEventListener("click", () => stepTour(1));
  $("tourBack").addEventListener("click", () => stepTour(-1));
  $("tourSkip").addEventListener("click", closeTour);
  $("tourOff").addEventListener("click", () => {
    remember("filmTours", "off");
    closeTour();
    toast("Tours are off. ? shows one when you want it.");
  });
  window.addEventListener("resize", placeTour);
}
