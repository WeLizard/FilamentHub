# FilamentHub Edge

The Edge runtime keeps FilamentHub connected to local printer hardware without
exposing LAN credentials to the cloud. The first provider reads Moonraker and
Happy Hare, synchronizes observed printer/slot state to FilamentHub, and keeps a
durable local copy of desired spool and preset assignments.

It never treats provider observations as user-approved assignments. Happy Hare
and Moonraker's native Spoolman component handle spool inventory, assignments and
usage. Edge supplies the full gate topology and live observations. An optional
local setting can request a guarded native Happy Hare refresh; it never sends
arbitrary cloud commands. When Moonraker's `[spoolman]` reports to FilamentHub,
or Edge cannot read where it reports, Edge does not submit an additional
consumption stream. When there is no `[spoolman]`, or it reports to the person's
own Spoolman, Edge sends replay-protected usage for an unambiguous active desired
spool itself, so FilamentHub's spools still go down. When `[spoolman]` reports to
FilamentHub, Edge also passes on whether Moonraker can reach it, so the site can
warn that usage is not being deducted.

The OrcaSlicer plugin may follow the same printer. Edge is the main counter: both
count every print and say where in it each amount was used, and the site charges
every stretch once. When Edge has been silent for more than six minutes, the site
takes the plugin's count from where Edge stopped; when Edge is back, it goes on
counting and only what nobody charged is added. A stretch when neither was
running is charged if the printer's own count or the job's file still shows it.
This takes plugin 0.3.7 or newer. An older one does not say where in the print
the filament was used, so the site charges only one of the two at a time, and
Edge gets its turn after the plugin has been silent for six minutes.

## Installation

Edge is intended to bridge a home, office, or printer farm to FilamentHub: one
node serving multiple printers through supported adapters. Device resources and
adapter capabilities determine capacity, not a one-printer-per-node product rule.

One installation supervises independent entries in `connections`. Each entry
has its own printer binding, revocable cloud credential, observations, and durable
usage queue; a disconnected printer does not pause the others. This runtime
accepts up to 32 configured connections to bound local resource use. Actual
capacity depends on the host and adapter. The current adapter supports Moonraker
with Happy Hare (`happy_hare`) or direct Klipper feed (`legacy`); other printer
protocols require their own adapters.

QIDI Box (Moonraker objects `box_stepper slot*`) is detected automatically for `legacy` connections: slot presence, material and colour are reported read-only, following OrcaSlicer's `QidiPrinterAgent`. Usage follows the same rule as above.

OrcaSlicer is optional. Install on the printer's Linux computer or another
always-on computer on the same LAN. No inbound internet port, printer API key in
FilamentHub, or separate hardware is required. Do not install into Klipper's or
Moonraker's Python environment.

1. In FilamentHub, add each physical printer and its material system.
   Create physical spools in **My Filaments**, not just catalogue entries.
2. For Happy Hare, open the printer's integration settings and copy its generated Spoolman URL
   into Moonraker's existing `[spoolman]` section. Do not create duplicate sections:

   ```ini
   [spoolman]
   server: https://filamenthub.ru/api/v1/spool_compat/<this-printer-device-key>

   [mmu_server]
   ```

   Reload Moonraker while the printer is idle. Its `[mmu_server]` component must
   be installed and loaded. The URL key identifies this exact physical printer;
   it is not the Moonraker API key or the Edge pairing code.
