# Bambu Lab status reports

`ha-bambulab_MOCK-P2S.json` and `ha-bambulab_MOCK-H2D.json` are status reports
of real printers, kept unchanged from the ha-bambulab project
(<https://github.com/greghesp/ha-bambulab>,
`custom_components/bambu_lab/pybambu/mock_data/`, commit
`bfac1151f0605c634562dff4c83f81ba07d45314`). The project's serial numbers
were already replaced there. They are used under the MIT licence of that
project, `LICENSE-ha-bambulab.txt`.

- P2S with one AMS 2 Pro, printing from slot 4; the external holder `255` is
  empty.
- H2D with two AMS and two nozzles: the global `tray_now` says slot 4, the
  left nozzle's own `snow` 259 says the second AMS's slot 4, which is the one
  feeding.

Each `*.expected.json` is what the plugin and FH Edge must make of the report,
checked by hand against the raw fields.

`report_printing.json` is an older sample written by hand.
