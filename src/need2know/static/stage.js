"use strict";
// The animated stage of the demo page. It turns the recorded steps of one request into beats and plays them.
// The gateway is the hub: every trip starts and ends there, because that is how the code works.
const PLACES = {  // icon, name, below the name, one sentence when clicked
  you: ["M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm-8 9a8 8 0 0 1 16 0", "Employee", "", "The person who asks. They only ever talk to the gateway."],
  gateway: ["M12 3 4 6v6c0 5 4 8 8 9 4-1 8-4 8-9V6l-8-3Z", "Gateway", "waiting for a question", "The gateway is need2know itself. Every question, document and answer passes through it, and code decides what may go where."],
  identity: ["M11 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0h10v4m-4-4v3", "Keycloak", "who is it?", "Keycloak handles sign-in, so the gateway knows for certain who is asking."],
  permissions: ["M6 11V8a6 6 0 0 1 12 0v3M5 11h14v9H5z", "OpenFGA", "what may they read?", "OpenFGA knows who may read which shelf. It is asked again for every question, so a changed right counts at once."],
  local: ["M7 7h10v10H7zM10 3v4m4-4v4m-4 10v4m4-4v4M3 10h4m-4 4h4m10-4h4m-4 4h4", "Local model", "stays inside", "This model runs on your own server. It is the only one that ever sees restricted text."],
  librarian: ["M4 5h6a2 2 0 0 1 2 2v13a2 2 0 0 0-2-2H4zM20 5h-6a2 2 0 0 0-2 2v13a2 2 0 0 1 2-2h6z", "Librarian", "", "The librarian works out what is meant, finds the texts, puts them in order and keeps the best. If they are not enough, it goes back once with other words. It can only go to shelves that are open for this person."],
  audit: ["M6 3h12v18H6zM9 8h6m-6 4h6m-6 4h4", "Audit log", "", "Every answer and every refusal is written down: who asked, what was used and which model answered."],
  external: ["M7 18a5 5 0 1 1 1-9.900A6 6 0 0 1 19 10a4 4 0 0 1-1 8Z", "External", "", "A model outside your company. The gateway never sends it restricted text."],
  web: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM3 12h18M12 3c3 3 3 15 0 18-3-3-3-15 0-18", "Web search", "", "Used only when internet search is switched on. It gets search words, never your documents."],
};
const fit = (low, value, high) => Math.round(Math.max(low, Math.min(value, high)));

// Where everything goes in a picture of W by H real pixels, so text keeps its size and no space is wasted.
function arrange(W, H) {
  const out = fit(92, W * .19, 160), wall = W - out - 14, left = 12, inside = wall - 12 - left, gap = fit(8, W * .016, 16);
  const top = 38, th = fit(46, H * .11, 74), sh = fit(170, H * .34, 250), sy = H - sh - 12;
  const gw = fit(150, inside * .34, 210), gh = fit(74, H * .16, 118), gx = left + inside / 2, gy = Math.round((top + th + sy) / 2) - 6;
  const tw = (inside - 2 * gap) / 3, yw = fit(76, inside * .19, 116), yh = fit(60, H * .12, 84);
  const aw = fit(114, inside * .23, 132), ah = 38, below = sy - (gy + gh / 2), ay = gy + gh / 2 + (below - ah) / 2, lw = gw * .84 - 16;
  const ox = wall + 14 + out / 2 - 4, ow = out - 16, oh = fit(64, H * .13, 88), away = fit(86, H * .21, 160);
  const box = { you: [left, gy - yh / 2, yw, yh], gateway: [gx - gw / 2, gy - gh / 2, gw, gh], audit: [left + inside - aw, ay, aw, ah], librarian: [gx - lw / 2, ay, lw, ah],
    external: [ox - ow / 2, gy - away - oh / 2, ow, oh], web: [ox - ow / 2, gy + away - oh / 2, ow, oh] };
  ["identity", "permissions", "local"].forEach((id, i) => { box[id] = [left + i * (tw + gap), top, tw, th]; });
  const up = gy - gh / 2, down = gy + gh / 2, right = gx + gw / 2, under = top + th, bend = (under + up) / 2;
  const roads = {  // each from the gateway to one place
    you: `M${gx - gw / 2} ${gy}H${left + yw}`,
    identity: `M${gx - gw * .28} ${up}V${bend + 10}Q${gx - gw * .28} ${bend} ${gx - gw * .28 - 10} ${bend}H${left + tw / 2 + 10}Q${left + tw / 2} ${bend} ${left + tw / 2} ${bend - 10}V${under}`,
    permissions: `M${gx} ${up}V${under}`,
    local: `M${gx + gw * .28} ${up}V${bend + 10}Q${gx + gw * .28} ${bend} ${gx + gw * .28 + 10} ${bend}H${left + inside - tw / 2 - 10}Q${left + inside - tw / 2} ${bend} ${left + inside - tw / 2} ${bend - 10}V${under}`,
    search: `M${gx} ${down}V${sy}`,
    librarian: `M${gx} ${down}V${ay}`,
    shelf: `M${gx} ${ay + ah}V${sy}`,
    audit: `M${gx + gw * .42} ${down}V${ay + ah / 2 - 10}Q${gx + gw * .42} ${ay + ah / 2} ${gx + gw * .42 + 10} ${ay + ah / 2}H${left + inside - aw}`,
    external: `M${right} ${gy}H${ox - 14}Q${ox} ${gy} ${ox} ${gy - 14}V${gy - away + oh / 2}`,
    web: `M${right} ${gy}H${ox - 14}Q${ox} ${gy} ${ox} ${gy + 14}V${gy + away - oh / 2}`,
  };
  return { W, H, wall, left, inside, gap, tw, sy, sh, gx, gy, down, desk: ay + ah, ox, box, roads };
}
const SHELVES = ["everyone", "sales", "privileged"];
const LOCK = ["M4 7V5a4 4 0 0 1 8 0v2M3 7h10v7H3z", "M4 7V5a4 4 0 0 1 7.500-2M3 7h10v7H3z"];  // shut, open
const USUAL = ["Who", "Access", "Understand", "Find", "Pick", "Decide", "Answer", "Reply"];  // the timeline before the real steps are known
const short = (text, n = 28) => (text.length > n ? text.slice(0, n - 1).trimEnd() + "…" : text);

