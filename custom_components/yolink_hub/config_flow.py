"""UI setup: credentials, pick the hub, local ping and polling intervals."""

from __future__ import annotations

from collections.abc import Mapping
from ipaddress import ip_address
import logging
from typing import Any

try:  # Home Assistant 2026.9 and later validate with probatio
    import probatio as vol
except ImportError:  # (before: voluptuous, which probatio replaces)
    import voluptuous as vol  # type: ignore[no-redef, import-not-found, unused-ignore]

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .api import YoLinkApi, YoLinkAuthError, YoLinkCloudError
from .const import (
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
    DEFAULT_PING_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_PING_INTERVAL,
    MAX_SCAN_INTERVAL,
    MIN_PING_INTERVAL,
    MIN_SCAN_INTERVAL,
)

from .localcheck import DEFAULT_ON, LocalCheck, async_check, normalize_mac

_LOGGER = logging.getLogger(__name__)


def _settings_schema(ping_on: bool, host: str, ping: int, cloud: int) -> vol.Schema:
    """Ping switch, hub address, ping interval and cloud interval."""
    return vol.Schema(
        {
            vol.Required(CONF_PING_ENABLED, default=ping_on): BooleanSelector(),
            vol.Optional(CONF_LOCAL_HOST, description={"suggested_value": host}): TextSelector(),
            vol.Required(CONF_PING_INTERVAL, default=ping): _interval_selector(
                MIN_PING_INTERVAL, MAX_PING_INTERVAL, 5
            ),
            vol.Required(CONF_SCAN_INTERVAL, default=cloud): _interval_selector(
                MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL, 10
            ),
        }
    )


class LocalSettings:
    """The local-ping form, shared by setup and Configure.

    A check of the address (ping plus MAC) picks the switch's starting
    position and is described on the form. It never blocks: turning the ping
    on for an address that doesn't look like the hub just asks for one more
    Submit, after the form says what answered there.
    """

    def __init__(self, hass: HomeAssistant, hub_id: str) -> None:
        self._hass = hass
        self._hub_id = hub_id
        self._check: LocalCheck | None = None
        self._confirmed_host: str | None = None

    async def check(self, host: str) -> LocalCheck:
        host = (host or "").strip()
        if self._check is None or self._check.host != host:
            self._check = await async_check(self._hass, host, self._hub_id)
        return self._check

    async def initial(
        self, host: str, current: dict[str, Any] | None
    ) -> tuple[vol.Schema, dict[str, str]]:
        """Form for a first showing: switch on by default only for a YoLink MAC."""
        result = await self.check(host)
        current = current or {}
        ping_on = current.get(CONF_PING_ENABLED, result.kind in DEFAULT_ON)
        schema = _settings_schema(
            ping_on,
            host,
            current.get(CONF_PING_INTERVAL, DEFAULT_PING_INTERVAL),
            current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )
        return schema, {"check": result.message}

    async def submit(
        self, user_input: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, vol.Schema, dict[str, str], dict[str, str]]:
        """(options to save, or None plus the form to show again with errors)."""
        host = (user_input.get(CONF_LOCAL_HOST) or "").strip()
        ping_on = bool(user_input.get(CONF_PING_ENABLED))
        ping_every = int(user_input[CONF_PING_INTERVAL])
        cloud_every = int(user_input[CONF_SCAN_INTERVAL])
        options: dict[str, Any] = {
            CONF_PING_ENABLED: ping_on,
            CONF_LOCAL_HOST: host,
            CONF_PING_INTERVAL: ping_every,
            CONF_SCAN_INTERVAL: cloud_every,
            CONF_PING_MAC: None,
        }
        schema = _settings_schema(ping_on, host, ping_every, cloud_every)
        if not ping_on:
            return options, schema, {}, {}
        if not host:
            return None, schema, {"check": "Enter the hub's address to ping it."}, {
                CONF_LOCAL_HOST: "host_required"
            }
        result = await self.check(host)
        if result.kind not in DEFAULT_ON and self._confirmed_host != host:
            self._confirmed_host = host  # the next Submit turns it on anyway
            return None, schema, {"check": result.message}, {"base": "confirm_ping"}
        options[CONF_PING_MAC] = result.mac  # remembered to spot a different device later
        return options, schema, {}, {}


def _is_hub(dev: dict[str, Any]) -> bool:
    return "hub" in str(dev.get("type", "")).lower()


