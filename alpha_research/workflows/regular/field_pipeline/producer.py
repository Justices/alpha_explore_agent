"""Persist field-expression groups and publish their durable references."""

from alpha_research.state.store import file_sha256
from alpha_research.state.store import atomic_write_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline.common import (
    GROUP_SIZE, FAMILY_GROUP_POLICY, pack_signal_families,
)
from alpha_research.progress import write_progress, write_pipeline_progress


class ExpressionProducer:
    def __init__(self, *, repository, dispatcher):
        self.repository = repository
        self.dispatcher = dispatcher
        self.groups = []
        self.generation_progress = None
        self.structure_plan = None
        self.field_skips = None
        self.replay_unpublished = False
        self.group_policy = (FAMILY_GROUP_POLICY
                             if getattr(repository.context, 'field_research_version', None) == 3 else None)

    def publish(self, *, target_fields, variants, validation, failures, final=False):
        """Persist groups before dispatch; current packets need not fill eight."""
        if self.dispatcher.stopped():
            raise ResearchError("stopped before producing another simulation group")
        settings = platform_settings(self.repository.context.scope)
        new_groups = []
        offset = sum(row["size"] for row in self.groups)
        if offset > len(variants):
            raise BatchRecoveryRequired("published group prefix exceeds generated variants")
        remaining = variants[offset:]
        if self.group_policy == FAMILY_GROUP_POLICY:
            # With a finite allowance, isolate families so a large combined
            # group cannot strand budget that fits a smaller complete family.
            packets = pack_signal_families(
                remaining, single_family=self.dispatcher.remaining_budget() is not None
            )
        else:
            # Preserve the grouping policy of already frozen plans.
            count = len(remaining) if final else len(remaining) // GROUP_SIZE * GROUP_SIZE
            packets = [remaining[i:i + GROUP_SIZE] for i in range(0, count, GROUP_SIZE)]
        for items in packets:
            index = len(self.groups) + 1
            path = self.repository.batch / "execution_plans" / f"{index:04d}.json"
            record = {
                "schema_version": 1,
                **({"group_policy": self.group_policy} if self.group_policy else {}),
                "group": index,
                "dataset_id": self.repository.context.dataset_id,
                "simulation_settings": settings,
                "variants": items,
                "validation": {
                    item["expression"]: validation[item["expression"]]
                    for item in items
                },
            }
            if any(part.is_symlink() for part in (path, *path.parents)):
                raise BatchRecoveryRequired("field execution group path is symlinked")
            if path.exists():
                # A crash between group write and manifest commit leaves an
                # orphan, not permission to POST. Only explicit replay of the
                # frozen model input may re-register an identical orphan, and
                # only when no execution child exists.
                child = self.repository.child(index)
                if (not self.replay_unpublished
                        or self.group_policy != FAMILY_GROUP_POLICY
                        or child.exists()
                        or any(part.is_symlink() for part in (child, *child.parents))
                        or read_strict_object(path, "unpublished group",
                                              error_type=BatchRecoveryRequired) != record):
                    raise BatchRecoveryRequired("field execution group already published")
            else:
                atomic_write_json(path, record)
            entry = {
                "group": index,
                "size": len(items),
                "ref": str(path.relative_to(self.repository.batch)),
                "sha256": file_sha256(path),
            }
            self.groups.append(entry)
            new_groups.append(entry)
        # The index is committed before any POST; a crash never loses the
        # group identity or allows a changed plan to be re-used.
        atomic_write_json(
            self.repository.plan_path,
            {
                "schema_version": 2,
                **({"group_policy": self.group_policy} if self.group_policy else {}),
                "dataset_id": self.repository.context.dataset_id,
                "simulation_settings": settings,
                "target_field_ids": target_fields,
                # Immutable groups are the sole payload source during
                # production. Materialize the compatible full plan at close.
                **({"variant_storage": "groups_v1", "variant_count": len(variants)}
                   if self.group_policy == FAMILY_GROUP_POLICY else {}),
                **({"variants": variants, "validation": validation}
                   if final or self.group_policy != FAMILY_GROUP_POLICY else {}),
                "field_failures": failures,
                **({"field_skips": self.field_skips} if self.field_skips is not None else {}),
                "groups": self.groups,
                "generation_complete": final,
                "simulation_slots": self.dispatcher.slots,
                **({"structure_plan": self.structure_plan} if self.structure_plan is not None else {}),
                **({"generation_progress": self.generation_progress}
                   if self.generation_progress is not None else {}),
            },
        )
        # Measure the bytes of this committed manifest and newly registered
        # group payloads, not all filesystem I/O or prior orphan writes.
        if new_groups or final:
            metrics = {"groups": len(new_groups),
                       "expressions": sum(row["size"] for row in new_groups),
                       "generation_complete": int(final)}
            try:
                metrics.update(manifest_bytes=self.repository.plan_path.stat().st_size,
                               group_bytes=sum((self.repository.batch / row["ref"]).stat().st_size
                                               for row in new_groups))
            except OSError:
                pass
            write_pipeline_progress("表达式组索引已持久化", phase="groups_published",
                                    workflow="ppa" if getattr(self.repository.context, "research_type", None) == "PPA" else "regular",
                                    metrics=metrics)
        if self.dispatcher.deferred:
            self.dispatcher.publish(new_groups, final=final)
            if new_groups or final:
                write_progress(
                    f"{self.repository.context.dataset_id} · 已生成 {len(variants)} 条表达式 · "
                    f"待回测 {self.dispatcher.queued_count} 组 · "
                    + ("本数据集生成完成，等待剩余回测" if final else "持续补充回测队列")
                )
        elif final:
            self.dispatcher.generation_complete = True
