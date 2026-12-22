"""Regression contracts for qualification rpc."""


from threading import Event
from unittest.mock import Mock

from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError
from tests.audit_case import AuditCase


class QualificationRPCTests(AuditCase):
    def test_slow_correlation_does_not_hold_simulation_rpc_or_change_capacity(self):
        self.lane()
        event=Event()
        self.offer(lambda *_:event.wait(10),"check_correlation")
        self.addCleanup(event.set)
        self.submit()
        self.assertEqual(len(self.posts),1)
        event.set()
        self.assertTrue(self.collect())

    def test_network_failure_is_typed_consumed_and_never_automatically_replayed(self):
        self.lane()
        reader=Mock(side_effect=PlatformNetworkError("NETWORK_READ_UNAVAILABLE"))
        self.offer(reader)
        with self.assertRaises(PlatformNetworkError):self.collect()
        with self.assertRaises(PlatformError):self.collect()
        reader.assert_called_once()

    def test_no_admission_expansion_or_unbound_operation(self):
        self.lane()
        for op,params in [("simulate_batch",self.params),("get_alpha_details",{}),("tag_alpha",self.params)]:
            with self.assertRaises(PlatformError):self.jobs.start({"operation":op,"params":params},Mock())

    def test_runtime_observations_follow_bound_worker_and_close(self):
        self.lane()
        self.offer(lambda _,p:p["case_key"])
        with self.assertRaises(PlatformError):self.jobs.collect({"job_id":"forged"})
        self.assertEqual(self.collect(),"case")
        self.jobs.close()
        with self.assertRaises(PlatformError):self.offer(Mock())

    def test_old_runtime_capability_falls_back_to_original_direct_read(self):
        lane=self.lane(False)
        reader=Mock(return_value="direct")
        self.assertEqual(lane.run_sync(reader,"get_alpha_details",self.params),"direct")
        reader.assert_called_once_with("get_alpha_details",self.params)

    def test_disconnect_joins_read_worker_before_retiring_task_allocation(self):
        self.lane()
        done=Event()
        self.offer(lambda *_:done.set())
        self.jobs.close()
        self.assertTrue(done.is_set())
        self.assertEqual(self.occupied(),0)
