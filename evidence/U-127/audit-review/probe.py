"""Run from the checkout under review with python3 -I -B PATH/TO/probe.py."""
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path.cwd()))
from ai_union.adapters.core_au_store import CoreAUStore, encoded
from ai_union.adapters.work_execution_store import WorkExecutionStore
from ai_union.errors import CoreError
from ai_union.model_service import ServiceError
from tests.test_work_recovery import WorkRecoveryTests


class Audit(WorkRecoveryTests):
    def runTest(self):
        self.arrange()
        client = self.wire()
        original = client.request
        counts = dict(input_tokens=self.inputs, output_tokens=self.outputs)
        raw = dict(counts)
        if self.extra:
            raw.update(cached_input_tokens=0, actual_model=None,
                       modeld_usage={"inputTokens": self.inputs, "outputTokens": self.outputs})

        def reply(request_id, au_id):
            result = original(request_id, au_id)
            if len(client.lookups) == 2:
                raise ServiceError("controlled authorization recheck", 503)
            result["result"]["usage"] = raw
            return result

        client.request = reply
        status, value, _ = self.work_command(self.au_id, "run_step", {"work_id": "work-overview"})
        self.assertEqual(status, 200, value)
        card = self.card()
        step, = card["steps"]
        self.assertEqual((step["status"], step["dispatch_phase"], step["adoption_pending"]),
                         ("reserved", "observed", True))
        self.assertEqual(step["usage"], counts)
        budget = self.works()["works"][0]["budget"]
        self.assertEqual((budget["reserved"], budget["used"]), (1, 0))
        self.assertFalse(card.get("results") or card.get("tool_calls"))
        with self.app.work.store.transaction(self.directory) as cx:
            observation = WorkExecutionStore.load_observed(cx, step)
            self.assertEqual(observation["usage"], raw)
            state = json.loads(cx.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
            saved = state["work_runtime"]["works"]["work-overview"]["steps"][0]
            if self.fault in counts:
                saved["usage"][self.fault] += 1
            if self.fault in ("payload", "request"):
                if self.fault == "request":
                    observation["request_sha256"] = "0" * 64
                    saved["observed_sha256"] = hashlib.sha256(encoded(observation).encode()).hexdigest()
                else:
                    observation["usage"]["cached_input_tokens"] = 1
                cx.execute("UPDATE work_execution_observations SET payload=? WHERE step_ref=?",
                           (encoded(observation), step["step_ref"]))
            if self.fault:
                cx.execute("UPDATE state SET data=? WHERE id=1", (encoded(state),))

        def audit():
            return CoreAUStore().read(self.directory, self.au_id, creation=self.intent, verify=True)

        db = self.directory / "state.sqlite3"
        before = hashlib.sha256(db.read_bytes()).digest()
        if self.fault:
            with self.assertRaises(CoreError) as error:
                audit()
            self.assertEqual(error.exception.code, "incompatible_state")
            self.assertIn(self.fault_reason, str(error.exception.__cause__))
        else:
            self.assertEqual(audit()["au"]["work_runtime"]["works"]["work-overview"], card)
            self.assertEqual(self.card(), card)
            with self.app.work.store.transaction(self.directory) as cx:
                self.assertEqual(WorkExecutionStore.load_observed(cx, step), observation)
        self.assertEqual(hashlib.sha256(db.read_bytes()).digest(), before)
        self.assertEqual(len(client.posts), 1)
        self.assertEqual(client.lookups, [(step["model_request_id"], self.au_id)] * 2)

    def __str__(self):
        return f"{self.inputs}/{self.outputs} extra={self.extra} fault={self.fault or 'none'}"


if __name__ == "__main__":
    suite = unittest.TestSuite()
    faults = {"input_tokens": "原观察用量", "output_tokens": "原观察用量",
              "request": "输入摘要不匹配", "payload": "快照摘要已变化"}
    for inputs, outputs, extra in [(13, 6, False), (13, 6, True), (0, 0, True)]:
        for fault in [None, *faults] if extra else [None]:
            case = Audit()
            case.inputs, case.outputs, case.extra = inputs, outputs, extra
            case.fault, case.fault_reason = fault, faults.get(fault)
            suite.addTest(case)
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
