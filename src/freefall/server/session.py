"""One app, one task store and at most one acting turn at a time."""

import asyncio
import json
import math
import struct
import sys
import uuid
from dataclasses import asdict
from io import BytesIO

from PIL import Image

from ..audio.stt import make_stt
from ..brain import BrainConfig
from ..capture.ring import FrameRing
from ..clock import SessionClock
from ..config import split_spec
from ..decide import Question, get_decider
from ..providers import get_provider
from ..tasks import TaskStore
from ..types import Frame
from .dispatch import DryRunOnly, SessionBrain, WireGate, WireSink, scripted

HEADER = struct.Struct(">BdI")
MODES = {"dry-run", "background", "drive"}

# Only known application identifiers select extra instructions. The raw
# identifier (or a page/window title) must never be part of a system prompt.
MAC_APPS = {
    "com.lemon.lvoverseas": "CapCut",
    "com.adobe.photoshop": "Photoshop",
    "com.apple.safari": "Browser",
    "com.google.chrome": "Browser",
    "com.microsoft.edgemac": "Browser",
    "org.mozilla.firefox": "Browser",
    "com.brave.browser": "Browser",
}


def live_checker(decider, vendor, planner):
    """Keep Live screen checks local unless a selected provider performs them."""
    services = {
        "openai-realtime": "openai", "realtime": "openai", "openai-responses": "openai",
        "openai-decisions": "openai", "decisions": "openai",
        "gemini-live": "gemini", "google": "gemini",
    }
    selected = {vendor, split_spec(planner)[0] if planner else vendor}
    allowed = {"local", "heuristic", "none", "fake"} | {services.get(v, v) for v in selected}
    checker, rest = split_spec(decider)
    if checker == "structured":
        checker, _ = split_spec(rest)
    return decider if services.get(checker, checker) in allowed else "local"


