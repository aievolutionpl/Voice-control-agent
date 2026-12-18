"""freefall run | doctor | replay | bench"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from contextlib import ExitStack
from copy import copy
from pathlib import Path

from . import __version__
from .config import Config, load_config, split_spec

DEFAULT_PING_MODELS = {
    "openai": "openai:gpt-6-luna",
    "anthropic": "anthropic:claude-haiku-5-5",
    "gemini": "gemini:gemini-3.1-flash-lite",
    "openrouter": "openrouter:google/gemini-3.1-flash-lite",
}


# --------------------------------------------------------------------- helpers
def _apply_key_envs(cfg: Config, pairs: list[str] | None) -> None:
    for pair in pairs or []:
        vendor, sep, env = pair.partition("=")
        if not sep or not env:
            raise SystemExit(f"--key-env expects VENDOR=ENV_NAME, got {pair!r}")
        cfg.set_key_env(vendor.strip().lower(), env.strip())


def _config_from_args(args) -> Config:
    overrides = {
        "provider": getattr(args, "provider", None),
        "decider": getattr(args, "decider", None),
        "max_turns": getattr(args, "max_turns", None),
        "fps": getattr(args, "fps", None),
        "display": getattr(args, "display", None),
        "stt": getattr(args, "stt", None),
        "runs_dir": getattr(args, "runs_dir", None),
        "pointer": getattr(args, "pointer", None),
    }
    # A spare OpenAI voice key must never enable a second remote screen reader.
    cfg = load_config(getattr(args, "config", None), overrides, local_checks=args.cmd == "run")
    if getattr(args, "exclude_app", None):
        cfg.exclude_bundle_ids = list(cfg.exclude_bundle_ids) + list(args.exclude_app)
    _apply_key_envs(cfg, getattr(args, "key_env", None))
    if getattr(args, "profile", None):
        from .routing import apply_profile
        try:
            apply_profile(cfg, getattr(args, "text", "") or "", args.profile)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    for name in ("windows_hints", "confirm_every", "guide_only"):
        if getattr(args, name, False):
            setattr(cfg, name, True)
    if getattr(args, "no_window_mask", False):
        cfg.window_mask = False
    if getattr(args, "speed", None):
        cfg.action_speed = args.speed
    if getattr(args, "cdp_port", None):
        cfg.cdp_port = args.cdp_port
    return cfg


def _vendor_has_key(cfg: Config, spec: str) -> bool:
    vendor, rest = split_spec(spec)
    if vendor in {"local", "heuristic", "none", "fake"}:
        return True
    if vendor in {"openai", "openai-decisions", "decisions"}:
        return cfg.api_key("openai") is not None
    if vendor in {"jf", "jev", "typesafe"}:
        return cfg.api_key("typesafe") is not None
    if vendor == "structured":
        return _vendor_has_key(cfg, rest)
    if vendor in {"ollama", "lmstudio", "vllm", "openai-compatible", "codex", "claude-cli"}:
        return True
    key_vendor = {
        "claude": "anthropic", "google": "gemini", "gemini-live": "gemini", "gemini-computer-use": "gemini",
        "openai-realtime": "openai", "realtime": "openai",
    }.get(
        vendor, vendor
    )
    return cfg.api_key(key_vendor) is not None


# ---------------------------------------------------------------------- doctor
def _perm_checks() -> list[tuple[str, str, str]]:
    if sys.platform == "win32":
        from .act.interrupt import UserInputMonitor
        from .act.windows import WindowsBackend
        from .safety import KillSwitch

        rows = []
        try:
            WindowsBackend()
            rows.append(("SendInput", "available", "no input sent, elevated windows may block input"))
        except Exception as exc:
            rows.append(("SendInput", "ERROR", str(exc)))
        monitor = UserInputMonitor(KillSwitch()).start()
        monitor.stop()
        rows.append(("Input hooks", "ERROR" if monitor.error else "ok", monitor.error or "stop on user input"))
        try:
            import sounddevice as sd

            device = sd.query_devices(kind="input")
            rows.append(("Microphone", "detected", device["name"]))
        except Exception:
            rows.append(("Microphone", "unavailable", "check Windows microphone access and install the voice extra"))
        return rows
    rows = []
    try:
        import Quartz as Q

        rows.append(("Screen Recording", "ok" if Q.CGPreflightScreenCaptureAccess() else "MISSING", "capture"))
        rows.append(("Input Monitoring", "ok" if Q.CGPreflightListenEventAccess() else "MISSING", "user-input interrupt, Esc x2"))
        rows.append(("Post events", "ok" if Q.CGPreflightPostEventAccess() else "MISSING", "--live injection"))
    except Exception as exc:
        rows.append(("Quartz", f"ERROR {exc}", ""))
    from .act.ax import is_trusted

    rows.append(("Accessibility", "ok" if is_trusted() else "MISSING", "AX inspect, --live injection"))
    try:
        import AVFoundation as AV

        status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio)
        names = {0: "not asked yet", 1: "restricted", 2: "DENIED", 3: "ok"}
        rows.append(("Microphone", names.get(int(status), str(status)), "--voice"))
    except Exception as exc:
        rows.append(("Microphone", f"unknown ({type(exc).__name__})", "--voice"))
    return rows


async def _ping(spec: str, cfg: Config) -> str:
    from .providers import get_provider
    from .providers.base import Message

    try:
        p = get_provider(spec, cfg)
        t0 = time.perf_counter()
        first = None
        text = ""
        async for chunk in p.stream([Message("user", "Reply with the single word: ok")], max_tokens=20):
            if first is None:
                first = (time.perf_counter() - t0) * 1000
            text += chunk
        total = (time.perf_counter() - t0) * 1000
        return f"ok  first token {first or 0:.0f} ms, total {total:.0f} ms, reply {text.strip()[:20]!r}"
    except Exception as exc:
        return f"FAIL {type(exc).__name__}: {str(exc)[:160]}"


async def _local_servers(cfg: Config) -> list[tuple[str, str]]:
    import httpx

    out = []
    async with httpx.AsyncClient(timeout=0.5) as c:
        for vendor in ("ollama", "lmstudio", "vllm"):
            url = cfg.base_url(vendor)
            try:
                r = await c.get(f"{url}/models")
                n = len(r.json().get("data", [])) if r.status_code == 200 else 0
                out.append((vendor, f"reachable at {url} ({n} models)"))
            except Exception:
                out.append((vendor, f"not running ({url})"))
    return out


KEY_ENV_FOR = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY",
               "openrouter": "OPENROUTER_API_KEY"}
PERM_PANES = {
    "Screen Recording": ("Privacy_ScreenCapture", "Screen & System Audio Recording",
                         "Freefall cannot see the screen, so the model gets no frames."),
    "Accessibility": ("Privacy_Accessibility", "Accessibility",
                      "Freefall cannot press buttons or type in live mode."),
    "Input Monitoring": ("Privacy_ListenEvent", "Input Monitoring",
                         "Esc twice (the stop key) and stop-on-touch do not work."),
    "Post events": ("Privacy_Accessibility", "Accessibility",
                    "live mode cannot post clicks or keys."),
}


def _host_app() -> str:
    """Plain name of the app that owns this terminal's permissions."""
    term = os.environ.get("TERM_PROGRAM", "")
    return {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm", "vscode": "Visual Studio Code (or Cursor)",
            "WezTerm": "WezTerm", "ghostty": "Ghostty", "WarpTerminal": "Warp"}.get(term, term or "your terminal app")


