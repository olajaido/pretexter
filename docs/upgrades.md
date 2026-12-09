# Upgrade options before 25 Jan (research, 9 Dec 2026)

Status: proposal. Nothing here is built. Waiting on the user's choice.

## What the research says

**Attackers.** Help desk resets are still the main way in. Scattered LAPSUS$ Hunters now pays
callers $500 to $1,000 per call, recruits women to dodge the "typical attacker" profile, and
runs a two-step play: first call staff posing as IT to learn the reset process and harvest
details, then call the help desk as that employee
([The Hacker News, Feb 2026](https://thehackernews.com/2026/02/slh-offers-5001000-per-call-to-recruit.html);
CISA AA23-320A: "first learn what steps are needed to conduct password resets").

**Competitors.** Two-way AI vishing calls, help desk pretexts and consented executive voice
clones are now table stakes. Cimento, Mirage and Breacher.ai all do some of these; KnowBe4
still uses one-way text-to-speech
([comparison](https://cimento.ai/articles/best-vishing-simulation-tools)). None of them, from
public material, does any of these three:
1. Chains calls the way real crews do, reusing what one person leaked against the next person.
2. Lets the trainee actually verify mid-call (a real callback reaching the genuine employee).
3. Shows the attacker's side live, so a trainee or a judge can watch the con happen.

That gap, plus our cited, code-computed scoring, is the innovation story.

**Twilio, Nov 2026.** Smart turn detection, HD audio, ElevenLabs v4 Turbo voices, more
mid-call config changes, STT failover
([press release](https://www.twilio.com/en-us/press/releases/twilio-unveils-voice-ai-capabilities-for-businesses-to-deploy-na)).
We already use mid-call voice switching and keypad input; the upgrades below lean on both.

## Ranked upgrades

| # | Upgrade | What judges see | Effort | Risk |
|---|---|---|---|---|
| 1 | **Kill chain campaign + real callback** | Call 1: fake IT phones an employee and harvests details. Call 2: Mark phones the help desk armed with exactly what leaked ("my ID is BF-30562, Gareth approved it"). If the desk agent says "I'll call you back on the number on file", the line goes to hold and the genuine employee answers in a different voice: "What? I never called you." Debrief draws the attack path across both calls. | ~8 days | Medium: needs a campaign store and fact extraction; reuses both trainee roles we already have |
| 2 | **Live attacker's-eye dashboard** | A web page during the call: Mark's dossier, current tactic, what the trainee has leaked, each turn's label, score building live. Ideal for the video. | ~3 to 4 days | Low; the web scorecard was already planned |
| 3 | **Adaptive trainee memory + manager view** | Pretexter remembers each trainee's weak spots (falls for authority, leaks IDs) and the next call targets them; a manager page shows progress across the team. | ~5 days | Medium; needs identity per trainee |
| 4 | **Hint key** | Press 0 mid-call: the coach's voice gives a 5-second hint, then Mark resumes. | ~1 day | Low |
| 5 | **Consented executive voice clone** | The "CEO" sounds like a real, consenting person. | ~2 days + consent flow | High: ethics, and competitors already do it |

## Recommendation

Upgrade 1. It is the most "intelligent" feature (an attacker that learns from you, across
calls), it mirrors the real Scattered Spider playbook, no competitor shows it, and the
callback reveal is a memorable 20 seconds of video. If time allows after it, add 2 for the
demo and 4 as a cheap extra.

## What still has to happen regardless (~6 days)

AWS deploy (Terraform, pipeline, latency check from us-east-1), a judge-reachable US number
and page, README and architecture diagram, and the video.

## Timeline if we take upgrade 1

- 10 to 19 Dec: kill chain and callback (campaign store, leaked-fact extraction, attacker
  dossier, hold and persona switch, chained debrief), with sims and a live call.
- 20 Dec to 3 Jan: AWS deploy (lighter over the holiday).
- 4 to 10 Jan: dashboard (upgrade 2) if on track; tester calls.
- 11 to 17 Jan: harden, freeze. 18 to 24 Jan: video and submission.
