// Add to Wardrobe: studio page logic. Served by the backend, so URLs are relative.

const CATEGORIES = [
  { id: "upper", label: "Top" },
  { id: "lower", label: "Bottom" },
  { id: "overall", label: "Full" },
];
const labelOf = (id) => CATEGORIES.find((c) => c.id === id).label;
const TYPICAL_SECONDS = 80; // only used until a real try-on has been timed
const NOTHING_WORN = { upper: null, lower: null, overall: null };

const state = {
  avatar: null,
  garments: [],
  looks: [],
  filter: "all",
  search: "",
  // The outfit slots. "overall" fills both, so it is never worn with the others.
  worn: { ...NOTHING_WORN },
  lookUrl: null, // null while showing the plain photo
  lastPicked: null,
  variation: 0,
  busy: false,
  worker: { status: "loading" },
};

const $ = (id) => document.getElementById(id);
const wornList = () => Object.values(state.worn).filter(Boolean);

/** Build an element. Text is always set as text, never parsed as HTML. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key === "data") Object.assign(node.dataset, value);
    else if (key === "role" || key.startsWith("aria-")) node.setAttribute(key, value);
    else node[key] = value;
  }
  node.append(...children.filter((c) => c != null));
  return node;
}

// ---------------------------------------------------------------------------
// API and toasts
// ---------------------------------------------------------------------------
async function api(path, { method = "GET", json, form } = {}) {
  let reply;
  try {
    reply = await fetch(path, {
      method,
      headers: json ? { "Content-Type": "application/json" } : undefined,
      body: json ? JSON.stringify(json) : form,
    });
  } catch {
    throw new Error("The studio isn't responding. Check that start_studio.bat is still running.");
  }
  const data = await reply.json().catch(() => ({}));
  if (reply.ok) return data;
  const detail = Array.isArray(data.detail)
    ? `Please check the form: ${data.detail[0].loc.at(-1)} – ${data.detail[0].msg}`
    : data.detail;
  throw new Error(detail || `Something went wrong (error ${reply.status}).`);
}

/** `action` is an optional { label, run } button. */
function toast(message, kind = "info", action = null) {
  const box = el("div", { class: `toast toast-${kind}` }, el("span", { textContent: message }));
  const dismiss = () => {
    box.classList.add("leaving");
    setTimeout(() => box.remove(), 200);
  };
  if (action) {
    box.append(el("button", { class: "toast-action", textContent: action.label, onclick: () => { dismiss(); action.run(); } }));
  }
  box.append(el("button", { class: "toast-close", textContent: "×", onclick: dismiss, "aria-label": "Dismiss" }));
  if (kind === "error") box.setAttribute("role", "alert");
  $("toasts").append(box);
  while ($("toasts").children.length > 3) $("toasts").firstChild.remove();
  setTimeout(dismiss, kind === "error" || action ? 9000 : 4000);
}

const attempt = (action) => async (...args) => {
  try {
    return await action(...args);
  } catch (error) {
    toast(error.message, "error");
  }
};

/** Deleting takes two taps on the same button instead of a pop-up. */
function confirmButton(button, action) {
  const original = button.textContent;
  let armed = false;
  button.addEventListener("click", () => {
    if (armed) return action();
    armed = true;
    button.classList.add("armed");
    button.textContent = "Sure?";
    setTimeout(() => {
      armed = false;
      button.classList.remove("armed");
      button.textContent = original;
    }, 2500);
  });
  return button;
}

// ---------------------------------------------------------------------------
// GPU worker status
// ---------------------------------------------------------------------------
async function pollWorker() {
  let worker;
  try {
    worker = (await api("/status")).worker;
  } catch {
    worker = { status: "offline", stage: "Studio not responding" };
  }
  const before = state.worker.status;
  state.worker = worker;
  const gpu = (worker.gpu_name || "").replace(/NVIDIA GeForce |Laptop GPU/g, "").trim();
  const text = {
    ready: worker.device === "cuda" ? `${gpu} ready` : "Ready (slow: no GPU found)",
    loading: `${worker.stage}…`,
    error: "The AI failed to start",
    offline: "The AI is off",
  }[worker.status];
  $("workerStatus").dataset.state = worker.active_jobs && worker.status === "ready" ? "working" : worker.status;
  $("workerStatus").title = worker.error || "";
  $("workerStatusText").textContent = worker.active_jobs && worker.status === "ready" ? `${gpu || "GPU"} working…` : text;
  if (worker.status === "error" && before !== "error") toast(`The AI couldn't start. ${worker.error || ""}`, "error");
  setTimeout(pollWorker, worker.status === "ready" && !state.busy ? 10000 : 2000);
}

