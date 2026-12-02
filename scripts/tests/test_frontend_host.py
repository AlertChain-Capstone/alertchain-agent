"""Offline checks for the hosted read/write boundary and SigV4 transport."""
import sys
from pathlib import Path
from unittest.mock import Mock

from botocore.credentials import Credentials
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra" / "frontend"))
import web


def event(path="/api/alerts", method="GET"):
    return {"rawPath": path, "routeKey": "ANY /api/{proxy+}", "rawQueryString": "search=a+b",
            "headers": {"Authorization": "Bearer browser-token"},
            "requestContext": {"http": {"method": method}, "authorizer": {
                "jwt": {"claims": {"client_id": "client", "token_use": "access", "sub": "tester"}}}}}


@pytest.mark.parametrize("case", ["anonymous", "id-token", "wrong-client", "public-route"])
def test_proxy_requires_gateway_access_token(monkeypatch, case):
    monkeypatch.setenv("CLIENT_ID", "client")
    e = event()
    ctx = e["requestContext"]
    if case == "anonymous":
        del ctx["authorizer"]
    elif case == "id-token":
        ctx["authorizer"]["jwt"]["claims"]["token_use"] = "id"
    elif case == "wrong-client":
        ctx["authorizer"]["jwt"]["claims"]["client_id"] = "other"
    else:
        e["routeKey"] = "$default"
    assert web.handler(e, None)["statusCode"] == 403


@pytest.mark.parametrize("path,method", [("/api/../health", "GET"), ("/api/alerts/a", "DELETE"),
                                        ("/api/alerts", "POST"), ("/web.py", "GET")])
def test_only_known_routes_and_assets_are_accessible(monkeypatch, path, method):
    monkeypatch.setenv("CLIENT_ID", "client")
    assert web.handler(event(path, method), None)["statusCode"] == 404


@pytest.fixture
def backend(monkeypatch):
    monkeypatch.setenv("CLIENT_ID", "client")
    session = Mock()
    session.get_credentials.return_value = Credentials("test-access", "test-secret", "test-session")
    monkeypatch.setattr(web.boto3, "Session", lambda: session)
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = b'{"alerts":[]}'
    transport = Mock(return_value=connection)
    monkeypatch.setattr(web.http.client, "HTTPSConnection", transport)
    return transport, connection


def test_proxy_signs_as_role_and_sends_only_one_request(backend):
    transport, connection = backend
    result = web.handler(event(), None)
    assert result["statusCode"] == 200 and result["body"] == '{"alerts":[]}'
    transport.assert_called_once_with(web.HOST, timeout=26)
    connection.request.assert_called_once()
    assert connection.request.call_args.args == ("GET", "/alerts?search=a%20b")
    headers = connection.request.call_args.kwargs["headers"]
    assert "/us-east-2/execute-api/aws4_request" in headers["Authorization"]
    assert "browser-token" not in str(headers)


@pytest.mark.parametrize("path", ["/api/investigations", "/api/incidents/INC-test/questions"])
@pytest.mark.parametrize("delay", ["headers", "body", "upstream-504"])
def test_submission_timeout_returns_unknown_completion_without_resending(backend, path, delay):
    _, connection = backend
    if delay == "headers":
        connection.getresponse.side_effect = TimeoutError()
    elif delay == "body":
        connection.getresponse.return_value.read.side_effect = TimeoutError()
    else:
        connection.getresponse.return_value.status = 504
    result = web.handler(event(path, "POST"), None)
    assert result["statusCode"] == 504 and "Completion is unknown" in result["body"]
    assert connection.request.call_count == 1
    connection.close.assert_called_once()
