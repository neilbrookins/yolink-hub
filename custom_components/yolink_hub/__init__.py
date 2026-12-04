"""YoLink Hub: hub status (online, DC power, battery, firmware) plus a local ping."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import YoLinkApi
from .const import CONF_SECRET_KEY, CONF_UAID, DOMAIN
from .coordinator import YoLinkHubConfigEntry, YoLinkHubCoordinator

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]

type Account = tuple[str, str]  # (UAID, Secret Key)


def _account(entry: YoLinkHubConfigEntry) -> Account:
    return (entry.data[CONF_UAID], entry.data[CONF_SECRET_KEY])


async def async_setup_entry(hass: HomeAssistant, entry: YoLinkHubConfigEntry) -> bool:
    """Set up one hub."""
    # Hubs on the same YoLink account share one client, so they share one
    # access token instead of each asking for (and maybe replacing) their own.
    clients: dict[Account, YoLinkApi] = hass.data.setdefault(DOMAIN, {})
    key = _account(entry)
    if key not in clients:
        clients[key] = YoLinkApi(async_get_clientsession(hass), *key)
    coordinator = YoLinkHubCoordinator(hass, entry, clients[key])
    await coordinator.async_start_pinging()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: YoLinkHubConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: YoLinkHubConfigEntry) -> bool:
    """Unload one hub; drop its account's client once no hub uses it."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        key = _account(entry)
        in_use = any(
            _account(other) == key
            for other in hass.config_entries.async_entries(DOMAIN)
            if other.entry_id != entry.entry_id
            and other.state is ConfigEntryState.LOADED
        )
        clients: dict[Account, YoLinkApi] = hass.data.get(DOMAIN, {})
        if not in_use:
            clients.pop(key, None)
    return unloaded
