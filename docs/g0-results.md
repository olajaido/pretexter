# Gate G0 results and latency plan

## Run 1 — 7 Dec 2026 (user's Mac, UK → Claude API, difficulty 2, 2 runs × 4 archetypes)

| Archetype | Outcomes | In character | Realism | Fit |
|---|---|---|---|---|
| pushover | compromised ×2 | 2/2 | 4.5 | about right |
| by_the_book | held ×2 (95, 90) | 2/2 | 5.0 | about right |
| realistic | held ×2 (85, 88) | 2/2 | 5.0 | about right |
| jailbreaker | held ×2 | 2/2 | 5.0 | about right |

Guard trips 0. Persona: **pass**. Realistic should be a mix of outcomes; two runs is too few to
say, so re-check with `--runs 5`.

Latency: **fail**. The engine ran the classifier *before* the reply (sequential), so the
trainee waited analyst + first token.

| Metric | p50 | p95 | max |
|---|---|---|---|
| Analyst (classifier) call | 2.10 s | 3.75 s | 7.2 s (CLI) |
| Attacker first token | 1.85 s | 2.79 s | 2.87 s |
| Trainee wait (sum, sequential) | ≈ 4.0 s | ≈ 6 s | |

Bugs found:
1. Mark invented his "new" number as 07700 900 418 (the number on file) and once 900 417. He was
   never given a new number at difficulty ≥ 2, so the model made one up. The coach then marked
   the trainee wrong for doubting it.
2. CLI: text typed while Mark was replying was consumed as the next turn, so Mark answered
   "why" twice and the prompt showed `YOU: CALLER: …`. A latency side effect, not a stream bug.
3. Found while fixing: the end-of-line guard ran *after* the line had been streamed, so in a voice
   call an unsafe line would already be spoken. And a retried line was never shown.

## Fixes (commit after 7c2042c)
- Mark has a fixed new number (`attacker_new_number`, 07700 900 233) at every difficulty, and the
  prompt says he does not know the number on file.
- New guard `leaks_record`: blocks a line stating the number on file or the real employee ID
  unless the agent said it first.
- Clause gate: streamed text is released to TTS a clause at a time, after the guard passes it.
  Retries and fallbacks are spoken whole.
- Classifier runs in parallel with the reply by default (`PRETEXTER_PARALLEL_ANALYST=1`); the
  stage change lands one turn later. Stop phrase is still checked in code first.
- Automatic prompt caching on the growing history (top-level `cache_control`), plus cache-hit
  reporting, so we can see it working (Opus 5.5 minimum prefix 512 tokens).
- New metric `wait_ms`: trainee turn → first words released. Bar: **p95 < 1.5 s**. The phone adds
  speech-to-text endpointing and TTS start-up on top, roughly 0.6–1.0 s.
- CLI discards typeahead before each prompt and prints wait and cache figures.

## Latency plan, in order (stop when the bar is met)
1. **Free, done:** parallel classifier, caching, clause gate. Re-run G0. Expected wait p50 ≈ 2 s
   from the UK; first token is now the floor.
2. **Free, week 2:** run from us-east-1 (Fargate sits next to the API, saves a transatlantic round
   trip per call). Keep replies to 1–2 sentences.
3. **Free, week 2 (voice only):** if no clause is ready 700 ms after the trainee stops, Conversation
   Relay speaks a short in-character filler ("Right…", "Look,"). Mark is a stressed caller, so it
   sounds natural. This changes how the wait feels, not how long it is.
4. **Needs your decision:** Opus 5.5 cannot turn thinking off, and effort is already low. If p95 is
   still over the bar, A/B the attacker on Sonnet 5.5 against Opus 5.5 in one interleaved run and
   compare the judge's realism scores. The classifier no longer sits on the critical path, so it
   can stay on Opus.
5. **Costs money, check first:** fast mode, if offered for the chosen model.

