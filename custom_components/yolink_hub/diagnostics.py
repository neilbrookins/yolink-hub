"""Diagnostics (the hub's device page > ⋮ > Download diagnostics): what a
bug report or a "Needs review" report needs, in one file.

Left out (redacted): the UAID and Secret Key, the hub's and the account's
tokens, the Wi-Fi network name, and a cellular hub's SIM and modem numbers.
Kept: the hub's raw reply from the YoLink cloud otherwise as it came, its
LAN address and MAC (needed to tell ping problems apart), the settings, and
what every entity shows now.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.loader import async_get_integration

from .const import (
    CONF_HUB_MODEL,
    CONF_HUB_TOKEN,
    CONF_HUB_TYPE,
    CONF_SECRET_KEY,
    CONF_UAID,
    DOMAIN,
)
from .coordinator import YoLinkHubConfigEntry

TO_REDACT = {
    CONF_UAID,
    CONF_SECRET_KEY,
    CONF_HUB_TOKEN,
    "token",
    "access_token",
    "ssid",
    "iccid",
    "imei",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: YoLinkHubConfigEntry
) -> dict[str, Any]:
    """The hub as set up, and what the YoLink cloud and the ping say now."""
    coordinator = entry.runtime_data
    integration = await async_get_integration(hass, DOMAIN)
    data = coordinator.data
    return {
        "integration_version": str(integration.version),
        "hub": {
            "type": entry.data.get(CONF_HUB_TYPE),
            "model": entry.data.get(CONF_HUB_MODEL),
        },
        "config_entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "ping": {
            "address": coordinator.local_host,
            "every_seconds": coordinator.ping_interval if coordinator.local_host else None,
            "mac_answering": coordinator.local_mac,
            "mac_expected": coordinator.expected_mac,
        },
        "cloud": {
            "every_seconds": (
                coordinator.update_interval.total_seconds()
                if coordinator.update_interval
                else None
            ),
            "last_update_success": coordinator.last_update_success,
            "token_refusals_in_a_row": coordinator.auth_failures,
            "last_reply": async_redact_data(coordinator.last_reply, TO_REDACT),
        },
        "status": async_redact_data(asdict(data), TO_REDACT) if data else None,
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: YoLinkHubConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """The same, from the hub's device page (one hub per entry)."""
    return await async_get_config_entry_diagnostics(hass, entry)