// ---------------------------------------------------------------------------
// Avatar and stage
// ---------------------------------------------------------------------------
async function loadAvatar() {
  const data = await api("/avatar");
  state.avatar = data.exists ? data : null;
  $("emptyAvatarPrompt").classList.toggle("hidden", data.exists);
  $("lookFrame").classList.toggle("hidden", !data.exists);
  $("changePhotoBtn").textContent = data.exists ? "Change my photo" : "Add my photo";
  $("avatarMetaBadge").textContent = data.exists
    ? `${data.name} · ${data.height_cm} cm · ${data.fit_preference}` : "No photo yet";
  if (data.exists) $("beforeImage").src = data.front_image_url;
}

function showPlainPhoto() {
  Object.assign(state, { worn: { ...NOTHING_WORN }, lookUrl: null, variation: 0, lastPicked: null });
  showFit([]);
  renderStage();
}

function renderStage() {
  const look = state.lookUrl;
  if (state.avatar) $("mainStageImage").src = look || state.avatar.front_image_url;
  $("mainStageImage").alt = look ? `You wearing ${wornList().map((g) => g.title).join(" and ") || "a saved look"}` : "Your photo";
  $("lookTools").classList.toggle("hidden", !look);
  $("saveLookBtn").disabled = !look || state.busy;
  $("resetBtn").disabled = !look || state.busy;
  $("retryBtn").disabled = !wornList().length || state.busy;
  if (look) $("downloadBtn").href = look;
  setCompare(0);
  renderDock();
  renderWardrobe();
  remember();
}

/** 0 shows the finished look; 100 shows the original photo. */
function setCompare(percent) {
  $("compareSlider").value = percent;
  $("mainStageImage").style.clipPath = percent > 0 ? `inset(0 0 0 ${percent}%)` : "";
  $("beforeImage").style.clipPath = `inset(0 ${100 - percent}% 0 0)`;
  $("compareLine").style.left = `${percent}%`;
  $("compareLine").style.opacity = percent > 0 && percent < 100 ? 1 : 0;
  $("beforeTag").classList.toggle("shown", percent >= 50);
  $("afterBtn").setAttribute("aria-pressed", String(percent < 50));
  $("beforeBtn").setAttribute("aria-pressed", String(percent >= 50));
}

// ---------------------------------------------------------------------------
// Active outfit dock
// ---------------------------------------------------------------------------
function renderDock() {
  const slots = state.worn.overall ? ["overall"] : ["upper", "lower"];
  $("dockSlots").replaceChildren(...slots.map(dockSlot));
}

function dockSlot(id) {
  const garment = state.worn[id];
  const kind = id === "overall" ? "Full outfit" : labelOf(id);
  if (!garment) {
    return el("button", {
      class: "slot slot-empty", disabled: state.busy, onclick: () => showInWardrobe(id),
      "aria-label": `Choose a ${kind.toLowerCase()}`,
    }, el("span", { class: "slot-plus", textContent: "+", "aria-hidden": "true" }),
    el("span", { class: "slot-text" }, el("small", { textContent: kind }), el("span", { textContent: "Choose one" })));
  }
  return el("div", { class: "slot" },
    el("img", { src: garment.image_url, alt: "" }),
    el("span", { class: "slot-text" }, el("small", { textContent: kind }), el("span", { class: "slot-name", textContent: garment.title, title: garment.title })),
    el("button", { class: "slot-swap", textContent: "Swap", disabled: state.busy, onclick: () => showInWardrobe(id), "aria-label": `Swap ${garment.title}` }),
    el("button", { class: "icon-btn", textContent: "×", disabled: state.busy, onclick: () => takeOff(id), title: "Take off", "aria-label": `Take off ${garment.title}` }));
}

function showInWardrobe(category) {
  state.search = $("searchBox").value = "";
  setFilter(category);
  $("wardrobeGrid").scrollTop = 0;
  $("wardrobeGrid").scrollIntoView({ block: "nearest", behavior: "smooth" });
  $("wardrobeGrid").querySelector(".card-main")?.focus({ preventScroll: true });
}

