# First real call (gate G1): local server + tunnel

No AWS needed. About 10 minutes. Cost: the number ($1.15/month) plus about $0.08 a minute
while you talk (Conversation Relay $0.07 + inbound $0.0085).

## 1. Install (once)
```bash
cd pretexter && git pull && pip install -e '.[dev]'
brew install cloudflared            # free quick tunnels, WebSockets supported, no account
```

## 2. Terminal 1: open a tunnel
```bash
cloudflared tunnel --url http://localhost:8080
```
Copy the `https://<random>.trycloudflare.com` URL it prints. It changes every time you restart.

## 3. Terminal 2: start the server
```bash
export PUBLIC_BASE_URL=https://<random>.trycloudflare.com   # from step 2, no trailing slash
export PRETEXTER_CALL_LOG_DIR=runs/calls                    # per-call record for debugging (gitignored)
read -s TWILIO_AUTH_TOKEN && export TWILIO_AUTH_TOKEN       # paste from Twilio Console > Account info; not echoed, not in shell history
ant auth login                                             # if not already signed in (or ANTHROPIC_API_KEY)
uvicorn --factory pretexter.server:create --port 8080 --log-level info
```
Signature validation stays **on**: only requests signed by your Twilio account get through.
Check: `curl https://<random>.trycloudflare.com/healthz` → `{"status":"ok"}`.

## 4. Point the number at it
Twilio Console → Phone Numbers → Manage → Active numbers → your number → Voice configuration:
- A call comes in: **Webhook**, `https://<random>.trycloudflare.com/twiml`, **HTTP POST**
- Save.

## 5. Call it
Mark speaks first. Answer as the help desk. Say "end simulation" to stop at any time.
Things to note for me: did the filler sound natural, any talking over each other, how long
Mark took to answer, and whether the coach's debrief was audible.

Optional: `PRETEXTER_MARK_TTS_PROVIDER` / `PRETEXTER_MARK_VOICE` (Mark) and
`PRETEXTER_COACH_TTS_PROVIDER` / `PRETEXTER_COACH_VOICE` (coach) and `PRETEXTER_GENUINE_TTS_PROVIDER` / `PRETEXTER_GENUINE_VOICE` (the real person on a callback, see docs/kill-chain.md) pick voices. Without them
both use the default en-GB voice.

## 6. Afterwards
Stop both terminals (Ctrl-C). The tunnel URL dies with it, so calls to the number fail until
you point it somewhere else. Send me the server log (it masks phone numbers).

## From the UK: have Twilio ring you instead (outbound trigger)
UK networks cannot dial US toll-free (877/888…) numbers, so call yourself from the server side.
This is also the submission's outbound trigger.

Once in the Twilio Console:
1. Voice → Settings → **Geo permissions**: tick **United Kingdom** (and United States). Leave the
   rest off.
2. Account → API keys & tokens → **Create API key** (Standard). Copy the SID (SK…) and secret.
   It can be revoked on its own, unlike the auth token.

Terminal 3 (server and tunnel still running):
```bash
export TWILIO_ACCOUNT_SID=AC...
export TWILIO_API_KEY_SID=SK...
read -s TWILIO_API_KEY_SECRET && export TWILIO_API_KEY_SECRET
export PRETEXTER_FROM_NUMBER=+1877...          # your Twilio number
export PUBLIC_BASE_URL=https://<random>.trycloudflare.com
export PRETEXTER_CALL_ALLOWLIST=+447...         # your mobile; comma-separate more
python -m pretexter.call_me +447...             # rings your mobile; Mark speaks when you answer
```
Only allow-listed numbers are dialled, and calls stop after 10 minutes. Outbound to a UK
mobile costs more per minute than inbound; check Twilio's UK rates.

## Turn detection (optional, try this if Mark answers half your sentence)

Phone callers pause mid-sentence. Without help, Conversation Relay can end your turn at the
pause, so Mark replies to half a sentence and the rest shows in the log as
`barge-in after 0 ms, heard ''`. Twilio's turn detection (Nov 2026) waits for a semantic end
of turn instead. It is off by default until tested:

```bash
export PRETEXTER_TURN_DETECTION=true
export PRETEXTER_TURN_MIN_SILENCE=600   # optional, 100-2000 ms (Twilio default 300)
# PRETEXTER_SPEECH_TIMEOUT=2500         # optional, auto or 600-5000 ms, >= min silence + 300
```

Restart uvicorn after setting them. If calls fail with "an application error has occurred",
unset `PRETEXTER_TURN_DETECTION` and tell us.
