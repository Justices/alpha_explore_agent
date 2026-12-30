"""Model output packets are independent of platform groups and durable cursors."""
import unittest

from alpha_research.integrations.model.prompts import instruction_for


class FieldGenerationPacketTests(unittest.TestCase):
    def test_prompt_preserves_research_contract_with_concise_output(self):
        prompt = instruction_for("construct_field_expressions")
        self.assertIn("one complete JSON object", prompt)
        self.assertIn("normally one or two sentences", prompt)
        self.assertIn("EXACTLY THREE variants IN ORDER", prompt)
        self.assertIn("failure_criterion", prompt)
        self.assertIn("complete fields pool", prompt)


if __name__ == "__main__":
    unittest.main()
