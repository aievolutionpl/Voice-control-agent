import json
from pathlib import Path

import pytest

from freefall.preferences import (
    Preferences, clear_history, load_preferences, recent_tasks, remember_task, save_preferences,
)


def test_private_defaults_and_round_trip(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert load_preferences() == Preferences()
    remember_task("do not retain this")
    assert not list(tmp_path.iterdir())
    prefs = Preferences(provider="OpenRouter", model="test/vision:free", decider="jf", profile="Fast",
                        display=2, max_turns=3, max_seconds=90, max_edge=900, fps=2.5, hints=False,
                        voice="ash", realtime_model="gpt-realtime-2.1-mini", always_on_top=True,
                        confirm_every=True, local_stt=True, voice_mode="Selected model")
    prefs.key = "do not persist"
    prefs.endpoint = "https://agent.invalid"
    prefs.live = True
    save_preferences(prefs)
    stored = json.loads((tmp_path / ".freefall" / "preferences.json").read_text())
    assert not {"live", "key", "endpoint"} & stored.keys()
    assert load_preferences() == prefs


def test_corrupt_or_unexpected_settings(tmp_path):
    path = tmp_path / "preferences.json"
    for data in (b"{", b"[]", b"\xff", b"[" * 2000, b" " * 150_000):
        path.write_bytes(data)
        assert load_preferences(tmp_path) == Preferences()
    data = dict(provider={}, model=[], max_turns=True, max_seconds=-1, display=9999,
                fps=float("nan"), remember_history="true", voice="unknown", profile="Precision",
                decider="remote", confirm_every=1, hints=None)
    path.write_text(json.dumps(data))
    assert load_preferences(tmp_path) == Preferences(profile="Precision")


@pytest.mark.parametrize("value", ["sk-or-test", "https://server.invalid", "hf_example",
                                   "Bearer fake", "gpt-4\x00", "x" * 1001])
def test_invalid_or_sensitive_text_does_not_reach_disk(tmp_path, value):
    prefs = Preferences(provider="OpenAI", model=value, remember_history=True)
    save_preferences(prefs, tmp_path)
    assert value not in (tmp_path / "preferences.json").read_text()
    assert load_preferences(tmp_path).provider == "Demo offline"
    remember_task(f"Look up {value}", tmp_path)
    assert not (tmp_path / "recent-tasks.json").exists()


def test_recent_tasks_require_opt_in_and_can_be_erased(tmp_path):
    enabled = Preferences(remember_history=True)
    save_preferences(enabled, tmp_path)
    for n in range(20):
        remember_task(f"Open document {n}", tmp_path)
    remember_task("  Open document 12  ", tmp_path)
    assert recent_tasks(tmp_path)[:2] == ["Open document 12", "Open document 19"]
    assert len(set(recent_tasks(tmp_path))) == 12
    clear_history(tmp_path)
    clear_history(tmp_path)
    assert recent_tasks(tmp_path) == []
    remember_task("Pokaż zawartość", tmp_path)
    assert recent_tasks(tmp_path) == ["Pokaż zawartość"]
    save_preferences(Preferences(), tmp_path)
    save_preferences(enabled, tmp_path)
    assert recent_tasks(tmp_path) == []


def test_failed_save_keeps_existing_file(monkeypatch, tmp_path):
    save_preferences(Preferences(), tmp_path)

    def fail(*args):
        raise PermissionError

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(PermissionError):
        save_preferences(Preferences(remember_history=True), tmp_path)
    assert load_preferences(tmp_path) == Preferences()
    assert len(list(tmp_path.iterdir())) == 1
