"""The healthchecks.io pinger: tells healthchecks.io a cycle succeeded, so it
emails when the pings stop and again when they resume."""

from typing import Self

import requests

from todoist_gcal_sync.http import RequestsTransport, Transport


class PingFailed(Exception):
    """The ping didn't get through. The message never contains the ping URL:
    anyone who has it can ping the check, so it stays out of the logs."""


class HealthchecksPinger:
    def __init__(self, transport: Transport, ping_url: str) -> None:
        self._transport = transport
        self._ping_url = ping_url

    @classmethod
    def from_url(cls, ping_url: str) -> Self:
        return cls(RequestsTransport(requests.Session(), timeout_seconds=10), ping_url)

    def ping(self) -> None:
        try:
            response = self._transport.request("GET", self._ping_url)
        except requests.RequestException as error:
            raise PingFailed(type(error).__name__) from None
        if response.status != 200:
            raise PingFailed(f"healthchecks.io answered {response.status}")
