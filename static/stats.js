const $ = (s, el = document) => el.querySelector(s);
const root = $("#stats");

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = new Intl.NumberFormat("nb-NO", { maximumFractionDigits: 1 });
const monthLong = new Intl.DateTimeFormat("nb-NO", { month: "long", year: "numeric" });
const monthShort = new Intl.DateTimeFormat("nb-NO", { month: "short" });
const dateFmt = new Intl.DateTimeFormat("nb-NO", { dateStyle: "medium" });

const monthDate = (k) => new Date(+k.slice(0, 4), +k.slice(5) - 1, 1);
const plural = (n, one, many) => `${nf.format(n)} ${n === 1 ? one : many}`;

let short = {};

// Link into the archive with filters applied.
const archive = (params) => "/?" + new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null));

/* ---------- Building blocks ---------- */

const APPROX = "Omtrentlig: telles ut fra navn som OCR-en fant i teksten. Navn i bildet uten tekst, feillest tekst eller kallenavn som ikke er lagt inn, kommer ikke med.";

function card(title, body, { sub = "", wide = false, cls = "", approx = false } = {}) {
  return `<section class="card ${wide ? "wide" : ""} ${cls}">
    <h2>${title}${approx ? ` <span class="approx" data-tip="${APPROX}">omtrentlig</span>` : ""}</h2>${sub ? `<p class="sub">${sub}</p>` : ""}${body}</section>`;
}

// Horizontal ranked bars. Single series: the title names it, so no legend.
function bars(rows, { unit = ["meme", "memes"], extra, href, cls = "" } = {}) {
  const max = Math.max(...rows.map((r) => r.count), 1);
  return `<ol class="bars ${cls}" style="--rows:${Math.ceil(rows.length / 2)}">${rows.map((r, i) => `
    <li><a href="${href(r)}" data-tip="${esc(r.name)}: ${esc(plural(r.count, ...unit))}${extra ? " · " + esc(extra(r)) : ""}">
      <span class="rank">${i + 1}</span>
      <span class="name">${esc(short[r.name] ?? r.name)}</span>
      <span class="track"><i style="width:${(r.count / max) * 100}%"></i></span>
      <span class="val">${nf.format(r.count)}${extra ? `<small>${esc(extra(r))}</small>` : ""}</span>
    </a></li>`).join("")}</ol>`;
}

// Sequential one-hue ramp: share of max -> accent mixed into the surface.
function heat(v, max) {
  if (!v) return "";
  const t = Math.pow(v / max, 0.6);
  const pct = Math.round(22 + t * 78);
  return `style="--p:${pct}%" class="h${pct > 60 ? " hi" : ""}"`;
}

/* ---------- Sections ---------- */

function kpis(d) {
  const t = d.totals;
  const bm = monthDate(t.best_month.month);
  const tiles = [
    [nf.format(t.memes), "memes", "/"],
    [nf.format(t.reactions), "reaksjoner", archive({ sort: "reactions" })],
    [monthLong.format(bm), `travleste måned · ${plural(t.best_month.count, "meme", "memes")}`, archive({ month: t.best_month.month })],
    t.top_emoji ? [`${esc(t.top_emoji[0])}`, `mest brukte reaksjon · ${nf.format(t.top_emoji[1])} ganger`] : null,
  ].filter(Boolean);
  return `<div class="kpis">${tiles.map(([v, l, href]) =>
    href ? `<a class="kpi" href="${href}"><b>${v}</b><span>${l}</span></a>` : `<div class="kpi"><b>${v}</b><span>${l}</span></div>`).join("")}</div>`;
}

function podium(d) {
  const medals = ["🥇", "🥈", "🥉"];
  return `<div class="podium">${d.top.map((m, i) => `
    <a class="pod" href="/?m=${m.id}">
      <div class="pod-img"><img src="${m.thumb}" alt="" loading="lazy"><span class="medal">${medals[i]}</span></div>
      <div class="pod-info">
        <b>${esc(short[m.sender] ?? m.sender)}</b>
        <span>${dateFmt.format(new Date(m.timestamp))}</span>
        <span class="pod-rx">${m.emojis.map(([e, n]) => `${esc(e)}${n > 1 ? " " + n : ""}`).join("  ")} <em>${plural(m.count, "reaksjon", "reaksjoner")}</em></span>
      </div>
    </a>`).join("")}</div>`;
}

function activity(d) {
  const max = Math.max(...d.months.map((m) => m.count), 1);
  const step = niceStep(max);
  const ticks = [];
  for (let v = step; v <= max; v += step) ticks.push(v);
  const top = ticks.at(-1) >= max ? ticks.at(-1) : ticks.at(-1) + step || max;
  return `<div class="chart">
    <div class="grid-lines">${ticks.map((v) => `<span style="bottom:${(v / top) * 100}%"><em>${v}</em></span>`).join("")}</div>
    <div class="cols">${d.months.map((m) => {
      const dt = monthDate(m.month);
      return `<a class="c" href="${archive({ month: m.month })}" data-tip="${esc(monthLong.format(dt))}: ${esc(plural(m.count, "meme", "memes"))}">
        <i style="height:${(m.count / top) * 100}%"></i></a>`;
    }).join("")}</div>
    <div class="x">${d.months.map((m, i) => {
      const dt = monthDate(m.month);
      return `<span>${dt.getMonth() === 0 || i === 0 ? dt.getFullYear() : ""}</span>`;
    }).join("")}</div>
  </div>`;
}

function niceStep(max) {
  const raw = max / 4;
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  return [1, 2, 5, 10].map((f) => f * mag).find((s) => s >= raw) || mag * 10;
}

