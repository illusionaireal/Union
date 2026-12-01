"""U-127: the audit fill must follow the sealed, validated observation.

Follow-ups in #82 comments 536 and 544: the fill first trusted the current usage, then trusted the
raw observation payload. The observation is only usable when the validated loader accepts its
digest and identity, and the sealed usage stays authoritative. The loader's request-digest check is
deliberately not reused: a settled recovery may keep a sealed observation written before the
current step's request digest changed.
"""
import hashlib
import json
import sqlite3
import unittest

from ai_union.adapters.governance_store import merge_observed_usage, sealed_observation_usage
from ai_union.errors import Rejected

SEALED = {"input_tokens": 13, "output_tokens": 6}
TAMPERED = {"input_tokens": 14, "output_tokens": 6}


def payload_for(step_ref, usage, request_sha="a" * 64):
    return {"step_ref": step_ref, "attempt_id": "attempt-1", "model_request_id": "model-1",
            "request_sha256": request_sha, "usage": usage}


def step_for(step_ref, payload=None, observed_sha=None, request_sha=None):
    return {"step_ref": step_ref, "attempt_id": "attempt-1", "model_request_id": "model-1",
            "request_sha256": request_sha if request_sha is not None else (payload or {}).get("request_sha256"),
            "observed_sha256": observed_sha}


def sealed_step(step_ref, usage=SEALED, request_sha="a" * 64):
    payload = payload_for(step_ref, usage, request_sha)
    raw = json.dumps(payload, ensure_ascii=False)
    return step_for(step_ref, payload, hashlib.sha256(raw.encode("utf-8")).hexdigest())


def memory_db(step_ref, stored_payload=None):
    cx = sqlite3.connect(":memory:")
    cx.execute("CREATE TABLE work_execution_observations(step_ref TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    if stored_payload is not None:
        cx.execute("INSERT INTO work_execution_observations VALUES(?,?)",
                   (step_ref, json.dumps(stored_payload, ensure_ascii=False)))
    return cx


class SealedObservationLookupTests(unittest.TestCase):
    def test_a_validated_observation_reports_its_sealed_usage(self):
        cx = memory_db("step-1", payload_for("step-1", SEALED))
        self.assertEqual(sealed_observation_usage(cx, sealed_step("step-1")), (SEALED, True))

    def test_a_missing_observation_reports_absence(self):
        cx = memory_db("step-1")
        self.assertEqual(sealed_observation_usage(cx, sealed_step("step-1")), (None, False))

    def test_a_database_without_the_table_reports_absence(self):
        cx = sqlite3.connect(":memory:")
        self.assertEqual(sealed_observation_usage(cx, sealed_step("step-1")), (None, False))

    def test_a_tampered_payload_is_rejected_instead_of_trusted(self):
        cx = memory_db("step-1", payload_for("step-1", TAMPERED))
        with self.assertRaises(Rejected):
            sealed_observation_usage(cx, sealed_step("step-1"))

    def test_a_tampered_request_digest_inside_the_payload_is_rejected(self):
        stored = payload_for("step-1", SEALED, request_sha="b" * 64)
        cx = memory_db("step-1", stored)
        with self.assertRaises(Rejected):
            sealed_observation_usage(cx, sealed_step("step-1"))

    def test_a_step_whose_request_digest_differs_from_the_payload_is_refused(self):
        cx = memory_db("step-1", payload_for("step-1", SEALED))
        step = sealed_step("step-1")
        step["request_sha256"] = "c" * 64
        with self.assertRaises(Rejected):
            sealed_observation_usage(cx, step)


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
