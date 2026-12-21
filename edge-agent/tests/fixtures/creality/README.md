# Creality fixtures

`status_idle_k1c.json` is the first message a K1C 2025 with a CFS sent over its
status channel on 2026-11-22, with the host name replaced.
`printing_k1c_2025.json` is what the same printer sent while printing on
2026-11-25: its status, the changes that followed and the start of its
`boxsInfo`; the file's `about` says what was replaced and where the capture
was cut. Both are FilamentHub's own captures.

`boxsinfo_selected.json` and `boxsinfo_by_state.json` are written by hand to
the `boxsInfo` schema documented in OrcaSlicer's `CrealityPrintAgent.cpp`
(verified there on a K2 Combo); no printer produced them.
`status_printing.json` is an older hand-written status.