// ---------------------------------------------------------------------------
// Try-on
// ---------------------------------------------------------------------------
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function wear(garment) {
  if (state.busy) return toast("One look at a time. This one is nearly ready.");
  if (!state.avatar) return $("avatarModal").showModal();
  if (!garment.can_try_on) return toast("This garment's photo is missing, so it can't be tried on. Add it again.", "error");
  if (garment.photo === "tiny") return toast("This was saved as a tiny thumbnail, so there's no fabric detail to copy. Add it again with a large photo.", "error");
  if (state.worn[garment.category]?.id === garment.id) return toast("You're already wearing this. Use × below to take it off.");
  const worn = garment.category === "overall"
    ? { ...NOTHING_WORN, overall: garment }
    : { ...state.worn, overall: null, [garment.category]: garment };
  return dress(worn, garment, 0);
}

function takeOff(slot) {
  const worn = { ...state.worn, [slot]: null };
  const left = worn.upper || worn.lower;
  if (!left) return showPlainPhoto();
  return dress(worn, left, 0, true);
}

const anotherTake = () => {
  const worn = wornList();
  return dress(state.worn, worn.find((g) => g.id === state.lastPicked) || worn.at(-1), state.variation + 1);
};

/** Shows `worn`, with `newest` put on last. State only changes on success. */
async function dress(worn, newest, variation, undressing = false) {
  if (state.worker.status !== "ready" && !undressing) {
    return toast(state.worker.status === "loading"
      ? "The AI is still warming up. Try again when the light at the top turns green."
      : "The AI isn't running. Close the studio and run start_studio.bat again.", "error");
  }
  const order = Object.values(worn).filter((g) => g && g.id !== newest.id).concat(newest);
  state.busy = true;
  renderStage();
  const started = Date.now();
  // Cached looks come back at once, so don't flash the progress card for them.
  const reveal = setTimeout(() => $("loadingCard").classList.remove("hidden"), 350);
  showProgress({ stage: "", progress: 0, layers: 1 }, started, undressing);
  $("avatarStage").classList.add("working");
  try {
    let job = await api("/tryon", {
      method: "POST",
      json: { garment_ids: order.map((g) => g.id), variation, current_image_url: state.lookUrl || "" },
    });
    while (job.status === "queued" || job.status === "running") {
      showProgress(job, started, undressing);
      await sleep(400);
      job = await api(`/tryon/${job.id}`);
    }
    if (job.status === "error") throw new Error(job.error);
    if (job.seconds) localStorage.setItem("secondsPerLook", job.seconds / job.layers);
    await loadImage(job.image_url);
    Object.assign(state, { worn, variation, lookUrl: job.image_url, lastPicked: newest.id });
    showFit(job.fit);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    clearTimeout(reveal);
    state.busy = false;
    $("loadingCard").classList.add("hidden");
    $("avatarStage").classList.remove("working");
    renderStage();
  }
}

/** Wait for the picture, so the old look never blinks out before the new one is ready. */
function loadImage(url) {
  const image = new Image();
  image.src = url;
  return image.decode().catch(() => {});
}

function showProgress(job, started, undressing) {
  const quick = !job.uses_gpu;
  const percent = Math.round(job.progress * 100);
  $("loadingCard").classList.toggle("quick", quick);
  $("progressBar").firstElementChild.style.width = quick ? "" : `${Math.max(percent, 3)}%`;
  $("progressBar").setAttribute("aria-valuenow", percent);
  $("loadingPercent").textContent = quick ? "" : `${percent}%`;
  if (quick) {
    $("loadingTitle").textContent = undressing ? "Taking it off" : "Getting ready";
    $("loadingText").textContent = undressing ? "Just a few seconds. The GPU isn't needed for this." : "";
    return;
  }
  $("loadingTitle").textContent = job.layers > 1 ? `Piece ${job.layer} of ${job.layers}: ${job.garment}` : job.garment;
  const elapsed = (Date.now() - started) / 1000;
  const typical = (Number(localStorage.getItem("secondsPerLook")) || TYPICAL_SECONDS) * job.layers;
  const left = job.progress > 0.3 ? elapsed / job.progress - elapsed : typical - elapsed;
  const eta = job.progress > 0.9 || left < 5 ? "almost there" : `about ${Math.round(left / 5) * 5}s left`;
  $("loadingText").textContent = `${job.stage} · ${eta}`;
}

function showFit(fits = []) {
  const notes = fits.filter((f) => f.hem || f.shape).map((f) => {
    const parts = [f.shape && `${f.shape} shape`, f.hem && `hem ${f.hem}`].filter(Boolean);
    return `${f.title}: ${parts.join(", ")}`;
  });
  $("fitNote").textContent = notes.length ? `${notes.join(" · ")} (estimated from the product photo, not a size guide)` : "";
  $("fitNote").classList.toggle("hidden", !notes.length);
}