function dominance(d) {
  const people = d.people.map((p) => p.name).filter((p) => d.made.find((m) => m.name === p)?.count);
  const months = d.months.map((m) => m.month);
  let max = 1;
  for (const k of months) for (const v of Object.values(d.month_sender[k])) max = Math.max(max, v);
  const winners = `<div class="winners">${d.year_winners.map((w) => `
    <a class="winner" href="${archive({ sender: w.name, year: w.year })}"><span class="yr">${w.year}</span><b>👑 ${esc(short[w.name] ?? w.name)}</b>
    <span>${w.count} av ${w.total} memes</span></a>`).join("")}</div>`;
  const head = months.map((k, i) => {
    const dt = monthDate(k);
    return `<span class="mh">${dt.getMonth() === 0 || i === 0 ? dt.getFullYear() : ""}</span>`;
  }).join("");
  const body = people.map((p) => `<span class="rh">${esc(short[p])}</span>${months.map((k) => {
    const v = d.month_sender[k][p] || 0;
    const leader = v && v === Math.max(...Object.values(d.month_sender[k]));
    const tipText = `${esc(short[p])} · ${esc(monthLong.format(monthDate(k)))}: ${esc(plural(v, "meme", "memes"))}`;
    return v
      ? `<a href="${archive({ sender: p, month: k })}" ${heat(v, max)} data-tip="${tipText}">${leader ? "<b></b>" : ""}</a>`
      : `<span data-tip="${tipText}"></span>`;
  }).join("")}`).join("");
  return winners + `<div class="scroll"><div class="heatmap months" style="--cols:${months.length}">
      <span></span>${head}${body}</div></div>
    <p class="note"><b class="dot"></b> = flest memes den måneden</p>`;
}

function matrix(d) {
  const makers = d.people.map((p) => p.name).filter((p) => d.about[p] && Object.keys(d.about[p]).length);
  const subjects = d.mentioned.map((m) => m.name);
  if (!makers.length || !subjects.length) return `<p class="empty">Fant ingen navn i memene ennå.</p>`;
  let max = 1;
  for (const m of makers) for (const v of Object.values(d.about[m])) max = Math.max(max, v);
  const head = subjects.map((s) => `<span class="ch">${esc(short[s])}</span>`).join("");
  const body = makers.map((m) => {
    const row = d.about[m];
    const best = Math.max(...Object.values(row));
    return `<span class="rh">${esc(short[m])}</span>${subjects.map((s) => {
      const v = row[s] || 0;
      const self = m === s;
      const h = heat(v, max).replace('class="', `class="${self ? "diag " : ""}`);
      const tipText = `${esc(short[m])} → ${esc(self ? "seg selv" : short[s])}: ${esc(plural(v, "meme", "memes"))}`;
      return v
        ? `<a href="${archive({ sender: m, about: s })}" ${h} data-tip="${tipText}"><em class="${v === best ? "best" : ""}">${v}</em></a>`
        : `<span ${self ? 'class="diag"' : ""} data-tip="${tipText}"></span>`;
    }).join("")}`;
  }).join("");
  return `<div class="scroll"><div class="heatmap matrix" style="--cols:${subjects.length}">
    <span class="corner">laget av ↓ &nbsp; om →</span>${head}${body}</div></div>
    <p class="note"><span class="legend-diag"></span>memes om seg selv</p>`;
}

/* ---------- Render ---------- */

async function render() {
  const d = await (await fetch("/api/stats")).json();
  if (d.empty) {
    root.innerHTML = `<p class="empty">Ingen memes ennå. Last opp en eksport fra forsiden.</p>`;
    return;
  }
  short = Object.fromEntries(d.people.map((p) => [p.name, p.short]));

  root.innerHTML = [
    kpis(d),
    `<div class="row">`,
    card("Flest memes laget", bars(d.made, { href: (r) => archive({ sender: r.name }) })),
    card("Flest reaksjoner fått", bars(d.received, {
      unit: ["reaksjon", "reaksjoner"],
      extra: (r) => `${nf.format(r.avg)} per meme`,
      href: (r) => archive({ sender: r.name, sort: "reactions" }),
    })),
    `</div>`,
    card("Mest populære memes", podium(d), { wide: true }),
    card("Aktivitet over tid", activity(d), { wide: true, sub: "Memes per måned" }),
    card("Hvem dominerte når", dominance(d), { wide: true, sub: "Årets memer, og memes per person per måned" }),
    card("Hvem lages det memes om", bars(d.mentioned, { href: (r) => archive({ about: r.name }), cls: "two-col" }),
      { wide: true, approx: true, sub: "Memes der navnet står i teksten. Trykk for å se dem." }),
    card("Hvem lager memes om hvem", matrix(d), { wide: true, approx: true, sub: "Antall memes hver person har laget der en annen er nevnt. Uthevet tall er favorittofferet." }),
  ].join("");
}

/* ---------- Tooltip ---------- */

const tip = $("#tip");
function showTip(e) {
  const el = e.target.closest("[data-tip]");
  if (!el) return (tip.hidden = true);
  tip.textContent = el.dataset.tip;
  tip.hidden = false;
  const r = tip.getBoundingClientRect();
  let x = e.clientX + 14, y = e.clientY + 14;
  if (x + r.width > innerWidth - 8) x = e.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = e.clientY - r.height - 14;
  tip.style.left = `${Math.max(8, x)}px`;
  tip.style.top = `${Math.max(8, y)}px`;
}
document.addEventListener("pointermove", showTip);
document.addEventListener("pointerdown", showTip);
document.addEventListener("scroll", () => (tip.hidden = true), { passive: true });

render();
