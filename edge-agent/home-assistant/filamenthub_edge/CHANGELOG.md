# Changelog

## 0.1.0

- Initial experimental Home Assistant package for one Edge node with multiple
  independent Moonraker/Happy Hare or direct-feed printer connections.
- Local pairing credentials, persistent per-printer queues and shared node identity.
- Flashforge printers over their LAN API and Bambu Lab printers over LAN MQTT, next to
  Klipper. Both are charged the slicer's estimate for the job.
- Printers on the open SDCP protocol (Elegoo Centauri Carbon) and the Elegoo Centauri
  Carbon 2 over Elegoo's MQTT interface: print state and CANVAS slots, read only. A print
  is charged after it ends, by the file the printer kept. Not yet confirmed on a printer.
- Anycubic Kobra 3, S1 and X in LAN mode: print state, ACE slots and usage by the length
  the printer counts. Not yet confirmed on a printer.
- Creality printers on stock firmware: print state, CFS slots and usage by the length
  the printer counts. Prusa printers over PrusaLink: print state and, on a single-nozzle
  printer without an MMU, the material and usage, charged after a print by the file the
  printer kept. Not yet confirmed on a printer.
- A printer followed by the OrcaSlicer plugin as well: Edge is the main counter, the
  plugin's count covers what Edge missed, and nothing is charged twice.
- The log says why a printer is not read, for example that it rejected the password.
- Transparent FilamentHub icon and logo, with app introduction, instructions and configuration
  labels in Russian, English and Chinese.
- Private Supervisor options, unprivileged runtime and graceful shutdown.
- Optional per-printer `auto_refresh` (off by default) updates Happy Hare pull
  assignments without Orca. Requires manual Klipper guard installation; printing,
  pause, unknown state and unverified connections block or defer changes.
- Durable latest target and observed acknowledgement, with refresh status and reasons.
- No inbound port, host networking or Supervisor API access. No arbitrary cloud commands.
