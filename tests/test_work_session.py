"""Simulated voice and desktop threads. No real input or account required."""
import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from freefall import quick_actions
from freefall.connections import DesktopConfig
from freefall.desktop_jobs import Job, Output
from freefall.safety import KillSwitch
from freefall.window_target import WindowTarget
from freefall.work_session import stop_phrase


@pytest.mark.parametrize("phrase", ["Stop!", "STOP WORKING…", "Przerwij zadanie.", "Anuluj", "zatrzymaj"])
def test_stop_phrase(phrase):
    assert stop_phrase(phrase)
    assert not stop_phrase("Don't " + phrase)
    assert not stop_phrase(phrase + " and open a file")


def test_app_shortcuts_are_exact_and_window_scoped():
    app = WindowTarget(111, 222, "photoshop.exe", "chrome.exe")
    assert quick_actions.window_action(app, "Dopasuj do ekranu.").command == "press ctrl+0"
    assert quick_actions.window_action(app, "Don't fit on screen") is None
    assert quick_actions.window_action(app, "Next frame") is None
    with pytest.raises(ValueError):
        quick_actions.window_action(app, "Show desktop")
    with pytest.raises(ValueError):
        quick_actions.window_action(app, "New tab")
    browser = WindowTarget(222, 333, "msedge.exe", "photoshop.exe")
    assert quick_actions.window_action(browser, "New tab").command == "press ctrl+t"
    assert quick_actions.window_action(browser, "Reset zoom").command == "press ctrl+0"
    assert quick_actions.window_action(browser, "Fit on screen") is None


def test_preview_does_not_activate_or_capture(monkeypatch):
    from freefall import window_target
    activate = Mock(side_effect=AssertionError("focus change"))
    monkeypatch.setattr(window_target, "activate", activate)
    cfg = DesktopConfig("fake:demo", "", 0)
    cfg.window_target = WindowTarget(333, 444, "capcut.exe", "sensitive title")
    assert "sensitive title" not in str(cfg.public_dict())
    job = Job("shortcut", cfg, "Następna klatka")
    output = Output()
    assert job.result_state(output, KillSwitch(), threading.Event()) == "Previewed"
    assert "Next frame" in output.events.get_nowait()[1]
    activate.assert_not_called()


@pytest.mark.parametrize("kind", ["gpt_live", "realtime"])
def test_speech_interrupts_only_child_and_preserves_call(monkeypatch, kind):
    from freefall.audio import conversation, gpt_live
    from freefall import desktop_jobs

    cfg = DesktopConfig("openai:gpt-6.3-astra", "", 0)
    voice, task = Job(kind, cfg), Job("run", cfg, "private command", True)
    parent, output, mute = KillSwitch(), Output(), threading.Event()
    started, running, heard = threading.Event(), threading.Event(), threading.Event()

    async def talk(_cfg, stop, emit, **kwargs):
        assert kwargs["results"] is voice.results
        started.set()
        while not running.is_set():
            await asyncio.sleep(.005)
        emit("partial_user", "Przerwij zadanie!")
        heard.set()
        while not stop.stopped:
            await asyncio.sleep(.005)

    async def planner(args, cfg, *, output, stop):
        running.set()
        while not stop.stopped:
            await asyncio.sleep(.005)
        return 1

    monkeypatch.setattr(gpt_live if kind == "gpt_live" else conversation, "converse", talk)
    monkeypatch.setattr(desktop_jobs, "_run_async", planner)
    thread = threading.Thread(target=voice.worker, args=(output, parent, mute), daemon=True)
    thread.start()
    try:
        assert started.wait(2)
        assert voice.work.reserve() and not voice.work.reserve()
        report = voice.work.run(voice, task, output, parent)
        assert heard.is_set() and "stopped" in report
        assert not parent.stopped and thread.is_alive()
        assert "running" in voice.results.get_nowait()
        assert voice.results.get_nowait() == report and "private command" not in report
        assert voice.work.reserve()
    finally:
        parent.trigger("Stop")
        thread.join(3)
    assert not thread.is_alive() and not voice.work.reserve()
    assert [output.events.get_nowait()[0] for _ in range(output.events.qsize())].count("end") == 1


def test_call_close_waits_for_release_and_rejects_pending_work():
    voice = Job("realtime", DesktopConfig("fake:demo", "", 0))
    output = Output()
    active, released = threading.Event(), threading.Event()

    def worker(_, child_stop, muted):
        active.set()
        for _ in range(200):
            if child_stop.stopped:
                released.set()
                return "Stopped"
            muted.wait(.005)
        return "Error"

    assert voice.work.reserve()
    job = SimpleNamespace(kind="run", live=True, result_state=worker)
    thread = threading.Thread(target=voice.work.run, args=(voice, job, output, KillSwitch()))
    thread.start()
    assert active.wait(2)
    voice.work.close()
    assert released.is_set() and not voice.work.reserve()
    thread.join(2)
    job.result_state = Mock()
    voice.work.run(voice, job, output, KillSwitch())
    job.result_state.assert_not_called()
