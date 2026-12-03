"""UI setup: credentials, pick the hub, local ping and polling intervals."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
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

from .localcheck import DEFAULT_ON, LocalCheck, async_check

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

    def __init__(self, hass, hub_id: str) -> None:
        self._hass = hass
        self._hub_id = hub_id
        self._check: LocalCheck | None = None
        self._confirmed_host: str | None = None

    async def check(self, host: str) -> LocalCheck:
        host = (host or "").strip()
        if self._check is None or self._check.host != host:
            self._check = await async_check(self._hass, host, self._hub_id)
        return self._check

    async def initial(self, host: str, current: dict[str, Any] | None) -> tuple[vol.Schema, dict[str, str]]:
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
        options = {
            CONF_PING_ENABLED: ping_on,
            CONF_LOCAL_HOST: host,
            CONF_PING_INTERVAL: int(user_input[CONF_PING_INTERVAL]),
            CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
            CONF_PING_MAC: None,
        }
        schema = _settings_schema(
            ping_on, host, options[CONF_PING_INTERVAL], options[CONF_SCAN_INTERVAL]
        )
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

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the YoLink User Access Credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            uaid = user_input[CONF_UAID].strip()
            secret = user_input[CONF_SECRET_KEY].strip()
            api = YoLinkApi(async_get_clientsession(self.hass), uaid, secret)
            try:
                devices = await api.device_list()
            except YoLinkAuthError:
                errors["base"] = "invalid_auth"
            except YoLinkCloudError as err:
                _LOGGER.warning("YoLink cloud error during setup: %s", err)
                errors["base"] = "cannot_connect"
            else:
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
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_UAID): TextSelector(),
                    vol.Required(CONF_SECRET_KEY): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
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

        # Start from the address the hub reports for itself.
        try:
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
        return YoLinkHubOptionsFlow()


class YoLinkHubOptionsFlow(OptionsFlow):
    """Change the local ping or polling intervals later."""

    def __init__(self) -> None:
        self._local: LocalSettings | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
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