class Session:
    def __init__(self, cfg, ws=None):
        self.ws = ws
        self.local = ws is None
        # A connected Swift client controls its Mac, even if the server is on Windows.
        self.windows = self.local and sys.platform == "win32"
        self.cfg = cfg
        self.id = "s_" + uuid.uuid4().hex
        self.clock = SessionClock()
        self.ring = FrameRing(cfg.ring_size)
        self.tasks = TaskStore()
        self.mode = "dry-run"
        self.modes = {"dry-run"}
        self.consent = False
        self.serial = 0
        self.pending = {}
        self.audio = bytearray()
        self.job = None
        self.current = None
        self.stopping = False
        self.stopped = set()
        self.state = {}
        self.held = set()
        self.status = "Listening"
        self.fresh_after = None
        self.capture = None
        self.transcription = None
        self.display = 0
        self.live = None
        self.live_pending = None
        self._voice_only_pending = False
        # Set from session.create when the client limits itself to one app
        # (frames masked and cropped to its windows). The pointer lane needs
        # it: it must never see the whole display.
        self.target_app = None
        self.last_error = None
        self.capabilities = set()
        self.acted = []  # (t, verb, line) for every acknowledged mutating command
        self.media_seq = 0
        self.frame_guard = None  # optional per-frame privacy check (privacy.FrameGuard)
        self.ax_windows = []  # target window rects from the last ax.result, frame px
        self.ax_frame = None  # [w, h] of the frame those rects belong to
        self.guard_refresh = None
        self.guard_stopped = False
        self.telemetry = None  # also set by the bench for planner runs
        if getattr(cfg, "log_sessions", False):
            from ..telemetry import Telemetry

            self.telemetry = Telemetry(cfg.runs_dir, self.clock, session_id=self.id)

    async def emit(self, kind, **data):
        if self.ws is not None:
            await self.ws.send(
                json.dumps(
                    dict(
                        type=kind,
                        id="evt_" + uuid.uuid4().hex,
                        session=self.id,
                        ts=self.clock.now(),
                        data=data,
                    ),
                    allow_nan=False,
                )
            )

    async def emit_media(self, kind, payload):
        """Binary frame to the client (kind 3 = agent voice, PCM16 24 kHz)."""
        if self.ws is not None and payload:
            self.media_seq += 1
            await self.ws.send(HEADER.pack(kind, self.clock.now(), self.media_seq) + payload)

    async def label(self, value):
        if value in ("Paused", "Listening"):
            self.held.clear()
        if value != self.status:
            self.status = value
            await self.emit("computer.label.updated", label=value)

    async def request(self, key, kind, timeout, **data):
        future = self.pending[key] = asyncio.get_running_loop().create_future()
        try:
            await self.emit(kind, **data)
            return await asyncio.wait_for(future, timeout)
        except TimeoutError:
            return None
        finally:
            self.pending.pop(key, None)

    def resolve(self, key, value):
        future = self.pending.get(key)
        if future and not future.done():
            future.set_result(value)

    def validate_mode(self, mode):
        if mode not in MODES or mode not in self.modes:
            raise ValueError("mode unavailable on this client")
        if mode == "drive" and not self.consent:
            raise ValueError("drive requires explicit app consent")

    def scripted_ok(self, mode):
        """May a scripted model (fake:) send input in `mode`? Dry-run always.
        Otherwise only background mode for a client that limits capture and
        input to one declared app (`target_app`, e.g. FixtureApp in tests
        and benches): events then go to that app's pid and nowhere else."""
        return mode == "dry-run" or (mode == "background" and bool(self.target_app) and not self.local)

    async def create(self, data):
        modes = data.get("modes", [])
        displays = data.get("displays", [])
        if not isinstance(modes, list) or not isinstance(displays, list):
            raise ValueError("invalid session capabilities")
        if displays and (type(displays[0]["id"]) is not int or not 0 <= displays[0]["id"] <= 0xFFFFFFFF):
            raise ValueError("invalid display")
        self.modes = MODES.intersection(modes) | {"dry-run"}
        self.consent = data.get("drive_consent") is True
        self.mode = data.get("mode", "dry-run")
        self.validate_mode(self.mode)
        if data.get("displays"):
            self.display = data["displays"][0]["id"]
        self.capabilities = {c for c in data.get("capabilities", []) if isinstance(c, str)}
        target = data.get("target_app")
        if target is not None and not (isinstance(target, str) and len(target) <= 256 and target.isprintable()):
            raise ValueError("invalid target_app")
        self.target_app = target if isinstance(target, str) and target.strip() else None
        await self.emit(
            "session.created",
            session=self.id,
            brain="freefall/0.2",
            provider=self.cfg.provider,
            decider=self.cfg.decider,
        )
        await self.emit("computer.label.updated", label=self.status)

    def media(self, msg):
        kind, ts, seq = HEADER.unpack_from(msg)
        if not math.isfinite(ts) or ts < 0:
            raise ValueError('invalid timestamp')
        payload = msg[HEADER.size :]
        if kind == 2 and self.live is None and self.live_connecting():
            return  # never retain microphone data during sign-in for push-to-talk
        if kind == 1 and self.voice_only():
            return
        if kind == 2 and self.live is not None:
            if len(payload) % 2:
                raise ValueError("invalid PCM16")
            self.live.feed_audio(payload)
            return
        if kind == 2:
            if len(payload) % 2 or len(self.audio) + len(payload) > 24000 * 2 * 120:
                self.audio.clear()
                raise ValueError("invalid or oversized PCM16")
            self.audio.extend(payload)
            return
        if kind != 1 or (self.ring.newest() and seq <= self.ring.seq):
            raise ValueError("invalid frame kind or sequence")
        try:
            image = Image.open(BytesIO(payload), formats=["JPEG"])
        except Image.DecompressionBombError as exc:
            raise ValueError("frame too large") from exc
        with image as im:
            if im.width * im.height > 16000000:
                raise ValueError("frame too large")
            im.load()
            w, h = im.size
        if self.frame_guard is not None and not self.frame_guard(payload):
            # Dropped before the ring, so no model ever sees it. A tripped
            # guard ends Live and any task at once; a frame of a new size
            # (the capture region changed) needs fresh window rects.
            g = self.frame_guard
            work = None
            if g.tripped and not self.guard_stopped:
                self.guard_stopped = True
                work = self.stop_for_guard()
            elif not g.tripped and g.unknown and (self.guard_refresh is None or self.guard_refresh.done()):
                work = self.refresh_guard()
            if work is not None:
                try:
                    self.guard_refresh = asyncio.get_running_loop().create_task(work)
                except RuntimeError:
                    work.close()  # no event loop (unit tests)
            return
        prev = self.ring.newest()
        self.ring.push(
            Frame(
                payload,
                w,
                h,
                self.clock.now(),
                changed=not prev or prev.jpeg != payload,
                meta={"client_ts": ts, "display": self.display},
            ),
            seq=seq,
        )

    def guard_tripped(self):
        return self.frame_guard is not None and bool(self.frame_guard.tripped)

    async def listen(self, pcm):
        try:
            text = await make_stt(self.cfg.stt, self.cfg).transcribe(pcm, 24000)
            if text.strip() and not self.guard_tripped():
                await self.start(text)
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:300]  # local only, for logs and benches
            await self.emit(
                "error", code="audio", message="Cannot transcribe or start task"
            )

    async def receive(self, msg):
        if isinstance(msg, bytes):
            self.media(msg)
            return
        event = json.loads(msg)
        d = event["data"]
        if not isinstance(d, dict):
            raise ValueError("invalid event data")
        match event["type"]:
            case "media.frame.meta":
                if type(d["seq"]) is not int or ("display" in d and (
                    type(d["display"]) is not int or not 0 <= d["display"] <= 0xFFFFFFFF
                )):
                    raise ValueError("invalid frame metadata")
                for f in self.ring.latest(self.cfg.ring_size):
                    if f.seq == d["seq"]:
                        f.meta.update(
                            {
                                k: d[k]
                                for k in ("display", "scale", "changed_rect", "region", "windows")
                                if k in d
                            }
                        )
            case "input.audio.end":
                if (
                    not self.audio
                    or self.transcription
                    and not self.transcription.done()
                ):
                    raise ValueError("missing audio or busy")
                self.transcription = asyncio.create_task(self.listen(bytes(self.audio)))
                self.audio.clear()
            case "input.text.append":
                await self.start(d["text"])
            case "client.state":
                held = d.get("held", [])
                if not isinstance(held, list) or not all(isinstance(k, str) for k in held):
                    raise ValueError("invalid held keys")
                self.state.update(d)
                if "drive_consent" in d:
                    self.consent = d["drive_consent"] is True
                    if not self.consent and self.mode == "drive":
                        await self.stop()
                        self.mode = "dry-run"
            case "computer.command.results":
                for r in d["results"]:
                    if r["cmd_id"] == getattr(self, "cmd_id", None):
                        self.resolve(r["cmd_id"], r)
            case "confirm.reply":
                if d["confirm_id"] != getattr(self, "cmd_id", None):
                    self.resolve(d["confirm_id"], d["approved"] is True)
            case "computer.input.nack":
                await self.stop()
                if d.get("scope") == "escape":
                    await self.live_stop()  # Esc twice ends the live session too
            case "live.start":
                if self.live is None and not self.live_connecting():
                    # Keep receiving stop, consent changes and escape during authentication.
                    self.live_pending = asyncio.create_task(self._start_from_client(d))
                    await asyncio.sleep(0)
            case "live.stop":
                await self.live_stop()
            case "live.mute":
                if type(d.get("muted")) is not bool:
                    raise ValueError("invalid microphone state")
                if self.live is not None:
                    try:
                        await self.live.set_muted(d["muted"])
                    except Exception:
                        await self.live_stop(error="Live disconnected while changing microphone settings.")
            case "ax.result":
                self.resolve(d["query_id"], d)
            case "task.activate" | "task.dismiss" | "task.finish":
                key = int(d["task_id"])
                if not self.tasks.get(key):
                    raise ValueError("unknown task")
                if self.current == key or (
                    event["type"] == "task.activate"
                    and self.job
                    and not self.job.done()
                ):
                    await self.stop()
                if event["type"] == "task.activate":
                    await self.start(self.tasks.get(key).title, key=key)
                else:
                    self.tasks.done(key)
                    if event["type"] == "task.dismiss":
                        self.stopped.add(key)
                    else:
                        self.stopped.discard(key)
                    await self.publish_tasks()
            case _:
                raise ValueError("unknown event")

    def describe(self, t):
        if t is None:
            raise ValueError("unknown task")
        return dict(
            task_id=t.id,
            title=t.title,
            state="stopped" if t.id in self.stopped else t.status,
            notes=self.tasks.notes(t.id),
        )

    async def publish_tasks(self):
        for t in self.tasks.list():
            await self.emit("task.updated", **self.describe(t))

    def pointer(self):
        """The pointer lane, only for a remote client capturing one target app.

        A local session captures the whole display, so it never gets one.
        """
        if not self.cfg.pointer or self.local or not self.target_app:
            return None
        from ..point import get_pointer

        return get_pointer(self.cfg.pointer, self.cfg)

    def app_guidance(self):
        if not self.target_app or self.local:
            return ""
        from ..app_profiles import GUIDANCE

        family = MAC_APPS.get(self.target_app.lower(), "General")
        return "Stay inside the selected Mac app. " + GUIDANCE[family]

    def brain(self, provider=None, decider=None, planning=False):
        """planning=True: the provider writes the lines (a task), not the owner (`act`)."""
        cfg = self.cfg
        decision = get_decider(decider or cfg.decider, cfg)
        sink = WireSink(self, scripted=planning and scripted(provider or cfg.provider))
        sink.held.keys = list(self.state.get("held", []))
        # Direct Live commands already have resolved targets. They never need
        # another model for planning, including its credentials or setup.
        planner = None if self.live and not planning else get_provider(provider or cfg.provider, cfg)
        if hasattr(planner, "windows"):
            planner.windows = self.windows
        b = SessionBrain(
            provider=planner,
            decider=decision,
            ring=self.ring,
            executor=sink,
            clock=self.clock,
            tasks=self.tasks,
            gate=WireGate(self, decision),
            printer=lambda _: None,
            pointer=self.pointer(),
            telemetry=self.telemetry,
            config=BrainConfig(
                windows=self.windows,
                dry_run=self.mode == "dry-run",
                max_turns=cfg.max_turns,
                max_seconds=cfg.max_seconds,
                max_tokens=cfg.max_tokens,
                frames_per_turn=cfg.frames_per_turn,
                app_response_timeout_s=cfg.app_response_timeout_s,
                coordinate_space=cfg.coordinate_space,
            ),
        )
        if self.state:
            b.hints.append("Client state (untrusted): " + json.dumps(self.state)[:1024])
        if planning and (guidance := self.app_guidance()):
            b.hints.append(guidance)
        return b

    def idle(self):
        if self.voice_only():
            raise ValueError("stop the voice-only session and review the draft first")
        if self.guard_tripped():
            raise ValueError("screen access blocked")
        if self.stopping or (self.job and not self.job.done()) or (self.live and self.live.act_lock.locked()):
            raise ValueError("busy, stop the active task first")

    async def start(self, text, mode=None, provider=None, decider=None, key=None):
        self.idle()
        if not text.strip():
            raise ValueError("empty task")
        self.validate_mode(mode or self.mode)
        # A scripted planner (fake:demo and friends) replays fixed clicks and
        # keys without looking at the screen: never let them reach a real app.
        if scripted(provider or self.cfg.provider) and not self.scripted_ok(mode or self.mode):
            raise DryRunOnly()
        previous = self.mode
        self.mode = mode or self.mode
        try:
            b = self.brain(provider, decider, planning=True)
        except Exception:
            self.mode = previous
            raise
        t = self.tasks.activate(key) if key else self.tasks.add(text, activate=True)
        if self.telemetry:
            self.telemetry.event("task_start", task_id=t.id, mode=self.mode)
        self.stopped.discard(t.id)
        self.current = t.id
        self.job = asyncio.create_task(self.plan(b, t))
        return self.describe(t)

    async def fresh(self):
        barrier = self.fresh_after
        if barrier is not None:
            # Network frames are strictly ordered even when two receives fall
            # in one Windows clock tick. Local grabs can already be in flight
            # at stop time, so also check when their capture started.
            seq, stopped_at = barrier
            frame = await self.ring.wait_for(
                lambda f: f.seq > seq and (not self.local or f.t > stopped_at), 5
            )
            if frame is None or self.fresh_after is not barrier:
                raise ValueError("waiting for a fresh frame")
            self.fresh_after = None

    async def plan(self, b, t):
        outcome = "failed"
        try:
            await self.publish_tasks()
            await self.label("Thinking")
            async with asyncio.timeout(self.cfg.max_seconds):
                await self.fresh()
                result = await b.run(t.title)
            self.tasks.note(result.summary or result.status, t.id)
            # A completed task or an offline checker's neutral 0.5 does not
            # establish that the requested change is visible on screen.
            if self.mode == "dry-run" and result.status in {"done", "unverified"}:
                outcome = "previewed"
            elif result.status == "done":
                outcome = "verified" if (result.verified_p or 0) > 0.5 else "unverified"
            elif result.status == "unverified":
                outcome = "unverified"
            if result.status != "done":
                self.stopped.add(t.id)
                await self.emit(
                    "error",
                    code=result.status,
                    message="Task ended without verification",
                )
        except Exception:
            self.stopped.add(t.id)
            await self.emit("error", code="task", message="Task failed")
        self.tasks.done(t.id)
        self.current = None
        await self.publish_tasks()
        await self.label("Listening")
        return outcome

    # ------------------------------------------------------------- live mode
    def live_connecting(self):
        return self.live_pending is not None and not self.live_pending.done()

    def voice_only(self):
        return self._voice_only_pending or bool(self.live and getattr(self.live.backend, "voice_only", False))

    async def _start_from_client(self, data):
        try:
            await self.live_start(data.get("provider"), speak=data.get("speak") is True,
                                  voice=data.get("voice") or "marin", planner=data.get("planner"))
        except ValueError:
            pass  # live_start already sent a display-safe error

    async def live_start(self, provider=None, *, speak=False, voice="marin", planner=None):
        from ..live import LiveAgent, ProviderGrounder, Resolver, make_backend

        if self.live is not None or self.guard_tripped():
            return
        cfg = self.cfg
        spec = provider or cfg.live_provider
        if planner is not None and (not planner or planner != cfg.provider):
            error = "Desktop planner mismatch. Restart the brain with the selected planner."
            await self.emit("live.state", on=False, error=error)
            raise ValueError(error)
        backend = None
        self.audio.clear()
        try:
            vendor, _ = split_spec(spec)
            if vendor == "openai-live":
                if planner is not None or (self.job and not self.job.done()):
                    raise ValueError("GPT Live requires a separate voice-only session")
                self._voice_only_pending = True
            opts = {"silence_ms": cfg.live_silence_ms}
            if vendor in {"openai", "openai-realtime", "realtime", "openai-live"}:
                if voice not in ("marin", "cedar"):
                    raise ValueError("invalid voice")
                opts.update(speak=speak, voice=voice)
            backend = make_backend(spec, cfg, **opts)
            if getattr(backend, "voice_only", False):
                agent = LiveAgent(self, backend, None, None)
            else:
                grounder = None
                model = cfg.grounder
                if model == "auto":
                    model = "gemini-computer-use:gemini-3.5-flash-lite" if vendor in {"gemini", "gemini-live"} else ""
                if model:
                    grounder = ProviderGrounder(model, cfg)
                ax = self.ax_query if "ax.query" in self.capabilities else None
                checker = live_checker(cfg.decider, vendor, planner)
                decider = get_decider(checker, cfg)
                resolver = Resolver(ax, grounder, self.ring.newest, chooser=decider)
                agent = LiveAgent(self, backend, resolver, decider, planner=planner, checker=checker)
            await agent.start()
        except asyncio.CancelledError:
            if backend:
                await backend.close()
            raise
        except Exception:
            if backend:
                await backend.close()
            await self.emit("live.state", on=False, error="Cannot start Live. Check the API key, model and connection.")
            raise ValueError("live session failed to start") from None
        finally:
            self._voice_only_pending = False
        self.live = agent
        self.audio.clear()
        await self.emit("live.state", on=True, provider=backend.name, fps=backend.max_fps, audio_rate=24000)
        await self.label("Listening")

    async def live_stop(self, *, error=None):
        connecting = self.live_connecting() and self.live_pending is not asyncio.current_task()
        if connecting:
            self.live_pending.cancel()
            await asyncio.gather(self.live_pending, return_exceptions=True)
        agent, self.live = self.live, None
        if agent is not None:
            await agent.close()
        if agent is not None or connecting:
            await self.emit("live.state", on=False, provider=agent.backend.name if agent else None, error=error)

    async def ax_query(self):
        """Actionable elements of the session's target app (only that app when
        one is set; the frontmost app only without a target), in frame px."""
        key = "ax_" + uuid.uuid4().hex
        reply = await self.request(key, "ax.query", 2.0, query_id=key)
        if not reply:
            return None
        wins = reply.get("windows")
        self.ax_windows = [r for r in wins if isinstance(r, list)] if isinstance(wins, list) else []
        self.ax_frame = reply.get("frame")
        if self.frame_guard is not None:
            self.frame_guard.learn(self.ax_frame, self.ax_windows)
        return [e for e in reply.get("elements", []) if isinstance(e, dict)]

    async def refresh_guard(self):
        """Fetch window rects for the client's newest frame size; the guard
        keeps dropping frames until they arrive."""
        try:
            await self.ax_query()
        except Exception as exc:
            self.last_error = f"guard refresh: {type(exc).__name__}: {exc}"[:300]

    async def stop_for_guard(self):
        """The frame guard tripped: end Live and any running task now, so no
        further model call happens in this session."""
        self.last_error = f"frame guard tripped: {self.frame_guard.tripped}"
        await self.live_stop()
        await self.stop(False)

    async def live_act(self, lines, *, context="Direct commands"):
        """Live tool `act`: the same path as MCP act (safety gate, modes)."""
        if self.live is None or getattr(self.live.backend, "voice_only", False) or self.guard_tripped():
            return ["denied: screen control unavailable"]
        if self.job and not self.job.done():
            return ["busy: a delegated task is running (task stop to cancel it)"]
        self.validate_mode(self.mode)
        if self.live is not None and scripted(self.live.backend.name) and not self.scripted_ok(self.mode):
            return ["denied: " + DryRunOnly.MESSAGE]
        await self.fresh()
        try:
            return await self.brain(decider=self.live.checker).raw(lines, context=context)
        finally:
            await self.label("Listening")

    async def stop(self, notify=True):
        self.stopping = True
        try:
            self.audio.clear()
            if self.live is not None:
                self.live.cancel_tools()
            self.fresh_after = (self.ring.seq if self.ring.newest() else -1, self.clock.now())
            jobs = [j for j in (self.transcription, self.job)
                    if j and not j.done() and j != asyncio.current_task()]
            for job in jobs:
                job.cancel()
            if jobs:
                await asyncio.gather(*jobs, return_exceptions=True)
        finally:
            if self.current:
                self.stopped.add(self.current)
                self.tasks.done(self.current)
                self.current = None
            self.stopping = False
        if notify:
            await self.label("Paused")
            await self.publish_tasks()

    async def close(self):
        await self.stop(False)
        await self.live_stop()
        if self.capture:
            self.capture.stop()
        self.tasks.close()
        if self.telemetry:
            self.telemetry.close()

    async def call(self, op, **args):
        if self.voice_only() and op in {"observe", "decide", "act", "run_task"}:
            raise ValueError("no screen access during a voice-only session")
        if self.local and op == "run_task":
            self.validate_mode(args.get("mode") or self.mode)
        if (
            self.local
            and op in ("observe", "run_task", "act", "decide")
            and not self.capture
        ):
            from ..capture.backends import make_backend
            from ..capture.capturer import Capturer
            from ..capture.displays import pick_display

            self.capture = Capturer(
                make_backend("auto", self.cfg.exclude_bundle_ids),
                pick_display(self.cfg.display),
                self.clock,
                self.ring,
            ).start()
        if self.local and op in ("act", "decide") and not await self.ring.wait_first():
            raise ValueError("no screen frame")
        match op:
            case "observe":
                if not await self.ring.wait_first():
                    raise ValueError("no screen frame")
                f = self.ring.newest()
                return dict(
                    jpeg=f.b64(),
                    seq=f.seq,
                    label=self.status,
                    mode=self.mode,
                    tasks=await self.call("tasks"),
                )
            case "tasks":
                return [self.describe(t) for t in self.tasks.list()]
            case "task_status":
                return self.describe(self.tasks.get(args["id"]))
            case "set_mode":
                self.idle()
                self.validate_mode(args["mode"])
                self.mode = args["mode"]
                return dict(mode=self.mode)
            case "stop":
                await self.stop()
                return dict(stopped=True)
            case "run_task":
                return await self.start(**args)
            case "act":
                self.idle()
                self.validate_mode(self.mode)

                async def act():
                    await self.fresh()
                    return await self.brain().raw(args["lines"])

                self.job = asyncio.create_task(act())
                try:
                    return await self.job
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                    raise ValueError("interrupted")
                finally:
                    await self.label("Listening")
            case "decide":
                answers = await get_decider(self.cfg.decider, self.cfg).decide(
                    [Question(**q) for q in args["questions"]],
                    images=self.ring.latest(),
                )
                return [asdict(a) for a in answers]
            case _:
                raise ValueError("unknown operation")
