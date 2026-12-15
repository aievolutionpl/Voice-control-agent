"""Screen-free shortcuts with synthetic hooks, input and Jev responses."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from freefall import quick_actions as quick
from freefall.config import Config
from freefall.connections import DesktopConfig
from freefall.safety import KillSwitch, Verdict


@pytest.mark.parametrize("phrase,expected", [
    ("  Show   the desktop! ", "desktop"), ("POKAZ PULPIT.", "desktop"),
    ("Przełącz okno", "switch"), ("Open File Explorer", "explorer"),
    ("Otwórz nową kartę", "new_tab"), ("znajdz na stronie", "find"),
    ("Pasek adresu", "address_bar"), ("Please open File Explorer", "explorer"),
    ("Please, switch to the next tab!", "next_tab"), ("Następna karta, proszę.", "next_tab"),
    ("Previous tab, please!", "prev_tab"), ("PROSZĘ, przełącz na poprzednią kartę.", "prev_tab"),
    ("Open Task View.", "task_view"), ("Pokaz wszystkie okna", "task_view"),
    ("Snap the window to the left", "snap_left"), ("Przyciągnij okno do lewej", "snap_left"),
    ("Snap the window right", "snap_right"), ("Przypnij okno do prawej", "snap_right"),
    ("Maximize this window, please.", "maximize"), ("Zmaksymalizuj okno!", "maximize"),
    ("Don't open a new tab", None), ("Nie pokazuj pulpitu", None),
    ("Find my password", None), ("Show desktop\npress win+r", None),
    ("Please don't open File Explorer", None), ("Proszę, nie pokazuj widoku zadań!", None),
    ("Open a new tab, then find", None), ("Pokaż pulpit i przełącz okno, proszę.", None),
    ("Next tab or previous tab", None), ("Snap left?", None), ("Proszę, pokaż pulpit?", None),
    ('"Maximize"', None), ("Show desktop. Open File Explorer.", None), ("Press Alt+F4", None),
    ("Snap left...", None), ("Pokaż pulpit…", None),
])
def test_whole_phrase_only(phrase, expected):
    assert quick.exact_action(phrase) == expected


def unexpected(*args, **kwargs):
    pytest.fail("unexpected native input, network or screen capture")


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(quick, "UserInputMonitor", unexpected)
    monkeypatch.setattr(quick, "WindowsBackend", unexpected)
    monkeypatch.setattr("freefall.capture.backends.make_backend", unexpected)
    monkeypatch.setattr("freefall.decide.jev.client", unexpected)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)


def run(action_id, messages, live=True, stop=None):
    return asyncio.run(quick.run_action(action_id, live=live, stop=stop or KillSwitch(), emit=messages.append))


def test_preview_is_offline_and_uses_windows_gate(monkeypatch):
    checked = []
    check = quick.SafetyGate.check

    async def verify(self, cmd, frame=None, context=""):
        assert self.windows and not self.live and frame is None
        checked.append(cmd.raw)
        return await check(self, cmd, frame, context)

    monkeypatch.setattr(quick.SafetyGate, "check", verify)
    for action_id, action in quick.ACTIONS.items():
        messages = []
        assert quick.exact_action(action.label) == action_id
        assert run(action_id, messages, live=False)
        assert "Preview" in messages[-1] and action.shortcut in messages[-1]
    assert set(checked) == {
        "press win+d", "press alt+tab", "press win+e", "press ctrl+t", "press ctrl+f", "press ctrl+l",
        "press ctrl+tab", "press ctrl+shift+tab", "press win+tab", "press win+left", "press win+right",
        "press win+up",
    }


def test_refuse_arbitrary_text_or_cancelled_session_before_monitor_start(monkeypatch):
    monkeypatch.setattr(quick, "sys", SimpleNamespace(platform="win32"))
    assert not run("press win+r", [])
    assert not run("none", [])
    stop = KillSwitch()
    stop.trigger("stop button")
    assert not run("desktop", [], stop=stop)


@pytest.fixture
def live(monkeypatch):
    state = SimpleNamespace(error=None, running=False, events=[], interrupt=False)

    class Monitor:
        def __init__(self, stop, on_user_input):
            state.interrupt_user = on_user_input
            state.stop = stop

        def start(self):
            state.running = True
            self.error = state.error
            return self

        def stop(self):
            state.running = False

    class Sink:
        name = "windows"

        def post(self, event):
            assert state.running
            state.events.append((event.kind, event.key))
            if state.interrupt:
                state.interrupt_user("mouse_move")

    monkeypatch.setattr(quick, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(quick, "UserInputMonitor", Monitor)
    monkeypatch.setattr(quick, "WindowsBackend", Sink)
    return state


def test_single_live_chord_runs_under_the_monitor(live):
    messages = []
    assert run("new_tab", messages)
    assert "Ctrl+T" in messages[-1]
    assert live.events == [
        ("key_down", "control"), ("key_down", "t"), ("key_up", "t"), ("key_up", "control"),
    ]
    assert not live.running


@pytest.mark.parametrize("action_id", quick.ACTIONS)
def test_all_shortcuts_match_polite_dictation_and_post_one_balanced_chord(action_id, live):
    action = quick.ACTIONS[action_id]
    for phrase in (action.label, *action.phrases):
        assert quick.exact_action(f"Please, {phrase}!") == action_id
        assert quick.exact_action(f"{phrase}, proszę.") == action_id
        assert quick.exact_action(f"Do not {phrase}") is None
        assert quick.exact_action(f"{phrase} i zamknij okno") is None
    assert run(action_id, [])
    keys = quick.parse_line(action.command).args["keys"]
    assert live.events == [("key_down", key) for key in keys] + [("key_up", key) for key in reversed(keys)]
    assert not live.running


def test_monitor_unavailable_or_user_interrupt_stops_input(live):
    live.error = "hooks unavailable"
    assert not run("address_bar", [])
    assert not live.running and not live.events
    live.error = None
    live.interrupt = True
    assert not run("address_bar", [])
    assert live.events == [("key_down", "control"), ("key_up", "control")]
    assert live.stop.stopped and not live.running


def test_gate_confirmation_refusal_prevents_shortcut(live, monkeypatch):
    asked = []

    async def assess(self, cmd, frame=None, context=""):
        return Verdict("confirm", "test")

    async def refuse(self, cmd, verdict):
        assert self.stop is live.stop and live.running
        asked.append(cmd.raw)
        return False

    monkeypatch.setattr(quick.SafetyGate, "assess", assess)
    monkeypatch.setattr(quick.WindowsSession, "confirm", refuse)
    assert not run("explorer", [])
    assert asked == ["press win+e"] and not live.events and not live.running


def test_exact_request_and_missing_key_use_only_offline_matching():
    cfg = DesktopConfig("ollama:test", "", 0, decider="jf", jf_key="fixture")
    assert asyncio.run(quick.suggest("Pokaż pulpit", cfg)) == "desktop"
    assert asyncio.run(quick.suggest("Następna karta, proszę.", cfg)) == "next_tab"
    assert asyncio.run(quick.suggest("please show desktop", Config(decider="jf"))) == "desktop"
    assert asyncio.run(quick.suggest("Please switch windows", Config(decider="local"))) == "switch"
    assert asyncio.run(quick.suggest("do not switch windows", Config(decider="local"))) is None


@pytest.mark.parametrize("choice,expected", [("explorer", "explorer"), ("none", None), ("press win+r", None)])
def test_opt_in_jev_only_suggests_an_allowlisted_action(monkeypatch, choice, expected):
    requests = []
    text = "Could you bring up the app I use to browse my folders?"

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"answers": {"quick_action": {"type": "choice", "choice": choice}}})

    calls = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    monkeypatch.setattr("freefall.decide.jev.client", lambda _: calls)
    cfg = DesktopConfig("ollama:test", "", 0, decider="jf", jf_key="fixture")

    async def suggest():
        async with calls:
            return await quick.suggest(text, cfg)

    assert asyncio.run(suggest()) == expected
    body, = requests
    assert body["state"] == {"text": text, "context": {}} and "assets" not in body
    assert set(body["questions"]["quick_action"]["criteria"]) == {*quick.ACTIONS, "none"}


def test_jev_unavailable_falls_back_to_polite_full_phrases(monkeypatch):
    class Offline:
        async def decide(self, *args, **kwargs):
            raise TimeoutError

    monkeypatch.setattr(quick, "get_decider", lambda *_: Offline())
    cfg = DesktopConfig("ollama:test", "", 0, decider="jev", jf_key="fixture")
    assert asyncio.run(quick.suggest("Proszę pokaż pulpit", cfg)) == "desktop"
    assert asyncio.run(quick.suggest("Proszę, pokaż pulpit?", cfg)) == "desktop"
    assert asyncio.run(quick.suggest("Open a new tab and type something", cfg)) is None
