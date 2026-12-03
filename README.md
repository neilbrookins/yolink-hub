# YoLink Hub

A Home Assistant custom integration that monitors the **YoLink hub itself**: whether it is online, whether it is on AC power or its backup battery, its firmware, and its network connection.

The official YoLink integration shows the sensors connected through a hub but not the hub. This integration fills that gap and runs alongside the official one. A request to add hub support to the official integration is open at [home-assistant discussion #3141](https://github.com/orgs/home-assistant/discussions/3141).

## What it shows

Everything appears on one **hub device** page. State names match the YoLink app's wording.

| Entity | States | Source |
|---|---|---|
| Status | Online / Offline / YoLink cloud unreachable, hub reachable on LAN / … | Cloud + local ping combined |
| Online | Connected / Disconnected | YoLink cloud (`Hub.getState`) |
| Local network *(diagnostic)* | Connected / Disconnected | Ping of the hub's LAN address |
| YoLink cloud *(diagnostic)* | Connected / Disconnected | Whether Home Assistant can reach the YoLink API |
| DC | Connected / Disconnected | `other.power.dc` |
| Battery | Supply / Charging / Standby | `other.power.batteryState` 1 / 2 / 3 |
| Battery state since *(diagnostic)* | When the current battery state began, shown as "12 minutes ago" (the API has no charge percentage) | Tracked by the integration |
| Last cloud check *(diagnostic)* | When the YoLink cloud was last asked, with the reason as an attribute | |
| Firmware *(diagnostic)* | e.g. 1316 | `version` |
| Ethernet, Wi-Fi *(diagnostic)* | Connected / Not Connected, with IP, gateway and mask as attributes | `eth`, `wifi` |
| Needs review *(diagnostic)* | Problem / OK, with a `reasons` list | Anything the integration doesn't recognize yet |

### Telling outages apart

Pinging the hub on your LAN as well as asking the YoLink cloud separates the cases the YoLink app can't:

| YoLink cloud | Hub online (cloud) | Local ping | Status |
|---|---|---|---|
| reachable | yes | replies | Online |
| reachable | no | no reply | Offline |
| reachable | no | replies | Offline in cloud, reachable on LAN (the hub has lost its internet path) |
| unreachable | – | replies | YoLink cloud unreachable, hub reachable on LAN (internet or YoLink outage) |
| unreachable | – | no reply | YoLink cloud and hub both unreachable |

When the hub's state can't be read, DC, Battery, Firmware and network sensors go **unavailable** instead of showing old values.

### Needs review

Anything new or unexpected turns on **Needs review** and lists the reason, so it can be compared with the YoLink app and added here:

- battery state codes 0 and 4 (documented by YoLink, but the app's wording hasn't been confirmed yet) or any other unrecognized code
- an unexpected API response code
- a field the API hasn't returned before
- a value of the wrong type

## Installation

1. Press this button to open the integration in your Home Assistant's Marketplace (HACS before Home Assistant 2026.11), then download **YoLink Hub**:

   [![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=neilbrookins&repository=yolink-hub&category=integration)

   The first time, it asks for your Home Assistant's address. As YoLink Hub isn't in Marketplace's own list yet, it is added as a custom repository, which Marketplace does only with Home Assistant connected to GitHub (it asks, once). If the button doesn't work for you, add it by hand: in Marketplace (or HACS), open the menu (⋮) → **Custom repositories** (or **Add by link**), add `https://github.com/neilbrookins/yolink-hub` as an **Integration**.
2. With HACS (Home Assistant before 2026.11), restart Home Assistant. With Marketplace (2026.11 and later), a new integration needs no restart: go on to step 3. (Updating it later does still need a restart, either way.)
3. **Settings → Devices & services → Add integration → YoLink Hub.**

## Setup

1. In the YoLink app: **Settings → Account → Advanced Settings → User Access Credentials**. Tap **+** if none exist, then copy the **UAID** and **Secret Key**.
2. Enter them in Home Assistant. If the account has more than one hub, pick one.
3. Choose whether to **ping the hub on this network**. Turn it off if the hub is at another location: it's still monitored through the YoLink cloud. If it's on, enter the hub's LAN IP address (a DHCP reservation for the hub is recommended), how often to ping it (5–60 seconds, default 10), and how often to check the YoLink cloud (30–300 seconds, default 60).

   The integration checks what answers at that address: a YoLink MAC address (prefix D8:8B:4C) turns the ping on by default, and so does an answer through a router or VPN (a hub on another VLAN or site, whose MAC can't be seen); a device with a non-YoLink MAC, or no answer, leaves it off. The form says what it found, and you can always change the switch. Subnet, mask and gateway are not used, so routed multi-VLAN networks work. If a different device answers at the address later, **Needs review** turns on.

These settings can be changed later under the integration's **Configure** button.

## Notes

- **Several hubs:** add the integration once for each hub. The same UAID and Secret Key work for every hub on the account; hubs already set up aren't offered again. Each hub gets its own device, local address and settings.

- Polls the YoLink cloud API, reusing the access token until it is about to expire, so one check costs one API request.
- The ping runs on its own, faster timer. When the hub stops answering, the cloud is checked at once; when it starts answering again, 5 seconds later, giving the hub time to reconnect to YoLink. Either way, the cloud is asked again every 5 seconds until it agrees with the ping, for at most a minute.
- Uses its own User Access Credentials, separate from the official integration's login.
- "Update available" for hub firmware isn't possible yet: the API reports only the installed version.

## Tests

```
python3 tests/test_status.py     # parsing, against real Pro Hub (YS1613-UC) API captures
python3 tests/simulate_ha.py     # coordinator and entities with Home Assistant stubbed out
```
