"""U-127: an interrupted original request that kept its usage settles usage-only.

Reviewed finding in #82 comment 508/523: after a handover, the model service reads back the
original request as `interrupted` with its retained 13/6 usage. The transport lookup only accepted
`completed`, so the usage was never read, the reservation stayed unsettled and the next attempt
stayed refused. The lookup now also reads an interrupted request that retained its usage, while an
interrupted request without a retained observation still keeps the reservation unknown.
"""
import unittest

from ai_union.work_transport import ModeldWorkTransport

AU = "au-1"
USAGE = {"input_tokens": 13, "output_tokens": 6}


class Client:
    def __init__(self, state, result=None):
        self.state = state
        self.result = result
        self.calls = []

    def request(self, request_id, au_id):
        self.calls.append((request_id, au_id))
        return {"id": request_id, "au_id": au_id, "state": self.state, "result": self.result}


def transport(client):
    return ModeldWorkTransport(client, AU, {"id": "connection-a"})


class InterruptedLookupTests(unittest.TestCase):
    def test_a_completed_request_reports_its_usage(self):
        client = Client("completed", {"message": {"content": "done"}, "usage": USAGE})
        self.assertEqual(transport(client).lookup("model-1"), USAGE)
        self.assertEqual(client.calls, [("model-1", AU)])

    def test_an_interrupted_request_that_kept_its_usage_reports_it(self):
        client = Client("interrupted", {"message": {"content": "partial"}, "usage": USAGE})
        self.assertEqual(transport(client).lookup("model-1"), USAGE)

    def test_an_interrupted_request_without_a_retained_observation_stays_unknown(self):
        client = Client("interrupted", None)
        self.assertIsNone(transport(client).lookup("model-1"))

    def test_an_interrupted_request_without_usage_stays_unknown(self):
        client = Client("interrupted", {"message": {"content": "partial"}})
        self.assertIsNone(transport(client).lookup("model-1"))

    def test_an_unsettled_remote_state_stays_unknown(self):
        client = Client("running", {"usage": USAGE})
        self.assertIsNone(transport(client).lookup("model-1"))