// Breaks a text into at most `most` lines of about n letters; SVG text does not wrap by itself.
function wrap(text, n, most) {
  const lines = [""];
  for (const word of text.split(/\s+/)) {
    if (lines.at(-1) && (lines.at(-1) + " " + word).length > n) { if (lines.length === most) { lines[most - 1] = short(lines[most - 1] + " " + word, n); break; } lines.push(""); }
    lines[lines.length - 1] = short(`${lines.at(-1)} ${word}`.trim(), n);
  }
  return lines;
}

// Two questions in one message are answered side by side, so their steps arrive mixed. Each kind becomes one trip, and what
// comes after a second look stays apart from the first.
function tidy(steps) {
  const out = [], near = new Map();
  let looked = false;
  for (const s of steps) {
    looked ||= !!s.again;
    const key = JSON.stringify([s.step, looked, s.where, s.query, s.queries]), old = near.get(key);
    if (old) {
      old.ms = (old.ms || 0) + (s.ms || 0);
      if (s.chunks) { old.chunks = [...(old.chunks || []), ...s.chunks]; old.left_out = (old.left_out || 0) + (s.left_out || 0); }
      if (s.label === "restricted") old.label = s.label;
      if (s.state === "failed" || old.state !== "failed") old.state = s.state;
      continue;
    }
    if (!["search", "route", "model"].includes(s.step)) near.clear();
    const one = { ...s };
    near.set(key, one); out.push(one);
  }
  return out;
}

