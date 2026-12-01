"""Guard the paid Ask route at the demo's loopback HTTP boundary."""

import json
import sys
import threading
import unittest
from functools import partial
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import demo_ask


class DemoServerTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.incident_id, service = demo_ask.seed_incident()
        self.enterContext(patch.object(demo_ask.handler, "_incident_query_service", return_value=service))
        self.ask_service = self.enterContext(patch.object(demo_ask.handler, "_ask_service"))
        self.ask_service.return_value.ask.return_value = {"kind": "limitation", "text": "Unknown.", "citations": []}
        server = demo_ask.ThreadingHTTPServer(
            ("127.0.0.1", 0), partial(demo_ask.DemoHTTPHandler, directory=directory))
        self.addCleanup(server.server_close)
        self.port = server.server_port
        self.origin = f"http://127.0.0.1:{self.port}"
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def request(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_only_local_incident_questions_reach_the_service(self):
        path = f"/api/incidents/{self.incident_id}"
        status, body = self.request("GET", path)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in json.loads(body)["evidence"]], ["DEMO-E1", "DEMO-E2"])
        question = json.dumps({"question": "Which role appears in the activity record?"})
        headers = {"Content-Type": "application/json", "Origin": self.origin}
        for bad_headers in [{}, {"Origin": "https://example.org"},
                            {**headers, "Host": "example.org"}, {**headers, "Content-Type": "text/plain"}]:
            with self.subTest(headers=bad_headers):
                status, _ = self.request("POST", path + "/questions", question, bad_headers)
                self.assertIn(status, (403, 415))
        self.assertEqual(self.request("POST", "/api/investigations", question, headers)[0], 404)
        self.assertEqual(self.request("POST", path + "/questions", "x" * 24_001, headers)[0], 413)
        self.ask_service.assert_not_called()
        self.assertEqual(self.request("POST", path + "/questions", question, headers)[0], 200)
        self.ask_service.return_value.ask.assert_called_once_with(self.incident_id, json.loads(question)["question"])
