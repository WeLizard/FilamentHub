# FilamentHub — OrcaSlicer Python plugin

A dependency-free plugin for OrcaSlicer's Python plugin system. It opens the real
FilamentHub React catalog inside OrcaSlicer and synchronizes the user's saved
presets into OrcaSlicer.

**Explore the full FilamentHub service:** [filamenthub.ru](https://filamenthub.ru) · [filamenthub.club](https://filamenthub.club). Manage your materials, spools, printers and print calculations on the website, and sign in to your FilamentHub account in the plugin to synchronize presets with OrcaSlicer.

**Active testing:** this is an alpha plugin. The upstream plugin API is still
evolving and updates may be frequent.

Replaces the ~9.5K-LOC C++ WebView fork with **one `.py` file** plus a small
embed route in our existing frontend.

---

## Approach: direct embedded page with a local secret boundary

### Bambu LAN filament accounting

The LAN adapter uses the capabilities actually reported by the printer; it does
not select a supported model list or require a Bambu cloud account. While Orca
is running, a local MQTT connection retains job and AMS mapping updates.
Available current-job G-code/3MF files are read through local FTPS. The adapter
requires an unambiguous matching filename and plate; it never picks the newest
file on the printer. Archive transfers are bounded to 64 MiB, streamed G-code
inspection to 256 MiB and metadata to 1 MiB. A large G-code entry is not
extracted when the bounded slice metadata already provides the per-filament
weights. Storage availability and LAN permissions depend on the printer firmware.

The plugin distributes each slicer-declared filament weight over the job's
actual net E advance per layer, excluding retractions, and uses the layer number
reported by the printer as the current point on that curve. A cached slice can
restore the curve when the printer no longer exposes its print file, provided
the filament weights and layer count identify exactly one file. Older files
without a usable curve fall back to an explicitly labelled progress estimate.
Changes in an identified spool's reported remaining grams or percentage can
provide a separate estimate. Percentages use the printer's reported original
spool weight. Unknown readings, RFID reads, changed tags and increased remaining
weight do not become consumption deltas. Estimates appear separately from
confirmed consumption in FilamentHub; the label identifies their source.

The local journal saves the observed spool binding and pending reports before
upload. After restart, a still-identifiable job can continue from that baseline,
and retrying an acknowledged report cannot debit it twice. A spool assigned
during printing starts a new accounting interval. Running, cancellation and idle
transitions remain ordered until journaled; cancellation records only the
observed partial estimate. A bounded queue overflow starts a fresh baseline
instead of estimating an interval whose observations were lost. The plugin cannot reconstruct
arbitrary jobs that ran while Orca was closed and are no longer identifiable on
the printer. Collecting with Orca closed takes FH Edge, a separate local runtime.

FH Edge and the plugin may follow the same printer. Both count every print and
say where in it, and when, each amount was used. The site charges every stretch
once: Edge's reports while Edge is in touch, the plugin's from where Edge stopped
once it has been silent for more than six minutes. Reports of the helper that is
not charged wait on the site until it is clear whether they are needed. A slot's
`standby_route_proof` in the bridge snapshot tells the plugin that it is the
waiting one.

The matching FilamentHub backend must support estimated bridge usage before
these reports can be accepted. Older backends leave the local reports pending.

On current OrcaSlicer builds, `get_ui()` returns a small localized bootstrap that
navigates the top-level Pages WebView to
`https://filamenthub.ru/embed/catalog`. The React route renders the compact
Catalog/Profile/Wiki, Sync and Recovery toolbar and communicates through the
official injected `window.orca` bridge with a random per-tab binding. Opening the
tab never creates a Python socket or local HTTP server. If the site is
unavailable, the bootstrap keeps a localized retry state visible instead of
exposing the browser's connection-error page.

Actions that need LAN credentials open a separate host-owned window with a
second random binding. That window contains the Bambu/Moonraker address and
credential forms; the remote React page never receives those values. External
OAuth uses a short-lived server handoff completed in the system browser and
polled over normal HTTPS by the embedded React page. Older host builds use the
same direct page in their managed-window fallback.

External HTTP(S) links open in the system browser while the embedded page stays
in place. This requires the matching website update (plugin API level 3).
The separate browser sign-in flow and internal FilamentHub navigation are unchanged.

```
React /embed/catalog  ── window.orca.postMessage(... + per-tab binding) ──▶
Python on_message  ──GET /api/v1/presets/{id}/export/orcaslicer.json (Bearer token)──▶
   write <data_dir>/user/<active>/_local/filamenthub/filament/<name>__fh_<id>.json
      ──▶  orca.host.preset.bundles.reload_local (older hosts: "restart required" notice)

explicit local setup ──▶ host-owned local dialog ──▶ Python LAN adapter
external OAuth ──▶ server handoff + system browser ──▶ embedded page HTTPS poll
```

### postMessage protocol

**React page → Python** (managed preset sync):

```js
{ source: 'filamenthub-plugin', type: 'profile-changed' }
{ source: 'filamenthub-plugin', type: 'profile-sync', scope: 'all' | 'filament' | 'machine' | 'process', requestId }
```

- `source` namespaces messages, and the direct page includes its random per-tab
  binding. Python rejects an absent or stale binding.
- Authentication is a short-lived OrcaSlicer plugin capability (`aud=orcaslicer-plugin`,
  `presets:read`/`presets:write`, 30-minute expiry). Browser access and refresh
  credentials never cross the plugin bridge.
- Python returns operation results through the native Pages bridge with the matching
  `requestId`, so unrelated background notices cannot complete a manual sync or
  printer-bundle request.
- A full sync reports filament presets, printer configurations and print
  profiles as separate rows. Each direction is gated by the corresponding
  account preference. Incomplete local scans never finalize a remote snapshot,
  and one rejected profile does not prevent valid profiles in the same batch
  from synchronizing.
- File counts describe managed files on disk. A successful reload request is
  reported separately and does not prove that Orca loaded them. Host-loaded
  identity is observed on the UI thread; after a worker reload it remains
  unknown until the next host observation.

The direct embed renders an Orca-themed toolbar (host `--orca-*` CSS variables —
the same role as the native Catalog/Profile/Wiki buttons of the C++ fork panel).
Navigation stays inside the React application and uses

```js
{ source: 'filamenthub-plugin', type: 'navigate', path: '/' | '/profile' | '/wiki' }
```

through `subscribeToPluginNavigation()` in `utils/pluginBridge.ts`. The same
session-bound bridge carries sync/recovery results and parsed slice data.

**Session persistence** — the site reports only a short-lived plugin capability
and a presentation-only account label to Python:

```js
// React → Python: persist on login / token refresh, clear on logout
{ source, type: 'auth-token', accessToken: pluginCapability, refreshToken: '' }
{ source, type: 'auth-logout' }
// React → Python: toolbar/account status ("<username> · Presets: N (M synced)", null = guest)
{ source, type: 'auth-state', label }
```

Python stores only the short-lived plugin capability in `.auth.json` under
OrcaSlicer's private plugin storage when `orca.host.plugin.storage()` is
available, with the install directory retained as a compatibility fallback.
Account access/refresh credentials are never sent to or stored by Python. During
external OAuth the direct SPA receives a fresh account session from its one-shot
HTTPS poll and then mints the same short-lived plugin capability as password
login. The label comes
ready-made (i18n happens in the SPA) from the same `/auth/me/presets-stats`
endpoint the fork's panel used.

### Recover an existing printer connection

On a FilamentHub site with connection recovery, generate a recovery code for the
existing connection and open setup in OrcaSlicer from that printer's card. Keep
the printer's local network settings available. For a Klipper printer, match its
local Moonraker connection to the same card first. Recovering a connection
keeps its reporting identity and leaves the other printer connections alone.

### Bambu LAN bridge

The Bambu adapter is a separate, narrower trust boundary from preset sync:

1. the authenticated embed requests a ten-minute, single-use pairing code;
2. the local dialog first reuses the LAN address from the exact bound Orca printer
   preset, or from the currently selected preset as a local-only fallback; the
   user can still expand the manual address field, and enters the access code
   in the host-owned form (the embedded page never receives either value);
3. Python verifies that the address resolves only to a private/link-local host
   and confirms MQTT-over-TLS access to the printer on port 8883;
4. after the printer answers, the pairing code is exchanged for a revocable
   `fhpb_...` bridge token bound to that physical printer, material system and
   plugin instance;
5. while OrcaSlicer is running, the plugin posts normalized print/AMS
   observations using that bridge token. It does not depend on the 30-minute
   account plugin capability remaining alive;
6. from **My Filaments** the user may explicitly preview and apply the saved
   material assignments. Python re-reads the owned server state, rejects stale
   previews, RFID-managed trays and a busy printer, sends only Bambu's
   `ams_filament_setting` command over the paired LAN connection, then proves
   the result with a fresh printer snapshot.

The LAN address, Bambu serial and access code stay in `.fh_bambu.json` in the
private plugin storage. The server receives none of them and stores only a
SHA-256 digest of the FilamentHub bridge token. A server 401 clears only the
rejected bridge token, using compare-and-swap so a delayed response cannot
invalidate a newer token. LAN credentials survive server failures and inactivity.
The local setup dialog offers **Repair FilamentHub connection** for an owned
saved connection without asking for the LAN access code again. Repair verifies
the account and uses only the saved address and serial; changing the endpoint
requires entering its access code. Unreadable or malformed local storage is
preserved and blocks mutations until recovered.

A linked printer is recognised by its TLS certificate. Once the printer has
accepted the access code, the SHA-256 of its certificate is saved with the
connection, and both MQTT and FTPS compare it before anything is sent. A
different certificate is accepted only when it chains to Bambu Lab's issuing
certificates (`filamenthub_bambu_trust.py`) and names the same serial number;
otherwise the connection is refused and the access code stays in the plugin.
A connection without a saved certificate is trusted on first use, because
newer models are issued by intermediates a given build may not carry. The
saved certificate is dropped with **Remove local connection** or when the
connection is pointed at a printer with another serial number.

Only explicit **Remove local connection** deletes the local credential. It
attempts server revocation first, queues a retry when possible if unavailable,
and reports unconfirmed server revocation separately from local removal.
The write surface is
deliberately limited to user-confirmed third-party material metadata; it does
not expose pause, temperature, motion, AMS movement or arbitrary printer
commands. Exact FilamentHub spool identity remains in FilamentHub and is never
written into Bambu firmware.

### Flashforge through OrcaSlicer's own connection

OrcaSlicer already keeps a Flashforge printer's address, serial number and
check code in the printer's connection settings (`print_host`,
`flashforge_serial_number`, `printhost_apikey`). The plugin reads them through
the host preset API when it needs the printer, so this adapter has no
credential dialog and stores none of them. Its private `.fh_flashforge.json`
holds only the FilamentHub bridge token, the serial number that selects the
OrcaSlicer connection, and the account-scoped identity evidence.