def _credentials_schema(uaid: str = "", secret: str = "") -> vol.Schema:
    """UAID and Secret Key, with any known values filled in."""
    return vol.Schema(
        {
            vol.Required(CONF_UAID, description={"suggested_value": uaid}): TextSelector(),
            vol.Required(
                CONF_SECRET_KEY, description={"suggested_value": secret}
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
        }
    )


def _is_ip(host: str | None) -> bool:
    try:
        ip_address(host or "")
    except ValueError:
        return False
    return True


async def _devices(
    hass: HomeAssistant, uaid: str, secret: str, errors: dict[str, str]
) -> tuple[YoLinkApi, list[dict[str, Any]]] | None:
    """The account's devices, or None with errors["base"] set."""
    api = YoLinkApi(async_get_clientsession(hass), uaid, secret)
    try:
        return api, await api.device_list()
    except YoLinkAuthError:
        errors["base"] = "invalid_auth"
    except YoLinkCloudError as err:
        _LOGGER.warning("YoLink cloud error during setup: %s", err)
        errors["base"] = "cannot_connect"
    return None


def _interval_selector(low: int, high: int, step: int) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=low,
            max=high,
            step=step,
            unit_of_measurement="seconds",
            mode=NumberSelectorMode.BOX,
        )
    )


class YoLinkHubConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a YoLink hub."""

    VERSION = 1

    def __init__(self) -> None:
        self._creds: dict[str, str] = {}
        self._hubs: list[dict[str, Any]] = []
        self._hub: dict[str, Any] = {}
        self._api: YoLinkApi | None = None
        self._local: LocalSettings | None = None
        self._suggested_host = ""
        self._discovered_host = ""  # from DHCP discovery

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the YoLink User Access Credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            uaid = user_input[CONF_UAID].strip()
            secret = user_input[CONF_SECRET_KEY].strip()
            found = await _devices(self.hass, uaid, secret, errors)
            if found is not None:
                api, devices = found
                hubs = [d for d in devices if _is_hub(d)]
                configured = {e.unique_id for e in self._async_current_entries()}
                self._hubs = [h for h in hubs if h.get("deviceId") not in configured]
                if not hubs:
                    errors["base"] = "no_hubs"
                elif not self._hubs:
                    return self.async_abort(reason="all_hubs_configured")
                else:
                    self._creds = {CONF_UAID: uaid, CONF_SECRET_KEY: secret}
                    self._api = api
                    if len(self._hubs) == 1:
                        return await self._select_hub(self._hubs[0])
                    return await self.async_step_hub()
        # A hub found on the network: offer the credentials already in use.
        known: Mapping[str, Any] = {}
        if self._discovered_host:
            known = next(
                (e.data for e in self._async_current_entries(include_ignore=False)), {}
            )
        return self.async_show_form(
            step_id="user",
            data_schema=_credentials_schema(
                known.get(CONF_UAID, ""), known.get(CONF_SECRET_KEY, "")
            ),
            errors=errors,
        )

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """A YoLink device (MAC D8:8B:4C...) got an address on the network.

        A hub already set up is recognized by the MAC its ping remembered: if
        its address changed, the ping follows it. Anything else is offered
        for setup, with the address filled in.
        """
        mac = format_mac(discovery_info.macaddress)
        host = discovery_info.ip
        for entry in self._async_current_entries(include_ignore=False):
            opts = entry.options
            if normalize_mac(opts.get(CONF_PING_MAC)) == mac:
                old = opts.get(CONF_LOCAL_HOST)
                # Only an address that was an IP; a name the user typed stays.
                if opts.get(CONF_PING_ENABLED, bool(old)) and old != host and _is_ip(old):
                    _LOGGER.info(
                        "Hub %s moved from %s to %s; pinging the new address",
                        entry.title, old, host,
                    )
                    self.hass.config_entries.async_update_entry(
                        entry, options={**opts, CONF_LOCAL_HOST: host}
                    )  # the entry reloads with it
                return self.async_abort(reason="already_configured")
            if opts.get(CONF_LOCAL_HOST) == host or str(
                entry.data.get(CONF_HUB_ID, "")
            ).lower().endswith(mac.replace(":", "")[-4:]):
                # Its address, or a Pro Hub's ID ending (its MAC's last bytes).
                return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(mac)  # so "Ignore" keeps it quiet
        self._abort_if_unique_id_configured()
        self._discovered_host = host
        self.context["title_placeholders"] = {"host": host}
        return await self.async_step_user()

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """YoLink kept refusing the UAID / Secret Key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """New User Access Credentials for a hub already set up."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            uaid = user_input[CONF_UAID].strip()
            secret = user_input[CONF_SECRET_KEY].strip()
            found = await _devices(self.hass, uaid, secret, errors)
            if found is not None:
                devices = {d.get("deviceId"): d for d in found[1]}
                hub = devices.get(entry.data[CONF_HUB_ID])
                if hub is None:
                    errors["base"] = "wrong_account"
                else:
                    self._update_account(entry, uaid, secret, devices)
                    self.hass.config_entries.async_update_entry(
                        entry,
                        data={
                            **entry.data,
                            CONF_UAID: uaid,
                            CONF_SECRET_KEY: secret,
                            CONF_HUB_TOKEN: hub.get("token") or entry.data[CONF_HUB_TOKEN],
                        },
                    )  # the entry reloads with them
                    return self.async_abort(reason="reauth_successful")
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_credentials_schema(entry.data.get(CONF_UAID, "")),
            errors=errors,
            description_placeholders={"hub": entry.title},
        )

    def _update_account(
        self,
        entry: ConfigEntry,
        uaid: str,
        secret: str,
        devices: dict[Any, dict[str, Any]],
    ) -> None:
        """Other hubs set up with the same old credentials get the new ones too."""
        old = (entry.data.get(CONF_UAID), entry.data.get(CONF_SECRET_KEY))
        for other in self._async_current_entries(include_ignore=False):
            if (
                other.entry_id == entry.entry_id
                or (other.data.get(CONF_UAID), other.data.get(CONF_SECRET_KEY)) != old
                or other.data.get(CONF_HUB_ID) not in devices
            ):
                continue
            for flow in self.hass.config_entries.flow.async_progress_by_handler(
                DOMAIN, match_context={"entry_id": other.entry_id}
            ):
                self.hass.config_entries.flow.async_abort(flow["flow_id"])
            self.hass.config_entries.async_update_entry(
                other, data={**other.data, CONF_UAID: uaid, CONF_SECRET_KEY: secret}
            )

    async def async_step_hub(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the hub when the account has more than one."""
        if user_input is not None:
            hub = next(h for h in self._hubs if h["deviceId"] == user_input[CONF_HUB_ID])
            return await self._select_hub(hub)
        options = [
            SelectOptionDict(
                value=h["deviceId"], label=f"{h.get('name')} ({h.get('modelName')})"
            )
            for h in self._hubs
        ]
        return self.async_show_form(
            step_id="hub",
            data_schema=vol.Schema(
                {vol.Required(CONF_HUB_ID): SelectSelector(SelectSelectorConfig(options=options))}
            ),
        )

    async def _select_hub(self, hub: dict[str, Any]) -> ConfigFlowResult:
        await self.async_set_unique_id(hub["deviceId"])
        self._abort_if_unique_id_configured()
        self._hub = hub
        return await self.async_step_local()

    async def async_step_local(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Whether and where to ping the hub, and how often to check."""
        hub = self._hub
        if self._local is None:
            self._local = LocalSettings(self.hass, hub["deviceId"])
        placeholders = {"hub": hub.get("name", "")}
        if user_input is not None:
            options, schema, extra, errors = await self._local.submit(user_input)
            if options is not None:
                return self.async_create_entry(
                    title=hub.get("name") or "YoLink Hub",
                    data={
                        **self._creds,
                        CONF_HUB_ID: hub["deviceId"],
                        CONF_HUB_TOKEN: hub["token"],
                        CONF_HUB_TYPE: hub["type"],
                        CONF_HUB_NAME: hub.get("name") or "YoLink Hub",
                        CONF_HUB_MODEL: hub.get("modelName"),
                    },
                    options=options,
                )
            return self.async_show_form(
                step_id="local", data_schema=schema, errors=errors,
                description_placeholders={**placeholders, **extra},
            )

        # Start from the address the hub reports for itself (or, failing
        # that, the one it was discovered at).
        self._suggested_host = self._discovered_host
        try:
            assert self._api is not None
            reply = await self._api.get_state(hub["type"], hub["deviceId"], hub["token"])
            data = reply.get("data") or {}
            for link in ("eth", "wifi"):
                part = data.get(link) or {}
                if part.get("enable") and part.get("ip"):
                    self._suggested_host = part["ip"]
                    break
        except (YoLinkCloudError, YoLinkAuthError):
            pass
        schema, extra = await self._local.initial(self._suggested_host, None)
        return self.async_show_form(
            step_id="local", data_schema=schema,
            description_placeholders={**placeholders, **extra},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Configure: the local ping and how often to check."""
        return YoLinkHubOptionsFlow()


class YoLinkHubOptionsFlow(OptionsFlow):
    """Change the local ping or polling intervals later."""

    def __init__(self) -> None:
        self._local: LocalSettings | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The same form as at setup."""
        if self._local is None:
            self._local = LocalSettings(self.hass, self.config_entry.data[CONF_HUB_ID])
        if user_input is not None:
            options, schema, extra, errors = await self._local.submit(user_input)
            if options is not None:
                return self.async_create_entry(data=options)
            return self.async_show_form(
                step_id="init", data_schema=schema, errors=errors,
                description_placeholders=extra,
            )
        opts = dict(self.config_entry.options)
        host = opts.get(CONF_LOCAL_HOST, "")
        # Entries from before 0.1.8 have no switch: an address meant "ping it".
        opts.setdefault(CONF_PING_ENABLED, bool(host))
        schema, extra = await self._local.initial(host, opts)
        return self.async_show_form(
            step_id="init", data_schema=schema, description_placeholders=extra
        )
