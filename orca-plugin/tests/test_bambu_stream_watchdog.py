"""A live MQTT transport must not hide a stopped Bambu telemetry stream."""

import json
import time
from types import SimpleNamespace

import pytest

from .filamenthub_plugin_test_support import (
    _BambuMqttSocket,
    _bambu_mqtt_packet,
    _bambu_mqtt_report,
)


class _Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


class _ScheduledSocket(_BambuMqttSocket):
    def __init__(self, plugin, clock, events):
        super().__init__([
            _bambu_mqtt_packet(plugin, 0x20, b"\x00\x00"),
            _bambu_mqtt_packet(plugin, 0x90, b"\x00\x01\x00"),
        ])
        self.clock = clock
        self.events = list(events)

    def pending(self):
        return len(self._incoming)

    def poll(self, readable, writable, exceptional, timeout):
        assert readable == [self]
        assert not writable and not exceptional
        until = self.clock.now + timeout
        if self.events and self.events[0][0] <= until:
            when, packet = self.events.pop(0)
            self.clock.now = max(self.clock.now, when)
            self._incoming.extend(packet)
        else:
            self.clock.now = until
        # A regression should fail quickly instead of hanging this test.
        assert self.clock.now < 600, "silent MQTT socket was never retired"
        return ([self] if self.pending() else [], [], [])


def _read_stream(plugin, monkeypatch, events):
    clock = _Clock()
    sock = _ScheduledSocket(plugin, clock, events)
    observed = []
    monkeypatch.setattr(plugin, "time", clock)
    monkeypatch.setattr(plugin, "select", SimpleNamespace(select=sock.poll))
    monkeypatch.setattr(plugin, "_open_bambu_mqtt", lambda *_args: sock)
    with pytest.raises(TimeoutError, match="Bambu MQTT status timed out") as raised:
        plugin.read_bambu_lan_snapshot(
            {"host": "printer.local", "access_code": "local-secret", "serial": "SERIAL-42"},
            timeout=3600,
            on_report=lambda serial, report: observed.append((clock.now, serial, report)),
        )
    assert raised.value.fh_bambu_stage == "report"
    assert sock.closed is True
    assert sock.sent[-1] == b"\xE0\x00"
    return clock, sock, observed


@pytest.mark.parametrize("initial_report", [False, True], ids=["never-started", "stopped"])
@pytest.mark.parametrize("ping_responses", [False, True], ids=["silent", "pinging"])
def test_stream_retires_live_socket_without_reports(
    plugin_module, monkeypatch, initial_report, ping_responses,
):
    plugin = plugin_module
    events = []
    if initial_report:
        events.append((0, _bambu_mqtt_report(
            plugin, "SERIAL-42", b'{"print":{"gcode_state":"IDLE","nozzle_temper":24}}',
        )))
    if ping_responses:
        events.extend((at, _bambu_mqtt_packet(plugin, 0xD0)) for at in (10, 25, 40, 55))

    clock, sock, observed = _read_stream(plugin, monkeypatch, events)

    assert len(observed) == int(initial_report)
    assert plugin.BAMBU_REPORT_STALE_SECONDS <= clock.now <= plugin.BAMBU_REPORT_STALE_SECONDS + 2
    assert b"\xC0\x00" in sock.sent


def test_stream_deltas_extend_deadline_but_other_packets_do_not(plugin_module, monkeypatch):
    plugin = plugin_module
    reports = [
        (1, {"gcode_state": "RUNNING", "nozzle_temper": 210}),
        (50, {"nozzle_temper": 211}),
        (100, {"ams": {"tray_now": "1"}}),
        (140, {"mc_percent": 70}),
    ]
    events = [(at, _bambu_mqtt_report(
        plugin, "SERIAL-42", json.dumps({"print": report}).encode(),
    )) for at, report in reports]
    events.extend([
        (160, _bambu_mqtt_packet(plugin, 0xD0)),
        (180, _bambu_mqtt_report(plugin, "OTHER-PRINTER", b'{"print":{"mc_percent":80}}')),
        (190, _bambu_mqtt_report(plugin, "SERIAL-42", b'{"info":{"command":"get_version"}}')),
        (195, _bambu_mqtt_packet(plugin, 0xD0)),
        (196, _bambu_mqtt_report(plugin, "SERIAL-42", b'{"print":{}}')),
        (197, _bambu_mqtt_report(
            plugin, "SERIAL-42", b'{"print":{"command":"ams_filament_setting","result":"success"}}',
        )),
    ])

    clock, _, observed = _read_stream(plugin, monkeypatch, events)

    assert observed == [(at, "SERIAL-42", report) for at, report in reports]
    expires = reports[-1][0] + plugin.BAMBU_REPORT_STALE_SECONDS
    assert expires <= clock.now <= expires + 2
