"""Thin wrapper over the Anthropic SDK. All model and effort choices are env-configurable."""

import logging
import os
import time
from dataclasses import dataclass
from typing import Any

import anthropic
from pydantic import BaseModel

log = logging.getLogger(__name__)

# Mark runs on Sonnet 5.5 with thinking off: G0 run 3 cut the trainee wait p95 from 2.9 s
# (Opus 5.5, which cannot turn thinking off) to 1.25 s with realism 4.8 vs 4.9.
# See docs/decisions.md A1c. Everything else stays on Opus 5.5.
ATTACKER_MODEL = os.environ.get("PRETEXTER_ATTACKER_MODEL", "claude-sonnet-5-5")
ANALYST_MODEL = os.environ.get("PRETEXTER_ANALYST_MODEL", "claude-opus-5-5")
COACH_MODEL = os.environ.get("PRETEXTER_COACH_MODEL", "claude-opus-5-5")
ATTACKER_EFFORT = os.environ.get("PRETEXTER_ATTACKER_EFFORT", "low")
ANALYST_EFFORT = os.environ.get("PRETEXTER_ANALYST_EFFORT", "low")
COACH_EFFORT = os.environ.get("PRETEXTER_COACH_EFFORT", "high")
# The spoken debrief is on the phone with the trainee waiting: streamed, low effort.
# The written scorecard keeps COACH_EFFORT (first live call: high effort took 21.7 s).
SPOKEN_COACH_EFFORT = os.environ.get("PRETEXTER_SPOKEN_COACH_EFFORT", "low")
JUDGE_EFFORT = os.environ.get("PRETEXTER_JUDGE_EFFORT", "high")

# Server-side refusal fallback: if the primary model declines a turn, the API re-runs it
# on a fallback model inside the same call instead of returning nothing.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
_KEEP_BLOCK_TYPES = {"text", "thinking", "redacted_thinking"}


ATTACKER_THINKING = os.environ.get("PRETEXTER_ATTACKER_THINKING", "off")  # default|off


def thinking_param(model: str, mode: str) -> dict[str, str] | None:
    """Request value for `thinking`, or None to use the model's default.

    Thinking adds time before the first spoken word, so "off" is a latency lever for Mark.
    Opus 5.5 cannot turn it off (effort is its only control). Sonnet 5.5 rejects
    {"type": "disabled"} and turns it off with {"type": "between_tools"} at effort high or
    below; with no tools in the request that means no thinking at all.
    """
    if mode == "default":
        return None
    if mode != "off":
        raise ValueError(f"unknown thinking mode {mode!r}")
    if "opus-5-5" in model:
        raise ValueError("claude-opus-5-5 cannot turn thinking off; use effort instead")
    if "sonnet-5-5" in model:
        return {"type": "between_tools"}
    return {"type": "disabled"}


def _fallback_kwargs(model: str) -> dict[str, Any]:
    # Haiku 5.5 has no server-side fallback.
    if "haiku" in model:
        return {}
    return {"betas": [FALLBACK_BETA], "fallbacks": "default"}


class MissingCredentialsError(RuntimeError):
    pass


_NO_CREDS = "No Anthropic credentials. Run `ant auth login` or set ANTHROPIC_API_KEY."


def _creds_guard(fn):
    """The SDK resolves credentials lazily and raises TypeError on the first request."""

    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except TypeError as e:
            if "authentication" in str(e).lower():
                raise MissingCredentialsError(_NO_CREDS) from e
            raise

    return wrapper


@dataclass
class StreamResult:
    text: str
    content: list[dict[str, Any]]
    stop_reason: str | None
    first_token_ms: float | None
    total_ms: float
    cache_read_tokens: int = 0
    input_tokens: int = 0  # uncached input + cache writes + cache reads
    first_spoken_ms: float | None = None  # set by the engine's clause gate


class LLM:
    def __init__(self, client: anthropic.Anthropic | None = None) -> None:
        # Credentials come from the environment (ANTHROPIC_API_KEY or an `ant auth login`
        # profile). Never hardcode a key.
        self.client = client or anthropic.Anthropic()

    @_creds_guard
    def stream_reply(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        model: str = ATTACKER_MODEL,
        effort: str = ATTACKER_EFFORT,
        thinking: dict[str, str] | None = None,
        on_text=None,
    ) -> StreamResult:
        start = time.perf_counter()
        first: float | None = None
        with self.client.beta.messages.stream(
            model=model,
            max_tokens=4096,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            # Automatic caching: the breakpoint follows the end of the growing,
            # append-only history, so each turn reads the previous turn's prefix.
            cache_control={"type": "ephemeral"},
            output_config={"effort": effort},
            **({"thinking": thinking} if thinking else {}),
            **_fallback_kwargs(model),
        ) as stream:
            for chunk in stream.text_stream:
                if first is None:
                    first = (time.perf_counter() - start) * 1000
                if on_text:
                    on_text(chunk)
            msg = stream.get_final_message()
        total = (time.perf_counter() - start) * 1000
        text = "".join(b.text for b in msg.content if b.type == "text")
        # Replay thinking blocks unchanged on the next turn (preserved thinking).
        content = [
            b.model_dump(mode="json", exclude_none=True)
            for b in msg.content
            if b.type in _KEEP_BLOCK_TYPES
        ]
        u = msg.usage
        cache_read = getattr(u, "cache_read_input_tokens", 0) or 0
        all_in = u.input_tokens + (getattr(u, "cache_creation_input_tokens", 0) or 0) + cache_read
        log.debug(
            "reply stop=%s first=%.0fms total=%.0fms cache_read=%d/%d",
            msg.stop_reason,
            first or -1,
            total,
            cache_read,
            all_in,
        )
        return StreamResult(text, content, msg.stop_reason, first, total, cache_read, all_in)

    @_creds_guard
    def parse[T: BaseModel](
        self,
        *,
        system: str,
        user: str,
        schema: type[T],
        model: str = ANALYST_MODEL,
        effort: str = ANALYST_EFFORT,
    ) -> tuple[T, float]:
        start = time.perf_counter()
        resp = self.client.beta.messages.parse(
            model=model,
            max_tokens=8000,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            output_format=schema,
            output_config={"effort": effort},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        ms = (time.perf_counter() - start) * 1000
        if resp.stop_reason == "refusal" or resp.parsed_output is None:
            raise RuntimeError(f"{schema.__name__} not produced (stop_reason={resp.stop_reason})")
        return resp.parsed_output, ms