3. Review the existing gate map before choosing a mode. Current Happy Hare v4
   uses `spoolman_support` in `mmu.cfg` (older versions use `mmu_parameters.cfg`).
   `pull` makes remote assignments authoritative and can replace the local map;
   `push` sends local assignments to the inventory; `readonly` only reads spool
   properties. Follow the [official Happy Hare guide](https://moggieuk.github.io/Happy-Hare-Doc/Feature-Spoolman/).
4. Open **Profile → My Filaments** and expand the printer's material-system card.
   Open **Connection with and without Orca** for Happy Hare, or **Connect through
   Edge (optional)** for direct feed. Create a separate one-time pairing code for
   each system, then add its entry to the same installation below.

### Home Assistant OS

Use **Settings → Apps → Install app → menu → Repositories** and add
`https://github.com/WeLizard/filamenthub-edge-home-assistant`. Then open **FilamentHub Edge** in the
store. This uses the same runtime as Docker, not a HACS integration.

[![Add the repository to my Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FWeLizard%2Ffilamenthub-edge-home-assistant)

That store repository holds only the app's store files. An Edge release copies
them from `edge-agent/home-assistant/` once its image can be pulled, so the store
never offers a version Home Assistant cannot download. See the
[HA installation and update guide](home-assistant/filamenthub_edge/DOCS.md) and
[release checklist](#release-checklist).

Install once, add printers in the app's **Configuration** tab, save and start.
Use the built-in YAML editor if the HA form cannot edit the `connections` list.
Start-on-boot, logs, backups and updates are managed by HA; no SSH, terminal,
Supervisor token, port forwarding or disabled protection mode is required.

### Linux without Docker

Requires Python 3.11 or newer with `venv`. Use a dedicated virtual environment,
leaving the printer software and its dependencies unchanged. From a checkout
containing the matching FilamentHub release:

```sh
python3 -m venv "$HOME/.local/share/filamenthub-edge/venv"
"$HOME/.local/share/filamenthub-edge/venv/bin/pip" install ./edge-agent
install -d -m 700 "$HOME/.config/filamenthub-edge"
```

Create `~/.config/filamenthub-edge/options.json` with permissions `600`:

```json
{
  "filamenthub_url": "https://filamenthub.ru",
  "connections": [
    {
      "id": "workshop-mmu",
      "name": "Workshop MMU",
      "adapter": "moonraker",
      "pairing_code": "FH-XXXXX-XXXXX",
      "material_provider": "happy_hare",
      "auto_refresh": false,
      "moonraker_url": "http://192.168.1.20:7125",
      "moonraker_api_key": ""
    },
    {
      "id": "office-printer",
      "name": "Office printer",
      "adapter": "moonraker",
      "pairing_code": "FH-YYYYY-YYYYY",
      "material_provider": "legacy",
      "moonraker_url": "http://192.168.1.21:7125",
      "moonraker_api_key": ""
    }
  ]
}
```

Use the printer's LAN address when running on another computer. If Moonraker
requires an API key, enter it only in this local file; do not disable its
authentication or expose it to the internet. Test one exchange:

```sh
FH_EDGE_OPTIONS_FILE="$HOME/.config/filamenthub-edge/options.json" \
FH_EDGE_STATE_DIRECTORY="$HOME/.local/share/filamenthub-edge/state" \
  "$HOME/.local/share/filamenthub-edge/venv/bin/filamenthub-edge" --once
```

After a successful exchange, remove only the `pairing_code` from that connection,
preserving its `id` and the state directory. For continuous operation on a systemd Linux host:

```sh
install -d "$HOME/.config/systemd/user"
install -m 644 edge-agent/filamenthub-edge.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now filamenthub-edge.service
journalctl --user -u filamenthub-edge.service -n 30
```

The user service normally runs while that user's session exists. For unattended
startup after reboot, the host administrator must enable user lingering
(`loginctl enable-linger <service-user>`). Verify startup after a reboot. Do not
run multiple copies using the same state directory: Edge refuses a second writer.

### Docker

Build the image from this checkout; the command does not assume a published
registry image exists:

```sh
docker build -t filamenthub-edge:local ./edge-agent
```

Put the options above into a local protected `options.json` (mode `600`). The
container bootstrap reads the file, prepares only its dedicated `/data` mount,
then drops root and supplementary groups before running Edge. It does not change
the options file's contents, owner or permissions. Mount it read-only and keep
durable state in a named volume:

```text
docker run --restart unless-stopped --stop-timeout 210 \
  --name filamenthub-edge \
  -v /absolute/path/options.json:/data/options.json:ro \
  -v filamenthub-edge-data:/data \
  filamenthub-edge:local
```

Use an explicit reachable printer LAN address in the options, not container-local
`127.0.0.1`. This adapter makes outbound connections; it does not need host
networking. LAN firewalls must permit the container's routed connection to the
configured Moonraker endpoint. For an explicitly non-root Docker deployment,
pre-provision the state volume and readable options for the image's `filamenthub`
user and pass `--user filamenthub`; automatic volume preparation is then skipped.

The pairing code is needed only for the first successful connection. Node identity
is stored in `/data/node.json`. Each connection's revocable bridge token, cached
desired state, pending observation, usage tracker, and bounded durable usage outbox
are stored separately in `/data/connections/<id>.json`.
Clear the one-time pairing code from the container or Home Assistant options
after pairing. Supplying a new code rotates the credential for the same printer
binding without discarding queued evidence.

`filamenthub-edge --status` prints secret-free local diagnostics for the node and
each connection, including pending observations and usage backlogs. Use
`--status --connection workshop-mmu` to inspect one entry.
In Docker, use `docker exec filamenthub-edge python -m filamenthub_edge.container --status`
so diagnostics read the private options through the same privilege-dropping entrypoint.
`filamenthub-edge --reset-connection --connection workshop-mmu` revokes only the
selected idle binding; it refuses to discard an active job or durable retry data.
Stop the service before resetting, then restart it afterwards. SIGTERM saves a
checkpoint from the last verified counters without starting new network requests;
it is delivered from the outbox after restart. A lost Moonraker connection also
checkpoints previously verified counters, with delivery retried while cloud is
offline. The stop grace period accommodates a provider request already in flight,
including the configurable request timeout (up to 60 seconds).

To add a printer, append a connection with a new unique `id`, its LAN endpoint,
and its pairing code, then restart the service/container. No second installation
is needed. To pause one printer, set its `enabled` to `false` and restart. Removing
an entry from the configuration also stops its worker but does not revoke or
delete its saved binding and pending events. The status command continues to list
it as unconfigured. Restore the same `id` to resume its queue. Do not rename IDs,
reuse an ID for a different printer, copy state between nodes, or run multiple
connections against the same endpoint.

## Verify the connection

In a normal browser, refresh the printer card after Edge's first exchange. All
gates, including empty ones and the bypass when reported, should appear. A paired
status or heartbeat alone is not evidence of a received map. Edge polls every
30 seconds by default; the UI labels stale observations rather than presenting
them as live. Refreshing the browser does not force an immediate printer query.

Exact spool IDs are accepted only when Moonraker's configured Spoolman URL matches
this printer's FilamentHub inventory and the spools belong to this account.
`spool_id=-1` means unknown identity, not an empty gate. Reported spools appear
separately from the user's assignments; select the detected spool and save only
after reviewing it. Empty or unknown observations never clear desired assignments.

### Flashforge Adventurer 5M / 5M Pro, AD5X, Creator 5 / 5 Pro

Edge reads the stock firmware's LAN API (HTTP port 8898; on the Adventurer 5M
series it needs firmware 2.x or later). On the printer, enable
LAN mode in the network settings and note the check code shown there and the
serial number from the device information. Cloud mode switches this API off, and
returning to LAN mode can change the check code.

```json
{
  "id": "creator5",
  "name": "Creator 5 Pro",
  "adapter": "flashforge",
  "pairing_code": "FH-ZZZZZ-ZZZZZ",
  "printer_url": "http://192.168.1.40",
  "serial_number": "SERIAL-FROM-PRINTER",
  "check_code": "CHECK-CODE-FROM-PRINTER"
}
```

The serial number and check code stay in this local file. Edge reports the
printer state and current job. On the AD5X and Creator 5 it reports the four
material-station slots: whether filament is loaded, plus the material and colour
set on the printer. On the Adventurer 5M / 5M Pro it reports the single spool's
material set on the printer. Older models (Adventurer 3/4, Guider, Finder) use
a different protocol and are not supported. Printers running Klipper-based
community firmware use the Moonraker adapter instead.

The printer measures no filament; it reports the slicer's estimate for the
whole job. Edge scales that estimate by the print progress and debits the
spool assigned to the slot that is feeding, marking the amount as an
estimate. A finished job is charged its whole estimate, a cancelled one only
what was printed. Nothing is charged when the feeding slot is in doubt (on a
Creator 5, a second hot nozzle), when the printer gives no estimate, or for
the part of a job that ran before Edge started watching it. Assign spools to
slots on the website.

### Bambu Lab

Edge reads the printer's own LAN service (MQTT over TLS, port 8883). On the
printer's screen, open the network settings and note the access code and the IP
address; the serial number is in the device information. LAN-only mode is not
required.

```json
{
  "id": "p1s",
  "name": "P1S",
  "adapter": "bambu",
  "pairing_code": "FH-ZZZZZ-ZZZZZ",
  "printer_url": "192.168.1.50",
  "serial_number": "SERIAL-FROM-PRINTER",
  "access_code": "ACCESS-CODE-FROM-PRINTER"
}
```

The serial number and access code stay in this local file. Edge keeps one
connection to the printer open and reports its state, the current job, and every
AMS slot and external spool: whether filament is loaded, its material and colour,
the amount the printer measured as remaining, and the tag of a Bambu spool. It
asks the printer for its whole status once per connection and sends it nothing
else. Setting a slot's material from the website still goes through the
OrcaSlicer plugin.

The printer measures no filament. Edge reads the file of the running job from
the printer (its file service on port 990, same access code) for the slicer's
estimate of each filament, follows it by layer where the file holds G-code and
by progress otherwise, and debits the spools assigned to the slots the job
feeds from, marking the amounts as estimates. A cancelled job is charged what
was printed. When no file on the printer matches the job, a Bambu spool with a
tag is followed by the remaining weight the printer reports for it, and any
other spool is not charged. The part of a job that ran before Edge started
watching, or while the link was down, is not charged by Edge. If the OrcaSlicer
plugin watches the same printer, its count covers that part; no part is charged
twice. Assign spools to slots on the website.

Edge remembers the certificate the printer showed when it first accepted the
access code. If another device later answers at that address, it does not
receive the access code and the log says why. After replacing the printer or its
mainboard, reset the connection (`--reset-connection`) or give it a new `id`.

### SDCP printers (Elegoo Centauri Carbon)

Edge reads printers on the open SDCP protocol over their WebSocket
(`ws://<printer>:3030/websocket`). The adapter is the protocol, not a brand: the
Elegoo Centauri Carbon is the known device, and any other printer that speaks
SDCP connects the same way. There is no password.

```json
{
  "id": "carbon",
  "name": "Centauri Carbon",
  "adapter": "sdcp",
  "pairing_code": "FH-ZZZZZ-ZZZZZ",
  "printer_url": "192.168.1.60"
}
```

Each reading asks for the attributes (command 1), the status (command 0) and,
on firmware 1.2 or later, the CANVAS slots (command 324), and nothing else: a
command the firmware does not know may stop its daemon. Edge reports the print
state and, with CANVAS, the four slots of each unit with the material and colour
the printer sees and the slot that feeds; without CANVAS, the spool holder. The
printer is recognised by the mainboard ID it reports.

It counts no filament, but keeps the G-code it printed. Edge follows the job by
its layers and, once the printer is free again, reads that file from it
(`http://<printer>:3030/local/<name>`; while it prints, the printer refuses) and
charges what the file says was printed, marked as an estimate. So the filament of
a job appears after it ends. Each stretch goes to the spool in the slot that fed
it, and a stretch in which the slot changed between two readings to nobody. A file
that cannot be read is asked for again for about two hours; then the job is
reported as not counted, with the reason.

### Elegoo Centauri Carbon 2

The Centauri Carbon 2 speaks Elegoo's own MQTT interface, not SDCP. Edge asks
`GET /system/info` (port 80) for the serial number with the access code, then
connects to the printer's broker on port 1883 as user `elegoo`, registers one
client and asks for the status (method 1002), the CANVAS slots (2005) and,
without CANVAS, the single spool (1061). Leave `access_code` out if it was never
changed: the printer's default code is used, as Elegoo's own apps do.

```json
{
  "id": "carbon2",
  "name": "Centauri Carbon 2",
  "adapter": "elegoo_mqtt",
  "pairing_code": "FH-ZZZZZ-ZZZZZ",
  "printer_url": "192.168.1.61",
  "access_code": "ACCESS-CODE-FROM-PRINTER"
}
```

Edge keeps one client id for the printer and registers it again on every
reading, as Elegoo's library does on reconnecting, so its readings never take
another app's place. The printer counts no filament; a job is charged by the file
it kept, as for SDCP above, read from its web server on port 80 with the access
code. Both readers are held to the fixtures in `tests/fixtures/sdcp` and
`tests/fixtures/elegoo_mqtt`, shared with the OrcaSlicer plugin, and are not yet
confirmed on a printer.

In OrcaSlicer, use **Check printer** for a fresh local comparison and explicit
adopt/apply actions. Without Orca, the optional refresh below lets website spool,
gate preset, metadata and registered-tag changes reach Happy Hare automatically.

### Anycubic Kobra 3, Kobra S1, Kobra X

Edge reads the printer's LAN mode: a signed handshake over HTTP on port 18910
hands out the login of the printer's own MQTT broker (TLS, port 9883). Turn on
LAN mode on the printer's screen; in LAN mode the printer leaves your Anycubic
cloud account, and turning the mode off does not link it back. Nothing else is
entered.

```json
{
  "id": "kobra-s1",
  "name": "Kobra S1",
  "adapter": "anycubic",
  "pairing_code": "FH-ZZZZZ-ZZZZZ",
  "printer_url": "192.168.1.60"
}
```

On every read Edge asks for the login again, connects to the broker at the
configured address (never at a host the printer names), asks once for the
state, the ACE units and the spool holder, and disconnects; the login is never
stored. Edge reports the printer state and current job and, with an ACE Pro,
each unit's slots: whether filament is loaded, the material, colour, what is
left and which slot is feeding. The protocol code is a copy of the OrcaSlicer
plugin's `filamenthub_anycubic.py` (see `scripts/mirror_plugin_modules.py`).
The printer counts the filament a job has used; Edge charges that length to the
spool in the slot that feeds, when the same slot fed at both readings. The figure
is one for all slots together. Not yet tried on a printer. A printer running
Rinkhals answers through Moonraker and uses the Moonraker adapter instead.

### Creality on stock firmware

Edge reads the printer the way Creality Print does: `GET /info` (port 80) for the
MAC address that identifies it, then its status channel, a WebSocket on port 9999.
There is no password. A printer that runs Moonraker uses the Moonraker adapter
instead.

```json
{
  "id": "k1c",
  "name": "K1C",
  "adapter": "creality",
  "pairing_code": "FH-ZZZZZ-ZZZZZ",
  "printer_url": "192.168.1.62"
}
```

Each reading takes the status the printer sends on connecting and asks for the CFS
slots (`boxsInfo`), and nothing else. Edge reports the print state, the current
job and each slot's material, colour and what is left. The printer counts the
filament a job has used; Edge charges that length to the spool in the slot that
feeds, when the same slot fed at both readings. A switch away and back between two
readings is not seen, so that stretch goes to one spool.

### Prusa over PrusaLink

Edge reads PrusaLink, the local API of the Buddy firmware (MK4/MK4S, MK3.5, MK3.9,
XL, CORE One, MINI) and of Prusa-Link on a Raspberry Pi (MK3S). The password is on
the printer's screen under Settings > Network > PrusaLink.

```json
{
  "id": "mk4s",
  "name": "MK4S",
  "adapter": "prusalink",
  "pairing_code": "FH-ZZZZZ-ZZZZZ",
  "printer_url": "192.168.1.63",
  "password": "PASSWORD-FROM-PRINTER"
}
```

With a password alone Edge signs in as the printer's own user, `maker`, and, if
the printer refuses, offers the same text as an API key; for an MK3S, enter the
API key from the Prusa-Link settings. Add `username` only if it was changed there.
Edge sends read requests only. It reports the print state and the current job and,
on a single-nozzle printer without an MMU, the material; the API does not list
MMU3 slots or XL tools.

The printer counts no filament. On a printer with one spool Edge reads the file of
a job from the printer once the job is over, plain or binary G-code, and charges
the slicer's figure in it, marked as an estimate: all of it for a finished job, by
the progress for a stopped one. With an MMU or on an XL nothing says which spool
feeds, so no spool is charged.

The Creality reader is held to captures of a K1C 2025 and to hand-written slot
answers, the Prusa reader to answers built from the firmware's code
(`tests/fixtures/creality`, `tests/fixtures/prusalink`). Edge itself is not yet
confirmed on either printer.

### Optional Happy Hare automatic refresh

`connections[].auto_refresh` defaults to `false`, including after upgrading.
Enable it only for a reviewed Happy Hare **pull** setup. Edge never changes push,
readonly or off to pull. The native Moonraker Spoolman usage writer remains unchanged.

First, while the printer is idle, export the supplied configuration:

```sh
filamenthub-edge --print-refresh-config > happy_hare_refresh.cfg
# For a Docker installation:
docker exec filamenthub-edge python -m filamenthub_edge --print-refresh-config > happy_hare_refresh.cfg
```

Copy that file to the printer's Klipper config directory, include it **after** the
Happy Hare configuration (`[include happy_hare_refresh.cfg]`), then restart Klipper
while idle. This is a manual installation; Edge never edits or restarts printer
software. Keep both macro sections together. Existing custom `MMU_GATE_MAP` wrappers
must be reviewed for compatibility before installation. Tested contract: Happy Hare
4.2.0; missing/older guard or missing gate-map fields blocks automatic refresh.

The fixed `FH_EDGE_REFRESH` macro requests only `MMU_SPOOLMAN REFRESH=1`. Its
`MMU_GATE_MAP` wrapper checks state again when the asynchronous Spoolman replacement
arrives. Printing, pause, unknown state or a changed non-pull mode defers that
replacement. Other forms, including NFC and bypass updates, retain their native
behavior. This guard also covers native full pull-map replacements while installed.

Set `auto_refresh: true` for that connection and restart Edge. Its existing desired
snapshot pull runs every 30 seconds by default (minimum 15); no website tab needs
to remain open. New changes replace the pending target. Cloud outage, revoked
pairing, foreign inventory key, changed hostname/identity, missing guard and wrong
mode prevent commands. A cached target alone can never trigger an offline refresh.
Busy or paused printers retry after they become safe. Failures retain pending state;
refresh requests are limited to one per minute while awaiting verification.

`--status` and logs report `disabled`, `pending`, `deferred`, `blocked` or `applied`,
with a reason and pending/applied revision. HTTP success is not acknowledgement:
Edge verifies the actual gate map, material/name/vendor/color/temperature/initial
weight and the guard's applied tag-alias callback. A local default temperature
clamps the expected gate temperature exactly as Happy Hare does. After acknowledgement
it stops sending refresh requests; restart/reconnect verifies the provider again.
There is no exactly-once guarantee across independent Edge installations.

Consumption and remaining weight are deliberately excluded from the refresh revision:
Moonraker/Happy Hare's native usage path owns these changing values. They are fetched
by native refreshes alongside metadata; Edge does not send a second usage stream.
Local hardware RFID readings, presence, speed overrides and bypass state are not
remote assignment targets. Initial spool weight and registered RFID aliases are targets.

Before relying on the feature, test one website reassignment while idle, confirm
the observed map, then test that changes wait during a print and pause and recover
afterwards. Local automated checks do not replace this printer acceptance.

Both local readers can be enabled together. They use one physical printer and
material system. The newest active-source observation wins; delayed data cannot
shrink a newer topology, and neither reader makes an automatic desired assignment.

## Release checklist

Home Assistant reads the app from the separate store repository
`https://github.com/WeLizard/filamenthub-edge-home-assistant`, so a Home Assistant host never clones this
whole repository. Its source is `edge-agent/home-assistant/` (`repository.yaml`,
`README.md` and `filamenthub_edge/`); never edit the store repository by hand.
This repository has no root `repository.yaml`, so it is not a second feed; a test
keeps it that way. There is still one runtime and one image.

Before an owner publishes a release:

1. Run `python edge-agent/scripts/check_versions.py`, the Edge tests, Ruff and mypy.
   Install the tools with `pip install -e "edge-agent[test]"`; the runtime itself has no dependencies.
2. Build and run `python edge-agent/scripts/smoke_image.py <image>` for both
   supported architectures. This keeps its isolated synthetic containers/volume
   for inspection; it does not contact printers or FilamentHub.
3. Publish the matching `edge-vX.Y.Z` release through the existing Edge workflow.
   It validates both platform images before publishing the versioned multi-arch
   manifest. Make the GHCR package public and verify an unauthenticated pull of
   that exact version; HA users must not need registry credentials.
4. The release workflow copies `edge-agent/home-assistant/` to the store repository
   only after an unauthenticated read of the versioned manifest succeeds. It needs
   the `EDGE_HA_STORE_DEPLOY_KEY` secret: the private half of a deploy key with
   write access to the store repository.
   Subsequent releases update the package/runtime/image/app versions together and
   the app's `CHANGELOG.md`. Keep the repository URL and app slug stable.
5. On the selected HA host, verify store installation, configuration of two
   printers, pairing, logs, restart and update with preserved identity/queues.
   Container tests do not replace this Supervisor or real-printer verification.

HA uses `config.yaml`'s exact version tag, not `latest`. There is no automatic
publisher inside Edge and no automatic update of printer software. Publication,
HA installation and physical-print verification are separate owner-run steps.