def doctor_fixes(perms: list[tuple[str, str, str]], key_vendors: set[str], local_up: set[str], cfg: Config,
                 host_app: str = "your terminal app") -> list[str]:
    """Plain-word fixes for what `doctor` found. Empty list = nothing to fix."""
    fixes: list[str] = []
    for name, status, _why in perms:
        if name in {"Input hooks", "SendInput"} and status == "ERROR":
            fixes.append(f"{name} unavailable. Use an unlocked, interactive Windows desktop without elevation.")
        if name == "Microphone":
            if status == "DENIED":
                fixes.append(f"Microphone is blocked for {host_app}. Only needed for --voice. Turn it on in "
                             "System Settings > Privacy & Security > Microphone, then restart the app.")
            continue
        if status == "ok" or name not in PERM_PANES:
            continue
        pane, label, effect = PERM_PANES[name]
        fixes.append(f"{name} is off, so {effect} Open System Settings > Privacy & Security > {label}, turn on "
                     f"{host_app}, then quit and reopen it. Shortcut: "
                     f"open 'x-apple.systempreferences:com.apple.preference.security?{pane}'")
    vendor, _ = split_spec(cfg.provider)
    usable = bool(key_vendors) or bool(local_up)
    if not usable:
        fixes.append("No model is reachable: no API key in the environment and no local server running. Pick one: "
                     "set the OPENROUTER_API_KEY environment variable or start Ollama (ollama serve). "
                     "To try it with no model at all: "
                     "freefall run --provider fake:demo --text hi")
    elif not _vendor_has_key(cfg, cfg.provider):
        env = KEY_ENV_FOR.get(vendor, f"the {vendor} key")
        alt = next((DEFAULT_PING_MODELS[v] for v in DEFAULT_PING_MODELS if v in key_vendors), None)
        hint = f", or use a model you have a key for: --provider {alt}" if alt else ""
        fixes.append(f"The configured model {cfg.provider} needs {env}, which is not set. "
                     f"Export {env}=...{hint}.")
    return fixes


def doctor_notes(cfg: Config) -> list[str]:
    """Things that work but could be better. Not problems."""
    notes = []
    if not _vendor_has_key(cfg, cfg.decider):
        notes.append(f"The safety checker {cfg.decider} has no key, so Voice-control-agent uses the offline 'local' checker. "
                     "Set the key for the selected checker or choose --decider local.")
    return notes


