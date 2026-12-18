import importlib.util
import sys
from pathlib import Path

from freefall.cli import build_parser, cmd_doctor
from freefall.i18n import tr


def _load_setup_module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "setup.py"
    spec = importlib.util.spec_from_file_location("freefall_setup_script", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_setup_script_install_spec_and_python_version():
    mod = _load_setup_module()
    mod.ensure_python_version()
    assert mod.install_spec() == "."
    assert mod.install_spec(voice=True) == ".[voice]"
    assert mod.install_spec(voice=True, dev=True) == ".[voice,dev]"
    py = mod.venv_python(Path("/tmp/example-venv"))
    assert py.name.startswith("python")


def test_doctor_reports_gui_and_browser_cdp(capsys, monkeypatch):
    monkeypatch.setattr("freefall.cli._perm_checks", lambda: [("Screen", "ready", "ok")])
    monkeypatch.setattr("freefall.cli._port_open", lambda _host, _port: False)
    args = build_parser().parse_args(["doctor"])
    rc = cmd_doctor(args)
    out = capsys.readouterr().out
    assert rc == 0
    assert "Desktop GUI (Tkinter):" in out
    assert "AI Browser (CDP):" in out


def test_i18n_setup_and_hud_keys_exist_in_en_and_pl():
    keys = (
        "btn.refresh_check",
        "btn.open_task",
        "btn.import_env",
        "btn.detect_local",
        "btn.go_steer",
        "btn.mic",
        "btn.clear_marks",
        "btn.swarm_demo",
        "chk.cursors",
        "chk.bg_badge",
        "lbl.speed",
        "lbl.readiness",
    )
    for k in keys:
        en = tr("en", k)
        pl = tr("pl", k)
        assert en and en != k
        assert pl and pl != k
    assert tr("pl", "btn.detect_local") != tr("en", "btn.detect_local")
    assert tr("pl", "btn.swarm_demo") != tr("en", "btn.swarm_demo")


def test_skydive_hud_apply_language_without_open_window():
    import tkinter as tk
    from freefall.overlay import SkydiveHUD

    class _Dummy:
        root = None

    hud = SkydiveHUD(_Dummy())
    try:
        hud.apply_language("pl")
        assert hud._lang == "pl"
    except tk.TclError:
        pass


def test_overlay_multi_agent_cursors_ripple_and_background_orb():
    from freefall.overlay import OverlayState, build_swarm_keyframes

    state = OverlayState()
    assert state.has_visuals() is False

    # Background orb active when talking
    state.apply({"op": "bg_status", "visible": True, "mode": "voice", "label": "Listening · Agent ready"})
    assert state.has_visuals() is True
    assert state.step(0.05) is True

    # Three distinct cursors glide and trigger click ripples
    frames = build_swarm_keyframes(0, 0, 1280, 800)
    for ev in frames[0]:
        state.apply(ev)
    assert set(state.cursors) == {"1", "2", "3"}
    assert len({c.color for c in state.cursors.values()}) == 3

    for ev in frames[1]:
        state.apply(ev)
    assert state.cursors["1"].ripple == 1.0
    assert state.step(0.05) is True
    assert 0.0 < state.cursors["1"].ripple < 1.0
    assert state.cursors["1"].x != frames[0][1]["x"]  # interpolated toward new target

    state.apply({"op": "clear_cursors"})
    state.apply({"op": "bg_status", "visible": False})
    assert state.has_visuals() is False


def test_brain_emits_animated_agent_cursor_events():
    import asyncio
    from freefall.act.executor import Executor
    from freefall.act.quartz import DryRunBackend
    from freefall.brain import Brain, BrainConfig
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.decide.fake import FakeDecider
    from freefall.providers.fake import FakeProvider
    from freefall.safety.gate import SafetyGate
    from freefall.safety.killswitch import KillSwitch
    from freefall.types import DisplayGeometry, Frame

    events = []
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1000, 1000, clock.now(), display=DisplayGeometry(1, 0, 0, 1000, 1000, 1.0)))
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=FakeProvider(script='click 250 400\ndone "ok"\n', chunk=64, delay_s=0.0),
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=2, coordinate_space="norm1000", show_cursors=True),
        printer=lambda _m: None,
        on_overlay=events.append,
    )
    res = asyncio.run(brain.run("click button"))
    assert res.status == "done"
    cursor_evs = [e for e in events if e.get("op") == "cursor"]
    assert len(cursor_evs) == 1
    assert cursor_evs[0]["agent_id"] == "1" and cursor_evs[0]["click"] is True
    assert any(e.get("op") == "clear_cursors" for e in events)
