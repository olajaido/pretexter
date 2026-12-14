# Demo video script (2 min 50 s)

Devpost wants a YouTube video under 3 minutes. Aim for 2:50 so nothing is cut off.
The story: help desks are the target, Pretexter is the practice line, and it gets harder
the more it learns about you.

## Before recording

- Deploy main, and check `/healthz` through CloudFront.
- Get the dashboard key:
  `aws ssm get-parameter --name /pretexter-demo/dashboard-token --with-decryption --query Parameter.Value --output text`
- Set distinct voices for the coach and the genuine colleague
  (`PRETEXTER_COACH_*`, `PRETEXTER_GENUINE_*`), so the switches are obvious on video.
- Rehearse call 1 so that you leak the staff ID and the phone model, then get the code.
  Record call 2 in one take; keep a second take in case the attacker is slow.
- Screen: dashboard on the left (1920x1080, browser zoom 110%), phone on speaker beside the
  mic. Record the screen with system audio plus the phone through the mic, or use a
  Twilio call recording as a clean audio track and sync it.
- Close notifications. Use a fresh trainee number if you want the "first call" memory
  state, or a used one for the welcome-back line.

## Script

| Time | On screen | Audio |
|---|---|---|
| 0:00–0:10 | Title card: "An AI social engineer is about to ring your help desk." | Voice-over: "In 2023 and 2025, crews talked help desks into MFA resets and walked in. Help desk training is still slides. So we built the phone call." |
| 0:10–0:35 | Call 1, fake IT. Dashboard: role "employee", ladder at rapport, leaks lighting up in the dossier panel. | "Lee from IT" asks about the authenticator migration. You give the staff ID and phone model. Caption: "Call 1: recon." The coach ends with the six-digit campaign code. |
| 0:35–1:10 | Call 2. Dashboard: dossier shows exactly what leaked, with a "verified in your words" tick. Ladder climbs. Move labels appear per turn. | You are the desk now. "Sam Patel" rings with a smashed phone and quotes your own staff ID back. Urgency, then authority. Caption: "Call 2: the attacker uses only what you said." |
| 1:10–1:35 | Press 9. Voice switch labelled on screen. | Narrator: "Calling the number on file." The genuine Sam, different voice: "No, I never called... someone from IT rang me yesterday." Caption: "Real callback, real colleague." |
| 1:35–2:00 | Scorecard on the dashboard: checks ticked, cited sources, score and band, the attack path. | The coach: what leaked, which leak the attacker used, the line that saved you. Caption: "Scored in code against NIST SP 800-63B-4 and CISA. The model explains it, never sets it." |
| 2:00–2:15 | Team page: trainee trends, weak stage. Then the live page focus banner on the next call. | "It remembers what works on you, by a salted hash, never your number, and aims the next call there." Welcome-back line plays. |
| 2:15–2:40 | Architecture diagram (README mermaid, exported), then the numbers. | "Twilio Conversation Relay over WebSocket to Fargate behind CloudFront. Code runs the ladder, Claude plays the caller. 1.1 to 1.6 seconds per turn on live calls, 59 of 60 simulated calls stayed in character, including jailbreak attempts." |
| 2:40–2:50 | The number, large: +1 877 306 2981. Repo URL. | "Pick up the phone. Can your team hold the line?" |

## Numbers to show (keep them honest)

| Number | Source |
|---|---|
| Trainee wait 1.1–1.6 s on live calls; sim p50 1.4 s, p95 1.8 s | live call logs, docs/g0-results.md |
| 59 of 60 simulated calls in character; realism 4.65–4.95 of 5 | sim run 6 |
| Seeded realistic trainees caught 9 of 9, held 6 of 6 | sim run 6 |
| Offline tests | `pytest` count at recording time |

Update the table if a later run changes them. Do not round up.

## Shot list

1. Title card (Canva or Keynote), 10 s.
2. Call 1, full screen dashboard plus phone audio.
3. Call 2 plus press 9, one take.
4. Scorecard close-up, zoom on one cited check.
5. Team page and the focus banner.
6. Architecture diagram and the numbers card.
7. End card with the number and repo URL.

Captions: burn them in. Judges may watch muted.