def pointer_check(cfg: Config, probe=None) -> tuple[str, str | None]:
    """(status line, fix or None) for the pointer lane. Sends no frames."""
    if not cfg.pointer or cfg.pointer.strip().lower() in ("off", "none"):
        return "off (optional: FREEFALL_POINTER=dexter and FREEFALL_DEXTER_URL=ws://host:port/ws)", None
    from .point import PointerError, pointer_url
    from .point.dexter import cleartext_remote
    from .point.dexter import probe as dexter_probe

    try:
        url = pointer_url(cfg.pointer, cfg)
    except PointerError as exc:
        return f"MISCONFIGURED: {exc}", f"The pointer lane is on but {exc}."
    try:
        status = asyncio.run((probe or dexter_probe)(url, cfg.api_key("dexter")))
    except PointerError as exc:
        return f"NOT REACHABLE: {exc}", (
            f"The pointer lane is on but no dexter-server answers at {url}. Start one (on a Mac: "
            "dexter-server serve --host 127.0.0.1 --port 8770 --device mlx), fix FREEFALL_DEXTER_URL, "
            "or unset FREEFALL_POINTER.")
    line = f"{url} ok, {status}"
    if cleartext_remote(url):
        line += " (WARNING: ws:// to another host sends app frames unencrypted; use wss:// or an SSH tunnel)"
    return line + ". Frames flow only from a client with a target app.", None


def _port_open(host: str, port: int) -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def cmd_doctor(args) -> int:
    cfg = _config_from_args(args)
    print(f"Voice-control-agent {__version__} doctor\n")
    if args.openrouter:
        from .connections import openrouter_diagnostics

        try:
            checked, models = asyncio.run(openrouter_diagnostics(cfg))
        except Exception as exc:
            print(f"OpenRouter: {exc}")
            return 1
        print("OpenRouter key: " + ("valid" if checked else "not set (public catalog only)"))
        print(f"{len(models)} vision models available for interactive use")
        vendor, current = split_spec(cfg.provider)
        if vendor == "openrouter":
            print(f"Configured model {current}: " + ("listed" if current in models else "not listed"))
        return 0
    print("Desktop capabilities and permissions:")
    perms = _perm_checks()
    for name, status, why in perms:
        print(f"  {name:<17} {status:<14} {why}")
    try:
        from .capture.displays import cursor_position, list_displays

        print("\nDisplays:")
        for d in list_displays():
            main = " main" if d.is_main else ""
            print(f"  id {d.display_id}{main}: origin ({d.x:.0f},{d.y:.0f}) {d.width_pt:.0f}x{d.height_pt:.0f} pt @{d.scale:g}x")
        cx, cy = cursor_position()
        print(f"  cursor at ({cx:.0f},{cy:.0f})")
    except Exception as exc:
        print(f"\nDisplays: error {exc}")
    print("\nProvider keys (env var names only, values never printed):")
    for vendor in ("openai", "anthropic", "gemini", "openrouter", "openai-compatible", "typesafe", "deepgram"):
        src = cfg.api_key_source(vendor)
        status = f"found in ${src}" if src else "missing (" + " | ".join(cfg.key_envs.get(vendor, [])) + ")"
        print(f"  {vendor:<18} {status}")
    print("\nLocal OpenAI-compatible servers:")
    local = asyncio.run(_local_servers(cfg))
    for vendor, status in local:
        print(f"  {vendor:<18} {status}")
    print(f"\nConfigured: provider={cfg.provider} decider={cfg.decider} stt={cfg.stt}")
    try:
        import tkinter  # noqa: F401
        tk_status = "available"
    except Exception as exc:
        tk_status = f"unavailable ({type(exc).__name__})"
    print(f"Desktop GUI (Tkinter): {tk_status}")
    from .browser_cdp import find_browser_executable
    browser_exe = find_browser_executable()
    cdp_up = _port_open("127.0.0.1", cfg.cdp_port)
    print(
        "AI Browser (CDP): "
        + (f"{Path(browser_exe).name} found" if browser_exe else "Chrome/Edge/Brave not found")
        + (f" · CDP live on 127.0.0.1:{cfg.cdp_port}" if cdp_up else f" · CDP offline (port {cfg.cdp_port})")
    )
    brain_up = _port_open("127.0.0.1", 8765)
    print("Brain on 127.0.0.1:8765: " + ("running" if brain_up else
          "not running (optional: freefall serve)"))
    if args.ping:
        print("\nPing (tiny text request, a fraction of a cent each):")
        specs = args.ping_spec or [s for v, s in DEFAULT_PING_MODELS.items() if cfg.api_key(v)]
        for spec in specs:
            print(f"  {spec:<40} {asyncio.run(_ping(spec, cfg))}")
    point_line, point_fix = pointer_check(cfg)
    print(f"Pointer lane: {point_line}")
    keys = {v for v in KEY_ENV_FOR if cfg.api_key(v)}
    up = {v for v, s in local if s.startswith("reachable")}
    fixes = doctor_fixes(perms, keys, up, cfg, _host_app())
    if point_fix:
        fixes.append(point_fix)
    for note in doctor_notes(cfg):
        print(f"\nNote: {note}")
    if not fixes:
        print("\nAll good. Try a safe dry run: freefall run --text \"open the Downloads folder\"")
    else:
        print(f"\nTo fix ({len(fixes)}):")
        for i, fix in enumerate(fixes, 1):
            print(f"  {i}. {fix}")
    return 0


