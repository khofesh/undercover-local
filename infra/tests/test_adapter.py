import base64
import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer

import httpx
import pytest
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

from infra.local_lambda import adapter

KEYS = Credentials("EMULATORKEY", "emulator-secret")


def test_a_request_becomes_a_function_url_event():
    event = adapter.to_event(
        "POST",
        "/api/claims?a=1&b=two",
        [
            ("Host", "127.0.0.1:9000"),
            ("X-Api-Key", "k"),
            ("Accept", "a"),
            ("Accept", "b"),
            ("Cookie", "one=1; two=2"),
        ],
        b"{}",
    )
    assert event["version"] == "2.0"
    assert event["rawPath"] == "/api/claims"
    assert event["rawQueryString"] == "a=1&b=two"
    assert event["queryStringParameters"] == {"a": "1", "b": "two"}
    assert event["headers"] == {
        "host": "127.0.0.1:9000",
        "x-api-key": "k",
        "accept": "a,b",
    }
    assert event["cookies"] == ["one=1", "two=2"]
    assert event["requestContext"]["http"]["method"] == "POST"
    assert event["requestContext"]["domainName"] == "127.0.0.1:9000"
    assert base64.b64decode(event["body"]) == b"{}"
    assert event["isBase64Encoded"] is True


def test_a_request_without_body_query_or_cookies():
    event = adapter.to_event("GET", "/api/health", [], b"")
    assert "body" not in event
    assert "cookies" not in event
    assert "queryStringParameters" not in event
    assert event["isBase64Encoded"] is False


def test_the_functions_result_becomes_a_response():
    status, headers, body = adapter.from_result(
        {
            "statusCode": 201,
            "headers": {"content-type": "text/plain"},
            "cookies": ["a=1; Path=/"],
            "body": base64.b64encode(b"made").decode(),
            "isBase64Encoded": True,
        }
    )
    assert status == 201
    assert ("content-type", "text/plain") in headers
    assert ("Set-Cookie", "a=1; Path=/") in headers
    assert body == b"made"
    assert adapter.from_result({"statusCode": 204}) == (204, [], b"")


def test_a_result_without_a_status_is_json_and_an_error_is_a_502():
    assert adapter.from_result({"ok": True}) == (
        200,
        [("Content-Type", "application/json")],
        b'{"ok": true}',
    )
    assert adapter.from_result({"errorMessage": "x", "errorType": "E"})[0] == 502


def signed(body=b'{"a": 1}', keys=KEYS, when=None, url="http://127.0.0.1:9000/mcp"):
    request = AWSRequest(
        method="POST",
        url=url,
        data=body,
        headers={"Host": "127.0.0.1:9000", "Content-Type": "application/json"},
    )
    signer = SigV4Auth(keys, "lambda", "us-east-1")
    if when is None:
        signer.add_auth(request)
    else:
        request.context["timestamp"] = when.strftime("%Y%m%dT%H%M%SZ")
        request.headers["X-Amz-Date"] = request.context["timestamp"]
        signer._inject_signature_to_request(  # noqa: SLF001
            request,
            signer.signature(
                signer.string_to_sign(request, signer.canonical_request(request)),
                request,
            ),
        )
    headers = {name.lower(): value for name, value in request.headers.items()}
    return adapter.Incoming("POST", "http://127.0.0.1:9000/mcp", headers, body)


def test_a_valid_signature_is_accepted():
    assert adapter.signature_ok(signed(), KEYS, datetime.now(UTC))


@pytest.mark.parametrize(
    "incoming",
    [
        pytest.param(lambda: signed()._replace(body=b'{"a": 2}'), id="changed body"),
        pytest.param(
            lambda: signed(keys=Credentials("EMULATORKEY", "wrong")), id="wrong secret"
        ),
        pytest.param(
            lambda: signed(keys=Credentials("OTHER", "emulator-secret")), id="other key"
        ),
        pytest.param(
            lambda: signed(url="http://127.0.0.1:9000/other"), id="other path"
        ),
        pytest.param(
            lambda: signed(when=datetime.now(UTC) - timedelta(minutes=10)), id="too old"
        ),
        pytest.param(lambda: signed()._replace(headers={}), id="unsigned"),
    ],
)
def test_a_bad_signature_is_refused(incoming):
    assert not adapter.signature_ok(incoming(), KEYS, datetime.now(UTC))


def test_a_signature_naming_a_missing_header_or_a_bad_date_is_refused():
    good = signed()
    missing = dict(good.headers)
    del missing["content-type"]
    assert not adapter.signature_ok(
        good._replace(headers=missing), KEYS, datetime.now(UTC)
    )
    bad_date = dict(good.headers) | {
        "x-amz-date": good.headers["x-amz-date"][:8] + "Tnonsense"
    }
    assert not adapter.signature_ok(
        good._replace(headers=bad_date), KEYS, datetime.now(UTC)
    )


@pytest.fixture
def server(monkeypatch):
    """The adapter on a free port, with the function replaced by a stand-in."""
    events = []

    def invoke(event):
        events.append(event)
        if event["rawPath"] == "/down":
            raise OSError("the runtime isn't answering")
        return {
            "statusCode": 200,
            "headers": {"x-seen": event["rawPath"]},
            "body": "ok",
        }

    monkeypatch.setattr(adapter, "invoke", invoke)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), adapter.FunctionUrl)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", events
    httpd.shutdown()


def test_the_server_answers_any_method_through_the_function(server):
    address, events = server
    response = httpx.put(f"{address}/api/x?q=1", content=b"hi")
    assert response.status_code == 200
    assert response.headers["x-seen"] == "/api/x"
    assert response.text == "ok"
    assert events[0]["requestContext"]["http"]["method"] == "PUT"
    head = httpx.head(f"{address}/api/x")
    assert head.status_code == 200
    assert head.content == b""
    assert httpx.get(f"{address}/down").status_code == 502


def test_the_server_with_iam_auth_refuses_unsigned_requests(server, monkeypatch):
    address, events = server
    monkeypatch.setenv("FUNCTION_AUTH", "AWS_IAM")
    monkeypatch.setenv("ADAPTER_ACCESS_KEY", KEYS.access_key)
    monkeypatch.setenv("ADAPTER_SECRET_KEY", KEYS.secret_key)
    response = httpx.post(f"{address}/mcp", json={})
    assert response.status_code == 403
    assert response.json() == {"Message": "Forbidden"}
    assert events == []

    body = json.dumps({"a": 1}).encode()
    host = address.removeprefix("http://")
    request = AWSRequest(
        method="POST",
        url=f"{address}/mcp",
        data=body,
        headers={"Host": host, "Content-Type": "application/json"},
    )
    SigV4Auth(KEYS, "lambda", "us-east-1").add_auth(request)
    headers = {name: request.headers[name] for name in ("Authorization", "X-Amz-Date")}
    headers["Content-Type"] = "application/json"
    assert (
        httpx.post(f"{address}/mcp", content=body, headers=headers).status_code == 200
    )
    assert len(events) == 1
