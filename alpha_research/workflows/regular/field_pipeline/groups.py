"""Durable group identities and validation against the parent research scope."""

import hashlib
from pathlib import Path
from alpha_research.state.store import file_sha256
from alpha_research.state.store import atomic_write_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.workflows.regular.batch_context import BatchContext
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline.common import (
    GROUP_SIZE, FAMILY_GROUP_POLICY, pack_signal_families,
)


def group_child_path(batch, index):
    """One deterministic child identity for execution, recovery and read-only views."""
    suffix = hashlib.sha256(f"{batch.name}:{index}".encode()).hexdigest()[:8]
    return batch / "execution" / f"{batch.name[:-8]}{suffix}"


class ExpressionGroupRepository:
    def __init__(self, batch_dir, context):
        self.batch = Path(batch_dir).resolve()
        if not isinstance(context, BatchContext) or context.batch_dir != self.batch:
            raise TypeError("field groups require their captured BatchContext")
        self.context = context
        self.plan_path = self.batch / "field_research_plan.json"

    def load_plan(self):
        plan = read_strict_object(
            self.plan_path, "field research plan", error_type=BatchRecoveryRequired
        )
        if plan.get("schema_version") == 2:
            if "variant_storage" not in plan:
                return plan
            return self._materialize_groups(plan)
        if (
            plan.get("schema_version") != 1
            or not isinstance(plan.get("variants"), list)
            or plan.get("dataset_id") != self.context.dataset_id
            or plan.get("simulation_settings") != platform_settings(self.context.scope)
        ):
            raise BatchRecoveryRequired("saved field plan cannot be indexed")
        # Preserve the original plan and every preregistration that signs it.
        # Only the derived execution index is materialized; all execution uses
        # the same group dispatcher after this explicit storage migration.
        digest = file_sha256(self.plan_path)
        groups = [
            {
                "group": offset // GROUP_SIZE + 1,
                "size": len(plan["variants"][offset : offset + GROUP_SIZE]),
                "ref": self.plan_path.name,
                "sha256": digest,
            }
            for offset in range(0, len(plan["variants"]), GROUP_SIZE)
        ]
        indexed = {
            **plan,
            "schema_version": 2,
            "groups": groups,
            "generation_complete": True,
            "source_plan_sha256": digest,
        }
        path = self.batch / "field_execution_index.json"
        with SingleWriterLock(self.batch / ".field_execution_index.lock"):
            if path.exists():
                if (
                    read_strict_object(
                        path, "field execution index", error_type=BatchRecoveryRequired
                    )
                    != indexed
                ):
                    raise BatchRecoveryRequired(
                        "original field plan differs from its migration index"
                    )
            else:
                atomic_write_json(path, indexed)
        return indexed

    def _materialize_groups(self, plan):
        """Reconstruct the open manifest from checked immutable group bytes."""
        groups = plan.get("groups")
        if (plan.get("variant_storage") != "groups_v1"
                or plan.get("group_policy") != FAMILY_GROUP_POLICY
                or not isinstance(groups, list)
                or type(plan.get("variant_count")) is not int
                or plan["variant_count"] < 0
                or type(plan.get("generation_complete")) is not bool):
            raise BatchRecoveryRequired("field group manifest is invalid")
        variants, validation = [], {}
        for number, entry in enumerate(groups, 1):
            if not isinstance(entry, dict) or entry.get("group") != number:
                raise BatchRecoveryRequired("field manifest group sequence changed")
            _, group = self.load_group(entry)
            if group.get("group_policy") != FAMILY_GROUP_POLICY:
                raise BatchRecoveryRequired("field manifest group policy changed")
            verdicts = group.get("validation")
            if not isinstance(verdicts, dict):
                raise BatchRecoveryRequired("field manifest validation is missing")
            expressions = [item.get("expression") for item in group["variants"]]
            if (any(not isinstance(expr, str) or not expr for expr in expressions)
                    or len(set(expressions)) != len(expressions)
                    or set(expressions) != set(verdicts)
                    or set(expressions) & validation.keys()):
                raise BatchRecoveryRequired("field manifest expression identity changed")
            variants.extend(group["variants"])
            validation.update(verdicts)
        if (len(variants) != plan["variant_count"]
                or ("variants" in plan and plan["variants"] != variants)
                or ("validation" in plan and plan["validation"] != validation)
                or (plan["generation_complete"] and
                    not {"variants", "validation"} <= plan.keys())):
            raise BatchRecoveryRequired("field manifest payload differs from its groups")
        return {**plan, "variants": variants, "validation": validation}

    def child(self, index):
        return group_child_path(self.batch, index)

    def load_group(self, entry):
        index = entry.get("group")
        if type(index) is not int or index < 1:
            raise BatchRecoveryRequired("invalid field group index")
        original_plan = entry.get("ref") == self.plan_path.name
        expected = (
            self.plan_path
            if original_plan
            else self.batch / "execution_plans" / f"{index:04d}.json"
        )
        if (
            entry.get("ref") != str(expected.relative_to(self.batch))
            or any(item.is_symlink() for item in (expected, *expected.parents))
            or not expected.is_file()
            or file_sha256(expected) != entry.get("sha256")
        ):
            raise BatchRecoveryRequired("field group fingerprint changed")
        group = read_strict_object(
            expected, "expression group", error_type=BatchRecoveryRequired
        )
        if original_plan:
            if group.get("schema_version") != 1 or not isinstance(
                group.get("variants"), list
            ):
                raise BatchRecoveryRequired("original field plan is unreadable")
            variants = group["variants"][(index - 1) * GROUP_SIZE : index * GROUP_SIZE]
            group = {
                **group,
                "group": index,
                "variants": variants,
                "validation": {
                    row["expression"]: group["validation"][row["expression"]]
                    for row in variants
                },
            }
        if (
            not isinstance(group, dict)
            or group.get("group") != index
            or group.get("dataset_id") != self.context.dataset_id
            or group.get("simulation_settings") != platform_settings(self.context.scope)
            or not isinstance(group.get("variants"), list)
            or not 1 <= len(group["variants"]) <= GROUP_SIZE
            or len(group["variants"]) != entry.get("size")
        ):
            raise BatchRecoveryRequired("field group settings or variants changed")
        if "group_policy" in group:
            if (group["group_policy"] != FAMILY_GROUP_POLICY
                    or self.context.field_research_version != 3
                    or pack_signal_families(group["variants"]) != [group["variants"]]):
                raise BatchRecoveryRequired("signal group violates its family contract")
        return expected, group

    def child_context(self, entry):
        path, _ = self.load_group(entry)
        return self.context.child(
            self.child(entry["group"]),
            group=entry["group"],
            plan_ref=path,
            plan_sha256=entry["sha256"],
        )

    def can_prepare(self, entry):
        child = self.child(entry["group"])
        if any(path.is_symlink() for path in (child, *child.parents)):
            raise BatchRecoveryRequired("field child path is symlinked")
        if not child.exists():
            return True
        allowed = {".context.lock", "batch_context.json", ".batch.lock", "batch.json"}
        if any(
            path.name not in allowed or not path.is_file() or path.is_symlink()
            for path in child.iterdir()
        ):
            return False
        if (child / "batch_context.json").exists():
            if BatchRepository(child).load_context() != self.child_context(entry):
                raise BatchRecoveryRequired("field child input evidence changed")
            if BatchRepository(child).get().phase != "inputs_captured":
                return False
        elif (child / "batch.json").exists():
            raise BatchRecoveryRequired(
                "field child lifecycle is missing its captured inputs"
            )
        return True