- Supported: Adventurer 5M / 5M Pro (firmware 2.x+), AD5X and Creator 5 / 5 Pro
  on stock firmware in LAN mode (`POST http://<printer>:8898/detail`). Older
  models speak a different TCP protocol without material data.
- A station slot can be told the material and colour of the spool assigned to
  it (`write`, AD5X and Creator 5 only): when an assignment is saved inside
  OrcaSlicer the page sends `flashforge-assign`, the plugin checks the
  assignment against the site again and sends `msConfig_cmd`. The printer can
  show only its own material names and 24 swatches, which differ between the
  two models, so the colour becomes the nearest swatch (CIEDE2000) and a
  material it does not list is not sent. The firmware answers "Success" even
  to a command it ignores, so a slot counts as set only when the printer, read
  again, says so; a printer in the middle of a job is left alone. The command
  follows the community reference and has not been confirmed on a printer.
- The connector claims `read`, `presence` and `consumption`. The printer
  measures no filament; it reports the slicer's estimate for the job, which is
  followed by the print progress and charged, as an estimate, to the spool in
  the slot that is feeding. Where the printer leaves a doubt about that slot,
  nothing is charged. FH Edge keeps the same books; one shared print scenario
  holds the two to the same result.
- The request goes only to a private or link-local address, resolved once.
  The firmware offers plain HTTP only; the check code never leaves the LAN.
