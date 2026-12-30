"""Deliver explicitly authorized groups and collect existing receipts independently."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from time import monotonic, sleep
from uuid import uuid4

from alpha_research.domain.simulation_limits import simulation_slots
from alpha_research.domain.task_execution import TaskStorageError


def deliver_in_slots(jobs, deliver, slots):
    """Pull a job only when a slot is available. Drain started calls on any failure."""
    slots = simulation_slots(slots)
    if slots == 1:
        return {key: deliver(*args) for key, args in jobs}
    results, pending = {}, {}
    with ThreadPoolExecutor(max_workers=slots) as pool:
        source = iter(jobs)
        exhausted = False
        while pending or not exhausted:
            while not exhausted and len(pending) < slots:
                job = next(source, None)
                if job is None:
                    exhausted = True
                    break
                key, args = job
                pending[pool.submit(deliver, *args)] = key
            if pending:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    results[pending.pop(future)] = future.result()
    return results


class SimulationSubmission:
    """Only complete research launches can create a group or start its first attempt."""

    def __init__(self, groups, *, check_stop, collect):
        self._groups = groups
        self._check_stop = check_stop
        self._collect = collect

    def deliver_groups(self, grant, batch, planned, *, slots):
        """Reconcile outstanding attempts before advancing the producer. Keep the plan order."""
        original = {}
        recovered = {}
        for key in batch["groups"]:
            self._check_stop()
            packet = self._groups.read(grant.research_id, key)
            if (packet["group_key"], packet["research_id"], packet["batch_id"]) != (
                    key, grant.research_id, batch["batch_id"]):
                raise TaskStorageError("GROUP_SCOPE_MISMATCH")
            if packet.get("abandoned"):
                raise TaskStorageError("BATCH_ABANDONED")
            if packet["attempt_id"] is None:
                original[key] = packet
            else:
                recovered[key] = self._collect(grant, key)

        def deliver(settings, group, unsent):
            key = group["key"]
            if unsent is not None:
                self.resume_unsent(grant, batch, unsent)
                return self._collect(grant, key)
            return self.simulate(grant, batch, settings, group["variants"], group_key=key)

        packets = {}

        def jobs():
            for settings, group in planned:
                key = group["key"]
                if key in packets:
                    raise TaskStorageError("UNEXPECTED_GROUP")
                packets[key] = recovered.pop(key, None)
                if packets[key] is None:
                    yield key, (settings, group, original.pop(key, None))

        packets.update(deliver_in_slots(jobs(), deliver, slots))
        if original or recovered:
            raise TaskStorageError("UNEXPECTED_GROUP")
        if any((packet["research_id"], packet["batch_id"], packet["group_key"]) !=
               (grant.research_id, batch["batch_id"], key) for key, packet in packets.items()):
            raise TaskStorageError("GROUP_SCOPE_MISMATCH")
        return list(packets.values())

    def simulate(self, grant, batch, settings, variants, *, group_key=None, branch_id=None, diagnostic=False):
        key = group_key if group_key is not None else uuid4().hex
        self.submit_new(grant, batch, group_key=key, settings=settings, variants=variants,
                        branch_id=branch_id, diagnostic=diagnostic)
        return self._collect(grant, key)

    def submit_new(self, grant, batch, *, group_key, settings, variants, branch_id=None, diagnostic=False):
        self._check_stop()
        packet = self._groups.publish(grant, batch, group_key=group_key, settings=settings,
                                      variants=variants, branch_id=branch_id, diagnostic=diagnostic)
        if not packet["new_publication"]:
            return self._groups.read(grant.research_id, group_key)
        prepared = self._groups.prepare(grant, batch, packet)
        return self._charge_and_send(grant, batch, prepared)

    def resume_unsent(self, grant, batch, packet):
        """Continue the original group only under an authorized production dispatch."""
        if (packet["research_id"], packet["batch_id"]) != (grant.research_id, batch["batch_id"]):
            raise TaskStorageError("GROUP_SCOPE_MISMATCH")
        if packet["attempt_id"] is not None or packet["status"] not in ("PUBLISHED", "PREPARED"):
            return packet
        self._check_stop()
        if packet["status"] == "PUBLISHED":
            packet = self._groups.prepare(grant, batch, packet)
        return self._charge_and_send(grant, batch, packet)

    def _charge_and_send(self, grant, batch, prepared):
        charged = self._groups.charge(grant, batch, prepared)
        if charged["charged_at"] and charged["attempt_id"] is None:
            return self._groups.submit(grant, charged)
        return charged


class SimulationResults:
    """Observe a known attempt and complete the authorized tag step, never submit."""

    def __init__(self, *, read, context, reconcile, verify_tags, check_stop, wait_seconds):
        self.read = read
        self.context = context
        self._reconcile = reconcile
        self._verify_tags = verify_tags
        self._check_stop = check_stop
        self._wait_seconds = wait_seconds

    def complete_group(self, grant, group_key):
        if self._reconcile is None:
            raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
        packet = self._reconcile(grant.research_id, group_key)
        if packet["status"] == "READ_BACK" and packet["effective_type"] == "REGULAR" and any(
                not row["tag_receipt_id"] for row in packet["results"]):
            if self._verify_tags is None:
                raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
            return self._verify_tags(grant, group_key)
        return packet

    def collect(self, grant, key):
        if self._wait_seconds is None:
            raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
        deadline = monotonic() + self._wait_seconds
        while True:
            packet = self.complete_group(grant, key)
            if packet["status"] == "READ_BACK":
                return packet
            if packet["attempt_status"] in ("SUBMITTING", "UNKNOWN") and not packet["location"]:
                reason = "ORIGINAL_SENDER_PROOF_REQUIRED" if not packet["marker_id"] else "PLATFORM_ACK_REQUIRED"
                raise TaskStorageError(reason)
            if packet["attempt_status"] != "SUBMITTED" or monotonic() >= deadline:
                raise TaskStorageError("SIMULATION_RECONCILIATION_REQUIRED")
            self._check_stop()
            sleep(min(2, max(0, deadline - monotonic())))