# ------------------------------------------------------------------------- run
async def _run_async(args, cfg: Config, *, output=None, stop=None) -> int:
    from .providers._http import aclose_all
    try:
        with ExitStack() as cleanup:
            return await _session(args, cfg, cleanup, output, stop)
    finally:
        # Optional routing may open a connection before display setup succeeds.
        await aclose_all()


async def _session(args, cfg: Config, cleanup: ExitStack, output, stop) -> int:
    from .act.executor import Executor
    from .act.quartz import DryRunBackend, QuartzBackend
    from .brain import Brain, BrainConfig, Printer, timing_table
    from .capture.backends import make_backend
    from .capture.capturer import Capturer
    from .capture.displays import cursor_position, pick_display
    from .capture.gate import ChangeGate
    from .capture.ring import FrameRing
    from .clock import SessionClock
    from .decide import get_decider
    from .providers import get_provider
    from .routing import refine_with_jev
    from .safety import KillSwitch, SafetyGate, terminal_confirm
    from .tasks import TaskStore
    from .telemetry import Telemetry

    live = bool(args.live)
    clock = SessionClock()
    windows = sys.platform == "win32"
    out = Printer(clock, output)
    if live and (split_spec(cfg.provider)[0] == "fake" or (windows and args.no_tap)):
        out("live mode requires a real provider and input monitoring")
        return 2
    tele = Telemetry(cfg.runs_dir, clock)
    cleanup.callback(tele.close)
    out(f"Voice-control-agent {__version__} | mode={'LIVE' if live else 'dry-run (nothing is injected)'} | session {tele.session_id}")

    if args.text and not (args.voice or args.voice_file):
        route = await refine_with_jev(cfg, args.text, getattr(cfg, "available_models", None))
        if route.reason.startswith("Jev"):
            out(route.reason)
    if stop and stop.stopped:
        return 1
    provider = get_provider(cfg.provider, cfg)
    if windows and hasattr(provider, "windows"):
        provider.windows = True
    decider_spec = "local" if split_spec(cfg.provider)[0] == "fake" else cfg.decider
    if not _vendor_has_key(cfg, decider_spec):
        out(f"decider {decider_spec}: key missing, using offline 'local' decider")
        decider_spec = "local"
    # The optional limit covers planner requests only. A decision provider
    # has its own usage and must not change the planner's budget state.
    decision_cfg = copy(cfg)
    decision_cfg.router_budget_usd = 0
    decider = get_decider(decider_spec, decision_cfg)
    out(f"provider={provider.name} decider={getattr(decider, 'name', decider_spec)}")
    tele.event("session", version=__version__, live=live, provider=provider.name, decider=decider_spec,
               config={k: v for k, v in cfg.public_dict().items() if k not in {"key_envs", "base_urls"}})

    target = getattr(cfg, "window_target", None)
    profile = ""
    mask_rects = None
    try:
        if target is not None:
            from .app_profiles import family_for
            from .window_target import focus_display, target_rects
            if not windows:
                raise ValueError("Window selection requires Windows.")
            display = focus_display(target, cfg.display)
            profile = family_for(target.exe)
            use_mask = bool(getattr(cfg, "window_mask", True))
            if use_mask:
                mask_rects = lambda t=target: target_rects(t)
                out(f"Focused window · {profile} / masked window capture")
            else:
                out(f"Focused window · {profile} / full display capture")
        else:
            display = pick_display(cfg.display)
        backend = make_backend(args.capture_backend, cfg.exclude_bundle_ids)
    except Exception as exc:
        out(f"capture unavailable: {exc}")
        return 2
    ring = FrameRing(cfg.ring_size)
    capturer = Capturer(
        backend, display, clock, ring, fps=cfg.fps, max_edge=cfg.max_edge, jpeg_quality=cfg.jpeg_quality,
        gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s),
        boost_after_action=windows and live and output is not None and args.fps is None,
        mask_rects=mask_rects,
    )
    cadence = "baseline" if capturer.boost_after_action else "max"
    out(f"capture: {backend.name} display {display.display_id} {display.width_pt:.0f}x{display.height_pt:.0f} pt "
        f"@{display.scale:g}x, <= {cfg.max_edge} px, {cfg.fps:g} fps {cadence}, change-gated")
    killswitch = stop or KillSwitch()
    win = None
    if windows:
        from .act.windows import WindowsBackend
        from .windows_session import WindowsSession

        win = WindowsSession(killswitch)
        if target is not None:
            win.target = target
    win_bg = bool(windows and target is not None and getattr(cfg, "windows_background", False))
    if windows and live:
        from ._win32 import is_foreground_elevated

        if is_foreground_elevated():
            out("note: foreground window is elevated (Administrator); Esc twice will not fire while it has focus.")
    exec_backend = DryRunBackend()
    if live:
        exec_backend = WindowsBackend(target=target, background=win_bg) if target is not None else (
            WindowsBackend() if windows else QuartzBackend())
    executor = Executor(exec_backend, clock, killswitch, live=live,
                        action_speed=getattr(cfg, "action_speed", "balanced"))
    gate = SafetyGate(decider, threshold=cfg.risk_threshold, timeout_s=cfg.risk_timeout_s, mode=cfg.risk_check,
                      confirm=win.confirm if win else terminal_confirm, live=live, windows=windows,
                      confirm_every=cfg.confirm_every)
    tasks = TaskStore(Path(cfg.data_dir) / "tasks.sqlite", session=tele.session_id)
    cleanup.callback(tasks.close)
    from .act.ax import element_chain

    brain = Brain(
        provider=provider, decider=decider, ring=ring, executor=executor, gate=gate, clock=clock,
        telemetry=tele, tasks=tasks, killswitch=killswitch, printer=out, cursor=cursor_position,
        ax_chain=None if windows else element_chain,
        on_usage=getattr(output, "record_usage", None),
        on_overlay=getattr(output, "emit_overlay", None),
        config=BrainConfig(max_turns=cfg.max_turns, max_seconds=cfg.max_seconds, max_tokens=cfg.max_tokens,
                           frames_per_turn=cfg.frames_per_turn, app_response_timeout_s=cfg.app_response_timeout_s,
                           coordinate_space=cfg.coordinate_space,
                           windows=windows, windows_hints=windows and cfg.windows_hints, app_profile=profile,
                           dry_run=not live, show_events=not args.quiet,
                           guide_only=getattr(cfg, "guide_only", False),
                           windows_background=win_bg,
                           action_speed=getattr(cfg, "action_speed", "balanced"),
                           browser_cdp=getattr(cfg, "browser_cdp", True) and split_spec(cfg.provider)[0] != "fake",
                           cdp_port=getattr(cfg, "cdp_port", 9222),
                           show_cursors=getattr(cfg, "show_cursors", True)),
    )

    monitor = None
    if not args.no_tap:
        from .act.interrupt import UserInputMonitor

        loop = asyncio.get_running_loop()
        interrupt = win.user_input if win else lambda kind: loop.call_soon_threadsafe(brain.interrupt, f"user {kind}")
        monitor = UserInputMonitor(
            killswitch,
            on_user_input=interrupt if live else None,
            on_kill=lambda: loop.call_soon_threadsafe(out, "KILL SWITCH: Esc x2, stopping"),
        ).start()
        cleanup.callback(monitor.stop)
        brain.user_idle = monitor.idle_for
        if monitor.error:
            out(f"warning: {monitor.error}; Esc x2 and user-input interruption are OFF")
            if live:
                out("refusing --live without a working input monitor")
                return 2
        else:
            behavior = "stops" if windows else "pauses"
            out("Esc twice within 1 s stops everything" + (f"; your input {behavior} the agent" if live else ""))

    if killswitch.stopped or (target is not None and not win.in_focus()):
        out("Stopped before capture. Check the selected window.")
        return 1
    capturer.start()
    cleanup.callback(capturer.stop)
    watcher = asyncio.create_task(win.watch(asyncio.current_task(), capturer, live)) if win else None

    task_text = args.text
    voice_task = None
    if hasattr(output, "set_brain"):
        output.set_brain(brain)
    try:
        if args.voice or args.voice_file:
            task_text = await _voice_start(args, cfg, decider, brain, out)
            if task_text is None:
                out("no utterance addressed to the agent; nothing to do")
                return 1
            voice_task = brain._voice_task  # type: ignore[attr-defined]
            if args.profile == "Auto":
                # The CLI can begin on a partial utterance. Select once from
                # that first intent and retain the same account for the task.
                from .routing import apply_profile
                previous = cfg.provider
                route = apply_profile(cfg, task_text, "Auto")
                route = await refine_with_jev(cfg, task_text)
                if cfg.provider != previous:
                    provider = brain.provider = get_provider(cfg.provider, cfg)
                    if windows and hasattr(provider, "windows"):
                        provider.windows = True
                    capturer.max_edge = cfg.max_edge
                    brain.cfg.max_tokens = cfg.max_tokens
                    if decider_spec == "structured:" + previous:
                        decision_cfg.provider = cfg.provider
                        decision_cfg.decider = cfg.decider
                        brain.decider = gate.decider = get_decider(cfg.decider, decision_cfg)
                out(f"voice route: {route.profile} / {provider.name}")
                tele.event("voice_route", profile=route.profile, provider=provider.name)
        if not task_text:
            out("nothing to do: pass --text or --voice/--voice-file")
            return 2
        out(f"task: {task_text}")
        result = await brain.run(task_text)
    except asyncio.CancelledError:
        if not killswitch.stopped:
            raise
        out(f"stopped: {killswitch.reason}")
        return 1
    except KeyboardInterrupt:
        killswitch.trigger("Ctrl+C")
        raise
    finally:
        if hasattr(output, "set_brain"):
            output.set_brain(None)
        executor.release_all()
        if watcher:
            watcher.cancel()
        if voice_task:
            voice_task.cancel()
            await asyncio.gather(voice_task, return_exceptions=True)
    if hasattr(provider, "usage_summary"):
        out(provider.usage_summary())
    if getattr(provider, "_priced", 0) > 0 and hasattr(output, "record_usage"):
        try:
            output.record_usage(provider.name, 0, 0, float(provider._cost))
        except Exception:
            pass
    if result.status == "unverified":
        out(f"result: unverified after {result.turns} turn(s), {result.commands} command(s); "
            f"model claimed: {result.summary}")
        out(f"  why: {result.error}")
    else:
        out(f"result: {result.status} after {result.turns} turn(s), {result.commands} command(s)"
            + (f": {result.summary}" if result.summary else "") + (f" [{result.error}]" if result.error else ""))
    if output is None:
        out.raw("\nPer-action clocks (ms): obs=observation net=transport inf=inference line=writing the line "
              "disp=dispatch app=app response fb=feedback")
        out.raw(timing_table(result.timings))
        cs = capturer.stats
        out.raw(f"\ncapture: {cs['grabs']} grabs, {cs['kept']} kept by change gate, last grab {cs['grab_ms']} ms, "
              f"encode {cs['encode_ms']} ms" + (f", errors {cs['errors']} ({capturer.last_error})" if cs["errors"] else ""))
        out.raw(f"log: {tele.path}")
    elif capturer.last_error:
        out(f"capture error: {capturer.last_error}")
    ok = {"done"} if live else {"done", "max_turns", "unverified"}  # A turn limit never confirms success.
    return 0 if result.status in ok else 1


