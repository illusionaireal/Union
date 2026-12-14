"""U-092 original-attempt recovery through real HTTP and SQLite, no real models."""
import copy
import json
import sqlite3
import unittest
from unittest.mock import patch

from ai_union.adapters.core_au_store import CoreAUStore, encoded
from ai_union.adapters.work_execution_store import WorkExecutionStore
from ai_union.model_service import ServiceError
from ai_union.work_transport import ModeldWorkTransport

from tests.test_core_work import work_data
from tests.test_work_dispatch import WorkDispatchTests, CallbackTransport


class RecoveryClient:
    def __init__(self):
        self.requests = {}
        self.posts = []
        self.lookups = []
        self.crash_post = False
        self.authorized = True

    def call(self, method, path, body=None, *, wire_payload=None):
        assert method == "POST" and path == ("/v1/wire-requests" if wire_payload is not None else "/v1/requests")
        assert body["id"] not in self.requests, "original model request POST replay"
        self.posts.append(copy.deepcopy(body))
        self.requests[body["id"]] = copy.deepcopy(body)
        if self.crash_post:
            raise KeyboardInterrupt("controlled process loss after POST")
        return {"id": body["id"], "state": "queued"}

    def request(self, request_id, au_id):
        import hashlib
        self.lookups.append((request_id, au_id))
        body = self.requests.get(request_id)
        if body is None:
            raise ServiceError("not_found", 404)
        digest = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True,
                                         separators=(",", ":")).encode("utf-8")).hexdigest()
        return {"id": request_id, "au_id": au_id, "state": "completed", "request_digest": digest,
                "action_authorized": self.authorized,
                "result": {"message": {"content": "original recovered result", "tool_calls": []},
                           "usage": {"input_tokens": 13, "output_tokens": 6}}}

    def events(self, request_id, au_id, after=0):
        return {"events": []}


