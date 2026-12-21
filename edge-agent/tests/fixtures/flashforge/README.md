# Flashforge answers

`detail_printing.json` and `usage_scenario.json` are written by hand from the
printer's documented fields; `detail_printing.expected.json` is what both the
plugin and Edge must read from the first.

`creator5_detail_printing.json` is a real `POST /detail` answer of a Creator 5
(`pid` 40, firmware 2.0.0, LAN only) at the start of a print, four nozzles
heating. Its author calls it a real reply: favo3d_vigia
(<https://github.com/fisromildojr/favo3d_vigia>, `tests/captures/creator5_api.json`,
2026-11-27), AGPL-3.0, the licence of this repository too. The address, MAC,
file name and the host part of the camera and thumbnail links were replaced
with `<removed>`; nothing else was changed. It shows what no hand-written
answer had: this model reports `estimatedRightLen` 0, so the length of the job
is unknown from start to end.
