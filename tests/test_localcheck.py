"""Tests for localcheck.py: is the device at the hub's address really the hub?"""

import importlib.util
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "yolink_hub"

# Load localcheck.py on its own, with icmplib stubbed and const.py real.
sys.modules.setdefault("icmplib", types.SimpleNamespace(SocketPermissionError=Exception, async_ping=None))
pkg = types.ModuleType("yh"); pkg.__path__ = [str(PKG)]; sys.modules["yh"] = pkg
for name in ("const", "localcheck"):
    spec = importlib.util.spec_from_file_location(f"yh.{name}", PKG / f"{name}.py")
    mod = importlib.util.module_from_spec(spec); sys.modules[f"yh.{name}"] = mod; spec.loader.exec_module(mod)
lc = sys.modules["yh.localcheck"]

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


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t(); print("PASS", t.__name__)
    print(f"{len(tests)} tests passed")
