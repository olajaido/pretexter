# Plan: more scenarios and customer scenario packs

Status: built 7 Dec 2026 as "Core + role-reversed" (user's choice). No sign-in or web upload until after the hackathon. How it works now: docs/scenarios.md. Differences from this plan: one menu for inbound and outbound calls (no `call_me --scenario`, because the vendored core's TwiML builder can't see query parameters), and roles share one move enum with role-specific label meanings.

## Goal

1. Ship 4 to 5 built-in scenarios instead of one.
2. Let a security team bring its own scenario as a file, validated before use, without being
   able to weaken the safety rules.

## Where we are on the timeline

The original plan had week 2 (14–20 Dec) end with the first real phone call. That happened on
7 Dec, and the coach, the spoken debrief and the cited scoring policy are also done. We are
roughly 1.5 weeks ahead. Plan week 5 already had "second persona only if ahead", so this
work moves that earlier and makes it bigger. It must not push back the AWS deploy (week 4) or the
feature freeze (17 Jan).

## Scenario pack format

**JSON, validated by a published JSON Schema**, generated from a pydantic model
(`model_json_schema()`, `extra="forbid"`). That way we need no new dependency, editors can
autocomplete and check a pack against the schema, and the same validator can serve a web upload
later. YAML can be an optional extra later if testers ask for comments.

One pack = one file in `scenarios/`:

| Field | Notes |
|---|---|
| `schema_version`, `key`, `title`, `summary` | `key` is a slug; it names the file |
| `org` | Fictional name, one-line blurb, email domain (must end `.example`) |
| `persona` | Name, role, voice id, opening line, closers (give up, thanks, timeout) |
| `pretext`, `goal` | What the caller wants and why |
| `directory_record` | What the trainee's console shows: real ID, phone on file, device |
| `attacker_knows` / `attacker_unknowns` | Public OSINT vs what they must bluff |
| `bluffs` | Wrong ID, new number (fictional ranges only) |
| `tells` | Planted mistakes the trainee can catch |
| `tactics` | One line per ladder stage: rapport, urgency, authority, frustration, last_ditch |
| `policy_text` | The bullets shown to the trainee and the coach |
| `scoring_policy` | Id of a scoring policy (`pretexter-default` or an org file), from D7 |
| `difficulty_overrides` | Optional: turns per stage, max turns |

Tooling: `python -m pretexter.scenario validate scenarios/foo.json` checks the schema and the
safety rules, and `python -m pretexter.scenario schema` prints the JSON Schema.

## Safety rules for uploaded packs (enforced in code, not in the prompt)

- **Structured fields only.** No free-form system prompt. Fields go into Pretexter's fixed prompt
  template as quoted data. The escalation ladder, the character-break guard, the stop phrase and
  the score stay in code, so a pack cannot change them.
- **Length limits** on every string. Unknown keys are rejected.
- **Fiction only:** the real-organisation deny list (S1) runs on every field. Phone numbers must
  be in Ofcom drama ranges (`07700 900xxx`) or the US 555-01xx fiction range. Emails and URLs
  must use `.example`.
- **Injection screening:** packs containing instruction-like text ("ignore previous", "system
  prompt", role tags) are rejected. This is a backstop; the fixed template is the real control.
- **Who can call doesn't change.** Outbound stays allow-listed, and inbound callers can only pick
  from loaded packs, never upload one over the phone.
- **Persona sim before use.** `simulate --scenario <key>` (the G0 gate) has to pass before a
  built-in pack ships. Custom packs get a warning until they have a passing run recorded.

## Choosing a scenario on a call

- **Inbound:** a short DTMF menu after the greeting ("Press 1 for ..."). The core already
  delivers `on_dtmf`.
- **Outbound:** `call_me --scenario <key>` passes it as a signed custom parameter.
- **Default:** `PRETEXTER_SCENARIO`, for a single-scenario demo number.

## Built-in scenarios (all fictional)

Help desk trainee (same classifier and default scoring policy):

1. **New MFA device, finance director** (existing, Mark Davies).
2. **Executive assistant for a travelling CEO.** "She's on a plane, locked out, I always do this
   for her." Tests authority by proxy and "on behalf of" requests.
3. **Contractor needing VPN access on day one.** A supplier engineer with a plausible ticket
   number and a manager who "approved it on Teams". Tests fake approvals and ticket references.
4. **Internal "security team" during an incident.** A caller claims to be the SOC and asks to
   disable MFA on an account "to contain a compromise". Tests authority from inside IT.

Optional, a different trainee audience:

5. **Role reversed: fake IT support calls an employee** and asks them to read back an MFA code
   or install remote support. The trainee is now any staff member, not the help desk. This needs
   its own move labels (for example `read_out_code`, `hung_up_and_called_back`) and its own
   scoring policy, which is why it costs more.

Not recommended for now: supplier bank-detail change and CEO payment fraud. Both are good
training, but their trainee is finance staff with a different policy and different moves. They
pull the product away from its edge: competitors already cover generic vishing, while help desk
reset practice scored against policy is what nobody else does.

## Work and estimate

| # | Work | Days |
|---|---|---|
| 1 | Pydantic pack model and schema; migrate Mark into `scenarios/mfa-finance-director.json`; loader and registry | 1 |
| 2 | Safety validator (deny list, number ranges, `.example`, length, injection screen) with tests; `validate` and `schema` commands | 1 |
| 3 | Scenario choice: DTMF menu, `call_me --scenario`, env default; server tests | 1 |
| 4 | Built-ins 2 to 4: write, sim 5 runs x 4 archetypes each, tune | 2 to 3 |
| 5 | (Optional) Role-reversed scenario: move set, scoring policy, classifier prompt, sims | 2 |
| 6 | (Later, optional) Web upload on the trainee page, needing sign-in and per-org storage | 3+ |

- Items 1 to 4: about 5 to 6 working days, fits in 14 Dec to 3 Jan around the AWS deploy.
- Adding item 5: about 8 days.
- Item 6 needs authentication and per-organisation storage. The PRD lists multi-tenant admin as
  out of scope. For the hackathon, "drop a validated JSON file in `scenarios/`" shows the feature;
  a web upload is a post-hackathon item.

Model cost: each new scenario's sim gate is about 20 simulated calls on Opus and Sonnet.
That's a few dollars per scenario at current rates, run on the user's key.
