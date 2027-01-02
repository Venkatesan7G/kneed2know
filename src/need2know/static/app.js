"use strict";
const $ = (id) => document.getElementById(id);
const CLIENT = "need2know-web";
const here = location.origin + "/";
let issuer = "";

const b64 = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes)))
  .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const random = () => b64(crypto.getRandomValues(new Uint8Array(32)));

// Sign-in: Keycloak shows the login page and hands back a one-time code (authorization code with PKCE).
async function signIn() {
  const verifier = random(), state = random();
  if (location.hash) sessionStorage.setItem("page", location.hash);  // come back to the page that was asked for
  sessionStorage.setItem("pkce", JSON.stringify({ verifier, state }));
  const challenge = b64(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  location.assign(`${issuer}/protocol/openid-connect/auth?` + new URLSearchParams({
    client_id: CLIENT, redirect_uri: here, response_type: "code", scope: "openid",
    state, code_challenge: challenge, code_challenge_method: "S256" }));
}

async function finishSignIn(params) {
  const saved = JSON.parse(sessionStorage.getItem("pkce") || "{}");
  history.replaceState(null, "", "/" + (sessionStorage.getItem("page") || ""));
  sessionStorage.removeItem("page");
  if (!saved.state || params.get("state") !== saved.state) return;
  const r = await fetch(`${issuer}/protocol/openid-connect/token`, { method: "POST", body: new URLSearchParams({
    grant_type: "authorization_code", client_id: CLIENT, redirect_uri: here,
    code: params.get("code"), code_verifier: saved.verifier }) });
  if (!r.ok) return;
  const t = await r.json();
  sessionStorage.setItem("token", t.access_token);
  sessionStorage.setItem("id_token", t.id_token);
}

async function api(path, body, { method, headers, raw, signal } = {}) {
  const r = await fetch(path, { method: method || (body ? "POST" : "GET"), signal,
    body: raw || (body && JSON.stringify(body)),
    headers: { Authorization: `Bearer ${sessionStorage.getItem("token")}`,
      "Content-Type": raw ? "application/octet-stream" : "application/json", ...headers } });
  if (r.status === 401) { sessionStorage.removeItem("token"); await signIn(); }
  if (!r.ok) {
    const detail = (await r.json().catch(() => ({}))).detail;
    throw new Error(r.status === 503 ? "A service is not available right now. Try again shortly."
      : typeof detail === "string" ? detail : `Request failed (${r.status}).`);
  }
  return r.status === 204 ? null : r.json();
}

// Text is only ever set with textContent: answers, file names and web titles are untrusted, never HTML.
function el(tag, text = "", parent = null, cls = "") {
  const e = document.createElement(tag);
  e.textContent = text;
  if (cls) e.className = cls;
  if (parent) parent.append(e);
  return e;
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").textContent = ""; }, 5000);
}

let mine = [];  // the signed-in person's roles
const insider = () => mine.includes("admin") || mine.includes("privileged");

function showAnswer(box, out, question) {
  box.replaceChildren();
  box.classList.toggle("refused", /^(You don't have access|This is not available)/.test(out.answer));
  for (const line of out.answer.split("\n").filter((l) => l.trim())) {
    const part = line.match(/^\d+\. (.+)/);
    const p = el("p", "", box);
    if (part && (out.understood || question).includes(part[1])) { p.className = "part"; p.textContent = part[1]; continue; }
    const web = line.startsWith("With web results: ");
    if (web) el("span", "With web results", p, "badge");
    p.append(web ? line.slice(18) : line);
  }
  if (out.understood && out.understood.toLowerCase().replace(/\W/g, "") !== question.toLowerCase().replace(/\W/g, "")) el("p", `Understood as: ${out.understood}`, box, "quiet");
  if (out.hint) el("p", out.hint, box, "hint");
  const docs = [...new Map(out.sources.map((s) => [s.doc_id, s.name || s.doc_id])).values()], pages = out.web_sources || [];
  const d = el("details", "", box);
  el("summary", checkedLine(docs.length, pages.length, out.how), d);
  if (pages.length && /I could not find|Not covered by what/.test(out.answer)) {  // the pages may still help a person
    d.open = true;
    el("p", "The short excerpts of these pages did not contain the answer, but the pages may:", d);
  }
  const list = el("ul", "", d);
  for (const name of docs) { const li = el("li", "", list); el("span", name, li, "docname").title = name; }
  for (const w of pages) {
    const a = el("a", w.title || w.url, el("li", "", list));
    a.href = w.url; a.target = "_blank"; a.rel = "noopener noreferrer";
  }
  if (out.how) el("p", out.how, d);
  if (pages.length) el("p", "Web answers can be wrong. Open the links to check.", d);
  el("p", `Model: ${out.model}${out.web_models?.length ? `, web part: ${out.web_models.join(", ")}` : ""}`, d);
  if (insider()) el("a", "Trace this answer", d).href = `#trace/${out.request_id}`;
}

const DOING = { identity: "Checking who you are", permissions: "Checking what you may read", understand: "The librarian is working out what you mean", read: "Reading the web pages", plan: "Working out what to search for", search: "The librarian is searching your documents",
  route: "Choosing a model", model: "Writing the answer", public: "Answering from the web pages", web: "Searching the internet", audit: "Recording", explain: "Looking back at this chat" };
const doing = (s) => (s.again ? "Not enough yet, the librarian is looking again with other words" : DOING[s.step] || "Working");

// The line under an answer: what it stands on and how hard the librarian had to look.
const checkedLine = (docs, pages, how = "") => `${docs} document${docs === 1 ? "" : "s"}${pages ? `, ${pages} web pages` : ""} checked${how.match(/\d+ texts/) ? ` · librarian compared ${how.match(/\d+ texts/)[0]}` : ""}${/second time/.test(how) ? " and looked twice" : ""}`;
// How the texts behind an answer were found, in plain words. It counts only what this person may read.
function howFound(steps) {
  const looks = steps.filter((s) => s.step === "search" && s.chunks), given = new Set(looks.flatMap((s) => s.chunks.map((c) => c.id))).size;
  if (!looks.length) return "";
  const compared = looks.reduce((n, s) => n + s.chunks.length + (s.left_out || 0), 0), parts = steps.find((s) => s.parts > 1)?.parts;
  return [parts ? `Your message was read as ${parts} questions.` : "",
    given ? `The librarian compared ${compared} texts you may read and gave the best ${given} to the AI.` : "The librarian found nothing you may read that fits.",
    looks.some((s) => s.again) ? "The first look was not enough, so it looked a second time with other words." : ""].filter(Boolean).join(" ");
}

// One conversation: used by the chat page and the demo page. `send` returns the answer, `onSteps` sees the live trace.
// stop() ends the answer that is being made, at once; onStop hears that. onBusy hears when an answer starts and ends.
// Kept in this tab only, so a page reload does not lose it; signing out clears it.
function conversation(section, { key, send, onSteps = () => {}, onBusy = () => {}, onStop = () => {}, who = () => "" }) {
  const log = section.querySelector(".log"), intro = section.querySelector(".intro");
  const form = $("composer").content.firstElementChild.cloneNode(true);
  log.after(form);
  const input = form.querySelector("textarea"), button = form.querySelector(".primary"), halt = form.querySelector(".halt"), web = form.querySelector(".web input");
  const grow = () => { input.style.height = "auto"; input.style.height = input.scrollHeight + "px"; };
  const down = () => { log.scrollTop = log.scrollHeight; };
  let busy = false, past = [], stopNow = () => {}, namesOk = [];  // names this person agreed to send, for this chat only
  const setBusy = (on) => { busy = on; button.hidden = on; halt.hidden = !on; onBusy(on); };
  const save = () => { try { sessionStorage.setItem(key, JSON.stringify(past.slice(-30))); } catch { /* full: only the reload copy is lost */ } };
  function turnFor(question, asked) {
    intro.hidden = true;
    const turn = el("div", "", log, "turn");
    if (asked) el("div", asked, turn, "asrole");
    el("div", question, turn, "you");
    return el("div", "", turn, "answer");
  }
  try { past = JSON.parse(sessionStorage.getItem(key)) || []; } catch { /* start empty */ }

  // the last questions and answers of the same person or role, so that "and in France?" or "the first one" makes sense
  const history = (asked, upTo = past.length) => past.slice(0, upTo).filter((p) => !p.stopped && (p.asked || "") === (asked || "")).slice(-8).map((p) => ({ question: p.question, web: !!p.web, answer: (p.out?.answer || "").slice(0, 2000) }));
  function showStopped(box, question) {
    box.replaceChildren();
    el("p", "Stopped.", box, "quiet");
    const b = el("button", "Ask again", box);
    b.type = "button";
    b.addEventListener("click", () => ask(question));
  }
  function offerWeb(box, out, question, online) {
    if (online || web.closest(".web").hidden || out.web_sources || !/^(You don't have access|This is not available|I could not find)/.test(out.answer)) return;
    const b = el("button", "⌕ Search the internet for this", box, "reply");
    b.type = "button";
    b.addEventListener("click", () => { web.checked = true; web.dispatchEvent(new Event("change")); ask(question); });
  }
  // a name goes to a search engine only after a yes; the searches are shown word for word
  const agree = (names) => { namesOk = [...new Set([...namesOk, ...names])].slice(-50); };
  function confirmNames(box, question, { names, searches }) {
    const f = el("div", "", null, "rephrase consent");
    box.querySelector("details").before(f);  // right under the answer it belongs to
    el("p", "A search engine would see:", f);
    const list = el("ul", "", f);
    for (const s of searches) el("li", `“${s}”`, list);
    el("p", `${names.length === 1 ? "The name" : "The names"} in it: ${names.join(", ")}`, f, "quiet");
    const row = el("div", "", f, "actions"), no = el("button", "Do not send", row), yes = el("button", "Send and search", row, "primary");
    no.type = yes.type = "button";
    no.addEventListener("click", () => { f.replaceWith(el("p", "Nothing was sent.", null, "quiet")); input.focus(); });
    yes.addEventListener("click", () => {
      if (busy) return;
      f.remove(); agree(names);
      ask(question, true);
    });
  }
  // the small reply under an answer: change the question, with ideas from the model, which sees the questions before it
  function rephrase(box, question, asked, at, ideasNow = []) {
    const b = el("button", "↩ Not what you meant?", box, "reply");
    const more = ideasNow.length ? el("button", `See ${ideasNow.length === 1 ? "a clearer question" : `${ideasNow.length} clearer questions`}`, box, "reply ideas-link") : null;
    b.type = "button";
    const open = async () => {
      b.hidden = true; if (more) more.hidden = true;
      const f = el("form", "", box, "rephrase"), ideas = el("div", "", f, "ideas"), text = el("textarea", "", f);
      const row = el("div", "", f, "actions"), stop = el("button", "Cancel", row), go = el("button", "Ask this", row, "primary");
      const show = (list) => ideas.replaceChildren(...list.map((s) => {
        const c = el("button", s);
        c.type = "button";
        c.addEventListener("click", () => { text.value = s; text.focus(); });
        return c;
      }));
      text.rows = 2; text.maxLength = 4000; text.required = true; text.value = ideasNow[0] || question;
      text.setAttribute("aria-label", "Your question in other words");
      stop.type = "button";
      stop.addEventListener("click", () => { f.remove(); b.hidden = false; if (more) more.hidden = false; b.focus(); });
      f.addEventListener("submit", (e) => { e.preventDefault(); if (busy) return; f.remove(); b.hidden = false; if (more) more.hidden = false; if (/word in it may be sent|before they are sent/.test(box.textContent)) agree(text.value.match(/[\p{L}\p{N}_-]+/gu) || []); ask(text.value); });
      text.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); f.requestSubmit(go); } });
      if (ideasNow.length) return show(ideasNow);
      text.focus();
      el("span", "Finding other ways to ask this", ideas, "working");
      show((await api("/v1/suggest", { question, web: web.checked, history: history(asked, at) }).catch(() => ({ suggestions: [] }))).suggestions);
    };
    b.addEventListener("click", open);
    if (more) { more.type = "button"; more.addEventListener("click", open); }
  }
  async function ask(question, online = web.checked) {
    if (busy || !question.trim()) return false;
    setBusy(true);
    const asked = who(), box = turnFor(question.trim(), asked);
    const status = el("p", "Sending", box, "working");
    down();
    const id = crypto.randomUUID(), stopper = new AbortController(), stopped = stopper.signal;
    let finished = false, given = null;
    stopNow = () => {  // everything here at once, so the next question can start without waiting for this one to unwind
      api(`/ui/stop/${id}`, null, { method: "POST" }).catch(() => {});  // the server ends its part; if it cannot, the answer is ignored
      stopper.abort();
      if (!finished) { past.push({ question: question.trim(), asked, stopped: true }); save(); showStopped(box, question); }
      finished = true;
      setBusy(false);
      onStop();
    };
    const watch = (async () => {
      while (!finished) {
        await new Promise((ok) => setTimeout(ok, 250));
        const t = await api(`/ui/trace/${id}`).catch(() => null);
        const now = t && t.steps.findLast((s) => s.state === "running");
        if (!finished && now) { status.textContent = doing(now); onSteps(t.steps, true); }
      }
    })();
    try {
      const out = await send(question.trim(), online, history(asked), { headers: { "X-Trace-Id": id }, signal: stopped }, namesOk);
      if (stopped.aborted) return true;
      showAnswer(box, given = out, question);
      past.push({ question: question.trim(), asked, out, web: online && !out.confirm }); save();
      rephrase(box, question.trim(), asked, past.length - 1, out.suggestions);
      if (out.confirm) confirmNames(box, question.trim(), out.confirm);
      offerWeb(box, out, question, online);
    } catch (err) {
      if (stopped.aborted) return true;
      box.replaceChildren(); box.classList.add("error");
      el("p", err.message, box);
      input.value = question; grow();  // nothing typed is lost
    }
    finished = true;
    down();
    await watch;
    const t = await api(`/ui/trace/${id}`).catch(() => null);
    if (stopped.aborted) return true;
    setBusy(false);
    if (t && given && (given.how = howFound(t.steps))) { box.querySelector("details ul").after(el("p", given.how)); box.querySelector("summary").textContent = checkedLine(new Set(given.sources.map((s) => s.doc_id)).size, given.web_sources?.length, given.how); save(); }
    if (t) onSteps(t.steps, false);
    return true;
  }

  past.forEach((p, i) => {
    const box = turnFor(p.question, p.asked);
    if (p.stopped) return showStopped(box, p.question);
    showAnswer(box, p.out, p.question);
    rephrase(box, p.question, p.asked, i);
    if (p.out.confirm && i === past.length - 1) confirmNames(box, p.question, p.out.confirm);
  });

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (busy) return;
    const question = input.value;
    input.value = ""; grow();
    ask(question);
  });
  const stop = () => { if (busy) stopNow(); };
  halt.addEventListener("click", () => { stop(); input.focus(); });
  input.addEventListener("input", grow);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
  });
  web.addEventListener("change", () => { form.querySelector(".notice").hidden = !web.checked; localStorage.setItem("web", web.checked ? "on" : ""); });
  web.checked = localStorage.getItem("web") === "on";
  form.querySelector(".notice").hidden = !web.checked;
  return {
    ask, stop, down, busy: () => busy, focus: () => input.focus(),
    clear() { if (busy) return; past = []; namesOk = []; save(); for (const t of log.querySelectorAll(".turn")) t.remove(); intro.hidden = false; input.focus(); },
    start(title, text, questions) {
      intro.replaceChildren();
      el("h1", title, intro);
      el("p", text, intro, "quiet");
      const grid = el("div", "", intro, "starters");
      for (const q of questions) {
        const b = el("button", q, grid);
        b.type = "button";
        b.addEventListener("click", () => ask(q));
      }
    },
  };
}

