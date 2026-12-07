const $ = (s) => document.querySelector(s);
const PAGE = 60;

const state = { q: "", sender: "", kind: "", year: "", sort: "new" };
let items = [];        // loaded items in order
let total = 0;
let loading = false;
let generation = 0;    // bumps on every filter change, discards stale responses
let cols = [];
let colHeights = [];

const grid = $("#grid");
const viewer = $("#viewer");

const ICON_PLAY = '<svg viewBox="0 0 24 24"><path d="M7 4v16l13-8z"/></svg>';

/* ---------- Filters ---------- */

function qs(params) {
  return new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null)).toString();
}

async function loadMeta() {
  const meta = await (await fetch("/api/meta")).json();
  fillSelect($("#sender"), meta.senders, "Alle personer");
  fillSelect($("#year"), meta.years, "Alle år");
}

function fillSelect(sel, values, label) {
  const cur = sel.value;
  sel.innerHTML = "";
  sel.add(new Option(label, ""));
  for (const v of values) sel.add(new Option(v, v));
  sel.value = values.map(String).includes(cur) ? cur : "";
}

let debounce;
$("#q").addEventListener("input", (e) => {
  clearTimeout(debounce);
  debounce = setTimeout(() => { state.q = e.target.value.trim(); reset(); }, 180);
});
for (const id of ["sender", "year", "sort"]) {
  $("#" + id).addEventListener("change", (e) => {
    state[id] = e.target.value;
    e.target.classList.toggle("set", id !== "sort" && e.target.value !== "");
    reset();
  });
}
$("#kind").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  for (const x of $("#kind").children) x.classList.toggle("on", x === b);
  state.kind = b.dataset.v;
  reset();
});

/* ---------- Grid (masonry) ---------- */

function colCount() {
  const w = grid.clientWidth || window.innerWidth;
  return Math.max(2, Math.min(6, Math.floor(w / 240)));
}

function buildColumns() {
  const n = colCount();
  grid.innerHTML = "";
  cols = [];
  colHeights = new Array(n).fill(0);
  for (let i = 0; i < n; i++) {
    const c = document.createElement("div");
    c.className = "col";
    grid.appendChild(c);
    cols.push(c);
  }
}

function place(item, index) {
  const tile = document.createElement("button");
  tile.className = "tile";
  const ratio = Math.min(Math.max(item.h / item.w, 0.4), 2.5);
  tile.style.aspectRatio = `${1 / ratio}`;
  const img = new Image();
  img.loading = "lazy";
  img.decoding = "async";
  img.alt = "";
  img.onload = () => img.classList.add("ok");
  img.src = item.thumb;
  tile.appendChild(img);
  if (item.kind !== "image") {
    const b = document.createElement("span");
    b.className = "badge";
    b.innerHTML = item.kind === "video" ? ICON_PLAY + "VIDEO" : "GIF";
    tile.appendChild(b);
  }
  tile.addEventListener("click", () => openViewer(index));
  let min = 0;
  for (let i = 1; i < colHeights.length; i++) if (colHeights[i] < colHeights[min] - 0.01) min = i;
  colHeights[min] += ratio;
  cols[min].appendChild(tile);
}

function reset() {
  generation++;
  items = [];
  total = 0;
  loading = false;
  buildColumns();
  loadMore();
}

async function loadMore() {
  if (loading || (items.length && items.length >= total)) return;
  loading = true;
  const gen = generation;
  const res = await fetch("/api/memes?" + qs({ ...state, offset: items.length, limit: PAGE }));
  const data = await res.json();
  if (gen !== generation) return;
  total = data.total;
  for (const it of data.items) {
    items.push(it);
    place(it, items.length - 1);
  }
  $("#count").textContent = total ? `${total} ${total === 1 ? "meme" : "memes"}` : "";
  $("#empty").hidden = total > 0;
  loading = false;
  // Keep filling while the sentinel is still visible.
  if (items.length < total && sentinelVisible()) loadMore();
}

function sentinelVisible() {
  return $("#sentinel").getBoundingClientRect().top < window.innerHeight + 1200;
}

new IntersectionObserver((e) => { if (e[0].isIntersecting) loadMore(); }, { rootMargin: "1200px" })
  .observe($("#sentinel"));

let lastCols = 0;
window.addEventListener("resize", () => {
  const n = colCount();
  if (n === lastCols) return;
  lastCols = n;
  buildColumns();
  items.forEach(place);
});

