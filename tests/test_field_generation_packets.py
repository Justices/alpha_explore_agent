"""Model output packets are independent of platform groups and durable cursors."""
import unittest

from alpha_research.integrations.model.prompts import instruction_for
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline.common import (
    ANCHOR_PACKING, GROUP_SIZE, MODEL_FIELD_PACKET_SIZE, field_generation_progress, generation_ranges,
)


class FieldGenerationPacketTests(unittest.TestCase):
    def test_new_packets_are_small_without_changing_platform_groups(self):
        self.assertEqual(GROUP_SIZE, 8)
        self.assertEqual(MODEL_FIELD_PACKET_SIZE, 4)
        self.assertEqual(field_generation_progress(None, 40),
                         {"next_field_offset": 0, "packet_size": 4})

    def test_current_cursor_resumes_without_repeating_or_skipping_fields(self):
        for cursor in (0, 16, 28, 37):
            with self.subTest(cursor=cursor):
                saved = {"next_field_offset": cursor, "packet_size": 4}
                self.assertEqual(field_generation_progress(saved, 37), saved)

    def test_fixed_packets_count_selected_targets_and_bind_the_saved_size(self):
        fields = list(range(23))
        selected = set(fields[::2])
        generation = field_generation_progress(None, len(fields), fixed=True)
        self.assertEqual(generation["packet_size"], 10)
        self.assertEqual(list(generation_ranges(fields, selected, generation)), [(0, 19), (19, 23)])
        self.assertEqual(field_generation_progress(generation, 23), generation)
        old = {"next_field_offset": 7, "packet_size": 4, "packing": ANCHOR_PACKING}
        self.assertEqual(field_generation_progress(old, 23, fixed=True), old)
        for changed in (dict(generation, packet_size=4), dict(generation, packing=None),
                        dict(generation, packing="other"), dict(old, packet_size=10)):
            with self.assertRaises(BatchRecoveryRequired):
                field_generation_progress(changed, 23)

    def test_invalid_legacy_cursor_is_not_silently_repaired(self):
        for cursor, size in ((16, 16), (24, 8), (37, 16), (3, 4), (-1, 8), (41, 16), (0, 3), (False, 8)):
            with self.subTest(cursor=cursor, size=size):
                with self.assertRaises(BatchRecoveryRequired):
                    field_generation_progress({"next_field_offset": cursor,
                                               "packet_size": size}, 40)

    def test_prompt_preserves_research_contract_with_concise_output(self):
        prompt = instruction_for("construct_field_expressions")
        self.assertIn("one complete JSON object", prompt)
        self.assertIn("normally one or two sentences", prompt)
        self.assertIn("EXACTLY THREE variants IN ORDER", prompt)
        self.assertIn("failure_criterion", prompt)
        self.assertIn("complete fields pool", prompt)


if __name__ == "__main__":
    unittest.main()