// Steps in, beats out. Each beat holds the whole picture at its end, so any beat can be shown on its own.
function makeBeats(steps, { question, answer, person, used, docs = [], confirm, shelves = [] }) {
  const docOf = Object.fromEntries(docs.map((d) => [d.chunk_id, d.doc_id]));  // the steps name pieces of text, the shelves hold documents
  const beats = [], list = tidy(steps), lastLook = list.findLast((s) => s.step === "search");
  let now = { at: "you", open: null, picked: [], door: "idle", doorsays: "", gate: "", facts: { shelves: "–", lib: "–", docs: "–", by: "–", left: "Nothing" } }, compared = 0, given = 0, decided = "";
  const fact = (more) => ({ facts: { ...now.facts, ...more } });
  const both = (old, out) => { const one = out ? "External model" : "Local model"; return ["–", "Nothing", one].includes(old) ? one : "Local + external model"; };
  const also = (old, more) => (["–", "Nothing", more].includes(old) ? more : `${old} + ${more[0].toLowerCase()}${more.slice(1)}`);
  const add = (s, name, say, change, trips = []) => {
    if (now.door === "open" && !now.keep) now = { ...now, door: "idle", doorsays: "" };  // an open door shuts after each trip
    now = { ...now, keep: false, also: "", ...change };
    beats.push({ ...now, step: s.step, name, say, ms: s.ms, trips, failed: s.state === "failed" });
  };
  const papers = () => (now.picked.length ? count(now.picked.length, "document") : "question");
  for (const [i, s] of list.entries()) {
    if (s.step === "identity") {
      add(s, "Who", `“${short(question, 75)}” arrives at the gateway. Keycloak confirms who is asking.`, { at: "identity", gate: `${person} ✓` },
        [["you", 1, question, "ask"], ["identity", 0, "Who is this?", "ask"], ["identity", 1, `${person} ✓`, "ok"]]);
    } else if (s.step === "permissions") {
      // a big company has many containers on each shelf; the server has sorted them
      const names = s.names || [], open = names.length && !names.some((n) => n.startsWith("demo:")) ? shelves : names.map((n) => n.split(":")[1]).filter((n) => SHELVES.includes(n));
      if (names.length && !open.length) add(s, "Access", `OpenFGA lists the ${count(s.containers ?? names.length, "source")} this person may read. Nothing else is searched.`, { at: "permissions", open, gate: "knows the limits" });
      else add(s, "Access", open.length < 3 ? `OpenFGA says which shelves are open for this person: ${open.length} of 3. The others stay locked, for the search as well.`
        : "OpenFGA says this person may read all three shelves.", { at: "permissions", open, gate: `${open.length} of 3 shelves open`, ...fact({ shelves: `${open.length} of 3` }) },
      [["permissions", 0, "What may they read?", "ask"], ["permissions", 1, `${open.length} of 3 shelves`, "ok"]]);
    } else if (s.step === "understand") {
      const clean = s.question || question;
      add(s, "Understand", s.parts > 1 ? `The librarian finds ${s.parts} questions in the message, with the help of the local model. Each gets its own search: “${short(clean, 105)}”` : clean.toLowerCase().replace(/\W/g, "") === question.toLowerCase().replace(/\W/g, "") ? "The librarian reads the question. It is already clear."
        : `The librarian works out what is meant, with the help of the local model: “${short(clean, 105)}”`, { at: "local", also: "librarian", gate: s.parts > 1 ? `${s.parts} questions` : "question is clear" },
      [["local", 0, question, "ask"], ["local", 1, clean, "ask"]]);
    } else if (s.step === "search") {
      const picked = [...new Set((s.chunks || []).map((c) => docOf[c.id] || c.id))], strict = (s.chunks || []).some((c) => c.label === "restricted");
      const texts = (s.chunks || []).length, seen = texts + (s.left_out || 0), all = [...new Set([...(s.again ? now.picked : []), ...picked])];
      compared += seen; given += texts;
      const lib = fact({ docs: String(all.length), lib: `${given} of ${compared} texts` });
      if (s.again) add(s, "Look again", picked.length ? `The first texts were not enough, so the librarian goes back to the open shelves with other words. It comes back with ${count(texts, "new text")}.`
        : "The first texts were not enough, so the librarian goes back to the open shelves with other words. Nothing new fits.",
      { at: "search", also: "librarian", picked: all, strict: now.strict || strict, ...lib, gate: picked.length ? `holds ${count(all.length, "document")}` : "nothing new" },
      [["librarian", 0, "Not enough yet", "ask"], ["shelf", 0, "Other words", "ask"], ...(picked.length ? [["docs", 1, picked, "doc"], ["librarian", 1, `${count(texts, "new text")}`, strict ? "strict" : "doc"]] : [["search", 1, "Nothing new", "no"]])]);
      else add(s, "Find", picked.length ? `The librarian searches only the open shelves, by words and by meaning, and comes back with ${count(seen, "text")}.`
        : "The librarian searches only the open shelves. Nothing there fits the question.", { at: "search", also: "librarian", picked, strict, ...fact({ lib: count(compared, "text") }), gate: picked.length ? "waits for the texts" : "nothing fits" },
      [["librarian", 0, "Please find this", "ask"], ["shelf", 0, "Open shelves only", "ask"], ...(picked.length ? [["docs", 1, picked, "doc"]] : [["search", 1, "Nothing fits", "no"]])]);
      if (!s.again && picked.length) add({ step: "pick" }, "Pick", `The librarian compares each text with the question, opens the best documents to read on, and keeps the best ${texts} of ${seen}, from ${count(picked.length, "document")}${strict ? ". At least one is restricted" : ""}.`,
        { at: "librarian", ...lib, gate: `holds ${count(picked.length, "document")}` }, [["librarian", 1, `Best ${texts} of ${seen}`, strict ? "strict" : "doc"]]);
      const shut = SHELVES.filter((a) => now.open && !now.open.includes(a));
      if (s === lastLook && shut.length && REFUSED.test(answer)) add({ step: "blocked" }, "Locked", "The locked shelves were never searched. The reply is the same whether or not something is there, so it gives nothing away.",
        { at: "shelves", gate: "did not look there" }, [["blocked", 0, shut, "strict"]]);
    } else if (s.step === "route") {
      const inside = s.where === "local", same = `${s.label} ${s.where}`;
      if (decided === same) continue;  // after a second look the same choice needs no second scene
      decided = same;
      add(s, "Decide", s.label === "public" ? "No company document is needed. The question and web pages may use the door, documents may not."
        : inside ? `The strictest document is ${s.label}, so the door shuts. Only the local model may read these documents.`
          : `Nothing here is restricted, so the ${standIn ? "external route" : "external model"} may be used.`,
      { at: "gateway", door: inside ? "shut" : "open", doorsays: inside ? "Shut: restricted" : s.label === "public" ? "Search words only" : "Not restricted", keep: true, gate: inside ? "stays inside" : "door may open" });
    } else if (s.step === "model") {
      const out = s.where === "external", at = out ? "external" : "local", more = list.slice(i).some((x) => x.again);  // it did not answer everything
      add(s, more ? "Read" : "Answer", more ? `The ${out ? "external" : "local"} model reads ${papers()}. Something is still missing, so the gateway will look once more.${out ? "" : " Nothing leaves the company."}` : out ? `The gateway sends the question and ${papers()} through the door. The external model writes the answer.`
        : `The gateway hands the question and ${papers()} to the local model. Nothing leaves the company.`,
      { at, ...fact({ by: both(now.facts.by, out), left: out ? also(now.facts.left, now.picked.length ? `Question, ${papers()}` : "The question") : now.facts.left }), door: out ? "open" : now.strict ? "shut" : "idle", doorsays: out ? "Not restricted" : now.strict ? "Shut: restricted" : "", gate: "checks the answer" },
      [[at, 0, `Question + ${papers()}`, now.strict ? "strict" : "doc"], more ? [at, 1, "Not enough yet", "no"] : [at, 1, "Answer", "ok"]]);
    } else if (s.step === "plan") {
      const queries = s.queries || [];
      if (s.asked_first) { add(s, "Ask first", "The search has a name in it, so the door stays shut. The person sees the exact search words first and decides.", { at: "gateway", door: "shut", doorsays: "Waits for a yes", keep: true, gate: "asks the person first" }); continue; }
      add(s, "Plan", queries.length ? `${beats.at(-1)?.step === "model" ? "The documents do not answer this. " : ""}The local model writes ${queries.length === 1 ? "a good web search" : `${queries.length} good web searches`} from the typed words. It sees no documents.`
        : "It is not clear what to search for, so the gateway asks back instead of guessing.", { at: "local", gate: queries.length ? "search is ready" : "asks back" },
      [["local", 0, "Typed words", "web"], ["local", 1, queries[0] || "Unclear", "web"]]);
    } else if (s.step === "web") {
      const queries = (s.query || "").split(" | ").filter(Boolean);
      add(s, "Search web", queries.length ? `The door opens for search words only: ${queries.map((q) => `“${short(q, queries.length > 1 ? 45 : 90)}”`).join(" and ")}.` : "The door opens for search words only.",
        { at: "web", ...fact({ left: also(now.facts.left, "Search words") }), door: "open", doorsays: "Search words only", keep: true, gate: count((s.pages || []).length, "web page") },
        [...queries.map((q) => ["web", 0, q, "web"]), ["web", 1, count((s.pages || []).length, "page"), "web"]]);
    } else if (s.step === "read") {
      add(s, "Read web", `The gateway opens the pages itself and keeps the ${count(s.passages ?? 0, "passage")} that fit best.`, { at: "web", door: "open", doorsays: "Web pages in", keep: true, gate: `${count(s.passages ?? 0, "web passage")}` },
        [["web", 1, count(s.passages ?? 0, "passage"), "web"]]);
    } else if (s.step === "public") {
      const out = s.where === "external", at = out ? "external" : "local";
      add(s, "Web answer", `The gateway gives the web passages to the ${out ? "external" : "local"} model. Your documents are not in this message.`,
        { at, ...fact({ by: both(now.facts.by, out) }), door: out ? "open" : now.door, doorsays: out ? "Web pages only" : now.doorsays, gate: "checks the answer" }, [[at, 0, "Question + web passages", "web"], [at, 1, "Answer", "ok"]]);
    } else if (s.step === "audit") {
      const no = !answer || REFUSED.test(answer);
      if (used) now = { ...now, picked: used, ...fact({ docs: String(new Set(used).size) }) };  // what the answer rests on, not all that was found
      add(s, no ? "Refuse" : "Reply", confirm ? "The gateway goes back to the person and asks. Nothing with the name in it is searched until they say yes." : no ? (now.open && now.open.length < 3 ? "The answer is no, without a hint whether a locked document exists. The refusal is written to the audit log."
        : "Nothing was found, and the gateway says so instead of inventing an answer. That is recorded too.")
        : "The answer goes back through the gateway, and the audit log notes who asked, what was used and which model answered.",
      { at: "you", also: "audit", no, gate: "done", ...(now.facts.by === "–" ? fact({ by: "No model" }) : {}) }, [["audit", 0, "Who, what, when", "ok"], ["you", 0, answer || "No answer", no ? "no" : "ok"]]);
    }
    if (s.state === "failed" && beats.length) { beats.at(-1).say = "This step failed, so the gateway stops here and gives no answer."; beats.at(-1).trips = beats.at(-1).trips.slice(0, 1); }
  }
  return beats;
}

