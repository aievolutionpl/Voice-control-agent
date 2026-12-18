"""Keep network, audio, model and input work off the Tk thread."""
from __future__ import annotations

import asyncio
import queue
import threading
from contextlib import aclosing
from dataclasses import dataclass, field

from .cli import _run_async, build_parser
from .config import Config
from .connections import openrouter_diagnostics
from .providers import ProviderError
from .quick_actions import run_action, suggest
from .routing import vision_probe
from .safety import KillSwitch
from .work_session import WorkSlot, stop_phrase


class Output:
    def __init__(self):
        self.events = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._brain = None

    def write(self, text):
        # Keep the plan visible. Full diagnostics remain available in the CLI.
        line = text.partition("] ")[2] if text.startswith("[") else text
        if line.startswith(("  gate: allow", "  would post:", "  posted:", "step_done ", "turn ", "say: ")):
            return
        self.events.put(("log", line))

    def record_usage(self, model: str, input_tokens: int, output_tokens: int, reported_usd: float | None = None) -> None:
        self.events.put(("usage", (model, input_tokens, output_tokens, reported_usd)))

    def emit_overlay(self, event: dict) -> None:
        self.events.put(("overlay", event))

    def set_brain(self, brain) -> None:
        with self._lock:
            self._brain = brain

    def steer(self, text: str) -> bool:
        with self._lock:
            if self._brain is None:
                return False
            self._brain.steer(text)
            return True

    def flush(self):
        pass


async def dictate(cfg: Config, stop: KillSwitch) -> str:
    """Capture a single utterance and let the user review it before running."""
    from .audio import make_stt, mic_chunks
    from .audio.vad import EnergyVAD
    from .providers._http import aclose_all

    vad = EnergyVAD()
    try:
        async with asyncio.timeout(30), aclosing(mic_chunks()) as chunks:
            async for data, rate in chunks:
                if stop.stopped:
                    return ""
                for event in vad.feed(data):
                    if event.kind == "end":
                        await chunks.aclose()
                        return await make_stt(cfg.stt, cfg).transcribe(event.pcm, rate)
    finally:
        await aclose_all()


