"""Shared execution boundary for one authorized research run."""

import time
from uuid import UUID, uuid4, uuid5

from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.qualification.contracts import QualificationEvidence


def new_id():
    return uuid4().hex


class ResearchExecution:
    def __init__(self, grant, inputs, config, catalog, schedule, groups, worker, reviews, invoke, check_stop):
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
        deadline = time.monotonic() + self.config["exec"]["multisim_wait_threshold_s"]
        while True:
            packet = self.worker.reconcile(self.grant.research_id, key)
            if packet["status"] == "READ_BACK":
                return packet
            if packet["attempt_status"] in ("SUBMITTING", "UNKNOWN") and not packet["location"]:
                reason = "ORIGINAL_SENDER_PROOF_REQUIRED" if not packet["marker_id"] else "PLATFORM_ACK_REQUIRED"
                raise TaskStorageError(reason)
            if packet["attempt_status"] != "SUBMITTED" or time.monotonic() >= deadline:
                raise TaskStorageError("SIMULATION_RECONCILIATION_REQUIRED")
            self.check_stop()
            time.sleep(2)

    def assess(self, packet, contenders=()):
        results = []
        for i, row in enumerate(packet["results"], 1):
            if row["review"]:
                results.append(row["review"])
                continue
            peers = set(contenders)
            if packet["kind"] == "regular":
                if packet["case_peers"] is None:
                    raise TaskStorageError("CASE_PEER_EVIDENCE_REQUIRED")
                peers.update(packet["case_peers"])
            peers = sorted(peers - {row["alpha_id"]})
            facts = self.catalog.account.qualification(packet, i - 1, self.config["gate"]["self_corr_max"], peers)
            evidence = QualificationEvidence.collect(
                workflow=packet["kind"], alpha_id=row["alpha_id"], candidate_ref=row["result_id"],
                source_ref=packet["readback_id"], details=packet["readback"]["details"][i - 1], **facts)
            results.append(self.reviews.assess(packet, i, evidence, review_id=uuid5(UUID(row["result_id"]), "initial-review")))
        return results

    def recover_original_groups(self, batch):
        """Reconcile recorded identities; only an explicit intent may retry proven-unsent."""
        command, target = self.inputs["command"], self.inputs["target"]
        for key in batch["groups"]:
            original = self.groups.read(self.grant.research_id, key)
            if command == "intent" and target != str(original["intent_id"]):
                continue
            if command == "intent" and original["attempt_status"] == "PROVEN_UNSENT":
                self.check_stop()
                self.groups.submit(self.grant, original, retry_attempt=original["attempt_id"])
            self.collect(key)