/* ---------- Viewer ---------- */

let current = -1;
let currentMeme = null;
const dateFmt = new Intl.DateTimeFormat("nb-NO", { dateStyle: "long", timeStyle: "short" });

async function openViewer(index, id) {
  current = index;
  const memeId = id ?? items[index]?.id;
  if (memeId == null) return;
  const m = await (await fetch(`/api/memes/${memeId}`)).json();
  currentMeme = m;

  const stage = $("#stage");
  stage.innerHTML = "";
  let el;
  if (m.kind === "video") {
    el = document.createElement("video");
    el.controls = true;
    el.autoplay = true;
    el.playsInline = true;
    el.poster = m.thumb;
  } else {
    el = document.createElement("img");
    el.alt = m.text || "";
  }
  el.src = m.url;
  stage.appendChild(el);

  $("#v-sender").textContent = m.sender;
  $("#v-date").textContent = dateFmt.format(new Date(m.timestamp));
  const groups = new Map();
  for (const r of m.reactions) {
    if (!groups.has(r.reaction)) groups.set(r.reaction, []);
    groups.get(r.reaction).push(r.actor);
  }
  const rx = $("#v-reactions");
  rx.innerHTML = "";
  for (const [emoji, who] of [...groups].sort((a, b) => b[1].length - a[1].length)) {
    const s = document.createElement("span");
    s.textContent = who.length > 1 ? `${emoji} ${who.length}` : emoji;
    s.title = who.join(", ");
    rx.appendChild(s);
  }
  $("#v-text").textContent = m.text || "";
  const dl = $("#v-download");
  dl.href = m.url;
  dl.download = m.filename;

  $("#v-prev").hidden = current <= 0;
  $("#v-next").hidden = current < 0 || current >= total - 1;

  history.replaceState(null, "", `?m=${m.id}`);
  if (!viewer.open) viewer.showModal();
}

async function step(d) {
  const n = current + d;
  if (current < 0 || n < 0 || n >= total) return;
  while (n >= items.length && items.length < total) {
    await loadMore();
    if (loading) await new Promise((r) => setTimeout(r, 100));
  }
  if (items[n]) openViewer(n);
}

function closeViewer() {
  viewer.close();
}
viewer.addEventListener("close", () => {
  $("#stage").innerHTML = "";
  history.replaceState(null, "", location.pathname);
});
$("#v-close").onclick = closeViewer;
$("#v-prev").onclick = () => step(-1);
$("#v-next").onclick = () => step(1);
viewer.addEventListener("click", (e) => { if (e.target === viewer || e.target.id === "stage") closeViewer(); });
document.addEventListener("keydown", (e) => {
  if (!viewer.open) return;
  if (e.key === "ArrowLeft") step(-1);
  if (e.key === "ArrowRight") step(1);
});

// Swipe on touch devices
let touchX = null;
$("#stage").addEventListener("touchstart", (e) => { touchX = e.touches[0].clientX; }, { passive: true });
$("#stage").addEventListener("touchend", (e) => {
  if (touchX == null) return;
  const dx = e.changedTouches[0].clientX - touchX;
  if (Math.abs(dx) > 60) step(dx < 0 ? 1 : -1);
  touchX = null;
});

/* ---------- Share / copy ---------- */

const memeLink = (m) => `${location.origin}/?m=${m.id}`;

async function fetchFile(m) {
  const blob = await (await fetch(m.url)).blob();
  return new File([blob], m.filename, { type: blob.type });
}

$("#v-share").onclick = async () => {
  const m = currentMeme;
  try {
    if (navigator.canShare) {
      const file = await fetchFile(m);
      if (navigator.canShare({ files: [file] })) return await navigator.share({ files: [file] });
    }
    if (navigator.share) return await navigator.share({ url: memeLink(m) });
  } catch (e) {
    if (e.name === "AbortError") return;
  }
  copyText(memeLink(m)) ? toast("Lenke kopiert", 2000) : toast("Kunne ikke dele", 2000);
};

