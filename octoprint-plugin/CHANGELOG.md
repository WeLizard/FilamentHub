# FilamentHub Bridge for OctoPrint — changelog

Newest first. The top entry is used for GitHub release notes.

## 0.1.6
- Copying a G-code file to the printer’s memory card no longer looks like a print in progress or affects filament usage.
- Recover access to a selected printer connection with a FilamentHub recovery code. The existing tool-to-slot routing and queued usage stay with that connection.
- A print started from the printer's own memory card is no longer reported as a print that used no filament: FilamentHub shows that its usage could not be counted and why.
- A print counted only in part, or not at all, says why: a tool that feeds no FilamentHub slot, a slot without a spool, or no filament passing through OctoPrint. Such a print no longer looks counted in full.
- Filament printed from a slot without a spool is reported with its length, so the spool can be named on FilamentHub afterwards. Requires the matching website update.
- A connection FilamentHub no longer knows can be unpaired in OctoPrint; the button used to fail and keep the old key.

## 0.1.5
- Finds Bridge updates inside OctoPrint and installs the exact owner-tested
  wheel while ignoring OrcaSlicer releases published from the same project.
- Reports GitHub connectivity, API, rate-limit and response failures through
  OctoPrint's Software Update error handling.
- Exposes the project, licence and privacy policy in OctoPrint and prepares the
  metadata required for listing the Bridge in the official Plugin Repository.

## 0.1.4
- Reports whether a selected slot came from a manual declaration or a G-code
  tool-routing command, without presenting either as a physical observation.
- Marks each usage checkpoint with a durable order and explicit assignment
  evidence so FilamentHub can present multi-spool job consumption faithfully.
- Removes a pending usage report only after FilamentHub explicitly accepts it,
  and continues delivering usage even when a printer snapshot or heartbeat
  temporarily fails.
- Remembers delivery delays and blocked reports across restarts, avoids repeated
  invalid requests, and exposes the size, age and state of the local backlog for
  diagnostics without discarding usage data.
- Preserves pending usage reports when reconnecting the Bridge and sends them
  only to their original printer connection. Reports with an unknown connection
  remain available for manual recovery, with a clear warning.
- Keeps delayed usage tied to the original spool assignment after a spool is
  replaced, including offline periods and interrupted delivery.
- Prevents changing the connection during an active print and retains local
  settings if a print starts while pairing is in progress.

## 0.1.3
- Lets users search for, assign, replace or remove the desired spool for any
  existing FilamentHub slot directly from the OctoPrint sidebar. Concurrent
  changes refresh the latest assignment instead of silently overwriting it.

## 0.1.2
- Separates the manually declared loaded slot from the last `Tn` command sent
  by OctoPrint, and no longer presents a G-code command as observed hardware
  state.
- Records long-print usage in durable, replay-safe checkpoints instead of
  waiting for the terminal event, while keeping per-command extrusion local.
- Checkpoints only the new usage at periodic intervals and on tool, selected
  slot, exact-spool and filament changes, pause, graceful disconnect or
  shutdown, and print completion, cancellation or failure.
- Coalesces unsent checkpoint deltas and seals each payload before its first
  network attempt, preventing a lost acknowledgement from changing a retried
  event under the same id.
- Treats OctoPrint's M600/M701/M702 signal as a filament change without
  claiming that a runout sensor confirmed an empty spool.

## 0.1.1
- Shows the Bridge's live FilamentHub slot and spool snapshot in the OctoPrint sidebar, including the active slot, material colour and remaining weight.
- Lets users choose `filamenthub.ru` or `filamenthub.club` while pairing and shows pairing failures directly in the connection form.
- Revokes the server-side Bridge credential before removing the local connection.
- Adds explicit manual and G-code tool routing modes, including arbitrary
  `Tn -> slot` mappings for virtual tools, MMU workflows, multiple extruders,
  IDEX and physical toolchanger printers.
- Keeps tool routing synchronized in both directions between OctoPrint and
  FilamentHub without changing the physical slot count, and rejects stale
  edits instead of silently overwriting a newer configuration.
- Preserves each tool's own absolute extrusion position and carries a standard
  tool selection made before a print into that print's usage accounting.
- Uses the intuitive `T0 -> slot #1`, `T1 -> slot #2` order by default and keeps
  arbitrary mappings behind an optional advanced control.
- Refuses to attribute an unmapped G-code tool to a fallback spool and surfaces
  the missing mapping in OctoPrint while the print is running.
- Moves connection controls into a connected-device summary and keeps empty
  slots in the full Bridge view instead of cluttering the sidebar.

## 0.1.0
- Connects OctoPrint to a FilamentHub material system without exposing OctoPrint to the public internet.
- Synchronizes assigned slots and spool identities, tracks measured extrusion and retries terminal usage reports until FilamentHub acknowledges them.
- Keeps the bridge token in OctoPrint's restricted plugin settings and supports explicit pairing and unpairing.
