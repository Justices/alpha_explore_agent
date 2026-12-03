"""Offline concurrency contract for shared Agent runtimes and audit records."""

from alpha_research.agents.decisions import (
    DecisionIdentity,
    DecisionRequest,
    DecisionResult,
)
from alpha_research.integrations.model.errors import ModelError
from alpha_research.agents.model_contracts import (
    ProviderRequest,
    ProviderResponse,
    ProviderReceipt,
)
import json
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from alpha_research.agents.router import RoleRouter
from alpha_research.integrations.model.providers.antigravity import (
    AntigravityAdapterError,
    AntigravityModelProvider,
)
from alpha_research.application.model_factory import build_model_provider
from alpha_research.application.model_factory import build_model_invocations


def role_config(*, shared=False):
    return {
        "provider": "role_router",
        "default_role": "lead",
        "task_roles": {"first": "lead", "second": "executor"},
        "roles": {
            "lead": {"backend": "lead"},
            "executor": {"backend": "lead" if shared else "executor"},
        },
        "backends": {
            "lead": {"provider": "mock", "responses": {"first": {"ok": True}}},
            "executor": {"provider": "mock", "responses": {"second": {"ok": True}}},
        },
    }


class MetadataBackend:
    config = {}

    def __init__(self, config):
        self.config = config

    def complete(self, invocation):
        task, context, thread_path = (
            invocation.task,
            invocation.context,
            invocation.thread_path,
        )
        marker = context["marker"]
        if context.get("fail"):
            raise ModelError(
                "synthetic provider error",
                receipt=ProviderReceipt.capture(
                    usage={"input_tokens": marker, "output_tokens": marker + 1},
                    model="model-" + str(marker),
                    response_text="response-" + str(marker),
                    thread_id="thread-" + str(marker),
                ),
            )
        return ProviderResponse.create(
            {"marker": marker},
            usage={"input_tokens": marker, "output_tokens": marker + 1},
            model="model-" + str(marker),
            response_text="response-" + str(marker),
            thread_id="thread-" + str(marker),
        )


def reported(receipt):
    return (receipt.usage, receipt.model, receipt.response_text, receipt.thread_id)


