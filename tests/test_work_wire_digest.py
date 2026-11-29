"""Exact UTF-8 model request bytes and pre-dispatch validation."""
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import unittest

from ai_union.adapters.work_execution_store import wire_bytes, wire_digest
from ai_union.errors import Rejected
from tests.test_work_recovery import WorkRecoveryTests

NODE = os.environ.get("UNION_TEST_NODE") or shutil.which("node")


@unittest.skipUnless(NODE, "Node is required only for the raw-byte test oracle")
class ModeldWireDigestOracleTests(unittest.TestCase):
    def oracle(self, value):
        raw = wire_bytes(value)
        self.assertEqual(json.loads(raw), value)
        script = "process.stdout.write(require('node:crypto').createHash('sha256').update(require('node:fs').readFileSync(0)).digest('hex'));"
        completed = subprocess.run([NODE, '-e', script], input=raw, capture_output=True, timeout=10, check=True)
        return completed.stdout.decode('ascii')

    def test_native_number_boundaries_are_hashed_before_json_parse(self):
        numbers = [1.0, -0.0, 1e-7, 1e-6, 1e20, 1e21, -1e-7, -1e21, 0.5,
                   sys.float_info.max, -sys.float_info.max, sys.float_info.min,
                   math.nextafter(0, 1), -math.nextafter(0, 1),
                   2 ** 53 - 1, 2 ** 53, 2 ** 53 + 1, 2 ** 53 + 3, 2 ** 64 - 1,
                   1000000000000000128, 1.2345678901234567, 333333333.3333333]
        value = {"messages": [{"role": "assistant", "_native": {"message": {
            "role": "assistant", "content": [{"type": "reasoning", "text": "bounded native fact",
                                               "providerMetadata": {"numbers": numbers}}]}}}]}
        self.assertEqual(wire_digest(value), self.oracle(value))

    def test_unicode_keys_and_json_escaping_are_hashed_as_utf8(self):
        value = {"\ue000": "BMP", "\U00010000": "astral", "\U0001f600": "emoji",
                 "controls": "\x00\b\t\n\f\r\x1f\"\\/中文\u2028\u2029"}
        self.assertEqual(wire_digest(value), self.oracle(value))

    def test_seeded_finite_binary64_values_keep_the_original_byte_digest(self):
        randomizer = random.Random(92)
        numbers = []
        while len(numbers) < 512:
            value = struct.unpack("!d", randomizer.getrandbits(64).to_bytes(8, "big"))[0]
            if math.isfinite(value): numbers.append(value)
        self.assertEqual(wire_digest({"native": numbers}), self.oracle({"native": numbers}))


class WireDigestInvalidInputTests(unittest.TestCase):
    def rejected(self, value):
        try:
            wire_digest(value)
        except Exception as error:
            self.assertIsInstance(error, Rejected, "unsupported wire values need an explicit pre-dispatch refusal")
        else:
            self.fail("unsupported wire value was accepted")

    def test_non_finite_or_unrepresentable_wire_numbers_are_rejected(self):
        for value in (math.inf, -math.inf, math.nan, 10 ** 400):
            with self.subTest(value=type(value).__name__): self.rejected({"native": value})

    def test_isolated_surrogates_non_string_keys_and_non_json_values_are_rejected(self):
        for value in ({"native": "\ud800"}, {"\udfff": "invalid UTF8 key"}, {1: "non-JSON key"}, {"native": b"bytes"}):
            with self.subTest(kind=type(value).__name__): self.rejected(value)

    def test_cyclic_or_excessively_nested_wire_input_is_rejected(self):
        cyclic = []; cyclic.append(cyclic)
        self.rejected(cyclic)
        value = None
        for _ in range(100): value = [value]
        self.rejected(value)


class WorkWireDigestReservationTests(WorkRecoveryTests):
    def test_invalid_native_wire_rolls_back_same_sqlite_reservation_before_post(self):
        request = self.arrange()
        client = self.wire()
        from ai_union.application import work_dispatch
        from ai_union.domain import work
        for unsupported in ("\ud800", math.inf, 10 ** 400):
            before = self.dump()
            state = self.state()
            with self.assertRaises(Rejected):
                with self.app.work.store.transaction(self.directory) as cx:
                    plan = work.step_plan(state, state["charter"], "work-overview", self.app.instance)
                    plan["sources"] = []
                    plan["messages"].append({"role": "assistant", "_native": {"value": unsupported}})
                    work_dispatch.prepare(self.app.work.store, cx, state, request, self.principal, plan,
                                           self.app.instance, self.app.work.transport)
            self.assertEqual(self.dump(), before)
            self.assertEqual(client.posts, [])


def load_tests(loader, tests, pattern):
    suite = loader.loadTestsFromTestCase(ModeldWireDigestOracleTests)
    suite.addTests(loader.loadTestsFromTestCase(WireDigestInvalidInputTests))
    suite.addTest(WorkWireDigestReservationTests("test_invalid_native_wire_rolls_back_same_sqlite_reservation_before_post"))
    return suite
