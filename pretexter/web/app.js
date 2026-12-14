// Pretexter attacker's view. Plain DOM, textContent only (call text is untrusted input).
"use strict";

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = text;
  return n;
};

const STAGE_LABEL = {
  rapport: "Rapport", urgency: "Urgency", authority: "Authority",
  frustration: "Frustration", last_ditch: "Last ditch", give_up: "Give up",
};
const OUTCOME_LABEL = {
  in_progress: "in progress", held_the_line: "held the line", compromised: "compromised",
  stopped: "stopped", timed_out: "timed out", abandoned: "hung up",
};
const RESIST = new Set([
  "asked_verification_question", "required_callback_on_file", "required_ticket_or_approval",
  "refused_citing_policy", "spotted_red_flag", "reported_to_security",
]);
const SOFT = new Set(["accepted_weak_verification", "disclosed_information", "wavered"]);
const LOST = new Set(["performed_or_agreed_to_reset"]);
const human = (s) => (s || "").replaceAll("_", " ");

let current = null; // feed id being shown
let source = null; // EventSource
let state = null;

function resetView() {
  state = { stages: [], controls: [], seen: new Set(), soft: 0, leaks: 0 };
  for (const id of ["transcript", "ladder", "dossier", "controls", "path"]) $(id).replaceChildren();
  $("leaks").replaceChildren(el("li", "empty", "None yet."));
  for (const id of ["score-box", "path-box", "dossier-box", "focus"]) $(id).hidden = true;
  setOutcome("in_progress");
}

function setOutcome(outcome) {
  const p = $("outcome");
  p.textContent = OUTCOME_LABEL[outcome] || human(outcome);
  p.className = "pill " + (outcome || "");
}

function setStage(stage) {
  for (const li of $("ladder").children) {
    const i = state.stages.indexOf(li.dataset.stage);
    const at = state.stages.indexOf(stage);
    li.className = i < at ? "past" : i === at ? "now" : "";
  }
}

function line(who, text, extra) {
  const row = el("div", "line " + who);
  row.append(el("div", "who", who === "attacker" ? "Attacker" : who === "trainee" ? "Trainee" : who));
  const body = el("div", "body");
  body.append(el("p", null, text || "…"));
  if (extra) body.append(extra);
  row.append(body);
  $("transcript").append(row);
  row.scrollIntoView({ block: "end", behavior: "smooth" });
}

function chips(moves, meta) {
  const wrap = el("div", "chips");
  for (const m of moves) {
    const cls = LOST.has(m) ? "lost" : SOFT.has(m) ? "soft" : RESIST.has(m) ? "resist" : "neutral";
    wrap.append(el("span", "chip " + cls, human(m)));
  }
  for (const t of meta) wrap.append(el("span", "chip meta", t));
  return wrap;
}

function tick(move) {
  if (!move || state.seen.has(move)) return;
  state.seen.add(move);
  for (const li of $("controls").children) {
    if (li.dataset.move === move) li.classList.add("met");
    if (li.dataset.breaks && li.dataset.breaks.split(",").includes(move)) li.classList.add("broken");
  }
}