class AgentRuntimeConcurrencyTests(unittest.TestCase):
    def test_interleaved_different_backend_calls_preserve_thread_local_receipts(self):
        router = RoleRouter(role_config(), backend_factory=MetadataBackend)
        first_returned = threading.Event()
        second_returned = threading.Event()

        def first():
            result = (
                _provider_response := router.complete(
                    ProviderRequest.create("first", {"marker": 1})
                )
            ).decision
            first_returned.set()
            self.assertTrue(second_returned.wait(5))
            return result, reported(_provider_response.receipt)

        def second():
            self.assertTrue(first_returned.wait(5))
            result = (
                _provider_response := router.complete(
                    ProviderRequest.create("second", {"marker": 2})
                )
            ).decision
            second_returned.set()
            return result, reported(_provider_response.receipt)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(first)
            f2 = pool.submit(second)
            a, b = f1.result(timeout=10), f2.result(timeout=10)
        self.assertEqual(a[0], {"marker": 1})
        self.assertEqual(b[0], {"marker": 2})
        self.assertEqual(
            a[1],
            (
                {"input_tokens": 1, "output_tokens": 2},
                "model-1",
                "response-1",
                "thread-1",
            ),
        )
        self.assertEqual(
            b[1],
            (
                {"input_tokens": 2, "output_tokens": 3},
                "model-2",
                "response-2",
                "thread-2",
            ),
        )
        self.assertFalse(hasattr(router, "last_model"))

    def test_same_backend_is_serialized_across_threads(self):
        entered = threading.Event()
        second_started = threading.Event()
        release = threading.Event()
        active = [0, 0]
        activity_lock = threading.Lock()

        class BlockingBackend(MetadataBackend):
            def complete(self, invocation):
                task, context, thread_path = (
                    invocation.task,
                    invocation.context,
                    invocation.thread_path,
                )
                with activity_lock:
                    active[0] += 1
                    active[1] = max(active)
                    if context["marker"] == 1:
                        entered.set()
                try:
                    if context["marker"] == 1:
                        if not release.wait(5):
                            raise RuntimeError("fixture timed out")
                    return super().complete(invocation)
                finally:
                    with activity_lock:
                        active[0] -= 1

        router = RoleRouter(role_config(shared=True), backend_factory=BlockingBackend)

        def second():
            second_started.set()
            return (
                _provider_response := router.complete(
                    ProviderRequest.create("second", {"marker": 2})
                )
            ).decision

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(
                router.complete, ProviderRequest.create("first", {"marker": 1})
            )
            try:
                self.assertTrue(entered.wait(5))
                b = pool.submit(second)
                self.assertTrue(second_started.wait(5))
                time.sleep(0.075)  # allow an unsafe second invocation to enter
                self.assertEqual(active, [1, 1])
            finally:
                release.set()
            self.assertEqual(a.result(timeout=10).decision, {"marker": 1})
            self.assertEqual(b.result(timeout=10), {"marker": 2})
        self.assertEqual(active, [0, 1])
        self.assertEqual(len(router.instances), 1)

    def test_unrelated_backends_execute_in_parallel(self):
        inside = threading.Barrier(2, timeout=8)

        class ParallelBackend(MetadataBackend):
            def complete(self, invocation):
                task, context, thread_path = (
                    invocation.task,
                    invocation.context,
                    invocation.thread_path,
                )
                inside.wait()  # globally serializing all backends would time out
                return super().complete(invocation)

        router = RoleRouter(role_config(), backend_factory=ParallelBackend)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(
                router.complete, ProviderRequest.create("first", {"marker": 1})
            )
            second = pool.submit(
                router.complete, ProviderRequest.create("second", {"marker": 2})
            )
            self.assertEqual(first.result(timeout=12).decision, {"marker": 1})
            self.assertEqual(second.result(timeout=12).decision, {"marker": 2})

    def test_backend_factory_runs_once_under_contention(self):
        construct_count = []
        count_lock = threading.Lock()
        simultaneous = threading.Barrier(5, timeout=8)

        def make_backend(cfg):
            with count_lock:
                construct_count.append(1)
            time.sleep(0.025)
            return MetadataBackend(cfg)

        router = RoleRouter(role_config(shared=True), backend_factory=make_backend)

        def call(marker):
            simultaneous.wait()
            result = (
                _provider_response := router.complete(
                    ProviderRequest.create("first", {"marker": marker})
                )
            ).decision
            return result, _provider_response.receipt.model

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(call, i) for i in range(1, 5)]
            simultaneous.wait()
            replies = [f.result(timeout=12) for f in futures]
        self.assertEqual(construct_count, [1])
        self.assertEqual(len(router.instances), 1)
        self.assertEqual(
            sorted(reply[1] for reply in replies),
            ["model-1", "model-2", "model-3", "model-4"],
        )

    def test_failure_metadata_does_not_inherit_other_call_response(self):
        router = RoleRouter(role_config(shared=True), backend_factory=MetadataBackend)
        failure_finished = threading.Event()
        success_finished = threading.Event()

        def failing():
            with self.assertRaisesRegex(ModelError, "synthetic") as failure:
                (
                    _provider_response := router.complete(
                        ProviderRequest.create("first", {"marker": 4, "fail": True})
                    )
                ).decision
            failure_finished.set()
            self.assertTrue(success_finished.wait(5))
            return reported(failure.exception.receipt)

        def succeeding():
            self.assertTrue(failure_finished.wait(5))
            result = (
                _provider_response := router.complete(
                    ProviderRequest.create("second", {"marker": 8})
                )
            ).decision
            success_finished.set()
            return result, reported(_provider_response.receipt)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fail = pool.submit(failing)
            ok = pool.submit(succeeding)
            previous = fail.result(timeout=10)
            result, current = ok.result(timeout=10)
        self.assertEqual(previous[0]["input_tokens"], 4)
        self.assertEqual(previous[2], "response-4")
        self.assertEqual(result, {"marker": 8})
        self.assertEqual(current[0]["input_tokens"], 8)
        self.assertEqual(current[2], "response-8")

    def test_snapshot_does_not_expose_mutable_usage_to_callers(self):
        router = RoleRouter(role_config(), backend_factory=MetadataBackend)
        (
            _provider_response := router.complete(
                ProviderRequest.create("first", {"marker": 3})
            )
        ).decision
        usage = _provider_response.receipt.usage
        usage["input_tokens"] = 999
        self.assertEqual(_provider_response.receipt.usage["input_tokens"], 3)

    def test_direct_sdk_client_metadata_is_invocation_local(self):
        class OfflineSDK:
            def __init__(self):
                self.chat = SimpleNamespace(
                    completions=SimpleNamespace(create=self.create)
                )

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def create(self, **request):
                marker = json.loads(request["messages"][0]["content"])["context"][
                    "marker"
                ]
                return SimpleNamespace(
                    model=request["model"],
                    usage=SimpleNamespace(
                        prompt_tokens=marker, completion_tokens=marker + 1
                    ),
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(
                                content=json.dumps({"marker": marker})
                            ),
                        )
                    ],
                )

        client = build_model_provider(
            {
                "provider": "openai_sdk",
                "base_url": "https://api.example.invalid/v1",
                "model": "offline",
                "api_key_env": "TEST_MODEL_KEY",
            },
            sdk_factory=lambda **kwargs: OfflineSDK(),
            environ={"TEST_MODEL_KEY": "fixture"},
        )
        first_finished = threading.Event()
        second_finished = threading.Event()

        def first():
            response = (
                _provider_response := client.complete(
                    ProviderRequest.create("task", {"marker": 9})
                )
            ).decision
            first_finished.set()
            self.assertTrue(second_finished.wait(5))
            return response, _provider_response.receipt.usage

        def second():
            self.assertTrue(first_finished.wait(5))
            response = (
                _provider_response := client.complete(
                    ProviderRequest.create("task", {"marker": 5})
                )
            ).decision
            second_finished.set()
            return response, _provider_response.receipt.usage

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(first)
            b = pool.submit(second)
            old, new = a.result(timeout=10), b.result(timeout=10)
        self.assertEqual(
            old, ({"marker": 9}, {"prompt_tokens": 9, "completion_tokens": 10})
        )
        self.assertEqual(
            new, ({"marker": 5}, {"prompt_tokens": 5, "completion_tokens": 6})
        )
        self.assertFalse(hasattr(client, "last_usage"))

    def test_direct_antigravity_client_isolates_metadata_and_invalid_call(self):
        class OfflineAntigravity(AntigravityModelProvider):
            async def _run(self, prompt, timeout, secret):
                marker = json.loads(prompt)["context"]["marker"]
                return json.dumps({"marker": marker})

        client = OfflineAntigravity(
            {"provider": "antigravity_sdk", "api_key_env": "MOCK_SDK_KEY"},
            environ={"MOCK_SDK_KEY": "fixture-secret"},
        )
        first_finished = threading.Event()
        second_finished = threading.Event()

        def first():
            response = (
                _provider_response := client.complete(
                    ProviderRequest.create("task", {"marker": 17})
                )
            ).decision
            first_finished.set()
            self.assertTrue(second_finished.wait(5))
            return response, _provider_response.receipt.response_text

        def second():
            self.assertTrue(first_finished.wait(5))
            response = (
                _provider_response := client.complete(
                    ProviderRequest.create("task", {"marker": 23})
                )
            ).decision
            second_finished.set()
            return response, _provider_response.receipt.response_text

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(first)
            b = pool.submit(second)
            old, new = a.result(timeout=10), b.result(timeout=10)
        self.assertEqual(old, ({"marker": 17}, '{"marker": 17}'))
        self.assertEqual(new, ({"marker": 23}, '{"marker": 23}'))

        # A rejected invocation cannot mutate the prior successful receipt.
        (
            _provider_response := client.complete(
                ProviderRequest.create("task", {"marker": 1})
            )
        ).decision
        self.assertEqual(_provider_response.receipt.response_text, '{"marker": 1}')
        client.environ.clear()
        with self.assertRaises(AntigravityAdapterError) as failure:
            (
                _provider_response := client.complete(
                    ProviderRequest.create("task", {"marker": 2})
                )
            ).decision
        self.assertIsNone(failure.exception.receipt)
        self.assertEqual(_provider_response.receipt.response_text, '{"marker": 1}')

    def test_one_recorder_serializes_its_own_session_and_manifest(self):
        entered = threading.Event()
        release = threading.Event()
        next_started = threading.Event()

        class BlockingBackend(MetadataBackend):
            def complete(self, invocation):
                task, context, thread_path = (
                    invocation.task,
                    invocation.context,
                    invocation.thread_path,
                )
                if context["marker"] == 1:
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("fixture timed out")
                return super().complete(invocation)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            router = RoleRouter(role_config(), backend_factory=BlockingBackend)
            recorder = build_model_invocations(router, root)
            recorder_identity = DecisionIdentity.create(research_id="R1")
            recorder_identity = recorder.attach_batch(recorder_identity, root / "batch")

            def subsequent():
                next_started.set()
                return (
                    _decision_result := recorder.invoke(
                        DecisionRequest.create(
                            "second", {"marker": 2}, identity=recorder_identity
                        )
                    )
                ).decision

            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(
                    recorder.invoke,
                    DecisionRequest.create(
                        "first", {"marker": 1}, identity=recorder_identity
                    ),
                )
                try:
                    self.assertTrue(entered.wait(5))
                    second = pool.submit(subsequent)
                    self.assertTrue(next_started.wait(5))
                    time.sleep(0.075)
                    self.assertEqual(
                        sum(
                            row[0]["status"] == "ok"
                            for row in recorder.journal.calls_for(recorder_identity)
                        ),
                        0,
                    )
                finally:
                    release.set()
                self.assertEqual(first.result(timeout=10).decision, {"marker": 1})
                self.assertEqual(second.result(timeout=10), {"marker": 2})
            self.assertEqual(len(recorder.journal.calls_for(recorder_identity)), 2)
            audits = [
                json.loads(p.read_text(encoding="utf-8"))
                for p in (root / "logs" / "model_calls").glob("*.record.json")
            ]
            self.assertEqual(len(audits), 2)
            self.assertEqual(
                {
                    r["task"]: (r["token_in"], r["token_out"], r["model"])
                    for r in audits
                },
                {"first": (1, 2, "model-1"), "second": (2, 3, "model-2")},
            )
            manifest = json.loads(
                (root / "batch" / "model_call_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(len(manifest["calls"]), 2)


if __name__ == "__main__":
    unittest.main()
