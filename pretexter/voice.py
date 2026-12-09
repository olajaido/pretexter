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

from .engine import CallSession, Scorecard, TurnResult
from .state import Outcome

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
        provider = os.environ.get("PRETEXTER_COACH_TTS_PROVIDER")
        voice = os.environ.get("PRETEXTER_COACH_VOICE")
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

    # -- core -> handler -------------------------------------------------------------

    async def on_setup(self, setup: dict) -> None:
        self._call_sid = str(setup.get("callSid") or "")
        self._setup = setup
        log.info("call setup sid=%s", self._call_sid)
        if self.session is None:
            if self.make_session is None:
                raise RuntimeError("PretexterCall needs a session or make_session")
            if self.menu:
                await self._speak_menu()
                return
            self.session = self.make_session(setup, None)
        await self._start_scenario()

    async def _start_scenario(self) -> None:
        pv = self.session.scenario.persona_voice
        if pv is not None:
            lang = self.coach_voice.tts_language if self.coach_voice else "en-GB"
            await self.out.set_voice(lang, pv.tts_provider, pv.voice)
        # The opener is scripted, so the first words need no model call.
        line = self.session.answer()
        await self._speak_whole(line)

    # -- scenario menu ---------------------------------------------------------------

    @property
    def _in_menu(self) -> bool:
        return self.session is None and bool(self.menu) and not self._ended

    async def _speak_menu(self, retry: bool = False) -> None:
        self._menu_prompts += 1
        line = MENU_RETRY.format(n=len(self.menu)) if retry else menu_text(self.menu)
        await self._speak_whole(line)

    async def _choose(self, n: int) -> None:
        item = self.menu[n - 1]
        self.chosen_key = item.key
        log.info("scenario chosen: %s", item.key)
        # A keypress during the menu also makes Twilio stop the menu speech and send an
        # interrupt a few ms after the digit (live call 5). Let it land first, so it neither
        # reaches the new session as a barge-in nor cuts off the opener.
        await asyncio.sleep(self.menu_settle_s)
        self.session = self.make_session(self._setup, item.key)
        self._clear_interrupt()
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
        if self.session is not None:
            self.session.note_interrupted(heard)
        log.info("barge-in after %d ms, heard %r", duration_ms, heard)

    async def on_dtmf(self, digit: str) -> None:
        if not self._in_menu:
            log.debug("ignoring dtmf %s", digit)
            return
        async with self._turn_lock:
            if self._in_menu:
                await self._menu_input(int(digit) if digit.isdigit() else None)

    async def on_silence(self) -> None:
        """Called by our own timer, or by the core if it runs one."""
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

        if self.session.state.finished:
            await self._close_in_character(result)
            await self._finish()
        else:
            self._arm_silence("".join(spoken))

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
        # Let Mark's last line play out before the voice changes.
        await self._wait_spoken(self._last_mark_text)
        self._clear_interrupt()
        if self.coach_voice:
            v = self.coach_voice
            await self.out.set_voice(v.tts_language, v.tts_provider, v.voice)
        if outcome is Outcome.STOPPED:
            await self.out.send_text(STOPPED_LINE, last=True, interruptible=False)
            await self._wait_spoken(STOPPED_LINE)
        else:
            # Not interruptible: a trainee saying "hello?" must not cut the coach off.
            await self.out.send_text(COACH_BRIDGE, last=True, interruptible=False)
            spoken = await self._stream_spoken_debrief()
            await self._wait_spoken(spoken or COACH_BRIDGE)
            # The full written scorecard (high effort, ~20 s) carries on after hang-up.
            self._background = asyncio.create_task(self._full_debrief_then_log())
            await self.out.end(self._handoff(outcome))
            return
        self._write_call_log()
        # `end` hands the call back to Twilio at once and drops any speech still queued,
        # so it only goes out after the waits above.
        await self.out.end(self._handoff(outcome))

    def _handoff(self, outcome: Outcome) -> dict[str, Any]:
        return {"reason": "simulation-complete", "outcome": outcome.value}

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
        try:
            self.scorecard = await asyncio.to_thread(self.session.debrief)
            if self.scorecard is not None:
                log.info("score %s (%s)", self.scorecard.score, self.scorecard.band)
        except Exception:
            log.exception("written debrief failed")
        log.info("written debrief took %.1fs", time.perf_counter() - t0)
        self._write_call_log()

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
