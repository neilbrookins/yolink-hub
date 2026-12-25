# Changelog

Each version's notes. A release on GitHub is made from its section here
by running the Release workflow (Actions tab): see .github/workflows/release.yml.

## 0.2.2

### Changed
- **Hubs without a backup battery**, such as the YoLink Hub (YS1603-UC):
  DC, Battery, Battery state since and Battery maintenance remaining are
  added disabled, so the device page shows only what the hub has. This is
  decided when the hub is set up, by its model or by the hub's reply having
  no battery state. A hub set up before this version keeps these entities
  as they are; disable them on its device page if they don't apply.
- Tests: the packages they use are held to the versions Home Assistant
  itself pins. The daily run had failed since Dec 21, with no change to
  YoLink Hub, after a Bluetooth library (habluetooth 10) came out that Home
  Assistant 2026.12 isn't built for.

### Documentation
- README: the hub problem alert now follows each outage in one run (alert,
  wait for Online, then "back online"). Tested at home: the earlier version
  missed the "back online" alert, because the hub shows "Offline in cloud,
  reachable on LAN" for a few seconds as it reconnects.
- README: a second example automation that closes the gap in the hub
  problem alert, which ignores unavailable so it stays quiet while Home
  Assistant starts: a phone alert when Status has been unavailable for 10
  minutes (the integration failed to load or stopped working), also checked
  10 minutes after Home Assistant starts, and another when Status is
  reporting again.
- README: "Testing your alerts", step by step for each example alert: how
  to take the hub offline (its power switch, since a hub with a backup
  battery keeps running unplugged, or unplugging it), what to expect and when,
  and where to look if an alert doesn't arrive.
- README: a first example automation for the integration's main purpose,
  a phone alert when the hub has a problem (any Status other than Online,
  after two minutes, saying which) and another when it's back online.
- README: the example "needs review" phone alert now also alerts when a
  different reason appears while Needs review is already on, but not when
  only a number in a reason changes (such as the battery maintenance
  countdown, which changes every check).

## 0.2.1

### Added
- **Battery: Under Maintenance.** Battery state code 4, first seen on a Pro
  Hub on 2026-12-12, now shows the YoLink app's wording (Details screen:
  "Under Maintenance") instead of turning on Needs review.
- **Battery maintenance remaining** (diagnostic): the time left, as the
  app's "Remaining: 1 hrs 1 min" under Battery. Unavailable when the battery
  isn't under maintenance.

## 0.2.0

Toward Home Assistant's integration quality scale (Bronze to Platinum).

### Added
- **Download diagnostics.** The hub's device page (and the integration's
  ⋮ menu) has **Download diagnostics**: one file with the hub's latest raw
  reply from the YoLink cloud, the settings, the ping results and what each
  entity shows. The UAID, Secret Key, tokens, Wi-Fi network name and a
  cellular hub's SIM/modem numbers are removed. GitHub's new issue forms
  ask for it, with step-by-step directions.
- **Re-authentication.** If YoLink refuses the UAID / Secret Key three
  checks in a row (for example after the credentials were recreated in the
  YoLink app), Home Assistant shows "Re-authentication required". Entering
  the new ones keeps the hub's entities and history; other hubs set up with
  the old credentials get the new ones too. Needs review still turns on.
- **Discovery.** Home Assistant notices YoLink hubs on the network (MAC
  prefix D8:8B:4C) and offers to set them up, with the address filled in
  (and the UAID and Secret Key, when another hub is already set up). A hub
  already set up is recognized, and if its address changes, the ping
  follows it to the new one (only when the address was an IP, not a name).
- **Icons for every state**: plug or plug-off for DC, battery charging or
  discharging, Ethernet / Wi-Fi off, and so on.
- **Help text under every setup field.**
- **GitHub issue forms** for bugs, "Needs review" reports and ideas.

### Changed
- Tests now run against real Home Assistant (release and beta), every push
  and daily, covering setup, Configure, re-authentication, discovery,
  outages, the ping and diagnostics; strict type checking (mypy) too.
- Rejected credentials are logged as an error once, not every check.
- The YoLink client of an account is dropped when its last hub is removed.

## 0.1.10

### Changed
- **Local network, YoLink cloud and Battery state since moved to the
  Diagnostic section.** The main section now holds what answers "is my hub
  OK?": Status, Online, DC and Battery. Status already sums up Local network
  and YoLink cloud, and Battery state since is a detail of Battery, like Last
  cloud check. Entity IDs, history and automations are unaffected; only
  auto-generated dashboards and default voice-assistant exposure treat
  diagnostic entities differently.

## 0.1.9

### Changed
- **A hub on another VLAN or reached over a VPN gets the ping by default.**
  Across a router Home Assistant can't see the hub's MAC, so 0.1.8 left the
  switch off there. But an answer through a router means the address was
  reached on the user's own routed network (an office with a VLAN per floor,
  or a VPN to another site), so it is almost certainly the hub; the switch
  now starts on, with a note that the hub couldn't be confirmed by MAC. The
  case the check guards against, a different device using the same address
  on this network, still shows its MAC and still starts off. Subnet, mask
  and gateway are not used, so large routed networks work.

## 0.1.8

