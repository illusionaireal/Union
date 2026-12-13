"""Run from the checkout under review with python3 -I -B PATH/TO/probe.py."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path.cwd()))
from tests.test_core_work import work_data
from tests.test_work_recovery import WorkRecoveryTests


class Handoff(WorkRecoveryTests):
    def __str__(self):
        return self.scenario

    def runTest(self):
        self.arrange()
        recipient = work_data(work_id="work-recipient", member_id="member-recipient",
                              binding_id="binding-recipient", definition_id="definition-recipient",
                              mandate_id="mandate-recipient", tools=["read_document", "list_documents"])
        self.assertEqual(self.work(data=recipient)[1]["receipt"]["status"], "succeeded")
        client = self.wire()
        client.crash_post = True
        with self.assertRaises(KeyboardInterrupt):
            self.app.work.run_step(self.token, self.request_value())
        old, = self.card()["steps"]
        self.assertTrue(old["request_sha256"])
        self.success("handoff_responsibility", dict(from_binding_id="binding-ai-overview",
                     to_binding_id="binding-recipient", reason="handoff with outstanding call"))
        read = client.request

        def reply(request_id, au_id):
            record = read(request_id, au_id)
            if request_id == old["model_request_id"]:
                record.update(state="interrupted", action_authorized=False)
                record.update(self.changes)
                record["result"] = {"message": {"content": "OLD_PRIVATE_BODY",
                                    "tool_calls": [{"id": "OLD_TOOL_CALL", "name": "read_document"}]},
                                    "usage": self.usage}
            return record

        client.request = reply
        status, value, command = self.work_command(self.au_id, "reconcile_step", dict(
            work_id="work-overview", step_id=old["step_ref"], status="used", reason="verify original"))
        self.assertEqual(status, 200)
        replay = self.request("/api/v1/work/commands", command)[1]
        self.assertEqual(replay["receipt"], value["receipt"])
        card = self.card()
        self.assertEqual(card["responsible_binding_id"], "binding-recipient")
        step, = card["steps"]
        self.assertEqual(client.lookups, [(old["model_request_id"], self.au_id)])
        self.assertEqual(len(client.posts), 1)
        self.assertFalse(card.get("results") or card.get("tool_calls"))
        self.assertEqual(step["model_request_id"], old["model_request_id"])
        if self.expected is None:
            self.assertEqual(step, old)
            self.assertEqual(value["receipt"]["model_outcome"], "unknown")
        else:
            self.assertEqual(value["receipt"]["model_outcome"], "not_adoptable")
            self.assertEqual((step["status"], step["usage"]), ("used", self.expected))
        self.work_command(self.au_id, "finish_attempt", dict(work_id="work-overview",
                          attempt_id=self.attempt_id, outcome="stopped", reason="close previous attempt"))
        _, attempt, _ = self.work_command(self.au_id, "start_attempt", {"work_id": "work-overview"})
        if self.expected is None:
            self.assertEqual(attempt["receipt"]["status"], "rejected")
            return
        self.assertEqual(attempt["receipt"]["status"], "succeeded")
        client.crash_post = False
        self.app.work.run_step(self.token, self.request_value())
        self.assertEqual(len(client.posts), 2)
        self.assertNotEqual(client.posts[1]["id"], old["model_request_id"])
        self.assertEqual(client.lookups.count((old["model_request_id"], self.au_id)), 1)
        combined = json.dumps([client.posts[1], self.card()])
        for marker in ("OLD_PRIVATE_BODY", "OLD_TOOL_CALL"):
            self.assertNotIn(marker, combined)
        self.assertEqual(self.card()["steps"][0], step)


if __name__ == "__main__":
    normal = dict(input_tokens=13, output_tokens=6)
    zero = dict(input_tokens=0, output_tokens=0)
    suite = unittest.TestSuite()
    for scenario, changes, usage, expected in [
        ("original", {}, normal | {"cached_input_tokens": 3}, normal),
        ("zero", {}, zero, zero),
        ("partial", {}, {"input_tokens": 0, "output_tokens": False}, {"input_tokens": 0}),
        ("wrong AU", {"au_id": "other-au"}, normal, None),
        ("wrong ID", {"id": "other-request"}, normal, None),
        ("digest absent", {"request_digest": None}, normal, None),
        ("wrong digest", {"request_digest": "0" * 64}, normal, None),
        ("unknown", {}, {"input_tokens": False, "output_tokens": -1}, None),
        ("completed mismatch", {"state": "completed", "request_digest": "0" * 64}, normal, None),
    ]:
        case = Handoff()
        case.scenario, case.changes, case.usage, case.expected = scenario, changes, usage, expected
        suite.addTest(case)
    suite.addTest(WorkRecoveryTests("test_reconciliation_queries_original_request_without_post_or_adopting_content"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
