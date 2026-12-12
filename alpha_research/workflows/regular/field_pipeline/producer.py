"""Persist field-expression groups and publish their durable references."""

from alpha_research.state.store import atomic_write_json
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline.common import _sha, GROUP_SIZE
from alpha_research.progress import write_progress


class ExpressionProducer:
    def __init__(self, *, repository, dispatcher):
        self.repository = repository
        self.dispatcher = dispatcher
        self.groups = []
        self.generation_progress = None
        self.structure_plan = None
        self.field_skips = None

    def publish(self, *, target_fields, variants, validation, failures, final=False):
        """Publish complete groups before dispatch, leaving fewer than 8 queued."""
        if self.dispatcher.stopped():
            raise ResearchError("stopped before producing another simulation group")
        settings = platform_settings(self.repository.context.scope)
        new_groups = []
        offset = sum(row["size"] for row in self.groups)
        while len(variants) - offset >= GROUP_SIZE or (
            final and len(variants) > offset
        ):
            index = len(self.groups) + 1
            items = variants[offset : offset + GROUP_SIZE]
            path = self.repository.batch / "execution_plans" / f"{index:04d}.json"
            if path.exists() or path.is_symlink():
                raise BatchRecoveryRequired("field execution group already published")
            atomic_write_json(
                path,
                {
                    "schema_version": 1,
                    "group": index,
                    "dataset_id": self.repository.context.dataset_id,
                    "simulation_settings": settings,
                    "variants": items,
                    "validation": {
                        item["expression"]: validation[item["expression"]]
                        for item in items
                    },
                },
            )
            entry = {
                "group": index,
                "size": len(items),
                "ref": str(path.relative_to(self.repository.batch)),
                "sha256": _sha(path),
            }
            self.groups.append(entry)
            new_groups.append(entry)
            offset += len(items)
        # The index is committed before any POST; a crash never loses the
        # group identity or allows a changed plan to be re-used.
        atomic_write_json(
            self.repository.plan_path,
            {
                "schema_version": 2,
                "dataset_id": self.repository.context.dataset_id,
                "simulation_settings": settings,
                "target_field_ids": target_fields,
                "variants": variants,
                "validation": validation,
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
