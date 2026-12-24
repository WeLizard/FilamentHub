"""A print counted by FH Edge and by the OrcaSlicer plugin loses and doubles nothing.

One gram a minute is printed in every scenario, so a stretch of the print, its
time and its weight are the same number.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import PhysicalPrinterConnector
from app.models.preset_usage_event import PresetUsageEvent
from app.models.print_job import PrintJob
from app.models.printer_bridge_observation import PhysicalPrinterStatusObservation
from app.models.printer_usage_waiting import PrinterUsageWaiting
from app.models.user import User
from app.models.user_spool import UserSpool, UserSpoolState
from app.services import printer_bridge_usage_service
from app.services.printer_bridge_usage_service import (
    charge_waiting_print,
    due_waiting_prints,
    sweep_waiting_usage,
)

BRIDGE = "/api/v1/printer-bridge"
FILE = "benchy.gcode"
EDGE, PLUGIN = "edge_agent", "orca_plugin_lan"


class Printer:
    """A printer card with one loaded slot and the helpers that follow it."""

    def __init__(self, client, db):
        self.client, self.db = client, db
        # Every print below ended a while ago, so its minutes are in the past.
        self.zero = datetime.now(timezone.utc) - timedelta(hours=6)

    async def create(self, user):
        created = await self.client.post("/api/v1/physical-printers", json={"name": "P2S"})
        self.id = created.json()["id"]
        fed = await self.client.post(
            f"/api/v1/physical-printers/{self.id}/material-systems",
            json={"name": "AMS", "kind": "mmu", "provider": "bambu", "slot_count": 1},
        )
        self.system = fed.json()["material_systems"][0]
        self.spool = UserSpool(
            user_id=user.id, initial_weight_g=1000, used_weight_g=0,
            state=UserSpoolState.shelf, source="manual",
        )
        self.db.add(self.spool)
        await self.db.commit()
        slot = self.system["slots"][0]
        assigned = await self.client.patch(
            f"/api/v1/physical-printers/{self.id}/material-slots/{slot['id']}",
            json={"expected_revision": slot["assignment_revision"],
                  "expected_spool_id": None, "spool_id": self.spool.id},
        )
        assert assigned.status_code == 200, assigned.text
        return self

    async def helper(self, transport, name="one"):
        return await Helper(self, transport, name).pair()

    async def used(self):
        await self.db.refresh(self.spool)
        return round(self.spool.used_weight_g, 3)

    async def settle(self):
        """One round of the background sweeper; the number of prints it took."""
        due = await due_waiting_prints(self.db, now=datetime.now(timezone.utc))
        for connector_id, job_id in due:
            await charge_waiting_print(self.db, connector_id, job_id)
        return len(due)

    async def prints(self):
        return (await self.db.scalars(
            select(PrintJob).where(PrintJob.physical_printer_id == self.id).order_by(PrintJob.id)
            .execution_options(populate_existing=True)
        )).all()

    async def used_by_print(self):
        return [
            round(await self.db.scalar(
                select(func.coalesce(func.sum(PresetUsageEvent.delta_weight_g), 0.0))
                .where(PresetUsageEvent.print_job_id == job.id)
            ), 3)
            for job in await self.prints()
        ]

    async def reports_grow_old(self):
        """The time a kept report is given has passed."""
        await self.db.execute(update(PrinterUsageWaiting).values(
            received_at=datetime.now(timezone.utc) - timedelta(minutes=7)
        ))
        await self.db.commit()


class Helper:
    def __init__(self, printer, transport, name):
        self.printer, self.transport = printer, transport
        self.source = f"{transport}-{name}-source"
        self.sequence = 0
        self.segments = {}
        self.clock = timedelta()
        self.positioned = True

    @property
    def _identity(self):
        return {"material_system_id": self.printer.system["id"], "provider": "bambu",
                "transport": self.transport, "source_instance_id": self.source}

    async def pair(self):
        client, printer = self.printer.client, self.printer
        code = await client.post(
            f"{BRIDGE}/connections/{printer.id}/{printer.system['id']}/pairing-code",
            params={"transport": self.transport},
        )
        body = {"pairing_code": code.json()["pairing_code"], "provider": "bambu",
                "transport": self.transport, "source_instance_id": self.source,
                "plugin_version": "0.3.7", "capabilities": ["read", "consumption"]}
        if self.transport == EDGE:
            body["node_instance_id"] = "handover-edge-node-01"
        paired = await client.post(f"{BRIDGE}/pair", json=body)
        assert paired.status_code == 200, paired.text
        self.headers = {"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]}
        self.connector = await printer.db.scalar(select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.source_instance_id == self.source,
        ))
        await self.is_in_touch()
        await self.route()
        return self

    async def is_in_touch(self):
        beat = await self.printer.client.post(
            f"{BRIDGE}/heartbeat", headers=self.headers,
            json={**self._identity, "observed_at": datetime.now(timezone.utc).isoformat()},
        )
        assert beat.status_code == 200, beat.text

    async def route(self):
        """Read the slots; remembers the proof and says which of the two it was."""
        desired = await self.printer.client.get(f"{BRIDGE}/snapshot", headers=self.headers)
        assert desired.status_code == 200, desired.text
        slot = desired.json()["slots"][0]
        assert not (slot["usage_route_proof"] and slot["standby_route_proof"])
        self.proof = slot["usage_route_proof"] or slot["standby_route_proof"]
        return "counts" if slot["usage_route_proof"] else (
            "waits" if slot["standby_route_proof"] else "none"
        )

    async def sees(self, state, file=FILE):
        reported = await self.printer.client.post(
            f"{BRIDGE}/snapshot", headers=self.headers,
            json={**self._identity, "observed_at": datetime.now(timezone.utc).isoformat(),
                  "printer": {"state": state, "job_name": file}},
        )
        assert reported.status_code == 200, reported.text

    async def falls_silent(self):
        past = datetime.now(timezone.utc) - timedelta(minutes=7)
        db = self.printer.db
        await db.execute(update(PhysicalPrinterConnector)
                         .where(PhysicalPrinterConnector.id == self.connector.id)
                         .values(last_seen_at=past))
        await db.execute(update(PhysicalPrinterStatusObservation)
                         .where(PhysicalPrinterStatusObservation.connector_id == self.connector.id)
                         .values(received_at=past))
        await db.commit()

    def _at(self, minute):
        return (self.printer.zero + timedelta(minutes=minute) + self.clock).isoformat()

    async def reports(self, begin, end, *, job="job-1", origin=0, outcome=None,
                      since=None, seen_until=None, axis="print_mm", scale=1.0, skipped=(),
                      sent_at=False):
        """What was printed from minute ``begin`` to ``end`` of a print begun at ``origin``."""
        self.sequence += 1
        segment = self.segments[job] = self.segments.get(job, 0) + 1
        item = {"slot_index": 0, "spool_id": self.printer.spool.id,
                "used_weight_g": end - begin, "usage_route_proof": self.proof}
        if self.positioned:
            item |= {"usage_started_at": self._at(origin + begin),
                     "usage_ended_at": self._at(origin + end), "position_axis": axis,
                     "position_from": begin * scale, "position_to": end * scale}
        event = {
            "contract_version": 2, "event_id": f"{self.transport}:{job}:{segment}",
            "job_id": job, "file_name": FILE, "segment_sequence": segment,
            "event_type": "terminal" if outcome else "checkpoint",
            "started_at": self._at(origin if since is None else since),
            "observed_at": self._at(origin + (seen_until or end)),
            "items": [item] if end > begin else [],
            **({"outcome": outcome} if outcome else {}),
            **({"skipped": list(skipped)} if skipped else {}),
        }
        body = {**self._identity, "sequence": self.sequence, "events": [event]}
        if self.positioned or sent_at:
            body["sent_at"] = (datetime.now(timezone.utc) + self.clock).isoformat()
        sent = await self.printer.client.post(
            f"{BRIDGE}/usage-batches", headers=self.headers, json=body
        )
        assert sent.status_code == 200, sent.text
        return round(sent.json()["events"][0]["consumed_weight_g"], 3)


@pytest.fixture
async def printer(auth_client, auth_user, db_session):
    # As in the app: what was set and not flushed is lost to a later read.
    db_session.autoflush = False
    return await Printer(auth_client, db_session).create(auth_user)


async def test_edge_lost_in_mid_print_and_back_loses_and_doubles_nothing(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    assert (await edge.route(), await plugin.route()) == ("counts", "waits")
    await edge.sees("printing")
    for begin in range(0, 20, 5):
        assert await edge.reports(begin, begin + 5) == 5
    # The plugin cuts the same print in other places.
    for begin, end in ((0, 4), (4, 9), (9, 14), (14, 19)):
        assert await plugin.reports(begin, end) == 0
    assert await printer.settle() == 0
    assert await printer.used() == 20

    # Edge is lost at minute 23: what it measured since 20 stays with it.
    await edge.falls_silent()
    await plugin.route()
    assert await plugin.reports(19, 24) == 4
    assert await plugin.reports(24, 41) == 17
    await printer.settle()
    assert await printer.used() == 41

    # It is back at 40 and tells about the time it was away, too.
    await edge.sees("printing")
    assert (await edge.route(), await plugin.route()) == ("counts", "waits")
    assert await edge.reports(20, 23) == 0
    assert await edge.reports(23, 43) == 2
    assert await plugin.reports(41, 60, outcome="completed") == 0
    assert await edge.reports(43, 60, outcome="completed") == 17
    assert await printer.used() == 60

    await edge.sees("idle", None)
    await printer.reports_grow_old()
    await printer.settle()
    assert await printer.used() == 60
    assert not (await printer.db.scalars(select(PrinterUsageWaiting))).all()
    jobs = await printer.prints()
    assert [(job.file_name_snapshot, job.status.value) for job in jobs] == [(FILE, "completed")]


async def test_orcaslicer_closed_before_edge_counted_as_lost(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    await edge.sees("printing")
    await edge.reports(0, 20)
    await plugin.reports(0, 19)
    # Edge is gone; the plugin reports once more and OrcaSlicer is closed.
    await plugin.reports(19, 25)
    assert await printer.settle() == 0
    await edge.falls_silent()
    assert await printer.settle() == 1
    assert await printer.used() == 25


async def test_edge_started_in_mid_print_takes_over_with_its_first_report(printer):
    plugin = await printer.helper(PLUGIN)
    assert await plugin.route() == "counts"
    assert await plugin.reports(0, 10) == 10
    edge = await printer.helper(EDGE)
    # Until it has reported a print, nothing says that it can.
    assert (await edge.route(), await plugin.route()) == ("waits", "counts")
    await edge.sees("printing")
    # Edge knows the print from minute 13 on; 10 to 13 only the plugin has.
    assert await edge.reports(13, 30, job="edge-1", since=13) == 17
    assert (await edge.route(), await plugin.route()) == ("counts", "waits")
    assert await plugin.reports(10, 15) == 0
    assert await plugin.reports(15, 40, outcome="completed") == 0
    assert await edge.reports(30, 40, job="edge-1", since=13, outcome="completed") == 10
    assert await printer.used() == 37
    # Edge is on the next print: the reports about this one can be settled.
    await edge.sees("printing", "next.gcode")
    assert await printer.settle() == 0
    await printer.reports_grow_old()
    assert await printer.settle() == 1
    assert await printer.used() == 40
    jobs = await printer.prints()
    assert len(jobs) == 1 and jobs[0].status.value == "completed"


async def test_a_print_edge_cannot_see_is_charged_from_the_plugin(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    assert await edge.route() == "counts"
    # Edge is in touch with FilamentHub and not with the printer.
    assert await plugin.reports(0, 30, outcome="completed") == 0
    assert await printer.settle() == 0
    await printer.reports_grow_old()
    assert await printer.settle() == 1
    assert await printer.used() == 30
    assert [job.status.value for job in await printer.prints()] == ["completed"]


async def test_reports_wait_while_edge_is_still_on_the_print(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    await edge.sees("paused")
    await plugin.reports(0, 30)
    await printer.reports_grow_old()
    assert await printer.settle() == 0
    await edge.sees("completed")
    assert await printer.settle() == 1
    assert await printer.used() == 30


@pytest.mark.parametrize("wrong_by", [timedelta(hours=-3), timedelta(minutes=40)])
async def test_a_wrong_clock_does_not_double_a_print(printer, wrong_by):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    edge.clock = wrong_by
    assert await edge.reports(0, 30, outcome="completed") == 30
    await plugin.reports(0, 30, outcome="completed")
    await printer.reports_grow_old()
    await printer.settle()
    assert await printer.used() == 30
    assert len(await printer.prints()) == 1


@pytest.mark.parametrize("pause", [5, 1])
async def test_the_same_file_printed_again_is_another_print(printer, pause):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    await edge.reports(0, 30, job="edge-1", outcome="completed")
    await plugin.reports(0, 30, job="plugin-1", outcome="completed")
    await edge.falls_silent()
    # Edge missed the second one, begun right after the first had ended.
    for begin in range(0, 25, 5):
        await plugin.reports(begin, begin + 5, job="plugin-2", origin=30 + pause)
    await plugin.reports(25, 30, job="plugin-2", origin=30 + pause, outcome="completed")
    await printer.settle()
    assert await printer.used() == 60
    assert len(await printer.prints()) == 2


async def test_helpers_that_measure_differently_are_compared_by_time(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    await edge.reports(0, 20)
    await plugin.reports(0, 40, axis="print_share", scale=1 / 40, outcome="completed")
    await edge.falls_silent()
    await printer.settle()
    assert await printer.used() == 40
    assert len(await printer.prints()) == 1


async def test_a_helper_that_says_no_places_counts_as_it_did(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    plugin.positioned = False
    await edge.reports(0, 20)
    assert await plugin.reports(0, 20) == 0
    assert not (await printer.db.scalars(select(PrinterUsageWaiting))).all()
    await edge.falls_silent()
    assert await plugin.route() == "counts"
    assert await plugin.reports(0, 10, job="job-2", origin=40) == 10
    assert await printer.used() == 30


async def test_edge_leaves_the_count_to_a_plugin_that_says_no_places(printer):
    plugin = await printer.helper(PLUGIN)
    plugin.positioned = False
    assert await plugin.reports(0, 10) == 10
    # The released plugin stops counting without the right, and what it had
    # already written down could not be told from what Edge reports.
    edge = await printer.helper(EDGE)
    assert await edge.reports(0, 15) == 0
    assert (await edge.route(), await plugin.route()) == ("waits", "counts")
    assert await plugin.reports(10, 20) == 10
    await plugin.falls_silent()
    assert await edge.route() == "counts"
    assert await edge.reports(15, 40, outcome="completed") == 20
    await printer.settle()
    assert await printer.used() == 40


async def test_what_was_written_down_before_an_update_is_counted_whole(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    plugin.positioned = False
    # Without the right the released plugin reports nothing.
    assert await edge.reports(0, 10) == 10
    await edge.falls_silent()
    assert await plugin.route() == "counts"
    # Updated in mid-print: the batch says when it was sent, its event does not
    # say when these ten minutes were, only when the whole print began.
    assert await plugin.reports(10, 20, sent_at=True) == 10
    plugin.positioned = True
    assert await plugin.reports(20, 30, outcome="completed") == 10
    assert await printer.used() == 30


async def test_a_late_report_goes_to_its_own_run_of_the_file(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    # Edge missed the last ten minutes of the first run, not that it ended.
    await edge.reports(0, 20, job="edge-1", seen_until=30, outcome="completed")
    await edge.reports(0, 30, job="edge-2", origin=31, outcome="completed")
    await plugin.reports(0, 20, job="plugin-1")
    await plugin.reports(20, 30, job="plugin-1", outcome="completed")
    await plugin.reports(0, 30, job="plugin-2", origin=31, outcome="completed")
    await edge.falls_silent()
    await printer.settle()
    assert await printer.used_by_print() == [30, 30]


async def test_a_shared_spool_is_charged_after_it_was_taken_out(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    db = printer.db
    # Another member's spool sits in the slot: no proof is issued for it.
    member = User(email="member@example.com", username="member", password_hash="x")
    db.add(member)
    await db.flush()
    lent = UserSpool(user_id=member.id, initial_weight_g=1000, used_weight_g=0,
                     state=UserSpoolState.shelf, source="manual")
    db.add(lent)
    await db.flush()
    slot = MaterialSlotAssignment.material_slot_id == printer.system["slots"][0]["id"]
    await db.execute(update(MaterialSlotAssignment).where(slot).values(spool_id=lent.id))
    await db.commit()
    own, printer.spool = printer.spool, lent
    assert await plugin.route() == "none" and plugin.proof is None
    await edge.sees("printing")
    assert await plugin.reports(0, 10) == 0

    await db.execute(update(MaterialSlotAssignment).where(slot).values(spool_id=own.id))
    await db.commit()
    # This one names a spool that is not in the slot any more.
    await plugin.reports(10, 15)
    await edge.falls_silent()
    await printer.settle()
    assert await printer.used() == 10
    assert not (await db.scalars(select(PrinterUsageWaiting))).all()


async def test_a_print_that_cannot_be_charged_does_not_hold_up_the_others(printer, monkeypatch):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    await plugin.reports(0, 10, job="broken")
    await plugin.reports(0, 10, job="sound", origin=60)
    await edge.falls_silent()
    charge = printer_bridge_usage_service.charge_waiting_print

    async def failing(db, connector_id, job_id):
        if job_id == "broken":
            raise RuntimeError("the database went away")
        return await charge(db, connector_id, job_id)

    monkeypatch.setattr(printer_bridge_usage_service, "charge_waiting_print", failing)
    sessions = async_sessionmaker(printer.db.bind, expire_on_commit=False, autoflush=False)
    assert await sweep_waiting_usage(sessions) == 2
    assert await printer.used() == 10
    assert await sweep_waiting_usage(sessions) == 0
    # It is kept, and tried again when an hour has passed.
    monkeypatch.undo()
    await printer.db.execute(update(PrinterUsageWaiting).values(
        retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)
    ))
    await printer.db.commit()
    assert await sweep_waiting_usage(sessions) == 1
    assert await printer.used() == 20


async def test_a_second_orcaslicer_stands_in_for_the_first(printer):
    first, second = await printer.helper(PLUGIN), await printer.helper(PLUGIN, "two")
    assert (await first.route(), await second.route()) == ("counts", "waits")
    await first.reports(0, 10)
    await second.reports(0, 20)
    await first.falls_silent()
    await printer.settle()
    assert await printer.used() == 20
    # Neither is the permanent one: the first does not take the right back.
    assert (await second.route(), await first.route()) == ("counts", "waits")


async def test_the_reason_a_print_was_not_counted_goes_when_the_other_one_counted_it(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    await edge.reports(0, 0, seen_until=30, outcome="completed", skipped=[{"reason": "unknown"}])
    job = (await printer.prints())[0]
    url = f"/api/v1/print-jobs/{job.id}"
    assert (await printer.client.get(url)).json()["usage_issues"]
    await plugin.reports(0, 30, outcome="completed")
    await printer.reports_grow_old()
    await printer.settle()
    assert await printer.used() == 30
    assert len(await printer.prints()) == 1
    assert not (await printer.client.get(url)).json()["usage_issues"]


async def test_the_same_kept_report_is_kept_and_charged_once(printer):
    await printer.helper(EDGE)
    plugin = await printer.helper(PLUGIN)
    await plugin.reports(0, 10)
    plugin.segments.clear()  # the books were restored from a backup
    await plugin.reports(0, 10)
    assert len((await printer.db.scalars(select(PrinterUsageWaiting))).all()) == 1
    await printer.reports_grow_old()
    await printer.settle()
    plugin.segments.clear()
    await plugin.reports(0, 10)
    await printer.reports_grow_old()
    await printer.settle()
    assert await printer.used() == 10


async def _charge(printer, job, weight, *, reason="slot_without_spool", slot=0, key="web-charge-1"):
    return await printer.client.post(
        f"/api/v1/print-jobs/{job.id}/charges",
        json={"idempotency_key": key, "reason": reason, "slot_index": slot,
              "spool_id": printer.spool.id, "weight_g": weight},
    )


async def test_a_late_report_does_not_repeat_what_the_owner_charged(printer):
    edge, plugin = await printer.helper(EDGE), await printer.helper(PLUGIN)
    missed = {"reason": "slot_without_spool", "slot_index": 0, "used_weight_g": 30}
    await edge.reports(0, 0, seen_until=30, outcome="completed", skipped=[missed])
    job = (await printer.prints())[0]
    # The plugin has the same print; its report is kept while Edge may still count it.
    await plugin.reports(0, 30, outcome="completed")
    charged = await _charge(printer, job, 30)
    assert charged.status_code == 200, charged.text
    assert charged.json()["job"]["usage_issues"] == []

    await printer.reports_grow_old()
    await printer.settle()
    assert await printer.used() == 30
    assert await printer.used_by_print() == [30]

    # Undone, the print asks for its spool again.
    history = await printer.client.get(f"/api/v1/spools/{printer.spool.id}/usage")
    event = history.json()[0]
    undone = await printer.client.post(
        f"/api/v1/spools/{printer.spool.id}/usage/{event['id']}/revert"
    )
    assert undone.status_code == 200, undone.text
    assert await printer.used() == 0
    reopened = (await printer.client.get(f"/api/v1/print-jobs/{job.id}")).json()
    assert [issue["used_weight_g"] for issue in reopened["usage_issues"]] == [30]
    assert reopened["materials"] == []


async def test_uncharged_filament_is_charged_once_and_only_where_it_was(printer):
    edge = await printer.helper(EDGE)
    missed = {"reason": "slot_without_spool", "slot_index": 0, "used_weight_g": 30}
    await edge.reports(0, 0, seen_until=30, outcome="completed", skipped=[missed])
    job = (await printer.prints())[0]

    first = await _charge(printer, job, 30)
    assert (await _charge(printer, job, 30)).json() == first.json()
    assert (await _charge(printer, job, 31)).status_code == 409
    second_tab = await _charge(printer, job, 30, key="web-charge-2")
    assert second_tab.json()["detail"]["code"] == "ERR_PRINT_JOB_USAGE_ANSWERED"
    assert await printer.used() == 30


async def test_a_spool_weighed_after_the_print_is_not_charged_again(printer):
    edge = await printer.helper(EDGE)
    missed = {"reason": "slot_without_spool", "slot_index": 0, "used_weight_g": 30}
    await edge.reports(0, 0, seen_until=30, outcome="completed", skipped=[missed])
    job = (await printer.prints())[0]
    weighed = await printer.client.patch(
        f"/api/v1/spools/{printer.spool.id}", json={"used_weight_g": 200}
    )
    assert weighed.status_code == 200, weighed.text

    options = await printer.client.get(
        f"/api/v1/print-jobs/{job.id}/charge-options",
        params={"reason": "slot_without_spool", "slot_index": 0},
    )
    assert options.json()["items"][0]["share_to_deduct"] == 0
    charged = (await _charge(printer, job, 30)).json()
    assert charged["deducted_weight_g"] == 0
    assert charged["job"]["confirmed_consumption_g"] == 30
    assert await printer.used() == 200


async def test_what_does_not_fit_on_one_spool_is_offered_to_another(printer, auth_user):
    edge = await printer.helper(EDGE)
    missed = {"reason": "slot_without_spool", "slot_index": 0, "used_weight_g": 30}
    await edge.reports(0, 0, seen_until=30, outcome="completed", skipped=[missed])
    job = (await printer.prints())[0]
    almost_empty = printer.spool
    almost_empty.used_weight_g = 990
    fresh = UserSpool(user_id=auth_user.id, initial_weight_g=1000, used_weight_g=0,
                      state=UserSpoolState.shelf, source="manual")
    printer.db.add(fresh)
    await printer.db.commit()

    lacking = (await _charge(printer, job, 30)).json()["job"]["usage_issues"]
    assert [(issue["reason"], issue["used_weight_g"]) for issue in lacking] == [("spool_empty", 20)]
    first_event = (
        await printer.client.get(f"/api/v1/spools/{almost_empty.id}/usage")
    ).json()[0]["id"]
    printer.spool = fresh
    rest = await _charge(printer, job, 20, reason="spool_empty", key="web-charge-2")
    assert rest.json()["job"]["usage_issues"] == []
    assert rest.json()["job"]["confirmed_consumption_g"] == 30
    # The first alone would put all 30 g on offer while 20 g stay charged.
    refused = await printer.client.post(
        f"/api/v1/spools/{almost_empty.id}/usage/{first_event}/revert"
    )
    assert refused.json()["detail"]["code"] == "ERR_USAGE_EVENT_REVERT_LATER_FIRST"
