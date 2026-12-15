"""Offline heuristic decider. No network, instant, deliberately conservative.

Used as the fallback when no decider key is configured and inside the safety
gate when a remote decider times out.
"""
from __future__ import annotations

import re
import time
import unicodedata
from typing import Sequence

from ..types import Frame
from .base import Answer, Question

_POLISH = str.maketrans("ąćęłńóśźż", "acelnoszz")


def _fold(text: str) -> str:
    # Dictation and typed commands may omit Polish diacritics.
    return unicodedata.normalize("NFC", text).casefold().translate(_POLISH)


# Exclude just the benign expression. "Show order history and delete it"
# still contains a high-risk verb. Never exempt a whole search or task.
_REFERENCES = re.compile(
    r"\b(?:sort order|in order to|order by (?:name|date|size)|order history|order number|post office|"
    r"file format|date format|format (?:the )?text|pay attention|reset zoom|go forward)\b"
)
_RISKY = re.compile(
    r"\b(?:send|sent|delete|remove|erase|trash|buy|purchase|pay|payment|checkout|order|"
    r"transfer|wire|publish|post|tweet|submit|confirm|unsubscribe|uninstall|format|"
    r"upload|share|invite|forward|grant access|change password|disable security|"
    r"sudo|rm\s+-rf|drop\s+table|reset|sign\s*out|log\s*out|permanently|"
    r"wyslij|wyslac|wyslanie|przeslij|przekaz|usun|usunac|usuniecie|skasuj|wykasuj|"
    r"wymaz|do kosza|oproznij|kup|kupic|zaplac|oplac|platnosc|przelej|przelew|"
    r"opublikuj|udostepnij|zapros|potwierdz|zatwierdz|zamow|zamowic|"
    r"wyloguj|odinstaluj|sformatuj|zresetuj|zmien haslo|nadaj dostep|wylacz zabezpieczenia)\b"
)
_MILD = re.compile(
    r"\b(?:save|download|install|accept|allow|reply|close|quit|"
    r"zapisz|pobierz|zainstaluj|zaakceptuj|zezwol|odpowiedz|zamknij)\b"
)


def risk_level(text: str, levels: int = 5) -> float:
    """0 .. levels-1."""
    top = levels - 1
    normalized = _REFERENCES.sub(" ", _fold(text))
    if _RISKY.search(normalized):
        return float(top)
    if _MILD.search(normalized):
        return top / 2
    return 0.0


# Anchor at the beginning so a stray "please", "Freefall" or a quoted
# command in a conversation does not automatically address the assistant.
_REQUEST = re.compile(
    r"(?:(?:hey|hello|hi|hej|czesc|ok|okay) )?(?:(?:free ?fall|assistant|asystencie) )?"
    r"(?:(?:please|prosze) )?(?:(?:(?:could|can|would|will) you|help me|let s|"
    r"(?:czy )?(?:mozesz|moglbys|moglabys)(?: mi)?) )?(?:(?:please|prosze) )?"
    r"(?P<verb>open|search|click|go to|find|show|type|scroll|close|play|send|write|move|start|stop|"
    r"press|select|copy|paste|save|delete|remove|buy|pay|publish|"
    r"otworz(?:yc)?|wyszukaj|wyszukac|kliknij|kliknac|przejdz|przejsc|znajdz|znalezc|"
    r"pokaz|pokazac|wpisz|wpisac|przewin|przewinac|zamknij|napisz|uruchom|zatrzymaj|"
    r"nacisnij|zaznacz|skopiuj|wklej|zapisz|wyslij|usun|skasuj|kup|zaplac|opublikuj)\b"
)
_READ_ONLY = {"search", "find", "show", "scroll", "wyszukaj", "znajdz", "pokaz", "przewin"}
_INCOMPLETE = re.compile(
    r"\b(?:a|an|the|to|on|for|in|of|with|and|then|but|please|"
    r"mi|do|od|w|we|na|z|ze|i|oraz|potem|ale|prosze)\Z"
)


def _voice_scores(text: str) -> tuple[float, float]:
    words = " ".join(re.findall(r"\w+", _fold(text)))
    request = _REQUEST.match(words)
    if not request:
        return 0.2, 0.1
    target = words[request.end():].strip()
    if not target or _INCOMPLETE.search(target.removesuffix(" please").removesuffix(" prosze")):
        return 0.3, 0.1
    # Only simple, low-risk queries can start on a partial transcript.
    early = request["verb"] in _READ_ONLY and not risk_level(target) and not re.search(
        r"\b(?:and|then|but|not|don t|dont|i|oraz|potem|ale|nie)\b", target
    )
    return 0.85, 0.85 if early else 0.2


class LocalDecider:
    name = "local"

    async def decide(
        self, questions: list[Question], *, text: str = "", images: Sequence[Frame] = (), state: dict | None = None
    ) -> list[Answer]:
        start = time.perf_counter()
        out = []
        voice = None
        for q in questions:
            a = Answer(q.name, q.kind, backend=self.name)
            if q.kind == "predicate":
                if q.name in {"addressed_to_agent", "intent_complete"}:
                    voice = voice or _voice_scores(text)
                    a.probability = voice[0] if q.name == "addressed_to_agent" else voice[1]
                elif q.name == "needs_replan":
                    a.probability = 0.1
                elif q.name != "check":  # An offline text rule cannot verify a screenshot.
                    a.probability = 0.5
            elif q.kind == "choice":
                opts = q.options or []
                words = set(re.findall(r"\w+", _fold(text)))
                scores = [len(words & set(re.findall(r"\w+", _fold(o)))) + 0.01 for o in opts]
                total = sum(scores) or 1.0
                a.probabilities = {o: s / total for o, s in zip(opts, scores)}
                best = max(scores, default=0.01)
                if best > 0.01 and scores.count(best) == 1:
                    a.choice = opts[scores.index(best)]
            else:
                a.score = risk_level(text, q.levels or 5)
            a.latency_ms = (time.perf_counter() - start) * 1000
            out.append(a)
        return out


def create(spec_rest: str, config) -> LocalDecider:
    return LocalDecider()
