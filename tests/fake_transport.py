"""A stand-in for the HTTP transport: answers requests with canned payloads
and records what was sent, so adapter tests make no network calls."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from todoist_gcal_sync.http import Response

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


@dataclass(frozen=True)
class Request:
    method: str
    url: str
    params: dict[str, str] | None = None
    data: dict[str, str] | None = None
    json: Any = None


@dataclass
class FakeTransport:
    responses: list[Response | Callable[[Request], Response]] = field(
        default_factory=list[Response | Callable[[Request], Response]]
    )
    """Answers in the order the requests arrive; a callable answers from the
    request it gets, for responses that echo what was sent."""
    requests: list[Request] = field(default_factory=list[Request])

    def respond(self, body: Any, status: int = 200) -> None:
        self.responses.append(Response(status=status, body=body))

    def answer(self, responder: Callable[[Request], Response]) -> None:
        self.responses.append(responder)

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
        json: Any = None,
    ) -> Response:
        request = Request(method, url, params=params, data=data, json=json)
        self.requests.append(request)
        if not self.responses:
            raise AssertionError(f"unexpected request: {method} {url}")
        response = self.responses.pop(0)
        return response if isinstance(response, Response) else response(request)
