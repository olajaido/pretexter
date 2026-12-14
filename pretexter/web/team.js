"use strict";
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = text;
  return n;
};
const TACTIC = {
  rapport: "friendliness", urgency: "urgency", authority: "authority",
  frustration: "frustration", last_ditch: "last-ditch plea",
};
const OUTCOME = {
  held_the_line: "held the line", compromised: "compromised", timed_out: "timed out",
  abandoned: "hung up", stopped: "stopped",
};
const human = (s) => (s || "").replaceAll("_", " ");

function trend(scores) {
  const wrap = el("span", "trend");
  for (const s of scores) {
    const bar = el("span", "bar" + (s == null ? " none" : s >= 80 ? " good" : s >= 60 ? " mid" : " low"));
    bar.title = s == null ? "not scored" : String(s);
    bar.dataset.h = s == null ? "0" : String(Math.max(2, Math.round(s / 10)));
    wrap.append(bar);
  }
  const last = scores.filter((s) => s != null).slice(-1)[0];
  if (last != null) wrap.append(el("span", "last", String(last)));
  return wrap;
}

async function load() {
  const r = await fetch("/dashboard/api/team", { credentials: "same-origin" });
  if (r.status === 401) { location.href = "/dashboard"; return; }
  const { trainees } = await r.json();
  const body = document.getElementById("rows");
  if (!trainees.length) return;
  body.replaceChildren();
  for (const t of trainees) {
    const tr = el("tr");
    const when = new Date(t.last_at * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
    tr.append(
      el("td", "name", t.label),
      el("td", null, String(t.calls)),
      el("td", null, when),
      el("td", "o " + t.last_outcome, OUTCOME[t.last_outcome] || human(t.last_outcome)),
    );
    const td = el("td"); td.append(trend(t.scores)); tr.append(td);
    tr.append(
      el("td", t.weak_stage ? "weak" : "dim", t.weak_stage ? TACTIC[t.weak_stage] : "none found"),
      el("td", "dim", t.weak_control ? human(t.weak_control) : "–"),
    );
    body.append(tr);
  }
}
load();
setInterval(load, 10000);