const Stage = (() => {
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  let svg, beats = [], at = -1, run = 0, playing = false, speed = 1, done = null, person = "Employee", open = [], tiles = {}, act = "", at0 = null, docsNow = null, countsNow = {}, extra = [], known = {}, painted = null;
  function shape(tag, attrs, parent, text = "") {
    const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    e.textContent = text;
    parent.append(e);
    return e;
  }
  function press(g, label, action) {
    g.setAttribute("tabindex", 0); g.setAttribute("role", "button"); g.setAttribute("aria-label", label);
    g.addEventListener("click", action);
    g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); action(); } });
  }
  function tell(title, text, note = "") { $("saytitle").textContent = title; $("say").textContent = text; $("saytime").textContent = note; }
  const explain = (title, text) => { stop(); tell(title, text); };

  // Draws the picture for the pixels it has now. Called again when that changes.
  function draw() {
    svg = $("stage");
    const box = $("stagebox"), W = Math.max(box.clientWidth, 600), H = Math.max(box.clientHeight, 412);
    if (at0 && at0.W === W && at0.H === H) return;
    const L = at0 = arrange(W, H), again = playing ? at : -1;
    if (playing) stop();
    svg.replaceChildren(); svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.style.width = `${W}px`;
    shape("rect", { x: 4, y: 4, width: L.wall - 10, height: H - 8, rx: 8, class: "inside" }, svg);
    shape("text", { x: 18, y: 25, class: "zone" }, svg, "Inside your company");
    shape("text", { x: L.ox, y: 25, class: "zone out", "text-anchor": "middle" }, svg, "Outside");
    for (const [id, d] of Object.entries(L.roads)) shape("path", { d, id: "road-" + id, class: "road" }, svg);
    shape("path", { d: `M${L.wall} 6V${L.gy - 28}M${L.wall} ${L.gy + 28}V${H - 6}`, class: "wall" }, svg);
    shape("path", { d: `M${L.wall} ${L.gy - 23}V${L.gy + 23}`, id: "door" }, svg);
    shape("text", { x: L.wall - 14, y: L.gy - 16, id: "doorsays", "text-anchor": "end" }, svg);
    for (const [id, [icon, name, sub, text]] of Object.entries(PLACES)) {
      const [x, y, w, h] = L.box[id], g = shape("g", { id: "at-" + id, class: "place" }, svg), hub = id === "gateway";
      const tall = hub || ["you", "external", "web"].includes(id), size = hub ? 30 : 22, two = sub && (hub || h >= 58) && (hub || w >= 150);
      if (hub) shape("rect", { x: x + 5, y: y + 9, width: w - 10, height: h, rx: 4, class: "edge" }, g);  // the front of the desk
      shape("rect", { x, y, width: w, height: h, rx: hub ? 4 : 6 }, g);
      const block = size + 20 + (two && tall ? 17 : 0), ix = tall ? x + w / 2 - size / 2 : x + 12, iy = tall ? y + (h - block) / 2 : y + h / 2 - size / 2;
      shape("path", { d: icon, transform: `translate(${ix} ${iy}) scale(${size / 24})`, class: "icon" }, g);
      const tx = tall ? x + w / 2 : x + 42, anchor = tall ? "middle" : "start", ty = tall ? iy + size + (hub ? 19 : 16) : y + h / 2 + (two ? -3 : 4.5);
      shape("text", { x: tx, y: ty, "text-anchor": anchor, class: "name", id: "name-" + id }, g, name);
      if (two) shape("text", { x: tx, y: ty + (hub ? 18 : 17), "text-anchor": anchor, class: "sub", id: "sub-" + id }, g, sub);
      press(g, name, () => explain(id === "external" ? "External model" : name, id === "external" && standIn ? `${text} Here, a stand-in on this server plays its part.` : text));
    }
    shape("g", { id: "shelves" }, svg);
    shape("g", { id: "packets" }, svg);
    if (docsNow) shelves(docsNow);
    if (painted) paint(painted);
    if (again >= 0) play(again);
  }

  // Folders for the documents this role may read. A locked shelf always shows the same two blank ones:
  // nothing about what is really there, neither the number nor a name, reaches this page.
  // `counts`: how many documents a readable shelf really holds; the folders are examples when there are more.
  function shelves(samples, counts = countsNow) {
    const blank = new Set(SHELVES.filter((a) => $("shelf-" + a)?.querySelector(".blank")));
    docsNow = samples; countsNow = counts;
    known = Object.fromEntries([...samples, ...extra].map((d) => [d.doc_id, d.name || d.doc_id]));
    const box = $("shelves"), L = at0;
    box.replaceChildren(); tiles = {};
    SHELVES.forEach((audience, i) => {
      const x = L.left + i * (L.tw + L.gap), all = samples.filter((d) => d.audience === audience), used = extra.filter((d) => d.audience === audience), total = counts[audience] ?? all.length;
      // examples of many get room for a longer title; all of a few are simply shown
      const most = total > all.length ? Math.min(4, Math.max(2, Math.floor((L.sh - 37) / 62), used.length)) : 4;
      // what the answer used comes to the front when it is not on the shelf already
      const docs = used.every((u) => all.slice(0, most).some((d) => d.doc_id === u.doc_id)) ? all : [...used, ...all.filter((d) => !used.some((u) => u.doc_id === d.doc_id))], shut = !docs.length && !open.includes(audience);
      const g = shape("g", { id: "shelf-" + audience, class: `shelf${shut || blank.has(audience) ? " locked" : ""}` }, box), w = L.tw - 12, left = x + 6;
      const row = Math.min((L.sh - 37) / Math.min(most, Math.max(2, docs.length)), 110), h = row - 9, more = Math.min(3, Math.floor((row - 34) / 16));  // lines of text under the name
      shape("rect", { x, y: L.sy, width: L.tw, height: L.sh, rx: 8 }, g);
      shape("path", { d: LOCK[0], class: "lock", transform: `translate(${x + 9} ${L.sy + 9})` }, g);
      const head = shape("text", { x: x + 30, y: L.sy + 23, class: "name" }, g, NAMES[audience].replace(" only", ""));
      if (!shut && total) {
        const room = L.tw - 43 - head.getComputedTextLength(), n = shape("text", { x: x + L.tw - 7, y: L.sy + 23, class: "sub", "text-anchor": "end" }, g);
        for (const text of [count(total, "document"), `${total.toLocaleString("en")} docs`, total.toLocaleString("en")]) { n.textContent = text; if (n.getComputedTextLength() <= room) break; }
      }
      (shut ? [null, null] : docs.slice(0, most)).forEach((d, n) => {
        const y = L.sy + 34 + n * row, t = shape("g", { class: d ? "tile" : "tile blank" }, g);
        const title = d ? wrap(known[d.doc_id], Math.floor((w - 16) / 6.6), more > 0 ? 2 : 1) : [""], rest = more + 1 - title.length;
        const lines = d ? [...title, ...(rest > 0 ? wrap(d.text, Math.floor((w - 20) / 6), rest) : [])] : Array(Math.max(more, 0) + 1).fill("");
        shape("path", { d: `M${left + 4} ${y + h + 1.5}H${left + w - 4}`, class: "board" }, g);
        shape("path", { d: `M${left} ${y + h}V${y + 3}q0 -3 3 -3h${Math.round(w * .3)}l6 5H${left + w - 3}q3 0 3 3V${y + h}z`, class: "folder" }, t);
        const mid = y + 5 + (h - 5 - (lines.length - 1) * 16) / 2;
        lines.forEach((line, i) => {
          const at = mid + i * 16, kind = i >= title.length ? "snip" : "title";
          const words = d && shape("text", { x: left + 10, y: at + 4.5, class: kind }, t, line);
          for (let most = line.length; d && most > 3 && words.getComputedTextLength() > w - 14;) words.textContent = short(line, --most);
          const long = d ? words.getComputedTextLength() + 4 : (w - 16) * [[.62, .8, .9, .7], [.54, .88, .76, .82]][n][i];
          const bar = shape("rect", { x: left + 8, y: at - 7, width: Math.min(long, w - 14), height: 15, class: "ink" }, t);
          bar.style.transitionDelay = `${(i + n * 2) * 40}ms`;
        });
        if (!d) return press(t, "Locked folder", () => explain("Locked shelf", "This role may not open this shelf, so the gateway never searches it. Not even the number of documents is shown."));
        shape("title", {}, t, known[d.doc_id]);
        press(t, `Document ${known[d.doc_id]}`, () => showDoc(d.doc_id));
        tiles[d.doc_id] = { g: t, x: x + L.tw / 2, y: y + h / 2 };
      });
    });
    box.getBoundingClientRect();  // the bars are drawn once in place, so that they can slide off
    if (painted) paint(painted);
  }

  // Puts the documents of one answer on their shelves, until something else is shown.
  function front(docs) {
    if (!docsNow || (!docs.length && !extra.length)) return;
    extra = docs.filter((d, i) => d.audience && docs.findIndex((x) => x.doc_id === d.doc_id) === i);
    shelves(docsNow);
  }
  function paint(b) {
    painted = b;
    for (const g of svg.querySelectorAll(".place, .road")) g.classList.remove("on", "now");
    for (const s of SHELVES) {
      const g = $("shelf-" + s);
      if (!g) continue;
      const free = (b.open || open).includes(s) && !g.querySelector(".blank");  // blank folders stay shut until the real ones are here
      g.classList.toggle("locked", !free); g.classList.toggle("now", b.at === "search" && free);
      g.querySelector(".lock").setAttribute("d", LOCK[free ? 1 : 0]);
    }
    const online = ["plan", "web", "read", "public"].includes(b.step);  // the documents are back on their shelves, none is used here
    for (const [id, t] of Object.entries(tiles)) t.g.classList.toggle("picked", !online && (b.picked || []).includes(id));
    for (const id of [b.at, b.also].filter(Boolean)) { $("at-" + id)?.classList.add("now"); $("road-" + id)?.classList.add("now"); }
    $("at-gateway").classList.add("on");
    svg.dataset.kind = b.no || b.step === "blocked" ? "no" : online ? "web" : "";
    $("door").setAttribute("class", b.door || "idle");
    $("doorsays").textContent = b.doorsays || ""; $("doorsays").setAttribute("class", b.door || "idle");
    $("sub-gateway").textContent = b.gate || PLACES.gateway[2];
    $("name-you").textContent = person;
    const f = b.facts || { shelves: `${open.length} of 3`, lib: "–", docs: "–", by: "–", left: "–" };
    for (const [k, v] of Object.entries(f)) { const e = $("fact-" + k); if (e.textContent !== v) { e.textContent = v; e.parentElement.classList.toggle("fresh", v !== "–"); } }
    $("fact-left").parentElement.dataset.is = f.left === "Nothing" ? "good" : f.left === "–" ? "" : "out";
    follow(b.at);
  }
  // On a phone the stage is wider than the screen: keep the part that matters in view.
  function follow(id) {
    const box = $("stagebox"), p = at0.box[id] || at0.box.gateway;
    if (box.scrollWidth > box.clientWidth) box.scrollTo({ left: p[0] + p[2] / 2 - box.clientWidth / 2, behavior: calm.matches ? "auto" : "smooth" });
  }

  function packet(text, cls) {
    const g = shape("g", { class: "packet " + cls }, $("packets")), label = shape("text", { "text-anchor": "middle", y: 4 }, g, short(text));
    const w = label.getComputedTextLength() + 22, r = shape("rect", { x: -w / 2, y: -13, width: w, height: 26, rx: 3 }, g);
    g.prepend(r);
    return { g, w };
  }
  // One packet along a road (or straight from a document to the gateway); the pill never leaves the picture.
  function fly(d, back, text, cls, mine, delay = 0, ms = 750) {
    const path = shape("path", { d, visibility: "hidden" }, $("packets")), length = path.getTotalLength(), { g, w } = packet(text, cls);
    g.style.opacity = 0;
    return new Promise((ok) => {
      let from;
      const move = (time) => {
        from ??= time + delay;
        const k = Math.max(0, Math.min((time - from) * speed / ms, 1)), eased = k < .5 ? 4 * k ** 3 : 1 - (2 - 2 * k) ** 3 / 2, p = path.getPointAtLength(length * (back ? 1 - eased : eased));
        g.setAttribute("transform", `translate(${Math.min(Math.max(p.x, w / 2 + 4), at0.W - 4 - w / 2)} ${p.y})`);
        g.style.opacity = time < from ? 0 : Math.min(1, k * 6, (1.04 - k) * 9);
        if (k < 1 && mine === run) requestAnimationFrame(move); else { g.remove(); path.remove(); ok(); }
      };
      requestAnimationFrame(move);
    });
  }
  async function travel([road, back, load, cls], mine) {
    if (road === "blocked") {  // from the desk to every locked shelf, against it, and back
      return Promise.all(load.map((shelf, i) => {
        const x = at0.left + SHELVES.indexOf(shelf) * (at0.tw + at0.gap) + at0.tw / 2, top = at0.sy - 14;
        return fly(`M${at0.gx} ${at0.desk}L${x} ${top}v-9v9v-9v9L${at0.gx} ${at0.desk}`, 0, "Locked", cls, mine, i * 200 / speed, 1900);
      }));
    }
    if (road !== "docs") return fly(at0.roads[road], back, load, cls, mine);
    await Promise.all(load.slice(0, 5).map((id, i) => {
      const t = tiles[id] || { x: at0.gx, y: at0.sy };
      return fly(`M${t.x} ${t.y}Q${t.x} ${at0.sy - 14} ${at0.gx} ${at0.desk}`, 0, known[id] || "Document", svg.querySelector("#shelf-privileged")?.contains(t.g) ? "strict" : "doc", mine, i * 130 / speed);
    }));
  }

  const wait = async (ms, mine) => { for (let t = 0; t < ms && mine === run; t += 50 * speed) await new Promise((ok) => setTimeout(ok, 50)); };
  // Names only, for the time before the steps can be clicked: what is done so far, then the usual rest.
  function strip(names) {
    $("beats").replaceChildren(...[...names, ...USUAL.slice(USUAL.indexOf(names.at(-1)) + 1)].map((name, i) => el("span", name, null, i < names.length - 1 ? "past" : i < names.length ? "live" : "")));
  }
  function buttons() {
    $("toggle").textContent = playing ? "Pause" : at >= beats.length - 1 ? "Watch again" : "Continue";
    $("transport").hidden = !beats.length;
    $("back").disabled = at <= 0; $("next").disabled = at >= beats.length - 1;
    markRunning();
    [...$("beats").querySelectorAll("button")].forEach((b, i) => { b.classList.toggle("past", i < at); if (i === at) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current"); });
  }
  function show(i) {
    at = i;
    const b = beats[i];
    paint(b); buttons(); markTurn(i, beats);
    tell(act || b.name, b.say, b.ms === undefined ? "" : `really took ${b.ms >= 1000 ? (b.ms / 1000).toFixed(1) + " s" : Math.max(1, Math.round(b.ms)) + " ms"}`);
  }
  function stop() { run++; playing = false; buttons(); }
  async function play(from) {
    const mine = ++run;
    playing = true;
    for (let i = from; i < beats.length && mine === run; i++) {
      const b = beats[i], start = performance.now();
      if (!calm.matches && b.trips.length) {
        show(i);
        for (const t of b.trips) { if (mine !== run) return; await travel(t, mine); }
      } else show(i);
      if (mine !== run) return;
      await wait(Math.max(900, b.say.length * 26 - (performance.now() - start) * speed), mine);
    }
    if (mine !== run) return;
    playing = false; buttons(); markTurn();
    done?.(true); done = null;
  }

  return {
    draw, shelves: (samples, counts) => shelves(samples, counts), tell, playing: () => playing,
    halt() { done?.(false); done = null; stop(); markTurn(); },  // the picture stays where it is
    role(name, readable) { done?.(false); done = null; act = ""; person = name; open = readable; stop(); beats = []; at = -1; strip([]); buttons(); markTurn(); front([]); paint({ at: "you" });
      tell("Ready", `This person can open ${readable.length < 3 ? `${readable.length} of 3 shelves` : "every shelf"}. Ask a question and follow it through the gateway, or click any part of the picture to read what it does.`); },
    act(title) { act = title; },
    live(steps, facts) {
      done?.(false); done = null;
      run++; playing = false; front([]);
      const sofar = makeBeats(steps, facts), b = sofar.at(-1);
      beats = []; at = -1; strip(sofar.map((x) => x.name)); buttons();
      if (!b) return;
      paint({ ...b, gate: "working" });
      tell(act || "Working", `${doing(steps.at(-1))}…`, "");
    },
    // Resolves true when it was shown to the end, false when another question took its place.
    replay(steps, facts) {
      done?.(false);
      front(facts.docs || []);
      beats = makeBeats(steps, facts);
      $("beats").replaceChildren(...beats.map((b, i) => { const x = el("button", b.name); x.type = "button"; x.addEventListener("click", () => { stop(); show(i); }); return x; }));
      return new Promise((ok) => { done = ok; if (beats.length) play(0); else { done = null; ok(true); } });
    },
    controls() {
      $("toggle").addEventListener("click", () => { if (playing) stop(); else play(at >= beats.length - 1 ? 0 : at + 1); });
      $("back").addEventListener("click", () => { stop(); show(at - 1); });
      $("next").addEventListener("click", () => { stop(); show(at + 1); });
      $("speed").addEventListener("click", () => { speed = speed === 1 ? 2 : 1; $("speed").textContent = `${speed}x`; $("speed").setAttribute("aria-label", `Speed ${speed}x, change`); });
      buttons();
      let soon;
      new ResizeObserver(() => { clearTimeout(soon); soon = setTimeout(() => { if ($("stagebox").clientWidth) draw(); }, 80); }).observe($("stagebox"));
    },
  };
})();
