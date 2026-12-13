"""Section 10 acceptance: real local model journal, synthetic provider only."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.agents.reasoner import ResearchReasoner
from alpha_research.application.model_factory import build_model_invocations
from alpha_research.knowledge.packs import KnowledgePackRepository
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular import semantic_analysis, semantic_field_plan
from tests.test_semantic_analysis import context, decision
from tests.test_semantic_prompt_replay import OfflineRoutedModel


class SemanticProvider(OfflineRoutedModel):
    def complete(self, request):
        self.calls += 1
        return ProviderResponse.create(decision(request.task, request.context).decision,
                                       model="fixed-model",
                                       usage={"input_tokens": 3, "output_tokens": 2})


class InjectedCrash(BaseException):
    """Interrupt the caller at a local write boundary, not a provider failure."""


def make_reasoner(root, model):
    knowledge = Mock()
    def build_pack(task, request):
        return {"schema_version": 1, "task": task, "l1_rules": ["fixture rule"],
                "l2_field_notes": [], "l2_operator_notes": [], "l3_evidence": [],
                "l2_lookup_gaps": {"field_ids": sorted(request.get("target_field_ids", [])),
                                   "operator_names": []}}
    knowledge.build_pack.side_effect = build_pack
    return ResearchReasoner(knowledge, build_model_invocations(model, root),
                            KnowledgePackRepository(root / "packs"))


def captured_context(path, count=10):
    ctx = context(path, count)
    ctx.semantic_request_policy = semantic_field_plan.POLICY
    ctx.memory_account_namespace = "a" * 64
    return ctx


def records(root):
    return {path.name: path.read_bytes()
            for path in (root / "logs" / "model_calls").glob("*.record.json")}


class Section10SemanticRecoveryTests(unittest.TestCase):
    def run_at_write(self, root, ctx, identity, model, module, predicate, after):
        local = ctx.batch_dir / "dataset_semantic_profile.json"
        fired = []
        def interrupt(path, data):
            if Path(path) == local and predicate(data) and not fired:
                fired.append(True)
                if after:
                    atomic_write_json(path, data)
                raise InjectedCrash()
            atomic_write_json(path, data)
        with patch.object(module, "atomic_write_json", side_effect=interrupt):
            with self.assertRaises(InjectedCrash):
                semantic_analysis.prepare_semantics(ctx, make_reasoner(root, model), identity)
        self.assertEqual(len(fired), 1)
        return read_json(local)

    def resume(self, root, ctx, identity, before, saved, expected_total, calls_before):
        model = SemanticProvider()
        reasoner = make_reasoner(root, model)
        profile, digest = semantic_analysis.prepare_semantics(ctx, reasoner, identity)
        self.assertEqual(calls_before + model.calls, expected_total)
        self.assertEqual(semantic_analysis.load_semantics(ctx, digest), profile)
        self.assertEqual([row["field_id"] for row in profile["fields"]],
                         [row["id"] for row in ctx.fields])
        current = records(root)
        self.assertEqual({name: current[name] for name in before}, before)
        if saved and "field_plan" in saved:
            final = read_json(ctx.batch_dir / "dataset_semantic_profile.json")
            self.assertEqual(final["field_plan"], saved["field_plan"])
            self.assertEqual(final["field_plan_sha256"], saved["field_plan_sha256"])
        # Reopening a completed local profile must dispatch nothing.
        same = SemanticProvider()
        self.assertEqual(semantic_analysis.prepare_semantics(
            ctx, make_reasoner(root, same), identity), (profile, digest))
        self.assertEqual(same.calls, 0)
        return profile

    def test_before_and_after_each_semantic_checkpoint_write(self):
        stages = (
            ("initial", semantic_analysis,
             lambda data: data["profile"]["dataset"] is None),
            ("dataset", semantic_analysis,
             lambda data: data["profile"]["dataset"] is not None and not data["profile"]["fields"]),
            ("plan", semantic_field_plan,
             lambda data: "field_plan" in data and not data["profile"]["fields"]),
            ("first_packet", semantic_field_plan,
             lambda data: len(data["profile"]["fields"]) == 8),
            ("final_packet", semantic_field_plan,
             lambda data: data["complete"]),
        )
        for stage, module, predicate in stages:
            for after in (False, True):
                with self.subTest(stage=stage, after=after), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory).resolve()
                    ctx = captured_context(root / "research" / "batch")
                    identity = DecisionIdentity.for_research(ctx.research_id, batch_dir=ctx.batch_dir)
                    model = SemanticProvider()
                    saved = self.run_at_write(root, ctx, identity, model, module, predicate, after)
                    before = records(root)
                    self.resume(root, ctx, identity, before, saved, 3, model.calls)
                    self.assertEqual(len(records(root)), 3)

    def test_before_and_after_cached_prefix_checkpoint(self):
        for after in (False, True):
            with self.subTest(after=after), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                original = captured_context(root / "research" / "a")
                first_model = SemanticProvider()
                semantic_analysis.prepare_semantics(
                    original, make_reasoner(root, first_model),
                    DecisionIdentity.for_research(original.research_id, batch_dir=original.batch_dir))
                self.assertEqual(first_model.calls, 3)
                ctx = captured_context(root / "research" / "b")
                ctx.fields.reverse()
                ctx.fields[0]["description"] = "Changed economic field"
                identity = DecisionIdentity.for_research(ctx.research_id, batch_dir=ctx.batch_dir)
                model = SemanticProvider()
                saved = self.run_at_write(
                    root, ctx, identity, model, semantic_field_plan,
                    lambda data: len(data["profile"]["fields"]) == 9, after)
                self.assertEqual(model.calls, 1)
                self.assertEqual(sum(e["kind"] == "cached" for e in saved["field_plan"]["entries"]), 9)
                before = records(root)
                # Remove the shared cache: frozen hit evidence must suffice.
                for path in (ctx.batch_dir.parent / ".semantic_fields").glob("*.json"):
                    path.unlink()
                self.resume(root, ctx, identity, before, saved, 2, model.calls)
                self.assertEqual(len(records(root)), 5)


if __name__ == "__main__":
    unittest.main()
