import traceback
from typing import Any

import pytest
import requests

from fake_transport import FakeTransport
from todoist_gcal_sync.healthchecks import HealthchecksPinger, PingFailed
from todoist_gcal_sync.http import Response

PING_URL = "https://hc-ping.com/0a1b2c3d-0000-4000-8000-123456789abc"


def test_ping_requests_the_check_url() -> None:
    transport = FakeTransport()
    transport.respond("OK")

    HealthchecksPinger(transport, PING_URL).ping()

    [request] = transport.requests
    assert (request.method, request.url) == ("GET", PING_URL)


def test_unknown_check_raises_without_revealing_the_ping_url() -> None:
    transport = FakeTransport()
    transport.respond("not found", status=404)

    with pytest.raises(PingFailed) as failure:
        HealthchecksPinger(transport, PING_URL).ping()

    assert "404" in str(failure.value)
    assert "0a1b2c3d" not in "".join(traceback.format_exception(failure.value))


class UnreachableTransport:
    def request(self, method: str, url: str, **_: Any) -> Response:
        raise requests.ConnectionError(f"Max retries exceeded with url: {url}")


def test_unreachable_healthchecks_raises_without_revealing_the_ping_url() -> None:
    with pytest.raises(PingFailed) as failure:
        HealthchecksPinger(UnreachableTransport(), PING_URL).ping()

    assert "0a1b2c3d" not in "".join(traceback.format_exception(failure.value))
