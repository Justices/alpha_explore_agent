"""ResearchProducer and publication lifecycle responsibilities for the streaming Regular field pipeline."""
from alpha_research.workflows.regular.contracts import platform_settings
import hashlib
from queue import Queue, Empty, Full
from threading import Event, Thread
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline.common import _sha, GROUP_SIZE


class ResearchProducerMixin:
    def _stopped(self):
        return bool(self.agent.stop_flag and self.agent.stop_flag.exists())
    
    def _child(self, index):
        suffix = hashlib.sha256(f"{self.batch.name}:{index}".encode()).hexdigest()[:8]
        return self.batch / "execution" / f"{self.batch.name[:-8]}{suffix}"
    
    def publish(self, *, target_fields, variants, validation, failures, final=False):
        """Publish complete groups before dispatch, leaving fewer than 8 queued."""
        if self._stopped():
            raise ResearchError("stopped before producing another simulation group")
        settings = platform_settings(self.context["scope"])
        new_groups = []
        offset = sum(row["size"] for row in self.groups)
        while len(variants) - offset >= GROUP_SIZE or (final and len(variants) > offset):
            index = len(self.groups) + 1
            items = variants[offset:offset + GROUP_SIZE]
            path = self.batch / "execution_plans" / f"{index:04d}.json"
            if path.exists() or path.is_symlink():
                raise BatchRecoveryRequired("field execution group already published")
            atomic_write_json(path, {
                "schema_version": 1, "group": index,
                "dataset_id": self.context["dataset_id"], "simulation_settings": settings,
                "variants": items,
                "validation": {item["expression"]: validation[item["expression"]] for item in items},
            })
            entry = {"group": index, "size": len(items),
                     "ref": str(path.relative_to(self.batch)), "sha256": _sha(path)}
            self.groups.append(entry)
            new_groups.append(entry)
            offset += len(items)
        # The index is committed before any POST; a crash never loses the
        # group identity or allows a changed plan to be re-used.
        atomic_write_json(self.plan_path, {
            "schema_version": 2, "dataset_id": self.context["dataset_id"],
            "simulation_settings": settings, "target_field_ids": target_fields,
            "variants": variants, "validation": validation, "field_failures": failures,
            "groups": self.groups, "generation_complete": final,
            "simulation_slots": self.slots,
        })
        # The group files and parent index are the durable queue. The in-memory
        # queue contains only references and can be reconstructed from the plan.
        # The producer never calls a platform simulation command.
        if new_groups:
            self._start_consumer()
        for entry in new_groups:
            while True:
                self._check_consumer()
                if self._stopped():
                    raise ResearchError("stopped while publishing simulation groups")
                try:
                    self._queue.put(entry, timeout=0.2)
                    break
                except Full:
                    continue
        self._check_consumer()
        if final:
            self._generation_complete = True
            self._producer_done.set()
    
    def _check_consumer(self):
        if self._consumer_error is not None or self.failed:
            raise BatchRecoveryRequired("simulation consumer requires recovery") from self._consumer_error
    
    def _start_consumer(self):
        if self._consumer is None:
            self._consumer = Thread(target=self._consume, name="regular-group-dispatch")
            self._consumer.start()