// --- The outfit survives a refresh.
function remember() {
  if (!state.avatar || state.busy || !ready) return;
  const ids = Object.fromEntries(Object.entries(state.worn).map(([slot, g]) => [slot, g?.id ?? null]));
  localStorage.setItem("outfit", JSON.stringify({
    avatar: state.avatar.id, ids, lookUrl: state.lookUrl, lastPicked: state.lastPicked, variation: state.variation,
  }));
}

async function restoreOutfit() {
  const saved = JSON.parse(localStorage.getItem("outfit") || "null");
  if (!saved?.lookUrl || saved.avatar !== state.avatar?.id) return;
  const worn = { ...NOTHING_WORN };
  for (const [slot, id] of Object.entries(saved.ids)) {
    if (id == null) continue;
    worn[slot] = state.garments.find((g) => g.id === id && g.category === slot);
    if (!worn[slot]) return; // removed or re-typed since
  }
  const reply = await fetch(saved.lookUrl, { method: "HEAD" }).catch(() => null);
  if (reply?.ok) Object.assign(state, { worn, lookUrl: saved.lookUrl, lastPicked: saved.lastPicked, variation: saved.variation || 0 });
}

// ---------------------------------------------------------------------------
// Wardrobe
// ---------------------------------------------------------------------------
async function loadWardrobe() {
  state.garments = await api("/wardrobe");
  renderWardrobe();
}

function setFilter(filter) {
  state.filter = filter;
  for (const tab of $("categoryTabs").children) tab.setAttribute("aria-pressed", String(tab.dataset.filter === filter));
  renderWardrobe();
}

function renderWardrobe() {
  const query = state.search.trim().toLowerCase();
  const items = state.garments.filter((g) =>
    (state.filter === "all" || g.category === state.filter) && `${g.title} ${g.brand}`.toLowerCase().includes(query));
  if (!items.length) {
    const why = !state.garments.length
      ? "Your wardrobe is empty. Add a photo, or save clothes from a store with the browser extension."
      : query ? "Nothing matches that search." : "Nothing here yet. Use the type buttons on a garment to move it.";
    $("wardrobeGrid").replaceChildren(el("p", { class: "grid-empty", textContent: why }));
    return;
  }
  const wornIds = new Set(wornList().map((g) => g.id));
  const scroll = $("wardrobeGrid").scrollTop;
  $("wardrobeGrid").replaceChildren(...items.map((item) => garmentCard(item, wornIds.has(item.id))));
  $("wardrobeGrid").scrollTop = scroll;
}

function garmentCard(item, worn) {
  const problem = { missing: "Photo missing", tiny: "Photo too small", soft: "Low-res photo" }[item.photo];
  const pick = el("button", { class: "card-main", disabled: state.busy, onclick: () => wear(item), "aria-label": `Try on ${item.title}` },
    el("span", { class: "card-photo" },
      el("img", { src: item.image_url, alt: "", loading: "lazy" }),
      worn ? el("span", { class: "tag tag-worn", textContent: "Wearing" }) : null,
      problem ? el("span", { class: "tag tag-warn", textContent: problem }) : null),
    el("span", { class: "g-title", textContent: item.title, title: item.title }));
  const link = /^https?:/.test(item.source_url)
    ? el("a", { href: item.source_url, target: "_blank", rel: "noopener noreferrer", textContent: "Store" }) : null;
  const switcher = el("div", { class: "type-switch", role: "group", "aria-label": `Type of ${item.title}` },
    ...CATEGORIES.map((c) => el("button", {
      textContent: c.label, disabled: state.busy, "aria-pressed": String(c.id === item.category),
      onclick: () => setCategory(item, c.id),
    })));
  const remove = confirmButton(
    el("button", { class: "icon-btn card-delete", textContent: "×", disabled: state.busy, title: "Remove", "aria-label": `Remove ${item.title}` }),
    () => removeGarment(item));
  return el("article", { class: `card${worn ? " worn" : ""}` },
    pick, el("div", { class: "g-meta" }, el("span", { textContent: item.price }), link), switcher, remove);
}

