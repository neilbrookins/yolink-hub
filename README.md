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
| Battery | Supply / Charging / Standby / Under Maintenance | `other.power.batteryState` 1 / 2 / 3 / 4 |
| Battery maintenance remaining *(diagnostic)* | Time left while the battery is Under Maintenance (the app's "Remaining: 1 hrs 1 min"); unavailable otherwise | `other.power.maintenanceRemaining` (ms) |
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

- battery state code 0 (documented by YoLink, but the app's wording hasn't been confirmed yet) or any other unrecognized code
- an unexpected API response code
- a field the API hasn't returned before
- a value of the wrong type

## Supported hubs

| Hub | Status |
|---|---|
| YoLink Pro Hub (YS1613-UC) | Tested: every entity and outage case checked against the YoLink app |
| YoLink Hub (YS1603-UC) | In use. It has no backup battery, so its DC, Battery and battery diagnostic entities are added disabled |
| Other YoLink hubs (SpeakerHub YS1604, Local Hub YS1606, CellularHub, ...) | Expected to work through the same YoLink API, not yet tested. A hub whose reply has no battery state gets the same battery entities disabled |

Have another hub? Please try it: anything it reports that hasn't been seen before turns on **Needs review**, and a ["Needs review" report](https://github.com/neilbrookins/yolink-hub/issues/new/choose) (with diagnostics) gets it added.

## Installation

1. Press this button to open the integration in your Home Assistant's Marketplace (HACS before Home Assistant 2026.11), then download **YoLink Hub**:

   [![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=neilbrookins&repository=yolink-hub&category=integration)

   The first time, it asks for your Home Assistant's address. As YoLink Hub isn't in Marketplace's own list yet, it is added as a custom repository, which Marketplace does only with Home Assistant connected to GitHub (it asks, once). If the button doesn't work for you, add it by hand: in Marketplace (or HACS), open the menu (⋮) → **Custom repositories** (or **Add by link**), add `https://github.com/neilbrookins/yolink-hub` as an **Integration**.
2. With HACS (Home Assistant before 2026.11), restart Home Assistant. With Marketplace (2026.11 and later), a new integration needs no restart: go on to step 3. (Updating it later does still need a restart, either way.)
3. **Settings → Devices & services → Add integration → YoLink Hub.**

## Setup

If Home Assistant has already noticed the hub on your network, it's under **Settings → Devices & services → Discovered**: press **Add** there, with the address already filled in. Otherwise:

1. In the YoLink app: **Settings → Account → Advanced Settings → User Access Credentials**. Tap **+** if none exist, then copy the **UAID** and **Secret Key**.
2. Enter them in Home Assistant. If the account has more than one hub, pick one.
3. Choose whether to **ping the hub on this network**. Turn it off if the hub is at another location: it's still monitored through the YoLink cloud. If it's on, enter the hub's LAN IP address (a DHCP reservation for the hub is recommended), how often to ping it (5–60 seconds, default 10), and how often to check the YoLink cloud (30–300 seconds, default 60).

   The integration checks what answers at that address: a YoLink MAC address (prefix D8:8B:4C) turns the ping on by default, and so does an answer through a router or VPN (a hub on another VLAN or site, whose MAC can't be seen); a device with a non-YoLink MAC, or no answer, leaves it off. The form says what it found, and you can always change the switch. Subnet, mask and gateway are not used, so routed multi-VLAN networks work. If a different device answers at the address later, **Needs review** turns on.

These settings can be changed later under the integration's **Configure** button.

If the UAID and Secret Key are ever deleted or recreated in the YoLink app, Home Assistant shows **Re-authentication required** for the hub; enter the new ones there. Nothing else changes: entity IDs, history and automations are kept.

## Use cases and examples

- Know right away when the hub stops working: offline, not answering on your network, or cut off from the YoLink cloud. Until it's back, your YoLink sensors can't report, so their states in Home Assistant can't be trusted.
- Know when the hub is running on its backup battery (a power outage at the hub), and when it's charging again.
- Tell a YoLink cloud or internet outage apart from the hub itself being down, so you know whether your YoLink sensors' states can be trusted.
- See when the hub's firmware changes.

The most important one: a phone alert when the hub has a problem, and another when it's back. It covers every Status other than Online (the hub offline, not answering the local ping, or the YoLink cloud unreachable) and says which, in the same words as the Status sensor. Two minutes' grace keeps a brief blip from alerting. One run follows the whole outage: it alerts, waits for Online, then sends "back online", so the short in-between states a hub passes through as it reconnects don't matter:

```yaml
alias: YoLink hub problem
mode: single  # one outage at a time; changes between problem states don't alert again
max_exceeded: silent
triggers:
  - trigger: state
    entity_id: sensor.pro_hub_status
    not_to: [online, unavailable, unknown]  # (unavailable: Home Assistant starting)
    for: "00:02:00"
actions:
  - variables:
      since: "{{ trigger.to_state.last_changed.isoformat() }}"
  - action: notify.mobile_app_my_phone
    data:
      title: YoLink hub problem
      message: >
        The Pro Hub hub: {{ state_translated('sensor.pro_hub_status') }} (for 2 minutes).
      data:
        tag: yolink_hub_status  # "back online" replaces this alert
  - wait_template: "{{ is_state('sensor.pro_hub_status', 'online') }}"
  - action: notify.mobile_app_my_phone
    data:
      title: YoLink hub back online
      message: >
        The Pro Hub hub is back online after {{ relative_time(as_datetime(since)) }}.
      data:
        tag: yolink_hub_status
```

The alert above leaves out unavailable, so it stays quiet while Home Assistant starts. That leaves one gap: if the integration itself stops working (fails to load after a restart or an update, or crashes), Status stays unavailable and that alert never fires. This one covers the gap. It alerts when Status has been unavailable for 10 minutes, checks again 10 minutes after Home Assistant starts (for an integration that never loaded), and alerts again when Status is reporting again. An ordinary restart doesn't set it off, since Status is back well within the 10 minutes:

```yaml
alias: YoLink Hub integration problem
mode: queued
triggers:
  - trigger: state
    entity_id: sensor.pro_hub_status
    to: [unavailable, unknown]
    for: "00:10:00"
    id: down
  - trigger: homeassistant
    event: start
    id: startup
  - trigger: state
    entity_id: sensor.pro_hub_status
    from: [unavailable, unknown]
    not_to: [unavailable, unknown]
    id: back
actions:
  - choose:
      - conditions:
          - condition: trigger
            id: down
        sequence:
          - action: notify.mobile_app_my_phone
            data:
              title: YoLink Hub integration problem
              message: >
                The Pro Hub hub's Status has been {{ trigger.to_state.state }} for 10 minutes:
                the YoLink Hub integration may have failed or stopped loading.
                Check Settings > Devices & services > YoLink Hub.
              data:
                tag: yolink_hub_integration
      - conditions:
          - condition: trigger
            id: startup
        sequence:
          - delay: "00:10:00"
          - condition: state
            entity_id: sensor.pro_hub_status
            state: [unavailable, unknown]
          - action: notify.mobile_app_my_phone
            data:
              title: YoLink Hub integration problem
              message: >
                The Pro Hub hub's Status is still {{ states('sensor.pro_hub_status') }}
                10 minutes after Home Assistant started: the YoLink Hub integration may have
                failed to load. Check Settings > Devices & services > YoLink Hub.
              data:
                tag: yolink_hub_integration
      - conditions:
          - condition: trigger
            id: back
          - alias: Back after an outage long enough to have been alerted
            condition: template
            value_template: >
              {{ (trigger.to_state.last_changed - trigger.from_state.last_changed).total_seconds() >= 600 }}
        sequence:
          - action: notify.mobile_app_my_phone
            data:
              title: YoLink Hub integration recovered
              message: >
                The Pro Hub hub's Status is reporting again
                ({{ state_translated('sensor.pro_hub_status') }}) after
                {{ ((trigger.to_state.last_changed - trigger.from_state.last_changed).total_seconds() / 60) | round(0) | int }}
                minutes {{ trigger.from_state.state }}.
              data:
                tag: yolink_hub_integration  # "recovered" replaces the problem alert
```

A phone alert when the hub loses AC power (the entity IDs depend on your hub's name):

```yaml
alias: YoLink hub on battery
triggers:
  - trigger: state
    entity_id: sensor.pro_hub_dc
    to: disconnected
    for: "00:01:00"
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: YoLink hub on battery
      message: "The Pro Hub hub has lost AC power and is running on its battery."
```

A phone alert when the integration sees something new (please report it, see [Needs review](#needs-review)). It alerts when Needs review turns on, and again if a *different* reason appears while it's on. A reason can contain a value that changes every check, such as a countdown, so a reason whose numbers alone changed doesn't alert again:

```yaml
alias: YoLink hub needs review
mode: queued
triggers:
  - trigger: state
    entity_id: binary_sensor.pro_hub_needs_review
    to: "on"
    id: became_on
  - trigger: state
    entity_id: binary_sensor.pro_hub_needs_review
    attribute: reasons
    id: reasons_changed
conditions:
  - condition: state
    entity_id: binary_sensor.pro_hub_needs_review
    state: "on"
  - condition: or
    conditions:
      - condition: trigger
        id: became_on
      - alias: The reasons changed, not just a number in them
        condition: template
        value_template: >
          {% set a = trigger.from_state.attributes.reasons | default([]) | join('; ') | regex_replace('[0-9]+', '#') %}
          {% set b = trigger.to_state.attributes.reasons | default([]) | join('; ') | regex_replace('[0-9]+', '#') %}
          {{ a != b }}
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: YoLink hub needs review
      message: "{{ state_attr('binary_sensor.pro_hub_needs_review', 'reasons') | join('; ') }}"
      data:
        tag: yolink_hub_review  # a newer alert replaces the older one
```

### Testing your alerts

After setting up the integration and an alert, test it once for real, so you know the alert reaches your phone before you need it. With the hub's device page open you can watch Status change as you go.

**Hub problem alert:**
1. Turn the hub off:
   - **Hub with a power switch** (such as the Pro Hub, which has one on its case): switch it off. Unplugging it isn't enough, because a hub with a backup battery keeps running on the battery (that tests the battery alert instead).
   - **Hub without a power switch:** unplug its power. (A hub on Ethernet can also be tested by unplugging its Ethernet cable.)
2. Within a few seconds Status changes (for example to **Offline**; with the local ping turned off, within a minute or so). After 2 minutes, the "YoLink hub problem" alert arrives, saying which problem.
3. Turn the hub back on (or plug it back in). Once it has started up and reconnected, which takes a minute or two, Status is back to **Online** (it may show another state for a few seconds on the way) and the "YoLink hub back online after ... minutes" alert arrives.

**Battery alert** (hubs with a backup battery):
1. Unplug the hub's AC adapter. **DC** changes to Disconnected and **Battery** to Supply within a minute (the hub keeps running).
2. After 1 minute, the "YoLink hub on battery" alert arrives.
3. Plug it back in. **DC** changes back to Connected and **Battery** shows Charging for a while, then Standby. This example has no "power restored" alert; the hub problem alert covers the hub actually going down.

**Needs review alert:** this one can't be set off on purpose, since it waits for something new from YoLink. It sends to your phone the same way as the hub problem and battery alerts, so once they arrive, it will too.

**Integration problem alert:** this one can't be set off safely on purpose either, since it waits for the integration itself to fail. It too sends to your phone the same way as the hub problem and battery alerts.

If an alert doesn't arrive, open the automation's **⋮ → Traces** to see whether it ran, and check that the `notify.` action names your phone (Settings → Devices & services → Mobile App lists them).

## How the data is updated

The integration polls; YoLink doesn't push hub status. Every cloud check is one request to the YoLink cloud (`Hub.getState`), reusing the access token until it is about to expire. The local ping runs on its own, faster timer (below), and a change in it triggers cloud checks right away, so outages show within seconds while the cloud is asked only once a minute by default.

## Known limitations

- **No firmware "update available":** the YoLink API reports only the installed version, not whether a newer one is waiting.
- **No battery percentage:** the API reports the battery's state (Supply, Charging, Standby, Under Maintenance), not its charge.
- **Needs the YoLink cloud:** hub status comes from the YoLink cloud, so during a YoLink or internet outage only the local ping still reports (Status says which).
- **One hub per entry:** each hub is added separately (the same credentials work for all of them).
- The YoLink cloud sometimes refuses a token for a moment; that is retried quietly, and only flagged after three checks in a row.

## Notes

- **Several hubs:** add the integration once for each hub. The same UAID and Secret Key work for every hub on the account; hubs already set up aren't offered again. Each hub gets its own device, local address and settings.

- Polls the YoLink cloud API, reusing the access token until it is about to expire, so one check costs one API request.
- The ping runs on its own, faster timer. When the hub stops answering, the cloud is checked at once; when it starts answering again, 5 seconds later, giving the hub time to reconnect to YoLink. Either way, the cloud is asked again every 5 seconds until it agrees with the ping, for at most a minute.
- Uses its own User Access Credentials, separate from the official integration's login.

## Troubleshooting

- **Setup says the UAID or Secret Key was rejected:** copy them again from the YoLink app (Settings → Account → Advanced Settings → User Access Credentials). They are different from your YoLink login and from the official YoLink integration's sign-in.
- **Local network is unavailable, or Needs review says a different device answers at the hub's address:** the hub's IP address changed and something else now has the old one. Give the hub a DHCP reservation in your router, then enter its address under **Configure**. (When Home Assistant can see the hub's DHCP requests, it follows the hub to its new address by itself.)
- **Local network is always Disconnected:** check the address under Configure; it's shown on the hub's Ethernet or Wi-Fi sensor. If Home Assistant isn't allowed to send pings (rare; see the log for "No permission to send ping packets"), turn the ping off.
- **Status says "YoLink cloud unreachable":** Home Assistant can't reach the YoLink cloud: an internet outage or a YoLink outage. The Local network sensor shows whether the hub itself is still up.
- **Something still looks wrong:** turn on debug logging (**Settings → Devices & services → YoLink Hub → ⋮ → Enable debug logging**), wait for it to happen again, then disable it to download the log. [Open an issue](https://github.com/neilbrookins/yolink-hub/issues/new/choose); the form shows how to add the diagnostics file.

## Removal

1. **Settings → Devices & services → YoLink Hub**, then the **⋮** menu beside each hub → **Delete**.
2. To remove the integration's files too: in Marketplace (or HACS), open **YoLink Hub**, then **⋮ → Remove**, and restart Home Assistant.
3. Optionally, delete the User Access Credentials in the YoLink app if nothing else uses them.

## Tests

The tests run against real Home Assistant (current release and beta) on every push and daily: [.github/workflows/tests.yml](.github/workflows/tests.yml). To run them yourself:

```
pip install pytest-homeassistant icmplib pytest-cov
pytest --cov=custom_components/yolink_hub     # setup, outages, ping, discovery, diagnostics, ...
mypy                                          # strict type check (pip install homeassistant mypy)
```