async def _voice_start(args, cfg: Config, decider, brain, out):
    """Start the voice pipeline; return the first utterance addressed to us
    (possibly a partial, before the user finished speaking)."""
    from .audio import VoicePipeline, make_stt, mic_chunks, wav_chunks

    stt = make_stt(cfg.stt, cfg)
    first: asyncio.Future = asyncio.get_running_loop().create_future()

    def on_intent(text: str) -> None:
        out(f"voice intent: {text!r}")
        brain.task_from_partial = True
        if not first.done():
            first.set_result(text)

    def on_final(text: str) -> None:
        out(f"voice final: {text!r}")
        brain.add_utterance(text)

    pipe = VoicePipeline(stt, decider, partial_every_s=cfg.partial_every_s, on_intent=on_intent, on_final=on_final)
    source = wav_chunks(args.voice_file, realtime=True) if args.voice_file else mic_chunks()
    out(f"voice: {'file ' + args.voice_file if args.voice_file else 'microphone'} -> VAD -> {stt.name}")

    async def run_pipe():
        try:
            await pipe.run(source)
        except Exception as exc:
            if not first.done():
                first.set_exception(exc)
            return
        if not first.done():
            first.set_result(None)

    task = asyncio.create_task(run_pipe())
    brain._voice_task = task  # type: ignore[attr-defined]
    try:
        return await first
    except BaseException:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise


