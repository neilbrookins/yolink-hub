"""Setting a hub up, Configure, re-authentication and DHCP discovery."""

from __future__ import annotations

from collections.abc import Generator
import copy
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.config_entries import SOURCE_DHCP, SOURCE_IGNORE, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from pytest_homeassistant.common import MockConfigEntry

from custom_components.yolink_hub.const import (
    CONF_HUB_ID,
    CONF_HUB_TOKEN,
    CONF_LOCAL_HOST,
    CONF_PING_ENABLED,
    CONF_PING_INTERVAL,
    CONF_PING_MAC,
    CONF_SCAN_INTERVAL,
    CONF_SECRET_KEY,
    CONF_UAID,
    DOMAIN,
)

from .conftest import (
    HUB,
    HUB_ID,
    HUB_IP,
    HUB_MAC,
    SECRET,
    SENSOR,
    UAID,
    FakeNetwork,
    FakeYoLink,
    Resp,
    make_entry,
    setup,
)

CREDS = {CONF_UAID: f" {UAID} ", CONF_SECRET_KEY: f"{SECRET} "}  # (typed with spaces)
SECOND = {
    "deviceId": "d88b4c1613019999",
    "name": "Rink Hub",
    "token": "hub_token_2",
    "type": "Hub",
    "modelName": "YS1613-UC",
}


def local_input(**changes: Any) -> dict[str, Any]:
    return {
        CONF_PING_ENABLED: True,
        CONF_LOCAL_HOST: HUB_IP,
        CONF_PING_INTERVAL: 10,
        CONF_SCAN_INTERVAL: 60,
        **changes,
    }


@pytest.fixture
def no_setup() -> Generator[None]:
    """The flow alone: the entry it makes isn't set up."""
    with patch("custom_components.yolink_hub.async_setup_entry", return_value=True):
        yield


async def start(hass: HomeAssistant) -> dict[str, Any]:
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})


# ---- setting up


async def test_setup_one_hub(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, no_setup: None
) -> None:
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    # one hub on the account: straight to the local check, which found it
    assert result["step_id"] == "local"
    assert "Confirmed" in result["description_placeholders"]["check"]
    assert result["description_placeholders"]["hub"] == "Pro Hub"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], local_input())
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Pro Hub"
    assert result["data"][CONF_UAID] == UAID and result["data"][CONF_SECRET_KEY] == SECRET
    assert result["data"][CONF_HUB_TOKEN] == "hub_token_1"
    assert result["options"] == {**local_input(), CONF_PING_MAC: HUB_MAC}
    assert result["result"].unique_id == HUB_ID


async def test_setup_errors(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, no_setup: None
) -> None:
    result = await start(hass)
    cloud.down = True
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["errors"] == {"base": "cannot_connect"}
    cloud.down = False
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_UAID: UAID, CONF_SECRET_KEY: "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    cloud.accounts = {(UAID, SECRET): [SENSOR]}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["errors"] == {"base": "no_hubs"}


async def test_pick_among_hubs(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, no_setup: None
) -> None:
    cloud.accounts = {(UAID, SECRET): [HUB, SECOND, SENSOR]}
    cloud.states[SECOND["deviceId"]] = {"code": "000201", "desc": "offline"}
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["step_id"] == "hub"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HUB_ID: SECOND["deviceId"]}
    )
    # the hub's address unknown (offline): nothing to check, the ping off
    assert result["step_id"] == "local"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], local_input(**{CONF_PING_ENABLED: False, CONF_LOCAL_HOST: ""})
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == SECOND["deviceId"]
    assert result["options"][CONF_PING_ENABLED] is False
    assert result["options"][CONF_PING_MAC] is None


async def test_hubs_already_set_up(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, no_setup: None
) -> None:
    make_entry().add_to_hass(hass)
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "all_hubs_configured"

    # with a second hub, only that one is offered (straight to it)
    cloud.accounts = {(UAID, SECRET): [HUB, SECOND]}
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["step_id"] == "local"
    assert result["description_placeholders"]["hub"] == "Rink Hub"


