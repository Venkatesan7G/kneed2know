"use strict";
// Page switching, then the demo, admin and API pages. Shares $, api, el, toast and conversation with app.js.
const NAMES = { everyone: "Everyone", sales: "Sales", privileged: "Privileged only" };
let current = "", me = null, chat, demo;

function button(text, parent, action, cls = "") {
  const b = el("button", text, parent, cls);
  b.type = "button";
  b.addEventListener("click", async () => {
    b.disabled = true;
    try { await action(); } catch (err) { toast(err.message); }
    b.disabled = false;
  });
  return b;
}
const chosen = (name) => document.querySelector(`input[name=${name}]:checked`).value;
function onChoice(name, action) {
  for (const i of document.querySelectorAll(`input[name=${name}]`)) i.addEventListener("change", action);
}

function startPages(user) {
  me = user;
  const mine = `chat:${me.person}:`;  // another person's chat must not stay in this tab
  for (const k of Object.keys(sessionStorage)) if (k.startsWith("chat:") && !k.startsWith(mine)) sessionStorage.removeItem(k);
  $("tracetabs").hidden = !me.roles.includes("admin");
  $("access").open = innerWidth > 720;
  chat = conversation($("page-chat"), { key: mine + "chat", send: (question, web, history, extra, names_ok) => api("/v1/answer", { question, web, history, names_ok }, extra) });
  startDemo();
  window.addEventListener("hashchange", show);
  show();
  setInterval(showMetrics, 5000);
  loadMail().catch(() => {});
  setInterval(() => { if (!document.hidden) loadMail().catch(() => {}); }, 15000);
  showAccess().catch((err) => toast(err.message));
  setInterval(() => { if (!document.hidden) showAccess().catch(() => {}); }, 30000);
}
async function loadChat() {
  chat.start(`Hello ${me.person}`, "Ask in your own words, typos are fine. You get answers from what you may read, and you can ask follow-up questions. The answers are written by an AI and can be wrong, so check the sources.", await api("/ui/starters"));
  chat.down(); chat.focus();
}
const LOAD = { chat: loadChat, mail: loadMail, demo: loadDocs, metrics: () => loadMetrics(), trace: () => loadTraces(), admin: loadAdmin, api: loadApi };
function show() {
  const wanted = location.hash.slice(1).split("/")[0];
  current = wanted in LOAD && (wanted !== "admin" || me.roles.includes("admin")) && (wanted !== "demo" || !$("demolink").hidden)
    && (!["metrics", "trace", "api"].includes(wanted) || insider()) ? wanted : "chat";
  document.body.classList.toggle("show", current === "demo");
  slim();
  if (current !== "demo") { closeDrawers(); if (tourNow) stopAll(); }
  for (const s of document.querySelectorAll("section")) s.hidden = s.id !== "page-" + current;
  for (const a of document.querySelectorAll("nav a")) {
    if (a.hash === "#" + current) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  load().catch(() => {});  // the bar above the page says it
  showMetrics();
}
// The menu can shrink to icons. The demo starts that way; each choice is remembered.
const slimKey = () => (current === "demo" ? "menu:demo" : "menu");
function slim() {
  const small = (localStorage.getItem(slimKey()) ?? (current === "demo" ? "small" : "")) === "small";
  document.body.classList.toggle("slim", small);
  $("slim").setAttribute("aria-expanded", String(!small));
}
$("slim").addEventListener("click", () => { localStorage.setItem(slimKey(), document.body.classList.contains("slim") ? "wide" : "small"); slim(); });
// Loads the page that is open. If that fails, say so and offer another try: an empty table looks like lost data.
async function load() {
  const page = current;
  try {
    await LOAD[page]();
    if (page === current) $("loaderror").hidden = true;
  } catch (err) {
    if (page !== current) return;
    $("loaderror").firstElementChild.textContent = `This page could not be loaded. Nothing is lost. ${err instanceof TypeError ? "The server did not answer, it may be restarting." : err.message}`;
    $("loaderror").hidden = false;
    throw err;
  }
}
$("retry").addEventListener("click", async () => { $("retry").disabled = true; await load().catch(() => {}); $("retry").disabled = false; });
$("reload").addEventListener("click", async () => {
  $("reload").disabled = true;
  try {
    await Promise.all([load(), showAccess(), showMetrics()]);
    toast(`Up to date, ${new Date().toLocaleTimeString()}.`);
  } catch (err) { toast(err.message); }
  $("reload").disabled = false;
});

// ---- current access, as the permission service answers it ----
function accessList(items, list, documents = false) {
  list.replaceChildren();
  if (!items.length) el("li", "Nothing", list);
  for (const a of items) {
    const li = el("li", a.name, list);
    if (documents && a.documents.length) {
      el("div", a.documents.length > 12 ? count(a.documents.length, "document") : a.documents.join(", "), li, "quiet");
    }
    if (!a.until) continue;
    const end = new Date(a.until), today = end.toDateString() === new Date().toDateString();
    el("span", `until ${today ? end.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : end.toLocaleString([], { dateStyle: "short", timeStyle: "short" })}`, li, "badge");
  }
}
async function showAccess() { accessList(await api("/ui/access"), $("myaccess"), true); }
$("newchat").addEventListener("click", () => { location.hash = "chat"; chat.clear(); });

// ---- e-mails an agent wants to send ----
const MAILSTATE = { pending: "Waiting for you", rejected: "Rejected", blocked: "Blocked: a recipient may no longer read what the agent has read", sending: "Not certain whether it was sent", sent: "Sent", failed: "Sending failed, it is not tried again" };
let shownMails = "";
async function loadMail() {
  const { actions } = await api("/v1/actions"), waiting = actions.filter((a) => a.status === "pending").length;
  $("mailcount").hidden = !waiting; $("mailcount").textContent = waiting;
  const now = JSON.stringify(actions);
  if (now === shownMails) return;  // a redraw would move the buttons under the mouse
  shownMails = now;
  $("mails").replaceChildren(...actions.map((a) => {
    const card = el("article", "", null, "card"), head = el("div", "", card, "titleline");
    el("h3", a.subject, head);
    el("span", MAILSTATE[a.status], head, "badge");
    el("p", `To ${a.to.join(", ")}`, card);
    el("p", `Proposed by ${a.agent}, ${new Date(a.created_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}`, card, "quiet");
    el("p", a.body, card, "mailtext");
    if (a.status !== "pending") return card;
    const row = el("div", "", card, "actions"), decide = async (approve) => {
      try {
        const out = await api(`/v1/actions/${a.action_id}/decision`, { approve });
        toast(MAILSTATE[out.status] + ".");
      } finally { await loadMail(); }
    };
    button("Reject", row, () => decide(false));
    button("Approve and send", row, () => decide(true), "primary");
    return card;
  }));
  if (!actions.length) el("p", "Nothing here. When an agent proposes an e-mail, it waits on this page.", $("mails"), "quiet");
}

// ---- demo: the animation itself is in stage.js ----
let standIn = false;
const count = (n, word) => `${n.toLocaleString("en")} ${word}${n === 1 ? "" : "s"}`;
const PERSONA = { staff: "Ordinary employee", privileged: "Privileged" };
const ONLINE = ["What is the latest EUR to USD exchange rate?", "Do I need an umbrella tomorrow?", "What is the minimum wage in Austria?", "When does PostgreSQL 14 reach end of life?", "How many public holidays does Denmark have?", "What is the weather in Lisbon tomorrow?"];
const REFUSED = /^(This is not available with your access|You don't have access|I could not find)/;  // the second one is in older chats
let onStage = null;  // the turn in the chat that the stage is showing
let samples = [], personaAccess = {}, questions = [], company = "", asking = {}, shown = Promise.resolve(true), tourNow = null, runs = [], secret = "", turnOver = 0, counts = {};
const readable = () => personaAccess[chosen("persona")] || [];
const composer = () => $("page-demo").querySelector(".composer");
// What belongs to shelves this role may not open leaves the page first; only then is anything asked from the server.
function setRole() { showRole(); return loadRole().catch((err) => toast(err.message)); }
function showRole() {
  const staff = chosen("persona") === "staff";
  samples = samples.filter((d) => readable().includes(d.audience)); questions = questions.filter((q) => readable().includes(q.audience));
  counts = Object.fromEntries(Object.entries(counts).filter(([a]) => readable().includes(a)));
  if (staff && asking.persona !== "staff") asking = { question: asking.question };
  $("page-demo").querySelector(".again")?.remove();
  Stage.role(staff ? "Employee" : "Privileged", readable());
  if (staff) Stage.shelves(samples, counts);
  composer().querySelector("textarea").placeholder = `Ask as ${staff ? "an ordinary employee" : "Privileged"}`;
  drawQuestions(); drawDocs(); hideLists();
}
async function loadRole() {
  const role = chosen("persona");
  const [data, sets] = await Promise.all([api(`/ui/demo/data?persona=${role}`), api(`/ui/demo/sets?persona=${role}`)]);
  if (role !== chosen("persona")) return sets;  // the role changed meanwhile, its own load is on the way
  samples = data; questions = sets.questions; secret = sets.secret; counts = sets.counts || {};
  Stage.shelves(samples, counts); drawQuestions(); drawDocs();
  return sets;
}
// Earlier answers for Privileged may stay in the chat, but not the names of the documents behind them.
function hideLists() {
  for (const t of $("page-demo").querySelectorAll(".turn")) {
    if (t.querySelector(".asrole")?.textContent === `As ${PERSONA.privileged.toLowerCase()}`) for (const d of t.querySelectorAll("details")) d.hidden = chosen("persona") === "staff";
  }
}
const pick = (persona) => { document.querySelector(`input[name=persona][value=${persona}]`).checked = true; return setRole(); };
const runsKey = () => `chat:${me.person}:runs`;
// Whatever runs on this page, one button ends it, and it is always in the same place.
const running = () => !!tourNow || !!demo?.busy() || Stage.playing();
function markRunning() {
  const on = running(), focused = document.activeElement === $("stopall");
  $("stopall").hidden = !on; $("play").hidden = on;
  if (focused && !on) $("play").focus();
}
function stopAll() {
  if (demo.busy()) return demo.stop();  // comes back through onStop
  tourNow = null;
  Stage.halt();
}
function startDemo() {
  Stage.draw(); Stage.controls();
  try { runs = JSON.parse(sessionStorage.getItem(runsKey())) || []; } catch { /* start empty */ }
  startDrawers();
  demo = conversation($("page-demo").querySelector(".talk"), {
    key: `chat:${me.person}:demo`,
    who: () => `As ${PERSONA[chosen("persona")].toLowerCase()}`,
    onBusy(on) {
      for (const i of document.querySelectorAll("input[name=persona]")) i.disabled = on;  // an answer belongs to the role that asked
      markRunning();
    },
    onStop() {
      tourNow = null;
      Stage.role(chosen("persona") === "staff" ? "Employee" : "Privileged", readable());
      Stage.tell("Stopped", "Nothing more happens with this question. You can ask the next one now.");
    },
    async send(question, web, history, extra, names_ok) {
      const persona = chosen("persona");
      if (!tourNow) Stage.act("");
      $("page-demo").querySelector(".verdict")?.remove(); $("page-demo").querySelector(".again")?.remove();
      shown = Promise.resolve(true);
      const mine = asking = { question, answer: "", persona, shelves: [...readable()], person: persona === "staff" ? "Employee" : "Privileged" };
      const out = await api("/ui/demo/ask", { persona, question, web, history: tourNow ? [] : history, names_ok }, extra).catch((err) => { if (!extra.signal.aborted) setRole(); throw err; });  // no frozen picture
      Object.assign(mine, { answer: out.answer, used: [...new Set(out.sources.map((s) => s.doc_id))], docs: out.sources, confirm: !!out.confirm });
      drawDocs();
      if (persona === "staff" && REFUSED.test(out.answer) && !tourNow) out.hint = "Either no document covers this, or it is on a locked shelf. The app never says which, so nobody can find out what exists. Ask the same as Privileged and compare.";
      return out;
    },
    onSteps(steps, live) {
      if (live) return Stage.live(steps, asking);
      if (asking.answer) saveRuns([{ steps, asking, company }, ...runs].slice(0, 3));
      onStage = [...$("page-demo").querySelectorAll(".turn")].at(-1);
      const hint = onStage?.querySelector(".hint"), question = asking.question;
      hint?.after(button("Ask as Privileged", null, async () => { stopAll(); await pick("privileged"); await askSample(question); }, "compare"));
      shown = Stage.replay(steps, asking);
    },
  });
  $("stopall").addEventListener("click", stopAll);
  $("reset").addEventListener("click", () => {
    stopAll();
    demo.clear(); saveRuns([]);
    $("page-demo").querySelector(".verdict")?.remove();
    asking = {};
    const input = composer().querySelector("textarea"); input.value = ""; input.dispatchEvent(new Event("input"));
    closeDrawers(); pick("staff");
  });
  $("others").addEventListener("click", () => { turnOver++; drawQuestions(); });
  $("findquestion").addEventListener("input", drawQuestions);
  $("othercompany").addEventListener("click", () => {
    const list = $("sets"); list.selectedIndex = (list.selectedIndex + 1) % list.length; list.dispatchEvent(new Event("change"));
  });
  $("play").addEventListener("click", tour);
  onChoice("persona", () => {
    if (tourNow) stopAll();
    const question = asking.question;
    setRole();
    if (!question) return;
    const box = el("div", "", null, "again");
    composer().before(box);
    button(`Ask “${short(question, 48)}” as ${chosen("persona") === "staff" ? "an employee" : "Privileged"}`, box, () => askSample(question));
  });
  $("sets").addEventListener("change", async () => {
    $("sets").disabled = $("othercompany").disabled = true;
    try {
      await api("/ui/admin/demo/load", { name: $("sets").value });
      asking = {}; document.querySelector(".again")?.remove();
      $("findquestion").value = ""; turnOver = 0;
      demo.clear();
      await Promise.all([loadDocs(), showAccess()]);
      toast(`${$("sets").selectedOptions[0].textContent} is loaded.`);
    } catch (err) { toast(err.message); $("sets").value = company; }
    $("sets").disabled = $("othercompany").disabled = false;
  });
}
// The demo: one question, asked by an employee and then by Privileged. It ends there and nothing goes on by itself.
async function tour() {
  if (running()) stopAll();
  closeDrawers();
  const mine = tourNow = {}, answers = [], question = secret;
  for (const [role, title] of [["staff", "First, an employee asks"], ["privileged", "Then Privileged asks the same"]]) {
    await pick(role);
    if (mine !== tourNow) break;
    Stage.act(title);
    await demo.ask(question, false);
    if (mine !== tourNow || !asking.answer || !await shown || mine !== tourNow) break;
    answers.push(asking.answer);
  }
  if (mine !== tourNow) return;
  tourNow = null; markRunning();
  if (answers.length < 2) return;  // the chat says what went wrong
  const [first, second] = answers.map((a) => REFUSED.test(a)), log = $("page-demo").querySelector(".log"), box = el("div", "", log, "verdict");
  el("p", first && !second ? "Same question, two answers: the employee was refused, Privileged was answered." : "Both asked the same question. Compare the two answers above.", box);
  const row = el("div", "", box, "calls");
  button("Play again", row, tour, "primary");
  button("Try your own question", row, () => { box.remove(); demo.focus(); });
  box.scrollIntoView({ block: "nearest", behavior: calmly.matches ? "auto" : "smooth" });
}
async function loadDocs() {
  personaAccess = await api("/ui/demo/access");
  if (!asking.question) showRole();
  const sets = await loadRole();
  demo.start("Same question. Different answer.", "An employee and a privileged colleague ask the same thing. Watch what each of them gets, and why.", []);
  const head = $("page-demo").querySelector(".intro h1");
  head.replaceChildren("Same question. "); const covered = el("span", "Different answer.", head, company ? "covered" : "covered first");  // the bar slides off once, on the first visit
  covered.addEventListener("animationend", () => covered.classList.remove("first"));
  const intro = $("page-demo").querySelector(".intro"), row = el("div", "", intro, "calls");
  button("Play demo", row, tour, "primary");
  button("Pick a question yourself", row, () => openDrawer("questions"));
  $("company").hidden = $("othercompany").hidden = !me.roles.includes("admin");
  const now = sets.sets.find((s) => s.name === sets.current);
  if (now?.documents) el("p", `${now.title}, an invented company with ${count(now.documents, "document")}.`, intro, "loaded");
  $("sets").replaceChildren(...sets.sets.sort((a, b) => (b.documents || 0) - (a.documents || 0)).map((s) => { const o = el("option", s.documents ? `${s.title} (${count(s.documents, "document")})` : s.title); o.value = s.name; o.title = s.about; return o; }));
  $("sets").value = sets.current;
  // leaving the page and coming back must not wipe the last replay, unless the company changed
  const fresh = company !== sets.current;
  company = sets.current;
  saveRuns(runs.filter((r) => r.company === company));
  if (fresh && asking.question) showRole(); else hideLists();
}
// ---- the two slide-in panels: closed until asked for, and they close by themselves ----
let drawer = null, leaving;
function closeDrawers() {
  clearTimeout(leaving);
  if (!drawer) return;
  const back = drawer.contains(document.activeElement), tab = document.querySelector(`[aria-controls=${drawer.id}]`);
  drawer.inert = true; drawer.classList.remove("open"); tab.setAttribute("aria-expanded", "false");
  drawer = null;
  if (back) tab.focus({ preventScroll: true });
}
function closeSoon(ms) {
  clearTimeout(leaving);
  // somebody using the keyboard inside the panel is still reading it
  leaving = setTimeout(() => { if (drawer?.querySelector(":focus-visible")) closeSoon(ms); else closeDrawers(); }, ms);
}
function openDrawer(name) {
  const wanted = $("drawer-" + name);
  if (drawer !== wanted) {
    closeDrawers();
    drawer = wanted; drawer.inert = false; drawer.classList.add("open");
    document.querySelector(`[data-drawer=${name}]`).setAttribute("aria-expanded", "true");
  }
  closeSoon(20000);
}
function startDrawers() {
  for (const tab of document.querySelectorAll("[data-drawer]")) {
    tab.addEventListener("click", () => { if (drawer?.id === tab.getAttribute("aria-controls")) closeDrawers(); else openDrawer(tab.dataset.drawer); });
  }
  for (const d of document.querySelectorAll(".drawer")) {
    d.addEventListener("pointerenter", () => clearTimeout(leaving));
    d.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse" && drawer === d) closeSoon(2500); });
    d.addEventListener("scroll", () => { if (!d.matches(":hover")) closeSoon(20000); });
  }
  document.addEventListener("pointerdown", (e) => { if (drawer && !e.target.closest(".drawer, #edge, #stage, .calls")) closeDrawers(); });
  document.addEventListener("keydown", (e) => { if (e.key !== "Escape" || e.isComposing) return;
    if (drawer) closeDrawers(); else if (current === "chat") chat.stop(); else if (current === "demo" && running()) stopAll();
  });
}

// While the stage plays, the answer it belongs to says which step is on. Called by stage.js; without a step it goes away.
function markTurn(i, beats) {
  const old = document.querySelector(".turn .step");
  if (!beats || !onStage?.isConnected) return old?.remove();
  const line = old?.parentElement === onStage ? old : button("", onStage, () => $("theatre").scrollIntoView({ behavior: calmly.matches ? "auto" : "smooth" }), "step");  // on a phone the stage is further down
  if (old !== line) old?.remove();
  line.textContent = `Step ${i + 1} of ${beats.length}: ${beats[i].name}`;
  if (old !== line) line.scrollIntoView({ block: "nearest" });
}
async function askSample(question, web = false) {
  closeDrawers();
  if (running()) stopAll();
  await demo.ask(question, web || undefined);  // the switch is for typed questions, a sample does not change it
}
function saveRuns(list) {
  runs = list;
  try { sessionStorage.setItem(runsKey(), JSON.stringify(runs)); } catch { /* full: they are only lost on a reload */ }
  $("runs").hidden = !runs.length;
  $("runs").replaceChildren(el("span", "Earlier"), ...runs.map((r) => {
    const b = button(`${r.asking.persona === "staff" ? "Employee" : "Privileged"}: ${r.asking.question}`, null, () => replayRun(r));
    b.title = b.textContent;
    return b;
  }));
}
// Shows a kept run as it was, with that person's locks. Nothing is asked again.
async function replayRun(run) {
  if (running()) stopAll();
  asking = run.asking;
  await pick(asking.persona);
  if (asking !== run.asking || running()) return;  // something else was started meanwhile
  const same = (r) => r.asking.question === asking.question && r.asking.persona === asking.persona;
  const turns = [...$("page-demo").querySelectorAll(".turn")].filter((x) => x.querySelector(".you").textContent === asking.question
    && x.querySelector(".asrole")?.textContent === `As ${PERSONA[asking.persona].toLowerCase()}`);
  const turn = turns.at(-1 - runs.filter(same).indexOf(run));
  const log = $("page-demo").querySelector(".log");
  if (turn) log.scrollTo({ top: log.scrollTop + turn.getBoundingClientRect().top - log.getBoundingClientRect().top - 12, behavior: calmly.matches ? "auto" : "smooth" });
  onStage = turn;
  Stage.act("");
  Stage.replay(run.steps, asking);
}
// What this role can ask about: three of each shelf at a time, or what the search field finds.
function drawQuestions() {
  const search = $("findquestion"), many = questions.length >= 30, words = many ? search.value.toLowerCase().split(/\s+/).filter(Boolean) : [];
  search.hidden = !many; $("others").hidden = !!words.length;
  const online = composer().querySelector(".web").hidden ? [] : ONLINE;
  let groups = [...SHELVES.map((a) => [NAMES[a], questions.filter((q) => q.audience === a).map((q) => q.question)]), ["Needs the internet", online]];
  if (words.length) {
    const found = questions.map((q) => q.question).filter((q) => words.every((w) => q.toLowerCase().includes(w)));
    groups = [[found.length > 20 ? `${count(found.length, "question")} match, here are 20` : found.length ? `${count(found.length, "question")} match${found.length === 1 ? "es" : ""}` : "No question matches. Try another word, or type your own question on the left.", found.slice(0, 20)]];
  } else groups = groups.filter(([, list]) => list.length).map(([title, all]) => [title, [...new Set([0, 1, 2].map((i) => all[(turnOver * 3 + i) % all.length]))]]);
  $("questions").replaceChildren(...groups.map(([title, list]) => {
    const g = el("div");
    el("strong", title, g).setAttribute("role", "status");
    for (const q of list) button(q, g, () => askSample(q, online.includes(q)));
    return g;
  }));
}
// The documents of the last answer first, then examples of what this role can read.
function drawDocs() {
  const used = (asking.docs || []).filter((d, i, all) => d.audience && all.findIndex((x) => x.doc_id === d.doc_id) === i), total = Object.values(counts).reduce((a, b) => a + b, 0);
  const rest = SHELVES.flatMap((a) => samples.filter((d) => d.audience === a && !used.some((u) => u.doc_id === d.doc_id)));
  $("lockednote").hidden = readable().length === SHELVES.length;
  $("docsnote").textContent = total > samples.length ? `This role can read ${count(total, "document")}. These are a few examples, so you can check the answers yourself.` : "All documents this role can read, so you can check the answers yourself.";
  $("docs").replaceChildren(...[...used, ...rest].map((d, i) => {
    const card = el("article", "", null, `card${i < used.length ? " used" : ""}`), head = el("div", "", card, "titleline");
    card.id = "doc-" + d.doc_id; card.tabIndex = -1;
    el("h3", d.name || d.doc_id, head);
    el("span", `${NAMES[d.audience]}${i < used.length ? ", used in the last answer" : ""}`, head, `tag ${d.audience}`);
    el("p", d.text, card);
    const match = questions.find((q) => q.doc_id === d.doc_id);
    if (match) button("Ask about this", el("div", "", card, "foot"), () => askSample(match.question)).title = match.question;
    return card;
  }));
}
function showDoc(id) {
  openDrawer("docs");
  const card = $("doc-" + id);
  card.scrollIntoView({ block: "center", behavior: calmly.matches ? "auto" : "smooth" });
  card.focus({ preventScroll: true });
}
const calmly = matchMedia("(prefers-reduced-motion: reduce)");

// ---- admin ----
const ROLES = ["sales", "privileged", "demo", "admin"];
onChoice("tab", () => { for (const t of ["users", "sources", "defaults", "attempts", "mail"]) $("tab-" + t).hidden = chosen("tab") !== t; });

let allSources = [];
// Does a group give this source? The same rule as can_see on the server, which decides.
const groupGives = (roles, audience) => audience === "everyone" || roles.some((r) => r === "admin" || r === "privileged" || r === audience);
// All data sources as checkboxes: those from a group are fixed, the others can be given to this one person.
function sourceBoxes(box, roles, given) {
  box.replaceChildren(...allSources.map((s) => {
    const fixed = groupGives(roles, s.audience), label = el("label", "", null, "check"), tick = el("input", "", label);
    tick.type = "checkbox"; tick.name = "source"; tick.value = s.name; tick.disabled = fixed; tick.checked = fixed || given.has(s.name);
    label.append(` ${s.name}`);
    el("span", fixed ? "from group" : NAMES[s.audience], label, "quiet");
    const note = el("small", "This is a confidential source.", label);
    const warn = () => { note.hidden = fixed || !tick.checked || s.audience !== "privileged"; };
    tick.addEventListener("change", () => { if (tick.checked) given.add(s.name); else given.delete(s.name); warn(); });
    warn();
    return label;
  }));
}
let givenToNew = new Set();
const newRoles = () => [...$("newuser").querySelectorAll("[name=role]:checked")].map((b) => b.value);
for (const b of $("newuser").querySelectorAll("[name=role]")) b.addEventListener("change", () => sourceBoxes($("newsources"), newRoles(), givenToNew));
document.querySelector("[data-open=userdialog]").addEventListener("click", () => { givenToNew = new Set(); sourceBoxes($("newsources"), newRoles(), givenToNew); });

async function loadAdmin() {
  const [users, sources, defaults, attempts, mail] = await Promise.all([api("/ui/admin/users"), api("/ui/admin/sources"), api("/ui/admin/settings"), api("/ui/admin/attempts?demo=false"), api("/ui/admin/addresses")]);
  allSources = sources;
  const f = $("defaults").elements, fill = (select, pairs) => select.replaceChildren(...pairs.map(([v, n]) => { const o = el("option", n); o.value = v; return o; }));
  fill(f.country, Object.entries(defaults.countries)); fill(f.language, Object.entries(defaults.languages));
  fill(f.timezone, [...new Set([defaults.values.timezone, ...Intl.supportedValuesOf("timeZone")])].sort().map((z) => [z, z.replaceAll("_", " ")]));
  for (const [k, v] of Object.entries(defaults.values)) f[k].value = v;
  $("users").replaceChildren(...users.map(userRow));
  $("sources").replaceChildren(...sources.map(sourceCard));
  drawAttempts(attempts);
  $("mailmode").textContent = mail.real ? "Approved mail is really sent." : "Nothing leaves this machine: approved mail goes to the test inbox.";
  $("addresses").replaceChildren(...mail.addresses.map((a) => {
    const tr = el("tr");
    el("td", a.address, tr); el("td", a.person || "Outsider, may read nothing", tr); el("td", a.preapproved ? "Yes" : "No", tr);
    button("Remove", el("td", "", tr, "right"), async () => { await api(`/ui/admin/addresses/${encodeURIComponent(a.address)}`, null, { method: "DELETE" }); await loadAdmin(); }, "danger");
    return tr;
  }));
  if (!mail.addresses.length) el("td", "Nothing here.", el("tr", "", $("addresses"))).colSpan = 4;
}
function drawAttempts(list) {
  const { waiting = 0, total = 0 } = list[0] || {}, people = {};  // the counts are of all attempts, the list ends at 300
  $("attemptcount").hidden = !waiting; $("attemptcount").textContent = waiting;
  $("attemptmore").textContent = total > list.length ? `${list.length} of ${total} are listed, those not reviewed first.` : "";
  for (const a of list) people[a.person] = [a.by_person, a.by_person_waiting];
  $("attemptpeople").replaceChildren(...Object.entries(people).sort((x, y) => y[1][0] - x[1][0]).map(([name, [all, open]]) => el("span", `${name}: ${all}${open ? `, ${open} to review` : ""}`, null, "badge")));
  $("attempts").replaceChildren(...list.map((a) => {
    const tr = el("tr", "", null, a.reviewed_by ? "quiet" : "");
    el("td", new Date(a.at).toLocaleString([], { dateStyle: "short", timeStyle: "short" }), tr);
    el("td", a.person, tr);
    el("td", a.question, tr);
    el("td", a.documents.map((d) => `${d.name || d.doc_id} (${d.container})`).join(", "), tr);
    const review = el("td", a.reviewed_by ? `Reviewed by ${a.reviewed_by}` : "", tr);
    if (!a.reviewed_by) button("Mark as reviewed", review, async () => { await api(`/ui/admin/attempts/${a.id}/review`, null, { method: "POST" }); drawAttempts(await api("/ui/admin/attempts?demo=false")); });
    return tr;
  }));
  if (!list.length) el("td", "Nothing here.", el("tr", "", $("attempts"))).colSpan = 5;
}
function userRow(u) {
  const tr = el("tr");
  el("strong", u.username, el("td", "", tr));
  const roles = el("td", "", tr);
  const boxes = ROLES.map((role) => {
    const label = el("label", "", roles), box = el("input", "", label);
    box.type = "checkbox"; box.value = role; box.checked = u.roles.includes(role);
    label.append(" " + role);
    box.addEventListener("change", () => { save.hidden = boxes.every((b) => b.checked === u.roles.includes(b.value)); });
    return box;
  });
  const save = button("Save roles", roles, async () => {
    await api(`/ui/admin/users/${u.username}/roles`, { roles: boxes.filter((b) => b.checked).map((b) => b.value) }, { method: "PUT" });
    toast(`Roles saved for ${u.username}.`);
    await loadAdmin();
  }, "primary");
  save.hidden = true;
  const reads = el("ul", "", el("td", "", tr), "reads");
  accessList(u.access, reads);
  u.access.forEach((a, i) => { if (u.extra.includes(a.name)) el("span", "given by name", reads.children[i], "badge"); });
  const actions = el("td", "", tr, "right");
  button("Access", actions, () => {
    $("useraccess").dataset.user = u.username;
    $("accesshead").textContent = `Access for ${u.username}`;
    sourceBoxes($("personsources"), u.roles, new Set(u.extra));
    $("accessdialog").showModal();
  });
  button("Temporary access", actions, () => {
    $("bump").dataset.user = u.username;
    $("bumphead").textContent = `Temporary access for ${u.username}`;
    $("bumpdialog").showModal();
  });
  if (u.username !== me.person) {
    button("Delete", actions, async () => {
      if (!confirm(`Delete user ${u.username}? They lose all access at once.`)) return;
      await api(`/ui/admin/users/${u.username}`, null, { method: "DELETE" });
      toast(`${u.username} deleted.`);
      await loadAdmin();
    }, "danger");
  }
  return tr;
}
function sourceCard(s) {
  const card = el("div", "", null, "card"), head = el("div", "", card, "titleline"), name = el("div", "", head);
  el("h3", s.name, name);
  el("span", NAMES[s.audience], name, `tag ${s.audience}`);
  const actions = el("div", "", head);
  const file = el("input", "", actions);
  file.type = "file"; file.multiple = true; file.accept = ".txt,.md,.pdf,.docx"; file.hidden = true;
  file.addEventListener("change", async () => {
    let done = 0;
    const failed = [];
    for (const f of file.files) {
      toast(`Adding ${f.name}…`);
      try {
        await api(`/ui/admin/sources/${s.name}/documents?filename=${encodeURIComponent(f.name)}`, null, { method: "POST", raw: f });
        done++;
      } catch (err) { failed.push(`${f.name}: ${err.message}`); }
    }
    toast([`${count(done, "document")} added to ${s.name}.`, ...failed].join(" "));
    await loadAdmin().catch((err) => toast(err.message));
  });
  const upload = button("Add documents", actions, () => file.click());
  upload.title = ".txt, .md, .pdf or .docx, up to 5 MB each";
  if (!s.documents.length) el("p", "No documents yet.", card, "quiet");
  for (const doc of s.documents) {
    const line = el("div", doc, card, "line");
    button("Remove", line, async () => {
      if (!confirm(`Remove ${doc} from ${s.name}?`)) return;
      await api(`/ui/admin/sources/${s.name}/documents?filename=${encodeURIComponent(doc)}`, null, { method: "DELETE" });
      toast(`${doc} removed.`);
      await loadAdmin();
    });
  }
  if (!s.name.startsWith("demo-")) {
    button("Delete source", actions, async () => {
      if (!confirm(`Delete ${s.name} and all its documents?`)) return;
      await api(`/ui/admin/sources/${s.name}`, null, { method: "DELETE" });
      toast(`${s.name} deleted.`);
      await loadAdmin();
    }, "danger");
  }
  return card;
}
$("defaults").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/ui/admin/settings", Object.fromEntries(new FormData(event.target)), { method: "PUT" });
    toast("Defaults saved. They apply from the next question.");
  } catch (err) { toast(err.message); }
});