def cmd_run(args) -> int:
    cfg = _config_from_args(args)
    if args.live:
        if split_spec(cfg.provider)[0] == "fake":
            print(f"refusing --live: {cfg.provider} is a scripted model that does not look at the screen, "
                  "so it runs in dry-run only. Pick a real model for --live.")
            return 2
        if sys.platform == "win32" and args.no_tap:
            print("refusing --live without the Windows input monitor")
            return 2
        cfg.dry_run = False
        if not args.yes_live:
            print("LIVE mode moves your mouse and types on this computer. Esc twice stops it.")
            if input("Type 'live' to continue: ").strip() != "live":
                print("aborted")
                return 2
    try:
        return asyncio.run(_run_async(args, cfg))
    except KeyboardInterrupt:
        print("\nstopped (Ctrl+C); held keys released")
        return 130


# ---------------------------------------------------------------------- replay
def cmd_replay(args) -> int:
    from .brain import timing_table
    from .clock import ActionTiming
    from .telemetry import read_run

    path = Path(args.run)
    if path.is_dir():
        files = sorted(path.glob("*.jsonl"))
        if not files:
            print(f"no runs in {path}")
            return 1
        path = files[-1]
    events = read_run(path)
    timings = []
    print(f"replay {path}")
    for ev in events:
        kind = ev["type"]
        if kind == "session":
            print(f"session: provider={ev.get('provider')} decider={ev.get('decider')} live={ev.get('live')}")
        elif kind == "turn":
            print(f"[{ev['t']:7.3f}] turn {ev['turn']} frame #{ev['frame_seq']}")
        elif kind == "turn_done":
            for line in (ev.get("text") or "").splitlines():
                if line.strip():
                    print(f"           | {line}")
        elif kind == "timing":
            fields = {k: ev.get(k) for k in ActionTiming.__dataclass_fields__}
            timings.append(ActionTiming(**fields))
        elif kind == "run_done":
            print(f"[{ev['t']:7.3f}] {ev['status']}: {ev.get('summary', '')}")
    if timings:
        print()
        print(timing_table(timings))
    return 0