async def test_local_check_never_blocks(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, no_setup: None
) -> None:
    network.arp[HUB_IP] = "3c:52:82:11:22:33"  # a printer has the address
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert "isn't a YoLink one" in result["description_placeholders"]["check"]
    # turned on anyway: asked to confirm once, then done
    result = await hass.config_entries.flow.async_configure(result["flow_id"], local_input())
    assert result["errors"] == {"base": "confirm_ping"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], local_input())
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_PING_MAC] == "3c:52:82:11:22:33"


async def test_local_needs_an_address(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, no_setup: None
) -> None:
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], local_input(**{CONF_LOCAL_HOST: "  "})
    )
    assert result["errors"] == {CONF_LOCAL_HOST: "host_required"}
    # nothing answers at another address: confirm, then on
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], local_input(**{CONF_LOCAL_HOST: "10.8.0.50"})
    )
    assert result["errors"] == {"base": "confirm_ping"}
    assert "Nothing answered" in result["description_placeholders"]["check"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], local_input(**{CONF_LOCAL_HOST: "10.8.0.50"})
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_cloud_fails_during_local_step(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, no_setup: None
) -> None:
    result = await start(hass)
    cloud.queue[HUB_ID] = [Resp(500, {})]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["step_id"] == "local"
    assert "No address" in result["description_placeholders"]["check"]


# ---- Configure


async def test_options(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    await setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    assert "Confirmed" in result["description_placeholders"]["check"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], local_input(**{CONF_SCAN_INTERVAL: 120})
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_SCAN_INTERVAL] == 120
    assert entry.runtime_data.update_interval.total_seconds() == 120  # reloaded

    # an error shows the form again
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], local_input(**{CONF_LOCAL_HOST: ""})
    )
    assert result["errors"] == {CONF_LOCAL_HOST: "host_required"}


async def test_options_entry_from_before_the_switch(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork
) -> None:
    entry = make_entry({CONF_LOCAL_HOST: HUB_IP, CONF_SCAN_INTERVAL: 60})
    await setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    schema = result["data_schema"].schema
    default = next(k for k in schema if k == CONF_PING_ENABLED).default()
    assert default is True  # an address meant "ping it"


# ---- re-authentication


async def test_reauth(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork
) -> None:
    first = await setup(hass, make_entry())
    second = await setup(hass, make_entry(hub=SECOND))
    cloud.states[SECOND["deviceId"]] = cloud.states[HUB_ID]
    unrelated = await setup(
        hass, make_entry(hub={**SECOND, "deviceId": "d88b4c16130100aa"}, uaid="other")
    )

    # The Secret Key is recreated in the YoLink app: the old one is refused.
    new_key = "sk_new"
    cloud.accounts = {
        (UAID, new_key): [copy.deepcopy(HUB), SECOND, {**SECOND, "deviceId": "d88b4c16130100aa"}]
    }
    cloud.accounts[(UAID, new_key)][0]["token"] = "hub_token_new"
    cloud.revoked = True
    for _ in range(3):
        await first.runtime_data.async_refresh()
        await second.runtime_data.async_refresh()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert {f["context"]["entry_id"] for f in flows} == {first.entry_id, second.entry_id}
    assert all(f["context"]["source"] == "reauth" for f in flows)
    flow = next(f for f in flows if f["context"]["entry_id"] == first.entry_id)
    cloud.revoked = False

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_UAID: UAID, CONF_SECRET_KEY: "still wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    assert result["description_placeholders"] == {"hub": "Pro Hub"}

    # credentials of an account without this hub
    cloud.accounts[("someone", "else")] = [SECOND]
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_UAID: "someone", CONF_SECRET_KEY: "else"}
    )
    assert result["errors"] == {"base": "wrong_account"}
    del cloud.accounts[("someone", "else")]

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_UAID: UAID, CONF_SECRET_KEY: f" {new_key} "}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert first.data[CONF_SECRET_KEY] == new_key
    assert first.data[CONF_HUB_TOKEN] == "hub_token_new"
    # the other hub on the old credentials too, and its notice gone
    assert second.data[CONF_SECRET_KEY] == new_key
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    # a hub on another account untouched
    assert unrelated.data[CONF_SECRET_KEY] == SECRET
    assert first.runtime_data.data.status == "online"


