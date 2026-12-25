"""The hub set up: what each entity shows through every kind of outage, the
ping and its MAC check, and the cloud checks a ping change sets off."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging

from freezegun.api import FrozenDateTimeFactory
import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.yolink_hub.const import (
    CONF_HUB_TOKEN,
    CONF_LOCAL_HOST,
    CONF_PING_ENABLED,
    CONF_PING_MAC,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)

from .conftest import (
    HUB,
    HUB_ID,
    HUB_IP,
    HUB_MAC,
    FakeNetwork,
    FakeYoLink,
    Resp,
    device_of,
    entity_id as eid,
    make_entry,
    reply,
    setup,
    state,
)

OTHER_MAC = "3c:52:82:11:22:33"


async def ping_tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """The next ping (every 10 seconds), and any cloud checks it sets off."""
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def states(hass: HomeAssistant) -> dict[str, str]:
    """Every entity's state, by key."""
    keys = {
        "sensor": ["status", "dc", "battery", "firmware", "ethernet", "wifi"],
        "binary_sensor": ["online", "local_network", "yolink_cloud", "needs_review"],
    }
    return {key: state(hass, platform, key).state for platform, ks in keys.items() for key in ks}


# ---- what the entities show


async def test_normal(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert states(hass) == {
        "status": "online",
        "dc": "connected",
        "battery": "standby",
        "firmware": "1316",
        "ethernet": "connected",
        "wifi": "not_connected",
        "online": "on",
        "local_network": "on",
        "yolink_cloud": "on",
        "needs_review": "off",
    }
    assert state(hass, "sensor", "ethernet").attributes["ip_address"] == HUB_IP
    assert state(hass, "sensor", "wifi").attributes["ssid"] is None
    assert state(hass, "sensor", "battery").attributes["battery_state_code"] == 3
    assert state(hass, "sensor", "status").attributes["api_code"] == "000000"
    local = state(hass, "binary_sensor", "local_network").attributes
    assert (local["mac"], local["expected_mac"]) == (HUB_MAC, HUB_MAC)
    assert state(hass, "sensor", "last_cloud_check").attributes["reason"] == "startup"
    # one device, named, with its model and firmware
    device = device_of(hass, entry)
    assert device is not None
    assert (device.name, device.model, device.sw_version) == ("Pro Hub", "YS1613-UC", "1316")
    assert device.manufacturer == "YoSmart"


@pytest.mark.parametrize(
    ("name", "alive", "expected"),
    [
        ("ac_unplugged", True, {"status": "online", "dc": "disconnected", "battery": "supply"}),
        ("ac_restored", True, {"status": "online", "dc": "connected", "battery": "charging"}),
        (
            "ethernet_unplugged",
            False,
            {"status": "offline", "dc": STATE_UNAVAILABLE, "battery": STATE_UNAVAILABLE},
        ),
        ("ethernet_unplugged", True, {"status": "offline_cloud_lan_ok"}),
        ("normal", False, {"status": "online_no_ping"}),
        (
            "battery_maintenance",
            True,
            {"status": "online", "battery": "under_maintenance", "needs_review": "off"},
        ),
    ],
)
async def test_captured_replies(
    hass: HomeAssistant,
    cloud: FakeYoLink,
    network: FakeNetwork,
    entry: MockConfigEntry,
    name: str,
    alive: bool,
    expected: dict[str, str],
) -> None:
    cloud.states[HUB_ID] = reply(name)
    network.alive[HUB_IP] = alive
    await setup(hass, entry)
    shown = states(hass)
    assert {key: shown[key] for key in expected} == expected


async def test_battery_maintenance_remaining(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    cloud.states[HUB_ID] = reply("battery_maintenance")
    await setup(hass, entry)
    remaining = state(hass, "sensor", "battery_maintenance_remaining")
    assert remaining.attributes["unit_of_measurement"] == "min"
    assert float(remaining.state) == pytest.approx(60.48, abs=0.01)  # 3628518 ms
    cloud.states[HUB_ID] = reply("normal")
    await entry.runtime_data.async_refresh()
    remaining = state(hass, "sensor", "battery_maintenance_remaining")
    assert remaining.state == STATE_UNAVAILABLE  # only while under maintenance


async def test_cloud_down(
    hass: HomeAssistant,
    cloud: FakeYoLink,
    network: FakeNetwork,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    await setup(hass, entry)
    coordinator = entry.runtime_data
    cloud.down = True
    coordinator.api.invalidate_token()
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    shown = states(hass)
    assert shown["status"] == "cloud_down_lan_ok"
    assert shown["yolink_cloud"] == "off"
    # nothing stale: the hub's own readings are unavailable, not old values
    assert shown["dc"] == shown["battery"] == shown["online"] == STATE_UNAVAILABLE
    assert caplog.text.count("YoLink cloud unreachable") == 1  # logged once
    network.alive[HUB_IP] = False
    await coordinator.async_refresh()  # (the ping changes between)
    cloud.down = False
    caplog.clear()
    await coordinator.async_refresh()
    assert "YoLink cloud reachable again" in caplog.text


async def test_no_ping(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork
) -> None:
    # a Local network sensor left from when the ping was on is removed
    entry = make_entry({CONF_PING_ENABLED: False, CONF_LOCAL_HOST: HUB_IP, CONF_SCAN_INTERVAL: 60})
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "binary_sensor", DOMAIN, f"{HUB_ID}_local_network", config_entry=entry
    )
    await setup(hass, entry)
    assert network.pings == []
    assert state(hass, "sensor", "status").state == "online"
    assert er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{HUB_ID}_local_network"
    ) is None


# ---- needs review


async def test_needs_review(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    odd = reply("normal")
    odd["data"]["other"]["power"]["batteryState"] = 0
    odd["data"]["newThing"] = 1
    cloud.states[HUB_ID] = odd
    await setup(hass, entry)
    review = state(hass, "binary_sensor", "needs_review")
    assert review.state == "on"
    assert any("code 0" in reason for reason in review.attributes["reasons"])
    assert any("newThing" in reason for reason in review.attributes["reasons"])
    assert state(hass, "sensor", "battery").state == "code_0"


async def test_unknown_code_renews_tokens(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    await setup(hass, entry)
    # the hub's token changed: refused once, renewed from the device list
    for hub in cloud.accounts[next(iter(cloud.accounts))]:
        if hub["deviceId"] == HUB_ID:
            hub["token"] = "hub_token_2"
    cloud.queue[HUB_ID] = [{"code": "010104", "desc": "Token is expired"}]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entry.data[CONF_HUB_TOKEN] == "hub_token_2"
    assert state(hass, "sensor", "status").state == "online"


async def test_unknown_code_persists(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    cloud.states[HUB_ID] = {"code": "999999", "desc": "Mystery"}
    await setup(hass, entry)
    assert state(hass, "sensor", "status").state == "unexpected_response"
    review = state(hass, "binary_sensor", "needs_review")
    assert review.attributes["reasons"] == ["Unexpected YoLink API response code 999999: Mystery"]


async def test_token_refused(
    hass: HomeAssistant,
    cloud: FakeYoLink,
    network: FakeNetwork,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await setup(hass, entry)
    coordinator = entry.runtime_data
    no_token = {"code": "010000", "msg": "Service busy", "access_token": None}

    # once (a passing glitch, seen in testing): no alarm
    cloud.token_replies = [Resp(200, no_token), Resp(200, no_token)]
    coordinator.api.invalidate_token()
    await coordinator.async_refresh()
    assert state(hass, "binary_sensor", "needs_review").state == "off"
    assert state(hass, "sensor", "status").state == "cloud_down_lan_ok"
    assert "Service busy" in caplog.text
    await coordinator.async_refresh()
    assert coordinator.auth_failures == 0

    # three checks in a row: flagged, and re-authentication asked for, once
    caplog.clear()
    cloud.token_replies = [Resp(200, no_token)] * 8
    for _ in range(4):
        coordinator.api.invalidate_token()
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    review = state(hass, "binary_sensor", "needs_review")
    assert review.state == "on"
    assert "credentials_rejected" in review.attributes["reasons"][0]
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1 and "Token request rejected" in errors[0].getMessage()


# ---- the ping, and the cloud checks a change sets off


async def test_ping_change_checks_the_cloud(
    hass: HomeAssistant,
    cloud: FakeYoLink,
    network: FakeNetwork,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    assert cloud.state_calls() == 1
    checks: list[tuple[str, str]] = []

    def seen() -> None:
        data = entry.runtime_data.data
        checks.append((data.cloud_check_reason, data.status))

    entry.async_on_unload(entry.runtime_data.async_add_listener(seen))

    # The hub stops answering. The cloud still says online once (it lags),
    # then agrees.
    cloud.queue[HUB_ID] = [reply("normal"), reply("ethernet_unplugged")]
    network.alive[HUB_IP] = False
    await ping_tick(hass, freezer)
    assert ("ping failed", "online_no_ping") in checks
    assert checks[-1] == ("ping failed, follow-up", "offline")
    assert cloud.state_calls() == 3

    # still not answering: no more cloud checks
    checks.clear()
    await ping_tick(hass, freezer)
    assert cloud.state_calls() == 3

    # It answers again; the hub takes two more checks to reconnect.
    cloud.queue[HUB_ID] = [reply("ethernet_unplugged")] * 2 + [reply("normal")]
    network.alive[HUB_IP] = True
    await ping_tick(hass, freezer)
    assert [c for c in checks if c[0].startswith("ping recovered")] == [
        ("ping recovered", "offline_cloud_lan_ok"),
        ("ping recovered, follow-up", "offline_cloud_lan_ok"),
        ("ping recovered, follow-up", "online"),
    ]
    assert cloud.state_calls() == 6
    attrs = state(hass, "sensor", "last_cloud_check").attributes
    assert attrs["reason"] == "ping recovered, follow-up"


async def test_slow_ping_is_skipped(
    hass: HomeAssistant,
    cloud: FakeYoLink,
    network: FakeNetwork,
    entry: MockConfigEntry,
) -> None:
    await setup(hass, entry)
    coordinator = entry.runtime_data
    coordinator._pinging = True  # the previous ping still waiting
    pings = len(network.pings)
    await coordinator._ping_tick(datetime.now(timezone.utc))
    assert len(network.pings) == pings


async def test_mac_learned(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork
) -> None:
    # set up before 0.1.8: an address, no switch, no MAC
    entry = make_entry({CONF_LOCAL_HOST: HUB_IP, CONF_SCAN_INTERVAL: 60})
    await setup(hass, entry)
    assert entry.options[CONF_PING_MAC] == HUB_MAC
    assert entry.state is ConfigEntryState.LOADED
    assert state(hass, "binary_sensor", "local_network").state == "on"


async def test_different_device_answers(
    hass: HomeAssistant,
    cloud: FakeYoLink,
    network: FakeNetwork,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await setup(hass, entry)
    calls = cloud.state_calls()
    network.arp[HUB_IP] = OTHER_MAC
    await ping_tick(hass, freezer)
    await ping_tick(hass, freezer)
    local = state(hass, "binary_sensor", "local_network")
    assert local.state == STATE_UNAVAILABLE  # its pings no longer count
    review = state(hass, "binary_sensor", "needs_review")
    assert review.state == "on"
    assert OTHER_MAC in review.attributes["reasons"][0]
    assert state(hass, "sensor", "status").state == "online"
    assert cloud.state_calls() == calls  # no cloud checks set off
    warned = [
        (r.name, r.levelname, r.getMessage())
        for r in caplog.records
        if r.getMessage().startswith("A different device")
    ]
    assert len(warned) == 1, warned

    network.arp[HUB_IP] = HUB_MAC
    await ping_tick(hass, freezer)
    assert state(hass, "binary_sensor", "local_network").state == "on"
    assert state(hass, "binary_sensor", "needs_review").state == "off"


async def test_hub_across_a_router(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork
) -> None:
    network.alive["10.8.0.50"] = True  # over a VPN: no MAC to see
    entry = make_entry(
        {CONF_PING_ENABLED: True, CONF_LOCAL_HOST: "10.8.0.50", CONF_PING_MAC: None}
    )
    await setup(hass, entry)
    assert state(hass, "binary_sensor", "local_network").state == "on"
    assert state(hass, "sensor", "status").state == "online"


# ---- battery state since


async def test_battery_since(
    hass: HomeAssistant,
    cloud: FakeYoLink,
    network: FakeNetwork,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    def at(minute: int) -> datetime:
        return datetime(2026, 11, 12, 19, minute, tzinfo=timezone.utc)

    async def poll(minute: int, name: str) -> State:
        freezer.move_to(at(minute))
        cloud.states[HUB_ID] = reply(name)
        await entry.runtime_data.async_refresh()
        return state(hass, "sensor", "battery_since")

    freezer.move_to(at(0))
    await setup(hass, entry)
    since = state(hass, "sensor", "battery_since")
    assert since.state == at(0).isoformat()
    assert since.attributes["exact_start"] is False  # first seen, not seen begin
    assert (await poll(5, "normal")).state == at(0).isoformat()
    since = await poll(10, "ac_unplugged")
    assert (since.state, since.attributes["battery_state"]) == (at(10).isoformat(), "supply")
    assert since.attributes["exact_start"] is True
    assert (await poll(20, "ethernet_unplugged")).state == STATE_UNAVAILABLE
    since = await poll(25, "ac_unplugged")  # back, still on battery
    assert since.state == at(10).isoformat()
    since = await poll(40, "ac_restored")
    assert (since.state, since.attributes["battery_state"]) == (at(40).isoformat(), "charging")
    assert since.attributes["exact_start"] is True


@pytest.mark.parametrize(
    ("name", "expected", "exact"),
    [
        ("ac_restored", "2026-11-12T19:40:00+00:00", True),  # same state: kept
        ("normal", None, False),  # changed while stopped: first seen now
    ],
)
async def test_battery_since_after_restart(
    hass: HomeAssistant,
    cloud: FakeYoLink,
    network: FakeNetwork,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    name: str,
    expected: str | None,
    exact: bool,
) -> None:
    entry.add_to_hass(hass)
    entity_id = er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{HUB_ID}_battery_since",
        suggested_object_id="pro_hub_battery_state_since",
        config_entry=entry,
    ).entity_id
    mock_restore_cache(
        hass,
        [
            State(
                entity_id,
                "2026-11-12T19:40:00+00:00",
                {"battery_state": "charging", "exact_start": True},
            )
        ],
    )
    now = datetime(2026, 11, 12, 20, 0, tzinfo=timezone.utc)
    freezer.move_to(now)
    cloud.states[HUB_ID] = reply(name)
    await setup(hass, entry)
    since = hass.states.get(entity_id)
    assert since is not None
    assert since.state == (expected or now.isoformat())
    assert since.attributes["exact_start"] is exact


# ---- the device, and several hubs


async def test_firmware_update_shown_on_device(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    await setup(hass, entry)
    newer = reply("normal")
    newer["data"]["version"] = "1320"
    cloud.states[HUB_ID] = newer
    await entry.runtime_data.async_refresh()
    device = device_of(hass, entry)
    assert device is not None and device.sw_version == "1320"


async def test_hubs_share_one_token(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    second_hub = {**HUB, "deviceId": "d88b4c1613019999", "name": "Rink Hub"}
    cloud.states[second_hub["deviceId"]] = reply("normal")
    first = await setup(hass, make_entry())
    second = await setup(
        hass, make_entry({CONF_PING_ENABLED: False, CONF_LOCAL_HOST: ""}, hub=second_hub)
    )
    assert cloud.issued == 1
    assert first.runtime_data.api is second.runtime_data.api

    assert await hass.config_entries.async_unload(first.entry_id)
    assert hass.data[DOMAIN]  # still used by the second hub
    assert await hass.config_entries.async_unload(second.entry_id)
    assert hass.data[DOMAIN] == {}


# ---- hubs without a battery


BATTERY_KEYS = ["dc", "battery", "battery_since", "battery_maintenance_remaining"]


def _no_power_reply() -> dict:
    bare = reply("normal")
    bare["data"].pop("other")  # no power or battery fields at all
    return bare


@pytest.mark.parametrize(
    ("model", "hub_reply"),
    [
        ("YS1603-UC", reply("normal")),  # known model, whatever it reports
        ("YS9999-UC", _no_power_reply()),  # any hub that reports no battery state
    ],
)
async def test_battery_entities_disabled_without_battery(
    hass: HomeAssistant,
    cloud: FakeYoLink,
    network: FakeNetwork,
    model: str,
    hub_reply: dict,
) -> None:
    cloud.states[HUB_ID] = hub_reply
    entry = make_entry(hub_model=model)
    await setup(hass, entry)
    registry = er.async_get(hass)
    for key in BATTERY_KEYS:
        entity = registry.async_get(eid(hass, "sensor", key))
        assert entity is not None
        assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION, key
        assert hass.states.get(entity.entity_id) is None
    # everything else is still shown
    assert state(hass, "sensor", "status").state == "online"
    assert state(hass, "sensor", "firmware").state == "1316"


async def test_battery_entities_enabled_on_pro_hub(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    await setup(hass, entry)
    for key in BATTERY_KEYS:
        assert er.async_get(hass).async_get(eid(hass, "sensor", key)).disabled_by is None