class WorkRecoveryTests(WorkDispatchTests):
    def wire(self, client=None):
        client = client or RecoveryClient()
        connection = self.state()["model_access"]["connections"]["connection-a"]
        self.app.work.transport = ModeldWorkTransport(client, self.au_id, connection)
        return client

    def recover(self, **changes):
        data = {"work_id": "work-overview", "attempt_id": self.attempt_id,
                "reason": "recover the original execution after controlled host restart"}
        data.update(changes)
        return self.work_command(self.au_id, "recover_work", data)

    def test_dispatching_recovery_only_gets_original_digest_and_adopts_same_step(self):
        request = self.arrange()
        client = self.wire()
        client.crash_post = True
        with self.assertRaises(KeyboardInterrupt):
            self.app.work.run_step(self.token, request)
        original = copy.deepcopy(self.card()["steps"][0])
        self.assertEqual(original.get("dispatch_phase"), "dispatching")
        with self.app.work.store.transaction(self.directory) as cx:
            phases = {row[0] for row in cx.execute("SELECT kind FROM governance_events")}
        self.assertNotIn('work_dispatch_dispatching', phases)
        self.assertEqual(len(original.get("request_sha256", "")), 64)
        self.stop(); self.start()
        self.wire(client)
        status, value, _ = self.recover()
        self.assertEqual(status, 200, value)
        self.assertEqual(value["receipt"]["status"], "succeeded", value)
        step = self.card()["steps"][0]
        self.assertEqual((step["step_ref"], step["attempt_id"], step["model_request_id"]),
                         (original["step_ref"], self.attempt_id, original["model_request_id"]))
        self.assertEqual(step["status"], "used", step)
        self.assertEqual(step["usage"], {"input_tokens": 13, "output_tokens": 6})
        self.assertEqual(len(client.posts), 1)
        self.assertEqual(client.lookups, [(step["model_request_id"], self.au_id)] * 2)
        self.assertEqual(self.card()["results"][0]["content"], "original recovered result")

    def test_release_audit_preserves_modeld_usage_waiting_for_authorization_recheck(self):
        self.arrange()
        client = self.wire()
        raw_usage = {
            "input_tokens": 13, "output_tokens": 0, "cached_input_tokens": 3,
            "cache_write_tokens": None, "reasoning_tokens": None, "actual_model": None,
            "account_ref": "fixture-account", "resolved_model": "fixture-model",
            "modeld_usage": {"inputTokens": 13, "outputTokens": 0},
        }
        read_original = client.request

        def modeld_reply(request_id, au_id):
            value = read_original(request_id, au_id)
            if len(client.lookups) == 2:
                raise ServiceError("authorization read temporarily unavailable", 503)
            value["result"]["usage"] = raw_usage
            return value

        client.request = modeld_reply
        status, value, _ = self.work_command(self.au_id, "run_step", {"work_id": "work-overview"})
        self.assertEqual(status, 200, value)
        original = self.card()
        step = original["steps"][0]
        self.assertEqual((step["status"], step["dispatch_phase"], step["adoption_pending"]),
                         ("reserved", "observed", True))
        self.assertEqual(step["usage"], {"input_tokens": 13, "output_tokens": 0})
        self.assertEqual(original.get("results", []), [])
        self.assertEqual(original.get("tool_calls", []), [])
        with self.app.work.store.transaction(self.directory) as cx:
            self.assertEqual(WorkExecutionStore.load_observed(cx, step)["usage"], raw_usage)

        audited = CoreAUStore().read(self.directory, self.au_id, creation=self.intent, verify=True)
        self.assertEqual(audited["au"]["work_runtime"]["works"]["work-overview"], original)
        self.assertEqual(self.card(), original)
        self.assertEqual(client.lookups, [(step["model_request_id"], self.au_id)] * 2)
        self.assertEqual(len(client.posts), 1)

    def test_late_observation_after_usage_reconciliation_keeps_settlement_on_restart(self):
        from ai_union.application.work_recovery import observe
        request = self.arrange()
        client = self.wire()
        client.crash_post = True
        with self.assertRaises(KeyboardInterrupt):
            self.app.work.run_step(self.token, request)
        step = self.card()['steps'][0]
        _, value, _ = self.work_command(self.au_id, 'reconcile_step', {
            'work_id': 'work-overview', 'step_id': step['step_ref'], 'status': 'used', 'reason': '核对原请求用量'})
        self.assertEqual(value['receipt']['model_outcome'], 'not_adoptable', value)
        usage = self.card()['steps'][0]['usage']
        version = self.state()['version']
        observe(self.app.work, self.directory, self.intent, request, self.principal,
                {'content': 'late private observation'}, {'input_tokens': 20}, action_authorized=False)
        self.stop(); self.start()
        step = self.card()['steps'][0]
        self.assertTrue(step['observed_sha256'])
        self.assertEqual((step['status'], step['adoption_pending'], step['usage']), ('used', False, usage))
        self.assertEqual(self.state()['version'], version)
        self.assertEqual(self.card().get('results', []), [])
        self.assertEqual(len(client.posts), 1)

    def test_proven_prepared_recovery_dispatches_frozen_original_request_once(self):
        request = self.arrange()
        client = self.wire()
        def before_dispatch(state):
            if state['work_runtime']['works']['work-overview']['steps'][0]['dispatch_phase'] == 'dispatching':
                self.assertEqual(client.posts, [])
                raise KeyboardInterrupt("controlled loss before dispatching commit")
            return encoded(state)
        with patch("ai_union.application.work_recovery.encoded", side_effect=before_dispatch):
            with self.assertRaises(KeyboardInterrupt):
                self.app.work.run_step(self.token, request)
        original_step = copy.deepcopy(self.card()["steps"][0])
        self.assertEqual(original_step.get("dispatch_phase"), "prepared")
        self.stop(); self.start()
        self.wire(client)
        status, value, _ = self.recover()
        self.assertEqual(value["receipt"]["status"], "succeeded", value)
        self.assertEqual(len(client.posts), 1)
        self.assertEqual(client.posts[0]["id"], original_step["model_request_id"])
        self.assertEqual(self.card()["steps"][0]["status"], "used")

    def test_completed_fact_survives_adoption_crash_and_recovers_without_network(self):
        request = self.arrange()
        client = self.wire()
        save = self.app.work.store.save
        def fail_adoption(cx, state, charter, command, *args, **kwargs):
            if command["kind"] == "work_dispatch_adopted":
                raise KeyboardInterrupt("controlled crash in adoption transaction")
            return save(cx, state, charter, command, *args, **kwargs)
        with patch.object(self.app.work.store, "save", side_effect=fail_adoption):
            with self.assertRaises(KeyboardInterrupt):
                self.app.work.run_step(self.token, request)
        step = self.card()["steps"][0]
        self.assertTrue(step.get("adoption_pending"), step)
        self.assertEqual(step["usage"], {"input_tokens": 13, "output_tokens": 6})
        self.assertEqual(self.card().get("results", []), [])
        self.stop(); self.start()
        self.wire(client)
        prior_queries = len(client.lookups)
        _, value, _ = self.recover()
        self.assertEqual(value["receipt"]["status"], "succeeded", value)
        self.assertEqual(self.card()["steps"][0]["status"], "used")
        self.assertFalse(self.card()["steps"][0]["adoption_pending"])
        self.assertEqual(len(client.posts), 1)
        self.assertEqual(len(client.lookups), prior_queries + 1, "only current original-request authorization is read")

    def test_current_remote_revocation_keeps_saved_completed_usage_without_adopting(self):
        request = self.arrange()
        client = self.wire()
        save = self.app.work.store.save
        def fail_adoption(cx, state, charter, command, *args, **kwargs):
            if command["kind"] == "work_dispatch_adopted": raise KeyboardInterrupt("after observing")
            return save(cx, state, charter, command, *args, **kwargs)
        with patch.object(self.app.work.store, "save", side_effect=fail_adoption):
            with self.assertRaises(KeyboardInterrupt): self.app.work.run_step(self.token, request)
        self.stop(); self.start()
        self.wire(client)
        client.authorized = False
        _, value, _ = self.recover()
        self.assertEqual(value["receipt"]["status"], "succeeded", value)
        step = self.card()["steps"][0]
        self.assertEqual(step["status"], "used")
        self.assertEqual(step.get("model_outcome"), "not_adoptable", step)
        self.assertEqual(step["usage"], {"input_tokens": 13, "output_tokens": 6})
        self.assertEqual(self.card().get("results", []), [])
        self.assertEqual(len(client.posts), 1)

    def test_closed_host_late_completion_preserves_fact_without_tools_or_adoption(self):
        request = self.arrange()
        message = {"content": None, "tool_calls": [{"id": "read-after-close", "type": "function",
                   "function": {"name": "read_document", "arguments": '{"path":"nested/a.md"}'}}]}
        old_service = self.app.work
        self.app.work.transport = CallbackTransport(lambda package: self.app.close(), message)
        with patch("ai_union.application.work.documents.read_text", return_value=("late", "0" * 64, 4)) as reader:
            receipt = old_service.run_step(self.token, request)
        reader.assert_not_called()
        self.assertEqual(receipt.get("model_outcome"), "unknown", receipt)
        self.assertEqual(self.card().get("tool_calls", []), [])
        self.assertTrue(self.card()["steps"][0].get("adoption_pending"))
        self.assertEqual(self.card()["steps"][0]["usage"], {"input_tokens": 11, "output_tokens": 4})

    def test_current_host_new_recovery_cannot_increment_owner_epoch(self):
        self.arrange()
        self.stop(); self.start()
        _, first, _ = self.recover()
        self.assertEqual(first["receipt"]["status"], "succeeded", first)
        owner = copy.deepcopy(self.card()["attempts"][0]["execution_owner"])
        _, second, _ = self.recover()
        self.assertEqual(second["receipt"]["status"], "rejected", second)
        self.assertEqual(self.card()["attempts"][0]["execution_owner"], owner)

    def test_read_projection_reports_actual_recovery_without_claiming_or_private_body(self):
        request = self.arrange()
        self.app.work.transport = CallbackTransport()
        self.app.work.run_step(self.token, request)
        self.assertFalse(self.works()["works"][0]["attempts"][0].get("recovery", {}).get("eligible", True))
        self.stop(); self.start()
        before = self.dump()
        statements = []
        connect = sqlite3.connect

        def traced(*args, **kwargs):
            connection = connect(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        with patch('sqlite3.connect', side_effect=traced):
            attempt = self.works()["works"][0]["attempts"][0]
        self.assertTrue(attempt.get("recovery", {}).get("eligible"), attempt)
        self.assertEqual(sum('SELECT data FROM state WHERE id=1' in statement for statement in statements), 1)
        self.assertEqual(self.dump(), before)
        serialized = json.dumps(self.works())
        self.assertNotIn("wire_body", serialized)
        self.assertNotIn("messages", serialized)

    def test_two_recoverers_and_superseded_replay_leave_one_current_epoch(self):
        import threading
        self.arrange()
        self.stop(); self.start()
        data = {"work_id": "work-overview", "attempt_id": self.attempt_id, "reason": "competing recovery"}
        version = self.state()["version"]
        outcomes = []
        def claim():
            outcomes.append(self.work_command(self.au_id, "recover_work", data, version=version))
        threads = [threading.Thread(target=claim) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(10)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        winners = [item for item in outcomes if item[1]["receipt"]["status"] == "succeeded"]
        self.assertEqual(len(winners), 1, outcomes)
        first_request = winners[0][2]
        self.assertEqual(self.card()["attempts"][0]["execution_owner"]["epoch"], 1)
        self.stop(); self.start()
        _, second, _ = self.recover()
        self.assertEqual(second["receipt"]["status"], "succeeded", second)
        current = copy.deepcopy(self.card()["attempts"][0]["execution_owner"])
        self.assertEqual(current["epoch"], 2)
        self.assertEqual(self.request("/api/v1/work/commands", first_request)[1]["receipt"], winners[0][1]["receipt"])
        self.assertEqual(self.card()["attempts"][0]["execution_owner"], current)

    def test_close_before_dispatch_commit_preserves_prepared_for_next_host(self):
        request = self.arrange()
        client = self.wire()
        from ai_union.application import work_recovery
        original = work_recovery.send_prepared
        def close_first(*args):
            self.app.close()
            return original(*args)
        with patch.object(work_recovery, "send_prepared", side_effect=close_first):
            receipt = self.app.work.run_step(self.token, request)
        self.assertEqual(client.posts, [])
        step = self.card()["steps"][0]
        self.assertEqual((step["status"], step["dispatch_phase"]), ("reserved", "prepared"), receipt)

    def test_old_epoch_worker_cannot_settle_new_owner_observation(self):
        request = self.arrange()
        client = self.wire()
        client.crash_post = True
        with self.assertRaises(KeyboardInterrupt): self.app.work.run_step(self.token, request)
        old_service = self.app.work
        from ai_union.domain.work_recovery import owner
        old_owner = copy.deepcopy(owner(self.card()["attempts"][0]))
        self.stop(); self.start()
        self.wire(client)
        _, value, _ = self.recover()
        self.assertEqual(value["receipt"]["status"], "succeeded", value)
        before = self.dump()
        from ai_union.application.work_recovery import adopt_observed
        adopt_observed(old_service, self.token, self.directory, self.intent, request, self.principal, old_owner)
        self.assertEqual(self.dump(), before)

    def test_unknown_original_get_404_keeps_same_reservation_and_never_posts(self):
        request = self.arrange()
        client = self.wire()
        client.crash_post = True
        with self.assertRaises(KeyboardInterrupt): self.app.work.run_step(self.token, request)
        self.stop(); self.start()
        self.wire(client)
        with patch.object(client, "request", side_effect=ServiceError("missing", 404)):
            _, value, _ = self.recover()
        self.assertEqual(value["receipt"]["status"], "succeeded", value)
        self.assertEqual(self.card()["steps"][0]["status"], "reserved")
        self.assertEqual(len(client.posts), 1)

    def test_original_loop_resumes_tool_progress_with_same_attempt_and_original_commands(self):
        request = self.arrange() | {"kind": "run_loop"}
        message = {"content": None, "tool_calls": [{"id": "read-loop", "type": "function",
                   "function": {"name": "read_document", "arguments": '{"path":"nested/a.md"}'}}]}
        self.app.work.transport = CallbackTransport(message=message)
        run_step = self.app.work.run_step
        def interrupt_next(token, command, **options):
            if command["id"].endswith("-t2"): raise KeyboardInterrupt("after first committed tool turn")
            return run_step(token, command, **options)
        with patch.object(self.app.work, "run_step", side_effect=interrupt_next):
            with self.assertRaises(KeyboardInterrupt): self.app.work.run_loop(self.token, request)
        first_step = copy.deepcopy(self.card()["steps"][0])
        document = self.root / "authorized-docs" / "nested" / "a.md"
        old_text = document.read_text(encoding="utf-8")
        document.write_text("changed after committed tool", encoding="utf-8")
        self.stop(); self.start()
        seen = []
        class Continue(CallbackTransport):
            def chat(inner, package, messages, tools):
                seen.extend(copy.deepcopy(messages))
                return super().chat(package, messages, tools)
        self.app.work.transport = channel = Continue()
        _, value, _ = self.recover()
        self.assertEqual(value["receipt"]["status"], "succeeded", value)
        self.assertEqual(len(channel.calls), 1)
        self.assertEqual(len(self.card()["attempts"]), 1)
        self.assertEqual([s["command_id"] for s in self.card()["steps"]], [request["id"] + "-t1", request["id"] + "-t2"])
        self.assertEqual(self.card()["steps"][0], first_step)
        self.assertEqual(json.loads(next(m for m in seen if m["role"] == "tool")["content"])["content"], old_text)

    def test_tampered_private_snapshot_is_refused_before_recovery_owner_changes(self):
        request = self.arrange()
        client = self.wire()
        client.crash_post = True
        with self.assertRaises(KeyboardInterrupt): self.app.work.run_step(self.token, request)
        self.stop(); self.start()
        before_owner = copy.deepcopy(self.card()["attempts"][0]["execution_owner"])
        with self.app.work.store.transaction(self.directory) as cx:
            cx.execute("UPDATE work_execution_requests SET payload='{}'")
        self.wire(client)
        status, value, _ = self.recover()
        self.assertEqual(status, 200, value)
        self.assertEqual(value["receipt"]["status"], "rejected", value)
        self.assertEqual(self.card()["attempts"][0]["execution_owner"], before_owner)
        self.assertEqual(len(client.posts), 1)

    def test_revoked_material_binding_refuses_original_context_recovery(self):
        request = self.arrange()
        self.app.work.transport = CallbackTransport(message={"content": None, "tool_calls": [
            {"id": "read-permission", "type": "function", "function": {
                "name": "read_document", "arguments": '{"path":"nested/a.md"}'}}]})
        self.app.work.run_step(self.token, request)
        self.stop(); self.start()
        (self.root / "document-roots.json").unlink()
        before_owner = copy.deepcopy(self.card()["attempts"][0]["execution_owner"])
        _, value, _ = self.recover()
        self.assertEqual(value["receipt"]["status"], "rejected", value)
        self.assertEqual(self.card()["attempts"][0]["execution_owner"], before_owner)

    def test_close_after_dispatch_marker_before_post_keeps_original_uncertainty(self):
        request = self.arrange()
        client = self.wire()
        channel = self.app.work.transport
        chat = channel.chat_body
        def close_now(body, **kwargs):
            self.app.close()
            return chat(body, **kwargs)
        with patch.object(channel, "chat_body", side_effect=close_now):
            receipt = self.app.work.run_step(self.token, request)
        self.assertEqual(client.posts, [])
        step = self.card()["steps"][0]
        self.assertEqual((step["status"], step["dispatch_phase"]), ("reserved", "dispatching"), receipt)

    def test_original_digest_mismatch_lookup_cannot_adopt_or_replay(self):
        request = self.arrange()
        client = self.wire()
        client.crash_post = True
        with self.assertRaises(KeyboardInterrupt): self.app.work.run_step(self.token, request)
        self.stop(); self.start()
        self.wire(client)
        query = client.request
        def mismatch(*args):
            return query(*args) | {"request_digest": "0" * 64}
        with patch.object(client, "request", side_effect=mismatch): _, value, _ = self.recover()
        self.assertEqual(value["receipt"]["status"], "succeeded", value)
        self.assertEqual(self.card()["steps"][0]["status"], "reserved")
        self.assertEqual(self.card().get("results", []), [])
        self.assertEqual(len(client.posts), 1)

    def test_restart_reclaims_original_attempt_and_reuses_committed_tool_context(self):
        request = self.arrange()
        message = {"content": None, "tool_calls": [{"id": "read-original", "type": "function",
                   "function": {"name": "read_document", "arguments": '{"path":"nested/a.md"}'}}]}
        self.app.work.transport = CallbackTransport(message=message)
        self.assertEqual(self.app.work.run_step(self.token, request)["status"], "succeeded")
        original = copy.deepcopy(self.card())
        old_instance = self.app.instance
        self.stop(); self.start()
        status, value, recovery_request = self.recover()
        self.assertEqual(status, 200, value)
        self.assertEqual(value["receipt"]["status"], "succeeded", value)
        recovered = self.card()
        self.assertEqual([a["id"] for a in recovered["attempts"]], [self.attempt_id])
        self.assertEqual(recovered["attempts"][0]["host_instance"], old_instance)
        self.assertEqual(recovered["attempts"][0]["execution_owner"]["instance"], self.app.instance)
        self.assertEqual(recovered["steps"], original["steps"])
        seen = []
        class Next(CallbackTransport):
            def chat(inner, package, messages, tools):
                seen.extend(copy.deepcopy(messages))
                return super().chat(package, messages, tools)
        self.app.work.transport = Next()
        receipt = self.app.work.run_step(self.token, self.request_value())
        self.assertEqual(receipt["status"], "succeeded", receipt)
        self.assertEqual(len(self.card()["attempts"]), 1)
        tools = [m for m in seen if m["role"] == "tool"]
        self.assertEqual(tools[0]["tool_call_id"], "read-original")
        self.assertEqual(json.loads(tools[0]["content"])["step_ref"], original["tool_calls"][0]["step_ref"])
        self.assertEqual(self.request("/api/v1/work/commands", recovery_request)[1]["receipt"], value["receipt"])

    def reconcile_after_handoff(self, reply, expected_usage):
        self.arrange()
        recipient = work_data(work_id='work-recipient', member_id='member-recipient',
                              binding_id='binding-recipient', definition_id='definition-recipient',
                              mandate_id='mandate-recipient', max_calls=1)
        _, registered, _ = self.work(data=recipient)
        self.assertEqual(registered['receipt']['status'], 'succeeded', registered)
        request = self.request_value()
        client = self.wire()
        original_reply = client.request
        client.request = lambda request_id, au_id: original_reply(request_id, au_id) | reply
        client.crash_post = True
        with self.assertRaises(KeyboardInterrupt):
            self.app.work.run_step(self.token, request)
        original = self.card()['steps'][0]
        self.assertEqual(original['dispatch_phase'], 'dispatching')
        self.success('handoff_responsibility', {'from_binding_id': 'binding-ai-overview',
            'to_binding_id': 'binding-recipient', 'reason': '交接原工作并保留预约'})

        status, value, command = self.work_command(self.au_id, 'reconcile_step', {
            'work_id': 'work-overview', 'step_id': original['step_ref'], 'status': 'used',
            'reason': '核对原请求用量'})
        self.assertEqual(status, 200, value)
        self.assertEqual(self.request('/api/v1/work/commands', command)[1]['receipt'], value['receipt'])
        self.assertEqual(client.lookups, [(original['model_request_id'], self.au_id)])
        self.assertEqual(len(client.posts), 1)
        card = self.card()
        self.assertEqual(card.get('results', []), [])
        self.assertEqual(card.get('tool_calls', []), [])
        self.assertEqual(card['responsible_binding_id'], 'binding-recipient')
        step = card['steps'][0]
        if expected_usage is None:
            self.assertEqual(value['receipt']['model_outcome'], 'unknown', value)
            self.assertEqual(step, original)
        else:
            self.assertEqual(value['receipt']['model_outcome'], 'not_adoptable', value)
            self.assertEqual((step['status'], step['usage']), ('used', expected_usage))
            self.assertEqual(step['model_request_id'], original['model_request_id'])
        self.work_command(self.au_id, 'finish_attempt', {'work_id': 'work-overview',
            'attempt_id': self.attempt_id, 'outcome': 'stopped', 'reason': '关闭旧责任尝试'})
        _, next_attempt, _ = self.work_command(self.au_id, 'start_attempt', {'work_id': 'work-overview'})
        self.assertEqual(next_attempt['receipt']['status'],
                         'rejected' if expected_usage is None else 'succeeded', next_attempt)

    def test_handoff_interrupted_receipt_settles_original_usage_only(self):
        self.reconcile_after_handoff({'state': 'interrupted', 'action_authorized': False},
                                     {'input_tokens': 13, 'output_tokens': 6})

    def test_handoff_interrupted_receipt_accepts_explicit_zero_usage(self):
        self.reconcile_after_handoff({'state': 'interrupted', 'action_authorized': False,
                                      'result': {'usage': {'output_tokens': 0}}}, {'output_tokens': 0})

    def test_handoff_interrupted_receipt_with_wrong_digest_keeps_reservation(self):
        self.reconcile_after_handoff({'state': 'interrupted', 'action_authorized': False,
                                      'request_digest': '0' * 64}, None)

    def test_handoff_interrupted_receipt_with_empty_usage_keeps_reservation(self):
        self.reconcile_after_handoff({'state': 'interrupted', 'action_authorized': False,
                                      'result': {'message': {'content': 'partial'}, 'usage': {}}}, None)

    def test_handoff_interrupted_receipt_with_invalid_usage_keeps_reservation(self):
        self.reconcile_after_handoff({'state': 'interrupted', 'action_authorized': False,
                                      'result': {'usage': {'input_tokens': True, 'output_tokens': -1,
                                                           'unknown_tokens': 13}}}, None)

    def test_handoff_interrupted_receipt_without_result_keeps_reservation(self):
        self.reconcile_after_handoff({'state': 'interrupted', 'action_authorized': False, 'result': None}, None)

    def test_handoff_completed_receipt_without_usage_settles_call(self):
        self.reconcile_after_handoff({'result': {'message': {'content': 'completed'}}}, {})

    def test_handoff_completed_receipt_with_wrong_digest_keeps_reservation(self):
        self.reconcile_after_handoff({'request_digest': '0' * 64}, None)

    def test_recovery_does_not_settle_interrupted_observation_with_empty_usage(self):
        request = self.arrange()
        client = self.wire()
        client.crash_post = True
        with self.assertRaises(KeyboardInterrupt):
            self.app.work.run_step(self.token, request)
        original = self.card()['steps'][0]
        original_reply = client.request
        client.request = lambda rid, au: original_reply(rid, au) | {'state': 'interrupted',
            'action_authorized': False, 'result': {'message': {'content': 'partial'}, 'usage': {}}}
        self.stop()
        self.start()
        self.wire(client)
        self.recover()
        step = self.card()['steps'][0]
        self.assertEqual((step['status'], step['model_request_id']), ('reserved', original['model_request_id']))
        self.assertIsNone(step.get('observed_sha256'))
        self.assertEqual(self.card().get('results', []), [])
        self.assertEqual(client.lookups, [(original['model_request_id'], self.au_id)])
        self.assertEqual(len(client.posts), 1)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(WorkRecoveryTests(name) for name in WorkRecoveryTests.__dict__
                             if name.startswith("test_"))