# ---- DHCP discovery


def dhcp(ip: str = HUB_IP, mac: str = "d88b4c050158") -> DhcpServiceInfo:
    return DhcpServiceInfo(ip=ip, hostname="yolink-hub", macaddress=mac)


async def discover(hass: HomeAssistant, info: DhcpServiceInfo) -> dict[str, Any]:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=info
    )


async def test_dhcp_hub_moved(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, entry: MockConfigEntry
) -> None:
    await setup(hass, entry)
    network.alive["192.168.0.251"] = True
    network.arp["192.168.0.251"] = HUB_MAC
    result = await discover(hass, dhcp(ip="192.168.0.251"))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    await hass.async_block_till_done()
    assert entry.options[CONF_LOCAL_HOST] == "192.168.0.251"
    assert entry.runtime_data.local_host == "192.168.0.251"  # reloaded

    # the same address again: nothing changes
    result = await discover(hass, dhcp(ip="192.168.0.251"))
    assert result["reason"] == "already_configured"


async def test_dhcp_keeps_a_typed_name(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork
) -> None:
    network.alive["hub.lan"] = True
    entry = make_entry(
        {CONF_PING_ENABLED: True, CONF_LOCAL_HOST: "hub.lan", CONF_PING_MAC: HUB_MAC}
    )
    entry.add_to_hass(hass)
    result = await discover(hass, dhcp(ip="192.168.0.251"))
    assert result["reason"] == "already_configured"
    assert entry.options[CONF_LOCAL_HOST] == "hub.lan"


@pytest.mark.parametrize(
    "options",
    [
        {CONF_PING_ENABLED: False, CONF_LOCAL_HOST: HUB_IP},  # its address
        {CONF_PING_ENABLED: False, CONF_LOCAL_HOST: ""},  # its ID's ending
    ],
)
async def test_dhcp_recognizes_hub_without_mac(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, options: dict[str, Any]
) -> None:
    make_entry(options).add_to_hass(hass)
    result = await discover(hass, dhcp())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_dhcp_new_hub(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, no_setup: None
) -> None:
    result = await discover(hass, dhcp())
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    flow = hass.config_entries.flow.async_get(result["flow_id"])
    assert flow["context"]["title_placeholders"] == {"host": HUB_IP}

    # discovered again while it's waiting: one card, not two
    again = await discover(hass, dhcp())
    assert again["reason"] == "already_in_progress"

    # the cloud doesn't say the hub's address: the discovered one is used
    cloud.queue[HUB_ID] = [{"code": "000201", "desc": "offline"}]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["step_id"] == "local"
    assert "Confirmed" in result["description_placeholders"]["check"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], local_input())
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == HUB_ID


async def test_dhcp_second_hub_offers_known_credentials(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork, no_setup: None
) -> None:
    make_entry({CONF_PING_ENABLED: False, CONF_LOCAL_HOST: ""}, hub=SECOND).add_to_hass(hass)
    result = await discover(hass, dhcp())
    schema = result["data_schema"].schema
    suggested = {str(k): k.description["suggested_value"] for k in schema}
    assert suggested == {CONF_UAID: UAID, CONF_SECRET_KEY: SECRET}


async def test_dhcp_ignored(
    hass: HomeAssistant, cloud: FakeYoLink, network: FakeNetwork
) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=HUB_MAC, source=SOURCE_IGNORE).add_to_hass(hass)
    result = await discover(hass, dhcp())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
