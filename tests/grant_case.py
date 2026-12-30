"""offline trust-boundary integration and negative-permission tests."""

import json
from functools import cached_property
from uuid import uuid4
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.authority.grants import ReferenceExternalGrantLedger
from alpha_research.orchestration.authority.spend import ReferenceExternalSpendLedger
from alpha_research.orchestration.authority.canary import ReferenceResearchCanaryControl
from tests.postgresql_instance import isolated_authority, regression_cluster

import base64
import unittest
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from alpha_research.orchestration.authority.grants import consumption_claims
from alpha_research.orchestration.admission.research import GRANT_CONTEXT
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json


def _pub(private):
    return base64.b64encode(
        private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
    ).decode()


class GrantCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn, cls.admin = regression_cluster()

    @cached_property
    def authority(self):
        return isolated_authority(self)

    def setUp(self):
        self.task_id = uuid4().hex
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
        self.claims = {
            "schema_version": 1, "operation": "research_prepare_model_readonly",
            "task_id": self.task_id, "workflow": "super",
            "scope": {"region": "USA", "delay": 1, "universe": "TOP3000", "instrument_type": "EQUITY"},
            "request_sha256": "1"*64, "proposal_sha256": "2"*64,
            "model_profile_sha256": "3"*64, "model_governance_policy_sha256": "4"*64,
            "max_model_calls": 2, "max_reported_tokens": None,
            "allow_brain_simulation": False, "allow_alpha_submission": False,
            "grant_id": "a" * 32,
            "issuer_id": "operator",
            "key_id": "operator-key",
            "operator_approval_id": "b" * 32,
            "issued_at": (self.now - timedelta(seconds=10)).isoformat(),
            "expires_at": (self.now + timedelta(minutes=10)).isoformat(),
            "price_evidence_sha256": "5"*64,
            "currency": "USD",
            "input_rate_micros_per_million": 2_000_000,
            "output_rate_micros_per_million": 4_000_000,
            "max_input_tokens_per_call": 1000,
            "max_output_tokens_per_call": 1000,
            "max_total_cost_usd_micros": 15_000,
        }
        self.receipt = self.issue()
        self.consumer_private = Ed25519PrivateKey.generate()

    def issue(self, **changes):
        claims = dict(self.claims, **changes)
        signature = self.operator_private.sign(GRANT_CONTEXT + canonical_json_bytes(claims))
        return {"claims":claims,"signature":base64.b64encode(signature).decode()}

    def service(self, *, arm=False, trust=None):
        return ReferenceExternalGrantLedger(self.authority,signer=self.consumer_private,
            operator_trust=self.operator_trust if trust is None else trust, consumer_id="consumer",key_id="consumer-key",
            ledger_id="remote-ledger",require_canary_arm=arm)

    def handoff(self, receipt=None):
        fixed = consumption_claims(receipt or self.receipt)
        return {"status": "AWAITING_INDEPENDENT_GLOBAL_CONSUMER", "fixed_claims": fixed,
                "fixed_claims_sha256": fingerprint_json(fixed)}

    def consume(self, **changes):
        receipt = self.issue(**changes)
        handoff = self.handoff(receipt)
        return self.service().consume_once(handoff,receipt,now=self.now)

    def observe(self):
        from contextlib import closing
        from alpha_research.state.postgresql.authority import AuthorityDatabase

        with closing(AuthorityDatabase(self.authority)) as db, db.grants() as records:
            return records.consumed(self.claims["grant_id"])

    def consumed(self):
        self.service().initialize_schema()
        ack = self.consume()
        row, revoked = self.observe()
        self.assertFalse(revoked)
        self.assertEqual(json.loads(row.ack), ack)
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
            self.assertIsNotNone(self.observe()[0].ack)
            self.assertEqual([invoke(i) for i in (0,1)],[3,3])
        else:
            with ThreadPoolExecutor(2) as threads:
                self.assertCountEqual(threads.map(invoke,range(2)),[0,3])
