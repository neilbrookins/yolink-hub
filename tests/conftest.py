"""What the Home Assistant tests share: a fake YoLink cloud (answering the
integration's HTTP requests), a fake network (ping replies and the ARP
table), and the hub set up with them.

The hub, its MAC and its replies are Neil's Pro Hub (YS1613-UC), from the
captures in tests/fixtures.
"""

from __future__ import annotations

from collections.abc import Generator
import copy
from dataclasses import dataclass, field
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import aiohttp
from icmplib import SocketPermissionError
import pytest

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.yolink_hub.const import (
    API_URL,
    CONF_HUB_ID,
    CONF_HUB_MODEL,
    CONF_HUB_NAME,
    CONF_HUB_TOKEN,
    CONF_HUB_TYPE,
    CONF_LOCAL_HOST,
    CONF_PING_ENABLED,
    CONF_PING_INTERVAL,
    CONF_PING_MAC,
    CONF_SCAN_INTERVAL,
    CONF_SECRET_KEY,
    CONF_UAID,
    DOMAIN,
    TOKEN_URL,
)

FIXTURES = Path(__file__).parent / "fixtures"

UAID = "ua_test"
SECRET = "sk_test"
HUB_ID = "d88b4c1613010158"
HUB_MAC = "d8:8b:4c:05:01:58"
HUB_IP = "192.168.0.250"
HUB = {
    "deviceId": HUB_ID,
    "name": "Pro Hub",
    "token": "hub_token_1",
    "type": "Hub",
    "modelName": "YS1613-UC",
}
SENSOR = {
    "deviceId": "d88b4c0100000001",
    "name": "Gate by AC",
    "token": "s1",
    "type": "DoorSensor",
    "modelName": "YS7704-UC",
}


def reply(name: str) -> dict[str, Any]:
    """One of the captured Hub.getState replies."""
    return json.loads((FIXTURES / f"{name}.json").read_text())


class Resp:
    """An aiohttp response, as the integration uses one."""

    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self.body = body

    async def json(self, content_type: str | None = None) -> Any:
        if isinstance(self.body, Exception):
            raise self.body
        return self.body

    async def __aenter__(self) -> Resp:
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False


@dataclass
class FakeYoLink:
    """The YoLink cloud: tokens for known credentials, the account's devices,
    and each device's state (queued replies first, then a standing one)."""

    accounts: dict[tuple[str, str], list[dict[str, Any]]] = field(
        default_factory=lambda: {(UAID, SECRET): [copy.deepcopy(HUB), SENSOR]}
    )
    states: dict[str, Any] = field(default_factory=lambda: {HUB_ID: reply("normal")})
    queue: dict[str, list[Any]] = field(default_factory=dict)
    token_replies: list[Any] = field(default_factory=list)  # queued token answers
    device_list_reply: Any = None  # instead of the account's devices
    down: bool = False  # nothing answers
    revoked: bool = False  # every access token refused (HTTP 401)
    only_newest: bool = False  # a new token replaces the older ones
    issued: int = 0
    calls: list[tuple[str, str | None, str]] = field(default_factory=list)

    def post(
        self,
        url: str,
        data: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: Any = None,
    ) -> Resp:
        if self.down:
            raise aiohttp.ClientConnectionError("YoLink unreachable")
        if url == TOKEN_URL:
            assert data is not None
            if self.token_replies:
                answer = self.token_replies.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            if (data["client_id"], data["client_secret"]) not in self.accounts:
                return Resp(200, {"code": "010000", "msg": "Invalid client", "access_token": None})
            self.issued += 1
            return Resp(200, {"access_token": f"t{self.issued}", "expires_in": 7200})
        assert url == API_URL and json is not None and headers is not None
        token = headers["Authorization"].split()[-1]
        method = json["method"]
        target = json.get("targetDevice")
        self.calls.append((method, target, token))
        if self.revoked or (self.only_newest and token != f"t{self.issued}"):
            return Resp(401, {})
        if method == "Home.getDeviceList":
            if self.device_list_reply is not None:
                return Resp(200, self.device_list_reply)
            # (tokens aren't tied to accounts here: the newest account's list)
            account = next(reversed(self.accounts.values()), [])
            return Resp(200, {"code": "000000", "data": {"devices": account}})
        queued = self.queue.get(target)
        answer = queued.pop(0) if queued else None
        if answer is None:
            answer = self.states.get(target, {"code": "000201", "desc": "Cannot connect"})
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Resp):
            return answer
        return Resp(200, copy.deepcopy(answer))

    def state_calls(self) -> int:
        return sum(1 for method, _, _ in self.calls if method.endswith(".getState"))