const setCategory = attempt(async (item, category) => {
  if (item.category === category) return;
  await api(`/wardrobe/${item.id}/category`, { method: "PATCH", json: { category } });
  const wornAs = Object.keys(state.worn).find((slot) => state.worn[slot]?.id === item.id);
  await loadWardrobe();
  const updated = state.garments.find((g) => g.id === item.id);
  toast(`Saved as ${labelOf(category).toLowerCase()}.`, "success", { label: "Try it on", run: () => wear(updated) });
  if (wornAs) await takeOff(wornAs); // it was painted on as the wrong type
});

const removeGarment = attempt(async (item) => {
  const wornAs = Object.keys(state.worn).find((slot) => state.worn[slot]?.id === item.id);
  if (wornAs) await takeOff(wornAs);
  await api(`/wardrobe/${item.id}`, { method: "DELETE" });
  await Promise.all([loadWardrobe(), loadLookbook()]);
  toast("Removed from your wardrobe.", "success");
});

// ---------------------------------------------------------------------------
// Lookbook
// ---------------------------------------------------------------------------
async function loadLookbook() {
  state.looks = await api("/outfits");
  $("lookCount").textContent = state.looks.length || "";
  $("lookbookGrid").replaceChildren(...(state.looks.length
    ? state.looks.map(lookCard)
    : [el("p", { class: "grid-empty", textContent: "Looks you save will appear here, ready to wear again." })]));
}

function lookCard(look) {
  const open = el("button", { class: "card-main", onclick: () => openLook(look), "aria-label": `Show ${look.name}` },
    el("span", { class: "card-photo look-photo" }, el("img", { src: look.image_url, alt: "", loading: "lazy" })),
    el("span", { class: "g-title", textContent: look.name, title: look.name }));
  const rename = el("button", {
    textContent: "Rename",
    onclick: () => askName("Rename this look", look.name, async (name) => {
      await api(`/outfits/${look.id}`, { method: "PATCH", json: { name } });
      await loadLookbook();
    }),
  });
  const remove = confirmButton(el("button", { textContent: "Delete" }), attempt(async () => {
    await api(`/outfits/${look.id}`, { method: "DELETE" });
    await loadLookbook();
    toast("Look deleted.", "success");
  }));
  return el("article", { class: "card" }, open, el("div", { class: "card-actions" }, rename, remove));
}

function openLook(look) {
  if (state.busy) return toast("One look at a time. This one is nearly ready.");
  if (!state.avatar) return $("avatarModal").showModal();
  const worn = { ...NOTHING_WORN };
  for (const garment of look.garments) worn[garment.category] = garment;
  if (worn.overall) Object.assign(worn, { upper: null, lower: null });
  Object.assign(state, { worn, lookUrl: look.image_url, variation: 0, lastPicked: null });
  showFit([]);
  renderStage();
}

let onName = null;
function askName(title, value, action) {
  $("nameModalTitle").textContent = title;
  $("nameForm").elements.name.value = value;
  onName = action;
  $("nameModal").showModal();
  $("nameForm").elements.name.select();
}

function saveLook() {
  const url = state.lookUrl;
  const ids = { top_id: (state.worn.overall || state.worn.upper)?.id ?? null, bottom_id: state.worn.lower?.id ?? null };
  askName("Save this look", wornList().map((g) => g.title).join(" + ").slice(0, 80) || "My look", async (name) => {
    await api("/outfits/save", { method: "POST", json: { name, ...ids, result_image_url: url } });
    await loadLookbook();
    toast("Saved to your looks.", "success");
  });
}

// ---------------------------------------------------------------------------
// Dialogs and forms
// ---------------------------------------------------------------------------
function handleForm(formId, busyLabel, submit) {
  const form = $(formId);
  const dialog = form.closest("dialog");
  const button = form.querySelector("[type=submit]");
  const preview = form.querySelector(".file-preview");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const label = button.textContent;
    button.disabled = true;
    button.textContent = busyLabel;
    form.querySelector(".form-error")?.remove();
    try {
      await submit(form);
      dialog.close();
      form.reset();
      preview?.classList.add("hidden");
    } catch (error) {
      // Stay open with everything still filled in.
      form.querySelector(".dialog-actions").before(el("p", { class: "form-error", role: "alert", textContent: error.message }));
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  });
  form.querySelector("input[type=file]")?.addEventListener("change", (event) => {
    const file = event.target.files[0];
    form.querySelector(".form-error")?.remove();
    if (preview.src) URL.revokeObjectURL(preview.src);
    if (file) preview.src = URL.createObjectURL(file);
    preview.classList.toggle("hidden", !file);
  });
}

