"""Tests for localcheck.py: is the device at the hub's address really the hub?"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from icmplib import SocketPermissionError
import pytest

from homeassistant.core import HomeAssistant

from custom_components.yolink_hub import localcheck as lc

HUB_ID = "d88b4c1613010158"  # Neil's Pro Hub (YS1613-UC)
HUB_MAC = "d8:8b:4c:05:01:58"  # its MAC, from the router's DHCP log

ARP = """IP address       HW type     Flags       HW address            Mask     Device
192.168.0.1      0x1         0x2         04:42:1a:00:00:01     *        end0
192.168.0.250    0x1         0x2         D8:8B:4C:05:01:58     *        end0
192.168.0.77     0x1         0x0         00:00:00:00:00:00     *        end0
"""


def test_this_hub_confirmed():
    assert lc.classify(HUB_MAC, HUB_ID) == lc.KIND_HUB


def test_other_yolink_device():
    assert lc.classify("d8:8b:4c:05:99:01", HUB_ID) == lc.KIND_YOLINK


def test_not_yolink():
    assert lc.classify("3c:52:82:11:22:33", HUB_ID) == lc.KIND_OTHER


def test_mac_not_visible():
    assert lc.classify(None, HUB_ID) == lc.KIND_NO_MAC
    assert lc.classify("00:00:00:00:00:00", HUB_ID) == lc.KIND_NO_MAC


def test_arp_lookup():
    assert lc.mac_from_arp_table(ARP, "192.168.0.250") == HUB_MAC  # normalized to lower case
    assert lc.mac_from_arp_table(ARP, "192.168.0.77") is None  # incomplete entry
    assert lc.mac_from_arp_table(ARP, "192.168.0.99") is None  # absent


def test_switch_defaults():
    # On: this hub, another YoLink device, or an answer through a router/VPN
    # (other VLAN or site: MAC not visible). Off: a visible non-YoLink MAC
    # (a different device at that address), no answer, no address.
    for kind in (lc.KIND_HUB, lc.KIND_YOLINK, lc.KIND_NO_MAC):
        assert kind in lc.DEFAULT_ON
    for kind in (lc.KIND_OTHER, lc.KIND_NO_ANSWER, lc.KIND_NO_HOST):
        assert kind not in lc.DEFAULT_ON


def test_messages():
    for kind in (lc.KIND_HUB, lc.KIND_YOLINK, lc.KIND_OTHER, lc.KIND_NO_MAC, lc.KIND_NO_ANSWER, lc.KIND_NO_HOST):
        assert lc.LocalCheck("192.168.0.250", kind, HUB_MAC).message



# ---- the ping itself


def fake_ping(denied: set[bool], alive: bool = True, error: Exception | None = None) -> Any:
    async def ping(host: str, **kwargs: Any) -> SimpleNamespace:
        if kwargs["privileged"] in denied:
            raise SocketPermissionError(kwargs["privileged"])
        if error:
            raise error
        return SimpleNamespace(address="192.168.0.250", is_alive=alive)

    return ping


async def test_ping_unprivileged_first() -> None:
    pinger = lc.Pinger()
    with patch.object(lc, "async_ping", fake_ping(set())):
        assert await pinger.ping("hub.lan") is True
    assert pinger.address == "192.168.0.250"  # (the name looked up)


async def test_ping_falls_back_to_privileged() -> None:
    pinger = lc.Pinger()
    with patch.object(lc, "async_ping", fake_ping({False})):
        assert await pinger.ping("192.168.0.250") is True
        assert await pinger.ping("192.168.0.250") is True  # remembered
    assert pinger._privileged is True


async def test_ping_not_permitted(caplog: pytest.LogCaptureFixture) -> None:
    with patch.object(lc, "async_ping", fake_ping({False, True})):
        assert await lc.Pinger().ping("192.168.0.250") is False
    assert "No permission to send ping packets" in caplog.text


async def test_ping_name_not_found() -> None:
    with patch.object(lc, "async_ping", fake_ping(set(), error=OSError("unknown host"))):
        assert await lc.Pinger().ping("nohub.lan") is False


def test_read_arp_table(tmp_path: Path) -> None:
    table = tmp_path / "arp"
    table.write_text(ARP)
    with patch.object(lc, "ARP_TABLE", str(table)):
        assert lc.read_arp_mac("192.168.0.250") == HUB_MAC
    with patch.object(lc, "ARP_TABLE", str(tmp_path / "missing")):
        assert lc.read_arp_mac("192.168.0.250") is None


async def test_check(hass: HomeAssistant, tmp_path: Path) -> None:
    table = tmp_path / "arp"
    table.write_text(ARP)
    with patch.object(lc, "ARP_TABLE", str(table)):
        assert (await lc.async_check(hass, " ", HUB_ID)).kind == lc.KIND_NO_HOST
        with patch.object(lc, "async_ping", fake_ping(set(), alive=False)):
            assert (await lc.async_check(hass, "192.168.0.250", HUB_ID)).kind == lc.KIND_NO_ANSWER
        with patch.object(lc, "async_ping", fake_ping(set())):
            found = await lc.async_check(hass, "192.168.0.250", HUB_ID)
    assert (found.kind, found.mac) == (lc.KIND_HUB, HUB_MAC)
    assert HUB_MAC in found.message
