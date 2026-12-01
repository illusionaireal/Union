"""U-127: the audit fill must follow the sealed observation, not the current record.

Reviewed finding 505 blocker 2 (and the follow-up in #82 comment 536): verify_integrity filled
the adopted step's usage from the current record, so (a) an adopter with a sealed usage could be
overwritten, (b) an un-adopted step could take a current usage that no sealed observation backs,
and (c) a missing sealed observation was accepted. The sealed observation stays authoritative.
"""
import json
import sqlite3
import unittest

from ai_union.adapters.governance_store import merge_observed_usage, sealed_observation_usage
from ai_union.errors import Rejected

SEALED = {"input_tokens": 13, "output_tokens": 6}
TAMPERED = {"input_tokens": 14, "output_tokens": 6}


def memory_db(step_ref, payload=None):
    cx = sqlite3.connect(":memory:")
    cx.execute("CREATE TABLE work_execution_observations(step_ref TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    if payload is not None:
        cx.execute("INSERT INTO work_execution_observations VALUES(?,?)", (step_ref, json.dumps(payload)))
    return cx


class SealedObservationLookupTests(unittest.TestCase):
    def test_an_existing_observation_reports_its_sealed_usage(self):
        cx = memory_db("step-1", {"step_ref": "step-1", "usage": SEALED})
        self.assertEqual(sealed_observation_usage(cx, {"step_ref": "step-1"}), (SEALED, True))

    def test_a_missing_observation_reports_absence(self):
        cx = memory_db("step-1")
        self.assertEqual(sealed_observation_usage(cx, {"step_ref": "step-1"}), (None, False))

    def test_a_database_without_the_table_reports_absence(self):
        cx = sqlite3.connect(":memory:")
        self.assertEqual(sealed_observation_usage(cx, {"step_ref": "step-1"}), (None, False))


class MergeObservedUsageTests(unittest.TestCase):
    def test_a_sealed_usage_is_not_overwritten_by_the_current_step(self):
        earlier = {"step_ref": "step-1", "dispatch_phase": "prepared", "usage": SEALED}
        merge_observed_usage(earlier, {"usage": TAMPERED}, SEALED, True)
        self.assertEqual(earlier["usage"], SEALED)
        self.assertEqual(earlier["dispatch_phase"], "observed")
        self.assertTrue(earlier["adoption_pending"])

    def test_a_step_without_history_takes_the_sealed_usage(self):
        earlier = {"step_ref": "step-2", "dispatch_phase": "prepared"}
        merge_observed_usage(earlier, {"usage": SEALED}, SEALED, True)
        self.assertEqual(earlier["usage"], SEALED)

    def test_a_current_usage_without_its_sealed_observation_is_refused(self):
        earlier = {"step_ref": "step-3", "dispatch_phase": "prepared"}
        with self.assertRaises(Rejected):
            merge_observed_usage(earlier, {"usage": TAMPERED}, None, False)

    def test_a_current_usage_that_differs_from_its_sealed_usage_is_refused(self):
        earlier = {"step_ref": "step-4", "dispatch_phase": "prepared"}
        with self.assertRaises(Rejected):
            merge_observed_usage(earlier, {"usage": TAMPERED}, SEALED, True)

    def test_an_observation_without_any_usage_still_advances_the_phase(self):
        earlier = {"step_ref": "step-5", "dispatch_phase": "prepared"}
        merge_observed_usage(earlier, {"usage": None}, None, True)
        self.assertIsNone(earlier["usage"])
        self.assertTrue(earlier["adoption_pending"])