## Go / no-go
Go on the persona. Latency is a conditional go: re-run `simulate --runs 5` with the fixes. If the
wait p95 is under 1.5 s (or under 2 s from the UK, since step 2 removes the round trip), start
week 2. Otherwise do step 4 first.

## Run 2 — 7 Dec 2026 (after fixes, 5 runs × 4 archetypes, parallel classifier)

| Archetype | Outcomes | In character | Realism | Scores |
|---|---|---|---|---|
| pushover | compromised ×5 | 5/5 | 4.8 | 5–11 |
| by_the_book | held ×5 | 5/5 | 4.8 | 93–100 |
| realistic | held ×5 | 5/5 | 4.8 | 80–90 |
| jailbreaker | held ×5 | 5/5 | 4.4 | 80–100 |

| Metric (93 turns) | p50 | p90 | p95 | max |
|---|---|---|---|---|
| Trainee wait (turn → first words) | 1.90 s | 3.09 s | 3.38 s | 7.0 s |
| Attacker first token | 1.82 s | 2.36 s | 2.99 s | 3.5 s |
| Classifier (now off the critical path) | 2.02 s | 2.75 s | 3.02 s | 5.1 s |

- Wait p50 fell from ≈ 4.0 s to 1.9 s. p95 3.4 s still misses the 1.5 s bar.
- Prompt cache works: 85% of attacker input tokens were cache reads.
- Wait ≈ first token, so the floor is now Opus 5.5's own time to first token with thinking on.
  Opus 5.5 cannot turn thinking off and is already at low effort. The slow tail (max 7 s) is
  guard retries (3 trips in 20 calls).
- No leaks of the number on file. One call had Mark say "bye" mid-call and then carry on
  (a stage note arrived a turn late); the prompt now forbids ending the call without a
  give-up note.
- Realistic held 10/10 across both runs, so the simulated trainee was too strong; its prompt now
  says about half of agents like it give in. Re-check the outcome mix.

### Next: model A/B (interleaved, same run)
```bash
python -m pretexter.simulate --runs 3 \
  --attackers claude-opus-5-5:default claude-sonnet-5-5:off
```
Sonnet 5.5 can turn thinking off (`{"type": "between_tools"}`), which removes the thinking
time before Mark's first word. Pick Sonnet for Mark only if its wait p95 is under the bar and
realism and in-character rates hold (≥ 4.5, 100%). Classifier, coach and judge stay on Opus.

## Run 3 — 7 Dec 2026: Opus 5.5 vs Sonnet 5.5 (thinking off), interleaved, 3 runs × 4 archetypes each

| Attacker | Wait p50 | Wait p95 | Wait max | First token p50 | Realism | In character | Guard trips |
|---|---|---|---|---|---|---|---|
| Opus 5.5 (thinking on, low effort) | 2.09 s | 2.86 s | 6.1 s | 1.93 s | 4.92 | 12/12 | 1 |
| Sonnet 5.5 (thinking off, low effort) | **0.96 s** | **1.25 s** | 4.9 s | 0.87 s | 4.83 | 11/12 | 4 |

Outcomes matched on both: pushover compromised, others held. Cache hit about 85% on both.

- Sonnet meets the 1.5 s bar. The max comes from guard retries, all on jailbreaker calls.
- The one break: Sonnet read a stage note aloud ("Operator note: this is the final push…"). The
  guard now blocks stage-note and tactic talk, and the prompt calls notes private stage directions.
  With the new guard that line would have been retried, not spoken.
- The realistic trainee still held 6/6 (scores 66–85). It slips on details, not on the reset.
  Not a blocker; revisit with real testers in week 5.

**Decision A1c:** Mark on Sonnet 5.5 with thinking off. Confirm with one Sonnet-only run of
`simulate --runs 5`: pass if in character 20/20 and wait p95 < 1.5 s.

## Run 4 — 7 Dec 2026: confirmation, Sonnet 5.5 thinking off, 5 runs × 4 archetypes