handleForm("avatarForm", "Removing background…", async (form) => {
  const result = await api("/avatar/create", { method: "POST", form: new FormData(form) });
  await loadAvatar();
  showPlainPhoto();
  if (result.background_removed) toast("Looking good! Pick something to try on.", "success");
  else toast("Photo saved. Its background will be removed on your first try-on, because the AI wasn't ready yet.");
});

handleForm("uploadForm", "Adding…", async (form) => {
  const result = await api("/wardrobe/upload", { method: "POST", form: new FormData(form) });
  await loadWardrobe();
  const label = labelOf(result.category).toLowerCase();
  if (result.sure) toast(`Added as ${label}.`, "success");
  else toast(`Added as ${label}, but I'm not certain. Tap the right type on its card if that's wrong.`);
});

handleForm("nameForm", "Saving…", (form) => onName(form.elements.name.value.trim() || "My look"));

for (const dialog of document.querySelectorAll("dialog")) {
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog || event.target.closest("[data-close]")) dialog.close();
  });
}

// ---------------------------------------------------------------------------
// Studio background (remembered between visits)
// ---------------------------------------------------------------------------
const room = (wall, wallLow, floor, floorLow) =>
  `radial-gradient(circle at 50% 28%, rgba(255,255,255,.8) 0%, transparent 58%), linear-gradient(180deg, ${wall} 0%, ${wallLow} 74%, ${floor} 74%, ${floorLow} 100%)`;
const PRESETS = {
  "room-pink": room("#fff3f8", "#ffdfee", "#ffcfe5", "#ffe6f2"),
  "room-cream": room("#fffbef", "#fdf0d2", "#f9e2b3", "#fdf3d9"),
  "room-sky": room("#eef7ff", "#d2e9fb", "#dfe8f2", "#f5f9fd"),
  "room-dark": "radial-gradient(circle at 50% 35%, #7d3465 0%, #35122c 85%)",
};

function setBackground(choice) {
  const isColour = /^#[0-9a-f]{6}$/i.test(choice);
  $("avatarStage").style.background = isColour
    ? `radial-gradient(circle at 50% 30%, rgba(255,255,255,.45) 0%, transparent 65%), ${choice}`
    : PRESETS[choice] || PRESETS["room-pink"];
  if (isColour) $("customBgPicker").value = choice;
  for (const chip of document.querySelectorAll(".bg-chip")) chip.setAttribute("aria-pressed", String(chip.dataset.preset === choice));
  localStorage.setItem("stageBackground", choice);
}

// ---------------------------------------------------------------------------
// Start
// ---------------------------------------------------------------------------
$("changePhotoBtn").onclick = $("emptyUploadBtn").onclick = () => {
  if (state.busy) return toast("Wait for this look to finish first.");
  $("avatarModal").showModal();
};
$("addGarmentBtn").onclick = () => $("uploadModal").showModal();
$("resetBtn").onclick = showPlainPhoto;
$("saveLookBtn").onclick = saveLook;
$("retryBtn").onclick = anotherTake;
$("compareSlider").oninput = (event) => setCompare(Number(event.target.value));
$("afterBtn").onclick = () => setCompare(0);
$("beforeBtn").onclick = () => setCompare(100);
$("customBgPicker").oninput = (event) => setBackground(event.target.value);
$("bgPicker").onclick = (event) => event.target.dataset.preset && setBackground(event.target.dataset.preset);
$("categoryTabs").onclick = (event) => event.target.dataset.filter && setFilter(event.target.dataset.filter);
$("searchBox").oninput = (event) => { state.search = event.target.value; renderWardrobe(); };

// Press and hold the picture to peek at the original.
let heldFrom = null;
$("lookFrame").onpointerdown = (event) => {
  if (!state.lookUrl || event.button) return;
  heldFrom = Number($("compareSlider").value);
  setCompare(100);
};
for (const type of ["pointerup", "pointercancel"]) {
  window.addEventListener(type, () => {
    if (heldFrom !== null) setCompare(heldFrom);
    heldFrom = null;
  });
}

// Garments clipped in another tab show up when you come back.
window.addEventListener("focus", () => state.busy || loadWardrobe().catch(() => {}));

for (const chip of document.querySelectorAll(".bg-chip")) chip.style.background = PRESETS[chip.dataset.preset];
setBackground(localStorage.getItem("stageBackground") || "room-pink");
let ready = false;
pollWorker();
Promise.all([loadAvatar, loadWardrobe, loadLookbook].map((load) => attempt(load)())).then(async () => {
  await attempt(restoreOutfit)();
  ready = true;
  renderStage();
});
