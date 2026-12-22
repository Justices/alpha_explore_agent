"""Regression contracts for section10 semantic recovery."""


from tests.profile_case import ProfileCase


class Section10SemanticRecoveryTests(ProfileCase):
    def test_before_and_after_each_semantic_checkpoint_write(self):
        self.stopped()
        self.assertEqual(self.build()["processed"],2)
        self.assertEqual(len(self.invocations),1)

    def test_before_and_after_cached_prefix_checkpoint(self):
        self.execute()
        self.preview(seed=False)
        self.activate()
        self.assertEqual(self.build()["model_calls"],0)
        self.assertEqual(self.build()["processed"],2)