- The printer is read when the person connects it, opens its card or syncs.
  While OrcaSlicer is open, one watcher thread also follows every linked
  printer: every 30 s during a job, every 2 min otherwise. It works from the
  copy of OrcaSlicer's connection settings taken on the UI thread the last
  time the FilamentHub tab was used in this session (never written to disk),
  so after a restart it starts once the tab has been opened. An idle printer
  costs FilamentHub no request; a printer OrcaSlicer has not allowed is left
  alone until the person acts. Usage books live in `flashforge_usage/` beside
  the bindings and survive a restart. FH Edge is the route for watching
  without OrcaSlicer.
- The page sends `configure-flashforge` / `flashforge-refresh` with FilamentHub
  ids, the one-time pairing code and an optional opaque local reference, and
  receives a result code. It never receives an address, serial or check code.

### Prusa through OrcaSlicer's own connection (PrusaLink)

- A printer whose connection in OrcaSlicer uses host type PrusaLink is offered
  when a printer is added. The plugin takes the address and login from that
  printer preset: the API key (`printhost_apikey`, OrcaSlicer's default) or,
  with HTTP Digest, `printhost_user` / `printhost_password`. They stay on this
  computer and are never sent to the page or the site.
- The local API differs between firmwares, and the plugin asks which one
  answers. Buddy firmware (MK4/MK4S, MK3.5/3.9, XL, CORE One, MINI) from 4.7.0
  has `/api/v1/info`, `/api/v1/status` and `/api/v1/job`; it takes the key as
  `X-Api-Key` or Digest without qop. Prusa-Link on a Raspberry Pi (MK3S) has
  the same paths with MD5-sess Digest. Older Buddy firmware has only the
  OctoPrint-compatible `/api/...` paths and no serial number, so it cannot be
  told apart from another printer and is not linked; the person is asked to
  update. An OctoPrint answering at the address is sent to the OctoPrint
  plugin. The printer's serial number is its identity (`prusalink_serial`).
- The connector claims `read`, and `presence` and `consumption` when a slot
  is shown. Only a Buddy printer with one nozzle and no MMU reports its loaded
  material (from `/api/printer`), so only it gets one slot, and only it is
  charged the slicer's estimate (see below) by the job's progress: the API
  reports no layer. It reports no MMU3 slots, no XL tool materials and no
  filament used, so an MMU or an XL sends the state alone and is not
  deducted. Nothing is ever written to the printer. OrcaSlicer writes no
  binary G-code, so a `.bgcode` job comes from another slicer and is not
  deducted.
- PrusaConnect is Prusa's cloud. The plugin does not read it: that would mean
  acting as a cloud client. The page asks for a PrusaLink connection with the
  printer's local address instead.
- The request goes only to a private or link-local address, resolved once,
  over plain HTTP as the firmware offers it. While OrcaSlicer is open, one
  watcher thread follows every linked printer, reports the state when it
  changes and keeps its usage books, from the copy of the connection settings
  taken the last time the FilamentHub tab was used in this session.
- The page sends `configure-prusalink` / `prusalink-refresh` and receives a
  result code. Built from the firmware sources; not yet confirmed on a printer.

### Anycubic in LAN mode

Anycubic Kobra 3 / 3 V2 / 3 Max / S1 / S1 Max / X on stock firmware speak
their own LAN protocol, not Moonraker. The plugin finds such a printer by the
`printer_model` of an OrcaSlicer user preset and takes only the host from its
`print_host`; the ports are fixed by the firmware.

- `GET http://<printer>:18910/info` says whether LAN mode is on and gives the
  token for a signed `POST /ctrl` on the same host. Its answer carries the
  printer's MQTT login, sealed with AES-128-CBC under part of that token; the
  plugin opens it with its own small AES decoder (no extra package).
- The plugin then connects to the printer's broker over TLS on port 9883,
  asks for `info`, `multiColorBox` and `extfilbox` once, collects the answers
  for a few seconds and disconnects. The broker uses a self-signed
  certificate, so it is not verified; the connection goes only to the address
  the handshake used.
- Slots are numbered unit * 4 + slot for the ACE units and 255 for the spool
  holder. The connector claims `read`, `presence` and `consumption`. The
  job's `supplies_usage` is the length of filament extruded so far, in
  millimetres, for all slots together; the watcher charges it to the ACE slot
  the printer names as loaded, whichever slicer made the job. Firmware that
  leaves the figure out is charged the slicer's estimate (see below) by the
  layer it reports. The spool holder is the feeding slot only when the printer
  answers that it has no ACE.
- The private `.fh_anycubic.json` holds only the FilamentHub bridge token, the
  printer's serial number and the account-scoped identity evidence. The LAN
  login is asked for again on every read and never written to disk.
- The page sends `configure-anycubic` / `anycubic-refresh` and receives a
  result code; it never receives an address, serial number or login.
- Written from open LAN clients for these printers and checked against
  hand-made fixtures in `edge-agent/tests/fixtures/anycubic/`; not yet
  confirmed on a printer. A printer running Rinkhals answers through
  Moonraker and is set up as a Klipper printer instead.

### SDCP and Elegoo MQTT through OrcaSlicer's own connection

An adapter here is a way of talking to a printer, not a brand. Two of them read
printers whose address sits in a user printer preset, found the way
OrcaSlicer's own `ElegooLink` host finds them. Every message and field the
adapters read is listed with its source (file and commit) at the top of
`filamenthub_sdcp.py`, `filamenthub_elegoo_mqtt.py` and `filamenthub_canvas.py`;
what no source confirms is marked there.

- Which presets are looked at: host type `elegoolink`, `moonraker` or
  `octoprint`. A `printer_model` of an Elegoo Centauri other than the Carbon 2
  with host type `elegoolink` is an SDCP printer outright. Any other model with
  `elegoolink`, or a Centauri set up as `moonraker` or `octoprint`, is offered
  only if the address answers the SDCP attribute request when the person adds a
  printer on the site; Moonraker printers are left to their own search. A
  Centauri Carbon 2 with any of the three host types goes to Elegoo MQTT.
- SDCP: v3 over `ws://<host>:3030/websocket`, no password. The plugin sends the
  attribute request (Cmd 1) and the status request (Cmd 0), and, when the
  firmware is newer than 1.1, the CANVAS request (Cmd 324) with the mainboard
  ID. Nothing else is sent: an unknown command can stop the printer's daemon
  during a print. Any brand that speaks SDCP works the same way.
- Elegoo MQTT (Centauri Carbon 2): MQTT 3.1.1 on TCP 1883, user `elegoo`,
  password the access code from `printhost_apikey` (empty means the printer's
  default code). The serial number comes from `GET /system/info` with the code
  in `X-Token`; then the plugin registers a client and asks only for status
  (1002), CANVAS slots (2005) and, without CANVAS, the single spool (1061).
- CANVAS slots read alike from both: slot index `unit * 4 + place`, the spool
  holder at 255. A spool the printer did not recognise has no material.
- The printer is recognised by its mainboard ID (SDCP) or serial number (MQTT).
  A different printer answering at the saved address is not reported. The
  private `.fh_sdcp.json` and `.fh_elegoo_mqtt.json` keep the pairing and that
  identity, never the address or access code.
- Neither counts used filament. While OrcaSlicer is open one watcher thread
  per protocol follows the linked printers and charges the slicer's estimate
  (see below) by the layer the printer reports: to the CANVAS slot that is
  loaded, or to the spool holder of a printer without CANVAS. The page sends
  `configure-sdcp` / `sdcp-refresh` or `configure-elegoo_mqtt` /
  `elegoo_mqtt-refresh` and receives a result code.

### The slicer's estimate for printers that count no filament

SDCP, Elegoo MQTT and single-spool Prusa printers report a job's name, layer
or progress, never the filament it used; an Anycubic counts it, except on a
firmware that leaves the figure out. Without a count, the watchers charge
OrcaSlicer's own figure for the job instead, marked as an estimate
(`estimate_source` `slicer_gcode`):

- The job is found by the name the printer reports among the slices the
  plugin kept (`.fh_slices.json`, the newest few copies in `slices/`). A
  printer's spelling is matched with spaces as underscores and without
  `.gcode` / `.gcode.3mf`. When the printer reports a layer count, a slice
  with another count is another job; slices of one name that disagree are not
  guessed between. The slices noted when the host last sent a print of that
  name are tried next (`PrintJobStarted`, `SendJobStarted` and a successful
  `UploadFinished`, which names the uploaded file): the newest of them with
  the printer's layer count or, for a printer that reports none, the newest
  one if it was sliced within two hours before the send.
- A slice is kept when the host reports `GCodeExportFinished` (OrcaSlicer 2.5
  and later), whichever process preset is in use, while an Anycubic, PrusaLink,
  SDCP, Elegoo MQTT or Bambu printer is linked (a Bambu job falls back on the
  copies when its file cannot be read back from the printer, matched to the
  newest slice of its name and layer count). The copy is named after the
  model. On older hosts only the FilamentHub slicing step ("Slicing Pipeline
  Plugin") keeps a slice. A job sliced elsewhere ends as not counted with the
  reason `print_not_sliced_here`.
- From the G-code's `; filament used [mm]` line and its extrusion moves the
  plugin knows the millimetres used and the tool changes made through each
  layer. A reading is charged the figure through the layer the printer is on,
  or the job's total by progress where no layer is reported, and all of it
  when the job finishes. A stretch with a tool change in it is charged to
  nobody, as for Klipper. The figures are kept in the printer's usage books
  once found, so a copy pushed out by newer slices mid-print does not stop the
  count.

### Adapter modules

Provider adapters are developed as separate source files next to
`filamenthub_plugin.py`:
`filamenthub_flashforge.py` (Flashforge LAN API), `filamenthub_creality.py`
(Creality's status channel and CFS slots), `filamenthub_prusalink.py`
(PrusaLink of Prusa's Buddy firmware and Prusa-Link), `filamenthub_sdcp.py`
(the SDCP protocol), `filamenthub_elegoo_mqtt.py` (Elegoo's MQTT interface of
the Centauri Carbon 2), `filamenthub_canvas.py` (CANVAS slots, shared by the two),
`filamenthub_anycubic.py` (Anycubic LAN mode and ACE slots),
`filamenthub_moonraker.py`
(Happy Hare, QIDI Box and filament usage through Moonraker's printer objects),
`filamenthub_usage_books.py` (charging a printer's running filament counter to
spools, shared by the printers other than Bambu Lab's),
`filamenthub_job_gcode.py` (a job's filament by layer, read from its G-code, and
the slicer's estimate made of it),
`filamenthub_bambu.py` (reading a Bambu status report) and
`filamenthub_bambu_trust.py` (Bambu Lab's issuing certificates). The plugin
imports them inside a marked block:

```python
# fh-bundle: filamenthub_flashforge
from filamenthub_flashforge import (flashforge_slots, ...)
# fh-bundle-end
```

The wheel ships each adapter as its own module next to the entry module, so
the block stays an ordinary import: OrcaSlicer imports the entry module from
the folder the wheel is installed into, and that folder is on `sys.path`.
Keeping them apart keeps `filamenthub_plugin.py` small enough for Orca Cloud's
automatic code review to read: at 1.37 MB with everything merged in, 0.3.3
was rated "Medium risk" for a file the review could not read. The build
refuses any package file above 1,000,000 bytes (OrcaSlicer/OrcaSlicer#17153).

The localhost development copy is one `.py` file, because OrcaSlicer imports a
local `.py` plugin on its own. For it `build_package.py` replaces each block
with the module's source. To behave the
same as a module and as part of the plugin namespace, an adapter module holds
definitions only (no I/O, no module state, no import of the plugin or `orca`)
and may not bind a name the plugin already uses; the build refuses anything
else. The block imports every public name of its module, so the plugin's
namespace is the same before and after the merge. Plugin glue that needs the
host, storage or the worker stays in `filamenthub_plugin.py`.

### Frontend embed route (in this repo)

- `App.tsx` — routes `/embed` and `/embed/catalog` render the catalog directly
  inside the plugin WebView.
- `utils/pluginBridge.ts` — validates the per-tab binding and communicates with
  OrcaSlicer's official injected bridge.
- `CatalogPage.tsx` — the normal save action becomes **"Import into OrcaSlicer"**
  in embed mode; saving updates the managed profile and triggers auto-sync instead
  of using a second direct-import path.
- `Layout.tsx` — hides the ordinary site header and footer and renders the
  compact plugin toolbar in a direct Orca host.
- The legacy-compatible browser bridge (`window.filamenthub` / `window.wx`,
  `Export*Button`, `useOrcaSlicerNotifications`) remains for rolling
  compatibility. It does not revive or authorize the retired C++ fork.

---

## PEP 723 metadata (top of `filamenthub_plugin.py`)

```python
# /// script
# requires-python = ">=3.12"
# dependencies = []
#
# [tool.orcaslicer.plugin]
# id = "filamenthub"
# name = "FilamentHub"
# description = "Browse and sync community-rated filament profiles from FilamentHub, with spool inventory and print-cost tools."
# author = "FilamentHub"
# version = "0.3.1"
# network = ["filamenthub.ru", "filamenthub.club"]
# ///
```

Zero dependencies (stdlib `urllib`/`json`/`ssl`/`threading`). The metadata
`network` list documents the two production hosts; it does not grant access.
Runtime permissions use OrcaSlicer's official declaration API below.

### Current host surfaces

The plugin feature-detects the evolving host API instead of assuming every
OrcaSlicer build exposes the same capabilities:

- `orca.pages.PagesPluginCapabilityBase` provides the native page when present;
- `orca.script.ScriptPluginCapabilityBase` remains the compatible window
  fallback;
- `orca.slicing.SlicingPipelineCapabilityBase` reports and annotates completed
  G-code at `psGCodePostProcess` when the host exposes it and reporting is
  explicitly enabled in that capability's settings;
- `on_lifecycle_event` with `orca.LifecycleEvent.PresetSaved` syncs a saved
  filament or process preset when automatic sync is on; `orca.host.ui.push_notification`
  reports automatic and Speed Dial sync results; a second script capability,
  "FilamentHub Sync", is the Speed Dial action, registered with the Pages tab;
- current capability lifecycle hooks start plugin resources from `on_load` and
  stop queued work and the local Bambu observer from
  `on_cancelled`/`on_unload`; older hosts keep the registration-time fallback;
- `orca.host.ui`, `orca.host.preset_bundle()`, optional
  `orca.host.app_info()["language"]` (UI thread only) and optional
  `orca.host.plugin.storage()` provide UI, read-only preset observations,
  locale and private plugin state.

### Host permissions

OrcaSlicer groups the startup permissions in one dialog. Declining the group
stops the plugin from loading. On a supported host the request includes:

- The two selectable FilamentHub servers. OrcaSlicer supplies the server
  setting after registration. Development builds request only their test site.
- Previously approved printer addresses and the fixed sockets used for local
  discovery. The wildcard address is for listening on local interfaces.
  Searching uses broadcasts and mDNS. The host grants access across ports
  on each listed host, without granting access to other hosts or subdomains.
- Read access under OrcaSlicer's temporary `orcaslicer_model` folder for
  filament estimates. Each slice has a new filename. If the slicer used a
  different temporary folder, the plugin also declares that location.
- Background threads so network and file operations can run off the UI thread.

When adding a printer at a new address, approve that host in OrcaSlicer.
If the connection paused, choose **Allow in Orca** in the setup wizard to
retry. A hostname and its resolved IP can require separate approvals.
On Windows, opening a link in the system browser may ask for Explorer the
first time. Browsing inside the plugin does not need that permission.

An older host without the `network` keyword still receives the supported
`threading=True` declaration. Hosts predating that declaration use their normal
runtime audit prompts. Only an unsupported argument signature triggers this
fallback: permission refusals, validation failures and internal host errors are
not retried as smaller requests. An action whose runtime thread is refused
reports that it did not start.

Signing in labels the background key **OrcaSlicer** without reading the
computer's hostname. Diagnostic reports use the interpreter's existing OS and
Python-version fields and do not query a hostname either. Explicit printer
discovery, printer connections, file access and external-browser actions can
still require the host's own relevant permissions.

### Sliced-file reporting

Open the settings for `filamenthub-slice-reporter` in the slicing pipeline
plugin list before enabling **Save sliced files and send their details to
FilamentHub**. Reporting defaults to off, including for existing process
presets without that setting. The capability name stays unchanged because
OrcaSlicer uses it to identify plugins saved in process presets.

When enabled, the reporter reads OrcaSlicer's working G-code, adds comments
identifying managed FilamentHub profiles, and retains a limited local copy for
later calculations. It does not change print moves. The slicing worker adds the
file name, printer model, printer and print profile names and identifiers,
slicer version, export destination type, and identifiers linking the slice to
this plugin installation to a durable local queue. It never sends that queue
through Python HTTP.

The signed-in FilamentHub page periodically requests pending entries through the
bound Pages bridge and submits them through its normal authenticated API client. The
slicing worker never pushes to the Pages window: Orca runs it off the UI thread
while the UI may be waiting for export, so a host UI call there can deadlock. Python
removes only entries acknowledged after a successful response. If the page is
signed out, closed, or temporarily offline, the queue survives and is retried
when the page becomes available. This keeps the audited report endpoint out of
plugin activation and the slicing worker, so it cannot open the native HTTP
permission dialog or block either lifecycle. The full G-code never leaves the
computer: a calculation sends only its summary (the start and end of the file
and per-part totals computed locally). Reporting failures never fail
G-code export or printer upload, and the reporter never probes the system
temporary directory.

Managed filament/machine/process files are written atomically below the
plugin-owned user preset folder. On hosts that expose
`orca.host.preset.bundles.reload_local` (OrcaSlicer 2.5.0-alpha and later; detected
by capability, not by version) the plugin asks the host to reload the
FilamentHub local bundle, so the presets become selectable at once with
selection and unsaved edits kept. Without that API, or when the host rejects the
reload, the files wait for an OrcaSlicer restart and the user is told so. The
plugin never edits an unmanaged profile.

Bridge commands require the random binding for the current Pages tab. Python
rejects remote credential submissions; those require the separate local-dialog
binding. HTTP responses are bounded to
5 MiB; preset/state writes use
same-directory atomic replacement; generated filenames are Windows-safe and
include the FilamentHub preset id to avoid collisions.

---

## Build and unit tests

The reproducible build validates Python syntax and PEP 723 metadata, checks
that metadata/runtime versions agree, stages matching production and
localhost-development copies, and writes SHA-256 checksums. The production
package and the wheel hold the entry module, the adapter modules and the
locale catalogs as separate files; the development copy is one file with the
adapters merged in and the catalogs embedded:

```powershell
python orca-plugin/build_package.py
python -m pytest orca-plugin/tests -q
```

Output:

```text
orca-plugin/dist/release-X.Y.Z/
  filamenthub-X.Y.Z/
    filamenthub_plugin.py       # production entry module
    filamenthub_*.py            # adapter modules it imports
    filamenthub_locales/*.json  # UI catalogs, read from next to the module
    package-metadata.json       # build provenance
    SHA256SUMS                  # integrity of every package file
  filamenthub-X.Y.Z-dev/
    filamenthub_plugin.py       # localhost development copy, one file
  wheels/
    filamenthub-X.Y.Z-py3-none-any.whl
  RELEASE_NOTES.md
  SHA256SUMS                    # release wheel integrity
```

The default output directory is derived from the validated plugin version, so
each local candidate is self-contained and a newer build cannot be confused
with wheels left by older versions. CI and disposable verification runs may
still pass `--output` explicitly.

The legacy `--dev-source` flag remains a compatibility alias. It still stages
both copies so a development build can never silently drift from the release
source. Add `--no-wheel` when only the two package folders are needed:

```powershell
python orca-plugin/build_package.py --dev-source --no-wheel
```

Install
`orca-plugin/dist/release-X.Y.Z/filamenthub-X.Y.Z-dev/filamenthub_plugin.py`
in the isolated OrcaSlicer data directory. It keeps the localhost default and
embeds the same locale catalogs as the release package.

---

## Embedded-page startup recovery

The website serves a small static recovery panel and an independent classic
script before the application bundle starts. If an application file cannot
load, initialization fails, or React has not committed a screen within 20
seconds, the embedded page shows a reload action and a fixed diagnostic code:

| Code | Startup stage |
|---|---|
| `FH-STARTUP-RESOURCE` | An application script, stylesheet or preload failed. |
| `FH-STARTUP-RUNTIME` | An application error or rejected promise occurred before the first screen. |
| `FH-STARTUP-INITIALIZATION` | Initial setup or translation initialization rejected. |
| `FH-STARTUP-TIMEOUT` | No screen was committed within 20 seconds; a later successful startup still recovers. |

The panel never displays exception messages, resource URLs or the bridge's
session fragment. Reload preserves the original page binding. A successful
React commit, including its normal error boundary screen, removes the panel
and all startup listeners. If even the recovery script cannot load, static
instructions remain visible.

This recovery UI is deployed with the frontend, independently of the plugin
package. It requires OrcaSlicer's WebView to render the document. A completely
blank native view or a WebKit process failure still needs the exact OrcaSlicer
build, operating-system version and host diagnostics to investigate.

## Test steps (owner)

The production embed route was verified live and framable on 2026-07-15. Recheck
it before a release:

```
curl -sI https://filamenthub.ru/embed/catalog   # 200, and NO "X-Frame-Options" header
```

Then, with the exact OrcaSlicer build or pull-request artifact being tested:

1. Build the package and copy `filamenthub_plugin.py` to
   `<isolated-data-dir>/orca_plugins/filamenthub/filamenthub_plugin.py`.
2. Launch the official PR artifact with that isolated data directory.
3. Open the **Plugins** dialog → **FilamentHub Catalog** → **Run**.
4. The tab opens the normal plugin toolbar and embedded catalog without a local
   socket. **Sign in** using the normal login, browse/search, and click
   **Import into OrcaSlicer** on a preset.
5. The preset is saved to the managed FilamentHub profile and synchronized. On the
   host API without `preset.bundles.reload_local`, restart OrcaSlicer before
   selecting a newly created preset; with it the preset is available at once.
6. In **Profile → Printers**, explicitly add one printer's configuration set to
   OrcaSlicer. Confirm that only FilamentHub-managed machine/process copies are
   created. They are selectable at once with `preset.bundles.reload_local`;
   otherwise restart OrcaSlicer before selecting them.

To side-load into any other build: create
`<data_dir>/orca_plugins/filamenthub/filamenthub_plugin.py` (one entry file per
folder) and restart.

---

## Plugin Hub alpha

Upload the pure-Python wheel plus the tested description/changelog. Plugin Hub
accepts release versions only in numeric `X.Y.Z` form, so alpha status belongs in
the listing text rather than a `-alpha` version suffix. Bump the numeric version
for every uploaded update.

---

## Alpha limitations

If the FilamentHub service is unreachable, OrcaSlicer and its local presets remain
available. The embedded HTTPS catalog loads through OrcaSlicer's WebView;
Python synchronization, reporting and printer operations remain subject to the
host's network permissions. Refusing a required declaration prevents the plugin
from loading.

| # | Gap | Impact | Workaround |
|---|---|---|---|
| 1 | **Hot reload needs the plugin preset API (OrcaSlicer 2.5.0-alpha+).** Older hosts have no `orca.host.preset.bundles.reload_local`. | On older builds, filament, machine, and process imports need an **app restart**. | Atomic writes below `data_dir/user/<active>/_local/filamenthub/`; only FilamentHub-managed copies are updated. On hosts with the API the plugin reloads the local bundle itself. |
| 2 | **The Pages bridge is injected into the host-provided plugin page and has no public caller allow-list.** | An unbound message reaching Python would have command authority. | Bind every command to a random per-tab value generated by Python; reject missing/stale bindings and require a different binding for the host-owned credential dialog. |
| 3 | **Dynamic printer addresses are not known at plugin registration.** Current hosts support origin grants for the two known FilamentHub servers; older hosts and targetless LAN events can still need runtime prompts. | A real local-printer operation can require a separate permission; the service grant does not cover the local network. | Keep LAN access within the normal host audit flow, start discovery from an explicit user action, and handle refusal without losing data. |
| 4 | **The Python `Preset` binding omits read-only `filament_id` and `setting_id`.** | A loaded managed material cannot be mapped to Bambu's exact material command from the public object alone. | Walk only the host-selected backing-file inheritance chain and block when it cannot be resolved. Ask upstream to expose both fields as read-only properties. |

These limitations are disclosed in the alpha listing. Gap #1
(restart-to-see-import on builds without the preset API) remains the main user-visible one.

---

## Files

- `filamenthub_plugin.py` — the dependency-free plugin runtime.
- `filamenthub_locales/` — bundled bootstrap and local-dialog translations with English fallback.
- `build_package.py` — deterministic package/metadata/checksum builder.
- `validate_locales.py` / `TRANSLATING.md` — catalog validation and community workflow.
- `tests/test_filamenthub_plugin.py` — package, origin, filesystem and payload tests.
- `README.md` — this file.
- Frontend embed support: `frontend/src/utils/pluginBridge.ts`,
  `frontend/src/App.tsx`, `frontend/src/pages/CatalogPage.tsx`,
  `frontend/src/components/Layout.tsx`.
