"""Is the device answering at the hub's LAN address really the hub?

The ping alone can't tell: two homes often use the same address range, so
the address may belong to something else on this network (a printer, say).
After pinging, Home Assistant's own ARP table gives the MAC address of
whatever answered, and that MAC is compared with YoLink's:

- YoLink devices use the MAC prefix D8:8B:4C (also the start of every YoLink
  device ID). On a Pro Hub (YS1613-UC) the MAC also ends with the last two
  bytes of the hub's device ID (d8:8b:4c:05:01:58 for d88b4c1613010158).
  That ending is a bonus confirmation, never a requirement, since it is only
  known from one hub so far.

The network numbers (subnet, mask, gateway) are deliberately not used:
large networks route between VLANs, so a hub on another subnet can be
perfectly reachable. Across a router its MAC can't be seen; such an answer
still turns the ping on by default.

The result only chooses the default and explains it; the person setting it
up can always turn the ping on or off themselves.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING

from icmplib import SocketPermissionError, async_ping

from .const import PING_COUNT, PING_INTERVAL_WITHIN, PING_TIMEOUT

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

YOLINK_MAC_PREFIX = "d8:8b:4c"
ARP_TABLE = "/proc/net/arp"

KIND_HUB = "hub"  # YoLink prefix and this hub's own ID digits
KIND_YOLINK = "yolink"  # YoLink prefix, different ending
KIND_OTHER = "other"  # answered, but not a YoLink MAC
KIND_NO_MAC = "no_mac"  # answered through a router or VPN: MAC not visible
KIND_NO_ANSWER = "no_answer"  # nothing answered
KIND_NO_HOST = "no_host"  # no address to check
# An answer through a router or VPN (VLANs, a VPN to another site) means the
# address was reached on the user's own routed network, so it is almost
# certainly the hub. The case to guard against, a different device using the
# same address on this network, has a visible MAC and comes out as "other".
DEFAULT_ON = frozenset({KIND_HUB, KIND_YOLINK, KIND_NO_MAC})


@dataclass
class LocalCheck:
    """What answered at an address."""

    host: str
    kind: str
    mac: str | None = None

    @property
    def message(self) -> str:
        """One sentence for the setup form."""
        where = self.host or "the address"
        return {
            KIND_HUB: f"Confirmed: your hub answered at {where} (MAC {self.mac}).",
            KIND_YOLINK: (
                f"A YoLink device answered at {where} (MAC {self.mac}); it may be a "
                "different YoLink hub."
            ),
            KIND_OTHER: (
                f"A device answered at {where}, but its MAC ({self.mac}) isn't a YoLink "
                "one, so it's probably not your hub. Turn the ping on only if you're sure."
            ),
            KIND_NO_MAC: (
                f"The hub's address {where} answered through a router or VPN (another "
                "VLAN or site), so its MAC can't be seen to confirm it's the hub. "
                "Leave the ping on unless you know something else uses this address."
            ),
            KIND_NO_ANSWER: (
                f"Nothing answered at {where}. If the hub is at another location, "
                "leave the ping off; the YoLink cloud still reports its status."
            ),
            KIND_NO_HOST: "No address to check; the ping stays off.",
        }[self.kind]


def normalize_mac(mac: str | None) -> str | None:
    """Lower-case colon form, or None for missing / all-zero."""
    if not mac:
        return None
    mac = mac.strip().lower().replace("-", ":")
    if mac == "00:00:00:00:00:00" or len(mac.split(":")) != 6:
        return None
    return mac


def classify(mac: str | None, hub_id: str) -> str:
    """Kind of device, from the MAC that answered (None = MAC not visible)."""
    mac = normalize_mac(mac)
    if mac is None:
        return KIND_NO_MAC
    if not mac.startswith(YOLINK_MAC_PREFIX):
        return KIND_OTHER
    ending = mac.replace(":", "")[-4:]
    return KIND_HUB if hub_id.lower().endswith(ending) else KIND_YOLINK


def mac_from_arp_table(text: str, host: str) -> str | None:
    """MAC for host from the text of /proc/net/arp (None if absent or incomplete)."""
    for line in text.splitlines()[1:]:
        parts = line.split()
        # IP address, HW type, Flags, HW address, Mask, Device
        if len(parts) >= 4 and parts[0] == host and parts[2] != "0x0":
            return normalize_mac(parts[3])
    return None


def read_arp_mac(host: str) -> str | None:
    """Blocking: look host up in the ARP table (run in an executor)."""
    try:
        with open(ARP_TABLE, encoding="ascii", errors="replace") as file:
            return mac_from_arp_table(file.read(), host)
    except OSError as err:
        _LOGGER.debug("Can't read %s: %s", ARP_TABLE, err)
        return None


class Pinger:
    """Pings a host, remembering whether privileged sockets are needed."""

    def __init__(self) -> None:
        self._privileged: bool | None = None
        self.address: str | None = None  # IP the last ping went to (host may be a name)

    async def ping(self, host: str) -> bool:
        """True if any reply comes back."""
        tries = [self._privileged] if self._privileged is not None else [False, True]
        for privileged in tries:
            try:
                result = await async_ping(
                    host,
                    count=PING_COUNT,
                    interval=PING_INTERVAL_WITHIN,
                    timeout=PING_TIMEOUT,
                    privileged=privileged,
                )
            except SocketPermissionError:
                continue
            except Exception as err:  # noqa: BLE001  name lookup or socket errors
                _LOGGER.debug("Ping to %s failed: %s", host, err)
                return False
            self._privileged = privileged
            self.address = result.address
            return bool(result.is_alive)
        _LOGGER.error("No permission to send ping packets")
        return False


async def async_check(
    hass: HomeAssistant, host: str, hub_id: str, pinger: Pinger | None = None
) -> LocalCheck:
    """Ping host and identify what answered."""
    host = (host or "").strip()
    if not host:
        return LocalCheck(host, KIND_NO_HOST)
    pinger = pinger or Pinger()
    if not await pinger.ping(host):
        return LocalCheck(host, KIND_NO_ANSWER)
    # The reply has put the answering device in the ARP table.
    mac = await hass.async_add_executor_job(read_arp_mac, pinger.address or host)
    return LocalCheck(host, classify(mac, hub_id), mac)
