"""Pings the hub on the LAN often, and checks the YoLink cloud less often.

When the ping result changes (the hub stops or starts answering), the cloud is
checked again: at once when the ping fails, a few seconds later when it
recovers (the hub needs a moment to reconnect to the cloud), then every few
seconds until the cloud agrees with the ping, for at most a minute. So the
status settles within seconds without polling the cloud more often.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .api import YoLinkApi, YoLinkAuthError, YoLinkCloudError
from .const import (
    CONF_HUB_ID,
    CONF_HUB_MODEL,
    CONF_HUB_TOKEN,
    CONF_HUB_TYPE,
    CONF_LOCAL_HOST,
    CONF_PING_ENABLED,
    CONF_PING_INTERVAL,
    CONF_PING_MAC,
    CONF_SCAN_INTERVAL,
    DEFAULT_PING_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    AUTH_FAILURES_BEFORE_REVIEW,
    DOMAIN,
    FOLLOW_UP_EVERY,
    NO_BATTERY_MODELS,
    FOLLOW_UP_WINDOW,
    RECOVERY_FIRST_CHECK,
)
from .localcheck import Pinger, normalize_mac, read_arp_mac
from .status import KNOWN_CODES, HubData, parse

_LOGGER = logging.getLogger(__name__)


type YoLinkHubConfigEntry = ConfigEntry[YoLinkHubCoordinator]


class YoLinkHubCoordinator(DataUpdateCoordinator[HubData]):
    """Cloud checks on the update interval; pings on their own, faster timer."""

    config_entry: YoLinkHubConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: YoLinkHubConfigEntry, api: YoLinkApi
    ) -> None:
        interval = entry.options.get(
            CONF_SCAN_INTERVAL, entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=int(interval)),
        )
        self.api = api
        self.hub_id: str = entry.data[CONF_HUB_ID]
        self.hub_type: str = entry.data[CONF_HUB_TYPE]
        self._hub_token: str = entry.data[CONF_HUB_TOKEN]
        opts = entry.options
        host = (opts.get(CONF_LOCAL_HOST, entry.data.get(CONF_LOCAL_HOST)) or "").strip()
        # Entries from before 0.1.8 have no switch: an address meant "ping it".
        ping_on = opts.get(CONF_PING_ENABLED, bool(host))
        self.local_host: str | None = host if ping_on and host else None
        self._expected_mac: str | None = normalize_mac(opts.get(CONF_PING_MAC))
        self._local_mac: str | None = None
        self._mac_mismatch: str | None = None
        self._pinger = Pinger()
        self.ping_interval = int(opts.get(CONF_PING_INTERVAL, DEFAULT_PING_INTERVAL))
        self._cloud_was_down = False
        self._local: bool | None = None  # latest ping result
        self._pinging = False
        self._reply: dict[str, Any] | None = None  # latest cloud reply (None = unreachable)
        self._extra: list[str] = []
        self._checked_at: datetime | None = None
        self._check_reason = "startup"
        self._next_reason = "startup"
        self._follow_up_task: asyncio.Task[None] | None = None
        self._auth_failures = 0  # token refusals in a row

    @property
    def last_reply(self) -> dict[str, Any] | None:
        """The YoLink cloud's latest reply as it came (for diagnostics)."""
        return self._reply

    @property
    def local_mac(self) -> str | None:
        """MAC address that last answered the ping."""
        return self._local_mac

    @property
    def expected_mac(self) -> str | None:
        """MAC address remembered as the hub's."""
        return self._expected_mac

    @property
    def has_battery(self) -> bool:
        """Whether the hub has a backup battery (so DC and Battery mean something).

        No for a model known to have none, or when the hub's reply carries no
        battery state. If the hub couldn't be read yet, assume it has one.
        """
        if self.config_entry.data.get(CONF_HUB_MODEL) in NO_BATTERY_MODELS:
            return False
        data = self.data
        if data is None or not data.has_state:
            return True
        return data.battery_state is not None or data.battery_present is True

    @property
    def auth_failures(self) -> int:
        """Token refusals in a row."""
        return self._auth_failures

    async def async_start_pinging(self) -> None:
        """First ping now, then on the ping interval until the entry unloads."""
        if not self.local_host:
            return
        self._local = await self._ping()
        self.config_entry.async_on_unload(
            async_track_time_interval(
                self.hass, self._ping_tick, timedelta(seconds=self.ping_interval)
            )
        )

    async def _ping_tick(self, _now: datetime) -> None:
        if self._pinging:  # the previous ping is still waiting for replies
            return
        self._pinging = True
        try:
            local = await self._ping()
        finally:
            self._pinging = False
        if local == self._local:
            return
        self._local = local
        if local is None:  # a different device answers: show that, ask nothing
            if self.data is not None:
                self.async_set_updated_data(self._build())
            return
        _LOGGER.info(
            "Hub %s %s on the LAN; checking the YoLink cloud now",
            self.local_host,
            "answering" if local else "not answering",
        )
        if self.data is not None:
            self.async_set_updated_data(self._build())  # show the ping change at once
        if self._follow_up_task and not self._follow_up_task.done():
            self._follow_up_task.cancel()
        self._follow_up_task = self.config_entry.async_create_background_task(
            self.hass, self._follow_up(local), "yolink_hub cloud follow-up"
        )

    async def _follow_up(self, local: bool) -> None:
        """Ask the cloud until it agrees with the ping, for at most a minute."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + FOLLOW_UP_WINDOW
        reason = "ping recovered" if local else "ping failed"
        if local:
            await asyncio.sleep(RECOVERY_FIRST_CHECK)  # let the hub reconnect first
        while True:
            self._next_reason = reason
            await self.async_refresh()
            online = self.data.online if self.data else None
            if online is None or online == local or loop.time() >= deadline:
                return  # agrees, cloud unreachable, or out of time
            await asyncio.sleep(FOLLOW_UP_EVERY)
            reason = ("ping recovered" if local else "ping failed") + ", follow-up"

    async def _async_update_data(self) -> HubData:
        self._check_reason, self._next_reason = self._next_reason, "scheduled"
        self._reply, self._extra = await self._fetch_state()
        self._checked_at = dt_util.utcnow()
        data = self._build()
        self._update_device(data)
        return data

    def _build(self) -> HubData:
        extra = [*self._extra, *([self._mac_mismatch] if self._mac_mismatch else [])]
        data = parse(self._reply, self._local if self.local_host else None, extra)
        data.local_mac = self._local_mac
        data.expected_mac = self._expected_mac
        data.cloud_checked_at = self._checked_at
        data.cloud_check_reason = self._check_reason
        return data

    async def _fetch_state(self) -> tuple[dict[str, Any] | None, list[str]]:
        """Return (reply or None if the cloud is unreachable, extra review reasons)."""
        try:
            reply = await self.api.get_state(self.hub_type, self.hub_id, self._hub_token)
            if str(reply.get("code")) not in KNOWN_CODES:
                # Maybe the hub's token changed: renew both tokens and retry once.
                _LOGGER.debug("Unexpected reply %s, retrying with fresh tokens", reply)
                self.api.invalidate_token()
                await self._refresh_hub_token()
                reply = await self.api.get_state(
                    self.hub_type, self.hub_id, self._hub_token
                )
        except YoLinkAuthError as err:
            # YoLink sometimes refuses a token for a moment (seen once in
            # testing, fine a minute later). Only after several checks in a
            # row is it treated as rejected credentials and flagged.
            self._auth_failures += 1
            if self._auth_failures < AUTH_FAILURES_BEFORE_REVIEW:
                _LOGGER.warning(
                    "%s (%d in a row; flagged after %d)",
                    err,
                    self._auth_failures,
                    AUTH_FAILURES_BEFORE_REVIEW,
                )
                self._log_cloud(False, err)
                return None, []
            if self._auth_failures == AUTH_FAILURES_BEFORE_REVIEW:
                _LOGGER.error("%s", err)
                # Home Assistant's "Re-authentication required" notice, where
                # the new Secret Key can be entered without setting up again.
                self.config_entry.async_start_reauth(self.hass)
            self._log_cloud(True)
            return {
                "code": "credentials_rejected",
                "desc": "YoLink rejected the UAID / Secret Key; check User Access "
                "Credentials in the YoLink app and reconfigure the integration",
            }, []
        except YoLinkCloudError as err:
            self._log_cloud(False, err)
            return None, []
        self._auth_failures = 0
        self._log_cloud(True)
        return reply, []

    async def _refresh_hub_token(self) -> None:
        for dev in await self.api.device_list():
            if dev.get("deviceId") == self.hub_id and dev.get("token"):
                if dev["token"] != self._hub_token:
                    self._hub_token = dev["token"]
                    self.hass.config_entries.async_update_entry(
                        self.config_entry,
                        data={**self.config_entry.data, CONF_HUB_TOKEN: dev["token"]},
                    )
                return

    def _log_cloud(self, ok: bool, err: Exception | None = None) -> None:
        if not ok and not self._cloud_was_down:
            _LOGGER.warning("YoLink cloud unreachable: %s", err)
        elif ok and self._cloud_was_down:
            _LOGGER.info("YoLink cloud reachable again")
        self._cloud_was_down = not ok

    async def _ping(self) -> bool | None:
        """Ping the hub. True/False, or None while a different device answers."""
        if self.local_host is None:
            return None
        alive = await self._pinger.ping(self.local_host)
        if not alive:
            return False
        mac = await self.hass.async_add_executor_job(
            read_arp_mac, self._pinger.address or self.local_host
        )
        if mac is None:  # can't see it (router or VPN in between): trust the ping
            return True
        self._local_mac = mac
        if self._expected_mac is None:
            # Remember what answered (entries set up before 0.1.8, or no MAC seen then).
            self._expected_mac = mac
            self.hass.config_entries.async_update_entry(
                self.config_entry, options={**self.config_entry.options, CONF_PING_MAC: mac}
            )
            return True
        if mac != self._expected_mac:
            if self._mac_mismatch is None:
                _LOGGER.warning(
                    "A different device (MAC %s) now answers at %s; expected %s",
                    mac, self.local_host, self._expected_mac,
                )
            self._mac_mismatch = (
                f"A different device (MAC {mac}) now answers at {self.local_host}; "
                f"the hub was {self._expected_mac}. Local ping ignored; check the "
                "hub's address, or turn the ping off and on again under Configure"
            )
            return None
        self._mac_mismatch = None
        return True

    def _update_device(self, data: HubData) -> None:
        """Keep the device page's firmware version current."""
        if not data.version:
            return
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            if device.sw_version != data.version:
                registry.async_update_device(device.id, sw_version=data.version)
