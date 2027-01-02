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
const STEP = { identity: "Check identity", permissions: "Check access", understand: "Librarian: understand", read: "Read web pages", plan: "Plan web searches", explain: "Explain earlier answer", search: "Librarian: find texts", route: "Choose model",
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
  const halted = d.outcome === "stopped", none = /refused|not found/.test(d.outcome || "");
  el("p", `${d.person} asked this on ${new Date(t.at).toLocaleString()}. ${halted ? "They stopped it before an answer was made." : d.failed ? "It failed." : none ? "They were told that it is not available." : "They got an answer."} It took ${secs(d.ms)}.`, box, "quiet");

  // the same scenes as on the demo page, as a list: what happened, in words, and how long it took
  el("h3", "What happened, step by step", box);
  const looks = d.steps.filter((s) => s.step === "search"), chunks = [...new Map(looks.flatMap((s) => s.chunks || []).map((c) => [c.id, c])).values()];
  const scenes = makeBeats(d.steps, { question: d.question, answer: none ? "This is not available with your access." : halted ? "" : "An answer", person: d.person, docs: chunks.map((c) => ({ chunk_id: c.id, doc_id: c.id.split("#")[0] })) });
  const story = el("ol", "", box, "story"), longest = Math.max(1, ...scenes.map((b) => b.ms || 0));
  for (const b of scenes) {
    const row = el("li", "", story, b.failed ? "failed" : ""), head = el("div", "", row);
    el("strong", b.name, head);
    if (b.ms !== undefined) el("span", secs(b.ms), head, "quiet");
    el("p", b.say, row);
    if (b.ms > longest * .02) el("i", "", row).style.width = `${(b.ms / longest) * 100}%`;
  }

  const more = el("details", "", box, "card"), rights = step("permissions"), again = looks.filter((s) => s.again), routes = d.steps.filter((s) => s.step === "route" && s.model);
  const route = routes.findLast((s) => s.where === "local") || routes.at(-1) || {};
  el("summary", "Technical details", more);
  const facts = el("dl", "", more), fact = (name, value) => { el("dt", name, facts); return el("dd", value, facts); };
  fact("Asked through", d.agent);
  fact("Could read then", rights.names ? rights.names.join(", ") + (rights.containers > rights.names.length ? ` and ${rights.containers - rights.names.length} more` : "") || "nothing" : count(rights.containers ?? 0, "data source"));
  if (step("understand").question && step("understand").question !== d.question) fact("Understood as", step("understand").question);
  if (again.length) fact("Other words used", again.map((s) => s.again).join("; "));
  fact("Texts given to the model", chunks.map((c) => `${c.id} (${c.label})`).join(", ") || "none");
  fact("Model", route.model ? `${route.model}, ${route.where}, because the strictest label is ${route.label}` : "not used");
  for (const w of d.steps.filter((s) => s.step === "public" && s.model)) fact("Web part", `${w.model}, ${w.where}: it saw only web pages and the question`);
  for (const w of d.steps.filter((s) => s.step === "web")) {
    const dd = fact("Sent to web search", w.query || "nothing");
    for (const url of w.pages || []) { const a = el("a", url, el("div", "", dd)); if (/^https?:/.test(url)) a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer"; }
  }
  fact("Request ID", d.request_id || (halted ? "none" : "none: it failed before an answer"));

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
$("tracefilter").addEventListener("input", drawTraces);
onChoice("log", () => {
  for (const l of ["requests", "audit"]) $("log-" + l).hidden = chosen("log") !== l;
  loadTraces().catch((err) => toast(err.message));
});
