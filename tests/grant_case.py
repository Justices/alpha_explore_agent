"""offline trust-boundary integration and negative-permission tests."""

from uuid import uuid4
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.admission.research import verify_research_grant, inspect_research_live_readiness
from alpha_research.orchestration.authority.grants import ReferenceExternalGrantLedger
from alpha_research.orchestration.authority.spend import ReferenceExternalSpendLedger
from alpha_research.orchestration.authority.canary import ReferenceResearchCanaryControl
from alpha_research.orchestration.release.gate import inspect_production_release_gate
from alpha_research.orchestration.release.research import inspect_research_release_gate
from tests.postgresql_instance import isolated_authority, fixture_target
from alpha_research.application.task_composition import open_database_supervisor
from alpha_research.domain.task_execution import TaskRegistration
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION

import base64
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from alpha_research.agents.registry import bundled_registry_path
from alpha_research.orchestration.authorization.consumption import (
    ACK_CONTEXT as CONSUMER_CONTEXT,
)
from alpha_research.orchestration.authorization.consumption import (
    build_global_consumption_request,
)
from alpha_research.orchestration.admission.research import GRANT_CONTEXT
from alpha_research.orchestration.admission.research import (
    build_research_issuer_request,
)
from alpha_research.orchestration.governance.provider import (
    build_research_sdk_request_plan,
)
from alpha_research.application.model_setup import prepare_registered_model_runtime
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json


def _pub(private):
    return base64.b64encode(
        private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
    ).decode()


from functools import cached_property
from tests.postgresql_instance import regression_cluster


class GrantCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn, cls.admin = regression_cluster()

    @cached_property
    def authority(self):
        return isolated_authority(self)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        project, account = uuid4(), uuid4()
        self.admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (project, project.hex))
        self.admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type,
                              runtime_id,reconciled) VALUES(%s,'https://fixture.invalid',%s,'LIVE','test-runtime',true)""",
                           (account, account.hex*2))
        env = {"ALPHA_RESEARCH_DB_PROJECT": project.hex, "ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE": account.hex*2,
               "ALPHA_RESEARCH_DB_TARGET": fixture_target(self.admin),
               "ALPHA_RESEARCH_DB_ORIGIN": "https://fixture.invalid", "ALPHA_RESEARCH_DB_SOURCE": "LIVE",
               "ALPHA_RESEARCH_DB_SUPERVISOR_DSN": self.dsn + " user=task_supervisor"}
        self.runner = self.enterContext(open_database_supervisor(environment=env))
        prepared = prepare_registered_model_runtime(
            {
                "model_governance": {
                    "max_calls": 2,
                    "max_reported_tokens": 6000,
                    "failover": "manual",
                }
            },
            {"research_lead": "deepseek", "research_executor": "deepseek"},
            bundled_registry_path(),
        )
        self.model = prepared["model"]
        self.policy = prepared["model_governance"]
        spec = dict(operation_id=uuid4().hex, workspace_id=str(uuid4()), layout="isolated", slots=1,
                    contract_version=RESEARCH_CONTRACT_VERSION, business_research_id=uuid4().hex, region="USA")
        request = dict(workflow="super", objective="offline final", region="USA", delay=1, universe="TOP3000",
                       max_simulations=1, max_iterations=1)
        task = self.runner.register(TaskRegistration(spec, request, prepared, self.policy))
        self.spec, self.request, self.prepared = spec, request, prepared
        self.task = task
        self.task_id = task["task_id"]
        self.now = datetime.now(timezone.utc)
        self.operator_private = Ed25519PrivateKey.generate()
        self.operator_trust = {
            "schema_version": 1,
            "revoked_grants": [],
            "issuers": {
                "operator": {
                    "key_id": "operator-key",
                    "public_key_b64": _pub(self.operator_private),
                    "enabled": True,
                    "operations": ["research_prepare_model_readonly"],
                }
            },
        }
        fixed = build_research_issuer_request(
            self.runner, self.task_id, self.model, self.policy
        )["fixed_claims"]
        self.tariff = {
            "currency": "USD",
            "input_rate_micros_per_million": 2_000_000,
            "output_rate_micros_per_million": 4_000_000,
            "billing_unit": "TOKENS_PER_MILLION",
        }
        self.claims = {
            **fixed,
            "grant_id": "a" * 32,
            "issuer_id": "operator",
            "key_id": "operator-key",
            "operator_approval_id": "b" * 32,
            "issued_at": (self.now - timedelta(seconds=10)).isoformat(),
            "expires_at": (self.now + timedelta(minutes=10)).isoformat(),
            "price_evidence_sha256": fingerprint_json(self.tariff),
            "currency": "USD",
            "input_rate_micros_per_million": 2_000_000,
            "output_rate_micros_per_million": 4_000_000,
            "max_input_tokens_per_call": 1000,
            "max_output_tokens_per_call": 1000,
            "max_total_cost_usd_micros": 15_000,
        }
        self.receipt = {
            "claims": self.claims,
            "signature": base64.b64encode(
                self.operator_private.sign(
                    GRANT_CONTEXT + canonical_json_bytes(self.claims)
                )
            ).decode(),
        }
        self.consumer_private = Ed25519PrivateKey.generate()
        self.consumer_trust = {
            "schema_version": 1,
            "consumers": {
                "consumer": {
                    "key_id": "consumer-key",
                    "public_key_b64": _pub(self.consumer_private),
                    "enabled": True,
                    "operation": "consume_research_grant_once",
                }
            },
            "revoked_consumptions": [],
        }
        fixed_consumer = build_global_consumption_request(
            self.runner,
            self.task_id,
            self.model,
            self.policy,
            self.receipt,
            self.operator_trust,
            now=self.now,
        )["fixed_claims"]
        self.ack_claims = {
            **fixed_consumer,
            "consumer_id": "consumer",
            "key_id": "consumer-key",
            "consumption_id": "d" * 32,
            "ledger_id": "remote-ledger",
            "ledger_sequence": 1,
            "consumed_at": (self.now - timedelta(seconds=10)).isoformat(),
            "expires_at": (self.now + timedelta(seconds=60)).isoformat(),
            "outcome": "CONSUMED_ONCE",
        }
        self.ack = {
            "claims": self.ack_claims,
            "signature": base64.b64encode(
                self.consumer_private.sign(
                    CONSUMER_CONTEXT + canonical_json_bytes(self.ack_claims)
                )
            ).decode(),
        }

    def external(self, domain, operation, fields):
        private = Ed25519PrivateKey.generate()
        claims = {
            "schema_version": 1,
            "operation": operation,
            "evidence_id": "e" * 32,
            "task_id": self.task_id,
            "research_receipt_sha256": fingerprint_json(self.receipt),
            "issuer_id": "external-auditor",
            "key_id": "external-key",
            "issued_at": (self.now - timedelta(seconds=10)).isoformat(),
            "expires_at": (self.now + timedelta(minutes=1)).isoformat(),
            **fields,
        }
        evidence = {
            "claims": claims,
            "signature": base64.b64encode(
                private.sign(
                    ("alpha_research/" + domain + "/v1:").encode()
                    + canonical_json_bytes(claims)
                )
            ).decode(),
        }
        trust = {
            "schema_version": 1,
            "revoked_evidence": [],
            "issuers": {
                "external-auditor": {
                    "key_id": "external-key",
                    "public_key_b64": _pub(private),
                    "enabled": True,
                    "operations": [operation],
                }
            },
        }
        return evidence, trust

    def ledger(self):
        return self.external(
            "research-grant-ledger",
            "read_research_grant_ledger",
            {
                "grant_id": "a" * 32,
                "consumption_id": "d" * 32,
                "ack_sha256": fingerprint_json(self.ack),
                "ledger_id": "remote-ledger",
                "ledger_sequence": 1,
                "consumer_id": "consumer",
                "remote_grant_state": "CONSUMED_ONCE",
                "readback_source": "REMOTE_LEDGER",
            },
        )

    def driver(self):
        from alpha_research.integrations.brain.catalog_contract import (
            inspect_catalog_read_contract,
        )

        catalog = inspect_catalog_read_contract(self.runner, self.task_id)
        return self.external(
            "research-driver-session",
            "observe_research_driver_session",
            {
                "scope": catalog["scope"],
                "source_alpha_id": None,
                "allowed_read_actions": catalog["allowed_read_actions"],
                "session_id": "read-only-session",
                "platform_account_sha256": "1" * 64,
                "driver_build_sha256": "2" * 64,
                "grant_ack_sha256": fingerprint_json(self.ack),
                "session_status": "AUTHENTICATED_READ_ONLY",
            },
        )

    def price(self):
        sdk = build_research_sdk_request_plan(
            self.runner,
            self.task_id,
            self.model,
            self.policy,
            self.receipt,
            self.operator_trust,
            task_name="construct_super",
            declared_input_tokens=700,
            max_output_tokens=900,
            now=self.now,
        )
        evidence, trust = self.external(
            "research-model-price",
            "observe_research_model_tariff",
            {
                "tariff": self.tariff,
                "tariff_sha256": fingerprint_json(self.tariff),
                "backend_model": sdk["fixed_sdk_options"]["model"],
                "model_profile_sha256": self.claims["model_profile_sha256"],
                "sdk_request_sha256": fingerprint_json(sdk["fixed_sdk_options"]),
                "price_status": "PUBLISHED_TARIFF",
            },
        )
        return evidence, trust

    def readback(self, status="SETTLED", *, completion=800):
        return self.external(
            "research-model-readback",
            "observe_research_model_outcome",
            {
                "grant_ack_sha256": fingerprint_json(self.ack),
                "model_attempt_id": "f" * 32,
                "provider_operation_id": "remote-provider-op",
                "remote_status": status,
                "prompt_tokens": 700,
                "completion_tokens": completion,
                "total_tokens": 700 + completion,
                "charged_usd_micros": 4_600,
                "readback_source": "REMOTE_PROVIDER_READBACK",
            },
        )

    def another_task(self, **changes):
        spec = dict(self.spec, operation_id=uuid4().hex, business_research_id=uuid4().hex)
        return self.runner.register(TaskRegistration(spec, dict(self.request, **changes), self.prepared, self.policy))

    def issue(self, **changes):
        claims = dict(self.claims, **changes)
        signature = self.operator_private.sign(GRANT_CONTEXT + canonical_json_bytes(claims))
        return {"claims":claims,"signature":base64.b64encode(signature).decode()}

    def preview(self, **options):
        return build_research_issuer_request(self.runner, options.get("task_id",self.task_id),
                                             options.get("model",self.model), options.get("policy",self.policy))

    def verify(self, receipt=None, *, trust=None, task_id=None, now=None):
        return verify_research_grant(self.runner,task_id or self.task_id,self.model,self.policy,
                                     receipt or self.receipt, trust or self.operator_trust,now=now or self.now)

    def deny(self, **changes):
        with self.assertRaises(ResearchControlError):
            self.verify(self.issue(**changes))
        self.assertEqual(self.runner.load(self.task_id)["status"],"CREATED")

    def service(self, *, arm=False):
        return ReferenceExternalGrantLedger(self.authority,signer=self.consumer_private,
            operator_trust=self.operator_trust,consumer_id="consumer",key_id="consumer-key",
            ledger_id="remote-ledger",require_canary_arm=arm)

    def handoff(self, receipt=None):
        return build_global_consumption_request(self.runner,self.task_id,self.model,self.policy,
                                                receipt or self.receipt,self.operator_trust,now=self.now)

    def consume(self, **changes):
        receipt = self.issue(**changes)
        handoff = self.handoff(receipt)
        return self.service().consume_once(handoff,receipt,now=self.now)

    def observe(self):
        return self.service().read_consumption(self.claims["grant_id"])

    def consumed(self):
        self.service().initialize_schema()
        ack = self.consume()
        self.assertEqual(self.observe()["ack"],ack)
        self.assertFalse(self.observe()["dispatch_authorized"])
        return ack

    def contest(self, *, distinct=False):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        self.service().initialize_schema()
        barrier=Barrier(2)
        def compete(index):
            barrier.wait(10)
            try:
                return self.consume(grant_id="9"*32) if distinct and index else self.consume()
            except ResearchControlError:
                return None
        with ThreadPoolExecutor(2) as workers:
            results=list(workers.map(compete,range(2)))
        self.assertEqual(sum(r is not None for r in results),1)

    def spend(self, cap=15000, *, arm=False):
        return ReferenceExternalSpendLedger(self.authority,grant_id=self.claims["grant_id"],max_model_calls=2,
                    max_total_cost_usd_micros=15000,global_max_total_cost_usd_micros=cap,require_canary_arm=arm)

    def reserve(self, ledger, **changes):
        fields=dict(task_id=self.task_id,attempt_id="e"*32,worst_case_usd_micros=6000)
        return ledger.reserve_once(**{**fields,**changes})

    def stop(self):
        control=ReferenceResearchCanaryControl(self.authority)
        control.initialize_schema()
        control.trigger_stop()
        return control

    def ready(self, source="user_config", **kwargs):
        return inspect_research_live_readiness(self.runner,self.task_id,self.model,self.policy,config_source=source,**kwargs)

    def release(self, **reports):
        return inspect_research_release_gate(self.runner,self.task_id,**reports)

    def production(self, **reports):
        return inspect_production_release_gate(self.runner,self.task_id,self.model,self.policy,config_source="user_config",**reports)

    def consume_in_children(self, *, crash=False):
        import subprocess
        import sys
        import json
        from concurrent.futures import ThreadPoolExecutor

        program = """
