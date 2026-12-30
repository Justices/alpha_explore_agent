"""Shared execution and targeted recovery under one launch capability."""

from time import monotonic, sleep
from uuid import UUID, uuid4, uuid5

from alpha_research.application.recover_batch import check_position, recover_intent, recover_member, recovery_scope
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.simulation.members import verified_readback


def new_id():
    return uuid4().hex


class ResearchExecution:
    def __init__(self, grant, inputs, config, catalog, schedule, groups, worker, reviews, invoke, check_stop,
                 *, qualify=None, account_namespace=None):
        self.qualify, self.account_namespace = qualify, account_namespace
        self.grant, self.inputs, self.config, self.catalog = grant, inputs, config, catalog
        self.schedule, self.groups, self.worker, self.reviews = schedule, groups, worker, reviews
        self.invoke, self.check_stop = invoke, check_stop
        self.request = inputs["request"] or {}
        self.business = inputs["business_research_id"]

    def prepare_catalogs(self):
        for kind in ("settings", "operators"):
            self.catalog.document(CatalogKey(kind), prepare=True)

    def simulate(self, batch, settings, variants, **options):
        self.check_stop()
        key = options.pop("group_key", None) or new_id()
        self.worker.submit_new(self.grant, batch, group_key=key, settings=settings, variants=variants, **options)
        return self.collect(key)

    def collect(self, key):
        deadline = monotonic() + self.config["exec"]["multisim_wait_threshold_s"]
        while True:
            packet = self.worker.complete_group(self.grant, key)
            if packet["status"] == "READ_BACK":
                return packet
            if packet["attempt_status"] in ("SUBMITTING", "UNKNOWN") and not packet["location"]:
                reason = "ORIGINAL_SENDER_PROOF_REQUIRED" if not packet["marker_id"] else "PLATFORM_ACK_REQUIRED"
                raise TaskStorageError(reason)
            if packet["attempt_status"] != "SUBMITTED" or monotonic() >= deadline:
                raise TaskStorageError("SIMULATION_RECONCILIATION_REQUIRED")
            self.check_stop()
            sleep(min(2, max(0, deadline - monotonic())))

    def assess(self, packet, contenders=(), *, member_no=None):
        results = []
        for row in verified_readback(packet)["results"]:
            if member_no is not None and row["member_no"] != member_no:
                continue
            peers = set(contenders)
            if packet["kind"] == "regular":
                if packet["case_peers"] is None:
                    raise TaskStorageError("CASE_PEER_EVIDENCE_REQUIRED")
                peers.update(packet["case_peers"])
            peers = sorted(peers - {row["alpha_id"]})
            results.append(self.reviews.first(
                packet, row["member_no"], review_id=uuid5(UUID(row["result_id"]), "initial-review"),
                collect=self.qualify, peers=peers, active=self.check_stop))
        return results

    def recover(self, batches):
        command = self.inputs["command"]
        scope = recovery_scope(self.grant, self.inputs) if command in ("batch", "prestudy") else None
        if scope:
            if scope["steps"] in (["tag"], ["review"]):
                action = {"tag": self.groups.verify_tags} if scope["steps"] == ["tag"] else {"assess": self.assess}
                return recover_member(self.grant, scope, read=self.groups.read, check_stop=self.check_stop, **action)
            if scope["parent_research_id"]:
                return self.recover_position(None, scope)
        offset = 0
        while True:
            rows = batches(self.grant.task_id, offset=offset, limit=100)["rows"]
            for batch in rows:
                if scope:
                    if scope["batch_id"] != batch["batch_id"]:
                        continue
                    check_position(scope, batch)
                    return self.recover_position(batch, scope)
                if command == "intent":
                    recover_intent(self.grant, batch, self.inputs["target"], read=self.groups.read,
                                   submit=self.groups.submit, reconcile=self.worker.reconcile, check_stop=self.check_stop)
                elif command in ("attribution", "resume", "continue"):
                    self.recover_position(batch, None)
            if len(rows) < 100:
                if scope:
                    raise TaskStorageError("RECOVERY_TARGET_CHANGED")
                return
            offset += len(rows)

    def recover_position(self, batch, scope):
        """The concrete workflow must recognize the authorized recovery target."""
        raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
