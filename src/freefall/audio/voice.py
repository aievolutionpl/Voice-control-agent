"""Voice pipeline: audio chunks -> VAD -> partial + final STT ->
`addressed_to_agent` decision -> utterance callbacks.

Acting before the utterance ends: while speech is ongoing we transcribe the
audio so far every `partial_every_s`. As soon as a partial is judged
addressed to the agent with p >= `act_threshold`, `on_intent(partial)` fires
and the brain can start. The final transcript is delivered later through
`on_final` so the brain can correct course.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Awaitable, Callable

from ..decide import base as dq
from ..decide.base import Decider
from ..decide.local import LocalDecider, risk_level
from .stt import STT
from .vad import EnergyVAD

INTENT_COMPLETE = dq.Question(
    name="intent_complete",
    kind="predicate",
    instructions=(
        "This is a partial live transcript; the speaker may still be talking. Does it "
        "already contain a complete, actionable request (what to do and on what), so an "
        "assistant could start acting now without waiting for the rest?"
    ),
)


@dataclass
class VoiceEvent:
    kind: str  # partial | intent | final | ignored
    text: str
    t: float  # seconds since pipeline start
    probability: float | None = None
    stt_ms: float = 0.0
    decide_ms: float = 0.0


@dataclass
class VoicePipeline:
    stt: STT
    decider: Decider | None
    partial_every_s: float = 1.0
    act_threshold: float = 0.7
    min_words_for_intent: int = 4
    events: list[VoiceEvent] = field(default_factory=list)
    on_intent: Callable[[str], Awaitable[None] | None] | None = None
    on_final: Callable[[str], Awaitable[None] | None] | None = None

    async def _addressed(self, text: str, partial: bool = False) -> tuple[float, float]:
        """P(addressed to agent). For partials, batch `intent_complete` in the
        same call and return the smaller of the two probabilities, so we only
        act early once the request itself is already clear."""
        if partial and risk_level(text, levels=2) == 1:
            return 0.0, 0.0  # consequential requests must wait for the full transcript
        questions = [dq.addressed_to_agent()]
        if partial:
            questions.append(INTENT_COMPLETE)
        t0 = time.perf_counter()
        try:
            decider = self.decider or LocalDecider()
            answers = await asyncio.wait_for(decider.decide(questions, text=text), 5.0)
            if len(answers) != len(questions) or any(
                a.name != q.name or a.probability is None or not 0 <= a.probability <= 1
                for a, q in zip(answers, questions)
            ):
                raise ValueError("Incomplete voice decision")
        except Exception:
            # A failed remote decision is not evidence that speech is for us.
            answers = await LocalDecider().decide(questions, text=text)
        return min(a.probability or 0.0 for a in answers), (time.perf_counter() - t0) * 1000

    async def _emit(self, cb, text: str) -> None:
        if cb is None:
            return
        r = cb(text)
        if asyncio.iscoroutine(r):
            await r

    async def run(self, chunks: AsyncIterator[tuple[bytes, int]]) -> list[VoiceEvent]:
        start = time.monotonic()
        vad: EnergyVAD | None = None
        last_partial = 0.0
        self._fired = False
        pending: asyncio.Task | None = None

        async def partial(pcm: bytes, rate: int) -> None:

            t0 = time.perf_counter()
            try:
                text = await self.stt.transcribe(pcm, rate)
            except Exception:
                return
            stt_ms = (time.perf_counter() - t0) * 1000
            ev = VoiceEvent("partial", text, time.monotonic() - start, stt_ms=stt_ms)
            self.events.append(ev)
            if self._fired or len(text.split()) < self.min_words_for_intent:
                return
            p, dms = await self._addressed(text, partial=True)
            if p >= self.act_threshold and not self._fired:
                self._fired = True
                self.events.append(VoiceEvent("intent", text, time.monotonic() - start, p, stt_ms, dms))
                await self._emit(self.on_intent, text)

        async def finish(pcm: bytes, rate: int) -> None:
            nonlocal pending
            # A late partial must never start an action after the final
            # transcript was rejected or the next utterance already began.
            if pending is not None:
                if not self._fired:
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
                pending = None
            await self._final(pcm, rate, start)
            self._fired = False

        try:
            async for pcm, rate in chunks:
                if vad is None:
                    vad = EnergyVAD(rate=rate)
                for ev in vad.feed(pcm):
                    if ev.kind == "start":
                        last_partial = time.monotonic()
                        self._fired = False
                    elif ev.kind == "speech" and not self._fired:
                        if time.monotonic() - last_partial >= self.partial_every_s and (pending is None or pending.done()):
                            last_partial = time.monotonic()
                            pending = asyncio.create_task(partial(ev.pcm, rate))
                    elif ev.kind == "end":
                        await finish(ev.pcm, rate)
            if vad is not None:
                for ev in vad.flush():
                    await finish(ev.pcm, vad.rate)
        finally:
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        return self.events

    async def _final(self, pcm: bytes, rate: int, start: float) -> None:
        t0 = time.perf_counter()
        try:
            text = await self.stt.transcribe(pcm, rate)
        except Exception as exc:
            self.events.append(VoiceEvent("ignored", f"stt failed: {exc}", time.monotonic() - start))
            return
        stt_ms = (time.perf_counter() - t0) * 1000
        if not text:
            return
        fired = self._fired
        p, dms = (1.0, 0.0) if fired else await self._addressed(text)
        kind = "final" if p >= 0.5 else "ignored"
        self.events.append(VoiceEvent(kind, text, time.monotonic() - start, p, stt_ms, dms))
        if kind == "final":
            if not self._fired:
                self._fired = True
                await self._emit(self.on_intent, text)
            await self._emit(self.on_final, text)
