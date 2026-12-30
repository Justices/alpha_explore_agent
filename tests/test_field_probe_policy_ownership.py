"""The shared diagnostic template limit is a domain policy, not a workflow detail."""
import unittest

from alpha_research.domain.field_probe_policy import (
    MAX_FIELDS_PER_PRESTUDY,
    MAX_PRESTUDY_DATASETS,
    MAX_PRESTUDY_SIMULATIONS,
    MAX_PROBES_PER_FIELD,
)
from alpha_research.workflows.regular.field_probe_plan import (
    MAX_PROBES_PER_FIELD as WORKFLOW_COMPATIBILITY_EXPORT,
)


class FieldProbePolicyOwnershipTests(unittest.TestCase):
    def test_regular_workflow_reexports_the_domain_owned_limit(self):
        self.assertEqual(MAX_PROBES_PER_FIELD, 12)
        self.assertEqual(MAX_FIELDS_PER_PRESTUDY, 100)
        self.assertEqual(MAX_PRESTUDY_DATASETS, 16)
        self.assertEqual(MAX_PRESTUDY_SIMULATIONS, 1200)
        self.assertIs(WORKFLOW_COMPATIBILITY_EXPORT, MAX_PROBES_PER_FIELD)


if __name__ == "__main__":
    unittest.main()
