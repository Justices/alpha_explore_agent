"""One authorized database dispatch. A restart can observe a send but cannot replay it."""

from alpha_research.domain.task_execution import TaskStorageError


class DatabaseExecution:
    def __init__(self, calls, groups):
        self._calls = calls
        self._groups = groups

    def decide(self, grant, batch, request, *, position, invoke):
        return self.decision(grant, batch, request, position=position, invoke=invoke)[0]

    def decision(self, grant, batch, request, *, position, invoke):
        with self._calls.provider_turn(grant, batch, request, position=position) as ticket:
            if ticket["new_reservation"]:
                try:
                    response = invoke(request, ticket["call_id"])
                except Exception:
                    self._calls.confirm_unknown(ticket, reason="provider response unavailable")
                    raise
                self._calls.settle(ticket, response=response)
            saved = self._calls.read(ticket)
        if saved["ticket"]["status"] != "OK":
            raise TaskStorageError("MODEL_RECONCILIATION_REQUIRED")
        if request.task == "attribute_results":
            self._calls.adopt_attribution(ticket)
        return saved["response"]["result"], ticket["call_id"]

    def submit_new(self, grant, batch, *, group_key, settings, variants, branch_id=None, diagnostic=False):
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
        if packet["status"] == "PUBLISHED":
            packet = self._groups.prepare(grant, batch, packet)
        return self._charge_and_send(grant, batch, packet)

    def _charge_and_send(self, grant, batch, prepared):
        charged = self._groups.charge(grant, batch, prepared)
        if charged["charged_at"] and charged["attempt_id"] is None:
            return self._groups.submit(grant, charged)
        return charged

    def reconcile(self, research_id, group_key):
        packet = self._groups.reconcile(research_id, group_key)
        if packet["status"] == "READ_BACK" and any(
                member["payload"]["type"] == "REGULAR" and not row["tag_receipt_id"]
                for member, row in zip(packet["group"]["members"], packet["results"], strict=True)):
            return self._groups.verify_tags(research_id, group_key)
        return packet