$("#v-copy").onclick = async () => {
  const m = currentMeme;
  if (m.kind === "image" && navigator.clipboard?.write && window.ClipboardItem) {
    try {
      const png = new Promise(async (resolve, reject) => {
        const img = new Image();
        img.onload = () => {
          const c = document.createElement("canvas");
          c.width = img.naturalWidth;
          c.height = img.naturalHeight;
          c.getContext("2d").drawImage(img, 0, 0);
          c.toBlob(resolve, "image/png");
        };
        img.onerror = reject;
        img.src = m.url;
      });
      await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
      return toast("Bilde kopiert", 2000);
    } catch { /* fall back to link */ }
  }
  copyText(memeLink(m)) ? toast("Lenke kopiert", 2000) : toast("Kunne ikke kopiere", 2000);
};

function copyText(text) {
  if (navigator.clipboard?.writeText && window.isSecureContext) {
    navigator.clipboard.writeText(text);
    return true;
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  (viewer.open ? viewer : document.body).appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch {}
  ta.remove();
  return ok;
}

/* ---------- Toast ---------- */

const toastEl = $("#toast");
let toastTimer;
function toast(msg, ms = 0, progress = null) {
  clearTimeout(toastTimer);
  (viewer.open ? viewer : document.body).appendChild(toastEl);
  $("#toast-msg").textContent = msg;
  const bar = toastEl.querySelector(".bar");
  bar.hidden = progress == null;
  if (progress != null) bar.firstElementChild.style.width = `${Math.round(progress * 100)}%`;
  toastEl.hidden = false;
  if (ms) toastTimer = setTimeout(() => (toastEl.hidden = true), ms);
}

/* ---------- Upload ---------- */

const uploadDialog = $("#upload-dialog");
$("#upload-btn").onclick = () => uploadDialog.showModal();
$("#u-close").onclick = () => uploadDialog.close();
uploadDialog.addEventListener("click", (e) => { if (e.target === uploadDialog) uploadDialog.close(); });
$("#file-input").onchange = (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (file) startUpload(file);
};
const drop = $("#drop");
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (e) => {
  e.preventDefault();
  drop.classList.remove("over");
  const file = e.dataTransfer.files[0];
  if (file) startUpload(file);
});

function startUpload(file) {
  if (!/\.zip$/i.test(file.name)) return toast("Velg en .zip-fil", 3000);
  uploadDialog.close();
  upload(file);
}

function upload(file) {
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/upload");
  xhr.setRequestHeader("Content-Type", "application/zip");
  xhr.upload.onprogress = (e) => {
    if (e.lengthComputable) toast(`Laster opp … ${Math.round((e.loaded / e.total) * 100)} %`, 0, e.loaded / e.total);
  };
  xhr.onload = () => {
    if (xhr.status === 202) return pollStatus();
    let msg = "Opplasting feilet";
    try { msg = JSON.parse(xhr.responseText).detail || msg; } catch {}
    toast(msg, 5000);
  };
  xhr.onerror = () => toast("Opplasting feilet", 5000);
  toast("Laster opp …", 0, 0);
  xhr.send(file);
}

let polling = false;
async function pollStatus() {
  if (polling) return;
  polling = true;
  let lastProcessed = 0;
  while (true) {
    let s;
    try { s = await (await fetch("/api/status")).json(); } catch { s = { state: "processing" }; }
    if (s.state === "uploading") toast("Laster opp …");
    else if (s.state === "importing") toast("Leser eksporten …", 0, 0);
    else if (s.state === "processing") {
      toast(`Skanner tekst … ${s.processed ?? 0} av ${s.total ?? "?"}`, 0, s.total ? s.processed / s.total : 0);
      // Show newly processed memes now and then
      if ((s.processed ?? 0) - lastProcessed >= 25) { lastProcessed = s.processed; loadMeta(); reset(); }
    } else {
      if (s.state === "done") {
        const n = s.added ?? 0;
        toast(n ? `${n} ${n === 1 ? "ny meme" : "nye memes"} lagt til` : "Ingen nye memes", 5000);
        loadMeta();
        reset();
      } else if (s.state === "error") {
        toast(`Feil: ${s.message || "ukjent"}`, 8000);
      }
      break;
    }
    await new Promise((r) => setTimeout(r, 1500));
  }
  polling = false;
}

/* ---------- Init ---------- */

lastCols = colCount();
loadMeta();
reset();
fetch("/api/status").then((r) => r.json()).then((s) => {
  if (["uploading", "importing", "processing"].includes(s.state)) pollStatus();
});
const deep = new URLSearchParams(location.search).get("m");
if (deep) openViewer(-1, deep);
