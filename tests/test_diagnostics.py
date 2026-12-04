"""Diagnostics (the device page > Download diagnostics) and what the quality
scale asks of the integration's files: translations, icons, version."""

from __future__ import annotations

import json
from pathlib import Path
import re

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.yolink_hub.const import DOMAIN
from custom_components.yolink_hub.diagnostics import (
    async_get_config_entry_diagnostics,
    async_get_device_diagnostics,
)
from custom_components.yolink_hub.status import BATTERY_CONFIRMED, STATUSES

from .conftest import HUB_ID, HUB_IP, HUB_MAC, SECRET, UAID, FakeNetwork, FakeYoLink, reply, setup

ROOT = Path(__file__).parent.parent
COMPONENT = ROOT / "custom_components" / DOMAIN


async def test_diagnostics(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    named = reply("normal")
    named["data"]["wifi"] = {"enable": True, "ssid": "Brookins Home", "ip": "192.168.0.9"}
    cloud.states[HUB_ID] = named
    await setup(hass, entry)
    found = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(found, default=str)
    # what's private is left out
    for private in (UAID, SECRET, "hub_token_1", "Brookins Home", '"t1"'):
        assert private not in text, private
    assert found["cloud"]["last_reply"]["data"]["wifi"]["ssid"] == "**REDACTED**"
    # what's needed to help is there
    manifest = json.loads((COMPONENT / "manifest.json").read_text())
    assert found["integration_version"] == manifest["version"]
    assert found["hub"] == {"type": "Hub", "model": "YS1613-UC"}
    assert found["ping"] == {
        "address": HUB_IP,
        "every_seconds": 10,
        "mac_answering": HUB_MAC,
        "mac_expected": HUB_MAC,
    }
    assert found["cloud"]["every_seconds"] == 60
    assert found["cloud"]["last_reply"]["data"]["version"] == "1316"
    assert found["status"]["status"] == "online"
    assert found["status"]["review_reasons"] == []
    assert found["config_entry"]["options"]["ping_mac"] == HUB_MAC

    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, HUB_ID)})
    assert device is not None
    assert await async_get_device_diagnostics(hass, entry, device) == found


def test_translations_complete() -> None:
    strings = json.loads((COMPONENT / "strings.json").read_text())
    english = json.loads((COMPONENT / "translations" / "en.json").read_text())
    assert strings == english  # (en.json is what Home Assistant reads)
    sensors = strings["entity"]["sensor"]
    assert set(sensors["status"]["state"]) == set(STATUSES)
    assert set(BATTERY_CONFIRMED.values()) <= set(sensors["battery"]["state"])
    # every field of every form explained
    for flow in (strings["config"]["step"], strings["options"]["step"]):
        for step in flow.values():
            assert set(step.get("data", {})) == set(step.get("data_description", {}))


def test_icons_match_entities() -> None:
    icons = json.loads((COMPONENT / "icons.json").read_text())["entity"]
    strings = json.loads((COMPONENT / "strings.json").read_text())["entity"]
    for platform, entities in icons.items():
        for key, icon in entities.items():
            assert key in strings[platform], key
            assert icon["default"].startswith("mdi:")
            for value in icon.get("state", {}):
                if platform == "sensor":
                    assert value in strings[platform][key]["state"], (key, value)


def test_changelog_has_this_version() -> None:
    manifest = json.loads((COMPONENT / "manifest.json").read_text())
    changelog = (ROOT / "CHANGELOG.md").read_text()
    assert re.search(rf"^## {re.escape(manifest['version'])}$", changelog, re.M)
