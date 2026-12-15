"""Voice/addressing decisions with no microphone, audio service or model."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from freefall.audio import FakeSTT, VoicePipeline
from freefall.decide import get_decider
from freefall.decide.fake import FakeDecider


@pytest.mark.parametrize("text, addressed, early", [
    ("Hey Freefall, search for today's forecast", True, True),
    ("Hej Freefall, znajdź prognozę pogody", True, True),
    ("Czy możesz mi otworzyć przeglądarkę?", True, False),
    ("Prosze wyslij ten dokument", True, False),
    ("Please show the account and delete it", True, False),
    ("Can you open the", False, False),
    ("Freefall, wyszukaj proszę", False, False),
    ("He asked me to click the button", False, False),
    ("Don't send that email", False, False),
    ("Proszę, nie wysyłaj tego", False, False),
    ("Rozmawiamy o Freefall", False, False),
])
def test_offline_voice(text, addressed, early):
    pipe = VoicePipeline(FakeSTT(), get_decider("local"))
    assert (asyncio.run(pipe._addressed(text))[0] >= 0.5) == addressed
    assert (asyncio.run(pipe._addressed(text, partial=True))[0] >= pipe.act_threshold) == early


def test_failed_or_incomplete_decision_does_not_activate_background_speech():
    broken = AsyncMock()
    broken.decide.side_effect = [OSError(), []]
    pipe = VoicePipeline(FakeSTT(), broken)
    assert asyncio.run(pipe._addressed("yeah, see you tomorrow"))[0] < 0.5
    assert asyncio.run(pipe._addressed("otwórz kalkulator"))[0] >= 0.5


def test_high_risk_partial_waits_for_final_even_with_permissive_decider():
    decider = FakeDecider({"addressed_to_agent": 1.0, "intent_complete": 1.0})
    pipe = VoicePipeline(FakeSTT(), decider)
    assert asyncio.run(pipe._addressed("Please send this email", partial=True))[0] < 0.7
    assert not decider.calls


def test_stale_partial_cannot_override_rejected_final():
    async def run():
        intents = []
        started = asyncio.Event()

        async def transcribe(pcm, rate):
            if not started.is_set():
                started.set()
                await asyncio.sleep(0.01)
                return "Please search for Jev"
            return "We were talking about Freefall"

        async def chunks():
            yield b"\x00\x40" * 1600, 16000
            yield b"\x00\x40" * 1600, 16000
            await asyncio.wait_for(started.wait(), 1)
            yield b"\x00\x00" * 8000, 16000

        stt = AsyncMock()
        stt.transcribe.side_effect = transcribe
        pipe = VoicePipeline(stt, get_decider("local"), partial_every_s=0, on_intent=intents.append)
        events = await pipe.run(chunks())
        assert events[-1].kind == "ignored" and not intents

    asyncio.run(run())
