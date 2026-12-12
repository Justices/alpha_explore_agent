"""Model output packets are independent of platform groups and durable cursors."""
import unittest

from alpha_research.integrations.model.prompts import instruction_for
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline.common import (
    GROUP_SIZE, MODEL_FIELD_PACKET_SIZE, field_generation_progress,
)


class FieldGenerationPacketTests(unittest.TestCase):
    def test_new_packets_are_small_without_changing_platform_groups(self):
        self.assertEqual(GROUP_SIZE, 8)
        self.assertEqual(MODEL_FIELD_PACKET_SIZE, 4)
        self.assertEqual(field_generation_progress(None, 40),
                         {"next_field_offset": 0, "packet_size": 4})

    def test_legacy_cursor_migrates_without_repeating_or_skipping_fields(self):
        fields = list(range(37))
        for old_size, cursor in ((16, 16), (8, 24), (4, 28), (16, 37)):
            with self.subTest(old_size=old_size, cursor=cursor):
                saved = {"next_field_offset": cursor, "packet_size": old_size}
                result = field_generation_progress(saved, len(fields))
                size = result["packet_size"]
                starts = range(result["next_field_offset"], len(fields), size)
                packets = [fields[start:start + size] for start in starts]
                self.assertEqual([field for packet in packets for field in packet],
                                 fields[cursor:])
                self.assertTrue(all(len(packet) <= 4 for packet in packets))
                self.assertEqual(saved["packet_size"], old_size)

    def test_invalid_legacy_cursor_is_not_silently_repaired(self):
        for cursor, size in ((4, 16), (3, 4), (-1, 8), (41, 16), (0, 3), (False, 8)):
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
