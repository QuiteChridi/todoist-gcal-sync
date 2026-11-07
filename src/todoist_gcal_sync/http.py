"""The thin HTTP layer under the real adapters.

Adapters talk to a `Transport`, so their tests can answer with recorded
payloads instead of reaching the network.
"""

from dataclasses import dataclass
from typing import Any, Protocol

import requests


@dataclass(frozen=True)
class Response:
    status: int
    body: Any
    """The decoded JSON body, or None when the response has none."""


class ApiError(Exception):
    """An API answered with a status the adapter doesn't expect."""

    def __init__(self, method: str, url: str, response: Response) -> None:
        super().__init__(f"{method} {url} failed with {response.status}: {response.body!r}")
        self.response = response


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
        json: Any = None,
    ) -> Response:
        """Send one request. `data` is form-encoded, `json` is sent as JSON."""
        ...


class RequestsTransport:
    """A `Transport` over a `requests.Session`, e.g. one that adds auth headers."""

    def __init__(self, session: requests.Session, timeout_seconds: float = 30) -> None:
        self._session = session
        self._timeout = timeout_seconds

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
        json: Any = None,
    ) -> Response:
        resp = self._session.request(
            method, url, params=params, data=data, json=json, timeout=self._timeout
        )
        if not resp.content:
            return Response(status=resp.status_code, body=None)
        try:
            body: Any = resp.json()
        except ValueError:
            body = resp.text
        return Response(status=resp.status_code, body=body)