### Added
- **"Ping the hub on this network" switch**, in setup and under Configure.
  Leave it off when the hub is at another location (Home Assistant at home,
  hub at a business, say): the hub is still monitored through the YoLink
  cloud, and the Local network sensor is removed rather than left
  unavailable.
- **Address check.** Many homes use the same addresses (192.168.1.x), so the
  hub's address could belong to something else on this network. Home
  Assistant pings the address and reads the MAC of whatever answered.
  YoLink's prefix (D8:8B:4C) turns the switch on by default; on a Pro Hub
  the MAC also ends with the hub's own ID digits, which is reported as
  "Confirmed: your hub". Anything else leaves it off, with a note saying
  what answered. It never blocks: turning the ping on anyway takes one more
  Submit (for other hub models, or a hub reached over a VPN).
- **A different device at the hub's address is caught.** The MAC that
  answered when the ping was turned on is remembered; if another device
  later answers there (the router gave the address away, say), Needs
  review says so and the ping result is ignored until it's sorted out.
  Existing setups learn the hub's MAC on their first ping.
- Local network shows the answering MAC and the expected one as attributes.

## 0.1.7

### Fixed
- **A momentary token refusal no longer sets off Needs review.** On Nov 17
  YoLink answered one token request (HTTP 200) without a token, and the
  integration reported the UAID / Secret Key as rejected; a minute later all
  was normal. Now an empty token reply is retried once after 2 seconds, and
  a refusal counts as rejected credentials only after 3 cloud checks in a
  row. Until then it shows as the cloud being unreachable. The log now says
  what YoLink sent instead of a token (never the credentials).

## 0.1.6

### Changed
- **Several hubs work better together.** Add the integration once per hub;
  the same UAID and Secret Key work for every hub on the account. The hub
  list now leaves out hubs already set up (and says so when all are), hubs
  on the same account share one access token, and a token replaced by a
  newer one is renewed and the request retried instead of showing the cloud
  as unreachable.
- **Hubs without a battery or "online" field** (SpeakerHub, per YoLink's
  docs): a successful reply counts as online, and the SpeakerHub's
  documented speaker options no longer trigger Needs review. Not yet tested
  on real hardware other than the Pro Hub.

## 0.1.5

### Added
- **Battery state since**: when the battery's current state (Supply,
  Charging, Standby, ...) began, which Home Assistant shows as "12 minutes
  ago". The API gives no charge percentage, so this honest duration stands
  in for one: on Supply, it is how long the hub has been on battery. It
  restarts only when the battery state changes, not when the hub drops
  offline and returns in the same state, nor across Home Assistant
  restarts. Its attribute exact_start is false when the change wasn't seen
  as it happened (first setup, or a change while Home Assistant was stopped
  or the hub couldn't be read); the time is then when it was first seen.

## 0.1.4

### Changed
- **After the ping result changes, the cloud is asked until it agrees.**
  When the ping fails the cloud is checked at once; when it recovers, 5
  seconds later (the hub needs a moment to reconnect to YoLink). If the
  cloud still disagrees with the ping, it is asked again every 5 seconds,
  for at most a minute, before falling back to the scheduled checks. In
  testing, the cloud reported the hub back online about a minute late,
  because the only check after the ping recovered came before the hub had
  reconnected.
- **Faster ping:** 1-second reply timeout (was 2) and 0.2 seconds between
  its three packets, so an unplugged hub is noticed within about 1.5
  seconds of a ping. The hub still counts as reachable if any of the
  three is answered.

## 0.1.3

### Changed
- **The local ping and the YoLink cloud check have separate intervals.**
  The ping is cheap, so it runs often (default every 10 seconds, 5–60); the
  cloud check stays considerate of YoLink's servers (default every 60
  seconds, 30–300). Your existing interval is kept as the cloud interval.
- **When the ping result changes, the cloud is checked right away**, so
  Status settles within seconds of the hub dropping off (or coming back on)
  the LAN, without polling the cloud more often.

### Added
- **Last cloud check** (diagnostic): when the YoLink cloud was last asked,
  with the reason (scheduled, ping failed, ping recovered, startup) as an
  attribute. Comparing it with Online shows how quickly the cloud notices
  the hub going offline.

## 0.1.2

### Fixed
- Keeping the device page's firmware version current no longer uses a
  device-registry call Home Assistant has deprecated (it would stop working
  in Home Assistant 2027.8).

## 0.1.1

### Added
- **Icon** for the Marketplace and the integrations page: "YoLink HUB" on a
  dark tile, so it isn't confused with the official YoLink integration.
- Automatic checks on every push: the tests, HACS validation and hassfest.

## 0.1.0

### Added
- **The YoLink hub as a device** in Home Assistant, with Status, Online,
  Local network, YoLink cloud, DC, Battery, Firmware, Ethernet, Wi-Fi and
  Needs review. State names match the YoLink app (DC Connected /
  Disconnected; Battery Supply / Charging / Standby).
- **Local ping plus cloud check**, so Status tells a hub outage from an
  internet or YoLink cloud outage.
- **Needs review** turns on, with the reason, for anything not yet matched
  to the YoLink app: battery codes 0 and 4, other new codes, unexpected
  API replies and new fields.
- Set up and changed from the UI: User Access Credentials, the hub's LAN
  address, and how often to check (30–300 seconds).
