"""Deliver explicitly authorized groups and collect existing receipts independently."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from time import monotonic, sleep
from uuid import uuid4

from alpha_research.domain.platform_failures import simulation_failure_code
from alpha_research.domain.simulation_limits import simulation_slots
from alpha_research.domain.task_execution import TaskStorageError


def deliver_in_slots(jobs, deliver, slots, *, isolate=None):
    """Drain started calls on failure. An isolated attempt continues to consume its slot."""
    slots = simulation_slots(slots)
    if slots == 1:
        return {key: deliver(*args) for key, args in jobs}
    results, pending, deferred = {}, {}, None
    with ThreadPoolExecutor(max_workers=slots) as pool:
        source = iter(jobs)
        exhausted = False
        while pending or (slots and not exhausted):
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
                    key = pending.pop(future)
                    try:
                        results[key] = future.result()
                    except TaskStorageError as error:
                        if isolate is None or not isolate(key, error):
                            raise
                        slots -= 1
                        deferred = deferred or error
    if deferred:
        raise deferred
    return results


class SimulationSubmission:
    """Only complete research launches can create a group or start its first attempt."""

    def __init__(self, groups, *, check_stop, collect, pending_groups=None):
        self._groups = groups
        self._check_stop = check_stop
        self._collect = collect
        self._pending_groups = pending_groups

    def _original(self, grant, batch, key):
        packet = self._groups.read(grant.research_id, key)
        if (packet["group_key"], packet["research_id"], packet["batch_id"]) != (
                key, grant.research_id, batch["batch_id"]):
            raise TaskStorageError("GROUP_SCOPE_MISMATCH")
        if packet.get("abandoned"):
            raise TaskStorageError("BATCH_ABANDONED")
        return packet

    def _collect_regular(self, grant, batch, key, packet):
        if packet.get("attempt_status") == "PROVEN_UNSENT":
            # History can arrive after admission but before the committed POST marker.
            current = self._groups.cancel_duplicate(grant, batch, packet)
            if current.get("history_rejection_id"):
                return current
        return self._collect(grant, key)

    def _deliver_regular(self, grant, batch, settings, group, unsent):
        key = group["key"]
        try:
            if unsent is not None:
                packet = self.resume_unsent(grant, batch, unsent)
            else:
                packet = self.submit_new(grant, batch, group_key=key, settings=settings, variants=group["variants"])
        except TaskStorageError as error:
            if error.code != "HISTORY_DUPLICATE":
                raise
            current = self._groups.cancel_duplicate(grant, batch, self._original(grant, batch, key))
            if not current.get("history_rejection_id"):
                raise
            return current
        return self._collect_regular(grant, batch, key, packet)

    def deliver_groups(self, grant, batch, planned, *, slots):
        """Reconcile outstanding attempts before advancing the producer. Keep the plan order."""
        slots = simulation_slots(slots)
        original, recovered, occupied = {}, {}, []

        def isolate(key, error):
            if error.code not in ("PLATFORM_ACK_REQUIRED", "SIMULATION_RECONCILIATION_REQUIRED"):
                return False
            self._check_stop()
            self._groups.require_delivery()
            current = self._original(grant, batch, key)
            if not current.get("marker_id") or current.get("status") not in ("POSTING", "OUTCOME_UNKNOWN"):
                return False
            if error.code == "PLATFORM_ACK_REQUIRED":
                return current["attempt_status"] in ("SUBMITTING", "UNKNOWN") and not current["location"]
            return current["attempt_status"] == "SUBMITTED" and bool(current["location"])

        for key in batch["groups"]:
            self._check_stop()
            packet = self._original(grant, batch, key)
            if packet.get("history_rejection_id"):
                recovered[key] = packet
            elif packet["attempt_id"] is None:
                original[key] = packet
            else:
                try:
                    recovered[key] = self._collect_regular(grant, batch, key, packet)
                except TaskStorageError as error:
                    if not isolate(key, error):
                        raise
                    occupied.append(error)
                    recovered[key] = packet
        slots -= max(len(occupied), self._pending_groups() if self._pending_groups else 0)
        if slots <= 0:
            raise occupied[0] if occupied else TaskStorageError("CAPACITY_WAIT")
        packets = {}

        def jobs():
            source = iter(planned)
            while True:
                self._check_stop()
                self._groups.require_delivery()
                job = next(source, None)
                if job is None:
                    return
                settings, group = job
                key = group["key"]
                if key in packets:
                    raise TaskStorageError("UNEXPECTED_GROUP")
                packets[key] = recovered.pop(key, None)
                if packets[key] is None:
                    yield key, (grant, batch, settings, group, original.pop(key, None))

        packets.update(deliver_in_slots(jobs(), self._deliver_regular, slots, isolate=isolate))
        if occupied:
            raise occupied[0]
        if original or recovered:
            raise TaskStorageError("UNEXPECTED_GROUP")
        if any((packet["research_id"], packet["batch_id"], packet["group_key"]) !=
               (grant.research_id, batch["batch_id"], key) for key, packet in packets.items()):
            raise TaskStorageError("GROUP_SCOPE_MISMATCH")
        return [packet for packet in packets.values() if not packet.get("history_rejection_id")]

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
            if packet["status"] == "READ_BACK" or packet.get("history_rejection_id"):
                return packet
            if failure := simulation_failure_code(packet):
                raise TaskStorageError(failure)
            if packet["attempt_status"] in ("SUBMITTING", "UNKNOWN") and not packet["location"]:
                reason = "ORIGINAL_SENDER_PROOF_REQUIRED" if not packet["marker_id"] else "PLATFORM_ACK_REQUIRED"
                raise TaskStorageError(reason)
            if packet["attempt_status"] != "SUBMITTED" or monotonic() >= deadline:
                raise TaskStorageError("SIMULATION_RECONCILIATION_REQUIRED")
            # Preserve long platform delays without delaying cancellation or
            # issuing a final GET before the requested time at the deadline.
            remaining = packet.get("retry_after_seconds", 2.0)
            while remaining > 0:
                self._check_stop()
                wait_for = min(remaining, 2.0, deadline - monotonic())
                if wait_for <= 0:
                    raise TaskStorageError("SIMULATION_RECONCILIATION_REQUIRED")
                sleep(wait_for)
                remaining -= wait_for
            self._check_stop()
            if monotonic() >= deadline:
                raise TaskStorageError("SIMULATION_RECONCILIATION_REQUIRED")