# ----------------------------------------------------------------------- bench
def cmd_bench(args) -> int:
    if args.target == "live":
        if sys.platform == "win32":
            print("bench live requires the macOS FixtureApp. Use freefall bench for Windows capture.")
            return 2
        from .bench_live import bench_live

        cfg = _config_from_args(args)
        try:
            return asyncio.run(bench_live(args, cfg))
        except KeyboardInterrupt:
            return 130
    from .capture.backends import make_backend
    from .capture.displays import pick_display
    from .capture.gate import encode_jpeg

    cfg = _config_from_args(args)
    display = pick_display(cfg.display)
    backend = make_backend(args.capture_backend, cfg.exclude_bundle_ids)
    grabs, encs, sizes = [], [], []
    with ExitStack() as cleanup:
        if hasattr(backend, 'close'):
            cleanup.callback(backend.close)
        for _ in range(args.n):
            t0 = time.perf_counter()
            img = backend.grab(display, cfg.max_edge)
            t1 = time.perf_counter()
            jpeg = encode_jpeg(img, cfg.jpeg_quality)
            t2 = time.perf_counter()
            grabs.append((t1 - t0) * 1000)
            encs.append((t2 - t1) * 1000)
            sizes.append(len(jpeg))
    med = lambda xs: sorted(xs)[len(xs) // 2]  # noqa: E731
    print(f"capture {backend.name}: {img.width}x{img.height}, grab median {med(grabs):.1f} ms, "
          f"jpeg q{cfg.jpeg_quality} median {med(encs):.1f} ms, {med(sizes) // 1024} KB")
    if args.provider:
        for _ in range(args.provider_n):
            print(f"{args.provider}: {asyncio.run(_ping(args.provider, cfg))}")
    return 0


# ------------------------------------------------------------------------ main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="voice-control-agent", description="Voice-and-screen computer-use agent for Windows and macOS")
    p.add_argument("--version", action="version", version=f"Voice-control-agent {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--config", help="TOML config path")
        sp.add_argument("--key-env", action="append", metavar="VENDOR=ENV",
                        help="read VENDOR's key from env var ENV (e.g. anthropic=MY_CLAUDE_KEY)")
        sp.add_argument("--display", type=int, help="0 = display under cursor (default), N = Nth display")
        sp.add_argument("--exclude-app", action="append", metavar="BUNDLE_ID", help="hide an app from capture (macOS only)")
        sp.add_argument("--capture-backend", default="auto", choices=["auto", "sck", "mss"])

    r = sub.add_parser("run", help="run the agent loop")
    common(r)
    r.add_argument("--provider", help="vendor:model, e.g. openrouter:google/gemini-3.1-flash-lite")
    r.add_argument("--decider", help="local | openai:gpt-6-luna | structured:<provider> | jf (TypeSafe Jev)")
    from .routing import PROFILES
    r.add_argument("--profile", type=str.title, choices=PROFILES,
                   help="select a model within your provider (default keeps the configured ID)")
    r.add_argument("--windows-hints", action="store_true", help="include foreground control bounds on Windows")
    r.add_argument("--confirm-every", action="store_true", help="ask before each Windows action")
    r.add_argument("--no-window-mask", action="store_true", help="send full monitor even when a target window is selected")
    r.add_argument("--guide-only", action="store_true", help="Tutor mode: draw screen guidance only, block input")
    r.add_argument("--speed", choices=("deliberate", "balanced", "fast"), help="action speed for mouse and drag")
    r.add_argument("--cdp-port", type=int, help="Chrome/Edge DevTools loopback port (default 9222)")
    r.add_argument("--text", help="task text")
    r.add_argument("--voice", action="store_true", help="listen on the microphone")
    r.add_argument("--voice-file", help="use a 16-bit WAV file as the microphone")
    r.add_argument("--stt", help="speech-to-text model, e.g. openrouter:elevenlabs/scribe-v2 or openai:gpt-4o-mini-transcribe")
    mode = r.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True, help="print commands, inject nothing (default)")
    mode.add_argument("--live", action="store_true", help="control the mouse and keyboard")
    r.add_argument("--yes-live", action="store_true", help="skip the interactive live-mode confirmation")
    r.add_argument("--max-turns", type=int)
    r.add_argument("--fps", type=float)
    r.add_argument("--runs-dir")
    r.add_argument("--no-tap", action="store_true", help="skip monitoring (unavailable with --live on Windows)")
    r.add_argument("--quiet", action="store_true", help="hide mapped OS events")
    r.set_defaults(func=cmd_run)

    d = sub.add_parser("doctor", help="check permissions, keys and providers")
    common(d)
    d.add_argument("--openrouter", action="store_true",
                   help="only check the OpenRouter catalog and configured key, no prompts or screenshots")
    d.add_argument("--ping", action="store_true", help="send a tiny request to each provider with a key")
    d.add_argument("--ping-spec", action="append", help="provider spec to ping (repeatable)")
    d.set_defaults(func=cmd_doctor)

    rp = sub.add_parser("replay", help="print a recorded run (JSONL) with its timing table")
    rp.add_argument("run", nargs="?", default="runs", help="run file or runs/ directory (latest)")
    rp.set_defaults(func=cmd_replay)

    b = sub.add_parser("bench", help="measure capture and provider latency, or Live mode vs the planner (bench live)")
    common(b)
    b.add_argument("target", nargs="?", default="capture", choices=["capture", "live"])
    b.add_argument("-n", type=int, default=10)
    b.add_argument("--provider", help="also ping this provider")
    b.add_argument("--provider-n", type=int, default=3)
    lb = b.add_argument_group("bench live (FixtureApp, background mode, scripted WAV request)")
    lb.add_argument("--runs", type=int, default=10)
    lb.add_argument("--modes", default="live,planner", help="comma list: live, planner")
    lb.add_argument("--live-provider", default="gemini-live:gemini-4-live")
    lb.add_argument("--planner", default="gemini-computer-use:gemini-3.5-flash-lite", help="provider for the planner loop")
    lb.add_argument("--decider", help="decider for the safety gate and check (default from config)")
    lb.add_argument("--stt", help="speech-to-text for the planner path")
    lb.add_argument("--freefall", help="path to the freefall binary (default app/build/freefall)")
    lb.add_argument("--fixture", help="path to FixtureApp.app (default app/build/FixtureApp.app)")
    lb.add_argument("--wav", help="request WAV (16-bit mono); default: generated with `say`")
    lb.add_argument("--timeout", type=float, default=40.0, help="seconds per run")
    lb.add_argument("--pause", type=float, default=2.0, help="seconds between runs")
    lb.add_argument("--out-dir", help="logs and results.json (default: a temp dir)")
    lb.add_argument("--json", help="also copy results.json here")
    b.set_defaults(func=cmd_bench)
    serve = sub.add_parser("serve", help="listen for v1 app sessions")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    for key in ("provider", "decider", "stt", "config"):
        serve.add_argument("--" + key)
    serve.add_argument("--runs-dir", help="write a JSONL timing log per app session here (local only)")
    serve.add_argument("--pointer", help="pointer lane for `point` lines: dexter or dexter:ws://host:port/ws")
    serve.set_defaults(func=cmd_serve)
    mcp = sub.add_parser("mcp", help="expose local brain tools over stdio or HTTP")
    mcp.add_argument("--http", metavar="127.0.0.1:8766")
    mcp.set_defaults(func=cmd_mcp)
    return p