// dialogs
for (const b of document.querySelectorAll("[data-open]")) b.addEventListener("click", () => $(b.dataset.open).showModal());
for (const b of document.querySelectorAll("[data-close]")) b.addEventListener("click", () => b.closest("dialog").close());
function onDialog(id, send) {
  $(id).addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target, error = form.querySelector(".error"), submit = form.querySelector("button.primary");
    error.textContent = ""; submit.disabled = true;
    try {
      const said = await send(new FormData(form), form);
      form.reset(); form.closest("dialog").close();
      toast(said);
      await loadAdmin();
    } catch (err) { error.textContent = err.message; if (!form.closest("dialog").open) toast(err.message); }
    submit.disabled = false;
  });
}
onDialog("newuser", async (f) => {
  await api("/ui/admin/users", { username: f.get("username"), password: f.get("password"), roles: f.getAll("role"), sources: f.getAll("source") });
  return `${f.get("username")} added.`;
});
onDialog("useraccess", async (f, form) => {  // boxes from a group are disabled, so they are not in the form data
  await api(`/ui/admin/users/${form.dataset.user}/sources`, { sources: f.getAll("source") }, { method: "PUT" });
  return `Access saved for ${form.dataset.user}.`;
});
onDialog("newsource", async (f) => {
  await api("/ui/admin/sources", { name: f.get("name"), audience: f.get("audience") });
  return `${f.get("name")} added. Now add documents to it.`;
});
onDialog("newaddress", async (f) => {
  await api("/ui/admin/addresses", { address: f.get("address"), person: f.get("person").trim() || null, preapproved: f.has("preapproved") });
  return `${f.get("address")} saved.`;
});
onDialog("bump", async (f, form) => {
  const out = await api(`/ui/admin/users/${form.dataset.user}/bump`, { role: f.get("role"), minutes: Number(f.get("minutes")) });
  return out.sources.length ? `${form.dataset.user} can read ${out.sources.join(", ")} until ${new Date(out.until).toLocaleString()}.`
    : `${form.dataset.user} already has that access.`;
});

// ---- API page ----
$("copy").addEventListener("click", async () => { await navigator.clipboard.writeText($("howto").textContent); toast("Copied."); });
async function loadApi() {
  const list = await api("/ui/api");
  $("howto").textContent = `TOKEN=$(curl -s ${issuer}/protocol/openid-connect/token \\
  -d grant_type=password -d client_id=need2know-web \\
  -d username=NAME -d password=PASSWORD | jq -r .access_token)

curl -s ${location.origin}/v1/answer \\
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \\
  -d '{"question": "What is the holiday policy?", "web": false}'`;
  $("endpoints").replaceChildren(...list.sort((a, b) => b.path.startsWith("/v1") - a.path.startsWith("/v1")).map((e) => {
    const card = el("div", "", null, "card");
    const h = el("h3", "", card);
    el("span", e.method, h, "method");
    el("code", e.path, h);
    el("p", e.about, card);
    if (e.body.length) el("p", "Body: " + e.body.join(", "), card, "quiet");
    el("p", e.path.startsWith("/v1") ? "Needs a user token" : e.path.startsWith("/admin") ? "Needs the ADMIN_TOKEN from .env" : "Open", card, "quiet");
    return card;
  }));
}