$("out").addEventListener("click", () => {
  const hint = sessionStorage.getItem("id_token");
  sessionStorage.clear();
  location.assign(`${issuer}/protocol/openid-connect/logout?` + new URLSearchParams({
    id_token_hint: hint, post_logout_redirect_uri: here }));
});

window.addEventListener("DOMContentLoaded", async () => {
  try {
    const config = await (await fetch("/ui/config")).json();
    issuer = config.issuer;
    if (!issuer) throw new Error("Sign-in is not set up. Start the app with deploy/start.sh.");
    const params = new URLSearchParams(location.search);
    if (params.has("code")) await finishSignIn(params);
    if (!sessionStorage.getItem("token")) return await signIn();
    const me = await api("/ui/me");
    mine = me.roles;
    for (const a of document.querySelectorAll(".insider")) a.hidden = !insider();
    $("who").textContent = me.person;
    $("roles").textContent = me.roles.join(", ") || "employee";
    $("out").hidden = false;
    $("adminlink").hidden = !me.roles.includes("admin");
    $("demolink").hidden = !me.roles.includes("admin") && !me.roles.includes("demo");
    standIn = config.external === "external-standin";
    startPages(me);
    for (const w of document.querySelectorAll(".composer .web")) w.hidden = !config.web;
  } catch (err) {
    toast(err.message);
  }
});
