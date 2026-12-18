"""Executor: runs validated commands as OS input (live) or prints them (dry-run)."""
from __future__ import annotations

import asyncio
import sys
from copy import deepcopy
from dataclasses import dataclass, field

from ..clock import SessionClock
from ..commands import Command
from ..safety.killswitch import KillSwitch
from ..types import Frame
from .events import HeldState, OSEvent, plan_events, release_all
from .mapping import Mapping

INPUT_VERBS = {"move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait"}


def type_refusal(n: int, limit: int) -> str | None:
    """Why a type line of `n` characters is refused where one line types at
    most `limit`, else None."""
    if n <= limit:
        return None
    return (
        f"type of {n} characters refused: this computer types at most {limit} characters in one "
        f"type line. Nothing was typed. Split the text into type lines of at most {limit} characters each."
    )


@dataclass
class ExecResult:
    command: Command
    events: list[OSEvent] = field(default_factory=list)
    posted_t: float | None = None  # session time the last OS event was posted
    injected: bool = False
    error: str | None = None


_STEP_DELAY = {"fast": 0.004, "balanced": 0.015, "deliberate": 0.12}


class Executor:
    def __init__(
        self,
        backend,
        clock: SessionClock,
        killswitch: KillSwitch | None = None,
        live: bool = False,
        action_speed: str = "balanced",
    ):
        name = getattr(backend, "name", None)
        if not live and name in ("windows", "quartz"):
            raise ValueError("native input backends require live=True")
        self.backend = backend
        self.clock = clock
        self.killswitch = killswitch or KillSwitch()
        self.live = live
        self.action_speed = action_speed.lower() if action_speed.lower() in _STEP_DELAY else "balanced"
        self.windows = name == "windows" or (not live and sys.platform == "win32")
        self.held = HeldState()

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        res = ExecResult(cmd)
        if cmd.verb not in INPUT_VERBS:
            res.posted_t = self.clock.now()
            return res
        if cmd.verb == "type":
            limit = getattr(self.backend, "max_type_chars", None)
            if isinstance(limit, int) and limit > 0:
                refusal = type_refusal(len(cmd.args.get("text", "")), limit)
                if refusal:
                    res.error = refusal
                    return res
        try:
            mapping = Mapping.for_frame(frame) if frame is not None else None
            res.events = plan_events(
                cmd, mapping, deepcopy(self.held), windows=self.windows, action_speed=self.action_speed
            )
        except Exception as exc:
            res.error = str(exc)
            if self.live:
                self.release_all()
            return res
        try:
            await self._post_events(res)
        except BaseException:
            self.release_all()
            raise
        if res.error:
            self.release_all()
        res.posted_t = self.clock.now()
        res.injected = self.live and res.error is None
        return res

    async def _post_events(self, res: ExecResult) -> None:
        prev: OSEvent | None = None
        typing = self.live and self.windows and res.command.verb == "type"
        target = None
        pause = _STEP_DELAY.get(self.action_speed, 0.015)
        for ev in res.events:
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            if ev.kind == "sleep":
                await asyncio.sleep(ev.ms / 1000.0)
                continue
            if self.live and prev is not None:
                if prev.kind == "mouse_move" and ev.kind in {"mouse_down", "scroll"}:
                    await asyncio.sleep(pause)  # let the target see hover
                if typing and prev.kind == "key_up":
                    await asyncio.sleep(min(pause, 0.04))  # Return or Tab may switch windows
            if typing and ev.kind != "key_up":
                window = self.backend.text_target()
                if target is not None and window != target:
                    res.error = "foreground window changed while typing"
                    self.killswitch.trigger(res.error)
                    break
                target = window
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            self._post(ev)
            prev = ev

    def _post(self, ev: OSEvent) -> None:
        self.backend.post(ev)
        if ev.kind == "key_down" and ev.key not in self.held.keys:
            self.held.keys.append(ev.key)
        elif ev.kind == "key_up" and ev.key in self.held.keys:
            self.held.keys.remove(ev.key)
        elif ev.kind == "mouse_down":
            self.held.button = ev.button
        elif ev.kind == "mouse_up":
            self.held.button = None

    def release_all(self) -> list[OSEvent]:
        # A failed SendInput must stay tracked for the session cleanup retry.
        released = []
        for ev in release_all(deepcopy(self.held)):
            try:
                self._post(ev)
                released.append(ev)
            except Exception:
                self.killswitch.trigger("failed to release held input")
        return released