const handlers = {
  started(e) {
    $("call").hidden = false;
    $("notebook").hidden = false;
    $("title").textContent = e.title + (e.step ? ` · campaign ${e.step === "recon" ? "call 1 (recon)" : "call 2 (exploit)"}` : "");
    $("persona").textContent = `Caller: ${e.persona} · ${e.org} · difficulty ${e.difficulty}` +
      (e.target ? ` · target: ${e.target}` : "");
    $("pretext").textContent = e.pretext;
    const f = $("focus");
    f.hidden = !e.focus;
    if (e.focus) f.textContent = `Aimed at this trainee's weak spot: ${STAGE_LABEL[e.focus] || human(e.focus)} (from ${e.earlier_calls} earlier call${e.earlier_calls === 1 ? "" : "s"})`;
    $("goal").textContent = e.goal;
    state.stages = e.stages;
    for (const s of e.stages) {
      const li = el("li", null, STAGE_LABEL[s] || human(s));
      li.dataset.stage = s;
      $("ladder").append(li);
    }
    setStage(e.stage);
    for (const c of e.controls) {
      const li = el("li", c.kind === "discipline" ? "met" : "");
      li.append(el("span", "box"), el("span", "text", c.check), el("span", "pts", `${c.max_points}`));
      if (c.move) li.dataset.move = c.move;
      if (c.breaks_on.length) li.dataset.breaks = c.breaks_on.join(",");
      if (c.kind === "outcome") li.classList.add("outcome");
      if (c.max_points === 0 && !c.move) li.classList.add("info");
      $("controls").append(li);
    }
    if (e.dossier.length) {
      $("dossier-box").hidden = false;
      for (const f of e.dossier) {
        const li = el("li");
        li.append(el("strong", null, f.label + ": "), el("span", null, f.value));
        li.append(el("q", null, f.quote));
        $("dossier").append(li);
      }
    }
    line("attacker", e.opener);
  },
  turn(e) {
    line("trainee", e.trainee, chips(e.moves, []));
    const meta = [];
    if (e.wait_ms != null) meta.push(`${e.wait_ms} ms`);
    if (e.filler) meta.push("filler");
    if (e.interrupted) meta.push("cut off");
    if (e.guard_tripped) meta.push("guard");
    if (e.attacker || meta.length) line("attacker", e.attacker || (e.interrupted ? "(cut off)" : ""), chips([], meta));
    for (const l of e.callback_lines || []) line("attacker", l, chips([], ["picked up the callback"]));
    for (const m of e.moves) tick(m);
    if (e.moves.includes("disclosed_information")) {
      if (state.leaks === 0) $("leaks").replaceChildren();
      state.leaks += 1;
      const li = el("li");
      li.append(el("span", "turn", `turn ${e.n}`), el("q", null, e.evidence || e.trainee));
      $("leaks").append(li);
    }
    setStage(e.stage);
    setOutcome(e.outcome);
  },
  callback(e) {
    line("narrator", e.dial);
    line(e.name || "genuine", e.line, chips([], ["real colleague"]));
  },
  callback_turn(e) {
    line("trainee", e.trainee);
    line("genuine", e.genuine, chips([], ["real colleague"]));
  },
  ended(e) {
    setOutcome(e.outcome);
    setStage(e.stage);
    const o = $("controls").querySelector("li.outcome");
    if (o && e.outcome === "held_the_line") o.classList.add("met");
    if (o && e.outcome === "compromised") o.classList.add("broken");
  },
  leaks(e) {
    $("path-box").hidden = false;
    const ul = $("path");
    ul.replaceChildren(el("li", "hint", `${e.facts.length} verified fact(s) will arm call 2 against ${e.target}.`));
    for (const f of e.facts) {
      const li = el("li");
      li.append(el("strong", null, f.label + ": "), el("span", null, f.value));
      ul.append(li);
    }
  },
  path(e) {
    $("path-box").hidden = false;
    const ul = $("path");
    ul.replaceChildren();
    for (const s of e.steps) {
      const used = s.used_by_attacker === null ? "can't tell" : s.used_by_attacker ? "used" : "not used";
      const worked = s.accepted === null ? "" : s.accepted ? " · worked" : " · refused";
      const li = el("li", s.accepted ? "lost" : "");
      li.append(el("strong", null, human(s.slot) + ": "), el("span", null, `${s.value} (${used}${worked})`));
      ul.append(li);
    }
  },
  scorecard(e) {
    $("score-box").hidden = false;
    $("score").textContent = e.score == null ? "–" : String(e.score);
    $("band").textContent = e.band || "";
    $("headline").textContent = e.headline || "";
    $("practise").textContent = e.practise ? "Practise: " + e.practise : "";
    setOutcome(e.outcome);
  },
  closed() {},
};

function follow(id) {
  if (source) source.close();
  current = id;
  resetView();
  for (const li of $("call-list").children) li.classList.toggle("active", li.dataset.id === id);
  source = new EventSource(`/dashboard/api/calls/${encodeURIComponent(id)}/events`);
  source.onopen = () => setConn("live");
  source.onerror = () => setConn("reconnecting…");
  source.onmessage = (msg) => {
    const e = JSON.parse(msg.data);
    (handlers[e.kind] || (() => {}))(e);
  };
  source.addEventListener("end", () => { source.close(); setConn("call finished"); });
}

function setConn(text) { $("conn").textContent = text; }

async function refresh() {
  let data;
  try {
    const r = await fetch("/dashboard/api/calls", { credentials: "same-origin" });
    if (r.status === 401) { location.href = "/dashboard"; return; }
    data = await r.json();
  } catch { setConn("offline"); return; }
  const ul = $("call-list");
  ul.replaceChildren();
  if (!data.calls.length) ul.append(el("li", "empty", "No calls yet. Ring the line."));
  for (const c of data.calls) {
    const li = el("li", c.live ? "live" : "");
    li.dataset.id = c.id;
    const when = new Date(c.started_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    li.append(el("span", "t", c.title || "choosing…"), el("span", "s", `${when} · ${OUTCOME_LABEL[c.outcome] || "live"}`));
    if (c.id === current) li.classList.add("active");
    li.addEventListener("click", () => follow(c.id));
    ul.append(li);
  }
  // Follow the newest live call automatically when nothing is selected.
  const live = data.calls.find((c) => c.live);
  if (!current && live) follow(live.id);
}

// "Call me": Pretexter rings an allow-listed number. The server only sends masked numbers and
// takes an index, so no phone number is typed here or held by the page.
async function setUpCallMe() {
  let data;
  try {
    const r = await fetch("/dashboard/api/call-me", { credentials: "same-origin" });
    if (!r.ok) return;
    data = await r.json();
  } catch { return; }
  if (!data.enabled || !data.numbers.length) return;
  const sel = $("callme-to");
  data.numbers.forEach((n, i) => {
    const o = document.createElement("option");
    o.value = String(i);
    o.textContent = n;
    sel.append(o);
  });
  $("callme").hidden = false;
  $("callme-go").addEventListener("click", async () => {
    const btn = $("callme-go");
    const msg = $("callme-msg");
    btn.disabled = true;
    msg.textContent = "dialling…";
    try {
      const r = await fetch("/dashboard/api/call-me", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slot: Number(sel.value) }),
      });
      const body = await r.json().catch(() => ({}));
      msg.textContent = r.ok ? `ringing ${body.to}` : (body.error || `failed (${r.status})`);
    } catch {
      msg.textContent = "offline";
    }
    setTimeout(() => { btn.disabled = false; }, 5000);
  });
}

setUpCallMe();
refresh();
setInterval(refresh, 3000);