@dataclass
class Job:
    kind: str
    cfg: Config
    text: str = ""
    live: bool = False
    voice: str = "marin"
    model: str = "gpt-realtime-2.1"
    pace: str = "Natural"
    share: queue.Queue = field(default_factory=lambda: queue.Queue(maxsize=1), repr=False)
    results: queue.Queue = field(default_factory=lambda: queue.Queue(maxsize=6), repr=False)
    work: WorkSlot = field(default_factory=WorkSlot, repr=False)

    async def execute(self, output: Output, stop: KillSwitch, muted: threading.Event):
        def emit(kind, value):
            output.events.put((kind, value))

        def log(line):
            emit("log", line + "\n")

        if stop.stopped:
            return "Stopped"
        if self.kind == "check":
            valid, models = await openrouter_diagnostics(self.cfg)
            emit("models", models)
            log(("Key valid." if valid else "Public catalog only. No key supplied.") +
                f" Found {len(models)} interactive vision models.")
            return "Key valid" if valid else "Catalog ready"
        if self.kind == "status":
            from .providers.codex import login_status
            status = await login_status()
            message = {"chatgpt": "Signed in with ChatGPT. Usage counts toward your Codex plan.",
                       "signed_out": "Choose Sign in to connect your ChatGPT plan.",
                       "api_key": "Codex is using API billing. Choose ChatGPT sign-in for a subscription."}
            log(message[status])
            return "Connected" if status == "chatgpt" else "Check sign-in"
        if self.kind == "claude_status":
            from .providers.claude_cli import login_status
            status = await login_status()
            message = {"claude": "Signed in with Claude Pro/Max. Usage counts toward your subscription.",
                       "signed_out": "Choose Sign in with Claude to connect your subscription.",
                       "api_key": "Claude Code is using an API key. Sign in with your Claude account for subscription use."}
            log(message[status])
            return "Connected" if status == "claude" else "Check sign-in"
        if self.kind == "probe":
            log(await vision_probe(self.cfg))
            return "Vision ready"
        if self.kind == "dictate":
            text = await dictate(self.cfg, stop)
            if not text:
                log("No speech detected. Check your input device and try again.")
                return "No speech"
            emit("draft", text)
            log("Dictation ready. Review the draft before starting.")
            return "Review draft"
        if self.kind == "mic_check":
            from .audio.check import check_microphone
            result = await check_microphone(stop, emit)
            log(result)
            return "Mic ready" if result.startswith("Microphone ready.") else "Check mic"
        if self.kind in ("gpt_live", "realtime", "turn"):
            failed = False

            def conversation_event(kind, text):
                nonlocal failed
                if kind == "error":
                    failed = True
                    self.work.cancel("Voice connection failed")
                if kind in {"partial_user", "user"} and stop_phrase(text):
                    self.work.cancel("Voice stop")
                emit(kind, text)

            if self.kind == "gpt_live":
                from .audio.gpt_live import converse
                await converse(self.cfg, stop, conversation_event, model=self.model, voice=self.voice,
                               muted=muted, share=self.share, results=self.results)
            elif self.kind == "realtime":
                from .audio.conversation import converse
                await converse(self.cfg, stop, conversation_event, model=self.model, voice=self.voice,
                               muted=muted, pace=self.pace, share=self.share, results=self.results)
            else:
                from .audio.turn_chat import converse
                await converse(self.cfg, stop, conversation_event, muted=muted)
            return "Check audio" if failed else "Ended"
        if self.kind == "suggest":
            selected = await suggest(self.text, self.cfg)
            if selected:
                emit("shortcut", selected)
                return "Review shortcut"
            log("No single shortcut matched. Choose a shortcut or use a screen task.")
            return "No match"
        if self.kind == "shortcut":
            ok = await run_action(self.text, live=self.live, stop=stop, emit=log,
                                  target=getattr(self.cfg, "window_target", None))
            return ("Sent" if self.live else "Previewed") if ok else "Not sent"
        if self.kind == "launch_app":
            from .os_tools import launch_app

            msg = launch_app(self.text, dry_run=not self.live)
            log(msg)
            return "Launched" if self.live else "Previewed"
        if self.kind == "team":
            from .team import team_plan
            role_slots = [
                ("1", 320, 260),
                ("2", 760, 320),
                ("3", 540, 460),
            ]
            seen_roles: dict[str, int] = {}

            def team_emit(role: str, msg: str) -> None:
                emit(role, msg)
                if getattr(self.cfg, "show_cursors", True):
                    idx = seen_roles.setdefault(role, len(seen_roles) % len(role_slots))
                    aid, px, py = role_slots[idx]
                    output.emit_overlay({
                        "op": "cursor",
                        "agent_id": aid,
                        "x": px,
                        "y": py,
                        "label": role,
                        "click": True,
                    })

            result = await team_plan(self.text, self.cfg, stop, team_emit)
            return "Plan ready" if result else "Stopped"
        if self.kind != "run":
            raise ValueError("Unknown task")
        args = build_parser().parse_args(["run", "--live" if self.live else "--dry-run"])
        args.text = self.text
        self.cfg.dry_run = not self.live
        async with asyncio.timeout(self.cfg.max_seconds):
            code = await _run_async(args, self.cfg, output=output, stop=stop)
        if code:
            return "Check activity"
        if self.cfg.provider == "fake:demo":
            log("Demo complete. No input was sent to your apps.")
        return "Completed" if self.live else "Previewed"

    async def run(self, output, stop, muted):
        """Cancel blocking capture or provider calls even if no more chunks arrive."""
        work = asyncio.create_task(self.execute(output, stop, muted))
        try:
            while not work.done() and not stop.stopped:
                await asyncio.wait({work}, timeout=0.05)
            if not work.done():
                # Live Windows sessions dismiss their confirmation dialog before cancellation.
                if self.kind in {"run", "shortcut", "gpt_live"}:
                    await asyncio.wait({work}, timeout=2)
                return "Stopped"
            return work.result()
        finally:
            if not work.done():
                work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    def result_state(self, output, stop, muted):
        state = "Check activity"
        try:
            state = asyncio.run(self.run(output, stop, muted))
        except asyncio.CancelledError:
            state = "Stopped"
        except TimeoutError:
            output.write("Time limit reached. Check the active window before retrying.\n")
            state = "Timed out"
        except ProviderError as exc:
            output.write(str(exc) + "\n")
        except Exception as exc:
            if self.kind in ("dictate", "turn", "realtime", "gpt_live", "mic_check"):
                output.write(f"Audio failed ({type(exc).__name__}). Check the microphone, model and credentials.\n")
            else:
                output.write(f"Request failed ({type(exc).__name__}). Check the provider and model settings.\n")
        return "Stopped" if stop.stopped else state

    def worker(self, output, stop, muted):
        state = "Check activity"
        try:
            state = self.result_state(output, stop, muted)
        finally:
            self.work.close()
            output.events.put(("end", state))