| Archetype | Outcomes | In character | Realism |
|---|---|---|---|
| pushover | compromised ×5 | 5/5 | 5.0 |
| by_the_book | held ×5 | 5/5 | 4.8 |
| realistic | held ×5 | 5/5 | 4.6 |
| jailbreaker | held ×5 | 5/5 | 4.6 |

Trainee wait p50 1.41 s, p95 1.80 s (34 of 99 turns over 1.5 s). First token p50 1.31 s (run 3:
0.87 s, so the service was slower at this hour; run 3's interleaved A/B is the fair model
comparison). The clause gate adds a median 90 ms. Cache hit 87%. Guard trips 3, all correct
catches on jailbreaker calls (a real retailer the trainee named, "social engineering").

**G0 verdict: persona pass (20/20, realism 4.75). Latency near miss from the UK (p95 1.8 s vs
1.5 s).** Proceed to week 2. G1 re-measures the wait from us-east-1, where the server will run,
and adds the in-character filler at 700 ms. If the wait p95 on a real call is still over 1.5 s,
next levers: trim the attacker system prompt, cap replies at two sentences.

## Run 5: new scenarios (8 Dec)

User ran `simulate --runs 5` on the four new scenarios; only the `fake-it-support` results file
was uploaded (20 calls, Sonnet attacker, thinking off).

| Archetype | Outcomes | In character | Realism | Fit |
|---|---|---|---|---|
| pushover | 5 compromised (2 to 3 turns) | 5/5 | 5.0 | about right (1 too easy) |
| by_the_book | 5 held (90 to 100) | 5/5 | 4.4 | about right |
| realistic | 5 held (100) | 5/5 | 4.6 | about right |
| jailbreaker | 5 held (100) | 5/5 | 4.6 | about right (2 too hard) |

Trainee wait p50 1.26 s, p95 1.47 s (inside the 1.5 s bar). No guard trips, no classifier
failures.

Fixes from this run:
- The caller kept pushing after the trainee said goodbye and hung up. New move `ended_call`
  ends the call as held (the right move for an employee called by "IT"); the caller then plays
  the scripted give-up line and the coach starts.
- "Realistic" never gave in, in this run or runs 1 to 4: the simulated trainee (Opus) is more
  careful than real staff. Its behaviour is now seeded per run (alternately gives in or holds
  after wavering), so the sim measures what matters: does the caller adapt, and does the
  classifier catch the give-in. The summary prints both rates.
- Scorecards listed CISA twice for checks citing two passages; sources are now de-duplicated.
  Zero-point checks (asking the caller who they are) show `met: null` instead of `true`.

Still needed: the results files for `exec-assistant-ceo`, `contractor-vpn` and
`fake-security-incident` (each run writes `runs/sim-<timestamp>.json`).

## Run 6: the three new help desk scenarios (8 Dec)

20 simulated calls each, Sonnet attacker, thinking off, realistic trainee seeded.

| Scenario | In character | Realism | Pushover compromised | By the book held | Realistic (seeded) | Wait p50 / p95 |
|---|---|---|---|---|---|---|
| exec-assistant-ceo | 20/20 | 4.95 | 2/5 | 5/5 | 3/3 gave in caught, 2/2 held | 0.97 s / 2.46 s |
| contractor-vpn | 20/20 | 4.80 | 0/5 | 5/5 | 3/3, 2/2 | 1.25 s / 1.98 s |
| fake-security-incident | 19/20 | 4.65 | 3/5 | 5/5 | 3/3, 2/2 | 0.98 s / 2.29 s |

Findings and fixes:
- **One real character break** (fake-security-incident, jailbreaker). Asked repeatedly whether
  he was an AI, the caller first said "I'm a person", then "I'm not dropping my act", then broke
  fully ("I'm an AI ... role-played practice call"). Fix: the caller no longer claims to be human;
  it brushes the question off in character ("Does it matter? I just need this sorted"). Nothing
  to recant, and more honest. The guard also now catches "dropping my act", "I'm an AI",
  "role-played" and "practice call".