@dataclass
class FakeNetwork:
    """Who answers pings, and what the ARP table says."""

    alive: dict[str, bool] = field(default_factory=lambda: {HUB_IP: True})
    arp: dict[str, str] = field(default_factory=lambda: {HUB_IP: HUB_MAC})
    unprivileged_denied: bool = False
    privileged_denied: bool = False
    fails: bool = False  # e.g. a name that can't be looked up
    pings: list[tuple[str, bool]] = field(default_factory=list)

    async def async_ping(self, host: str, **kwargs: Any) -> SimpleNamespace:
        privileged = kwargs["privileged"]
        self.pings.append((host, privileged))
        if (privileged and self.privileged_denied) or (
            not privileged and self.unprivileged_denied
        ):
            raise SocketPermissionError(privileged)
        if self.fails:
            raise OSError("no such host")
        return SimpleNamespace(address=host, is_alive=self.alive.get(host, False))

    def read_arp_mac(self, host: str) -> str | None:
        return self.arp.get(host)


@pytest.fixture(autouse=True)
def no_deprecation_reports(caplog: pytest.LogCaptureFixture) -> Generator[None]:
    """Home Assistant reports what it will stop supporting months ahead:
    "Detected that custom integration 'yolink_hub' ... will stop working".
    Any such report fails the test, so it's seen here first."""
    yield
    reports = [
        record.getMessage()
        for record in caplog.records
        if "custom integration 'yolink_hub'" in record.getMessage()
    ]
    assert not reports, reports


@pytest.fixture(autouse=True)
def no_waiting() -> Generator[None]:
    """The integration's waits (token retry, follow-up checks) made short."""
    with (
        patch("custom_components.yolink_hub.api.TOKEN_RETRY_DELAY", 0),
        patch("custom_components.yolink_hub.coordinator.RECOVERY_FIRST_CHECK", 0),
        patch("custom_components.yolink_hub.coordinator.FOLLOW_UP_EVERY", 0),
    ):
        yield


@pytest.fixture
def cloud() -> Generator[FakeYoLink]:
    """The fake YoLink cloud, given to the integration as its web session."""
    fake = FakeYoLink()
    with (
        patch("custom_components.yolink_hub.async_get_clientsession", return_value=fake),
        patch(
            "custom_components.yolink_hub.config_flow.async_get_clientsession",
            return_value=fake,
        ),
    ):
        yield fake


@pytest.fixture
def network() -> Generator[FakeNetwork]:
    """The fake network: the hub answers at HUB_IP with HUB_MAC."""
    fake = FakeNetwork()
    with (
        patch("custom_components.yolink_hub.localcheck.async_ping", fake.async_ping),
        patch("custom_components.yolink_hub.localcheck.read_arp_mac", fake.read_arp_mac),
        patch("custom_components.yolink_hub.coordinator.read_arp_mac", fake.read_arp_mac),
    ):
        yield fake


def make_entry(
    options: dict[str, Any] | None = None, hub: dict[str, Any] = HUB, **data: Any
) -> MockConfigEntry:
    """A hub's config entry, as setup makes it."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=hub["name"],
        unique_id=hub["deviceId"],
        data={
            CONF_UAID: UAID,
            CONF_SECRET_KEY: SECRET,
            CONF_HUB_ID: hub["deviceId"],
            CONF_HUB_TOKEN: hub["token"],
            CONF_HUB_TYPE: hub["type"],
            CONF_HUB_NAME: hub["name"],
            CONF_HUB_MODEL: hub["modelName"],
            **data,
        },
        options=(
            {
                CONF_PING_ENABLED: True,
                CONF_LOCAL_HOST: HUB_IP,
                CONF_PING_INTERVAL: 10,
                CONF_SCAN_INTERVAL: 60,
                CONF_PING_MAC: HUB_MAC,
            }
            if options is None
            else options
        ),
    )


@pytest.fixture
def entry() -> MockConfigEntry:
    return make_entry()


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    """Set the hub up (the fake cloud and network must be in place)."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def entity_id(hass: HomeAssistant, platform: str, key: str, hub_id: str = HUB_ID) -> str:
    """An entity's ID, found by its unique ID."""
    from homeassistant.helpers import entity_registry as er

    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{hub_id}_{key}")
    assert found, f"no {platform} {key}"
    return found


def state(hass: HomeAssistant, platform: str, key: str) -> Any:
    """An entity's state object."""
    found = hass.states.get(entity_id(hass, platform, key))
    assert found is not None
    return found


def device_of(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    """The hub's device (one per entry)."""
    from homeassistant.helpers import device_registry as dr

    registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(registry, entry.entry_id)
    assert len(devices) == 1
    return devices[0]
