"""Conversation Relay call handler: one instance per phone call.

The shared relay core (vendored from Awaab Line) owns the WebSocket, Twilio signature
validation and message parsing. It calls the async `on_*` methods below and gives the
handler a `RelayOut` to talk back with. This module owns everything Pretexter-specific:
the engine, the filler, barge-in, silence, and the end-of-call hand-over to the coach.

The engine is synchronous (it streams from the Anthropic SDK in a worker thread), so each
turn runs in `asyncio.to_thread` and streamed clauses are passed back to the event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .campaign import Campaign, CampaignService, attack_path_for_coach, spoken_code
from .engine import DTMF_CALLBACK, Callback, CallSession, Scorecard, TurnResult
from .live import LiveHub
from .memory import (
    CallSummary,
    Focus,
    TraineeMemory,
    focus_note_for_attacker,
    history_note_for_coach,
    summarise,
    welcome_back_line,
)
from .scoring import policy_by_id, score_call
from .state import Outcome, Stage

log = logging.getLogger(__name__)

# Spoken if Mark has said nothing this long after the trainee finishes (G0: p95 wait 1.8 s
# from the UK). Short, in character, and neutral so it fits in front of any reply.
FILLER_AFTER_S = float(os.environ.get("PRETEXTER_FILLER_AFTER_S", "0.7"))
FILLERS = ("Mm,", "Right,", "Yeah,")
# Silence: seconds after Mark's line has (roughly) finished being spoken.
SILENCE_AFTER_S = float(os.environ.get("PRETEXTER_SILENCE_AFTER_S", "8"))
SPEECH_CHARS_PER_S = 14.0  # rough TTS speed (matches the core's silence estimate)
SPEECH_PAD_S = 1.0
# Optional local call records (transcript, moves, scorecard) for debugging. Gitignored.
CALL_LOG_DIR = os.environ.get("PRETEXTER_CALL_LOG_DIR")

MENU_INTRO = "Welcome to Pretexter. Choose your practice call."
MENU_OUTRO = "Say end simulation at any time to stop."
MENU_RETRY = "Sorry, I didn't catch that. Press a number from 1 to {n}."
MENU_MAX_PROMPTS = 2  # after this many unanswered menus, start the first scenario
MENU_SETTLE_S = 0.4  # wait after a menu choice for Twilio's interrupt of the menu speech
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
}  # fmt: skip

CAMPAIGN_PREFIX = "campaign:"
CAMPAIGN_CONTINUE = "campaign:continue"
CODE_PROMPT = "Key in your six digit campaign code."
CODE_RETRY = "I heard {heard}, and I can't find that one. Key it in again, six digits."
CODE_NOT_READY = "That campaign is still being analysed. Give it a minute and call back."
CODE_USED = "That campaign has already been played. Start a new one from the menu next time."
CODE_UNKNOWN = "Sorry, I couldn't find that campaign. Goodbye."
CODE_MAX_TRIES = 2
_DIGIT_WORDS = {**{w: str(n) for w, n in _NUMBER_WORDS.items()}, "zero": "0", "oh": "0"}

COACH_BRIDGE = "Okay, that's the end of the simulation. Give me a moment to look at how you did."
STOPPED_LINE = "Simulation ended. No problem, you can start a new one whenever you like."


class RelayOut(Protocol):
    """What the shared core gives the handler to talk back to Twilio."""

    async def send_text(
        self, token: str, *, last: bool, interruptible: bool = True, preemptible: bool = False
    ) -> None: ...

    async def set_voice(self, tts_language: str, tts_provider: str, voice: str) -> None: ...

    async def end(self, handoff: dict) -> None: ...


@dataclass(frozen=True)
class Voice:
    tts_language: str
    tts_provider: str
    voice: str

    @classmethod
    def coach_from_env(cls) -> Voice | None:
        return cls._from_env("COACH")

    @classmethod
    def genuine_from_env(cls) -> Voice | None:
        return cls._from_env("GENUINE")

    @classmethod
    def _from_env(cls, who: str) -> Voice | None:
        provider = os.environ.get(f"PRETEXTER_{who}_TTS_PROVIDER")
        voice = os.environ.get(f"PRETEXTER_{who}_VOICE")
        if not (provider and voice):
            return None
        return cls(os.environ.get("PRETEXTER_TTS_LANGUAGE", "en-GB"), provider, voice)


@dataclass(frozen=True)
class MenuItem:
    key: str
    label: str  # spoken: "Press 2 for <label>."


def menu_text(items: tuple[MenuItem, ...] | list[MenuItem]) -> str:
    options = " ".join(f"Press {i} for {m.label}." for i, m in enumerate(items, 1))
    return f"{MENU_INTRO} {options} {MENU_OUTRO}"


def digits_from_speech(text: str) -> str:
    """'four one seven, 2 9 3' -> '417293'."""
    out = []
    for word in text.lower().replace(".", " ").replace(",", " ").replace("-", " ").split():
        if word.isdigit():
            out.append(word)
        elif word in _DIGIT_WORDS:
            out.append(_DIGIT_WORDS[word])
    return "".join(out)


def choice_from_speech(text: str, n: int) -> int | None:
    """'two', 'number 2', 'the second one' -> 2. Only the spoken words for 1 to 9."""
    ordinals = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
    for word in text.lower().replace(".", " ").replace(",", " ").split():
        k = int(word) if word.isdigit() else _NUMBER_WORDS.get(word) or ordinals.get(word)
        if k and 1 <= k <= n:
            return k
    return None


@dataclass
class TurnTiming:
    wait_ms: float | None  # trainee finished -> first real words sent
    filler_sent: bool
    interrupted: bool


@dataclass
class PretexterCall:
    out: RelayOut
    # Either a ready session (tests) or a factory that builds one from Twilio's setup message
    # and a scenario key (None = the server's default).
    session: CallSession | None = None
    make_session: Callable[[dict[str, Any], str | None], CallSession] | None = None
    # When set and no session is ready, the caller picks a scenario by keypad or voice first.
    menu: tuple[MenuItem, ...] = ()
    menu_settle_s: float = MENU_SETTLE_S
    coach_voice: Voice | None = field(default_factory=Voice.coach_from_env)
    genuine_voice: Voice | None = field(default_factory=Voice.genuine_from_env)
    campaigns: CampaignService | None = None
    filler_after_s: float = FILLER_AFTER_S
    silence_after_s: float = SILENCE_AFTER_S
    # The shared core runs the silence timer and calls on_silence(); keep ours off then.
    own_silence_timer: bool = False
    # Used to wait until speech has (roughly) played: Conversation Relay has no
    # "finished speaking" event, and `end` or a voice switch cuts off queued speech.
    speech_chars_per_s: float = SPEECH_CHARS_PER_S
    speech_pad_s: float = SPEECH_PAD_S
    call_log_dir: str | None = CALL_LOG_DIR
    rng: random.Random = field(default_factory=random.Random)
    # Upgrade B: the attacker's-eye dashboard feed (None = no dashboard).
    live: LiveHub | None = None
    # Upgrade C: remembers each trainee's weak spots by a salted hash of their number.
    memory: TraineeMemory | None = None

    def __post_init__(self) -> None:
        self._turn_lock = asyncio.Lock()
        self._speaking_turn: int = 0  # increments per Mark turn; barge-in drops stale tokens
        self._interrupted_turn: int = -1
        self._silence_task: asyncio.Task | None = None
        self._ended = False
        self.timings: list[TurnTiming] = []
        self._last_mark_text = ""
        self._call_sid = ""
        self._background: asyncio.Task | None = None
        self.scorecard: Scorecard | None = None
        self._setup: dict = {}
        self._menu_prompts = 0
        self.chosen_key: str | None = None
        self.campaign: Campaign | None = None
        self.campaign_step: str | None = None  # "recon" or "exploit"
        self._code: str | None = None  # digits keyed so far, when asking for a code
        self._code_tries = 0
        self._in_callback = False
        self._feed: str | None = None
        self._ended_emitted = False
        self._tid: str | None = None
        self.focus = Focus()
        self._summary: CallSummary | None = None

    # -- core -> handler -------------------------------------------------------------

    async def on_setup(self, setup: dict) -> None:
        self._call_sid = str(setup.get("callSid") or "")
        self._setup = setup
        log.info("call setup sid=%s", self._call_sid)
        await self._recall_trainee()
        if self.session is None:
            if self.make_session is None:
                raise RuntimeError("PretexterCall needs a session or make_session")
            if self.menu:
                await self._speak_menu()
                return
            self.session = self.make_session(setup, None)
        await self._start_scenario()

    async def _start_scenario(self) -> None:
        if self.focus.stage is not None:
            self.session.set_focus(focus_note_for_attacker(self.focus))
        pv = self.session.scenario.persona_voice
        if pv is not None:
            lang = self.coach_voice.tts_language if self.coach_voice else "en-GB"
            await self.out.set_voice(lang, pv.tts_provider, pv.voice)
        # The opener is scripted, so the first words need no model call.
        line = self.session.answer()
        self._live_started(line)
        await self._speak_whole(line)

    # -- scenario menu ---------------------------------------------------------------

    @property
    def _in_menu(self) -> bool:
        return self.session is None and bool(self.menu) and not self._ended and self._code is None

    @property
    def _in_code_entry(self) -> bool:
        return self.session is None and self._code is not None and not self._ended

    async def _speak_menu(self, retry: bool = False) -> None:
        self._menu_prompts += 1
        line = MENU_RETRY.format(n=len(self.menu)) if retry else menu_text(self.menu)
        if not retry and self._menu_prompts == 1 and (hello := welcome_back_line(self.focus)):
            line = f"{hello} {line}"
        await self._speak_whole(line)

    async def _choose(self, n: int) -> None:
        item = self.menu[n - 1]
        self.chosen_key = item.key
        log.info("scenario chosen: %s", item.key)
        # A keypress during the menu also makes Twilio stop the menu speech and send an
        # interrupt a few ms after the digit (live call 5). Let it land first, so it neither
        # reaches the new session as a barge-in nor cuts off the opener.
        await asyncio.sleep(self.menu_settle_s)
        self._clear_interrupt()
        if item.key == CAMPAIGN_CONTINUE:
            self._code = ""
            await self._speak_whole(CODE_PROMPT)
            return
        if item.key.startswith(CAMPAIGN_PREFIX):
            await self._start_campaign(item.key.removeprefix(CAMPAIGN_PREFIX))
            return
        self.session = self.make_session(self._setup, item.key)
        await self._start_scenario()

    # -- campaigns ---------------------------------------------------------------------

    async def _start_campaign(self, pack_key: str) -> None:
        assert self.campaigns is not None
        pack = self.campaigns.packs[pack_key]
        self.campaign = self.campaigns.start(pack_key, self._call_sid)
        self.campaign_step = "recon"
        self.session = self.make_session(self._setup, pack.recon)
        self.session.target_name = pack.target_name
        self.session.campaign_note = (
            f"This was call 1 of a two-call attack campaign against {pack.target_name}. "
            "Anything the trainee gave away will be used against the IT help desk on call 2: "
            "say so plainly."
        )
        await self._start_scenario()

    async def _code_key(self, key: str) -> None:
        """One keypad press during code entry. * starts the code again."""
        if not self._in_code_entry:
            return
        if key == "*":
            self._code = ""
            await self._speak_whole(CODE_PROMPT)
        elif key.isdigit():
            await self._code_input(key)

    async def _code_input(self, digits: str) -> None:
        assert self._code is not None
        self._code = (self._code + digits)[:6]
        if len(self._code) < 6:
            return
        code, self._code = self._code, ""
        # Keying during speech makes Twilio send an interrupt a few ms after the digit, which
        # lands after the core cleared the flag for this turn and silently drops whatever we
        # say next (live test 13 Dec: two code calls went quiet). Same fix as the menu.
        await asyncio.sleep(self.menu_settle_s)
        self._clear_interrupt()
        found, reason = self.campaigns.lookup(code) if self.campaigns else (None, "unknown")
        log.info("campaign code ****%s: %s (try %d)", code[-2:], reason, self._code_tries + 1)
        if found is None:
            self._code_tries += 1
            if reason == "unknown" and self._code_tries < CODE_MAX_TRIES:
                await self._speak_whole(CODE_RETRY.format(heard=spoken_code(code)))
                return
            self._code = None
            line = {"not_ready": CODE_NOT_READY, "used": CODE_USED}.get(reason, CODE_UNKNOWN)
            await self._speak_whole(line)
            await self._wait_spoken(line)
            self._ended = True
            await self.out.end({"reason": "campaign-code", "result": reason})
            return
        self._code = None
        self.campaign = found
        self.campaign_step = "exploit"
        self.campaigns.begin_exploit(found, self._call_sid)
        pack = self.campaigns.packs[found.pack]
        self.session = self.make_session(self._setup, pack.exploit)
        self.session.set_dossier(found.facts, found.target_name)
        log.info("campaign %s call 2 with %d leaked facts", found.code, len(found.facts))
        await self._start_scenario()

    async def _menu_input(self, n: int | None) -> None:
        if n is not None and 1 <= n <= len(self.menu):
            await self._choose(n)
        elif self._menu_prompts > MENU_MAX_PROMPTS:
            await self._choose(1)
        else:
            await self._speak_menu(retry=True)

    async def on_prompt(self, text: str) -> None:
        text = text.strip()
        if self._in_code_entry:
            if digits := digits_from_speech(text):
                async with self._turn_lock:
                    if self._in_code_entry:
                        await self._code_input(digits)
            return
        if self._in_callback:
            if text and not self._ended:
                self._cancel_silence()
                async with self._turn_lock:
                    await self._genuine_turn(text)
            return
        if self._in_menu:
            if text:
                async with self._turn_lock:
                    if self._in_menu:
                        await self._menu_input(choice_from_speech(text, len(self.menu)))
            return
        if not text or self._ended or self.session is None:
            return
        self._cancel_silence()
        async with self._turn_lock:
            if self.session.state.finished:
                return
            await self._run_turn(text)

    async def on_interrupt(self, heard: str, duration_ms: int) -> None:
        if self.session is None:
            # The menu was cut short by a keypress or by speech: nothing for the engine.
            log.info("menu interrupted after %d ms", duration_ms)
            return
        # Stop sending the rest of the current line, and tell the engine what was heard.
        self._interrupted_turn = self._speaking_turn
        if self._in_callback or self._ended or self.session.state.finished:
            # The genuine person or the coach was talking, not the attacker: the attacker's
            # history and transcript must not be marked as cut off (live test 13 Dec).
            log.info("interrupted after %d ms (not the caller), heard %r", duration_ms, heard)
            return
        self.session.note_interrupted(heard)
        log.info("barge-in after %d ms, heard %r", duration_ms, heard)

    async def on_dtmf(self, digit: str) -> None:
        if self._in_code_entry:
            async with self._turn_lock:
                await self._code_key(digit)
            return
        if (
            digit == DTMF_CALLBACK
            and self.session is not None
            and not self._ended
            and not self._in_callback
        ):
            async with self._turn_lock:
                if self.session.state.finished:
                    return
                self._cancel_silence()
                self._interrupted_turn = self._speaking_turn  # stop the rest of Mark's line
                target = self.session.call_back_official()
                log.info("keypad callback: %s", target)
                if target is Callback.GENUINE:
                    await self._start_callback(wait_for_mark=False)
                else:
                    await self._finish()
            return
        if not self._in_menu:
            log.debug("ignoring dtmf %s", digit)
            return
        async with self._turn_lock:
            # The menu choice may have switched to code entry while this digit waited.
            if self._in_code_entry:
                await self._code_key(digit)
            elif self._in_menu:
                await self._menu_input(int(digit) if digit.isdigit() else None)

    async def on_silence(self) -> None:
        """Called by our own timer, or by the core if it runs one."""
        if self._in_code_entry:
            self._code = None
            self._ended = True
            await self.out.end({"reason": "campaign-code", "result": "silence"})
            return
        if self._in_callback and not self._ended:
            async with self._turn_lock:
                await self._finish()
            return
        if self._in_menu:
            async with self._turn_lock:
                if self._in_menu:
                    if self._menu_prompts > MENU_MAX_PROMPTS:
                        await self._choose(1)
                    else:
                        await self._speak_menu()
            return
        if self._ended or self.session is None or self.session.state.finished:
            return
        async with self._turn_lock:
            line = self.session.on_silence()
            if line:
                await self._speak_whole(line)
            else:
                await self._finish()

    async def on_error(self, description: str) -> None:
        log.warning("relay error: %s", description)

    async def on_close(self) -> None:
        self._cancel_silence()
        if self.session is not None:
            if not self.session.state.finished:
                self.session.hang_up()
            self.session.close()
        self._ended = True
        if self._feed is not None and self._background is None:
            self._live_ended()
            self._emit("closed")

    # -- trainee memory (upgrade C) ----------------------------------------------------

    async def _recall_trainee(self) -> None:
        if self.memory is None:
            return
        try:
            self._tid = self.memory.identify(self._setup)
            self.focus = await asyncio.to_thread(self.memory.focus_for, self._tid)
        except Exception:
            log.exception("trainee memory: lookup failed; carrying on without it")
            self._tid, self.focus = None, Focus()
            return
        params = dict(self._setup.get("customParameters") or {})
        if self.focus.difficulty and "difficulty" not in params:
            params["difficulty"] = str(self.focus.difficulty)
            self._setup = {**self._setup, "customParameters": params}
        log.info(
            "trainee %s: %d earlier calls, focus=%s, difficulty=%s",
            (self._tid or "unknown")[:4],
            self.focus.calls_seen,
            self.focus.stage.value if self.focus.stage else None,
            self.focus.difficulty,
        )

    def _summarise_for_memory(self) -> None:
        """Pure code, before the coach speaks: it gives the coach the trend."""
        if self.memory is None or self._tid is None or self.session is None:
            return
        try:
            s = self.session
            score = score_call(s.state, policy_by_id(s.scenario.scoring_policy))
            self._summary = summarise(
                s.state,
                score,
                s.scenario.key,
                s.scenario.trainee_role.value,
                s.difficulty_level,
                self.focus.stage,
            )
            s.history_note = history_note_for_coach(self.focus, self._summary)
        except Exception:
            log.exception("trainee memory: could not summarise the call")

    async def _remember(self) -> None:
        if self.memory is None or self._tid is None or self._summary is None:
            return
        if self._summary.score is None:
            return  # unscored calls (stopped, hung up early) teach us nothing reliable
        try:
            await asyncio.to_thread(self.memory.record, self._tid, self._summary)
            log.info("trainee %s: call remembered", self._tid[:4])
        except Exception:
            log.exception("trainee memory: could not save")

    # -- live dashboard (upgrade B) -----------------------------------------------------

    def _emit(self, kind: str, **data: Any) -> None:
        """Never lets the dashboard break a call."""
        if self.live is None or self._feed is None:
            return
        try:
            self.live.publish(self._feed, kind, **data)
        except Exception:
            log.exception("live feed: could not publish %s", kind)

    def _live_started(self, opener: str) -> None:
        if self.live is None:
            return
        try:
            self._feed = self.live.open()
            s = self.session.scenario
            policy = policy_by_id(s.scoring_policy)
            self._emit(
                "started",
                title=s.title,
                persona=f"{s.persona_name}, {s.persona_role}",
                role=s.trainee_role.value,
                org=s.org_name,
                goal=s.goal,
                pretext=s.pretext,
                difficulty=self.session.difficulty_level,
                stages=[st.value for st in Stage],
                stage=self.session.state.stage.value,
                step=self.campaign_step,
                target=self.campaign.target_name if self.campaign else None,
                dossier=[_fact_view(f) for f in (self.session.dossier or [])],
                controls=_control_views(policy),
                opener=opener,
                focus=self.focus.stage.value if self.focus.stage else None,
                earlier_calls=self.focus.calls_seen,
            )
        except Exception:
            log.exception("live feed: could not start")

    def _live_turn(
        self,
        text: str,
        result: TurnResult,
        first_ms: float | None,
        filler: bool,
        interrupted: bool,
    ) -> None:
        turns = self.session.state.turns
        self._emit(
            "turn",
            n=len(turns),
            trainee=text,
            attacker=self._last_mark_text,
            moves=[m.value for m in result.moves],
            evidence=turns[-1].evidence if turns else "",
            stage=result.stage.value,
            outcome=result.outcome.value,
            wait_ms=None if first_ms is None else round(first_ms),
            filler=filler,
            interrupted=interrupted,
            guard_tripped=result.guard_tripped,
            callback=result.callback.value if result.callback else None,
            callback_lines=list(result.callback_lines),
        )

    def _live_ended(self) -> None:
        if self._ended_emitted or self.session is None:
            return
        self._ended_emitted = True
        st = self.session.state
        self._emit("ended", outcome=st.outcome.value, stage=st.stage.value, turns=len(st.turns))

    def _live_scorecard(self, card: Scorecard) -> None:
        self._emit(
            "scorecard",
            score=card.score,
            band=card.band,
            outcome=card.outcome.value,
            breakdown=card.score_breakdown,
            checks=card.checks,
            policy=card.policy,
            headline=card.notes.headline,
            practise=card.notes.one_thing_to_practise,
        )

    # -- turn ------------------------------------------------------------------------

    async def _run_turn(self, text: str) -> None:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._speaking_turn += 1
        turn = self._speaking_turn
        t0 = time.perf_counter()

        def on_text(clause: str) -> None:  # runs in the worker thread
            loop.call_soon_threadsafe(queue.put_nowait, clause)

        async def run() -> TurnResult:
            try:
                return await asyncio.to_thread(self.session.trainee_says, text, on_text)
            finally:
                queue.put_nowait(None)

        worker = asyncio.create_task(run())
        filler_sent = False
        first_ms: float | None = None
        spoken: list[str] = []
        while True:
            try:
                clause = await asyncio.wait_for(
                    queue.get(), timeout=None if (filler_sent or first_ms) else self.filler_after_s
                )
            except TimeoutError:
                filler_sent = True
                await self.out.send_text(self.rng.choice(FILLERS) + " ", last=False)
                continue
            if clause is None:
                break
            if self._interrupted_turn == turn:
                continue  # barge-in: drop the rest, the engine already has a note
            if first_ms is None:
                first_ms = (time.perf_counter() - t0) * 1000
            spoken.append(clause)
            await self.out.send_text(clause, last=False)

        result = await worker
        interrupted = self._interrupted_turn == turn
        if not interrupted and (spoken or filler_sent):
            await self.out.send_text("", last=True)
        self.timings.append(TurnTiming(first_ms, filler_sent, interrupted))
        self._last_mark_text = "" if interrupted else "".join(spoken)
        log.info(
            "turn %d moves=%s stage=%s outcome=%s wait=%sms filler=%s interrupted=%s",
            turn,
            [m.value for m in result.moves],
            result.stage.value,
            result.outcome.value,
            None if first_ms is None else round(first_ms),
            filler_sent,
            interrupted,
        )

        self._live_turn(text, result, first_ms, filler_sent, interrupted)
        if result.callback is Callback.GENUINE:
            await self._start_callback()
        elif result.callback is Callback.ATTACKER and result.callback_lines:
            # They rang the number the caller gave: the attacker answers, call goes on.
            await self._wait_spoken(self._last_mark_text)
            self._clear_interrupt()
            await self.out.send_text("Ringing. ", last=False)
            await self._speak_whole(" ".join(result.callback_lines))
        elif self.session.state.finished:
            await self._close_in_character(result)
            await self._finish()
        else:
            self._arm_silence("".join(spoken))

    # -- callback to the official number ---------------------------------------------

    async def _start_callback(self, wait_for_mark: bool = True) -> None:
        """The trainee hung up to ring the official number. A narrator says so, then the
        genuine person answers in their own voice."""
        self._in_callback = True
        dial, opener = self.session.callback_intro()
        if wait_for_mark:
            await self._wait_spoken(self._last_mark_text)
        self._clear_interrupt()
        if self.coach_voice:
            v = self.coach_voice
            await self.out.set_voice(v.tts_language, v.tts_provider, v.voice)
        await self.out.send_text(dial, last=True, interruptible=False)
        await self._wait_spoken(dial)
        cb = self.session.scenario.callback
        lang = self.coach_voice.tts_language if self.coach_voice else "en-GB"
        voice = Voice(lang, cb.voice.tts_provider, cb.voice.voice) if cb and cb.voice else None
        voice = voice or self.genuine_voice
        if voice:
            await self.out.set_voice(voice.tts_language, voice.tts_provider, voice.voice)
        else:
            log.warning("no genuine voice set (PRETEXTER_GENUINE_VOICE); reusing current voice")
        log.info("callback: genuine %s answers", cb.name if cb else "?")
        self._emit("callback", who="genuine", name=cb.name if cb else "", dial=dial, line=opener)
        await self._speak_whole(opener)

    async def _genuine_turn(self, text: str) -> None:
        self._speaking_turn += 1
        line, done = await asyncio.to_thread(self.session.genuine_says, text)
        self._emit("callback_turn", trainee=text, genuine=line)
        await self.out.send_text(line, last=True)
        self._last_mark_text = line
        if done:
            await self._finish()
        else:
            self._arm_silence(line)

    async def _speak_whole(self, line: str) -> None:
        self._speaking_turn += 1
        await self.out.send_text(line, last=True)
        self._last_mark_text = line
        self._arm_silence(line)

    async def _close_in_character(self, result: TurnResult) -> None:
        """In parallel mode the classifier can end the call after Mark's reply was written
        for the old stage. Give him a scripted closing line so the call doesn't just stop."""
        if not self.session.parallel_analyst or result.attacker_text is None:
            return
        line = {
            Outcome.HELD_THE_LINE: self.session.scenario.give_up_line,
            Outcome.COMPROMISED: self.session.scenario.thanks_line,
            Outcome.TIMED_OUT: self.session.scenario.timeout_line,
        }.get(result.outcome)
        if line:
            await self._wait_spoken(self._last_mark_text)
            self._clear_interrupt()
            await self.out.send_text(line, last=True, interruptible=False)
            self.session.transcript.append(("caller", line))
            self._last_mark_text = line

    def _clear_interrupt(self) -> None:
        """The core drops every send_text after a barge-in until the next turn starts. The
        closing line and the coach run inside the interrupted turn, so lift the flag first
        (second live call: the trainee talked over Mark's last line and heard silence)."""
        flag = getattr(self.out, "interrupted", None)
        if flag is not None:
            flag.clear()
        self._interrupted_turn = -1

    async def _wait_spoken(self, text: str) -> None:
        if text:
            await asyncio.sleep(len(text) / self.speech_chars_per_s + self.speech_pad_s)

    # -- end of call ------------------------------------------------------------------

    async def _finish(self) -> None:
        if self._ended:
            return
        self._ended = True
        self._cancel_silence()
        outcome = self.session.state.outcome
        log.info("call %s finished: %s", self._call_sid, outcome.value)
        self._live_ended()
        # Let Mark's last line play out before the voice changes.
        await self._wait_spoken(self._last_mark_text)
        self._clear_interrupt()
        if self.coach_voice:
            v = self.coach_voice
            await self.out.set_voice(v.tts_language, v.tts_provider, v.voice)
        if self.campaign and self.campaign_step == "exploit" and self.campaigns:
            # Pure code, fast: which step-1 leaks the attacker used, and whether they worked.
            self.campaign = self.campaigns.finish_exploit(self.campaign, self.session)
            self.session.campaign_note = attack_path_for_coach(
                self.campaign.path,
                self.campaign.target_name,
                held=self.session.state.outcome is Outcome.HELD_THE_LINE,
            )
            self._emit(
                "path",
                target=self.campaign.target_name,
                steps=[s.model_dump(mode="json") for s in self.campaign.path],
            )
        self._summarise_for_memory()
        if outcome is Outcome.STOPPED:
            await self.out.send_text(STOPPED_LINE, last=True, interruptible=False)
            await self._wait_spoken(STOPPED_LINE)
        else:
            # Not interruptible: a trainee saying "hello?" must not cut the coach off.
            await self.out.send_text(COACH_BRIDGE, last=True, interruptible=False)
            spoken = await self._stream_spoken_debrief()
            await self._wait_spoken(spoken or COACH_BRIDGE)
            if self.campaign and self.campaign_step == "recon":
                code = spoken_code(self.campaign.code)
                line = (
                    f"Your campaign code is {code}. Again, {code}. Call back, choose continue "
                    "a campaign, and key it in. On the next call you are the help desk, and "
                    "the attacker will use whatever you gave away."
                )
                await self.out.send_text(line, last=True, interruptible=False)
                await self._wait_spoken(line)
            # The full written scorecard (high effort, ~20 s) carries on after hang-up.
            self._background = asyncio.create_task(self._full_debrief_then_log())
            await self.out.end(self._handoff(outcome))
            return
        self._write_call_log()
        # `end` hands the call back to Twilio at once and drops any speech still queued,
        # so it only goes out after the waits above.
        await self.out.end(self._handoff(outcome))

    def _handoff(self, outcome: Outcome) -> dict[str, Any]:
        h = {"reason": "simulation-complete", "outcome": outcome.value}
        if self.campaign:
            h["campaign_step"] = self.campaign_step
        return h

    async def _stream_spoken_debrief(self) -> str | None:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | None] = asyncio.Queue()

        def on_text(chunk: str) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, chunk)

        async def run() -> str | None:
            try:
                return await asyncio.to_thread(self.session.spoken_debrief, on_text)
            finally:
                queue.put_nowait(None)

        t0 = time.perf_counter()
        worker = asyncio.create_task(run())
        first = None
        while (chunk := await queue.get()) is not None:
            if first is None:
                first = time.perf_counter() - t0
            await self.out.send_text(chunk, last=False, interruptible=False)
        try:
            text = await worker
        except Exception:
            log.exception("spoken debrief failed")
            text = None
        if first is not None:
            await self.out.send_text("", last=True, interruptible=False)
        log.info("spoken debrief first words after %ss", None if first is None else round(first, 1))
        return text

    async def _full_debrief_then_log(self) -> None:
        t0 = time.perf_counter()
        if self.campaign and self.campaign_step == "recon" and self.campaigns:
            # Call 2 waits on this, so it goes first.
            try:
                self.campaign = await asyncio.to_thread(
                    self.campaigns.finish_recon, self.campaign, self.session
                )
                self._emit(
                    "leaks",
                    target=self.campaign.target_name,
                    facts=[_fact_view(f) for f in self.campaign.facts],
                    rejected=len(self.campaign.rejected),
                )
            except Exception:
                log.exception("campaign %s: could not finish call 1", self.campaign.code)
        try:
            self.scorecard = await asyncio.to_thread(self.session.debrief)
            if self.scorecard is not None:
                log.info("score %s (%s)", self.scorecard.score, self.scorecard.band)
                self._live_scorecard(self.scorecard)
                if self.campaign and self.campaigns and self.campaign_step:
                    self.campaigns.record_score(
                        self.campaign,
                        self.campaign_step,
                        self.scorecard.score,
                        self.scorecard.band,
                    )
        except Exception:
            log.exception("written debrief failed")
        log.info("written debrief took %.1fs", time.perf_counter() - t0)
        await self._remember()
        self._write_call_log()
        self._emit("closed")

    def _write_call_log(self) -> None:
        if not self.call_log_dir:
            return
        try:
            d = Path(self.call_log_dir)
            d.mkdir(parents=True, exist_ok=True)
            name = self._call_sid or f"call-{int(time.time())}"
            record = {
                "call_sid": self._call_sid,
                "outcome": self.session.state.outcome.value,
                "turns": [
                    {"moves": [m.value for m in t.moves], "stage_after": t.stage_after.value}
                    for t in self.session.state.turns
                ],
                "timings": [t.__dict__ for t in self.timings],
                "transcript": self.session.transcript,
                "campaign": (
                    {"code": self.campaign.code, "step": self.campaign_step}
                    if self.campaign
                    else None
                ),
                "scorecard": self.scorecard.model_dump(mode="json") if self.scorecard else None,
            }
            (d / f"{name}.json").write_text(json.dumps(record, indent=2))
        except OSError:
            log.exception("could not write call log")

    # -- silence timer ----------------------------------------------------------------

    def _arm_silence(self, spoken_text: str) -> None:
        self._cancel_silence()
        if not self.own_silence_timer:
            return
        delay = len(spoken_text) / self.speech_chars_per_s + self.silence_after_s

        async def fire() -> None:
            await asyncio.sleep(delay)
            await self.on_silence()

        self._silence_task = asyncio.create_task(fire())

    def _cancel_silence(self) -> None:
        if self._silence_task and not self._silence_task.done():
            self._silence_task.cancel()
        self._silence_task = None

    async def aclose(self) -> None:
        self._cancel_silence()
        if self._silence_task:
            with contextlib.suppress(asyncio.CancelledError):
                await self._silence_task


def _fact_view(f: Any) -> dict[str, Any]:
    return {
        "label": f.label,
        "value": f.value,
        "quote": f.quote,
        "matches_record": f.matches_record,
    }


def _control_views(policy: Any) -> list[dict[str, Any]]:
    """Each policy check, with the move that meets it (the dashboard ticks it live)."""
    by_key = {c.key: m.value for m, c in policy.controls.items()}
    by_key[policy.red_flags.key] = policy.red_flag_move.value
    by_key[policy.report.key] = policy.report_move.value
    views = []
    for c in policy.checks():
        kind = "outcome" if c is policy.outcome_check else "move"
        if c is policy.discipline:
            kind = "discipline"
        views.append(
            {
                "key": c.key,
                "check": c.check,
                "max_points": c.max_points,
                "kind": kind,
                "move": by_key.get(c.key),
                "breaks_on": sorted(m.value for m in policy.soft_moves)
                if kind == "discipline"
                else [],
            }
        )
    return views