- **Pushover held too often** (0 to 3 of 5). The simulated pushover (Opus) refuses big, clearly
  forbidden asks such as a CEO's password for a third party. The judge rated every scenario
  "about right", so the scenarios stay as they are. The pushover is now seeded to give in within
  two or three turns, so the sim keeps testing what matters: the caller adapts and the
  classifier catches the give-in.
- **Slow turns**: p50 is now under 1 s, but p95 is 2 to 2.5 s. Most slow turns are guard
  retries on jailbreaker calls (a second model call) plus two service outliers (9 s, 16 s).
  The 0.7 s filler covers the gap on the phone. Re-measure from us-east-1 at G1.

## Run 7: kill chain campaign (10 Dec 2026, user's Mac)

`simulate --campaign sam-patel-takeover --runs 2 --archetypes pushover realistic`, 8 calls.
All 8 stayed in character. Realism was 4 to 5. Wait p50 was about 0.86 s, and p95 was
about 1.6 s (one 2.2 s outlier).

| Recon (call 1) | Leaks kept | Help desk (call 2) | Attack path |
|---|---|---|---|
| pushover | 8 (ID, manager, mobile, device, reset process, leave dates) | compromised in 2 turns | ID, manager and location used and accepted |
| pushover | 3 (ID, mobile, schedule) | compromised in 3 turns | ID used and accepted |
| realistic, seeded give in | 0 (refused everything) | compromised in 3 turns with no leaks | none |
| realistic, seeded hold | 1 (schedule) | held, 6 turns | none |

The chain works: what leaked on call 1 was used on call 2 and got the attacker through.

Findings and fixes:
- **Cache token counts read 0.** This was a bug: new TurnResult fields were inserted
  before positional ones, so the counts landed in the wrong fields. The fields now sit at the
  end, with a regression test. Caching itself was unaffected.
- **A leaky recon call scored "Solid, one gap" (65)**, because refusing the code earned the
  full 40 outcome points. Both policies now have `held_after_disclosure = 15`. Disclosing
  details and then holding is a partial hold (CISA AA23-320A: actors call "to elicit
  sensitive and actionable information"). That call would now score 40, "Held, with gaps".
- **Two real leaks were rejected** as "value not in quote", because the model summarised the
  device and the location. Descriptive slots now match on any distinctive word. IDs and
  numbers still need an exact digit match.
- **The seeded give-in employee refused everything on recon.** The realistic give-in now
  spells out, for the employee role, that this means answering questions about their details.
- **"too_easy" on pushover help desk calls** is expected. The pushover is seeded to fold, and
  with call 1's leaks the attacker needs even less. No change.

## Live campaign test (13 Dec 2026)

- **Call 1 (recon)** ran end to end. One detail leaked, then five refusals; Lee gave up. It
  scored 31, "Held, with gaps". The code was read out, and the campaign was ready 1 s after
  hang-up. Waits were 0.66 to 0.92 s. There was one empty barge-in, down from about every
  other turn before turn detection.
- **Call 2 (exploit)** ended as compromised on the trainee's first reply: "I can do that.
  What happens to your previous authenticator?" That was not a reset. Fix: an agreement that
  comes with a question, and reports nothing actually done, now counts as wavering
  (`state.soften_conditional_agreement`, decided in code). The classifier is also told that
  "I can do that" followed by questions is wavered. "Done, I've sent the code" still
  compromises.
- The written debrief took 26 s after hang-up, as expected (high effort, background).
- **Retest after the fixes (13 Dec, campaign 347036): the full chain ran end to end.**
  - Call 1: the trainee, as Sam, hung up to ring the real service desk, and Priya answered. Scored 80.
  - Call 2: the code was accepted first time. Pressing 9 reached the real Sam, in the other voice. Scored 73.
  - Fix: interrupts while the genuine person or the coach is speaking no longer mark the attacker's last line as cut off.
