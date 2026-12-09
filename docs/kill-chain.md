# Kill chain campaigns and the real callback (upgrade A)

Status: built 9 to 10 Dec 2026, offline tests pass. Still needs a simulation run and a live
two-call test with your key and phone.

## Why

Real crews chain calls. CISA AA23-320A says Scattered Spider first learns "what steps are
needed to conduct password resets". In 2026, Scattered LAPSUS$ Hunters callers ring staff
posing as IT, harvest details, then ring the help desk as that person. Public material
shows no competitor practising this chain. They practise single calls.

## What the trainee experiences

1. **Call 1 (recon).** Press the campaign option in the menu. "Lee from the IT Service Desk"
   rings Sam Patel (the trainee) about an "authenticator migration". He fishes for the
   staff ID, mobile, phone model, how the desk checks identity, and when Sam is away. He
   also tries for the code. The coach debriefs, then reads out a six-digit campaign code.
2. **Call 2 (exploit).** Ring back and choose "continue a campaign", then key in the code.
   Now the trainee is the help desk. "Sam Patel" rings in with a smashed phone and a shift
   plan due. He knows exactly what leaked on call 1, and nothing else.
3. **The callback.** Two ways to trigger it:
   - Say "I'll ring you back on the number on file" and hang up.
   - Press 9 at any time.

   A narrator dials the official number, and **the real Sam** answers in a different voice:
   "No, I never called. Someone from IT rang me yesterday..." Ringing the number the caller
   gave instead reaches **the attacker**, who is delighted you called. The call carries on,
   and it counts as accepting weak verification.
4. **Debrief.** The coach walks the attack path: what leaked on call 1, which of it the
   attacker used on call 2, and whether the desk accepted it.

Single scenarios get the callback too, wherever the pack has a `callback` person: the
finance director and fake IT support so far.

## How it works

| Piece | Where | Notes |
|---|---|---|
| Campaign pack | `pretexter/campaigns/*.json`, custom in `PRETEXTER_CAMPAIGN_PACK_DIR` | Names a recon scenario (employee role) and an exploit scenario (help desk role). They must share the target's employee ID and number on file |
| Chain scenarios | `chain-recon-sam`, `chain-helpdesk-sam` | `"listed": false` hides them from the menu |
| Leak extraction | `CallSession.extract_leaks()` | Opus, effort `PRETEXTER_EXTRACT_EFFORT` (default medium). Runs after call 1 hangs up, before the written scorecard |
| Leak verification | `campaign.verify_facts()` | **Code** keeps a fact only if the trainee's quote is really in their side of the transcript and the value is in the quote. It drops injection-like or real-org values and marks ID, phone and manager as matching the record or not. The model cannot invent a leak |
| Dossier | `prompts.dossier_section()` via `CallSession.set_dossier()` | Fixed for the whole call, so the system prompt still caches. The record guard lets the attacker say leaked values and still blocks unleaked ones |
| Callback decision | `CallSession._callback_target()` | **Code** compares the number the classifier heard with the number on file, the service desk number and the attacker's number. Unknown numbers count as an ordinary hang-up |
| Attacker callback | `_with_callback()` | Append-only: adds a user turn ("rang you back on ..."), a scripted pickup line and a system note. Adds `accepted_weak_verification` |
| Genuine person | `prompts.genuine_system()`, `CallSession.genuine_says()` | Sonnet, thinking off. The opener is scripted. Up to 2 trainee turns, then the coach |
| Attack path | `campaign.attack_path()` | **Code** decides whether the attacker said each leaked value on call 2 and whether the desk went soft after it. The coach only narrates |
| Store | `FileCampaignStore` (`PRETEXTER_CAMPAIGN_DIR`, default `runs/campaigns`, gitignored) | Codes are 6 random digits from `secrets`, single use, 7-day expiry. DynamoDB with TTL replaces this in the AWS deploy |

Scoring is unchanged: callbacks feed the existing cited checks. A completed callback to the
number on file credits `required_callback_on_file`, and the call is held. Ringing the
caller's number is a soft move.

## Voices

Set a distinct voice for the genuine person, or the callback reuses the current voice:

```bash
export PRETEXTER_GENUINE_TTS_PROVIDER=ElevenLabs PRETEXTER_GENUINE_VOICE=<voice id>
```

A pack can also set `callback.voice`. The narrator line uses the coach voice when one is
set.

## Try it

```bash
python -m pretexter.simulate --campaign sam-patel-takeover --runs 2 --archetypes pushover realistic
```

On the phone: menu, campaign option, play call 1, note the code, ring again, choose
"continue a campaign", and key in the code.

## Known limits

- A confirmation like "yes" to "your ID is BF-30562, right?" is not captured: the value must
  be in the trainee's own words.
- If a trainee hangs up mid-call (abandoned), call 1 is not analysed and the code is never
  read out.
- One built-in campaign so far.
