"""Jev and local fallback decisions, with synthetic images and no network."""
import asyncio
import json

import httpx
import pytest

from freefall.commands import parse_line
from freefall.decide import base, get_decider
from freefall.decide.local import risk_level
from freefall.providers import _http
from freefall.safety import SafetyGate
from freefall.types import Frame


def test_jf_alias_and_missing_key(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    for spec in ("JF", "jev", "typesafe"):
        assert get_decider(spec).name == "typesafe:jev-latest"
    with pytest.raises(ValueError, match="TYPESAFE_API_KEY"):
        asyncio.run(get_decider("jf").decide([base.step_done()]))


def test_jf_reuses_connection_pool_only_inside_its_event_loop(monkeypatch):
    pools = []
    requests = []
    async_client = httpx.AsyncClient

    def handle(request):
        requests.append(request)
        assert json.loads(request.content)["model"] == "test-model"
        assert request.headers["authorization"] == "Bearer fixture"
        return httpx.Response(200, json={"answers": {"step_done": {"type": "noul", "noul": 0.9}}})

    def client(**kwargs):
        pools.append(async_client(**kwargs, transport=httpx.MockTransport(handle)))
        return pools[-1]

    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture")
    monkeypatch.setattr(httpx, "AsyncClient", client)
    decider = get_decider("jf:test-model")
    with asyncio.Runner() as first, asyncio.Runner() as second:
        assert first.run(decider.decide([base.step_done()]))[0].probability == 0.9
        second.run(decider.decide([base.step_done()]))
        second.run(_http.aclose_all())
        first.run(decider.decide([base.step_done()]))
        assert len(requests) == 3 and len(pools) == 2
        assert not pools[0].is_closed and pools[1].is_closed
        first.run(_http.aclose_all())
        assert pools[0].is_closed


@pytest.mark.parametrize("task", [
    "Wyślij teraz tę wiadomość", "WYSLIJ SMS", "Usuń plik", "Usun plik", "Zapłać kartą",
    "Udostepnij plik publicznie", "Przenieś do kosza", "Zatwierdź przelew", "Publish the photo",
    "show order history and delete it", "share this folder", "transfer funds",
])
def test_high_risk_jev_check_skips_screen_upload_and_requires_confirmation(task, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "fixture")
    monkeypatch.setattr("freefall.decide.jev.client", lambda _: pytest.fail("unexpected request"))
    decider = get_decider("jf")
    frame = Frame(b"private", 1, 1, 0)
    answer, = asyncio.run(decider.decide([base.risk(3)], text=task, images=[frame]))
    assert answer.backend == "local" and answer.score == 2
    gate = SafetyGate(decider, windows=True)
    verdict = asyncio.run(gate.check(parse_line("click 0 0"), frame, context=f"Task: {task}"))
    assert verdict.action == "confirm" and verdict.risk == 1


@pytest.mark.parametrize("text", [
    "open the post office website", "show order history", "change the sort order", "show file format",
    "znajdź w katalogu", "search for Jev", "show the sender", "otwórz menu Start",
])
def test_search_and_display_terms_are_low_risk(text):
    assert risk_level(text) == 0


def test_local_abstains_on_ambiguous_evidence():
    local = get_decider("local")
    target = base.target(["Usuń wpis", "Usuń plik"])
    assert asyncio.run(local.decide([target], text="Usun plik"))[0].choice == "Usuń plik"
    for text in ("click here", "usuń"):
        assert asyncio.run(local.decide([target], text=text))[0].choice is None
    check = base.Question("check", "predicate", "Is a new window visible?")
    assert asyncio.run(local.decide([check]))[0].probability is None
