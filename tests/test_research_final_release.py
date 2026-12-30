"""Grant consumption, service permissions, recovery and release gates."""

import json
from functools import cached_property
from tests.grant_case import GrantCase, _pub

import os
from tests.postgresql_instance import temporary_postgres

import base64
import copy
import unittest
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.evidence.attestation import (
    inspect_signed_research_evidence,
)
from alpha_research.orchestration.recovery.remote import (
    inspect_research_remote_reconciliation,
)
from alpha_research.orchestration.release.research import inspect_research_release_gate
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json


@unittest.skipUnless(os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN"), "isolated PostgreSQL binaries not configured")
class ResearchAuthorityAndReleaseTests(GrantCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn, cls.admin = cls.enterClassContext(temporary_postgres(task_services=True))

    def setUp(self):
        super().setUp()
        # Deployment tests may resolve the authority through the isolated environment.
        self.authority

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

    @cached_property
    def ack(self):
        return self.consumed()

    def test_unknown_failed_and_overlimit_are_never_retried(self):
        for remote, output, expected in (
            ("SETTLED", 800, "REMOTE_SETTLED_SIGNATURE_VERIFIED_AUDIT_ONLY"),
            ("NOT_FOUND", 800, "RECONCILIATION_REQUIRED_REMOTE_OUTCOME_UNCERTAIN"),
            ("IN_FLIGHT", 800, "RECONCILIATION_REQUIRED_REMOTE_OUTCOME_UNCERTAIN"),
            ("FAILED", 800, "RECONCILIATION_REQUIRED_REMOTE_FAILURE"),
            ("UNKNOWN", 800, "RECONCILIATION_REQUIRED_REMOTE_OUTCOME_UNCERTAIN"),
            ("SETTLED", 1100, "RECONCILIATION_REQUIRED_TOKEN_CEILING_VIOLATION"),
        ):
            with self.subTest(remote=remote, output=output):
                evidence, trust = self.readback(remote, completion=output)
                result = inspect_research_remote_reconciliation(
                    self.task_id,
                    self.receipt,
                    self.ack,
                    "f" * 32,
                    evidence,
                    trust,
                    max_input_tokens=1000,
                    max_output_tokens=1000,
                    max_total_cost_usd_micros=15_000,
                    now=self.now,
                )
                self.assertEqual(result["status"], expected)
                self.assertFalse(result["safe_to_retry"])
                self.assertFalse(result["permission_to_dispatch"])

    def test_cross_attempt_replay_and_bad_time_fail_closed(self):
        evidence, trust = self.readback()
        with self.assertRaises(ResearchControlError):
            inspect_research_remote_reconciliation(
                self.task_id,
                self.receipt,
                self.ack,
                "a" * 32,
                evidence,
                trust,
                max_input_tokens=1000,
                max_output_tokens=1000,
                max_total_cost_usd_micros=15_000,
                now=self.now,
            )
        with self.assertRaisesRegex(ResearchControlError, "expired"):
            inspect_research_remote_reconciliation(
                self.task_id,
                self.receipt,
                self.ack,
                "f" * 32,
                evidence,
                trust,
                max_input_tokens=1000,
                max_output_tokens=1000,
                max_total_cost_usd_micros=15_000,
                now=self.now + timedelta(minutes=10),
            )

    def test_integrated_canary_stays_blocked_even_with_four_audits(self):
        before = sorted(str(p) for p in self.root.rglob("*"))
        missing = inspect_research_release_gate(self.runner, self.task_id)
        self.assertEqual(len(missing["components"]), 4)
        self.assertFalse(missing["all_four_evidence_audits_supplied"])
        self.assertIn(
            "INDEPENDENT_OPERATOR_CANARY_APPROVAL_MISSING", missing["blockers"]
        )
        report = dict(task_id=self.task_id, permission_to_dispatch=False, automatic_retry_allowed=False,
                      brain_simulation_authorized=False, alpha_submission_authorized=False)
        ledger = dict(report, status="GLOBAL_LEDGER_READBACK_SIGNATURE_VERIFIED_AUDIT_ONLY", evidence_sha256="1"*64)
        driver = dict(report, status="DRIVER_SESSION_SIGNATURE_VERIFIED_AUDIT_ONLY", evidence_sha256="2"*64)
        price = dict(report, status="MODEL_TARIFF_SIGNATURE_VERIFIED_AUDIT_ONLY", evidence_sha256="3"*64)
        readback_evidence, readback_trust = self.readback()
        outcome = inspect_research_remote_reconciliation(
            self.task_id,
            self.receipt,
            self.ack,
            "f" * 32,
            readback_evidence,
            readback_trust,
            max_input_tokens=1000,
            max_output_tokens=1000,
            max_total_cost_usd_micros=15_000,
            now=self.now,
        )
        components = {
            "grant_ledger": ledger,
            "driver_session": driver,
            "model_pricing": price,
            "remote_reconciliation": outcome,
        }
        approval, trust = self.external(
            "research-readonly-canary",
            "review_research_readonly_canary",
            {
                "component_evidence_sha256": {
                    key: report["evidence_sha256"] for key, report in components.items()
                },
                "canary_profile": "RESEARCH_READ_ONLY",
                "operator_stop_state": "ARMED_NOT_TRIGGERED",
                "max_model_calls": 2,
                "max_cost_usd_micros": 15_000,
                "canary_status": "REVIEWED_NOT_ENABLED",
            },
        )
        report = inspect_research_release_gate(
            self.runner,
            self.task_id,
            receipt=self.receipt,
            canary_approval=approval,
            canary_trust=trust,
            now=self.now,
            **components,
        )
        self.assertTrue(report["all_four_evidence_audits_supplied"])
        self.assertEqual(report["status"], "RESEARCH_RESEARCH_RELEASE_PRODUCTION_BLOCKED")
        self.assertEqual(
            report["canary_review"]["status"], "EXTERNAL_SIGNATURE_VERIFIED_AUDIT_ONLY"
        )
        self.assertFalse(report["canary_live_enabled"])
        self.assertFalse(report["production_authorized"])
        self.assertFalse(report["automatic_retry_allowed"])
        self.assertFalse(report["brain_simulation_authorized"])
        tampered = copy.deepcopy(driver)
        tampered["task_id"] = "f" * 32
        with self.assertRaises(ResearchControlError):
            inspect_research_release_gate(
                self.runner,
                self.task_id,
                receipt=self.receipt,
                canary_approval=approval,
                canary_trust=trust,
                now=self.now,
                **{**components, "driver_session": tampered},
            )
        self.assertEqual(before, sorted(str(p) for p in self.root.rglob("*")))

    def test_signed_record_domain_binding_and_revocation(self):
        evidence, trust = self.readback()
        fields = frozenset({"grant_ack_sha256", "model_attempt_id", "provider_operation_id", "remote_status",
                            "prompt_tokens", "completion_tokens", "total_tokens", "charged_usd_micros", "readback_source"})
        claims = evidence["claims"]
        args = dict(operation=claims["operation"], fields=fields, now=self.now,
                    expected={"task_id": self.task_id, "research_receipt_sha256": fingerprint_json(self.receipt)})
        with self.assertRaisesRegex(ResearchControlError, "signature"):
            inspect_signed_research_evidence(evidence, trust, domain="research-model-price", **args)
        trust["revoked_evidence"] = [claims["evidence_id"]]
        with self.assertRaisesRegex(ResearchControlError, "revoked"):
            inspect_signed_research_evidence(evidence, trust, domain="research-model-readback", **args)

    def test_external_reference_consumer_atomic_across_connections(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from alpha_research.orchestration.authority.grants import (
            ReferenceExternalGrantLedger,
        )

        handoff = self.handoff()
        db = self.authority

        def new_service():
            return ReferenceExternalGrantLedger(
                db,
                signer=self.consumer_private,
                operator_trust=self.operator_trust,
                consumer_id="consumer",
                key_id="consumer-key",
                ledger_id="remote-ledger",
            )

        new_service().initialize_schema()
        barrier = Barrier(2)

        def consume():
            barrier.wait(timeout=10)
            try:
                return new_service().consume_once(handoff, self.receipt, now=self.now)
            except ResearchControlError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(consume) for _ in range(2)]
            results = [f.result() for f in futures]
        winners = [result for result in results if result is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(json.loads(self.observe()[0].ack), winners[0])
        import base64
        from alpha_research.orchestration.authority.grants import ACK_CONTEXT

        ack = winners[0]
        self.consumer_private.public_key().verify(
            base64.b64decode(ack["signature"]), ACK_CONTEXT + canonical_json_bytes(ack["claims"])
        )
        self.assertEqual(ack["claims"]["research_receipt_sha256"], fingerprint_json(self.receipt))
        self.assertEqual(ack["claims"]["outcome"], "CONSUMED_ONCE")
        new_service().revoke("a" * 32, now=self.now)
        self.assertTrue(self.observe()[1])
        with self.assertRaises(ResearchControlError):
            new_service().consume_once(handoff, self.receipt, now=self.now)

    def test_reference_revoke_before_consume(self):
        from alpha_research.orchestration.authority.grants import (
            ReferenceExternalGrantLedger,
        )

        service = ReferenceExternalGrantLedger(
            self.authority,
            signer=self.consumer_private,
            operator_trust=self.operator_trust,
            consumer_id="consumer",
            key_id="consumer-key",
            ledger_id="remote-ledger",
        )
        service.initialize_schema()
        service.revoke("a" * 32, now=self.now)
        handoff = self.handoff()
        with self.assertRaises(ResearchControlError):
            service.consume_once(handoff, self.receipt, now=self.now)
        self.assertEqual(self.observe(), (None, True))

    def test_external_reference_spend_reservation_atomic(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from alpha_research.orchestration.authority.spend import (
            ReferenceExternalSpendLedger,
        )

        path = self.authority

        def new_ledger():
            return ReferenceExternalSpendLedger(
                path,
                grant_id="a" * 32,
                max_model_calls=2,
                max_total_cost_usd_micros=9_000,
                global_max_total_cost_usd_micros=9_000,
            )

        new_ledger().initialize_schema()
        barrier = Barrier(2)

        def reserve(attempt_id):
            barrier.wait(timeout=10)
            try:
                return new_ledger().reserve_once(
                    task_id=self.task_id,
                    attempt_id=attempt_id,
                    worst_case_usd_micros=5_000,
                )
            except ResearchControlError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(reserve, "1" * 32)
            b = pool.submit(reserve, "2" * 32)
            results = [a.result(), b.result()]
        self.assertEqual(sum(result is not None for result in results), 1)
        snapshot = new_ledger().snapshot()
        self.assertEqual(snapshot["reserved_attempts"], 1)
        self.assertEqual(snapshot["committed_reservation_usd_micros"], 5_000)
        winner_id = next(result["attempt_id"] for result in results if result)
        with self.assertRaises(ResearchControlError):
            new_ledger().reserve_once(
                task_id=self.task_id, attempt_id=winner_id, worst_case_usd_micros=1_000
            )
        unknown = new_ledger().mark_unknown(winner_id)
        self.assertFalse(unknown["automatic_retry_allowed"])
        self.assertEqual(new_ledger().snapshot()["by_status"]["UNKNOWN"], 1)
        with self.assertRaises(ResearchControlError):
            new_ledger().settle_once(winner_id, 100)
        with self.assertRaises(ResearchControlError):
            new_ledger().reserve_once(
                task_id=self.task_id, attempt_id="3" * 32, worst_case_usd_micros=5_000
            )

    def test_reference_spend_settlement_keeps_reservation_capacity(self):
        from alpha_research.orchestration.authority.spend import (
            ReferenceExternalSpendLedger,
        )

        ledger = ReferenceExternalSpendLedger(
            self.authority,
            grant_id="a" * 32,
            max_model_calls=1,
            max_total_cost_usd_micros=5_000,
            global_max_total_cost_usd_micros=5_000,
        )
        ledger.initialize_schema()
        report = ledger.reserve_once(
            task_id=self.task_id, attempt_id="1" * 32, worst_case_usd_micros=5_000
        )
        self.assertFalse(report["permission_to_dispatch"])
        with self.assertRaises(ResearchControlError):
            ledger.settle_once("1" * 32, 5_001)
        settled = ledger.settle_once("1" * 32, 2_000)
        self.assertFalse(settled["provider_invoice_independently_verified"])
        self.assertEqual(ledger.snapshot()["committed_reservation_usd_micros"], 5_000)
        with self.assertRaises(ResearchControlError):
            ledger.reserve_once(
                task_id=self.task_id, attempt_id="2" * 32, worst_case_usd_micros=1_000
            )

    def test_global_usd_ceiling_across_different_grants(self):
        from alpha_research.orchestration.authority.spend import (
            ReferenceExternalSpendLedger,
        )

        shared = self.authority

        def ledger(grant_id):
            return ReferenceExternalSpendLedger(
                shared,
                grant_id=grant_id,
                max_model_calls=2,
                max_total_cost_usd_micros=7_000,
                global_max_total_cost_usd_micros=7_000,
            )

        ledger("a" * 32).initialize_schema()
        ledger("b" * 32).initialize_schema()
        ledger("a" * 32).reserve_once(
            task_id=self.task_id, attempt_id="1" * 32, worst_case_usd_micros=4_000
        )
        with self.assertRaises(ResearchControlError):
            ledger("b" * 32).reserve_once(
                task_id=self.task_id, attempt_id="2" * 32, worst_case_usd_micros=4_000
            )
        self.assertEqual(
            ledger("b" * 32).snapshot()["global_committed_reservation_usd_micros"],
            4_000,
        )
        self.assertFalse(ledger("b" * 32).snapshot()["permission_to_dispatch"])

    def test_reopened_ledger_cannot_raise_persisted_caps(self):
        from alpha_research.orchestration.authority.spend import (
            ReferenceExternalSpendLedger,
        )

        path = self.authority

        def ledger(grant_cap, global_cap):
            return ReferenceExternalSpendLedger(
                path,
                grant_id="a" * 32,
                max_model_calls=1,
                max_total_cost_usd_micros=grant_cap,
                global_max_total_cost_usd_micros=global_cap,
            )

        ledger(3_000, 5_000).initialize_schema()
        with self.assertRaises(ResearchControlError):
            ledger(10_000, 20_000).initialize_schema()
        with self.assertRaises(ResearchControlError):
            ledger(10_000, 20_000).reserve_once(
                task_id=self.task_id, attempt_id="9" * 32, worst_case_usd_micros=9_000
            )
        self.assertEqual(ledger(3_000, 5_000).snapshot()["reserved_attempts"], 0)

    def _service(self, *, global_cap=9_000, recovery_trust=None):
        from alpha_research.orchestration.authority.application import ResearchAuthorityApplication

        ledger_signer = Ed25519PrivateKey.generate()
        app = ResearchAuthorityApplication(
            self.authority,
            consumer_signer=self.consumer_private,
            ledger_signer=ledger_signer,
            operator_trust=self.operator_trust,
            consumer_id="consumer",
            consumer_key_id="consumer-key",
            ledger_id="remote-ledger",
            ledger_issuer_id="separate-ledger",
            ledger_key_id="ledger-key",
            global_max_usd_micros=global_cap,
            recovery_trust=recovery_trust,
        )
        app.initialize_schema()
        self.addCleanup(app.close)
        return app

    api = "api-" + "1" * 48
    admin_token = "admin-" + "2" * 48

    def _serve(self, app, context=None):
        from threading import Thread
        from alpha_research.orchestration.authority.http import make_loopback_authority_server

        server = make_loopback_authority_server(
            app, api_token=self.api, admin_token=self.admin_token, tls_context=context
        )
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, timeout=5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def _post(self, server, path, body, token, expected=200, *, context=None):
        import http.client
        import json
        from contextlib import closing

        conn = (http.client.HTTPSConnection(*server.server_address, context=context, timeout=15)
                if context else http.client.HTTPConnection(*server.server_address, timeout=15))
        with closing(conn):
            conn.request("POST", path, body if isinstance(body, bytes) else json.dumps(body),
                         {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(response.status, expected)
            self.assertNotIn(token.encode(), raw)
            return json.loads(raw)

    def test_grant_ack_readback_budget_and_revoke(self):
        import base64

        app = self._service()
        server = self._serve(app)
        grant = {"grant_id": self.claims["grant_id"]}
        request = {"handoff": self.handoff(), "receipt": self.receipt}
        consumed = self._post(server, "/v1/grant/consume", request, self.api)
        self.assertFalse(consumed["permission_to_dispatch"])
        ack = consumed["ack"]
        self.assertEqual(ack["claims"]["grant_id"], grant["grant_id"])
        readback = self._post(server, "/v1/grant/readback", grant, self.api)
        self.assertFalse(readback["permission_to_dispatch"])
        evidence = readback["evidence"]
        self.assertEqual(evidence["claims"]["ack_sha256"], fingerprint_json(ack))
        self.assertEqual(evidence["claims"]["remote_grant_state"], "CONSUMED_ONCE")
        app.signer.public_key().verify(
            base64.b64decode(evidence["signature"]),
            b"alpha_research/research-grant-ledger/v1:" + canonical_json_bytes(evidence["claims"]),
        )
        spend = dict(grant, task_id=self.task_id, attempt_id="1" * 32, input_tokens=700,
                     max_output_tokens=900, ack_sha256=fingerprint_json(ack))
        reserved = self._post(server, "/v1/spend/reserve", spend, self.api)
        self.assertEqual(reserved["total_reserved_worst_case_usd_micros"], 5_000)
        self.assertFalse(reserved["permission_to_dispatch"])
        self.assertEqual(self._post(server, "/v1/spend/snapshot", grant, self.api)["reserved_attempts"], 1)
        self._post(server, "/v1/grant/consume", request, self.api, 409)
        self._post(server, "/v1/spend/reserve", dict(spend, attempt_id="2" * 32), self.api, 409)
        self.assertEqual(self._post(server, "/v1/grant/revoke", grant, self.admin_token)["status"], "REVOKED")
        self._post(server, "/v1/grant/readback", grant, self.api, 409)
        self._post(server, "/v1/spend/snapshot", grant, self.api, 409)
        self.assertTrue(self.observe()[1])

    def test_transport_authentication_and_request_filtering(self):
        server = self._serve(self._service())
        grant = {"grant_id": self.claims["grant_id"]}
        self._post(server, "/v1/grant/revoke", {"grant_id": "z" * 32}, self.admin_token, 409)
        self._post(server, "/v1/grant/revoke", grant, self.api, 401)
        self._post(server, "/v1/grant/readback", grant, "wrong-" + "9" * 48, 401)
        self._post(server, "/v1/grant/readback", b'{"grant_id":"a","grant_id":"b"}', self.api, 409)
        self.assertFalse(self._post(server, "/v1/grant/revoke", grant, self.admin_token)["permission_to_dispatch"])

    def test_server_refuses_replayed_or_mismatched_spend(self):
        from alpha_research.state.fingerprint import fingerprint_json

        app = self._service(
            global_cap=20_000
        )
        handoff = self.handoff()
        ack = app.consume({"handoff": handoff, "receipt": self.receipt})["ack"]
        good = {
            "grant_id": "a" * 32,
            "task_id": self.task_id,
            "attempt_id": "3" * 32,
            "input_tokens": 700,
            "max_output_tokens": 900,
            "ack_sha256": fingerprint_json(ack),
        }
        for patch in (
            {"task_id": "e" * 32},
            {"max_output_tokens": 1001},
            {"input_tokens": True},
            {"ack_sha256": "f" * 64},
            {"attempt_id": "../escape"},
        ):
            with self.subTest(patch=patch):
                with self.assertRaises(ResearchControlError):
                    app.reserve({**good, **patch})
        self.assertEqual(app.spend_snapshot({"grant_id": 'a' * 32})["reserved_attempts"], 0)
        app.reserve(good)
        with self.assertRaises(ResearchControlError):
            app.reserve(good)
        self.assertEqual(app.spend_snapshot({"grant_id": 'a' * 32})["reserved_attempts"], 1)

    def test_corrupted_handoff_does_not_consume_grant(self):
        app = self._service()
        handoff = self.handoff()
        tampered = copy.deepcopy(handoff)
        tampered["fixed_claims"]["task_id"] = "f" * 32
        with self.assertRaises(ResearchControlError):
            app.consume({"handoff": tampered, "receipt": self.receipt})
        self.assertEqual(self.observe(), (None, False))

    def test_pilot_launcher_requires_distinct_protected_keys(self):
        import json
        import os
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        from alpha_research.orchestration.authority import server

        consumer = self.root / "consumer-key.pem"
        ledger = self.root / "ledger-key.pem"
        trust_path = self.root / "operator-trust.json"
        config_path = self.root / "pilot-config.json"
        for path, key in (
            (consumer, self.consumer_private),
            (ledger, Ed25519PrivateKey.generate()),
        ):
            path.write_bytes(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
            if os.name != "nt":
                path.chmod(0o600)
        trust_path.write_text(json.dumps(self.operator_trust), encoding="utf-8")
        cfg = {
            "schema_version": 1,
            "operator_trust_file": str(trust_path.resolve()),
            "consumer_private_key_file": str(consumer.resolve()),
            "ledger_private_key_file": str(ledger.resolve()),
            "consumer_id": "consumer",
            "consumer_key_id": "consumer-key",
            "ledger_id": "remote-ledger",
            "ledger_issuer_id": "separate-ledger",
            "ledger_key_id": "ledger-key",
            "global_max_usd_micros": 9_000,
        }
        config_path.write_text(json.dumps(cfg), encoding="utf-8")
        argv = ["--config", str(config_path), "--port", "9999", "--enable-local-pilot"]
        with patch.object(server, "load_authority_transport_secrets", return_value=(self.api, self.admin_token)), \
                patch.object(server, "make_loopback_authority_server") as serve, redirect_stderr(StringIO()):
            serve.return_value.serve_forever.side_effect = KeyboardInterrupt
            self.assertEqual(server.main(argv), 0)
            serve.assert_called_once()
            serve.reset_mock()
            bad = dict(cfg, consumer_private_key_file=str(ledger.resolve()))
            config_path.write_text(json.dumps(bad), encoding="utf-8")
            self.assertEqual(server.main(argv), 2)
            if os.name != "nt":
                config_path.write_text(json.dumps(cfg), encoding="utf-8")
                consumer.chmod(0o644)
                self.assertEqual(server.main(argv), 2)
            serve.assert_not_called()

    def test_quarantine_rejects_wrong_task_and_replay(self):
        from alpha_research.state.fingerprint import fingerprint_json

        app = self._service(global_cap=20_000)
        ack = app.consume({"handoff": self.handoff(), "receipt": self.receipt})["ack"]
        reserved = app.reserve(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="a" * 32,
            input_tokens=700,
            max_output_tokens=900,
            ack_sha256=fingerprint_json(ack),
        ))
        self.assertEqual(reserved["status"], "SPEND_RESERVED_REFERENCE_ONLY")
        with self.assertRaises(ResearchControlError):
            app.quarantine(dict(
                grant_id="a" * 32,
                task_id="e" * 32,
                attempt_id="a" * 32,
                ack_sha256=fingerprint_json(ack),
            ))
        with self.assertRaises(ResearchControlError):
            app.quarantine(dict(
                grant_id="a" * 32,
                task_id=self.task_id,
                attempt_id="a" * 32,
                ack_sha256="f" * 64,
            ))
        result = app.quarantine(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="a" * 32,
            ack_sha256=fingerprint_json(ack),
        ))
        self.assertFalse(result["automatic_retry_allowed"])
        with self.assertRaises(ResearchControlError):
            app.quarantine(dict(
                grant_id="a" * 32,
                task_id=self.task_id,
                attempt_id="a" * 32,
                ack_sha256=fingerprint_json(ack),
            ))
        self.assertEqual(app.spend_snapshot({"grant_id": 'a' * 32})["by_status"], {"UNKNOWN": 1})

    def _recovery_fixture(self):
        from alpha_research.state.fingerprint import fingerprint_json

        private = Ed25519PrivateKey.generate()
        trust = {
            "schema_version": 1,
            "revoked_evidence": [],
            "issuers": {
                "remote-provider": {
                    "key_id": "provider-readback-key",
                    "public_key_b64": _pub(private),
                    "enabled": True,
                    "operations": ["observe_research_model_outcome"],
                }
            },
        }
        app = self._service(
            global_cap=20_000, recovery_trust=trust
        )
        handoff = self.handoff()
        ack = app.consume({"handoff": handoff, "receipt": self.receipt})["ack"]
        operation_id = "chatcmpl-offline-" + "5" * 32

        def readback(
            *,
            attempt_id="5" * 32,
            provider_operation_id=None,
            remote_status="SETTLED",
            prompt_tokens=700,
            completion_tokens=500,
            charged_usd_micros=3400,
            evidence_id=None,
        ):
            clock = datetime.now(timezone.utc)
            signed = {
                "schema_version": 1,
                "operation": "observe_research_model_outcome",
                "evidence_id": evidence_id or "f" * 32,
                "task_id": self.task_id,
                "research_receipt_sha256": fingerprint_json(self.receipt),
                "issuer_id": "remote-provider",
                "key_id": "provider-readback-key",
                "issued_at": (clock - timedelta(seconds=1)).isoformat(),
                "expires_at": (clock + timedelta(seconds=90)).isoformat(),
                "grant_ack_sha256": fingerprint_json(ack),
                "model_attempt_id": attempt_id,
                "provider_operation_id": (
                    provider_operation_id
                    if provider_operation_id is not None
                    else operation_id
                ),
                "remote_status": remote_status,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "charged_usd_micros": charged_usd_micros,
                "readback_source": "REMOTE_PROVIDER_READBACK",
            }
            return {
                "claims": signed,
                "signature": base64.b64encode(
                    private.sign(
                        b"alpha_research/research-model-readback/v1:"
                        + canonical_json_bytes(signed)
                    )
                ).decode(),
            }

        def reserve(attempt="5" * 32):
            return app.reserve(dict(
                grant_id="a" * 32,
                task_id=self.task_id,
                attempt_id=attempt,
                input_tokens=700,
                max_output_tokens=900,
                ack_sha256=fingerprint_json(ack),
            ))

        def inspect(attempt="5" * 32):
            return app.attempt_readback(dict(
                grant_id="a" * 32,
                task_id=self.task_id,
                attempt_id=attempt,
                ack_sha256=fingerprint_json(ack),
            ))

        def reconcile(evidence, attempt="5" * 32):
            return app.reconcile_remote_observation(dict(
                grant_id="a" * 32,
                task_id=self.task_id,
                attempt_id=attempt,
                ack_sha256=fingerprint_json(ack),
                evidence=evidence,
            ))

        return app, trust, ack, readback, reserve, inspect, reconcile

    def test_provider_operation_persists_without_billing_settlement(self):
        from alpha_research.state.fingerprint import fingerprint_json

        app, _trust, _ack, _signed, _reserve, _inspect, _reconcile = (
            self._recovery_fixture()
        )
        reserve = app.reserve(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="5" * 32,
            input_tokens=700,
            max_output_tokens=900,
            ack_sha256=fingerprint_json(_ack),
        ))
        self.assertEqual(reserve["reserved_usd_micros"], 5000)
        bound = app.bind_provider_operation(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="5" * 32,
            ack_sha256=fingerprint_json(_ack),
            provider_operation_id="chatcmpl-offline-" + "5" * 32,
        ))
        self.assertFalse(bound["permission_to_dispatch"])
        state = _inspect()
        self.assertEqual(state["provider_operation_id"], "chatcmpl-offline-" + "5" * 32)
        self.assertEqual(state["provider_operation_source"], "SDK_REPORTED")
        self.assertEqual(state["spend_state"], "RESERVED")
        self.assertFalse(state["billing_independently_settled"])
        with self.assertRaises(ResearchControlError):
            app.bind_provider_operation(dict(
                grant_id="a" * 32,
                task_id=self.task_id,
                attempt_id="5" * 32,
                ack_sha256=fingerprint_json(_ack),
                provider_operation_id="chatcmpl-offline-" + "5" * 32,
            ))
        self.assertEqual(_inspect()["signed_observation_count"], 0)

    def test_signed_observation_never_frees_budget_or_retries(self):
        app, trust, ack, signed, reserve, inspect, reconcile = (
            self._recovery_fixture()
        )
        from alpha_research.state.fingerprint import fingerprint_json

        reserve()
        first = reconcile(signed())
        self.assertEqual(first["status"], "REMOTE_OBSERVATION_COMMITTED_AUDIT_ONLY")
        self.assertEqual(
            first["reconciliation_verdict"],
            "REMOTE_SETTLED_SIGNATURE_VERIFIED_AUDIT_ONLY",
        )
        self.assertFalse(first["spend_settled"])
        self.assertFalse(first["provider_invoice_independently_verified"])
        snap = inspect()
        self.assertEqual(snap["spend_state"], "RESERVED")
        self.assertEqual(snap["signed_observation_count"], 1)
        self.assertEqual(snap["provider_operation_source"], "SIGNED_READBACK")
        self.assertFalse(snap["safe_to_retry"])
        self.assertEqual(app.spend_snapshot({"grant_id": 'a' * 32})["by_status"], {"RESERVED": 1})
        with self.assertRaises(ResearchControlError):
            reconcile(signed())
        with self.assertRaises(ResearchControlError):
            reserve()
        self.assertEqual(inspect()["signed_observation_count"], 1)
        # A new standalone application process observes the same durable state.
        from alpha_research.orchestration.authority.application import (
            ResearchAuthorityApplication,
        )

        restarted = ResearchAuthorityApplication(
            self.authority,
            consumer_signer=app.grants.signer,
            ledger_signer=app.signer,
            operator_trust=self.operator_trust,
            consumer_id="consumer",
            consumer_key_id="consumer-key",
            ledger_id="remote-ledger",
            ledger_issuer_id="separate-ledger",
            ledger_key_id="ledger-key",
            global_max_usd_micros=20_000,
            recovery_trust=trust,
        )
        restarted.initialize_schema()
        stored = restarted.attempt_readback(
            {
                "grant_id": "a" * 32,
                "task_id": self.task_id,
                "attempt_id": "5" * 32,
                "ack_sha256": fingerprint_json(ack),
            }
        )
        self.assertEqual(stored["signed_observation_count"], 1)
        self.assertFalse(stored["safe_to_retry"])

    def test_unknown_missing_operation_and_later_readback(self):
        app, trust, ack, signed, reserve, inspect, reconcile = (
            self._recovery_fixture()
        )
        from alpha_research.state.fingerprint import fingerprint_json

        reserve()
        app.quarantine(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="5" * 32,
            ack_sha256=fingerprint_json(ack),
        ))
        self.assertIsNone(inspect()["provider_operation_id"])
        # NOT_FOUND never proves that it is safe to retry or that a remote
        # provider operation exists. Later signed SETTLED stays audit-only.
        first = reconcile(
            signed(
                remote_status="NOT_FOUND",
                evidence_id="1" * 32,
                prompt_tokens=0,
                completion_tokens=0,
                charged_usd_micros=0,
            )
        )
        self.assertIn("UNCERTAIN", first["reconciliation_verdict"])
        self.assertIsNone(inspect()["provider_operation_id"])
        second = reconcile(signed(remote_status="SETTLED", evidence_id="2" * 32))
        self.assertEqual(second["status"], "REMOTE_OBSERVATION_COMMITTED_AUDIT_ONLY")
        status = inspect()
        self.assertEqual(status["signed_observation_count"], 2)
        self.assertEqual(status["spend_state"], "UNKNOWN")
        self.assertEqual(status["provider_operation_source"], "SIGNED_READBACK")
        self.assertFalse(status["safe_to_retry"])
        self.assertEqual(app.spend_snapshot({"grant_id": 'a' * 32})["by_status"], {"UNKNOWN": 1})

    def test_rejects_forged_readback_cross_task_and_operation_drift(self):
        from alpha_research.state.fingerprint import fingerprint_json

        app, trust, ack, signed, reserve, inspect, reconcile = (
            self._recovery_fixture()
        )
        reserve()
        app.bind_provider_operation(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="5" * 32,
            ack_sha256=fingerprint_json(ack),
            provider_operation_id="chatcmpl-offline-" + "5" * 32,
        ))
        for mutate in (
            lambda x: x["claims"].update({"task_id": "e" * 32}),
            lambda x: x["claims"].update({"charged_usd_micros": 1}),
            lambda x: x["claims"].update({"model_attempt_id": "e" * 32}),
            lambda x: x["claims"].update({"provider_operation_id": "unrelated"}),
        ):
            evidence = signed()
            mutate(evidence)
            with self.subTest(mutate=mutate):
                with self.assertRaises(ResearchControlError):
                    reconcile(evidence)
        with self.assertRaises(ResearchControlError):
            app.reconcile_remote_observation(dict(
                grant_id="a" * 32,
                task_id="e" * 32,
                attempt_id="5" * 32,
                ack_sha256=fingerprint_json(ack),
                evidence=signed(),
            ))
        self.assertEqual(inspect()["signed_observation_count"], 0)

    def test_requires_distinct_recovery_trust_and_admin_role(self):
        from alpha_research.orchestration.authority.application import (
            ResearchAuthorityApplication,
        )
        from alpha_research.state.fingerprint import fingerprint_json

        app, trust, ack, signed, reserve, inspect, reconcile = (
            self._recovery_fixture()
        )
        reserve()
        server = self._serve(app)
        data = dict(grant_id="a" * 32, task_id=self.task_id, attempt_id="5" * 32,
                    ack_sha256=fingerprint_json(ack), evidence=signed())
        self._post(server, "/v1/spend/reconcile", data, self.api, 401)
        bad = copy.deepcopy(trust)
        bad["issuers"]["remote-provider"]["public_key_b64"] = _pub(app.grants.signer)
        with self.assertRaises(ResearchControlError):
            ResearchAuthorityApplication(
                self.authority,
                consumer_signer=app.grants.signer,
                ledger_signer=app.signer,
                operator_trust=self.operator_trust,
                consumer_id="consumer",
                consumer_key_id="consumer-key",
                ledger_id="remote-ledger",
                ledger_issuer_id="separate-ledger",
                ledger_key_id="ledger-key",
                global_max_usd_micros=20_000,
                recovery_trust=bad,
            )
        bad_operator = copy.deepcopy(trust)
        bad_operator["issuers"]["remote-provider"]["public_key_b64"] = _pub(
            self.operator_private
        )
        with self.assertRaises(ResearchControlError):
            ResearchAuthorityApplication(
                self.authority,
                consumer_signer=app.grants.signer,
                ledger_signer=app.signer,
                operator_trust=self.operator_trust,
                consumer_id="consumer",
                consumer_key_id="consumer-key",
                ledger_id="remote-ledger",
                ledger_issuer_id="separate-ledger",
                ledger_key_id="ledger-key",
                global_max_usd_micros=20_000,
                recovery_trust=bad_operator,
            )
        app.revoke({"grant_id": 'a' * 32})
        result = reconcile(signed())
        self.assertFalse(result["spend_settled"])
        self.assertFalse(inspect()["safe_to_retry"])

    def test_overlimit_incident_remains_held(self):
        app, trust, ack, signed, reserve, inspect, reconcile = (
            self._recovery_fixture()
        )
        reserve()
        report = reconcile(signed(charged_usd_micros=6000, evidence_id="3" * 32))
        self.assertEqual(
            report["reconciliation_verdict"],
            "RECONCILIATION_REQUIRED_RESERVATION_EXCEEDED",
        )
        self.assertEqual(inspect()["spend_state"], "RESERVED")
        self.assertFalse(report["reservation_released"])
        self.assertFalse(report["safe_to_retry"])

    def test_not_found_cannot_claim_charges_or_token_usage(self):
        app, trust, ack, signed, reserve, inspect, reconcile = (
            self._recovery_fixture()
        )
        reserve()
        with self.assertRaises(ResearchControlError):
            reconcile(signed(remote_status="NOT_FOUND"))
        self.assertEqual(inspect()["signed_observation_count"], 0)
        self.assertEqual(inspect()["spend_state"], "RESERVED")

    def test_stop_before_consumption_latches_across_restart(self):
        from alpha_research.orchestration.authority.canary import (
            ReferenceResearchCanaryControl,
        )

        app = self._service()
        empty = app.canary_monitor({})
        self.assertEqual(empty["stop_state"], "ARMED")
        self.assertIn("GLOBAL_SPEND_POLICY_NOT_INITIALIZED", empty["alerts"])
        stopped = app.canary_stop({})
        self.assertEqual(stopped["status"], "CANARY_GLOBAL_STOP_LATCHED")
        self.assertFalse(stopped["permission_to_dispatch"])
        with self.assertRaises(ResearchControlError):
            app.canary_stop({})
        handoff = self.handoff()
        with self.assertRaises(ResearchControlError):
            app.consume({"handoff": handoff, "receipt": self.receipt})
        restored = ReferenceResearchCanaryControl(self.authority)
        restored.initialize_schema()
        self.assertEqual(restored.snapshot()["stop_state"], "STOPPED")
        with self.assertRaises(ResearchControlError):
            restored.assert_armed()

    def test_stop_blocks_new_spend_preserves_recovery(self):
        from alpha_research.state.fingerprint import fingerprint_json

        app = self._service(global_cap=20_000)
        ack = app.consume({"handoff": self.handoff(), "receipt": self.receipt})["ack"]
        ack_hash = fingerprint_json(ack)
        app.reserve(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="1" * 32,
            input_tokens=700,
            max_output_tokens=900,
            ack_sha256=ack_hash,
        ))
        app.canary_stop({})
        with self.assertRaises(ResearchControlError):
            app.reserve(dict(
                grant_id="a" * 32,
                task_id=self.task_id,
                attempt_id="2" * 32,
                input_tokens=700,
                max_output_tokens=900,
                ack_sha256=ack_hash,
            ))
        state = app.attempt_readback(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="1" * 32,
            ack_sha256=ack_hash,
        ))
        self.assertEqual(state["spend_state"], "RESERVED")
        app.quarantine(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="1" * 32,
            ack_sha256=ack_hash,
        ))
        self.assertEqual(app.spend_snapshot({"grant_id": 'a' * 32})["by_status"], {"UNKNOWN": 1})
        self.assertEqual(app.canary_monitor({})["stop_state"], "STOPPED")
        with self.assertRaises(ResearchControlError):
            app.canary_preflight(dict(
                grant_id="a" * 32, task_id=self.task_id, ack_sha256=ack_hash
            ))

    def test_stop_requires_independent_admin_token(self):
        server = self._serve(self._service())
        for token in (self.api, "wrong-" + "5" * 48):
            self._post(server, "/v1/canary/stop", {}, token, 401)
        self.assertEqual(self._post(server, "/v1/canary/monitor", {}, self.api)["stop_state"], "ARMED")
        self.assertEqual(self._post(server, "/v1/canary/stop", {}, self.admin_token)["stop_state"], "STOPPED")
        self._post(server, "/v1/canary/reset", {}, self.admin_token, 404)

    def test_telemetry_unknown_budget_and_no_private_data(self):
        from alpha_research.state.fingerprint import fingerprint_json
        import json

        app = self._service(global_cap=6_000)
        handoff = self.handoff()
        ack = app.consume({"handoff": handoff, "receipt": self.receipt})["ack"]
        ack_hash = fingerprint_json(ack)
        app.reserve(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="1" * 32,
            input_tokens=700,
            max_output_tokens=900,
            ack_sha256=ack_hash,
        ))
        app.quarantine(dict(
            grant_id="a" * 32,
            task_id=self.task_id,
            attempt_id="1" * 32,
            ack_sha256=ack_hash,
        ))
        telemetry = app.canary_monitor({})
        self.assertEqual(telemetry["total_attempts"], 1)
        self.assertEqual(telemetry["total_committed_usd_micros"], 5000)
        self.assertEqual(telemetry["attempts_by_status"], {"UNKNOWN": 1})
        self.assertIn("UNRESOLVED_PROVIDER_ATTEMPTS", telemetry["alerts"])
        self.assertIn("GLOBAL_RESERVED_BUDGET_AT_LEAST_80_PERCENT", telemetry["alerts"])
        serialized = json.dumps(telemetry)
        for value in (
            self.api,
            self.admin_token,
            self.receipt["signature"],
            "Build offline alpha only",
        ):
            self.assertNotIn(value, serialized)
        self.assertFalse(telemetry["independent_service_identity_attested"])

    def test_production_gate_rejects_forged_monitor_and_stays_blocked(self):
        from alpha_research.orchestration.release.canary import (
            inspect_canary_release_gate,
        )
        from alpha_research.orchestration.release.gate import (
            inspect_production_release_gate,
        )

        app = self._service()
        monitor = app.canary_monitor({})
        ready = inspect_canary_release_gate(
            self.runner, self.task_id, authority_monitor=monitor
        )
        self.assertFalse(ready["production_authorized"])
        self.assertFalse(ready["permission_to_dispatch"])
        self.assertIn(
            "REMOTE_SERVICE_IDENTITY_AND_MTLS_NOT_ATTESTED", ready["blockers"]
        )
        self.assertIn("GLOBAL_SPEND_POLICY_NOT_INITIALIZED", ready["blockers"])
        self.assertEqual(ready["authority_monitor"], "UNTRUSTED_LOCAL_AUDIT_ONLY")
        forged = copy.deepcopy(monitor)
        forged["real_canary_authorized"] = True
        with self.assertRaises(ResearchControlError):
            inspect_canary_release_gate(
                self.runner, self.task_id, authority_monitor=forged
            )
        app.canary_stop({})
        stopped = inspect_canary_release_gate(
            self.runner, self.task_id, authority_monitor=app.canary_monitor({})
        )
        self.assertIn("INDEPENDENT_CANARY_STOP_LATCHED", stopped["blockers"])
        global_release = inspect_production_release_gate(
            self.runner, self.task_id, {}, self.policy, config_source="user_config"
        )
        self.assertEqual(
            global_release["components"]["research_canary"]["status"],
            "RESEARCH_CANARY_RELEASE_PRODUCTION_BLOCKED",
        )
        self.assertFalse(global_release["production_authorized"])

    def _mtls_pair(self):
        """Ephemeral offline-only PKI: separate CA, server and client keys."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
        import ipaddress

        now = datetime.now(timezone.utc)
        ca_key = ec.generate_private_key(ec.SECP256R1())
        ca_name = x509.Name(
            [x509.NameAttribute(NameOID.COMMON_NAME, "AlphaResearch Test CA")]
        )
        ca_cert = (
            x509.CertificateBuilder()
            .subject_name(ca_name)
            .issuer_name(ca_name)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=2))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .sign(ca_key, hashes.SHA256())
        )

        def identity(name, usage, server=False):
            key = ec.generate_private_key(ec.SECP256R1())
            subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
            builder = (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(ca_cert.subject)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=2))
                .not_valid_after(now + timedelta(hours=1))
                .add_extension(
                    x509.BasicConstraints(ca=False, path_length=None), critical=True
                )
                .add_extension(
                    x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                    critical=False,
                )
                .add_extension(
                    x509.AuthorityKeyIdentifier.from_issuer_public_key(
                        ca_key.public_key()
                    ),
                    critical=False,
                )
                .add_extension(
                    x509.KeyUsage(
                        digital_signature=True,
                        content_commitment=False,
                        key_encipherment=False,
                        data_encipherment=False,
                        key_agreement=False,
                        key_cert_sign=False,
                        crl_sign=False,
                        encipher_only=False,
                        decipher_only=False,
                    ),
                    critical=True,
                )
                .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
            )
            if server:
                builder = builder.add_extension(
                    x509.SubjectAlternativeName(
                        [
                            x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                        ]
                    ),
                    critical=False,
                )
            cert = builder.sign(ca_key, hashes.SHA256())
            cert_file = self.root / (name + ".crt")
            key_file = self.root / (name + ".key")
            cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            key_file.write_bytes(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
            return cert_file, key_file

        ca_path = self.root / "readiness-test-ca.crt"
        ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
        server_cert, server_key = identity(
            "readiness-local-server", ExtendedKeyUsageOID.SERVER_AUTH, server=True
        )
        client_cert, client_key = identity(
            "readiness-local-client", ExtendedKeyUsageOID.CLIENT_AUTH
        )
        return ca_path, server_cert, server_key, client_cert, client_key

    def test_mtls_handshake_and_admin_stop(self):
        import ssl
        from alpha_research.orchestration.authority.mtls import make_authority_mtls_server_context

        ca, sc, sk, cc, ck = self._mtls_pair()
        server_ctx = make_authority_mtls_server_context(
            certificate_file=sc, private_key_file=sk, client_ca_file=ca
        )
        server = self._serve(self._service(), server_ctx)
        client_ctx = ssl.create_default_context(cafile=str(ca))
        client_ctx.load_cert_chain(cc, ck)
        self.assertEqual(self._post(server, "/v1/canary/monitor", {}, self.api, context=client_ctx)["stop_state"], "ARMED")
        self.assertEqual(self._post(server, "/v1/canary/stop", {}, self.admin_token, context=client_ctx)["stop_state"], "STOPPED")
        self.assertFalse(self._post(server, "/v1/canary/monitor", {}, self.api, context=client_ctx)["permission_to_dispatch"])

    def test_mtls_rejects_missing_client_certificate_and_bad_server_ca(self):
        import ssl
        from http.client import RemoteDisconnected
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        from alpha_research.orchestration.authority.mtls import make_authority_mtls_server_context

        ca, sc, sk, cc, ck = self._mtls_pair()
        server_ctx = make_authority_mtls_server_context(
            certificate_file=sc, private_key_file=sk, client_ca_file=ca
        )
        server = self._serve(self._service(), server_ctx)
        no_client = ssl.create_default_context(cafile=str(ca))
        with self.assertRaises((ssl.SSLError, ConnectionResetError, RemoteDisconnected)):
            self._post(server, "/v1/canary/monitor", {}, self.api, context=no_client)

        rogue_key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.now(timezone.utc)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Unknown CA")])
        rogue = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(rogue_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(seconds=10))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(rogue_key, hashes.SHA256())
        )
        rogue_path = self.root / "rogue.crt"
        rogue_path.write_bytes(rogue.public_bytes(serialization.Encoding.PEM))
        wrong_ca = ssl.create_default_context(cafile=str(rogue_path))
        wrong_ca.load_cert_chain(cc, ck)
        with self.assertRaises(ssl.SSLCertVerificationError):
            self._post(server, "/v1/canary/monitor", {}, self.api, context=wrong_ca)

    def test_integrated_release_remains_blocked_with_all_offline_inputs(self):
        from alpha_research.orchestration.release.readiness import inspect_readiness_release
        from alpha_research.orchestration.release.gate import inspect_production_release_gate

        app = self._service()
        base = dict(task_id=self.task_id, permission_to_dispatch=False)
        provider = dict(base, status="READINESS_PROVIDER_REQUEST_CONTRACT_AUDITED_NO_LIVE",
                        real_provider_invoked=False)
        meter = dict(base, status="READINESS_REPORTED_USAGE_ESTIMATE_ONLY",
                     provider_invoice_independently_verified=False, real_provider_invoked=False)
        brain = dict(base, status="READINESS_READ_ONLY_FRAME_SHAPE_VERIFIED_NO_LIVE",
                     brain_read_invoked=False, brain_session_authenticated=False, read_only_frame_shape_valid=True)
        signed = dict(base, status="READINESS_SIGNED_READBACK_AUDITED_BILLING_UNVERIFIED",
                      real_provider_invoice_verified=False, server_to_provider_readback_executed=False,
                      remote_operation_id_matches_journal=True, safe_to_retry=False)
        complete = inspect_readiness_release(
            self.runner,
            self.task_id,
            authority_monitor=app.canary_monitor({}),
            provider_report=provider,
            metering_report=meter,
            brain_report=brain,
            signed_readback=signed,
        )
        self.assertEqual(complete["status"], "READINESS_PRODUCTION_BLOCKED")
        self.assertEqual(
            complete["milestones"]["provider_contract"], "OFFLINE_REQUEST_CONTRACT_VERIFIED"
        )
        self.assertEqual(
            complete["milestones"]["provider_billing"],
            "SIGNED_OBSERVATION_ONLY_INVOICE_UNVERIFIED",
        )
        self.assertFalse(complete["production_authorized"])
        self.assertTrue(complete["canary_rehearsal_only"])
        release = inspect_production_release_gate(
            self.runner,
            self.task_id,
            self.model,
            self.policy,
            config_source="user_config",
        )
        self.assertEqual(
            release["components"]["research_readiness"]["status"],
            "READINESS_PRODUCTION_BLOCKED",
        )
        self.assertFalse(release["production_authorized"])
        forged = copy.deepcopy(provider)
        forged["permission_to_dispatch"] = True
        with self.assertRaises(ResearchControlError):
            inspect_readiness_release(self.runner, self.task_id, provider_report=forged)

        metering = dict(meter, status="READINESS_RECONCILIATION_REQUIRED_TOKEN_OR_USAGE")
        denied = dict(brain, status="READINESS_BRAIN_FRAME_DENIED", read_only_frame_shape_valid=False)
        release = inspect_readiness_release(
            self.runner,
            self.task_id,
            provider_report=provider,
            metering_report=metering,
            brain_report=denied,
            signed_readback=signed,
        )
        self.assertEqual(
            release["milestones"]["provider_billing"], "RECONCILIATION_REQUIRED"
        )
        self.assertEqual(
            release["milestones"]["platform_read"], "READ_ONLY_FRAME_DENIED"
        )
        self.assertIn("READINESS_METERING_RECONCILIATION_REQUIRED", release["blockers"])
        self.assertIn("READINESS_BRAIN_READ_FRAME_DENIED", release["blockers"])
        self.assertFalse(release["permission_to_dispatch"])

    def test_release_does_not_accept_forged_negative_audit_claims(self):
        from alpha_research.orchestration.release.readiness import (
            inspect_readiness_release,
        )

        valid = {
            "task_id": self.task_id,
            "status": "READINESS_SIGNED_READBACK_AUDITED_BILLING_UNVERIFIED",
            "permission_to_dispatch": False,
            "real_provider_invoice_verified": False,
            "server_to_provider_readback_executed": False,
            "remote_operation_id_matches_journal": True,
            "safe_to_retry": False,
        }
        for name, value in (
            ("permission_to_dispatch", True),
            ("real_provider_invoice_verified", True),
            ("server_to_provider_readback_executed", True),
            ("remote_operation_id_matches_journal", False),
            ("safe_to_retry", True),
        ):
            with self.subTest(name=name):
                forged = {**valid, name: value}
                with self.assertRaises(ResearchControlError):
                    inspect_readiness_release(
                        self.runner, self.task_id, signed_readback=forged
                    )


if __name__ == "__main__":
    unittest.main()
