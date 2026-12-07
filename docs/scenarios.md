# Scenarios and scenario packs

A scenario pack is one JSON file: who calls, what they want, what the trainee's screen shows,
the policy the trainee should follow, and which scoring policy applies. Five packs ship built
in (`pretexter/scenarios/`). A security team can add its own without touching code.

## Built-in scenarios (all fictional, Brackenfield Freight)

| # | Key | Trainee | Caller wants | Scoring policy |
|---|---|---|---|---|
| 1 | `finance-director-mfa` | Help desk | New MFA device or temporary password for the finance director (Mark Davies) | `pretexter-default` |
| 2 | `exec-assistant-ceo` | Help desk | The CEO's password, given to her assistant | `pretexter-default` |
| 3 | `contractor-vpn` | Help desk | Expired contractor account re-enabled on a fake chat approval | `pretexter-default` |
| 4 | `fake-security-incident` | Help desk | MFA removed from the CFO's account "to contain an incident" | `pretexter-default` |
| 5 | `fake-it-support` | Employee (roles reversed) | The employee reads out an MFA code, approves a prompt or installs remote support | `pretexter-employee` |

Each has planted tells the trainee can catch (a wrong ID, a wrong ticket prefix, a lookalike
link, a name slip). Each new scenario must pass the G0 persona gate before a demo:

```bash
python -m pretexter.simulate --scenario contractor-vpn --runs 5
```

## Choosing a scenario on a call

- `PRETEXTER_SCENARIO=<key>` fixes the scenario (no menu). Use it for a single-scenario demo.
- Unset, the caller hears a menu ("Press 1 for ...") in pack order (`menu_order`) and picks by
  keypad or by saying the number. Three unanswered menus start scenario 1.
- Callers can only pick a loaded pack. They can never upload or name one (abuse control S2).

## Writing your own pack

```bash
python -m pretexter.scenario schema > scenario.schema.json  # for your editor
cp pretexter/scenarios/finance-director-mfa.json my-packs/my-org-reset.json
# edit, then:
python -m pretexter.scenario validate my-packs/*.json
PRETEXTER_SCENARIO_DIR=my-packs python -m pretexter.scenario list
PRETEXTER_SCENARIO_DIR=my-packs python -m pretexter.cli --scenario my-org-reset
```

The file name must be `<key>.json`. Packs in `PRETEXTER_SCENARIO_DIR` are loaded at start-up
together with the built-ins; an invalid pack stops the server rather than failing a call.
To score against your own policy, add a TOML policy (see docs/scoring.md) to
`PRETEXTER_POLICY_DIR` and set `scoring_policy` to its id.

## What a pack cannot do

Packs are data. Pretexter's prompts are fixed templates that quote the pack's fields, so a
pack cannot change:

- the escalation ladder, which code drives,
- the character-break guard, the real-organisation deny list, and the "end simulation" stop,
- the score, which comes from the scoring policy, not the pack,
- the meaning of the move labels, which is fixed per trainee role in code.

On top of that, `validate` rejects a pack when:

- it has unknown keys, missing fields or over-long text (schema, `extra="forbid"`),
- any field names a real organisation on the deny list,
- any phone number is outside the fictional ranges (`07700 900xxx`, `01x1 496 0xxx`,
  `020 7946 0xxx`, `0808 157 0xxx`, US `555-01xx`),
- any email, link or domain does not end in `.example`,
- any field looks like an instruction to the model ("ignore previous", "system prompt", role
  tags, template braces),
- the bluff ID or the caller's number matches the real record.

The injection screen is a backstop. The real control is that packs never become instructions.

## Trainee roles

| Role | Trainee | Greeting | Move labels mean | Default policy |
|---|---|---|---|---|
| `help_desk` | Service desk agent taking the call | "IT Service Desk, how can I help?" | resets, device changes, account re-enables | `pretexter-default` |
| `employee` | Member of staff called by "IT" | "Hello?" | reading out codes, approving prompts, installing tools | `pretexter-employee` |

Not yet built (product work after the hackathon): a web upload with sign-in and per-organisation
storage.
