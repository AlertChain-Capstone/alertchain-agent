"""Exercise the real SigV4 signer with synthetic credentials and an in-memory transport."""

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from botocore.credentials import Credentials

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_sandbox_health as health


class HealthTest(unittest.TestCase):
    def setUp(self):
        self.connect = self.enterContext(patch.object(health, "HTTPSConnection"))
        self.conn = self.connect.return_value
        self.session = self.enterContext(patch.object(health.boto3, "Session"))
        self.session.return_value.get_credentials.return_value = Credentials("fixture", "fixture", "token")

    def responses(self, signed_status, body):
        self.conn.getresponse.side_effect = [Mock(status=403), Mock(status=signed_status, read=lambda: body)]

    def test_signed_health(self):
        self.responses(200, b'{"status":"ok"}')
        health.verify("abc123", "team-member")
        self.session.assert_called_once_with(profile_name="team-member", region_name="us-east-2")
        self.connect.assert_called_once_with("abc123.execute-api.us-east-2.amazonaws.com", timeout=30)
        anonymous, signed = self.conn.request.call_args_list
        self.assertEqual(anonymous.args, ("GET", "/health"))
        self.assertFalse(anonymous.kwargs)
        self.assertEqual(signed.args, anonymous.args)
        headers = signed.kwargs["headers"]
        self.assertIn("/us-east-2/execute-api/aws4_request", headers["Authorization"])
        self.assertEqual(headers["X-Amz-Security-Token"], "token")

    def test_public_health_stops_before_loading_credentials(self):
        self.conn.getresponse.return_value.status = 200
        with self.assertRaisesRegex(RuntimeError, "expected 403"):
            health.verify("abc123", "team-member")
        self.session.assert_not_called()

    def test_denied_caller_and_wrong_backend_response_fail(self):
        for status, body in [(403, b""), (200, b'{}')]:
            self.responses(status, body)
            with self.subTest(status=status), self.assertRaises(RuntimeError):
                health.verify("abc123", "team-member")