import json,sys,os
from datetime import datetime
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from alpha_research.orchestration.authority.grants import ReferenceExternalGrantLedger
from alpha_research.errors import ResearchControlError
handoff,receipt,trust,clock,crash=json.load(sys.stdin)
ledger=ReferenceExternalGrantLedger(os.environ["ALPHA_RESEARCH_DB_AUTHORITY_DSN"],
    signer=Ed25519PrivateKey.generate(), operator_trust=trust,consumer_id="consumer",key_id="consumer-key",
    ledger_id="remote-ledger")
try:
    ledger.consume_once(handoff,receipt,now=datetime.fromisoformat(clock))
except ResearchControlError:
    sys.exit(3)
if crash:
    os._exit(17)
"""
        self.service().initialize_schema()
        def invoke(i):
            receipt=self.issue(grant_id=("a" if not i else "9")*32)
            body=[self.handoff(receipt),receipt,self.operator_trust,self.now.isoformat(),crash]
            return subprocess.run([sys.executable,"-c",program],input=json.dumps(body),text=True,
                                  timeout=45, capture_output=True).returncode
        if crash:
            self.assertEqual(invoke(0),17)
            self.assertEqual(self.observe()["status"],"CONSUMED_ONCE")
            self.assertEqual([invoke(i) for i in (0,1)],[3,3])
        else:
            with ThreadPoolExecutor(2) as threads:
                self.assertCountEqual(threads.map(invoke,range(2)),[0,3])

    def sdk(self, **changes):
        from alpha_research.orchestration.governance.provider import build_research_sdk_request_plan
        params=dict(task_name="construct_super", declared_input_tokens=700, max_output_tokens=900, now=self.now)
        params.update(changes)
        return build_research_sdk_request_plan(self.runner,self.task_id,self.model,self.policy,
                                               self.receipt,self.operator_trust,**params)
