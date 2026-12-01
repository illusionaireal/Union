"""U-127: the governance audit must not let a current step rewrite a sealed usage.

Reviewed finding 505 blocker 2: verify_integrity backfilled the adopted step from the current
record, including ``usage``. When the adoption already sealed a usage (13 in / 6 out) and only
the current step is edited to 14, that overwrite made ``adopted == state`` hold and the tamper
was accepted instead of surfacing as an inconsistency.
"""
import unittest

from ai_union.adapters.governance_store import merge_observed_usage

SEALED = {"input_tokens": 13, "output_tokens": 6}
TAMPERED = {"input_tokens": 14, "output_tokens": 6}


class MergeObservedUsageTests(unittest.TestCase):
    def test_a_sealed_usage_is_not_overwritten_by_the_current_step(self):
        earlier = {"step_ref": "step-1", "dispatch_phase": "prepared", "usage": SEALED}
        merge_observed_usage(earlier, {"observed_sha256": "a" * 64, "usage": TAMPERED})
        self.assertEqual(earlier["usage"], SEALED)
        self.assertEqual(earlier["dispatch_phase"], "observed")
        self.assertTrue(earlier["adoption_pending"])

    def test_an_adopted_step_without_a_usage_takes_the_observed_usage(self):
        earlier = {"step_ref": "step-2", "dispatch_phase": "prepared"}
        merge_observed_usage(earlier, {"observed_sha256": "b" * 64, "usage": SEALED})
        self.assertEqual(earlier["usage"], SEALED)
        self.assertTrue(earlier["adoption_pending"])

    def test_a_missing_usage_stays_missing_instead_of_becoming_null(self):
        earlier = {"step_ref": "step-3", "dispatch_phase": "prepared", "usage": None}
        merge_observed_usage(earlier, {"observed_sha256": "c" * 64})
        self.assertIsNone(earlier["usage"])
