"""non-executable research grant, priced envelope and CLI audit."""

import base64
import copy
import json
from datetime import timedelta
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.admission.research import (
    build_research_issuer_request,
    inspect_research_live_readiness,
    verify_research_grant,
)
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from tests.grant_case import GrantCase


class ResearchOnlyGrantTests(GrantCase):
    def test_global_consumer_ack_signature_is_only_an_audit(self):
        from alpha_research.orchestration.authorization.consumption import (
            ACK_CONTEXT as GLOBAL_CONTEXT,
        )
        from alpha_research.orchestration.authorization.consumption import (
            build_global_consumption_request,
            consume_global_research_grant,
            verify_global_consumption_ack,
        )

        before = self.runner.load(self.task_id)
        grant = self.issue()
        handoff = build_global_consumption_request(
            self.runner,
            self.task_id,
            self.model,
            self.policy,
            grant,
            self.operator_trust,
            now=self.now,
        )
        self.assertEqual(handoff["status"], "AWAITING_INDEPENDENT_GLOBAL_CONSUMER")
        claims = handoff["fixed_claims"]
        self.assertEqual(claims["grant_id"], "a" * 32)
        self.assertEqual(claims["model_profile_sha256"], self.claims["model_profile_sha256"])
        self.assertEqual(claims["research_receipt_sha256"], fingerprint_json(grant))
        self.assertEqual(claims["max_model_calls"], 2)
        self.assertFalse(handoff["model_call_authorized"])
        self.assertFalse(handoff["global_single_use_attested"])
        consumer_key = Ed25519PrivateKey.generate()
        consumer_pub = base64.b64encode(
            consumer_key.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw
            )
        ).decode()
        consumer_trust = {
            "schema_version": 1,
            "consumers": {
                "independent-consumer-test": {
                    "key_id": "consumption-test-key",
                    "public_key_b64": consumer_pub,
                    "enabled": True,
                    "operation": "consume_research_grant_once",
                }
            },
            "revoked_consumptions": [],
        }
        claims = {
            **handoff["fixed_claims"],
            "consumer_id": "independent-consumer-test",
            "key_id": "consumption-test-key",
            "consumption_id": "d" * 32,
            "ledger_id": "remote-ledger-test",
            "ledger_sequence": 13,
            "consumed_at": (self.now - timedelta(seconds=20)).isoformat(),
            "expires_at": (self.now + timedelta(minutes=1)).isoformat(),
            "outcome": "CONSUMED_ONCE",
        }

        def signed(current):
            return {
                "claims": current,
                "signature": base64.b64encode(
                    consumer_key.sign(GLOBAL_CONTEXT + canonical_json_bytes(current))
                ).decode(),
            }

        def verify(ack, trusted=consumer_trust):
            return verify_global_consumption_ack(
                self.runner,
                self.task_id,
                self.model,
                self.policy,
                grant,
                self.operator_trust,
                ack,
                trusted,
                now=self.now,
            )

        result = verify(signed(claims))
        self.assertEqual(result["status"], "GLOBAL_ACK_SIGNATURE_VERIFIED_AUDIT_ONLY")
        self.assertFalse(result["global_single_use_attested"])
        self.assertFalse(result["model_call_authorized"])
        self.assertFalse(result["brain_read_authorized"])
        self.assertFalse(result["permission_to_dispatch"])
        self.assertFalse(self.ready()["permission_to_dispatch"])
        self.assertEqual(self.sdk()["worst_case_request_usd_micros"], 5000)
        self.assertEqual(before, self.runner.load(self.task_id))
        for changed in (
            {"grant_id": "e" * 32},
            {"task_id": "f" * 32},
            {"research_scope_sha256": "f" * 64},
            {"model_profile_sha256": "f" * 64},
            {"operator_approval_id": "f" * 32},
            {"max_total_cost_usd_micros": 15001},
            {"ledger_sequence": True},
            {"outcome": "APPROVED_FOR_SIMULATION"},
            {"consumed_at": (self.now + timedelta(seconds=2)).isoformat()},
            {"expires_at": (self.now + timedelta(minutes=5)).isoformat()},
        ):
            with self.subTest(change=changed):
                with self.assertRaises(ResearchControlError):
                    verify(signed({**claims, **changed}))
        wrong = signed(claims)
        wrong["signature"] = "invalid"
        with self.assertRaisesRegex(ResearchControlError, "signature invalid"):
            verify(wrong)
        revoked = {**consumer_trust, "revoked_consumptions": ["d" * 32]}
        with self.assertRaisesRegex(ResearchControlError, "revoked"):
            verify(signed(claims), revoked)
        with self.assertRaisesRegex(ResearchControlError, "not configured"):
            consume_global_research_grant()

    def test_openai_sdk_plan_and_provider_usage_audit_never_dispatch(self):
        from alpha_research.orchestration.governance.provider import (
            build_research_sdk_request_plan,
            dispatch_paid_research_model,
            inspect_research_sdk_usage,
        )

        before = self.runner.load(self.task_id)
        plan = build_research_sdk_request_plan(
            self.runner,
            self.task_id,
            self.model,
            self.policy,
            self.issue(),
            self.operator_trust,
            task_name="construct_super",
            declared_input_tokens=700,
            max_output_tokens=900,
            now=self.now,
        )
        self.assertEqual(plan["status"], "SDK_REQUEST_SHAPE_VALIDATED_NOT_EXECUTABLE")
        self.assertEqual(plan["fixed_sdk_options"]["max_tokens"], 900)
        self.assertEqual(plan["fixed_sdk_options"]["stream"], False)
        self.assertEqual(plan["fixed_sdk_options"]["n"], 1)
        self.assertEqual(set(plan["fixed_sdk_options"]), {"model", "max_tokens", "stream", "n"})
        self.assertEqual(plan["provider"], "openai_sdk")
        self.assertEqual(plan["task_id"], self.task_id)
        self.assertEqual(plan["worst_case_request_usd_micros"], 5000)
        self.assertFalse(plan["provider_tokenizer_attested"])
        self.assertFalse(plan["model_call_authorized"])
        self.assertFalse(plan["permission_to_dispatch"])
        usage = inspect_research_sdk_usage(
            plan, {"prompt_tokens": 600, "completion_tokens": 800, "total_tokens": 1400}
        )
        self.assertEqual(usage["status"], "PROVIDER_REPORTED_USAGE_WITHIN_DECLARED_CAPS_AUDIT_ONLY")
        self.assertFalse(usage["provider_usage_reconciled"])
        for u, expected in (
            (None, "PROVIDER_USAGE_UNKNOWN_RECONCILIATION_REQUIRED"),
            (
                {"prompt_tokens": 600, "completion_tokens": 800},
                "PROVIDER_USAGE_UNKNOWN_RECONCILIATION_REQUIRED",
            ),
            (
                {"prompt_tokens": 701, "completion_tokens": 800, "total_tokens": 1501},
                "PROVIDER_TOKEN_CEILING_VIOLATION",
            ),
            (
                {"prompt_tokens": 600, "completion_tokens": 901, "total_tokens": 1501},
                "PROVIDER_TOKEN_CEILING_VIOLATION",
            ),
            (
                {"prompt_tokens": True, "completion_tokens": 800, "total_tokens": 801},
                "PROVIDER_USAGE_UNKNOWN_RECONCILIATION_REQUIRED",
            ),
        ):
            with self.subTest(usage=u):
                self.assertEqual(inspect_research_sdk_usage(plan, u)["status"], expected)
        for task_name, in_tokens, out_tokens in (
            ("optimize_alpha", 700, 900),
            ("construct_super", 1001, 900),
            ("construct_super", 700, 1001),
            ("construct_super", True, 900),
        ):
            with self.subTest(task=task_name, tin=in_tokens, tout=out_tokens):
                with self.assertRaises(ResearchControlError):
                    build_research_sdk_request_plan(
                        self.runner,
                        self.task_id,
                        self.model,
                        self.policy,
                        self.issue(),
                        self.operator_trust,
                        task_name=task_name,
                        declared_input_tokens=in_tokens,
                        max_output_tokens=out_tokens,
                        now=self.now,
                    )
        with self.assertRaisesRegex(ResearchControlError, "independently attested"):
            dispatch_paid_research_model()
        self.assertEqual(before, self.runner.load(self.task_id))

    def test_issuer_request_pins_scope_roles_and_budget_without_credentials(self):
        before = self.runner.load(self.task_id)
        request = build_research_issuer_request(self.runner, self.task_id, self.model, self.policy)
        self.assertEqual(request["status"], "AWAITING_INDEPENDENT_RESEARCH_APPROVAL")
        self.assertEqual(
            request["fixed_claims"]["scope"],
            {
                "region": "USA",
                "delay": 1,
                "universe": "TOP3000",
                "instrument_type": "EQUITY",
            },
        )
        claims = request["fixed_claims"]
        self.assertEqual(claims["task_id"], self.task_id)
        self.assertEqual(claims["model_profile_sha256"], fingerprint_json(self.model))
        self.assertEqual(claims["model_governance_policy_sha256"], fingerprint_json(self.policy))
        self.assertEqual(claims["request_sha256"], self.runner.consent_snapshot(self.task_id)["request_sha256"])
        self.assertFalse(request["permission_to_dispatch"])
        self.assertEqual(self.preview(), request)
        self.assertEqual(before["budget"]["used"], 0)
        self.assertEqual(request["fixed_claims"]["max_model_calls"], 2)
        self.assertIsNone(request["fixed_claims"]["max_reported_tokens"])
        self.assertFalse(request["fixed_claims"]["allow_brain_simulation"])
        self.assertFalse(request["fixed_claims"]["allow_alpha_submission"])
        self.assertFalse(request["model_call_authorized"])
        self.assertFalse(request["provider_price_independently_attested"])
        self.assertNotIn("api_key", json.dumps(request).lower())
        claims.clear()
        self.assertEqual(self.preview()["fixed_claims"]["workflow"], "super")
        self.assertEqual(before, self.runner.load(self.task_id))

    def test_issuer_rejects_unknown_task_and_configuration_drift(self):
        for changes in (
            {"task_id": uuid4().hex},
            {"model": {}},
            {"model": dict(self.model, default_role="foreign")},
            {"policy": dict(self.policy, max_calls=3)},
        ):
            with self.subTest(changes=tuple(changes)), self.assertRaises(ResearchControlError):
                self.preview(**changes)

    def test_valid_ed25519_signature_is_audit_only_not_production_grant(self):
        before = self.runner.load(self.task_id)
        result = self.verify()
        self.assertEqual(result["status"], "EXTERNAL_RESEARCH_SIGNATURE_VERIFIED_AUDIT_ONLY")
        self.assertTrue(result["signature_verified"])
        self.assertFalse(result["permission_to_dispatch"])
        self.assertEqual(result["cost_envelope"]["worst_case_usd_micros"], 12_000)
        self.assertEqual(result["cost_envelope"]["approved_usd_micros"], 15_000)
        self.assertFalse(result["trusted_issuer_independently_provisioned"])
        self.assertFalse(result["pricing_provenance_independently_verified"])
        self.assertFalse(result["single_use_grant_consumed"])
        self.assertFalse(result["model_call_authorized"])
        self.assertFalse(result["brain_simulation_authorized"])
        self.assertFalse(result["alpha_submission_authorized"])

        self.assertEqual(before, self.runner.load(self.task_id))
        readiness = inspect_research_live_readiness(
            self.runner,
            self.task_id,
            self.model,
            self.policy,
            config_source="user_config",
            receipt=self.issue(),
            trust_policy=self.operator_trust,
        )
        self.assertEqual(readiness["status"], "RESEARCH_LIVE_BLOCKED")
        self.assertIn(
            "RESEARCH_LOCAL_SIGNATURE_ONLY_NOT_INDEPENDENTLY_ATTESTED",
            readiness["blockers"],
        )
        self.assertIn("RESEARCH_PAID_MODEL_ADAPTER_DISABLED", readiness["blockers"])
        self.assertFalse(readiness["brain_read_authorized"])
        self.assertFalse(readiness["live_research_authorized"])
        self.assertFalse(readiness["model_call_authorized"])
        self.assertEqual(before, self.runner.load(self.task_id))

    def test_old_signed_token_encoding_remains_verifiable_without_rewriting(self):
        old_claims = {**self.claims, "max_reported_tokens": self.policy["max_reported_tokens"]}
        receipt = self.issue(**old_claims)
        original = canonical_json_bytes(receipt)
        result = verify_research_grant(
            self.runner, self.task_id, self.model, self.policy, receipt, self.operator_trust, now=self.now
        )
        self.assertTrue(result["signature_verified"])
        self.assertFalse(result["model_call_authorized"])
        self.assertEqual(canonical_json_bytes(receipt), original)
        with self.assertRaises(ResearchControlError):
            self.verify(self.issue(max_reported_tokens=old_claims["max_reported_tokens"] + 1))

    def test_missing_receipt_and_defaults_leave_live_preparation_blocked(self):
        before = self.runner.load(self.task_id)
        result = inspect_research_live_readiness(
            self.runner,
            self.task_id,
            self.model,
            self.policy,
            config_source="builtin_offline_defaults",
        )
        self.assertEqual(result["status"], "RESEARCH_LIVE_BLOCKED")
        self.assertIn("RESEARCH_OFFLINE_DEFAULTS_NOT_LIVE_CONFIG", result["blockers"])
        self.assertIn("RESEARCH_ONLY_GRANT_NOT_INDEPENDENTLY_PROVISIONED", result["blockers"])
        self.assertIsNone(result["grant_verification"])
        self.assertFalse(result["provider_invoked"])
        self.assertFalse(result["brain_invoked"])
        self.assertEqual(before, self.runner.load(self.task_id))

    def test_rejects_expiry_replay_source_and_cross_operation(self):
        mutations = [
            {"issued_at": (self.now + timedelta(minutes=1)).isoformat()},
            {"expires_at": (self.now - timedelta(seconds=1)).isoformat()},
            {"expires_at": (self.now + timedelta(hours=2)).isoformat()},
            {
                "scope": {
                    "region": "CHN",
                    "delay": 1,
                    "universe": "TOP3000",
                    "instrument_type": "EQUITY",
                }
            },
            {"operation": "brain_simulation"},
            {"workflow": "regular"},
            {"issuer_id": "untrusted"},
            {"scope": {"region": "USA"}},
            {"scope": dict(self.claims["scope"], universe="OTHER")},
            {"scope": dict(self.claims["scope"], delay=0)},
            {"proposal_sha256": None},
            {"proposal_sha256": "f" * 64},
            {"request_sha256": "invalid"},
            {"model_profile_sha256": fingerprint_json({"provider": "mock"})},
            {"allow_brain_simulation": True},
            {"allow_alpha_submission": True},
            {"max_model_calls": 3},
            {"model_profile_sha256": "a" * 64},
            {"request_sha256": "a" * 64},
            {"task_id": "f" * 32},
            {"currency": "EUR"},
            {"price_evidence_sha256": "invalid"},
            {"max_total_cost_usd_micros": 1000},
            {"max_total_cost_usd_micros": 1},
            {"max_total_cost_usd_micros": True},
            {"max_total_cost_usd_micros": 100_000_001},
            {"max_input_tokens_per_call": 2001},
        ]
        for update in mutations:
            with self.subTest(update=update):
                candidate = {**self.claims, **update}
                with self.assertRaises(ResearchControlError):
                    self.verify(self.issue(**candidate))
                self.assertEqual(self.runner.load(self.task_id)["status"], "CREATED")
        revoked = {**self.operator_trust, "revoked_grants": ["a" * 32]}
        with self.assertRaisesRegex(ResearchControlError, "revoked"):
            self.verify(trust=revoked)
        switched = copy.deepcopy(self.operator_trust)
        switched["issuers"]["operator"]["operations"] = ["brain_simulation"]
        with self.assertRaisesRegex(ResearchControlError, "not trusted"):
            self.verify(trust=switched)
        invalid_signature = self.issue()
        invalid_signature["signature"] = "bad"
        with self.assertRaisesRegex(ResearchControlError, "signature invalid"):
            verify_research_grant(
                self.runner,
                self.task_id,
                self.model,
                self.policy,
                invalid_signature,
                self.operator_trust,
                now=self.now,
            )

    def test_corrupt_audit_cannot_form_valid_runtime_plan(self):
        from alpha_research.orchestration.governance.provider import (
            build_research_sdk_request_plan,
        )

        with self.assertRaises(ResearchControlError):
            build_research_sdk_request_plan(
                self.runner,
                self.task_id,
                self.model,
                self.policy,
                dict(self.receipt, signature="invalid"),
                self.operator_trust,
                task_name="construct_super",
                declared_input_tokens=700,
                max_output_tokens=900,
                now=self.now,
            )

    def test_model_cost_preflight_is_never_executable(self):
        from alpha_research.orchestration.governance.cost import (
            inspect_model_request_cost,
        )

        before = self.runner.load(self.task_id)
        result = inspect_model_request_cost(
            self.runner,
            self.task_id,
            self.model,
            self.policy,
            self.issue(),
            self.operator_trust,
            input_tokens=700,
            max_output_tokens=900,
            now=self.now,
        )
        self.assertEqual(result["status"], "MODEL_REQUEST_ENVELOPE_VALIDATED_NOT_EXECUTABLE")
        self.assertEqual(result["worst_case_request_usd_micros"], 5_000)
        self.assertFalse(result["model_call_authorized"])
        self.assertFalse(result["permission_to_dispatch"])
        self.assertFalse(result["provider_output_hard_limit_attested"])
        self.assertFalse(result["provider_pricing_attested"])
        self.assertEqual(before, self.runner.load(self.task_id))
        for field, amount in (
            ("input_tokens", 1001),
            ("max_output_tokens", 1001),
            ("input_tokens", True),
            ("max_output_tokens", 0),
        ):
            args = {"input_tokens": 700, "max_output_tokens": 900}
            args[field] = amount
            with self.subTest(field=field, amount=amount):
                with self.assertRaises(ResearchControlError):
                    inspect_model_request_cost(
                        self.runner,
                        self.task_id,
                        self.model,
                        self.policy,
                        self.issue(),
                        self.operator_trust,
                        now=self.now,
                        **args,
                    )

    def test_approval_cannot_be_transferred_to_a_different_task(self):
        self.consumed()
        with self.assertRaises(ResearchControlError):
            self.consume(grant_id="8" * 32)
        other = self.another_task(objective="another")
        next_claims = self.preview(task_id=other["task_id"])["fixed_claims"]
        self.assertNotEqual(next_claims["task_id"], self.task_id)
        self.assertNotEqual(next_claims["proposal_sha256"], self.claims["proposal_sha256"])
        with self.assertRaises(ResearchControlError):
            self.verify(task_id=other["task_id"])

    def test_authority_transactions_never_accept_the_research_database(self):
        from alpha_research.orchestration.authority.postgresql import authority_transaction

        for options in ({}, {"write": True}, {"initialize": True}):
            with self.subTest(options=options), self.assertRaises(ResearchControlError):
                with authority_transaction(self.dsn + " user=postgres", **options):
                    self.fail("research database accepted as authority")

    def test_two_concurrent_local_claims_cannot_consume_twice(self):
        self.contest(distinct=True)
