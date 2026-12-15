"""Opt-in TypeSafe System One adapter. No network access until decide()."""

import base64
import os
from time import perf_counter
from uuid import uuid4

import httpx

from ..providers._http import client
from .base import Answer
from .local import risk_level
from .structured import answers, levels, validate


class JevDecider:
    def __init__(
        self, model="jev-latest", *, api_key=None, base_url="https://api.typesafe.ai/v1"
    ):
        self.model = model
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.name = f"typesafe:{model}"

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        start = perf_counter()
        # A clearly high-risk action already needs confirmation. No round
        # trip, screen upload or remote downgrade for this gate check.
        if len(questions) == 1 and questions[0].name == "risk" and questions[0].kind == "score":
            count = questions[0].levels or 5
            score = risk_level(text, count)
            if score == count - 1:
                return [Answer("risk", "score", score=score, backend="local",
                               latency_ms=(perf_counter() - start) * 1000)]
        key = self.api_key or os.getenv("TYPESAFE_API_KEY")
        if not key:
            raise ValueError("TypeSafe Jev needs TYPESAFE_API_KEY")
        items = {}
        for q in questions:
            item = {"instructions": q.instructions, "type": q.kind}
            if q.kind == "predicate":
                item["type"] = "noul"
            elif q.kind == "choice":
                item["criteria"] = {option: option for option in q.options}
            else:
                item["criteria"] = levels(q)
            items[q.name] = item
        evidence = {"text": text, "context": state or {}}
        body = {"model": self.model, "state": evidence, "questions": items}
        if images:
            assets = {
                str(uuid4()): {
                    "type": "image",
                    "format": "jpg",
                    "data_base64": base64.b64encode(f.jpeg).decode("ascii"),
                }
                for f in images
            }
            evidence["frames"] = list(assets)
            body["assets"] = assets
        response = await client(self.base_url).post(
            f"{self.base_url}/systemone",
            json=body,
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        response.raise_for_status()
        try:
            rows = []
            for name, row in response.json()["answers"].items():
                if row["type"] == "noul":
                    row = {"type": "predicate", "probability": row["noul"]}
                rows.append(dict(row, name=name))
            return answers(questions, rows, self.name, start)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Invalid TypeSafe decision response") from exc


def create(model, config):
    return JevDecider(
        model or "jev-latest",
        api_key=config.api_key("typesafe"),
        base_url=config.base_url("typesafe") or "https://api.typesafe.ai/v1",
    )
