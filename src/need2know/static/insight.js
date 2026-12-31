"use strict";
// The metrics and traceability pages. Shares $, api, el, count, chosen, WORDS and NAMES with app.js and pages.js.
const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const secs = (ms) => (ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`);
function svg(tag, attrs, parent, text = "") {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  e.textContent = text;
  parent.append(e);
  return e;
}

// ---- metrics ----
async function showMetrics() {
  if (document.hidden || (current !== "demo" && current !== "metrics") || !insider()) return;
  if (current === "metrics") return loadMetrics().catch(() => {});  // the next tick tries again
  const m = await api("/ui/metrics").catch(() => null);
  if (m) $("demometrics").textContent = `CPU ${m.cpu_percent}% · memory ${m.memory_used_gb} of ${m.memory_total_gb} GB · `
    + (m.gpu ? `GPU ${m.gpu.percent}%, ${m.gpu.temperature_c} °C` : "GPU not visible") + ` · average answer ${secs(m.last_hour.average_ms)}`;
}

const cards = {};
// A card with a title, a plot and the same numbers as a table. Built once, so an open table stays open.
function chartCard(id, title, series = []) {
  if (cards[id]) return cards[id];
  const card = el("div", "", $("charts"), "card chart");
  el("h2", title, card);
  if (series.length > 1) {
    const legend = el("p", "", card, "legend");
    for (const s of series) { el("i", "", legend, s.cls); legend.append(s.name); }
  }
  const plot = el("div", "", card, "plot"), d = el("details", "", card);
  el("summary", "Show as table", d);
  const table = el("table", "", el("div", "", d, "scroll"));
  return cards[id] = { plot, title, fill(head, rows) {
    table.replaceChildren();
    const tr = el("tr", "", el("thead", "", table)), body = el("tbody", "", table);
    for (const h of head) el("th", h, tr);
    for (const r of rows) { const line = el("tr", "", body); for (const c of r) el("td", String(c), line); }
  } };
}
const W0 = 34, H0 = 150, TOP = 12;  // room for the y labels, plot height, top edge
function frame(card, max, unit) {
  const width = Math.max(card.plot.clientWidth, 240);
  card.plot.replaceChildren();
  const s = svg("svg", { width: "100%", height: H0 + 36, viewBox: `0 0 ${width} ${H0 + 36}`, tabindex: 0, role: "img",
    "aria-label": `${card.title}. Use the arrow keys to read values, or the table below.` }, card.plot);
  for (const part of [0, 0.5, 1]) {
    const y = TOP + H0 * (1 - part);
    svg("line", { x1: W0, x2: width, y1: y, y2: y, class: part ? "grid" : "base" }, s);
    svg("text", { x: W0 - 6, y: y + 4, "text-anchor": "end" }, s, `${max * part}${unit}`);
  }
  return { s, width };
}
// Pointer and arrow keys pick the nearest point; `rows` gives its [class, value, name] lines.
function hover(card, s, xs, title, rows, bars) {
  const line = bars ? null : svg("line", { y1: TOP, y2: TOP + H0, class: "cross", visibility: "hidden" }, s);
  const tip = el("div", "", card.plot, "tip");
  let at = xs.length - 1;
  tip.hidden = true;
  const showAt = (i) => {
    at = Math.max(0, Math.min(xs.length - 1, i));
    if (line) { line.setAttribute("x1", xs[at]); line.setAttribute("x2", xs[at]); line.setAttribute("visibility", "visible"); }
    bars?.forEach((b, n) => b.classList.toggle("lift", n === at));
    tip.hidden = false;
    tip.replaceChildren();
    el("div", title(at), tip, "quiet");
    for (const [cls, value, name] of rows(at)) { const r = el("div", "", tip); if (cls) el("i", "", r, cls); el("strong", value, r); r.append(` ${name}`); }
    tip.style.left = `${Math.max(0, Math.min(xs[at] + 10, card.plot.clientWidth - tip.offsetWidth))}px`;
  };
  const hide = () => { tip.hidden = true; line?.setAttribute("visibility", "hidden"); bars?.forEach((b) => b.classList.remove("lift")); };
  s.addEventListener("pointermove", (e) => {
    const x = e.clientX - s.getBoundingClientRect().left;
    showAt(xs.reduce((best, v, i) => (Math.abs(v - x) < Math.abs(xs[best] - x) ? i : best), 0));
  });
  s.addEventListener("pointerleave", hide);
  s.addEventListener("focus", () => { if (s.matches(":focus-visible")) showAt(at); });
  s.addEventListener("blur", hide);
  s.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (step) { e.preventDefault(); showAt(at + step); }
  });
}
const inUse = (card) => card.plot.matches(":hover") || card.plot.contains(document.activeElement);
function lines(id, title, points, series) {
  const card = chartCard(id, title, series), now = Date.now() / 1000;
  const every = Math.ceil(points.length / 12);  // about 12 rows are enough to read
  card.fill(["Time", ...series.map((s) => s.name)], points.filter((_, i) => (points.length - 1 - i) % every === 0)
    .map((p) => [clock(p.at), ...series.map((s) => (s.get(p) === null ? "–" : `${s.get(p)}%`))]));
  if (inUse(card)) return;  // never redraw under someone's pointer
  const { s, width } = frame(card, 100, "%");
  if (!points.length) return void svg("text", { x: W0 + 8, y: TOP + H0 / 2 }, s, "Collecting the first numbers…");
  const from = Math.min(points[0].at, now - 300), x = (t) => W0 + ((t - from) / (now - from)) * (width - W0 - 8);
  svg("text", { x: W0, y: TOP + H0 + 18 }, s, clock(from));
  svg("text", { x: width, y: TOP + H0 + 18, "text-anchor": "end" }, s, "now");
  for (const one of series) {
    let d = "", pen = "M";
    for (const p of points) {
      const v = one.get(p);
      if (v === null) { pen = "M"; continue; }  // a gap in the data stays a gap
      d += `${pen}${x(p.at).toFixed(1)},${(TOP + H0 * (1 - v / 100)).toFixed(1)}`; pen = "L";
    }
    svg("path", { d, class: `line ${one.cls}` }, s);
  }
  hover(card, s, points.map((p) => x(p.at)), (i) => new Date(points[i].at * 1000).toLocaleTimeString(),
    (i) => series.map((one) => [one.cls, one.get(points[i]) === null ? "–" : `${one.get(points[i])}%`, one.name]));
}
function columns(id, title, rows) {
  const card = chartCard(id, title), slot = Math.floor(Date.now() / 300000) * 300;
  const all = Array.from({ length: 13 }, (_, i) => slot - (12 - i) * 300)
    .map((at) => rows.find((r) => r.at === at) || { at, requests: 0, failed: 0, average_ms: 0, slowest_ms: 0 });
  card.fill(["From", "Questions", "Failed", "Average", "Slowest"], all.filter((r) => r.requests)
    .map((r) => [clock(r.at), r.requests, r.failed, secs(r.average_ms), secs(r.slowest_ms)]));
  if (inUse(card)) return;
  const top = Math.max(...all.map((r) => r.requests)), max = [4, 10, 20, 50, 100, 200, 500, 1000].find((n) => n >= top) || Math.ceil(top / 1000) * 1000;
  const { s, width } = frame(card, max, ""), band = (width - W0) / all.length, w = Math.min(24, band - 2);
  const bars = all.map((r, i) => {
    const x = W0 + band * i + (band - w) / 2, h = (r.requests / max) * H0, c = Math.min(4, h), y = TOP + H0 - h;
    if (i % 3 === 0) svg("text", { x: x + w / 2, y: TOP + H0 + 18, "text-anchor": "middle" }, s, clock(r.at));
    return svg("path", { class: "bar", d: `M${x},${TOP + H0}V${y + c}Q${x},${y} ${x + c},${y}H${x + w - c}Q${x + w},${y} ${x + w},${y + c}V${TOP + H0}Z` }, s);
  });
  hover(card, s, all.map((_, i) => W0 + band * (i + 0.5)), (i) => `${clock(all[i].at)} to ${clock(all[i].at + 300)}`,
    (i) => [["", all[i].requests, "questions"], ["", all[i].failed, "failed"], ["", secs(all[i].average_ms), "average"]], bars);
}
const STEP = { identity: "Check identity", permissions: "Check access", understand: "Understand question", read: "Read web pages", plan: "Plan web searches", explain: "Explain earlier answer", search: "Search documents", route: "Choose model",
  model: "Answer from documents", web: "Search the web", public: "Answer from web pages", audit: "Record in audit log" };
function stepBars(rows) {
  const card = chartCard("steps", "Where the time goes, average per step"), most = Math.max(1, ...rows.map((r) => r.average_ms));
  const sorted = Object.keys(STEP).map((k) => rows.find((r) => r.step === k)).filter(Boolean);
  card.fill(["Step", "Average", "Times run"], sorted.map((r) => [STEP[r.step], secs(r.average_ms), r.runs]));
  card.plot.replaceChildren();
  if (!sorted.length) el("p", "No questions in the last hour.", card.plot, "quiet");
  for (const r of sorted) {
    const row = el("div", "", card.plot, "hbar");
    row.title = `${STEP[r.step]}: ${secs(r.average_ms)} on average, run ${count(r.runs, "time")}`;
    el("span", STEP[r.step], row);
    const track = el("div", "", row), bar = el("i", "", track);
    bar.style.width = `${(r.average_ms / most) * 80}%`;
    el("span", secs(r.average_ms), track);
  }
}
async function loadMetrics() {
  const [m, past] = await Promise.all([api("/ui/metrics"), api("/ui/metrics/history")]);
  const g = m.gpu, last = m.last_hour, tiles = $("tiles");
  tiles.replaceChildren();
  const tile = (name, value) => { const t = el("div", "", tiles, "tile"); el("span", name, t, "quiet"); el("strong", value, t); };
  tile("Questions", last.requests);
  tile("Failed", last.failed);
  tile("Average answer", secs(last.average_ms));
  tile("Slowest answer", secs(Math.max(0, ...past.requests.map((r) => r.slowest_ms))));
  tile("Memory", `${m.memory_used_gb} / ${m.memory_total_gb} GB`);
  tile("GPU memory", g ? `${(g.memory_used_mb / 1024).toFixed(1)} / ${(g.memory_total_mb / 1024).toFixed(1)} GB` : "Not visible");
  tile("GPU temperature", g ? `${g.temperature_c} °C` : "Not visible");
  const share = (used, total) => (total ? Math.round((100 * used) / total) : null);
  lines("load", "Processor load", past.machine, [
    { name: "CPU", cls: "s1", get: (p) => p.cpu_percent }, { name: "GPU", cls: "s2", get: (p) => (p.gpu ? p.gpu.percent : null) }]);
  lines("memory", "Memory in use", past.machine, [
    { name: "Main memory", cls: "s1", get: (p) => share(p.memory_used_gb, p.memory_total_gb) },
    { name: "GPU memory", cls: "s2", get: (p) => (p.gpu ? share(p.gpu.memory_used_mb, p.gpu.memory_total_mb) : null) }]);
  columns("requests", "Questions per 5 minutes", past.requests);
  stepBars(past.steps);
}

// ---- traceability ----
let traces = [];
async function loadTraces() {
  const admin = me.roles.includes("admin");
  if (admin && chosen("log") === "audit") return loadAudit();
  if (admin && chosen("log") === "flame") return loadFlames();
  traces = await api("/ui/traces");
  drawTraces();
  const wanted = location.hash.split("/")[1];
  const one = wanted ? traces.find((t) => t.data.request_id === wanted) : traces[0];
  if (one) showTrace(one);
  else {
    $("tracedetail").replaceChildren();
    el("p", wanted ? "That question is not among the last 100." : "No questions yet. Ask one in Chat or Live demo.", $("tracedetail"), "quiet");
  }
}
function drawTraces() {
  const words = $("tracefilter").value.trim().toLowerCase();
  const found = traces.filter((t) => [t.data.question, t.data.person, t.data.agent, t.data.request_id].join(" ").toLowerCase().includes(words));
  $("tracecount").textContent = `Everyone's last ${count(found.length, "question")}${words ? " matching" : ""}`;
  $("traces").replaceChildren(...found.map((t) => {
    const b = el("button", "", null, "card request");
    b.type = "button"; b.trace = t;
    el("strong", t.data.question, b);
    el("span", `${new Date(t.at).toLocaleString()} · ${t.data.person} · ${secs(t.data.ms)}${t.data.failed ? " · failed" : ""}${t.data.outcome === "stopped" ? " · stopped" : ""}`, b, "quiet");
    b.addEventListener("click", () => {
      showTrace(t);
      history.replaceState(null, "", `#trace/${t.data.request_id || ""}`);
      if (innerWidth <= 1000) $("tracedetail").scrollIntoView();
    });
    return b;
  }));
}
function showTrace(t) {
  for (const b of $("traces").children) b.setAttribute("aria-current", b.trace === t);
  const box = $("tracedetail"), d = t.data, step = (name) => d.steps.find((s) => s.step === name) || {};
  box.replaceChildren();
  el("h2", d.question, box);
  const facts = el("dl", "", box), fact = (name, value) => { el("dt", name, facts); return el("dd", value, facts); };
  const rights = step("permissions"), chunks = step("search").chunks || [], route = step("route");
  fact("Asked by", `${d.person}, through ${d.agent}`);
  fact("When", new Date(t.at).toLocaleString());
  fact("Could read then", rights.names ? rights.names.join(", ") + (rights.containers > rights.names.length ? ` and ${rights.containers - rights.names.length} more` : "") || "nothing" : count(rights.containers ?? 0, "data source"));
  if (step("understand").question && step("understand").question !== d.question) fact("Understood as", step("understand").question);
  fact("Texts that fit", chunks.map((c) => `${c.id} (${c.label})`).join(", ") || "none");
  fact("Model", route.model ? `${route.model}, ${route.where}, because the strictest label is ${route.label}` : "not used");
  for (const w of d.steps.filter((s) => s.step === "public" && s.model)) fact("Web part", `${w.model}, ${w.where}: it saw only web pages and the question`);
  for (const w of d.steps.filter((s) => s.step === "web")) {
    const dd = fact("Sent to web search", w.query || "nothing");
    for (const url of w.pages || []) { const a = el("a", url, el("div", "", dd)); if (/^https?:/.test(url)) a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer"; }
  }
  const halted = d.outcome === "stopped";
  if (halted) fact("Result", "Stopped by the person before an answer was made");
  fact("Request ID", d.request_id || (halted ? "none" : "none: it failed before an answer"));

  el("h3", `Timeline, ${secs(d.ms)} in total`, box);
  const line = el("div", "", box, "timeline");
  let next = 0;  // older traces have no start time: one step after another is close enough
  for (const s of d.steps) {
    const start = s.start ?? next, row = el("div", "", line, "hbar");
    next = start + s.ms;
    el("span", STEP[s.step], row);
    const track = el("div", "", row), bar = el("i", "", track, s.state === "failed" ? "failed" : "");
    bar.style.marginLeft = `${Math.min(98, (start / Math.max(d.ms, 1)) * 80)}%`;
    bar.style.width = `${(s.ms / Math.max(d.ms, 1)) * 80}%`;
    el("span", s.state === "failed" ? "failed" : secs(s.ms), track);
  }

  el("h3", "What this answer took", box);
  const took = el("div", "", box);
  showRuns(t, took).catch((err) => { took.textContent = err.message; });

  el("h3", "Audit record", box);
  if (!t.audit.length) el("p", halted ? "Stopped by the person, so there is no answer to record." : "No record found for this question.", box, halted ? "quiet" : "error");
  for (const a of t.audit) {
    const card = el("div", "", box, "card");
    el("strong", `No. ${a.n}, ${a.refused === "stopped" ? "stopped by the person" : a.model_version === "web-search" ? "before the web search" : "with the answer"}`, card);
    el("p", a.intact ? "✓ Matches its fingerprint" : "✗ Changed after it was written", card, a.intact ? "good" : "error");
    el("p", `Texts recorded: ${a.chunk_ids.join(", ") || "none"}`, card, "quiet");
    el("p", `Fingerprint ${a.hash.slice(0, 16)}…, follows ${a.prev_hash ? a.prev_hash.slice(0, 16) + "…" : "nothing (first entry)"}`, card, "quiet");
  }
}
async function loadAudit() {
  const log = await api("/ui/admin/audit");
  $("intact").textContent = log.intact ? `✓ All ${log.total} entries checked: nothing changed or removed.` : `✗ The log was changed or cut. ${log.total} entries are left.`;
  $("intact").className = log.intact ? "good" : "error";
  $("auditrows").replaceChildren(...log.rows.map((r) => {
    const tr = el("tr"), what = r.refused ? `Refused: ${r.refused}` : r.model_version === "web-search" ? "Web search started"
      : r.model_version.startsWith("admin:") ? `Admin: ${r.model_version.slice(6)}` : r.model_version === "none" ? "Answered without a model" : `Answered or searched with ${r.model_version}`;
    for (const c of [r.n, new Date(r.created_at).toLocaleString(), r.person || "unknown", r.agent || "–", what, r.chunks]) el("td", String(c), tr);
    return tr;
  }));
}
// ---- flame graph ----
const KIND = [["s1", "Local model (GPU)", /^_chat .*models\.py/], ["s2", "Ranking and embedding (CPU)", /embed\.py/], ["s3", "Database", /store\.py/], ["rest", "Everything else"]];
const MEANS = { demo_ask: "one question from start to end", answer: "one question from start to end", run: "the answer path", understand: "the model rewrites the question so that it is clear",
  reply: "each part of the question is answered", ask_docs: "the model answers from the documents", _chat: "waiting for the local model", relevant: "picks the texts that fit best",
  scores: "compares each text with the question", query: "turns the question into numbers for the search",
  search: "searches the documents", connect: "opens or borrows a database connection", record: "writes the audit log", save_trace: "saves the trace", containers: "asks OpenFGA what the person may read" };
let flames = [];
async function loadFlames() {
  flames = await api("/ui/admin/profiles");
  $("flamekey").replaceChildren();
  for (const [cls, name] of KIND) { el("i", "", $("flamekey"), cls); $("flamekey").append(name); }
  [0, 1].forEach((n) => {
    const pick = $(`flame${n}`), before = pick.value;
    pick.replaceChildren(...flames.map((f) => Object.assign(el("option", `${f.name} (${new Date(f.at).toLocaleString()})`), { value: f.name })));
    pick.value = flames.some((f) => f.name === before) ? before : (flames[Math.max(0, flames.length - 2 + n)]?.name ?? "");
  });
  drawFlames();
}
// The recorded stacks as a tree, in milliseconds per question. A block has the kind of the nearest known call above it.
// `rows` are [stack, amount] pairs, `each` is the milliseconds that one of the amount stands for.
function flameTree(rows, each) {
  let after = 0;  // the check beside the answer: work for the machine, but nobody waits for it
  const root = { name: "", ms: 0, kids: new Map() }, kinds = KIND.map(() => 0);
  for (const [row, amount] of rows) {
    const ms = amount * each, all = row.split(";"), frames = all.filter((x, i) => x.includes("(need2know/") || i === all.length - 1);
    if (row.startsWith("note_attempt (")) { after += ms; continue; }
    let at = root, kind = 3;
    root.ms += ms;
    for (const name of frames) {
      const found = KIND.findIndex((k) => k[2]?.test(name));
      if (found >= 0) kind = found;
      if (!at.kids.has(name)) at.kids.set(name, { name, ms: 0, kids: new Map(), kind });
      at = at.kids.get(name);
      at.ms += ms;
    }
    kinds[kind] += ms;
  }
  return { root, kinds, after };
}
function drawFlame(box, f, tree, scale, top = tree.root) {
  box.replaceChildren();
  const zoom = (to) => { drawFlame(box, f, tree, scale, to); box.querySelector("button")?.focus(); };
  const head = el("div", "", box, "flamehead"), area = el("div", "", box, "flame"), now = el("p", "Point at a block to read it.", box, "flamenow quiet");
  el("h3", `${f.name}: ${secs(tree.root.ms)}`, head);
  if (top !== tree.root) el("button", "Show all", head).addEventListener("click", () => zoom(tree.root));
  let deepest = 0;
  const wide = top === tree.root ? scale : top.ms;
  const put = (node, left, depth) => {
    if (node.ms / wide < 0.002) return;
    deepest = Math.max(deepest, depth);
    const short = node.name.match(/(\w+) \(/)?.[1] ?? node.name;
    const means = node.name.includes("(need2know/") ? MEANS[short] : "";  // libraries have functions with the same names
    const text = `${short}: ${means ? `${means}. ` : ""}${node.ms.toFixed(node.ms < 10 ? 1 : 0)} ms, ${Math.round((100 * node.ms) / tree.root.ms)}% of the time. ${node.name}`;
    const b = el("button", means ? `${short}: ${means}` : short, area, KIND[node.kind][0]);
    b.type = "button";
    b.setAttribute("aria-label", text);
    Object.assign(b.style, { left: `${(100 * left) / wide}%`, width: `${(100 * node.ms) / wide}%`, top: `${depth * 1.65}rem` });
    for (const e of ["pointerenter", "focus"]) b.addEventListener(e, () => { now.textContent = text; });
    b.addEventListener("click", () => zoom(node));
    children(node, left, depth + 1);
  };
  const children = (node, left, depth) => { for (const kid of [...node.kids.values()].sort((a, b) => b.ms - a.ms)) { put(kid, left, depth); left += kid.ms; } };
  if (top === tree.root) children(top, 0, 0); else put(top, 0, 0);
  area.style.height = `${(deepest + 1) * 1.65}rem`;
}
// A table with one column per run and the change between two. Returns what adds a row; a value nobody measured is a dash.
function versus(table, title, names, runs) {
  const line = (cells, tag = "td") => { const tr = el("tr", "", table); for (const c of cells) el(tag, c, tr); };
  line([title, ...names, ...(runs.length === 2 ? ["Change"] : [])], "th");
  return (name, get, unit, digits = 0) => {
    const v = runs.map(get), change = v[0] && Number.isFinite(v[1]) ? Math.round((100 * (v[1] - v[0])) / v[0]) : null;
    line([name, ...v.map((x) => (Number.isFinite(x) ? `${x.toFixed(digits)} ${unit}` : "–")), ...(runs.length === 2 ? [change === null ? "–" : `${change > 0 ? "+" : ""}${change}%`] : [])]);
  };
}
// One answer and, next to it, an older run of the same question.
async function showRuns(t, box) {
  const runs = await api(`/ui/traces/${t.n}/runs`), one = runs[0], older = runs.slice(1);
  const name = (r) => `${new Date(r.at).toLocaleString()}, ${r.version ? `code ${r.version}` : "older code"}`;
  const label = el("label", "Compare with another run of this question ", box), pick = el("select", "", label);
  pick.append(...[["", older.length ? "No comparison" : "Not asked before"], ...older.map((r) => [r.n, `${name(r)}, ${secs(r.ms)}`])].map(([value, text]) => Object.assign(el("option", text), { value })));
  pick.disabled = !older.length;
  const key = el("p", "", box, "legend flamekey"), graphs = el("div", "", box), table = el("table", "", el("div", "", box, "scroll"), "versus");
  for (const [cls, kind] of KIND) { el("i", "", key, cls); key.append(kind); }
  const draw = () => {
    const other = older.find((r) => String(r.n) === pick.value), both = other ? [other, one] : [one];
    const trees = both.map((r) => flameTree(Object.entries(r.flame || {}), 1)), scale = Math.max(...trees.map((x) => x.root.ms), 1);
    graphs.replaceChildren();
    both.forEach((r, n) => {
      const place = el("div", "", graphs), title = both.length === 1 ? "This answer" : n ? "This answer" : name(r);
      if (r.flame && trees[n].root.ms) drawFlame(place, { name: title }, trees[n], scale);
      else el("p", `${title}: no flame graph, it was answered before they were recorded. The table still compares its steps.`, place, "quiet");
    });
    table.replaceChildren();
    const row = versus(table, "What it took", both.length === 2 ? [name(other), "This answer"] : ["This answer"], both);
    const sum = (list, get) => list?.reduce((all, x) => all + get(x), 0);
    row("Whole answer", (r) => r.ms, "ms");
    for (const s of Object.keys(STEP).filter((s) => both.some((r) => r.steps.some((x) => x.step === s)))) row(STEP[s], (r) => sum(r.steps.filter((x) => x.step === s), (x) => x.ms), "ms");
    row("Model calls", (r) => r.calls?.length, "");
    row("Tokens the model read", (r) => sum(r.calls, (x) => x.read), "");
    row("Tokens the model wrote", (r) => sum(r.calls, (x) => x.written), "");
    row("Processor time of the app, if nothing else ran", (r) => r.cpu_ms ?? undefined, "ms");
  };
  pick.addEventListener("change", draw);
  draw();
}
function drawFlames() {
  const shown = [0, 1].map((n) => flames.find((f) => f.name === $(`flame${n}`).value)).filter(Boolean);
  const both = shown.length === 2 && shown[0] !== shown[1] ? shown : shown.slice(0, 1), trees = both.map((f) => flameTree(
    f.folded.trim().split("\n").map((row) => [row.slice(0, row.lastIndexOf(" ")), Number(row.slice(row.lastIndexOf(" ")))]), 10 / Math.max(f.summary.total.questions, 1)));
  const scale = Math.max(...trees.map((t) => t.root.ms), 1);  // the same scale for both, so a shorter one is a faster one
  $("flames").replaceChildren();
  if (!both.length) el("p", "Nothing recorded yet. Run deploy/profile_check.py with --show NAME.", $("flames"), "quiet");
  both.forEach((f, n) => drawFlame(el("div", "", $("flames")), { name: `${f.name}, per question` }, trees[n], scale));
  $("flametable").replaceChildren();
  if (!both.length) return;
  const row = versus($("flametable"), "Per question", both.map((f) => f.name), both);
  row("Typical answer (half are faster)", (f) => f.summary.total.median_ms, "ms");
  KIND.forEach(([, name], i) => row(`Time in: ${name}`, (_, n) => trees[n].kinds[i], "ms"));
  row("After the answer: was a locked document asked for?", (_, n) => trees[n].after, "ms");
  const per = (f, x) => x / f.summary.total.questions;
  row("Calls to the local model", (f) => per(f, f.summary.model.read.calls), "", 1);
  row("Words read by the model (tokens)", (f) => per(f, f.summary.model.read.tokens), "");
  row("Words written by the model (tokens)", (f) => per(f, f.summary.model.write.tokens), "", 1);
  row("Processor time, app", (f) => per(f, f.summary.usage["n2k-eval-app-1"].cpu_s), "s", 2);
  row("Processor time, model server", (f) => per(f, f.summary.usage["n2k-eval-ollama-1"].cpu_s), "s", 2);
  row("Processor time, database", (f) => per(f, f.summary.usage["n2k-eval-db-1"].cpu_s), "s", 2);
  row("GPU memory in use", (f) => f.summary.gpu["memory.used"] ?? 0, "MB");
  row("GPU clock while recording", (f) => f.summary.gpu["clocks.sm"] ?? 0, "MHz");
  row("GPU power limit", (f) => f.summary.gpu["enforced.power.limit"] ?? 0, "W");
}
for (const n of [0, 1]) $(`flame${n}`).addEventListener("change", drawFlames);
$("tracefilter").addEventListener("input", drawTraces);
onChoice("log", () => {
  for (const l of ["requests", "flame", "audit"]) $("log-" + l).hidden = chosen("log") !== l;
  loadTraces().catch((err) => toast(err.message));
});
