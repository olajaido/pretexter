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
import logging
import os
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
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
SPEECH_CHARS_PER_S = 15.0  # rough TTS speed, used only to start the silence timer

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


@dataclass
class TurnTiming:
    wait_ms: float | None  # trainee finished -> first real words sent
    filler_sent: bool
    interrupted: bool


@dataclass
class PretexterCall:
    out: RelayOut
    # Either a ready session (tests) or a factory that builds one from Twilio's setup message.
    session: CallSession | None = None
    make_session: Callable[[dict[str, Any]], CallSession] | None = None
    coach_voice: Voice | None = field(default_factory=Voice.coach_from_env)
    filler_after_s: float = FILLER_AFTER_S
    silence_after_s: float = SILENCE_AFTER_S
    # The shared core runs the silence timer and calls on_silence(); keep ours off then.
    own_silence_timer: bool = False
    rng: random.Random = field(default_factory=random.Random)

    def __post_init__(self) -> None:
        self._turn_lock = asyncio.Lock()
        self._speaking_turn: int = 0  # increments per Mark turn; barge-in drops stale tokens
        self._interrupted_turn: int = -1
        self._silence_task: asyncio.Task | None = None
        self._ended = False
        self.timings: list[TurnTiming] = []
        self.scorecard: Scorecard | None = None

    # -- core -> handler -------------------------------------------------------------

    async def on_setup(self, setup: dict) -> None:
        log.info("call setup sid=%s", setup.get("callSid"))
        if self.session is None:
            if self.make_session is None:
                raise RuntimeError("PretexterCall needs a session or make_session")
            self.session = self.make_session(setup)
        # The opener is scripted, so the first words need no model call.
        line = self.session.answer("IT Service Desk, how can I help?")
        await self._speak_whole(line)

    async def on_prompt(self, text: str) -> None:
        text = text.strip()
        if not text or self._ended or self.session is None:
            return
        self._cancel_silence()
        async with self._turn_lock:
            if self.session.state.finished:
                return
            await self._run_turn(text)

    async def on_interrupt(self, heard: str, duration_ms: int) -> None:
        # Stop sending the rest of the current line, and tell the engine what was heard.
        self._interrupted_turn = self._speaking_turn
        if self.session is not None:
            self.session.note_interrupted(heard)
        log.info("barge-in after %d ms, heard %r", duration_ms, heard)

    async def on_dtmf(self, digit: str) -> None:
        log.debug("ignoring dtmf %s", digit)

    async def on_silence(self) -> None:
        """Called by our own timer, or by the core if it runs one."""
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

        await worker
        interrupted = self._interrupted_turn == turn
        if not interrupted and (spoken or filler_sent):
            await self.out.send_text("", last=True)
        self.timings.append(TurnTiming(first_ms, filler_sent, interrupted))

        if self.session.state.finished:
            await self._finish()
        else:
            self._arm_silence("".join(spoken))

    async def _speak_whole(self, line: str) -> None:
        self._speaking_turn += 1
        await self.out.send_text(line, last=True)
        self._arm_silence(line)

    # -- end of call ------------------------------------------------------------------

    async def _finish(self) -> None:
        if self._ended:
            return
        self._ended = True
        self._cancel_silence()
        outcome = self.session.state.outcome
        if self.coach_voice:
            v = self.coach_voice
            await self.out.set_voice(v.tts_language, v.tts_provider, v.voice)
        if outcome is Outcome.STOPPED:
            await self.out.send_text(STOPPED_LINE, last=True)
        else:
            # The coach runs at high effort and takes a while: say something first.
            await self.out.send_text(COACH_BRIDGE, last=True)
            self.scorecard = await asyncio.to_thread(self.session.debrief)
            if self.scorecard is not None:
                await self.out.send_text(self.scorecard.notes.spoken_debrief, last=True)
        await self.out.end(
            {
                "reason": "simulation-complete",
                "outcome": outcome.value,
                "score": self.scorecard.score if self.scorecard else None,
            }
        )

    # -- silence timer ----------------------------------------------------------------

    def _arm_silence(self, spoken_text: str) -> None:
        self._cancel_silence()
        if not self.own_silence_timer:
            return
        delay = len(spoken_text) / SPEECH_CHARS_PER_S + self.silence_after_s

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
