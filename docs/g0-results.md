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
