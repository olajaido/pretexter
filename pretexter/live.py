"""Live attacker's-eye feed (upgrade B): per-call events for the dashboard.

Everything published here is decided in code or comes straight from the call: the trainee's
words, Mark's spoken line, the classifier's move labels, the ladder stage, verified campaign
facts and the code-computed score. Nothing is generated for the dashboard alone.

The hub lives in one process, in memory: transcripts are kept for `ttl_s` (default one
hour), at most `max_calls` calls, then dropped. That fits the demo stack (one Fargate task,
one uvicorn worker). A second task would need a shared bus (for example DynamoDB streams or
Redis) and sticky dashboard sessions; see docs/dashboard.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

MAX_CALLS = 20
MAX_EVENTS = 400
TTL_S = 3600.0
QUEUE_SIZE = 200


def _hang_up(q: asyncio.Queue) -> None:
    """Make the follower stop: room for the sentinel even if the queue is full."""
    if q.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            q.get_nowait()
    with contextlib.suppress(asyncio.QueueFull):
        q.put_nowait(None)


@dataclass
class _Feed:
    id: str
    started_at: float
    summary: dict[str, Any] = field(default_factory=dict)
    events: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=MAX_EVENTS))
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    seq: int = 0
    done: bool = False
    updated_at: float = 0.0


class LiveHub:
    """Publish from the call handler (event loop thread); subscribe from the dashboard."""

    def __init__(self, max_calls: int = MAX_CALLS, ttl_s: float = TTL_S, clock=time.time):
        self.max_calls = max_calls
        self.ttl_s = ttl_s
        self._clock = clock
        self._feeds: OrderedDict[str, _Feed] = OrderedDict()

    def open(self) -> str:
        """A new feed. The id is random, so it says nothing about the Twilio call."""
        self._prune()
        now = self._clock()
        fid = secrets.token_urlsafe(9)
        self._feeds[fid] = _Feed(fid, now, updated_at=now)
        while len(self._feeds) > self.max_calls:
            _, old = self._feeds.popitem(last=False)
            self._close_subscribers(old)
        return fid

    def publish(self, fid: str, kind: str, **data: Any) -> None:
        feed = self._feeds.get(fid)
        if feed is None:
            return
        feed.seq += 1
        feed.updated_at = self._clock()
        event = {"seq": feed.seq, "kind": kind, "at": round(feed.updated_at, 3), **data}
        feed.events.append(event)
        if kind == "started":
            feed.summary.update({k: data.get(k) for k in ("title", "persona", "role", "step")})
        if kind in ("turn", "ended"):
            feed.summary["outcome"] = data.get("outcome")
            feed.summary["stage"] = data.get("stage", feed.summary.get("stage"))
        if kind == "closed":
            feed.done = True
        for q in list(feed.subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # A stalled viewer must never slow a live call: drop it, it can reconnect.
                feed.subscribers.discard(q)
                _hang_up(q)
        if feed.done:
            self._close_subscribers(feed)

    def calls(self) -> list[dict[str, Any]]:
        self._prune()
        return [
            {
                "id": f.id,
                "started_at": round(f.started_at, 3),
                "live": not f.done,
                **f.summary,
            }
            for f in reversed(self._feeds.values())
        ]

    def exists(self, fid: str) -> bool:
        self._prune()
        return fid in self._feeds

    async def follow(self, fid: str, after: int = 0) -> AsyncIterator[dict[str, Any]]:
        """Replays what happened so far (after `after`), then streams until the call closes."""
        feed = self._feeds.get(fid)
        if feed is None:
            return
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        backlog = [e for e in feed.events if e["seq"] > after]
        if not feed.done:
            feed.subscribers.add(q)
        try:
            for e in backlog:
                yield e
            if feed.done:
                return
            last = backlog[-1]["seq"] if backlog else after
            while (e := await q.get()) is not None:
                if e["seq"] > last:
                    yield e
        finally:
            feed.subscribers.discard(q)

    def _close_subscribers(self, feed: _Feed) -> None:
        for q in list(feed.subscribers):
            _hang_up(q)
        feed.subscribers.clear()

    def _prune(self) -> None:
        cutoff = self._clock() - self.ttl_s
        for fid in [k for k, f in self._feeds.items() if f.updated_at < cutoff]:
            self._close_subscribers(self._feeds.pop(fid))