def serve_notes(cfg: Config) -> list[str]:
    """Adjust cfg for an unattended brain and say what changed, in plain words."""
    notes = []
    if not _vendor_has_key(cfg, cfg.decider):
        notes.append(f"safety checker {cfg.decider} has no key, using the offline 'local' checker")
        cfg.decider = "local"
    if not _vendor_has_key(cfg, cfg.provider):
        vendor, _ = split_spec(cfg.provider)
        env = KEY_ENV_FOR.get(vendor, f"a {vendor} key")
        notes.append(f"model {cfg.provider} needs {env}, which is not set: tasks will fail until you add it "
                     "(Freefall.app > Settings > Models) or pick another model")
    return notes


def cmd_serve(args):
    from .server import serve

    cfg = _config_from_args(args)
    if getattr(args, "runs_dir", None):
        cfg.log_sessions = True
    for note in serve_notes(cfg):
        print(f"note: {note}", flush=True)
    if cfg.pointer:
        from .point import PointerError, pointer_url

        try:
            print(f"pointer lane: {cfg.pointer} at {pointer_url(cfg.pointer, cfg)} "
                  "(used only by clients with a target app)", flush=True)
        except PointerError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    print(f"brain listening on ws://{args.host}:{args.port}/v1/session "
          f"(provider={cfg.provider} decider={cfg.decider})", flush=True)
    try:
        asyncio.run(serve(args.host, args.port, cfg))
    except OSError as exc:
        if exc.errno == 48:  # EADDRINUSE on macOS
            print(f"error: port {args.port} is already in use. Another brain may be running "
                  f"(check with: lsof -i :{args.port}), or pass --port.", file=sys.stderr)
            return 2
        raise
    except KeyboardInterrupt:
        return 0


def cmd_mcp(args):
    from .mcp import run
    run(args.http)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
